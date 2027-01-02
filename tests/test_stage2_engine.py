"""Stage 2 WenwenEngine + evidence_url + 扩展工具 + 优雅降级 + 反哺脚本 离线全套单测。

运行：
    python tests/test_stage2_engine.py
"""
import asyncio
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_TMP_DIR = Path(tempfile.mkdtemp(prefix="wenwen_stage2_test_"))
os.environ["WENWEN_QUOTA_DB"] = str(_TMP_DIR / "quota_stage2.db")
os.environ["WENWEN_TZ"] = "Asia/Shanghai"

from src.core.db import build_locator  # noqa: E402
from src.core.engine import CORE_TOOLS, WenwenEngine, reset_default_engine  # noqa: E402
from src.mcp_server.server import create_mcp_server  # noqa: E402
from src.verify_api import app as verify_app  # noqa: E402
from src.verify_api import quota as q  # noqa: E402

_LEDGER_SPEC = importlib.util.spec_from_file_location(
    "export_not_found_ledger", ROOT / "scripts" / "export_not_found_ledger.py"
)
_ledger = importlib.util.module_from_spec(_LEDGER_SPEC)
_LEDGER_SPEC.loader.exec_module(_ledger)


def _asgi_request(
    asgi_app,
    method: str,
    path: str,
    headers: dict[str, str] | None = None,
    body: bytes = b"",
    host: str = "wenwen.aeyoome.com",
) -> tuple[int, dict[str, list[str]], bytes]:
    hdrs: list[tuple[bytes, bytes]] = [(b"host", host.encode("latin1"))]
    for k, v in (headers or {}).items():
        hdrs.append((k.lower().encode("latin1"), v.encode("latin1")))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("latin1"),
        "query_string": b"",
        "headers": hdrs,
        "client": ("127.0.0.1", 51000),
        "server": (host, 80),
    }
    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    status_code = 500
    resp_headers: dict[str, list[str]] = {}
    chunks: list[bytes] = []

    async def send(message):
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = int(message["status"])
            for k, v in message.get("headers", []):
                resp_headers.setdefault(k.decode("latin1").lower(), []).append(v.decode("latin1"))
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    asyncio.run(asgi_app(scope, receive, send))
    return status_code, resp_headers, b"".join(chunks)


