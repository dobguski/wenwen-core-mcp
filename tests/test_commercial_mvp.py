"""最小商业闭环的离线单测：Web 口令生命周期、并发原子扣次、防套利、MCP 回补、额度头与清理。

运行：
    python tests/test_commercial_mvp.py
"""
import asyncio
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_TMP_DIR = tempfile.mkdtemp(prefix="wenwen_test_")
os.environ["WENWEN_QUOTA_DB"] = str(Path(_TMP_DIR) / "quota_test.db")
os.environ["WENWEN_TZ"] = "Asia/Shanghai"
os.environ["WENWEN_DAILY_LIMIT"] = "3"

from starlette.datastructures import Headers  # noqa: E402

from src.verify_api import app as verify_app  # noqa: E402
from src.verify_api import quota as q  # noqa: E402

_MWC_SPEC = importlib.util.spec_from_file_location(
    "manage_web_codes", ROOT / "scripts" / "manage_web_codes.py"
)
_mwc = importlib.util.module_from_spec(_MWC_SPEC)
_MWC_SPEC.loader.exec_module(_mwc)

_CLEANUP_SPEC = importlib.util.spec_from_file_location(
    "cleanup_quota", ROOT / "scripts" / "cleanup_quota.py"
)
_cleanup = importlib.util.module_from_spec(_CLEANUP_SPEC)
_CLEANUP_SPEC.loader.exec_module(_cleanup)


def _asgi_request(
    asgi_app,
    method: str,
    path: str,
    headers: dict[str, str] | None = None,
    body: bytes = b"",
    host: str = "wenwen.aeyoome.com",
    client_ip: str = "127.0.0.1",
) -> tuple[int, dict[str, list[str]], bytes]:
    """零外部依赖的纯 ASGI 同步调用器，完整覆盖中间件与路由链。"""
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
        "client": (client_ip, 50000),
        "server": (host, 80),
    }

    sent_body = False

    async def receive():
        nonlocal sent_body
        if not sent_body:
            sent_body = True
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
                kl = k.decode("latin1").lower()
                resp_headers.setdefault(kl, []).append(v.decode("latin1"))
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    asyncio.run(asgi_app(scope, receive, send))
    return status_code, resp_headers, b"".join(chunks)


def _insert_code(
    raw_code: str,
    owner: str = "tester",
    expires_at: str | None = None,
    active: int = 1,
    duration_days: int = 0,
    first_used_at: str | None = None,
    daily_limit: int = 50,
) -> None:
    with q._conn() as conn:
        conn.execute(
            """
            INSERT INTO web_codes(
                code_hash, code_prefix, owner, expires_at, duration_days,
                first_used_at, daily_limit, is_active, created_at
            )
            VALUES(?,?,?,?,?,?,?,?,?)
            """,
            (
                q.hash_api_key(raw_code),
                f"{raw_code[:14]}...",
                owner,
                expires_at,
                duration_days,
                first_used_at,
                daily_limit,
                active,
                datetime.now(timezone.utc).isoformat(),
            ),
        )


def _insert_api_key(
    owner: str = "tester",
    daily_limit: int = 100,
    total_quota: int = 100,
    active: int = 1,
) -> tuple[str, str, str]:
    raw, k_hash, prefix = q.generate_api_key()
    with q._conn() as conn:
        conn.execute(
            """
            INSERT INTO api_keys(
                key_hash, key_prefix, owner, daily_limit, total_quota,
                total_used, is_active, created_at
            ) VALUES(?,?,?,?,?,0,?,?)
            """,
            (k_hash, prefix, owner, daily_limit, total_quota, active, datetime.now(timezone.utc).isoformat()),
        )
    return raw, k_hash, prefix


