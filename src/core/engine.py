"""共享无状态只读文化检索引擎（WenwenEngine）。

设计目标（一核两面）：
- 对外商业站（wenwen.aeyoome.com，license_profile="commercial"）与母站公益问答（aeyoome.com/ask-v3，
  license_profile="academic_nc"）共用同一只读引擎与统一证据信封（含 anchor_ref + evidence_url）；
- 支持优雅降级：未配置 Stage 2 扩展集市环境变量时，保持 4 个核心诗文/人物工具基线 100% 不变；
  配置对应集市后自动解锁典籍原句（P0-2）、意象流派（P1-1）、古今地名（P1-2）工具。
"""
from __future__ import annotations

import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional

from .db import (
    DB_SNAPSHOT_VERSION,
    POEMS_DB_PATH,
    WORKS_DB_PATH,
    active_db_label,
    build_locator,
    make_response,
    readonly_conn,
    resolve_hub_base_url,
)
from .quotes import (
    TRIGRAM_DB_PATH,
    _clean_text,
    _compute_diff_spans,
    _extract_anchors,
    _extract_best_window,
    _extract_clauses,
    _to_simp,
    verify_quote as _verify_quote,
)
from .tools import (
    check_entity_ambiguity as _check_entity_ambiguity,
    get_person_profile as _get_person_profile,
    search_works as _search_works,
)
from .temporal import (
    _parse_int_year,
    check_figure_temporal_conflicts,
    enrich_figure_cross_knowledge,
    extract_temporal_bindings,
)

VALID_LICENSE_PROFILES = {"commercial", "academic_nc"}
CORE_TOOLS = (
    "verify_quote",
    "search_works",
    "get_person_profile",
    "check_entity_ambiguity",
    "audit_cultural_text",
)


_QUOTE_PATTERN = re.compile(
    r"(?:(?P<author>[\u4e00-\u9fa5]{2,4}?)(?:曾说过|曾说|说过|说|曾写过|写过|写道|云|诗云|词云|曾写|的《[^》]+》中写道|的))?"
    r"(?:"
    r"“(?P<q1>[^”]{4,80})”|"
    r"‘(?P<q2>[^’]{4,80})’|"
    r"「(?P<q3>[^」]{4,80})」|"
    r"『(?P<q4>[^』]{4,80})』|"
    r"\"(?P<q5>[^\"]{4,80})\"|"
    r"'(?P<q6>[^']{4,80})'"
    r")"
)
_STOP_AUTHORS = {"有人", "古人", "俗话", "成语", "诗句", "名言", "曾经", "写道", "其中", "所谓"}


def extract_quotes_from_text(text: str, max_quotes: int = 20) -> list[tuple[str, str | None]]:
    """从长文中抽取引号引文及前文声称作者（去重、限流）。"""
    extracted: list[tuple[str, str | None]] = []
    seen_quotes: set[str] = set()
    for m in _QUOTE_PATTERN.finditer(text):
        if len(extracted) >= max_quotes:
            break
        quote = next((m.group(k) for k in ("q1", "q2", "q3", "q4", "q5", "q6") if m.group(k)), "").strip()
        if not quote or quote in seen_quotes:
            continue
        seen_quotes.add(quote)
        author = m.group("author")
        if author in _STOP_AUTHORS:
            author = None
        extracted.append((quote, author))

    if not extracted and len(text) <= 80:
        pm = re.match(
            r"^(?P<author>[\u4e00-\u9fa5]{2,4}?)(?:的诗句|的词句|的名句|的诗|的词|写过|写道|曾说|说过|说|云|的)[，,：:\s]*",
            text,
        )
        author = pm.group("author") if pm and pm.group("author") not in _STOP_AUTHORS else None
        clean_q = text[pm.end():].strip() if pm else text
        if clean_q:
            extracted.append((clean_q, author))
    return extracted


def _opt_path(explicit: str | Path | None, env_name: str, fallback: str | Path | None = None) -> Path | None:
    if explicit is not None:
        raw = str(explicit).strip()
        return Path(raw) if raw else None
    env_val = os.getenv(env_name, "").strip()
    if env_val:
        return Path(env_val)
    if fallback is not None and str(fallback).strip():
        return Path(str(fallback).strip())
    return None


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    try:
        return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    except sqlite3.OperationalError:
        return set()


def _existing_tables(conn: sqlite3.Connection) -> set[str]:
    return {
        r[0]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')").fetchall()
    }


def _pick_first(candidates: list[str], available: set[str]) -> Optional[str]:
    for name in candidates:
        if name in available:
            return name
    return None