def _create_mock_marts(base: Path) -> dict[str, Path]:
    paths = {
        "mart_a": base / "mock_mart_a.db",
        "classics": base / "mock_classics_mart.db",
        "classics_trigram": base / "mock_classics_trigram.db",
        "imagery": base / "mock_imagery_mart.db",
        "geo": base / "mock_geo_mart.db",
    }

    # 1. Mock Mart-A
    c = sqlite3.connect(str(paths["mart_a"]))
    c.executescript(
        """
        CREATE TABLE figures (
            id TEXT PRIMARY KEY, wikidata_id TEXT, name TEXT, dynasty TEXT,
            birth_year INT, death_year INT, birthplace TEXT, zi TEXT, hao TEXT,
            alt_names TEXT, bio TEXT, works_count INT, poems_count INT
        );
        CREATE TABLE works (
            id INT PRIMARY KEY, figure_id TEXT, author TEXT, title TEXT,
            dynasty TEXT, year INT, location_name TEXT, content TEXT
        );
        CREATE VIRTUAL TABLE works_fts_v2 USING fts5(title, content, content='works', content_rowid='id');
        INSERT INTO figures VALUES ('libai', 'Q7071', '李白', '唐', 701, 762, '碎叶', '太白', '青莲居士', '诗仙', '唐代伟大浪漫主义诗人', 1000, 0);
        INSERT INTO works VALUES (1, 'libai', '李白', '静夜思', '唐', 726, '扬州', '床前明月光，疑是地上霜。举头望明月，低头思故乡。');
        INSERT INTO works_fts_v2(rowid, title, content) VALUES (1, '静夜思', '床前明月光，疑是地上霜。举头望明月，低头思故乡。');
        """
    )
    c.commit()
    c.close()

    # 2. Mock Classics Mart + Trigram
    c = sqlite3.connect(str(paths["classics"]))
    c.executescript(
        """
        CREATE TABLE classic_passages (
            id INT PRIMARY KEY, book_title TEXT, chapter_title TEXT,
            category TEXT, content TEXT, license_state TEXT
        );
        CREATE VIRTUAL TABLE classic_passages_fts USING fts5(
            book_title, chapter_title, content, content='classic_passages', content_rowid='id'
        );
        INSERT INTO classic_passages VALUES
            (101, '论语', '学而第一', '经部', '子曰：学而时习之，不亦说乎？有朋自远方来，不亦乐乎？', 'public_domain'),
            (102, '史记', '项羽本纪', '史部', '力拔山兮气盖世，时不利兮骓不逝。', 'public_domain'),
            (103, '内部非商校注', '卷一', '研究', '学而时习之非商注释文本', 'academic_nc');
        INSERT INTO classic_passages_fts(rowid, book_title, chapter_title, content)
            SELECT id, book_title, chapter_title, content FROM classic_passages;
        """
    )
    c.commit()
    c.close()

    tc = sqlite3.connect(str(paths["classics_trigram"]))
    tc.executescript(
        """
        CREATE VIRTUAL TABLE trigram_fts USING fts5(clean_text, record_id UNINDEXED, tokenize='trigram');
        INSERT INTO trigram_fts VALUES ('子曰学而时习之不亦说乎有朋自远方来不亦乐乎', '101');
        INSERT INTO trigram_fts VALUES ('力拔山兮气盖世时不利兮骓不逝', '102');
        """
    )
    tc.commit()
    tc.close()

    # 3. Mock Imagery & Literary Schools Mart
    c = sqlite3.connect(str(paths["imagery"]))
    c.executescript(
        """
        CREATE TABLE imagery_lexicon (id INT PRIMARY KEY, name TEXT, aliases TEXT);
        CREATE TABLE imagery_works (work_id INT PRIMARY KEY, title TEXT, author TEXT, dynasty TEXT, snippet TEXT, famous_line TEXT);
        CREATE TABLE work_imagery (work_id INT, imagery TEXT);
        CREATE TABLE literary_schools (school_id TEXT PRIMARY KEY, name TEXT, dynasty TEXT, category TEXT, summary TEXT);
        CREATE TABLE literary_school_members (school_id TEXT, anchor_id TEXT, member_name TEXT, dynasty TEXT, role TEXT);
        CREATE TABLE literary_school_citations (school_id TEXT, source_title TEXT, quote TEXT, note TEXT);

        INSERT INTO imagery_lexicon VALUES (1, '明月', '月光,孤月'), (2, '故乡', '思乡,乡关'), (3, '孤舟', '扁舟');
        INSERT INTO imagery_works VALUES
            (1, '静夜思', '李白', '唐', '床前明月光，疑是地上霜。举头望明月，低头思故乡。', '举头望明月，低头思故乡'),
            (2, '枫桥夜泊', '张继', '唐', '月落乌啼霜满天，江枫渔火对愁眠。', '姑苏城外寒山寺，夜半钟声到客船');
        INSERT INTO work_imagery VALUES (1, '明月'), (1, '故乡'), (2, '明月'), (2, '孤舟');

        INSERT INTO literary_schools VALUES ('tangsong8', '唐宋八大家', '唐宋', '散文流派', '唐宋古文运动代表八位散文大家');
        INSERT INTO literary_school_members VALUES
            ('tangsong8', 'hanyu', '韩愈', '唐', '古文运动倡导者'),
            ('tangsong8', 'sushi', '苏轼', '宋', '北宋文坛领袖');
        INSERT INTO literary_school_citations VALUES
            ('tangsong8', '《唐宋八大家文钞》', '茅坤选辑韩柳欧三苏曾王八家古文', '明代定型');
        """
    )
    c.commit()
    c.close()

    # 4. Mock Geo Mart (含 commercial 与 academic_nc 行用于测试纵深过滤)
    c = sqlite3.connect(str(paths["geo"]))
    c.executescript(
        """
        CREATE TABLE places (
            place_id TEXT PRIMARY KEY, name TEXT, modern_name TEXT, province TEXT,
            dynasty TEXT, lat REAL, lon REAL, source_license TEXT
        );
        CREATE TABLE place_alias (place_id TEXT, alias TEXT, source_license TEXT);
        INSERT INTO places VALUES
            ('p_nanjing', '金陵', '南京市', '江苏省', '六朝/唐宋', 32.0603, 118.7969, 'commercial'),
            ('p_chgis_only', '金陵府(CHGIS)', '南京市(非商)', '江苏省', '南唐', 32.06, 118.79, 'academic_nc');
        INSERT INTO place_alias VALUES
            ('p_nanjing', '建康', 'commercial'),
            ('p_nanjing', '应天府', 'commercial'),
            ('p_chgis_only', '建康CHGIS', 'academic_nc');
        """
    )
    c.commit()
    c.close()
    return paths