def _fake_verify_quote(quote: str, claimed_author=None, claimed_title=None, top_k: int = 3):
    return {
        "status": "ok",
        "data": {
            "match_type": "exact",
            "input_quote": quote,
            "best_match": {
                "title": "静夜思",
                "author": "李白",
                "dynasty": "唐",
                "canonical_segment": quote,
                "similarity": 1.0,
                "diff_spans": [],
                "author_check": "matched" if claimed_author == "李白" else "unchecked",
                "claimed_author": claimed_author,
            },
            "alternatives": [],
        },
        "locators": [
            {"db": "wenwen_mart_a.db", "table": "works", "record_id": "1", "source_label": "《静夜思》·李白", "excerpt": quote}
        ],
        "coverage_warning": [],
        "meta": {"query_mode": "deterministic_readonly", "db_snapshot": "test", "latency_ms": 1.2},
    }


class WebCodeTests(unittest.TestCase):
    def setUp(self):
        q.init_db()
        with q._conn() as conn:
            conn.execute("DELETE FROM web_codes")
            conn.execute("DELETE FROM web_code_usage")

    def test_valid_code_and_usage(self):
        raw, _, _ = q.generate_web_code()
        _insert_code(raw, owner="buyer_a")
        first = q.validate_web_code(raw, record_usage=True)
        self.assertTrue(first["allowed"])
        self.assertEqual(first["owner"], "buyer_a")
        self.assertEqual(first["today_used"], 1)

        # 验证小写粘贴也能归一化匹配
        second = q.validate_web_code(raw.lower(), record_usage=True)
        self.assertTrue(second["allowed"])
        self.assertEqual(second["today_used"], 2)

    def test_unknown_code(self):
        result = q.validate_web_code("ww_web_TEST_NOT_A_REAL_CODE")
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "not_found")

    def test_expired_code(self):
        raw, _, _ = q.generate_web_code()
        expired = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        _insert_code(raw, expires_at=expired)
        result = q.validate_web_code(raw)
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "expired")

    def test_revoked_code(self):
        raw, _, _ = q.generate_web_code()
        _insert_code(raw, active=0)
        result = q.validate_web_code(raw)
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "revoked")

    def test_permanent_code(self):
        raw, _, _ = q.generate_web_code()
        _insert_code(raw, expires_at=None)
        self.assertTrue(q.validate_web_code(raw)["allowed"])

    def test_parse_expiry(self):
        parsed = q._parse_expiry("2026-01-01T00:00:00+00:00")
        self.assertIsNotNone(parsed)
        self.assertIsNone(q._parse_expiry("not-a-date"))
        self.assertIsNone(q._parse_expiry(None))

    def test_prepaid_card_activates_on_first_use(self):
        raw, _, _ = q.generate_web_code()
        _insert_code(raw, duration_days=30)
        result = q.validate_web_code(raw, record_usage=True)
        self.assertTrue(result["allowed"])
        with q._conn() as conn:
            row = conn.execute(
                "SELECT first_used_at, expires_at FROM web_codes WHERE code_hash = ?",
                (q.hash_api_key(raw),),
            ).fetchone()
        self.assertIsNotNone(row["first_used_at"])
        self.assertIsNotNone(row["expires_at"])
        first = row["first_used_at"]
        first_dt = datetime.fromisoformat(first)
        exp_dt = datetime.fromisoformat(row["expires_at"])
        self.assertAlmostEqual((exp_dt - first_dt).total_seconds(), 30 * 86400, delta=5)

        q.validate_web_code(raw, record_usage=True)
        with q._conn() as conn:
            again = conn.execute(
                "SELECT first_used_at FROM web_codes WHERE code_hash = ?",
                (q.hash_api_key(raw),),
            ).fetchone()
        self.assertEqual(again["first_used_at"], first)

    def test_read_only_validation_does_not_activate(self):
        raw, _, _ = q.generate_web_code()
        _insert_code(raw, duration_days=30)
        self.assertTrue(q.validate_web_code(raw, record_usage=False)["allowed"])
        with q._conn() as conn:
            row = conn.execute(
                "SELECT first_used_at, expires_at FROM web_codes WHERE code_hash = ?",
                (q.hash_api_key(raw),),
            ).fetchone()
        self.assertIsNone(row["first_used_at"])
        self.assertIsNone(row["expires_at"])

    def test_daily_limit(self):
        raw, _, _ = q.generate_web_code()
        _insert_code(raw, daily_limit=1)
        self.assertTrue(q.validate_web_code(raw, record_usage=True)["allowed"])
        second = q.validate_web_code(raw, record_usage=True)
        self.assertFalse(second["allowed"])
        self.assertEqual(second["reason"], "daily_limit")

    def test_concurrent_web_code_no_overdraw(self):
        raw, _, _ = q.generate_web_code()
        _insert_code(raw, daily_limit=2, duration_days=30)

        def _hit(_):
            return q.validate_web_code(raw, record_usage=True)["allowed"]

        with ThreadPoolExecutor(max_workers=10) as ex:
            results = list(ex.map(_hit, range(10)))

        self.assertEqual(sum(1 for ok in results if ok), 2)
        with q._conn() as conn:
            cnt = conn.execute(
                "SELECT count FROM web_code_usage WHERE day = ? AND code_hash = ?",
                (q._today(), q.hash_api_key(raw)),
            ).fetchone()["count"]
        self.assertEqual(cnt, 2)