class WenwenEngine:
    """无状态、确定性只读文化检索门面。"""

    def __init__(
        self,
        *,
        mart_db: str | Path | None = None,
        works_db: str | Path | None = None,
        poems_db: str | Path | None = None,
        trigram_db: str | Path | None = None,
        classics_mart_db: str | Path | None = None,
        classics_trigram_db: str | Path | None = None,
        imagery_mart_db: str | Path | None = None,
        geo_mart_db: str | Path | None = None,
        cross_mart_db: str | Path | None = None,
        semantic_dir: str | Path | None = None,
        license_profile: str = "commercial",
        hub_base_url: str | None = None,
        snapshot_version: str | None = None,
    ) -> None:
        if license_profile not in VALID_LICENSE_PROFILES:
            raise ValueError(f"不支持的 license_profile: {license_profile!r}，可选 {sorted(VALID_LICENSE_PROFILES)}")

        self.license_profile = license_profile
        self.hub_base_url = resolve_hub_base_url(hub_base_url)
        self.snapshot_version = snapshot_version or os.getenv("DB_SNAPSHOT_VERSION", DB_SNAPSHOT_VERSION)

        self.mart_db = _opt_path(mart_db, "WENWEN_MART_DB")
        self.mart_mode = self.mart_db is not None
        if self.mart_mode:
            self.works_db = self.mart_db
            self.poems_db = self.mart_db
        elif self.license_profile == "commercial" and works_db is None and not os.getenv("WORKS_DB_PATH", "").strip():
            # 商业模式未配 WENWEN_MART_DB 且未显式指定 WORKS_DB_PATH 时，禁止静默回退到混合源 works.db
            self.works_db = None
            self.poems_db = None
        else:
            self.works_db = _opt_path(works_db, "WORKS_DB_PATH", WORKS_DB_PATH)
            self.poems_db = _opt_path(poems_db, "POEMS_DB_PATH", POEMS_DB_PATH)

        self.trigram_db = _opt_path(trigram_db, "WENWEN_TRIGRAM_DB", TRIGRAM_DB_PATH)
        self.classics_mart_db = _opt_path(classics_mart_db, "WENWEN_CLASSICS_MART_DB")
        self.classics_trigram_db = _opt_path(classics_trigram_db, "WENWEN_CLASSICS_TRIGRAM_DB")
        self.imagery_mart_db = _opt_path(imagery_mart_db, "WENWEN_IMAGERY_MART_DB")
        self.geo_mart_db = _opt_path(geo_mart_db, "WENWEN_GEO_MART_DB")
        self.cross_mart_db = _opt_path(cross_mart_db, "WENWEN_CROSS_MART_DB")
        self.semantic_dir = _opt_path(semantic_dir, "WENWEN_SEMANTIC_DIR")
        self._semantic_index = None
        if self.semantic_dir is not None:
            try:
                from .semantic import SemanticSearchIndex
                cand = SemanticSearchIndex(self.semantic_dir)
                if cand.is_ready():
                    self._semantic_index = cand
            except Exception:
                self._semantic_index = None

    def capabilities(self) -> dict[str, bool]:
        return {
            "core_poetry": bool(self.works_db and self.works_db.exists()),
            "classics": bool(self.classics_mart_db and self.classics_mart_db.exists()),
            "imagery": bool(self.imagery_mart_db and self.imagery_mart_db.exists()),
            "geo": bool(self.geo_mart_db and self.geo_mart_db.exists()),
            "cross_temporal": bool(self.cross_mart_db and self.cross_mart_db.exists()),
            "semantic": bool(self._semantic_index is not None),
        }

    def available_tools(self) -> list[str]:
        tools = list(CORE_TOOLS)
        caps = self.capabilities()
        if caps["classics"]:
            tools.append("verify_classic_quote")
        if caps["imagery"]:
            tools.extend(["search_by_imagery", "get_literary_school"])
        if caps["geo"]:
            tools.append("resolve_historical_place")
        if caps["semantic"]:
            tools.append("search_poetry_by_meaning")
        return tools

    # ── Core 4 tools (Phase 0 基线，100% 兼容) ─────────────────────────────────

    def verify_quote(
        self,
        quote: str,
        claimed_author: Optional[str] = None,
        claimed_title: Optional[str] = None,
        top_k: int = 3,
    ) -> dict[str, Any]:
        return _verify_quote(
            quote=quote,
            claimed_author=claimed_author,
            claimed_title=claimed_title,
            top_k=top_k,
            works_db=self.works_db,
            poems_db=self.poems_db,
            trigram_db=self.trigram_db,
            mart_mode=self.mart_mode,
            license_profile=self.license_profile,
            hub_base_url=self.hub_base_url,
            snapshot_version=self.snapshot_version,
        )

    def search_works(
        self,
        query: Optional[str] = None,
        author: Optional[str] = None,
        title: Optional[str] = None,
        dynasty: Optional[str] = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        return _search_works(
            query=query,
            author=author,
            title=title,
            dynasty=dynasty,
            limit=limit,
            works_db=self.works_db,
            poems_db=self.poems_db,
            mart_mode=self.mart_mode,
            license_profile=self.license_profile,
            hub_base_url=self.hub_base_url,
            snapshot_version=self.snapshot_version,
        )

    def get_person_profile(
        self,
        name: str,
        dynasty: Optional[str] = None,
        figure_id: Optional[str | int] = None,
    ) -> dict[str, Any]:
        return _get_person_profile(
            name=name,
            dynasty=dynasty,
            figure_id=figure_id,
            works_db=self.works_db,
            license_profile=self.license_profile,
            hub_base_url=self.hub_base_url,
            snapshot_version=self.snapshot_version,
        )

    def check_entity_ambiguity(self, name: str, limit: int = 5) -> dict[str, Any]:
        return _check_entity_ambiguity(
            name=name,
            limit=limit,
            works_db=self.works_db,
            license_profile=self.license_profile,
            hub_base_url=self.hub_base_url,
            snapshot_version=self.snapshot_version,
        )

    # ── P0-2: 典籍原句与史书出处核查 ────────────────────────────────────────────

    def verify_classic_quote(
        self,
        quote: str,
        book_title: Optional[str] = None,
        top_k: int = 3,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        if not self.classics_mart_db or not self.classics_mart_db.exists():
            return make_response(
                "error",
                {"message": "典籍原句集市（WENWEN_CLASSICS_MART_DB）未配置或文件不存在"},
                [],
                ["当前实例未挂载典籍集市"],
                t0,
                license_profile=self.license_profile,
                snapshot_version=self.snapshot_version,
            )

        q_simp = _to_simp(_clean_text(quote))
        top_k = max(1, min(int(top_k), 10))
        if len(q_simp) < 3:
            return make_response(
                "error",
                {"message": "典籍引文过短，请至少提供 3 个有效汉字"},
                [],
                [],
                t0,
                license_profile=self.license_profile,
                snapshot_version=self.snapshot_version,
            )

        db_lbl = active_db_label(str(self.classics_mart_db))
        cands: list[dict[str, Any]] = []
        seen_ids: set[str] = set()

        with readonly_conn(self.classics_mart_db) as conn:
            tables = _existing_tables(conn)
            main_table = _pick_first(["classic_passages", "passages", "classics", "chapters"], tables)
            if not main_table:
                return make_response(
                    "error",
                    {"message": f"典籍集市缺少主表: {sorted(tables)}"},
                    [],
                    [],
                    t0,
                    license_profile=self.license_profile,
                    snapshot_version=self.snapshot_version,
                )

            cols = _table_columns(conn, main_table)
            id_col = _pick_first(["id", "passage_id", "chapter_id"], cols) or "rowid"
            book_col = _pick_first(["book_title", "book_name", "title"], cols)
            chap_col = _pick_first(["chapter_title", "chapter_name", "section_title", "juan"], cols)
            cat_col = _pick_first(["category", "sub_category", "section"], cols)
            auth_col = _pick_first(["author"], cols)
            pno_col = _pick_first(["passage_no"], cols)
            text_col = _pick_first(["content", "text", "passage_text"], cols)
            lic_col = _pick_first(["license_state", "source_license"], cols)
            if not text_col:
                return make_response(
                    "error",
                    {"message": f"典籍主表 {main_table} 缺少正文列"},
                    [],
                    [],
                    t0,
                    license_profile=self.license_profile,
                    snapshot_version=self.snapshot_version,
                )

            lic_clause = ""
            if self.license_profile == "commercial" and lic_col:
                lic_clause = f" AND m.{lic_col} IN ('public_domain', 'commercial', 'cc0')"

            # 所有列严格带 m. 前缀，避免 JOIN FTS5 虚表时出现 ambiguous column name
            book_sel = f"m.{book_col}" if book_col else "''"
            chap_sel = f"m.{chap_col}" if chap_col else "''"
            cat_sel = f"m.{cat_col}" if cat_col else "''"
            auth_sel = f"m.{auth_col}" if auth_col else "''"
            pno_sel = f"m.{pno_col}" if pno_col else "NULL"
            lic_sel = f"m.{lic_col}" if lic_col else "'public_domain'"
            select_expr = (
                f"SELECT m.{id_col} AS id, {book_sel} AS book_title, {chap_sel} AS chapter_title, "
                f"{cat_sel} AS category, {auth_sel} AS author, {pno_sel} AS passage_no, "
                f"m.{text_col} AS content, {lic_sel} AS license_state"
            )

            def _collect(rows: list[sqlite3.Row]) -> None:
                for r in rows:
                    rid = str(r["id"])
                    if rid in seen_ids:
                        continue
                    if book_title and _to_simp(book_title) not in _to_simp(r["book_title"] or ""):
                        continue
                    orig_seg, simp_seg, score = _extract_best_window(q_simp, r["content"] or "")
                    if score >= 0.65:
                        seen_ids.add(rid)
                        cands.append(
                            {
                                "db": db_lbl,
                                "table": main_table,
                                "record_id": rid,
                                "book_title": r["book_title"] or "",
                                "chapter_title": r["chapter_title"] or "",
                                "author": r["author"] or "",
                                "category": r["category"] or "",
                                "passage_no": r["passage_no"],
                                "license_state": r["license_state"] or "public_domain",
                                "matched_segment": orig_seg,
                                "matched_segment_simp": simp_seg,
                                "full_excerpt": (r["content"] or "")[:140],
                                "similarity": round(score, 4),
                            }
                        )

            # 1) FTS5 优先召回（若典籍库自带 FTS 表）
            fts_table = _pick_first(
                ["classic_passages_fts", "passages_fts", "classics_fts", "chapters_fts"], tables
            )
            clauses = _extract_clauses(quote)
            if fts_table and clauses:
                fts_q = " OR ".join(f'"{c}"' for c in clauses)
                try:
                    rows = conn.execute(
                        f"{select_expr} FROM {fts_table} f JOIN {main_table} m ON m.{id_col} = f.rowid "
                        f"WHERE {fts_table} MATCH ? {lic_clause} LIMIT ?",
                        (fts_q, top_k * 8),
                    ).fetchall()
                    _collect(rows)
                except sqlite3.OperationalError:
                    pass

            # 2) 二级 Trigram 索引兜底（WENWEN_CLASSICS_TRIGRAM_DB）
            if (
                (not any(c["similarity"] == 1.0 for c in cands))
                and self.classics_trigram_db
                and self.classics_trigram_db.exists()
            ):
                anchors = _extract_anchors(q_simp)
                if anchors:
                    t_q = " OR ".join(f'"{a}"' for a in anchors)
                    hit_ids: list[str] = []
                    with readonly_conn(self.classics_trigram_db) as tconn:
                        t_tables = _existing_tables(tconn)
                        t_fts = _pick_first(["trigram_fts", "classics_trigram_fts"], t_tables)
                        if t_fts:
                            try:
                                hits = tconn.execute(
                                    f"SELECT record_id FROM {t_fts} WHERE {t_fts} MATCH ? ORDER BY rank LIMIT ?",
                                    (t_q, top_k * 20),
                                ).fetchall()
                                hit_ids = [str(h["record_id"]) for h in hits]
                            except sqlite3.OperationalError:
                                hit_ids = []
                    if hit_ids:
                        ph = ",".join("?" for _ in hit_ids)
                        rows = conn.execute(
                            f"{select_expr} FROM {main_table} m WHERE m.{id_col} IN ({ph}) {lic_clause}",
                            hit_ids,
                        ).fetchall()
                        _collect(rows)

            # 3) 轻量锚点 LIKE 兜底
            if not cands:
                anchors = _extract_anchors(q_simp)[:4]
                for anchor in anchors:
                    params: list[Any] = [f"%{anchor}%"]
                    book_clause = ""
                    if book_title and book_col:
                        book_clause = f" AND m.{book_col} LIKE ?"
                        params.append(f"%{book_title}%")
                    rows = conn.execute(
                        f"{select_expr} FROM {main_table} m WHERE m.{text_col} LIKE ? {book_clause} {lic_clause} LIMIT ?",
                        params + [top_k * 6],
                    ).fetchall()
                    _collect(rows)
                    if any(c["similarity"] >= 0.95 for c in cands):
                        break

        cands.sort(key=lambda x: x["similarity"], reverse=True)
        cands = cands[:top_k]
        if not cands:
            return make_response(
                "not_found",
                {
                    "match_type": "not_found",
                    "input_quote": quote,
                    "book_title_filter": book_title,
                    "best_match": None,
                    "alternatives": [],
                },
                [],
                ["当前公版典籍集市中未收录该引文，请核对书名、异文或确认是否在已收录经典范围内"],
                t0,
                license_profile=self.license_profile,
                snapshot_version=self.snapshot_version,
            )

        best = cands[0]
        diffs = _compute_diff_spans(q_simp, best["matched_segment_simp"])
        match_type = "exact" if best["similarity"] == 1.0 else "fuzzy_diff"
        locators = [
            build_locator(
                db=c["db"],
                table=c["table"],
                record_id=c["record_id"],
                source_label=(
                    f"《{c['book_title']}·{c['chapter_title']}》"
                    if c["chapter_title"]
                    else f"《{c['book_title']}》"
                ),
                excerpt=c["full_excerpt"],
                entity_type="classic",
                hub_base_url=self.hub_base_url,
            )
            for c in cands
        ]
        return make_response(
            "ok",
            {
                "match_type": match_type,
                "input_quote": quote,
                "best_match": {
                    "book_title": best["book_title"],
                    "chapter_title": best["chapter_title"],
                    "author": best["author"],
                    "category": best["category"],
                    "passage_no": best["passage_no"],
                    "canonical_segment": best["matched_segment"],
                    "similarity": best["similarity"],
                    "diff_spans": diffs,
                    "license_state": best["license_state"],
                },
                "alternatives": [
                    {k: v for k, v in c.items() if k != "matched_segment_simp"} for c in cands[1:]
                ],
            },
            locators,
            [],
            t0,
            license_profile=self.license_profile,
            snapshot_version=self.snapshot_version,
        )

    # ── P1-1: 诗词意象交集选句 & 文学流派档案 ────────────────────────────────────

    def search_by_imagery(
        self,
        imageries: list[str] | str,
        dynasty: Optional[str] = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        if not self.imagery_mart_db or not self.imagery_mart_db.exists():
            return make_response(
                "error",
                {"message": "意象流派集市（WENWEN_IMAGERY_MART_DB）未配置或文件不存在"},
                [],
                ["当前实例未挂载意象集市"],
                t0,
                license_profile=self.license_profile,
                snapshot_version=self.snapshot_version,
            )

        if isinstance(imageries, str):
            raw_terms = [x.strip() for x in imageries.replace("，", ",").replace("、", ",").replace(" ", ",").split(",")]
        else:
            raw_terms = [str(x).strip() for x in (imageries or [])]
        terms: list[str] = []
        for term in raw_terms:
            if term and term not in terms:
                terms.append(term)
        if not terms or len(terms) > 5:
            return make_response(
                "error",
                {"message": "请提供 1–5 个意象关键词（如 ['明月', '孤舟']）"},
                [],
                [],
                t0,
                license_profile=self.license_profile,
                snapshot_version=self.snapshot_version,
            )

        limit = max(1, min(int(limit), 20))
        db_lbl = active_db_label(str(self.imagery_mart_db))
        items: list[dict[str, Any]] = []
        locators: list[dict[str, Any]] = []
        warnings: list[str] = []

        with readonly_conn(self.imagery_mart_db) as conn:
            tables = _existing_tables(conn)
            wi_table = _pick_first(["work_imagery", "work_imagery_v2"], tables)
            lex_table = _pick_first(["imagery_lexicon", "imagery"], tables)
            if not wi_table:
                return make_response(
                    "error",
                    {"message": f"意象集市缺少作品意象表: {sorted(tables)}"},
                    [],
                    [],
                    t0,
                    license_profile=self.license_profile,
                    snapshot_version=self.snapshot_version,
                )

            wi_cols = _table_columns(conn, wi_table)
            img_col = _pick_first(["word", "imagery", "imagery_name", "term"], wi_cols)
            wid_col = _pick_first(["work_id", "mart_work_id"], wi_cols)
            if not img_col or not wid_col:
                return make_response(
                    "error",
                    {"message": f"作品意象表 {wi_table} 缺少 work_id 或 word/imagery 列"},
                    [],
                    [],
                    t0,
                    license_profile=self.license_profile,
                    snapshot_version=self.snapshot_version,
                )

            # 解析用户输入词到标准意象词（兼容 imagery_lexicon(word, canonical) 与 aliases 两种 schema）
            resolved_terms: list[str] = []
            if lex_table:
                lex_cols = _table_columns(conn, lex_table)
                word_col = _pick_first(["word", "name", "imagery", "term"], lex_cols)
                canon_col = _pick_first(["canonical"], lex_cols)
                alias_col = _pick_first(["aliases", "keywords", "synonyms"], lex_cols)
                for t in terms:
                    matched_name = t
                    if word_col:
                        row = conn.execute(
                            f"SELECT {word_col} AS w"
                            + (f", {canon_col} AS c" if canon_col else ", NULL AS c")
                            + f" FROM {lex_table} WHERE {word_col} = ? LIMIT 1",
                            (t,),
                        ).fetchone()
                        if row:
                            # 若 work_imagery 直接索引 word，优先使用 word；否则回退 canonical
                            matched_name = row["w"]
                        elif canon_col:
                            row_c = conn.execute(
                                f"SELECT {word_col} AS w FROM {lex_table} WHERE {canon_col} = ? ORDER BY rowid ASC LIMIT 1",
                                (t,),
                            ).fetchone()
                            if row_c:
                                matched_name = row_c["w"]
                        elif alias_col:
                            row_a = conn.execute(
                                f"SELECT {word_col} AS w FROM {lex_table} WHERE {alias_col} LIKE ? LIMIT 1",
                                (f"%{t}%",),
                            ).fetchone()
                            if row_a:
                                matched_name = row_a["w"]
                    if matched_name not in resolved_terms:
                        resolved_terms.append(matched_name)
            else:
                resolved_terms = list(terms)

            ph = ",".join("?" for _ in resolved_terms)
            work_meta_table = _pick_first(["works_meta", "imagery_works", "works", "work_summary"], tables)
            has_inline_meta = "title" in wi_cols
            params: list[Any] = list(resolved_terms)
            dyn_clause = ""
            if dynasty:
                if has_inline_meta and "dynasty" in wi_cols:
                    dyn_clause = " AND wi.dynasty LIKE ?"
                    params.append(f"%{dynasty}%")
                elif work_meta_table and "dynasty" in _table_columns(conn, work_meta_table):
                    dyn_clause = " AND w.dynasty LIKE ?"
                    params.append(f"%{dynasty}%")

            hits_order = "SUM(wi.hits) DESC, " if "hits" in wi_cols else ""
            if work_meta_table and not has_inline_meta:
                w_cols = _table_columns(conn, work_meta_table)
                w_pk = _pick_first(["work_id", "id"], w_cols) or "work_id"
                author_expr = "w.author" if "author" in w_cols else "''"
                dyn_expr = "w.dynasty" if "dynasty" in w_cols else "''"
                snip_col = _pick_first(["snippet", "excerpt", "content"], w_cols)
                snip_expr = f"SUBSTR(COALESCE(w.{snip_col}, ''), 1, 120)" if snip_col else "''"
                line_col = _pick_first(["famous_line", "top_line"], w_cols)
                line_expr = f"w.{line_col}" if line_col else "NULL"
                sql = f"""
                    SELECT wi.{wid_col} AS work_id, w.title AS title, {author_expr} AS author,
                           {dyn_expr} AS dynasty, {snip_expr} AS snippet, {line_expr} AS famous_line,
                           COUNT(DISTINCT wi.{img_col}) AS hit_cnt,
                           GROUP_CONCAT(DISTINCT wi.{img_col}) AS matched_imageries
                    FROM {wi_table} wi
                    JOIN {work_meta_table} w ON w.{w_pk} = wi.{wid_col}
                    WHERE wi.{img_col} IN ({ph}) {dyn_clause}
                    GROUP BY wi.{wid_col}
                    HAVING COUNT(DISTINCT wi.{img_col}) = ?
                    ORDER BY (CASE WHEN {line_expr} IS NOT NULL AND {line_expr} != '' THEN 1 ELSE 0 END) DESC,
                             {hits_order} wi.{wid_col} ASC
                    LIMIT ?
                """
                rows = conn.execute(sql, params + [len(resolved_terms), limit]).fetchall()
            else:
                author_expr = "MAX(wi.author)" if "author" in wi_cols else "''"
                dyn_expr = "MAX(wi.dynasty)" if "dynasty" in wi_cols else "''"
                title_expr = "MAX(wi.title)" if "title" in wi_cols else "''"
                snip_col = _pick_first(["snippet", "excerpt", "content", "matched_line"], wi_cols)
                snip_expr = f"MAX(SUBSTR(COALESCE(wi.{snip_col}, ''), 1, 120))" if snip_col else "''"
                sql = f"""
                    SELECT wi.{wid_col} AS work_id, {title_expr} AS title, {author_expr} AS author,
                           {dyn_expr} AS dynasty, {snip_expr} AS snippet, NULL AS famous_line,
                           COUNT(DISTINCT wi.{img_col}) AS hit_cnt,
                           GROUP_CONCAT(DISTINCT wi.{img_col}) AS matched_imageries
                    FROM {wi_table} wi
                    WHERE wi.{img_col} IN ({ph}) {dyn_clause}
                    GROUP BY wi.{wid_col}
                    HAVING COUNT(DISTINCT wi.{img_col}) = ?
                    ORDER BY {hits_order} wi.{wid_col} ASC
                    LIMIT ?
                """
                rows = conn.execute(sql, params + [len(resolved_terms), limit]).fetchall()

            # 补充 famous_lines 名句摘录（兼容 work_id 关联与 (author, work_title) 关联）
            fl_table = _pick_first(["famous_lines"], tables)
            fl_by_wid: dict[str, str] = {}
            fl_by_key: dict[tuple[str, str], str] = {}
            if fl_table and rows:
                fl_cols = _table_columns(conn, fl_table)
                fl_txt = _pick_first(["line_text", "line", "content", "text", "quote"], fl_cols)
                fl_wid = _pick_first(["work_id", "mart_work_id"], fl_cols)
                if fl_txt and fl_wid:
                    wids = [str(r["work_id"]) for r in rows]
                    wph = ",".join("?" for _ in wids)
                    for fr in conn.execute(
                        f"SELECT {fl_wid} AS wid, {fl_txt} AS line FROM {fl_table} WHERE {fl_wid} IN ({wph})",
                        wids,
                    ).fetchall():
                        fl_by_wid.setdefault(str(fr["wid"]), fr["line"])
                elif fl_txt and "work_title" in fl_cols:
                    titles = list({r["title"] for r in rows if r["title"]})
                    if titles:
                        tph = ",".join("?" for _ in titles)
                        auth_sel = "COALESCE(author, '')" if "author" in fl_cols else "''"
                        for fr in conn.execute(
                            f"SELECT {auth_sel} AS author, work_title, {fl_txt} AS line "
                            f"FROM {fl_table} WHERE work_title IN ({tph})",
                            titles,
                        ).fetchall():
                            fl_by_key.setdefault((fr["author"], fr["work_title"]), fr["line"])
                            fl_by_key.setdefault(("", fr["work_title"]), fr["line"])

            # 若作品元数据为空且 Mart-A 可用，则从 Mart-A 补全
            missing_meta_ids = [str(r["work_id"]) for r in rows if not r["title"]]
            mart_meta: dict[str, dict[str, Any]] = {}
            if missing_meta_ids and self.works_db and self.works_db.exists():
                with readonly_conn(self.works_db) as mconn:
                    mph = ",".join("?" for _ in missing_meta_ids)
                    m_rows = mconn.execute(
                        f"SELECT w.id, w.title, COALESCE(NULLIF(w.author, ''), fg.name, '') AS author, "
                        f"w.dynasty, SUBSTR(COALESCE(w.content, ''), 1, 120) AS snippet "
                        f"FROM works w LEFT JOIN figures fg ON w.figure_id = fg.id WHERE w.id IN ({mph})",
                        missing_meta_ids,
                    ).fetchall()
                    for mr in m_rows:
                        mart_meta[str(mr["id"])] = dict(mr)

            for r in rows:
                wid = str(r["work_id"])
                fallback = mart_meta.get(wid, {})
                title_val = r["title"] or fallback.get("title", "")
                author_val = r["author"] or fallback.get("author", "")
                dyn_val = r["dynasty"] or fallback.get("dynasty", "")
                snip_val = r["snippet"] or fallback.get("snippet", "")
                fline = (
                    r["famous_line"]
                    or fl_by_wid.get(wid)
                    or fl_by_key.get((author_val, title_val))
                    or fl_by_key.get(("", title_val))
                )
                matched_list = [x for x in (r["matched_imageries"] or "").split(",") if x]

                items.append(
                    {
                        "work_id": wid,
                        "title": title_val,
                        "author": author_val,
                        "dynasty": dyn_val,
                        "matched_imageries": matched_list,
                        "famous_line": fline,
                        "snippet": snip_val,
                    }
                )
                locators.append(
                    build_locator(
                        db=db_lbl,
                        table=wi_table,
                        record_id=wid,
                        anchor_id=wid,
                        source_label=f"《{title_val}》·{author_val}" if author_val else f"《{title_val}》",
                        excerpt=(fline or snip_val)[:100],
                        entity_type="work",
                        hub_base_url=self.hub_base_url,
                    )
                )

        if not items:
            warnings.append("未找到同时包含上述全部意象的作品，可尝试减少意象数量或放宽朝代条件")
        status = "ok" if items else "not_found"
        return make_response(
            status,
            {
                "query_imageries": resolved_terms,
                "dynasty": dynasty,
                "total_hits": len(items),
                "items": items,
            },
            locators,
            warnings,
            t0,
            license_profile=self.license_profile,
            snapshot_version=self.snapshot_version,
        )

    def get_literary_school(self, name: str, limit: int = 20) -> dict[str, Any]:
        t0 = time.perf_counter()
        if not self.imagery_mart_db or not self.imagery_mart_db.exists():
            return make_response(
                "error",
                {"message": "意象流派集市（WENWEN_IMAGERY_MART_DB）未配置或文件不存在"},
                [],
                ["当前实例未挂载流派集市"],
                t0,
                license_profile=self.license_profile,
                snapshot_version=self.snapshot_version,
            )

        q_name = (name or "").strip()
        if not q_name:
            return make_response(
                "error",
                {"message": "请提供文学流派或并称名称（如「唐宋八大家」「婉约派」）"},
                [],
                [],
                t0,
                license_profile=self.license_profile,
                snapshot_version=self.snapshot_version,
            )

        limit = max(1, min(int(limit), 50))
        db_lbl = active_db_label(str(self.imagery_mart_db))

        with readonly_conn(self.imagery_mart_db) as conn:
            tables = _existing_tables(conn)
            grp_table = _pick_first(["schools", "literary_schools", "literary_groups", "groups"], tables)
            alias_table = _pick_first(["school_aliases"], tables)
            mem_table = _pick_first(
                ["school_members", "literary_school_members", "literary_group_members", "group_members"],
                tables,
            )
            cit_table = _pick_first(
                ["source_citations", "literary_school_citations", "literary_citations", "school_citations", "citations"],
                tables,
            )
            if not grp_table:
                return make_response(
                    "error",
                    {"message": f"流派集市缺少流派主表: {sorted(tables)}"},
                    [],
                    [],
                    t0,
                    license_profile=self.license_profile,
                    snapshot_version=self.snapshot_version,
                )

            g_cols = _table_columns(conn, grp_table)
            g_id = _pick_first(["id", "school_id", "group_id"], g_cols) or "id"
            g_name = _pick_first(["name_zh", "name", "school_name", "group_name", "title"], g_cols) or "name"
            g_alias = _pick_first(["aliases", "alt_names"], g_cols)

            alias_school_ids: list[Any] = []
            if alias_table:
                a_cols = _table_columns(conn, alias_table)
                if "alias" in a_cols and "school_id" in a_cols:
                    for ar in conn.execute(
                        f"SELECT DISTINCT school_id FROM {alias_table} WHERE alias = ? OR alias LIKE ? LIMIT 5",
                        (q_name, f"%{q_name}%"),
                    ).fetchall():
                        alias_school_ids.append(ar["school_id"])

            where_parts = [f"{g_name} = ?", f"{g_name} LIKE ?"]
            params: list[Any] = [q_name, f"%{q_name}%"]
            if g_alias:
                where_parts.append(f"{g_alias} LIKE ?")
                params.append(f"%{q_name}%")
            if alias_school_ids:
                aph = ",".join("?" for _ in alias_school_ids)
                where_parts.append(f"{g_id} IN ({aph})")
                params.extend(alias_school_ids)

            school_row = conn.execute(
                f"SELECT * FROM {grp_table} WHERE {' OR '.join(where_parts)} "
                f"ORDER BY ({g_name} = ?) DESC LIMIT 1",
                params + [q_name],
            ).fetchone()

            if not school_row:
                return make_response(
                    "not_found",
                    {"message": f"未找到文学流派/并称: {q_name}"},
                    [],
                    ["流派词库当前仅收录已核验的高频文学流派与并称"],
                    t0,
                    license_profile=self.license_profile,
                    snapshot_version=self.snapshot_version,
                )

            sid = school_row[g_id]
            school_name = school_row[g_name]
            school_dict = dict(school_row)

            members: list[dict[str, Any]] = []
            member_locators: list[dict[str, Any]] = []
            if mem_table:
                m_cols = _table_columns(conn, mem_table)
                m_fk = _pick_first(["school_id", "group_id", "literary_group_id"], m_cols)
                ord_clause = "ORDER BY ord ASC" if "ord" in m_cols else ""
                if m_fk:
                    m_rows = conn.execute(
                        f"SELECT * FROM {mem_table} WHERE {m_fk} = ? {ord_clause} LIMIT ?",
                        (sid, limit),
                    ).fetchall()
                    for mr in m_rows:
                        md = dict(mr)
                        m_name = md.get("member_name") or md.get("person_name") or md.get("name") or ""
                        m_aid = md.get("anchor_id") or md.get("figure_id") or md.get("person_id")
                        members.append(
                            {
                                "name": m_name,
                                "anchor_id": m_aid,
                                "dynasty": md.get("dynasty"),
                                "role": md.get("role") or md.get("note"),
                                "is_core": md.get("is_core"),
                            }
                        )
                        if m_aid:
                            member_locators.append(
                                build_locator(
                                    db=db_lbl,
                                    table=mem_table,
                                    record_id=str(m_aid),
                                    anchor_id=str(m_aid),
                                    source_label=f"{m_name}（{school_name}）",
                                    excerpt=str(md.get("role") or md.get("note") or school_name),
                                    entity_type="person",
                                    hub_base_url=self.hub_base_url,
                                )
                            )

            citations: list[dict[str, Any]] = []
            if cit_table:
                c_cols = _table_columns(conn, cit_table)
                c_fk = _pick_first(["school_id", "group_id", "literary_group_id"], c_cols)
                if c_fk:
                    c_rows = conn.execute(
                        f"SELECT * FROM {cit_table} WHERE {c_fk} = ? LIMIT 10",
                        (sid,),
                    ).fetchall()
                    for cr in c_rows:
                        cd = dict(cr)
                        citations.append(
                            {
                                "source": cd.get("book_title") or cd.get("source_title") or cd.get("source") or "",
                                "edition": cd.get("edition") or "",
                                "publisher": cd.get("publisher") or "",
                                "pub_year": cd.get("pub_year"),
                                "page_range": cd.get("page_range") or "",
                                "quote": cd.get("quoted_scope") or cd.get("quote") or cd.get("excerpt") or "",
                                "note": cd.get("note") or cd.get("reference") or "",
                            }
                        )

        summary = school_dict.get("definition") or school_dict.get("summary") or school_dict.get("description") or ""
        locators = [
            build_locator(
                db=db_lbl,
                table=grp_table,
                record_id=str(sid),
                anchor_id=str(sid),
                source_label=str(school_name),
                excerpt=str(summary)[:100] or f"成员数: {len(members)}",
                entity_type="school",
                hub_base_url=self.hub_base_url,
            )
        ] + member_locators[:5]

        return make_response(
            "ok",
            {
                "school_id": sid,
                "name": school_name,
                "dynasty": school_dict.get("dynasty") or school_dict.get("dynasty_norm") or school_dict.get("era"),
                "category": school_dict.get("kind") or school_dict.get("category") or school_dict.get("group_type"),
                "summary": summary,
                "controversy_note": school_dict.get("controversy_note"),
                "members": members,
                "citations": citations,
            },
            locators,
            [],
            t0,
            license_profile=self.license_profile,
            snapshot_version=self.snapshot_version,
        )

    # ── P1-2: 商业安全古今地名换算 ──────────────────────────────────────────────

    def resolve_historical_place(
        self,
        name: str,
        dynasty: Optional[str] = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        if not self.geo_mart_db or not self.geo_mart_db.exists():
            return make_response(
                "error",
                {"message": "古今地名集市（WENWEN_GEO_MART_DB）未配置或文件不存在"},
                [],
                ["当前实例未挂载地名集市"],
                t0,
                license_profile=self.license_profile,
                snapshot_version=self.snapshot_version,
            )

        q_name = (name or "").strip()
        if not q_name:
            return make_response(
                "error",
                {"message": "请提供待查古地名或今地名（如「金陵」「长安」「姑苏」）"},
                [],
                [],
                t0,
                license_profile=self.license_profile,
                snapshot_version=self.snapshot_version,
            )

        limit = max(1, min(int(limit), 20))
        db_lbl = active_db_label(str(self.geo_mart_db))

        with readonly_conn(self.geo_mart_db) as conn:
            tables = _existing_tables(conn)
            p_table = _pick_first(["places_commercial", "places", "place_anchor", "geo_places"], tables)
            alias_table = _pick_first(["place_aliases_commercial", "place_alias", "place_aliases"], tables)
            if not p_table:
                return make_response(
                    "error",
                    {"message": f"地名集市缺少主表: {sorted(tables)}"},
                    [],
                    [],
                    t0,
                    license_profile=self.license_profile,
                    snapshot_version=self.snapshot_version,
                )

            p_cols = _table_columns(conn, p_table)
            id_col = _pick_first(["id", "place_id", "key"], p_cols) or "id"
            name_col = _pick_first(["ancient_name", "name", "canonical_name", "place_name"], p_cols) or "name"
            modern_col = _pick_first(["modern_name", "present_name", "modern_location"], p_cols)
            lic_col = _pick_first(["source_license", "license_state"], p_cols)
            dyn_col = _pick_first(["dynasty", "era"], p_cols)
            inline_alias_col = _pick_first(["aliases", "alt_names"], p_cols)

            # 纵深防御：commercial 模式下强制只读 commercial/cc0/public_domain 行，绝不碰 CHGIS
            lic_clause = ""
            if self.license_profile == "commercial" and lic_col:
                lic_clause = f" AND p.{lic_col} IN ('commercial', 'cc0', 'public_domain')"

            dyn_clause = ""
            dyn_params: list[Any] = []
            if dynasty and dyn_col:
                dyn_clause = f" AND p.{dyn_col} LIKE ?"
                dyn_params.append(f"%{dynasty}%")

            matched_ids: list[str] = []
            matched_place_names: list[str] = []
            alias_direct_hits: list[dict[str, Any]] = []
            if alias_table:
                a_cols = _table_columns(conn, alias_table)
                a_fk = _pick_first(["place_id", "anchor_id"], a_cols)
                a_pname = _pick_first(["place_name"], a_cols)
                a_name = _pick_first(["alias", "alias_name", "name"], a_cols)
                a_lic = _pick_first(["source_license", "license_state"], a_cols)
                a_lic_clause = (
                    f" AND {a_lic} IN ('commercial', 'cc0', 'public_domain')"
                    if self.license_profile == "commercial" and a_lic
                    else ""
                )
                if a_name and a_fk:
                    arows = conn.execute(
                        f"SELECT DISTINCT {a_fk} AS pid FROM {alias_table} "
                        f"WHERE ({a_name} = ? OR {a_name} LIKE ?) {a_lic_clause} LIMIT ?",
                        (q_name, f"%{q_name}%", limit * 3),
                    ).fetchall()
                    matched_ids = [str(r["pid"]) for r in arows]
                elif a_name and a_pname:
                    arows = conn.execute(
                        f"SELECT * FROM {alias_table} "
                        f"WHERE ({a_name} = ? OR {a_name} LIKE ? OR {a_pname} = ?) {a_lic_clause} LIMIT ?",
                        (q_name, f"%{q_name}%", q_name, limit * 3),
                    ).fetchall()
                    for ar in arows:
                        ad = dict(ar)
                        if ad.get(a_pname):
                            matched_place_names.append(str(ad[a_pname]))
                        alias_direct_hits.append(ad)

            conds = [f"p.{name_col} = ?", f"p.{name_col} LIKE ?"]
            params: list[Any] = [q_name, f"%{q_name}%"]
            if modern_col:
                conds.append(f"p.{modern_col} LIKE ?")
                params.append(f"%{q_name}%")
            if inline_alias_col:
                conds.append(f"p.{inline_alias_col} LIKE ?")
                params.append(f"%{q_name}%")
            if matched_ids:
                ph = ",".join("?" for _ in matched_ids)
                conds.append(f"CAST(p.{id_col} AS TEXT) IN ({ph})")
                params.extend(matched_ids)
            if matched_place_names:
                ph = ",".join("?" for _ in matched_place_names)
                conds.append(f"p.{name_col} IN ({ph})")
                params.extend(matched_place_names)

            rows = conn.execute(
                f"SELECT p.* FROM {p_table} p "
                f"WHERE ({' OR '.join(conds)}) {dyn_clause} {lic_clause} "
                f"ORDER BY (p.{name_col} = ?) DESC, "
                f"(CASE WHEN p.{'lat' if 'lat' in p_cols else name_col} IS NOT NULL THEN 1 ELSE 0 END) DESC "
                f"LIMIT ?",
                params + dyn_params + [q_name, limit * 3],
            ).fetchall()

            # 收集每个候选地名的别名列表
            alias_by_pid: dict[str, list[str]] = {}
            alias_by_name: dict[str, list[str]] = {}
            if alias_table and rows:
                a_cols = _table_columns(conn, alias_table)
                a_fk = _pick_first(["place_id", "anchor_id"], a_cols)
                a_pname = _pick_first(["place_name"], a_cols)
                a_name = _pick_first(["alias", "alias_name", "name"], a_cols)
                if a_name and a_fk:
                    pids = [str(r[id_col]) for r in rows]
                    ph = ",".join("?" for _ in pids)
                    for ar in conn.execute(
                        f"SELECT {a_fk} AS pid, {a_name} AS al FROM {alias_table} WHERE CAST({a_fk} AS TEXT) IN ({ph})",
                        pids,
                    ).fetchall():
                        alias_by_pid.setdefault(str(ar["pid"]), []).append(ar["al"])
                elif a_name and a_pname:
                    pnames = list({str(r[name_col]) for r in rows if r[name_col]})
                    if pnames:
                        ph = ",".join("?" for _ in pnames)
                        for ar in conn.execute(
                            f"SELECT {a_pname} AS pn, {a_name} AS al FROM {alias_table} WHERE {a_pname} IN ({ph})",
                            pnames,
                        ).fetchall():
                            alias_by_name.setdefault(str(ar["pn"]), []).append(ar["al"])

        # 优先排序：1) 精确命中名称；2) 自编公版历史地理 curated_pd；3) 带经纬度坐标
        rows = sorted(
            rows,
            key=lambda r: (
                0 if (str(dict(r).get(name_col) or "").strip() == q_name) else 1,
                0 if str(dict(r).get("source") or "") == "curated_pd" else 1,
                0 if (dict(r).get("lat") is not None or dict(r).get("latitude") is not None) else 1,
            ),
        )

        candidates: list[dict[str, Any]] = []
        locators: list[dict[str, Any]] = []
        seen_places: set[tuple[str, str]] = set()
        for r in rows:
            rd = dict(r)
            pid = str(rd[id_col])
            pname = rd.get(name_col) or ""
            modern = rd.get(modern_col) if modern_col else None
            dedup_key = (pname.strip(), (modern or "").strip())
            if dedup_key in seen_places:
                continue
            seen_places.add(dedup_key)
            lat = rd.get("lat") if "lat" in rd else rd.get("latitude")
            lon = rd.get("lng") if "lng" in rd else rd.get("lon", rd.get("longitude"))
            aliases = list(alias_by_pid.get(pid, []))
            for al in alias_by_name.get(pname, []):
                if al not in aliases:
                    aliases.append(al)
            if inline_alias_col and rd.get(inline_alias_col):
                for al in str(rd[inline_alias_col]).replace("，", ",").split(","):
                    al = al.strip()
                    if al and al not in aliases:
                        aliases.append(al)

            candidates.append(
                {
                    "place_id": pid,
                    "name": pname,
                    "modern_name": modern,
                    "province": rd.get("province") or rd.get("admin_level1"),
                    "admin_level": rd.get("admin_level"),
                    "dynasty": rd.get(dyn_col) if dyn_col else None,
                    "lat": lat,
                    "lon": lon,
                    "aliases": aliases[:15],
                    "note": rd.get("note") or None,
                    "source": rd.get("source"),
                    "source_license": rd.get(lic_col) if lic_col else self.license_profile,
                }
            )
            locators.append(
                build_locator(
                    db=db_lbl,
                    table=p_table,
                    record_id=pid,
                    anchor_id=pid,
                    source_label=f"{pname}（今{modern}）" if modern else pname,
                    excerpt=f"坐标: {lat},{lon}" if lat is not None and lon is not None else (modern or pname),
                    entity_type="place",
                    hub_base_url=self.hub_base_url,
                )
            )
            if len(candidates) >= limit:
                break

        # 若主表未命中但商业别名表直接命中（例如只存于 place_aliases_commercial 的古今对照）
        if not candidates and alias_direct_hits:
            seen_al: set[tuple[str, str]] = set()
            for idx, ad in enumerate(alias_direct_hits[:limit], 1):
                pname = str(ad.get("place_name") or ad.get("alias") or "")
                modern = ad.get("modern_name")
                key = (pname, str(modern or ""))
                if key in seen_al:
                    continue
                seen_al.add(key)
                pid = f"alias:{pname}"
                candidates.append(
                    {
                        "place_id": pid,
                        "name": pname,
                        "modern_name": modern,
                        "province": None,
                        "admin_level": None,
                        "dynasty": None,
                        "lat": None,
                        "lon": None,
                        "aliases": [ad.get("alias")] if ad.get("alias") else [],
                        "source": ad.get("source"),
                        "source_license": ad.get("source_license") or self.license_profile,
                    }
                )
                locators.append(
                    build_locator(
                        db=db_lbl,
                        table=alias_table or "place_aliases_commercial",
                        record_id=str(idx),
                        anchor_id=pname,
                        source_label=f"{pname}（今{modern}）" if modern else pname,
                        excerpt=f"别名: {ad.get('alias') or pname}",
                        entity_type="place",
                        hub_base_url=self.hub_base_url,
                    )
                )

        warnings: list[str] = []
        if self.license_profile == "commercial":
            warnings.append("商业模式仅返回公版/CC0/商业合规地名切片，不含 CHGIS 非商历史政区数据")
        if not candidates:
            warnings.append("当前商业地名切片未命中该地名，请核对别名或朝代")

        status = "ambiguous" if len(candidates) > 1 else ("ok" if candidates else "not_found")
        return make_response(
            status,
            {
                "query": q_name,
                "is_ambiguous": len(candidates) > 1,
                "candidates": candidates,
            },
            locators,
            warnings,
            t0,
            license_profile=self.license_profile,
            snapshot_version=self.snapshot_version,
        )

    def search_poetry_by_meaning(
        self,
        query: str,
        scope: str = "all",
        limit: int = 8,
    ) -> dict[str, Any]:
        """按白话意境或主题语义检索公版名句、精选诗词与经史典籍片段（与确定性核查隔离）。"""
        if self._semantic_index is None:
            t0 = time.perf_counter()
            return make_response(
                "error",
                {"message": "语义向量索引未挂载（需配置 WENWEN_SEMANTIC_DIR）"},
                [],
                [],
                t0,
                license_profile=self.license_profile,
                snapshot_version=self.snapshot_version,
            )
        return self._semantic_index.search(
            query=query,
            scope=scope,
            limit=limit,
            works_db=self.works_db,
            imagery_mart_db=self.imagery_mart_db,
            classics_mart_db=self.classics_mart_db,
            license_profile=self.license_profile,
            hub_base_url=self.hub_base_url,
            snapshot_version=self.snapshot_version,
        )

    # ── 统一工具分发（供 MCP / REST / Ask-V3 复用）──────────────────────────────

    def dispatch(self, tool_name: str, arguments: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        args = dict(arguments or {})
        if tool_name not in self.available_tools():
            t0 = time.perf_counter()
            return make_response(
                "error",
                {"message": f"工具不可用或未挂载对应集市: {tool_name}"},
                [],
                [],
                t0,
                license_profile=self.license_profile,
                snapshot_version=self.snapshot_version,
            )

        if tool_name == "verify_quote":
            return self.verify_quote(
                quote=str(args.get("quote", "")),
                claimed_author=args.get("claimed_author"),
                claimed_title=args.get("claimed_title"),
                top_k=int(args.get("top_k", 3)),
            )
        if tool_name == "search_works":
            return self.search_works(
                query=args.get("query"),
                author=args.get("author"),
                title=args.get("title"),
                dynasty=args.get("dynasty"),
                limit=int(args.get("limit", 10)),
            )
        if tool_name == "get_person_profile":
            return self.get_person_profile(
                name=str(args.get("name", "")),
                dynasty=args.get("dynasty"),
                figure_id=args.get("figure_id"),
            )
        if tool_name == "check_entity_ambiguity":
            return self.check_entity_ambiguity(
                name=str(args.get("name", "")),
                limit=int(args.get("limit", 5)),
            )
        if tool_name == "verify_classic_quote":
            return self.verify_classic_quote(
                quote=str(args.get("quote", "")),
                book_title=args.get("book_title"),
                top_k=int(args.get("top_k", 3)),
            )
        if tool_name == "search_by_imagery":
            return self.search_by_imagery(
                imageries=args.get("imageries", []),
                dynasty=args.get("dynasty"),
                limit=int(args.get("limit", 10)),
            )
        if tool_name == "get_literary_school":
            return self.get_literary_school(
                name=str(args.get("name", "")),
                limit=int(args.get("limit", 20)),
            )
        if tool_name == "resolve_historical_place":
            return self.resolve_historical_place(
                name=str(args.get("name", "")),
                dynasty=args.get("dynasty"),
                limit=int(args.get("limit", 10)),
            )
        if tool_name == "search_poetry_by_meaning":
            return self.search_poetry_by_meaning(
                query=str(args.get("query", "")),
                scope=str(args.get("scope", "all")),
                limit=int(args.get("limit", 8)),
            )
        if tool_name == "audit_cultural_text":
            return self.audit_cultural_text(
                text=str(args.get("text", "")),
                check_figures=args.get("check_figures"),
                check_places=args.get("check_places"),
                max_quotes=int(args.get("max_quotes", 20)),
            )
        raise ValueError(f"未实现的工具路由: {tool_name}")

    def audit_cultural_text(
        self,
        text: str,
        check_figures: Optional[list[str]] = None,
        check_places: Optional[list[str]] = None,
        max_quotes: int = 20,
    ) -> dict[str, Any]:
        """长文/脚本综合文史体检：引文抽取 + 诗文/典籍核查 + 人物消歧 + 地名消解。"""
        t0 = time.perf_counter()
        clean_input = (text or "").strip()
        if not clean_input:
            return make_response(
                "error",
                {"message": "待体检文本不能为空"},
                [],
                [],
                t0,
                license_profile=self.license_profile,
                snapshot_version=self.snapshot_version,
            )

        caps = self.capabilities()
        extracted = extract_quotes_from_text(clean_input, max_quotes=max(1, min(int(max_quotes), 30)))
        quote_items: list[dict[str, Any]] = []
        issues: list[dict[str, Any]] = []
        all_locators: list[dict[str, Any]] = []
        seen_locs: set[str] = set()
        stats = {
            "total_quotes": 0,
            "exact": 0,
            "fuzzy_diff": 0,
            "author_mismatch": 0,
            "classic_match": 0,
            "not_found": 0,
        }
        figure_candidates: list[str] = []
        seen_figs: set[str] = set()

        def _add_locators(locs: list[dict[str, Any]]) -> None:
            for loc in locs[:2]:
                ref = str(loc.get("anchor_ref") or loc.get("evidence_url") or "")
                if ref and ref not in seen_locs and len(all_locators) < 20:
                    seen_locs.add(ref)
                    all_locators.append(loc)

        for quote, author in extracted:
            if author and author not in seen_figs:
                seen_figs.add(author)
                figure_candidates.append(author)

            res = self.verify_quote(quote=quote, claimed_author=author, top_k=2)
            m_type = res["data"].get("match_type", "not_found") if res.get("status") != "error" else "not_found"
            source_kind = "poetry"
            best = res["data"].get("best_match")
            locs = res.get("locators", [])

            if m_type == "not_found" and caps["classics"]:
                cls_res = self.verify_classic_quote(quote=quote, top_k=2)
                cls_type = cls_res["data"].get("match_type", "not_found") if cls_res.get("status") != "error" else "not_found"
                if cls_type != "not_found":
                    m_type = cls_type
                    source_kind = "classic"
                    best = cls_res["data"].get("best_match")
                    locs = cls_res.get("locators", [])
                    stats["classic_match"] += 1

            stats["total_quotes"] += 1
            if m_type in stats:
                stats[m_type] += 1

            _add_locators(locs)
            item = {
                "input_quote": quote,
                "claimed_author": author,
                "source_kind": source_kind,
                "match_type": m_type,
                "best_match": best,
                "locators": locs[:2],
            }
            quote_items.append(item)

            if m_type == "author_mismatch":
                real_author = (best or {}).get("author") or "未知"
                real_title = (best or {}).get("title") or ""
                issues.append({
                    "severity": "high",
                    "category": "author_mismatch",
                    "input_quote": quote,
                    "message": f"作者归属错误：原文实出「{real_author}」《{real_title}》，非「{author}」。",
                })
            elif m_type == "fuzzy_diff":
                issues.append({
                    "severity": "medium",
                    "category": "fuzzy_diff",
                    "input_quote": quote,
                    "diff_spans": (best or {}).get("diff_spans", []),
                    "message": f"引文与标准原文存在字词差异：标准句为「{(best or {}).get('canonical_segment', '')}」。",
                })
            elif m_type == "not_found":
                issues.append({
                    "severity": "info",
                    "category": "not_found",
                    "input_quote": quote,
                    "message": "公版诗文与典籍库未检索到该句原文，建议人工核查出处。",
                })

        for name in (check_figures or []):
            clean_name = str(name).strip()
            if clean_name and clean_name not in seen_figs:
                seen_figs.add(clean_name)
                figure_candidates.append(clean_name)

        temporal_bindings = extract_temporal_bindings(clean_input, self.cross_mart_db)
        for tb in temporal_bindings:
            fig_name = tb.get("figure", "").strip()
            if fig_name and fig_name not in seen_figs:
                seen_figs.add(fig_name)
                figure_candidates.append(fig_name)

        figures: list[dict[str, Any]] = []
        figure_profiles_by_name: dict[str, dict[str, Any]] = {}
        for fname in figure_candidates[:10]:
            amb = self.check_entity_ambiguity(fname, limit=3)
            cands = amb.get("data", {}).get("candidates", []) if amb.get("status") != "error" else []
            prof = self.get_person_profile(fname)
            pdata = prof.get("data") if prof.get("status") != "error" else None
            _add_locators(prof.get("locators", []))
            if pdata:
                figure_profiles_by_name[fname] = pdata
            cross_info = enrich_figure_cross_knowledge(
                (pdata or {}).get("figure_id") or (pdata or {}).get("id") or (pdata or {}).get("anchor_id"),
                self.cross_mart_db,
            )
            figures.append({
                "name": fname,
                "ambiguous": len(cands) > 1,
                "candidate_count": len(cands),
                "profile": pdata,
                "top_imageries": cross_info["top_imageries"],
                "schools": cross_info["schools"],
            })
            if len(cands) > 1:
                issues.append({
                    "severity": "info",
                    "category": "entity_ambiguity",
                    "message": f"人物「{fname}」存在 {len(cands)} 个同名/同字号候选，建议上下文明确朝代。",
                })
            for tiss in check_figure_temporal_conflicts(fname, pdata, temporal_bindings, self.cross_mart_db):
                issues.append(tiss)

        # 引文作者与声称作者时空倒置校验（例如宋代苏轼误署清代纳兰性德之词）
        for qitem in quote_items:
            if qitem.get("match_type") != "author_mismatch":
                continue
            c_author = qitem.get("claimed_author")
            r_author = (qitem.get("best_match") or {}).get("author")
            if not c_author or not r_author or c_author == r_author:
                continue
            c_name = re.sub(r"^(?:先秦时期|先秦|西周|东周|春秋|战国|秦朝|秦代|西汉|东汉|两汉|汉朝|汉代|三国|晋朝|晋代|南北朝|隋朝|隋代|初唐|盛唐|中唐|晚唐|唐朝|唐代|北宋|南宋|两宋|宋朝|宋代|辽代|金代|元朝|元代|晚明|明朝|明代|晚清|清末|清朝|清代|民国)", "", c_author).strip() or c_author
            c_prof = figure_profiles_by_name.get(c_name)
            if not c_prof:
                c_prof_res = self.get_person_profile(c_name)
                if c_prof_res and c_prof_res.get("status") != "error":
                    c_prof = c_prof_res.get("data")
            r_prof_res = self.get_person_profile(r_author) if r_author not in figure_profiles_by_name else None
            r_prof = figure_profiles_by_name.get(r_author) or (
                r_prof_res.get("data") if r_prof_res and r_prof_res.get("status") != "error" else None
            )
            c_death = _parse_int_year((c_prof or {}).get("death_year"))
            r_birth = _parse_int_year((r_prof or {}).get("birth_year"))
            if c_death is not None and r_birth is not None and c_death < r_birth:
                issues.append({
                    "severity": "high",
                    "category": "cross_figure_anachronism",
                    "input_quote": qitem["input_quote"],
                    "message": f"引文时空倒置：「{c_name}」（卒于 {c_death} 年）早于原作者「{r_author}」（生于 {r_birth} 年），不可能引用或创作该句。",
                })

        places: list[dict[str, Any]] = []
        if caps["geo"] and check_places:
            seen_places: set[str] = set()
            for pname in check_places:
                clean_p = str(pname).strip()
                if not clean_p or clean_p in seen_places:
                    continue
                seen_places.add(clean_p)
                pres = self.resolve_historical_place(clean_p, limit=3)
                p_items = pres.get("data", {}).get("items", []) if pres.get("status") != "error" else []
                _add_locators(pres.get("locators", []))
                places.append({"name": clean_p, "matches": p_items})
                if len(places) >= 10:
                    break

        lines = [
            "### 文史体检报告",
            f"- 引文核查：共 {stats['total_quotes']} 条（准确 {stats['exact']} / 字词差异 {stats['fuzzy_diff']} / 作者误署 {stats['author_mismatch']} / 未命中 {stats['not_found']}）",
            f"- 核验人物：{len(figures)} 位；核验地名：{len(places)} 处",
        ]
        if issues:
            lines.append("\n#### 发现的问题与建议")
            for idx, iss in enumerate(issues, 1):
                lines.append(f"{idx}. [{iss['severity']}] {iss['message']}")
        elif stats["total_quotes"] == 0:
            lines.append("\n- 未从正文中抽取到带引号的古诗文引文（未加引号的史实叙述未自动核验）。")
        else:
            lines.append("\n- 已核查引文未发现错漏或作者误署（未加引号的史实叙述不在核查范围内）。")

        audit_scope = {
            "checked_quotes": stats["total_quotes"],
            "checked_figures": [f["name"] for f in figures],
            "checked_places": [p["name"] for p in places],
            "temporal_bindings_checked": len(temporal_bindings),
            "unchecked_note": "已覆盖带引号引文、引号前声称作者、「朝代/年号/公元纪年+人物」时空绑定及显式传入的 check_figures/check_places；其余未加引号的纯叙事史实不在核查范围内。",
        }

        return make_response(
            "ok",
            {
                "summary": stats,
                "issues": issues,
                "items": quote_items,
                "figures": figures,
                "places": places,
                "audit_scope": audit_scope,
                "report_markdown": "\n".join(lines),
            },
            all_locators,
            [],
            t0,
            license_profile=self.license_profile,
            snapshot_version=self.snapshot_version,
        )


_DEFAULT_ENGINE: WenwenEngine | None = None


def get_default_engine() -> WenwenEngine:
    global _DEFAULT_ENGINE
    if _DEFAULT_ENGINE is None:
        profile = os.getenv("WENWEN_LICENSE_PROFILE", "commercial").strip() or "commercial"
        if profile not in VALID_LICENSE_PROFILES:
            profile = "commercial"
        _DEFAULT_ENGINE = WenwenEngine(license_profile=profile)
    return _DEFAULT_ENGINE


def reset_default_engine() -> None:
    global _DEFAULT_ENGINE
    _DEFAULT_ENGINE = None