class Stage2EngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.marts = _create_mock_marts(_TMP_DIR)

    def _core_only_engine(self) -> WenwenEngine:
        return WenwenEngine(
            mart_db=self.marts["mart_a"],
            classics_mart_db="",
            imagery_mart_db="",
            geo_mart_db="",
            license_profile="commercial",
            hub_base_url="https://aeyoome.com",
        )

    def _full_engine(self, profile: str = "commercial") -> WenwenEngine:
        return WenwenEngine(
            mart_db=self.marts["mart_a"],
            classics_mart_db=self.marts["classics"],
            classics_trigram_db=self.marts["classics_trigram"],
            imagery_mart_db=self.marts["imagery"],
            geo_mart_db=self.marts["geo"],
            license_profile=profile,
            hub_base_url="https://aeyoome.com",
        )

    def test_evidence_url_contract_on_core_tools(self):
        eng = self._core_only_engine()
        q_res = eng.verify_quote("床前明月光，疑是地上霜", claimed_author="李白")
        self.assertEqual(q_res["status"], "ok")
        self.assertEqual(q_res["meta"]["license_profile"], "commercial")
        loc = q_res["locators"][0]
        self.assertEqual(loc["anchor_ref"], "work:1")
        self.assertEqual(loc["evidence_url"], "https://aeyoome.com/gallery/work/1?utm_source=wenwen_mcp")

        p_res = eng.get_person_profile("李白")
        self.assertEqual(p_res["status"], "ok")
        ploc = p_res["locators"][0]
        self.assertEqual(ploc["anchor_ref"], "person:libai")
        self.assertEqual(ploc["evidence_url"], "https://aeyoome.com/figure/libai?utm_source=wenwen_mcp")

        w_res = eng.search_works(title="静夜思")
        self.assertEqual(w_res["locators"][0]["evidence_url"], "https://aeyoome.com/gallery/work/1?utm_source=wenwen_mcp")

        a_res = eng.check_entity_ambiguity("李白")
        self.assertEqual(a_res["locators"][0]["evidence_url"], "https://aeyoome.com/figure/libai?utm_source=wenwen_mcp")

        # poems.db 偏移 ID (>= 10_000_000) 回退至 /gallery?q=... 防止主站 /gallery/work/<id> 404
        poems_loc = build_locator(
            db="wenwen_mart_a.db",
            table="works",
            record_id=10000195,
            source_label="《独有诗》·某人",
            excerpt="正文",
            entity_type="work",
            hub_base_url="https://aeyoome.com",
        )
        self.assertEqual(poems_loc["anchor_ref"], "work:10000195")
        self.assertTrue(poems_loc["evidence_url"].startswith("https://aeyoome.com/gallery?q="))
        self.assertNotIn("/gallery/work/10000195", poems_loc["evidence_url"])

    def test_graceful_degradation_and_dynamic_mcp_registration(self):
        # 未配 Stage 2 集市：严格保持 4 工具基线
        eng_core = self._core_only_engine()
        self.assertEqual(tuple(eng_core.available_tools()), CORE_TOOLS)
        mcp_core = create_mcp_server(eng_core)
        self.assertEqual(set(mcp_core._tool_manager._tools.keys()), set(CORE_TOOLS))
        err_res = eng_core.verify_classic_quote("学而时习之")
        self.assertEqual(err_res["status"], "error")

        # 配置 Stage 2 集市后：自动注册 9 工具（5 核心 + 4 扩展）
        eng_full = self._full_engine()
        self.assertEqual(len(eng_full.available_tools()), 9)
        mcp_full = create_mcp_server(eng_full)
        self.assertEqual(
            set(mcp_full._tool_manager._tools.keys()),
            set(CORE_TOOLS) | {"verify_classic_quote", "search_by_imagery", "get_literary_school", "resolve_historical_place"},
        )

    def test_p02_verify_classic_quote(self):
        eng = self._full_engine("commercial")
        exact = eng.verify_classic_quote("学而时习之，不亦说乎")
        self.assertEqual(exact["status"], "ok")
        self.assertEqual(exact["data"]["match_type"], "exact")
        self.assertEqual(exact["data"]["best_match"]["book_title"], "论语")
        self.assertEqual(exact["data"]["best_match"]["chapter_title"], "学而第一")
        self.assertTrue(exact["locators"][0]["anchor_ref"].startswith("classic:"))
        self.assertIn("utm_source=wenwen_mcp", exact["locators"][0]["evidence_url"])

        # 错字经 trigram 召回并给 diff_spans
        fuzzy = eng.verify_classic_quote("力拔山兮气盖事，时不利兮骓不逝")
        self.assertEqual(fuzzy["status"], "ok")
        self.assertEqual(fuzzy["data"]["match_type"], "fuzzy_diff")
        self.assertEqual(fuzzy["data"]["best_match"]["book_title"], "史记")
        self.assertTrue(fuzzy["data"]["best_match"]["diff_spans"])

        # commercial 模式禁止召回 academic_nc 行
        blocked = eng.verify_classic_quote("学而时习之非商注释文本")
        self.assertNotEqual(blocked["data"].get("best_match", {}).get("book_title") if blocked["data"].get("best_match") else None, "内部非商校注")

    def test_p11_imagery_and_literary_school(self):
        eng = self._full_engine("commercial")
        res = eng.search_by_imagery(["明月", "故乡"], dynasty="唐")
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["data"]["total_hits"], 1)
        self.assertEqual(res["data"]["items"][0]["title"], "静夜思")
        self.assertEqual(res["locators"][0]["evidence_url"], "https://aeyoome.com/gallery/work/1?utm_source=wenwen_mcp")

        # 别名归一：「月光」->「明月」
        res_alias = eng.search_by_imagery("月光,孤舟")
        self.assertEqual(res_alias["status"], "ok")
        self.assertEqual(res_alias["data"]["items"][0]["title"], "枫桥夜泊")

        # 流派查询 + 成员深链
        sch = eng.get_literary_school("唐宋八大家")
        self.assertEqual(sch["status"], "ok")
        self.assertEqual(len(sch["data"]["members"]), 2)
        self.assertEqual(len(sch["data"]["citations"]), 1)
        self.assertTrue(any(l["anchor_ref"] == "person:hanyu" for l in sch["locators"]))

    def test_p12_resolve_historical_place_commercial_isolation(self):
        eng_com = self._full_engine("commercial")
        res = eng_com.resolve_historical_place("建康")
        self.assertEqual(res["status"], "ok")
        self.assertEqual(len(res["data"]["candidates"]), 1)
        self.assertEqual(res["data"]["candidates"][0]["name"], "金陵")
        self.assertEqual(res["data"]["candidates"][0]["modern_name"], "南京市")
        self.assertEqual(res["data"]["candidates"][0]["source_license"], "commercial")

        # 验证 commercial 模式严格剔除 academic_nc（CHGIS）行
        res_nc_check = eng_com.resolve_historical_place("金陵")
        self.assertEqual(len(res_nc_check["data"]["candidates"]), 1)
        self.assertTrue(all(c["source_license"] == "commercial" for c in res_nc_check["data"]["candidates"]))

        # academic_nc 模式可见全部 2 条
        eng_ac = self._full_engine("academic_nc")
        res_ac = eng_ac.resolve_historical_place("金陵")
        self.assertEqual(res_ac["status"], "ambiguous")
        self.assertEqual(len(res_ac["data"]["candidates"]), 2)

    def test_rest_api_tools_endpoint_billing_and_refund(self):
        q.init_db()
        with q._conn() as conn:
            conn.execute("DELETE FROM api_keys")
            conn.execute("DELETE FROM api_key_daily_usage")
            conn.execute("DELETE FROM mcp_audit_log")

        raw_key, k_hash, prefix = q.generate_api_key()
        with q._conn() as conn:
            conn.execute(
                "INSERT INTO api_keys(key_hash, key_prefix, owner, daily_limit, total_quota, total_used, is_active, created_at) "
                "VALUES(?,?,?,?,?,0,1,?)",
                (k_hash, prefix, "stage2_tester", 50, 10, datetime.now(timezone.utc).isoformat()),
            )

        eng = self._full_engine("commercial")
        with mock.patch.object(verify_app, "get_default_engine", return_value=eng):
            # 1. X-Unlock-Code 被拒 403
            st403, _, _ = _asgi_request(
                verify_app.app,
                "POST",
                "/api/tools/verify_classic_quote",
                headers={"content-type": "application/json", "x-unlock-code": "ww_web_FAKE1234"},
                body=json.dumps({"quote": "学而时习之"}).encode("utf-8"),
            )
            self.assertEqual(st403, 403)

            # 2. 无密钥调用未知工具 -> 401（防止枚举）
            st401, _, _ = _asgi_request(
                verify_app.app,
                "POST",
                "/api/tools/nonexistent_tool",
                headers={"content-type": "application/json"},
                body=b"{}",
            )
            self.assertEqual(st401, 401)

            # 3. 合法密钥调用新工具 -> 200 + 额度头 + 扣 1 次
            st200, hdrs, body = _asgi_request(
                verify_app.app,
                "POST",
                "/api/tools/verify_classic_quote",
                headers={"content-type": "application/json", "authorization": f"Bearer {raw_key}"},
                body=json.dumps({"quote": "学而时习之"}).encode("utf-8"),
            )
            self.assertEqual(st200, 200)
            self.assertEqual(hdrs.get("x-wenwen-quota-daily-used"), ["1"])
            self.assertEqual(hdrs.get("x-wenwen-quota-total-remaining"), ["9"])
            self.assertEqual(json.loads(body.decode("utf-8"))["data"]["best_match"]["book_title"], "论语")

            # 4. 工具返回 status=error（引文过短）-> 自动回补不白扣
            st_err, _, body_err = _asgi_request(
                verify_app.app,
                "POST",
                "/api/tools/verify_classic_quote",
                headers={"content-type": "application/json", "authorization": f"Bearer {raw_key}"},
                body=json.dumps({"quote": "啊"}).encode("utf-8"),
            )
            self.assertEqual(st_err, 200)
            self.assertEqual(json.loads(body_err.decode("utf-8"))["status"], "error")
            with q._conn() as conn:
                used = conn.execute("SELECT total_used FROM api_keys WHERE key_hash=?", (k_hash,)).fetchone()["total_used"]
            self.assertEqual(used, 1)

            # 5. 非法参数类型（top_k="abc"）返回 HTTP 422 且自动回补不扣次
            st422, _, _ = _asgi_request(
                verify_app.app,
                "POST",
                "/api/tools/verify_quote",
                headers={"content-type": "application/json", "authorization": f"Bearer {raw_key}"},
                body=json.dumps({"quote": "床前明月光", "top_k": "abc"}).encode("utf-8"),
            )
            self.assertEqual(st422, 422)
            with q._conn() as conn:
                used_after_422 = conn.execute("SELECT total_used FROM api_keys WHERE key_hash=?", (k_hash,)).fetchone()["total_used"]
            self.assertEqual(used_after_422, 1)

    def test_stage3_export_not_found_ledger(self):
        q.init_db()
        now_ts = datetime.now(timezone.utc).isoformat()
        with q._conn() as conn:
            conn.execute("DELETE FROM mcp_audit_log")
            conn.execute(
                "INSERT INTO mcp_audit_log(ts, key_prefix, rpc_method, tool_name, status) VALUES(?,?,?,?,?)",
                (now_ts, "ww_live_test..", "tools/call", "verify_quote", "ok"),
            )
            conn.execute(
                "INSERT INTO mcp_audit_log(ts, key_prefix, rpc_method, tool_name, status) VALUES(?,?,?,?,?)",
                (now_ts, "ww_live_test..", "tools/call", "verify_classic_quote", "refunded_error"),
            )

        events_file = _TMP_DIR / "misses.jsonl"
        long_text = "这是一段超过了四十个字符的非常非常长的测试输入句子用来验证隐私脱敏截断逻辑不会被完整写入治理工单"
        events_file.write_text(
            "\n".join(
                [
                    json.dumps({"match_type": "not_found", "quote": "世上本没有路", "claimed_author": "苏轼", "hits": 5}, ensure_ascii=False),
                    json.dumps({"match_type": "fuzzy_diff", "quote": long_text, "hits": 2}, ensure_ascii=False),
                    json.dumps({"match_type": "author_mismatch", "quote": "人生若只如初见", "claimed_author": "苏轼", "hits": 3}, ensure_ascii=False),
                ]
            ),
            encoding="utf-8",
        )
        out_dir = _TMP_DIR / "gov_out"
        md_path, json_path = _ledger.generate_governance_artifacts(
            quota_db=q.QUOTA_DB,
            events_jsonl=events_file,
            out_dir=out_dir,
            days=7,
        )
        self.assertTrue(md_path.exists())
        self.assertTrue(json_path.exists())
        md_text = md_path.read_text(encoding="utf-8")
        self.assertIn("verify_quote", md_text)
        self.assertIn("世上本没有路", md_text)
        self.assertNotIn(long_text, md_text)  # 确保长文被截断脱敏
        draft = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(draft["audit_summary"]["refunded_count"], 1)
        self.assertEqual(len(draft["draft_regression_cases"]), 3)

    def test_zi_recognize_proxy_billing_and_enrichment(self):
        import base64
        import io
        import urllib.error
        import urllib.parse
        import urllib.request
        from datetime import datetime, timezone
        from fastapi.testclient import TestClient
        import src.verify_api.app as app_mod
        import src.verify_api.quota as quota_mod

        # >262KB base64 payload to verify BodyLimitMiddleware allows /api/zi/recognize up to 3MB
        large_img = b"\xff\xd8\xff\xe0" + (b"J" * 220_000)
        large_b64 = "data:image/jpeg;base64," + base64.b64encode(large_img).decode("ascii")
        small_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\nfakepng").decode("ascii")

        old_quota = quota_mod.QUOTA_DB
        with tempfile.TemporaryDirectory() as tmpdir:
            quota_mod.QUOTA_DB = Path(tmpdir) / "quota.db"
            quota_mod.init_db()
            raw_key, k_hash, prefix = quota_mod.generate_api_key()
            with quota_mod._conn() as conn:
                conn.execute(
                    "INSERT INTO api_keys(key_hash, key_prefix, owner, daily_limit, total_quota, total_used, is_active, created_at) "
                    "VALUES(?,?,?,?,?,0,1,?)",
                    (k_hash, prefix, "zi_test", 10, 10, datetime.now(timezone.utc).isoformat()),
                )

            seen_requests = []

            class _FakeResp:
                def __init__(self, body_dict):
                    self.status = 200
                    self.headers = {}
                    self._raw = json.dumps(body_dict, ensure_ascii=False).encode("utf-8")
                def __enter__(self): return self
                def __exit__(self, *a): return False
                def read(self): return self._raw

            def _fake_urlopen(req, timeout=12.0):
                seen_requests.append({
                    "url": req.full_url,
                    "headers": dict(req.header_items()),
                    "data": req.data,
                })
                if req.full_url.endswith("/api/char/detect"):
                    return _FakeResp({"status": "ok", "boxes": [{"x": 1, "y": 2, "w": 10, "h": 10}], "count": 1})
                return _FakeResp({
                    "status": "ok",
                    "candidates": [{"char": "明", "era": "SS", "score": 0.91}],
                    "notice": "以下为字形库中最相似的候选，仅供文化科普参考，非学术考释结论。",
                })

            try:
                client = TestClient(app_mod.app)
                # 1) 401 unauth & 403 X-Unlock-Code
                self.assertEqual(client.post("/api/zi/recognize", json={"image_base64": small_b64}).status_code, 401)
                self.assertEqual(
                    client.post(
                        "/api/zi/recognize",
                        json={"image_base64": small_b64},
                        headers={"X-Unlock-Code": "ww_web_FAKE1234"},
                    ).status_code,
                    403,
                )

                # 2) 200 single with >262KB JPEG data URL, X-Real-IP forwarded, URL-encoded zi_url
                with mock.patch.object(urllib.request, "urlopen", side_effect=_fake_urlopen):
                    r200 = client.post(
                        "/api/zi/recognize",
                        json={"image_base64": large_b64, "mode": "single", "top_k": 3},
                        headers={"Authorization": f"Bearer {raw_key}"},
                    )
                self.assertEqual(r200.status_code, 200)
                body = r200.json()
                self.assertEqual(body["license_profile"], "commercial")
                self.assertEqual(body["candidates"][0]["zi_url"], f"https://aeyoome.com/zi?c={urllib.parse.quote('明')}")
                self.assertIn(b"Content-Type: image/jpeg", seen_requests[0]["data"])
                self.assertIn("X-real-ip", seen_requests[0]["headers"])

                # 3) 200 detect mode
                with mock.patch.object(urllib.request, "urlopen", side_effect=_fake_urlopen):
                    r_det = client.post(
                        "/api/zi/recognize",
                        json={"image_base64": small_b64, "mode": "detect"},
                        headers={"Authorization": f"Bearer {raw_key}"},
                    )
                self.assertEqual(r_det.status_code, 200)
                self.assertTrue(seen_requests[-1]["url"].endswith("/api/char/detect"))

                # 4) 429 Retry-After preserved + refunded; 504 preserved + broken read() still refunded
                def _raise_429(req, timeout=12.0):
                    raise urllib.error.HTTPError(
                        req.full_url,
                        429,
                        "Too Many Requests",
                        {"Retry-After": "7"},
                        io.BytesIO(b'{"error":"rate_limited","message":"too fast"}'),
                    )

                with mock.patch.object(urllib.request, "urlopen", side_effect=_raise_429):
                    r429 = client.post(
                        "/api/zi/recognize",
                        json={"image_base64": small_b64},
                        headers={"Authorization": f"Bearer {raw_key}"},
                    )
                self.assertEqual(r429.status_code, 429)
                self.assertEqual(r429.headers.get("retry-after"), "7")

                class _BrokenStream:
                    def read(self): raise TimeoutError("read timed out")
                    def close(self): pass

                def _raise_504_broken(req, timeout=12.0):
                    raise urllib.error.HTTPError(req.full_url, 504, "Gateway Timeout", {}, _BrokenStream())

                with mock.patch.object(urllib.request, "urlopen", side_effect=_raise_504_broken):
                    r504 = client.post(
                        "/api/zi/recognize",
                        json={"image_base64": small_b64},
                        headers={"Authorization": f"Bearer {raw_key}"},
                    )
                self.assertEqual(r504.status_code, 504)

                # Verify DB total_used == 2 (only the two 200 calls charged, 429 & 504 refunded)
                with quota_mod._conn() as conn:
                    used = conn.execute("SELECT total_used FROM api_keys WHERE key_hash=?", (k_hash,)).fetchone()[0]
                self.assertEqual(used, 2)
            finally:
                quota_mod.QUOTA_DB = old_quota