class ClientIpTests(unittest.TestCase):
    def _request(self, headers: dict, host: str = "10.0.0.1"):
        return SimpleNamespace(headers=Headers(headers), client=SimpleNamespace(host=host))

    def test_x_real_ip_wins(self):
        req = self._request({"x-real-ip": "1.2.3.4", "x-forwarded-for": "9.9.9.9, 5.6.7.8"})
        self.assertEqual(q.get_client_ip(req), "1.2.3.4")

    def test_xff_last_hop(self):
        req = self._request({"x-forwarded-for": "9.9.9.9, 5.6.7.8"})
        self.assertEqual(q.get_client_ip(req), "5.6.7.8")

    def test_fallback_client_host(self):
        req = self._request({}, host="10.1.2.3")
        self.assertEqual(q.get_client_ip(req), "10.1.2.3")

    def test_xff_empty_tail_falls_back(self):
        req = self._request({"x-forwarded-for": "1.2.3.4, "}, host="10.1.2.3")
        self.assertEqual(q.get_client_ip(req), "10.1.2.3")

    def test_trust_proxy_off_uses_client_host(self):
        req = self._request({"x-real-ip": "1.2.3.4"}, host="10.0.0.5")
        with mock.patch.object(q, "TRUST_PROXY", False):
            self.assertEqual(q.get_client_ip(req), "10.0.0.5")

    def test_invalid_forwarded_ip_falls_back(self):
        req = self._request(
            {"x-real-ip": "not-an-ip", "x-forwarded-for": "also-not-ip"},
            host="10.0.0.6",
        )
        self.assertEqual(q.get_client_ip(req), "10.0.0.6")


class ApiKeyQuotaTests(unittest.TestCase):
    def setUp(self):
        q.init_db()
        with q._conn() as conn:
            conn.execute("DELETE FROM api_keys")
            conn.execute("DELETE FROM api_key_daily_usage")
            conn.execute("DELETE FROM mcp_audit_log")

    def test_preview_respects_total_quota(self):
        raw, _, _ = _insert_api_key(daily_limit=100, total_quota=1)
        self.assertTrue(q.check_api_key_quota(raw, 1)["allowed"])
        self.assertFalse(q.check_api_key_quota(raw, 2)["allowed"])

    def test_preview_daily_and_revoked(self):
        raw, code_hash, _ = _insert_api_key(daily_limit=1, total_quota=-1)
        self.assertTrue(q.check_api_key_quota(raw, 1)["allowed"])
        self.assertFalse(q.check_api_key_quota(raw, 2)["allowed"])

        with q._conn() as conn:
            conn.execute("UPDATE api_keys SET is_active=0 WHERE key_hash=?", (code_hash,))
        revoked = q.check_api_key_quota(raw, 1)
        self.assertFalse(revoked["allowed"])
        self.assertEqual(revoked["code"], 403)

    def test_concurrent_api_key_no_overdraw(self):
        raw, code_hash, _ = _insert_api_key(daily_limit=100, total_quota=3)

        def _hit(_):
            return q.reserve_api_key_batch(raw, ["verify_quote"], rpc_method="tools/call")["allowed"]

        with ThreadPoolExecutor(max_workers=10) as ex:
            results = list(ex.map(_hit, range(10)))

        self.assertEqual(sum(1 for ok in results if ok), 3)
        self.assertEqual(sum(1 for ok in results if not ok), 7)
        with q._conn() as conn:
            used = conn.execute("SELECT total_used FROM api_keys WHERE key_hash=?", (code_hash,)).fetchone()["total_used"]
        self.assertEqual(used, 3)


class HttpAndMcpSecurityTests(unittest.TestCase):
    def setUp(self):
        q.init_db()
        verify_app.WEB_RATE_LIMITER.reset()
        verify_app.MCP_DISCOVERY_RATE_LIMITER.reset()
        with q._conn() as conn:
            conn.execute("DELETE FROM ip_quota")
            conn.execute("DELETE FROM api_keys")
            conn.execute("DELETE FROM api_key_daily_usage")
            conn.execute("DELETE FROM mcp_audit_log")
            conn.execute("DELETE FROM web_codes")
            conn.execute("DELETE FROM web_code_usage")

    def test_web_code_blocked_on_rest_verify(self):
        raw_web, _, _ = q.generate_web_code()
        _insert_code(raw_web, owner="buyer_web", duration_days=30, daily_limit=50)
        payload = json.dumps({"text": "李白写过“床前明月光”"}).encode("utf-8")

        status, _, body = _asgi_request(
            verify_app.app,
            "POST",
            "/api/verify",
            headers={"content-type": "application/json", "x-unlock-code": raw_web},
            body=payload,
        )
        self.assertEqual(status, 403)
        self.assertIn("网页口令仅限网页端使用", body.decode("utf-8"))

        # 确保未激活且未扣次
        with q._conn() as conn:
            row = conn.execute(
                "SELECT first_used_at FROM web_codes WHERE code_hash=?", (q.hash_api_key(raw_web),)
            ).fetchone()
            ip_cnt = conn.execute("SELECT COUNT(*) FROM ip_quota").fetchone()[0]
        self.assertIsNone(row["first_used_at"])
        self.assertEqual(ip_cnt, 0)

    def test_web_verify_origin_session_cookie_and_no_code_owner(self):
        raw_web, _, _ = q.generate_web_code()
        _insert_code(raw_web, owner="secret_buyer_name", duration_days=30, daily_limit=50)
        payload = json.dumps({"text": "李白写过“床前明月光”"}).encode("utf-8")

        # 1. 无 Origin/Referer 拒绝
        st_no_origin, _, _ = _asgi_request(
            verify_app.app,
            "POST",
            "/api/web/verify",
            headers={"content-type": "application/json"},
            body=payload,
        )
        self.assertEqual(st_no_origin, 403)

        # 2. 跨源 Origin 拒绝
        st_bad_origin, _, _ = _asgi_request(
            verify_app.app,
            "POST",
            "/api/web/verify",
            headers={"content-type": "application/json", "origin": "https://evil.example.com"},
            body=payload,
        )
        self.assertEqual(st_bad_origin, 403)

        # 3. 合法同源换取 HttpOnly 会话 Cookie（且不提前激活预制卡）
        st_sess, hdr_sess, _ = _asgi_request(
            verify_app.app,
            "POST",
            "/api/web/session",
            headers={
                "content-type": "application/json",
                "origin": "http://wenwen.aeyoome.com",
                "sec-fetch-site": "same-origin",
            },
            body=json.dumps({"code": raw_web}).encode("utf-8"),
        )
        self.assertEqual(st_sess, 200)
        set_cookies = hdr_sess.get("set-cookie", [])
        self.assertTrue(set_cookies)
        cookie_line = set_cookies[0]
        self.assertIn("HttpOnly", cookie_line)
        self.assertIn("samesite=strict", cookie_line.lower())
        cookie_pair = cookie_line.split(";", 1)[0]

        with q._conn() as conn:
            pre_row = conn.execute(
                "SELECT first_used_at FROM web_codes WHERE code_hash=?", (q.hash_api_key(raw_web),)
            ).fetchone()
        self.assertIsNone(pre_row["first_used_at"])

        # 4. 携带 HttpOnly Cookie 调用 /api/web/verify：成功激活且绝不返回 code_owner
        with mock.patch.object(verify_app, "verify_quote", side_effect=_fake_verify_quote):
            st_ok, _, body_ok = _asgi_request(
                verify_app.app,
                "POST",
                "/api/web/verify",
                headers={
                    "content-type": "application/json",
                    "origin": "http://wenwen.aeyoome.com",
                    "sec-fetch-site": "same-origin",
                    "cookie": cookie_pair,
                },
                body=payload,
            )
        self.assertEqual(st_ok, 200)
        data = json.loads(body_ok.decode("utf-8"))
        self.assertTrue(data["quota"]["unlocked"])
        self.assertNotIn("code_owner", data["quota"])
        self.assertNotIn("secret_buyer_name", body_ok.decode("utf-8"))

        # 5. 验证滑动窗口限频（6次/分，第7次 429）
        with mock.patch.object(verify_app, "verify_quote", side_effect=_fake_verify_quote):
            statuses = []
            for _ in range(6):
                st, _, _ = _asgi_request(
                    verify_app.app,
                    "POST",
                    "/api/web/verify",
                    headers={
                        "content-type": "application/json",
                        "origin": "http://wenwen.aeyoome.com",
                        "sec-fetch-site": "same-origin",
                        "cookie": cookie_pair,
                    },
                    body=payload,
                )
                statuses.append(st)
        self.assertEqual(statuses[:5], [200, 200, 200, 200, 200])
        self.assertEqual(statuses[5], 429)

    def test_mcp_downstream_error_refunds_quota(self):
        raw_key, key_hash, _ = _insert_api_key(daily_limit=100, total_quota=10)
        call_body = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "verify_quote", "arguments": {"quote": "床前明月光"}},
            }
        ).encode("utf-8")

        async def _downstream_500(scope, receive, send):
            await send({"type": "http.response.start", "status": 500, "headers": [(b"content-type", b"application/json")]})
            await send({"type": "http.response.body", "body": b'{"error":"boom"}', "more_body": False})

        mw_500 = verify_app.MCPAuthMiddleware(_downstream_500)
        st, hdrs, _ = _asgi_request(
            mw_500,
            "POST",
            "/mcp",
            headers={"content-type": "application/json", "authorization": f"Bearer {raw_key}"},
            body=call_body,
        )
        self.assertEqual(st, 500)
        self.assertIn("x-wenwen-quota-daily-used", hdrs)

        with q._conn() as conn:
            used = conn.execute("SELECT total_used FROM api_keys WHERE key_hash=?", (key_hash,)).fetchone()["total_used"]
            day_used = conn.execute(
                "SELECT count FROM api_key_daily_usage WHERE day=? AND key_hash=?", (q._today(), key_hash)
            ).fetchone()["count"]
            audit = conn.execute(
                "SELECT status FROM mcp_audit_log ORDER BY id DESC LIMIT 1"
            ).fetchone()["status"]
        self.assertEqual(used, 0)
        self.assertEqual(day_used, 0)
        self.assertEqual(audit, "refunded_error")

        # 测试工具返回 isError: true 时同样自动回补
        async def _downstream_is_error(scope, receive, send):
            resp = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"isError": True, "content": []}}).encode("utf-8")
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
            await send({"type": "http.response.body", "body": resp, "more_body": False})

        mw_err = verify_app.MCPAuthMiddleware(_downstream_is_error)
        st2, _, _ = _asgi_request(
            mw_err,
            "POST",
            "/mcp",
            headers={"content-type": "application/json", "authorization": f"Bearer {raw_key}"},
            body=call_body,
        )
        self.assertEqual(st2, 200)
        with q._conn() as conn:
            used2 = conn.execute("SELECT total_used FROM api_keys WHERE key_hash=?", (key_hash,)).fetchone()["total_used"]
        self.assertEqual(used2, 0)

        # 测试下游 HTTP 400 传输错误（如缺 Mcp-Session-Id）同样自动回补
        async def _downstream_400(scope, receive, send):
            await send({"type": "http.response.start", "status": 400, "headers": [(b"content-type", b"text/plain")]})
            await send({"type": "http.response.body", "body": b"Bad Request: Missing session ID", "more_body": False})

        mw_400 = verify_app.MCPAuthMiddleware(_downstream_400)
        st3, _, _ = _asgi_request(
            mw_400,
            "POST",
            "/mcp",
            headers={"content-type": "application/json", "authorization": f"Bearer {raw_key}"},
            body=call_body,
        )
        self.assertEqual(st3, 400)
        with q._conn() as conn:
            used3 = conn.execute("SELECT total_used FROM api_keys WHERE key_hash=?", (key_hash,)).fetchone()["total_used"]
        self.assertEqual(used3, 0)

    def test_mcp_anonymous_discovery_and_rate_limit(self):
        async def _downstream_ok(scope, receive, send):
            resp = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"ok": True}}).encode("utf-8")
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
            await send({"type": "http.response.body", "body": resp, "more_body": False})

        mw = verify_app.MCPAuthMiddleware(_downstream_ok)

        for method in ("initialize", "notifications/initialized", "tools/list", "ping"):
            body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method}).encode("utf-8")
            st, _, _ = _asgi_request(mw, "POST", "/mcp", headers={"content-type": "application/json"}, body=body)
            self.assertEqual(st, 200, msg=f"anonymous {method} should succeed")

        # 匿名调用 tools/call、resources/list、混合批处理及非法 JSON 仍返回 401
        blocked_bodies = [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "verify_quote"}}).encode("utf-8"),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "resources/list"}).encode("utf-8"),
            json.dumps([
                {"jsonrpc": "2.0", "id": 1, "method": "initialize"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "verify_quote"}},
            ]).encode("utf-8"),
            b"{bad json",
        ]
        for b in blocked_bodies:
            st_blk, _, _ = _asgi_request(mw, "POST", "/mcp", headers={"content-type": "application/json"}, body=b)
            self.assertEqual(st_blk, 401)

        # 携带无效密钥即使请求 initialize 也应拒绝
        init_body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}).encode("utf-8")
        st_bad_key, _, _ = _asgi_request(
            mw,
            "POST",
            "/mcp",
            headers={"content-type": "application/json", "authorization": "Bearer ww_live_invalid"},
            body=init_body,
        )
        self.assertEqual(st_bad_key, 401)

        # 匿名发现接口限频（超过 30 次/分返回 429）
        verify_app.MCP_DISCOVERY_RATE_LIMITER.reset()
        statuses = []
        for _ in range(verify_app.MCP_DISCOVERY_RATE_LIMIT_PER_MIN + 1):
            st_rl, _, _ = _asgi_request(
                mw,
                "POST",
                "/mcp",
                headers={"content-type": "application/json"},
                body=init_body,
                client_ip="198.51.100.42",
            )
            statuses.append(st_rl)
        self.assertTrue(all(s == 200 for s in statuses[:-1]))
        self.assertEqual(statuses[-1], 429)

    def test_web_session_login_rate_limit(self):
        statuses = []
        for i in range(11):
            st, _, _ = _asgi_request(
                verify_app.app,
                "POST",
                "/api/web/session",
                headers={
                    "content-type": "application/json",
                    "origin": "http://wenwen.aeyoome.com",
                    "sec-fetch-site": "same-origin",
                },
                body=json.dumps({"code": f"ww_web_BADCODE{i:08d}"}).encode("utf-8"),
                client_ip="10.9.9.9",
            )
            statuses.append(st)
        self.assertEqual(statuses[:10], [401] * 10)
        self.assertEqual(statuses[10], 429)

    def test_quota_response_headers_present(self):
        raw_key, _, _ = _insert_api_key(daily_limit=50, total_quota=100)
        payload = json.dumps({"text": "李白写过“床前明月光”"}).encode("utf-8")

        with mock.patch.object(verify_app, "verify_quote", side_effect=_fake_verify_quote):
            st, hdrs, _ = _asgi_request(
                verify_app.app,
                "POST",
                "/api/verify",
                headers={"content-type": "application/json", "authorization": f"Bearer {raw_key}"},
                body=payload,
            )
        self.assertEqual(st, 200)
        self.assertEqual(hdrs.get("x-wenwen-quota-daily-used"), ["1"])
        self.assertEqual(hdrs.get("x-wenwen-quota-daily-limit"), ["50"])
        self.assertEqual(hdrs.get("x-wenwen-quota-total-remaining"), ["99"])

        # MCP tools/call 响应头同样包含 3 项额度头
        async def _downstream_ok(scope, receive, send):
            resp = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "ok"}]}}).encode("utf-8")
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
            await send({"type": "http.response.body", "body": resp, "more_body": False})

        mw_ok = verify_app.MCPAuthMiddleware(_downstream_ok)
        call_body = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "verify_quote", "arguments": {"quote": "床前明月光"}},
            }
        ).encode("utf-8")
        st_m, hdrs_m, _ = _asgi_request(
            mw_ok,
            "POST",
            "/mcp",
            headers={"content-type": "application/json", "authorization": f"Bearer {raw_key}"},
            body=call_body,
        )
        self.assertEqual(st_m, 200)
        self.assertEqual(hdrs_m.get("x-wenwen-quota-daily-used"), ["2"])
        self.assertEqual(hdrs_m.get("x-wenwen-quota-daily-limit"), ["50"])
        self.assertEqual(hdrs_m.get("x-wenwen-quota-total-remaining"), ["98"])

    def test_privacy_and_terms_routes_return_html(self):
        st_p, _, body_p = _asgi_request(verify_app.app, "GET", "/privacy")
        st_t, _, body_t = _asgi_request(verify_app.app, "GET", "/terms")
        self.assertEqual(st_p, 200)
        self.assertEqual(st_t, 200)
        self.assertIn("隐私政策", body_p.decode("utf-8"))
        self.assertIn("服务条款", body_t.decode("utf-8"))

    def test_alipay_qr_asset_config_and_static_links(self):
        st_qr, hdrs_qr, body_qr = _asgi_request(verify_app.app, "GET", "/alipay-qr.jpg")
        self.assertEqual(st_qr, 200)
        self.assertIn("image/jpeg", hdrs_qr.get("content-type", [""])[0])
        self.assertTrue(body_qr.startswith(b"\xff\xd8"))

        with mock.patch.dict(os.environ, {"WENWEN_BUY_URL": ""}, clear=False):
            st_cfg, _, body_cfg = _asgi_request(verify_app.app, "GET", "/api/config")
        self.assertEqual(st_cfg, 200)
        cfg = json.loads(body_cfg.decode("utf-8"))
        self.assertEqual(cfg.get("buy_url"), "https://afdian.com/a/wenwenMCP?tab=shop")
        self.assertEqual(cfg.get("alipay_qr_url"), "/alipay-qr.jpg")

        # 兼容旧环境未带 ?tab=shop 的爱发电主页配置，自动规范为商品页直链
        with mock.patch.dict(os.environ, {"WENWEN_BUY_URL": "https://afdian.com/a/wenwenMCP"}, clear=False):
            st_cfg2, _, body_cfg2 = _asgi_request(verify_app.app, "GET", "/api/config")
        self.assertEqual(st_cfg2, 200)
        self.assertEqual(json.loads(body_cfg2.decode("utf-8")).get("buy_url"), "https://afdian.com/a/wenwenMCP?tab=shop")

        st_index, _, body_index = _asgi_request(verify_app.app, "GET", "/")
        self.assertEqual(st_index, 200)
        html = body_index.decode("utf-8")
        self.assertIn("https://afdian.com/a/wenwenMCP?tab=shop", html)
        self.assertIn("https://github.com/dobguski/wenwen-core-mcp", html)
        self.assertIn("ww-footer-pay-link", html)
        self.assertNotIn("认证通过后将开放自助商品", html)