_REAL_HUB = Path(r"E:\AI探索学习\_data_hub")
_REAL_PATHS = {
    "mart_db": _REAL_HUB / "marts" / "wenwen_mart_a.db",
    "trigram_db": _REAL_HUB / "marts" / "quote_trigram_poetry.db",
    "classics_mart_db": _REAL_HUB / "marts_v2" / "wenwen_classics_mart.db",
    "classics_trigram_db": _REAL_HUB / "marts_v2" / "quote_trigram_classics.db",
    "imagery_mart_db": _REAL_HUB / "marts_v2" / "wenwen_imagery_mart.db",
    "geo_mart_db": _REAL_HUB / "marts_v2" / "wenwen_geo_id_mart.db",
    "cross_mart_db": _REAL_HUB / "marts_v2" / "wenwen_cross_mart.db",
}


@unittest.skipUnless(all(p.exists() for p in _REAL_PATHS.values()), "本地 _data_hub/marts_v2 真实集市未就绪")
class Stage2RealMartsIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eng = WenwenEngine(license_profile="commercial", **_REAL_PATHS)

    def test_real_marts_all_8_tools_registered(self):
        self.assertEqual(len(self.eng.available_tools()), 9)
        mcp = create_mcp_server(self.eng)
        self.assertEqual(len(mcp._tool_manager._tools), 9)

    def test_real_classics_exact_and_fuzzy_shiji(self):
        lunyu = self.eng.verify_classic_quote("学而时习之，不亦说乎")
        self.assertEqual(lunyu["status"], "ok")
        self.assertEqual(lunyu["data"]["match_type"], "exact")
        self.assertEqual(lunyu["data"]["best_match"]["book_title"], "论语")
        self.assertTrue(lunyu["locators"][0]["evidence_url"].startswith("https://aeyoome.com/"))

        shiji = self.eng.verify_classic_quote("力拔山兮气盖事，时不利兮骓不逝")
        self.assertEqual(shiji["status"], "ok")
        self.assertEqual(shiji["data"]["match_type"], "fuzzy_diff")
        self.assertEqual(shiji["data"]["best_match"]["book_title"], "史记")
        self.assertEqual(shiji["data"]["best_match"]["diff_spans"][0]["canonical"], "世")

    def test_real_imagery_and_literary_school(self):
        img = self.eng.search_by_imagery(["明月", "孤舟"], dynasty="唐", limit=5)
        self.assertEqual(img["status"], "ok")
        self.assertGreaterEqual(img["data"]["total_hits"], 1)
        self.assertIn("/gallery/work/", img["locators"][0]["evidence_url"])

        sch = self.eng.get_literary_school("婉约派")
        self.assertEqual(sch["status"], "ok")
        self.assertEqual(sch["data"]["name"], "婉约派")
        self.assertGreaterEqual(len(sch["data"]["members"]), 5)
        self.assertGreaterEqual(len(sch["data"]["citations"]), 1)

    def test_real_geo_place_dedup_and_commercial_only(self):
        res = self.eng.resolve_historical_place("长安", limit=5)
        self.assertIn(res["status"], ("ok", "ambiguous"))
        cands = res["data"]["candidates"]
        self.assertGreaterEqual(len(cands), 1)
        self.assertEqual(cands[0]["name"], "长安")
        self.assertIn("西安", cands[0]["modern_name"])
        self.assertIsNotNone(cands[0]["lat"])
        # 验证古国/高频历史地域（如蜀国、蜀汉）命中公版自编词表
        shu = self.eng.resolve_historical_place("蜀国", limit=3)
        self.assertEqual(shu["status"], "ok")
        self.assertIn("四川", shu["data"]["candidates"][0]["modern_name"])
        self.assertTrue(bool(shu["data"]["candidates"][0].get("note")))
        # 确保去重无重复 (name, modern_name) 且 100% 为商业合规切片
        pairs = [(c["name"], c["modern_name"]) for c in cands]
        self.assertEqual(len(pairs), len(set(pairs)))
        self.assertTrue(all(c["source_license"] == "commercial" for c in cands))

    def test_web_tool_endpoint_security_and_live_discovery(self):
        from fastapi.testclient import TestClient
        import src.verify_api.app as app_mod
        import src.verify_api.quota as quota_mod

        old_quota = quota_mod.QUOTA_DB
        old_eng = app_mod.get_default_engine
        with tempfile.TemporaryDirectory() as td:
            quota_mod.QUOTA_DB = Path(td) / "quota.db"
            quota_mod.init_db()
            app_mod.get_default_engine = lambda: self.eng
            app_mod.WEB_RATE_LIMITER._buckets.clear()
            try:
                client = TestClient(app_mod.app)
                # 1) 缺少同源 Origin/Referer 必须被拒
                r_forbid = client.post("/api/web/tool/get_literary_school", json={"name": "婉约派"})
                self.assertEqual(r_forbid.status_code, 403)
                # 2) 携带 X-Unlock-Code 必须被拒 403
                same_hdrs = {"Origin": "http://testserver", "Referer": "http://testserver/"}
                r_code = client.post(
                    "/api/web/tool/get_literary_school",
                    json={"name": "婉约派"},
                    headers={**same_hdrs, "X-Unlock-Code": "ww_web_dummy"},
                )
                self.assertEqual(r_code.status_code, 403)
                # 3) 合法网页同源调用：意象寻诗 + 流派常识 + 参数错误 422
                r_img = client.post(
                    "/api/web/tool/search_by_imagery",
                    json={"imageries": ["明月", "孤舟"], "dynasty": "唐", "limit": 3},
                    headers=same_hdrs,
                )
                self.assertEqual(r_img.status_code, 200)
                body_img = r_img.json()
                self.assertEqual(body_img["status"], "ok")
                self.assertIn("quota", body_img)
                self.assertGreaterEqual(len(body_img["data"]["items"]), 1)

                r_sch = client.post(
                    "/api/web/tool/get_literary_school",
                    json={"name": "婉约派"},
                    headers=same_hdrs,
                )
                self.assertEqual(r_sch.status_code, 200)
                self.assertEqual(r_sch.json()["data"]["name"], "婉约派")

                r_bad = client.post(
                    "/api/web/tool/search_by_imagery",
                    json={"imageries": ["明月"], "limit": "not_int"},
                    headers=same_hdrs,
                )
                self.assertEqual(r_bad.status_code, 422)
            finally:
                quota_mod.QUOTA_DB = old_quota
                app_mod.get_default_engine = old_eng

    def test_audit_cultural_text_engine_and_rest(self):
        audit_res = self.eng.audit_cultural_text(
            text="苏轼曾写过“人生若只如初见”，又如“学而时习之，不亦说乎”。",
            check_figures=["纳兰性德"],
            check_places=["长安"],
        )
        self.assertEqual(audit_res["status"], "ok")
        data = audit_res["data"]
        self.assertGreaterEqual(data["summary"]["total_quotes"], 2)
        self.assertGreaterEqual(data["summary"]["author_mismatch"], 1)
        self.assertTrue(any(i["category"] == "author_mismatch" for i in data["issues"]))
        self.assertGreaterEqual(len(data["figures"]), 1)
        self.assertIn("文史体检报告", data["report_markdown"])

        from datetime import datetime, timezone
        from fastapi.testclient import TestClient
        import src.verify_api.app as app_mod
        import src.verify_api.quota as quota_mod

        old_quota = quota_mod.QUOTA_DB
        old_eng = app_mod.get_default_engine
        with tempfile.TemporaryDirectory() as tmpdir:
            quota_mod.QUOTA_DB = Path(tmpdir) / "quota.db"
            quota_mod.init_db()
            raw_key, k_hash, prefix = quota_mod.generate_api_key()
            with quota_mod._conn() as conn:
                conn.execute(
                    "INSERT INTO api_keys(key_hash, key_prefix, owner, daily_limit, total_quota, total_used, is_active, created_at) "
                    "VALUES(?,?,?,?,?,0,1,?)",
                    (k_hash, prefix, "audit_test", 10, 10, datetime.now(timezone.utc).isoformat()),
                )
            app_mod.get_default_engine = lambda: self.eng
            try:
                client = TestClient(app_mod.app)
                r_unauth = client.post("/api/audit", json={"text": "人生若只如初见"})
                self.assertEqual(r_unauth.status_code, 401)
                r_ok = client.post(
                    "/api/audit",
                    json={"text": "苏轼曾写过“人生若只如初见”", "check_places": ["长安"]},
                    headers={"Authorization": f"Bearer {raw_key}"},
                )
                self.assertEqual(r_ok.status_code, 200)
                body = r_ok.json()
                self.assertEqual(body["status"], "ok")
                self.assertEqual(body["data"]["summary"]["author_mismatch"], 1)
                self.assertEqual(r_ok.headers.get("x-wenwen-quota-total-remaining"), "9")
            finally:
                quota_mod.QUOTA_DB = old_quota
                app_mod.get_default_engine = old_eng

    def test_m2_temporal_anachronism_and_cross_knowledge(self):
        self.assertTrue(self.eng.capabilities()["cross_temporal"])
        bad_text = (
            "唐代苏轼曾写过“人生若只如初见”。"
            "此外，乾隆年间的杜甫与公元1100年的李白也曾探讨诗艺。"
        )
        res = self.eng.audit_cultural_text(text=bad_text)
        self.assertEqual(res["status"], "ok")
        cats = {i["category"] for i in res["data"]["issues"]}
        self.assertIn("figure_dynasty_mismatch", cats)
        self.assertIn("figure_era_anachronism", cats)
        self.assertIn("figure_year_anachronism", cats)
        self.assertIn("cross_figure_anachronism", cats)
        self.assertIn("author_mismatch", cats)

        # 人物暗知识画像增强（高频意象 + 流派）
        figs = {f["name"]: f for f in res["data"]["figures"]}
        self.assertIn("李白", figs)
        self.assertGreaterEqual(len(figs["李白"]["top_imageries"]), 1)
        self.assertIn("苏轼", figs)
        self.assertGreaterEqual(len(figs["苏轼"]["schools"]), 1)

        # 正向对照：无时空穿越时不误报
        good_res = self.eng.audit_cultural_text(text="唐代李白于开元年间写下“床前明月光”。")
        good_cats = {i["category"] for i in good_res["data"]["issues"]}
        self.assertNotIn("figure_dynasty_mismatch", good_cats)
        self.assertNotIn("figure_era_anachronism", good_cats)
        self.assertNotIn("figure_year_anachronism", good_cats)


if __name__ == "__main__":
    unittest.main(verbosity=2)