class CleanupQuotaTests(unittest.TestCase):
    def setUp(self):
        q.init_db()
        with q._conn() as conn:
            conn.execute("DELETE FROM ip_quota")
            conn.execute("DELETE FROM mcp_audit_log")
            conn.execute("DELETE FROM api_key_daily_usage")
            conn.execute("DELETE FROM web_code_usage")
            conn.execute("DELETE FROM api_keys")
            conn.execute("DELETE FROM web_codes")

    def test_cleanup_quota_prunes_expired(self):
        raw_key, key_hash, prefix = _insert_api_key(owner="keep_me")
        raw_web, _, _ = q.generate_web_code()
        _insert_code(raw_web, owner="keep_web")
        web_hash = q.hash_api_key(raw_web)

        today = q._today()
        old_day_120 = (datetime.now(q.WENWEN_TZ).date() - timedelta(days=120)).isoformat()
        old_day_400 = (datetime.now(q.WENWEN_TZ).date() - timedelta(days=400)).isoformat()
        old_ts_200 = (datetime.now(timezone.utc) - timedelta(days=200)).isoformat()
        now_ts = datetime.now(timezone.utc).isoformat()

        with q._conn() as conn:
            conn.execute("INSERT INTO ip_quota(day, ip, count) VALUES(?,?,1)", (old_day_120, "1.1.1.1"))
            conn.execute("INSERT INTO ip_quota(day, ip, count) VALUES(?,?,1)", (today, "2.2.2.2"))
            conn.execute(
                "INSERT INTO mcp_audit_log(ts, key_prefix, rpc_method, tool_name, status) VALUES(?,?,?,?,?)",
                (old_ts_200, prefix, "tools/call", "verify_quote", "ok"),
            )
            conn.execute(
                "INSERT INTO mcp_audit_log(ts, key_prefix, rpc_method, tool_name, status) VALUES(?,?,?,?,?)",
                (now_ts, prefix, "tools/call", "verify_quote", "ok"),
            )
            conn.execute("INSERT INTO api_key_daily_usage(day, key_hash, count) VALUES(?,?,3)", (old_day_400, key_hash))
            conn.execute("INSERT INTO api_key_daily_usage(day, key_hash, count) VALUES(?,?,2)", (today, key_hash))
            conn.execute("INSERT INTO web_code_usage(day, code_hash, count) VALUES(?,?,4)", (old_day_400, web_hash))
            conn.execute("INSERT INTO web_code_usage(day, code_hash, count) VALUES(?,?,1)", (today, web_hash))

        pruned = _cleanup.prune_expired_records(ip_days=90, audit_days=180, usage_days=365, dry_run=False)
        self.assertEqual(
            pruned,
            {"ip_quota": 1, "mcp_audit_log": 1, "api_key_daily_usage": 1, "web_code_usage": 1},
        )

        with q._conn() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM ip_quota").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM mcp_audit_log").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM api_key_daily_usage").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM web_code_usage").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM api_keys").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM web_codes").fetchone()[0], 1)


class ExtendActionTests(unittest.TestCase):
    def _row(self, expires_at=None, duration_days=0, first_used_at=None):
        return {
            "expires_at": expires_at,
            "duration_days": duration_days,
            "first_used_at": first_used_at,
        }

    def test_legacy_fixed_expiry_extends_from_now(self):
        now = datetime.now(timezone.utc)
        old = (now - timedelta(days=10)).isoformat()
        kind, value = _mwc._extend_action(self._row(expires_at=old), 30, now)
        self.assertEqual(kind, "expires")
        self.assertGreater(datetime.fromisoformat(value), now)

    def test_unactivated_duration_adds_days(self):
        kind, value = _mwc._extend_action(self._row(duration_days=30), 30, datetime.now(timezone.utc))
        self.assertEqual((kind, value), ("duration", 60))

    def test_permanent_cards_noop(self):
        now = datetime.now(timezone.utc)
        for row in (self._row(), self._row(first_used_at=now.isoformat())):
            kind, value = _mwc._extend_action(row, 30, now)
            self.assertEqual((kind, value), ("noop", None))


class TimezoneTests(unittest.TestCase):
    def test_today_uses_business_timezone(self):
        expected = datetime.now(q.WENWEN_TZ).date().isoformat()
        # 极小概率跨午夜时秒级不一致，测试会重取一次
        self.assertIn(q._today(), {expected, datetime.now(q.WENWEN_TZ).date().isoformat()})


if __name__ == "__main__":
    unittest.main(verbosity=2)
