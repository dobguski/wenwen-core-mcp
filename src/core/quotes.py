import difflib
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional
try:
    import zhconv
except ImportError:  # 可选降级：跨 venv 桥接未装 zhconv 时透传原文，生产环境仍推荐安装 zhconv 以支持繁简互转
    zhconv = None
from .db import (
    POEMS_DB_PATH,
    WORKS_DB_PATH,
    active_db_label,
    build_locator,
    is_mart_mode,
    make_response,
    readonly_conn,
)

_PUNCT_RE = re.compile(r"[\s，。！？、；：“”‘’《》【】（）()\[\]\-—·.,!?;:'\"]+")
_ENV_TRIGRAM = os.getenv("WENWEN_TRIGRAM_DB", "").strip()
TRIGRAM_DB_PATH = (
    Path(_ENV_TRIGRAM)
    if _ENV_TRIGRAM
    else Path(__file__).resolve().parents[2] / "data" / "quote_trigram.db"
)


def _clean_text(t: str) -> str:
    return _PUNCT_RE.sub("", t or "").strip()


def _to_simp(t: str) -> str:
    if zhconv is None:
        return t or ""
    return zhconv.convert(t or "", "zh-cn")


def _to_trad(t: str) -> str:
    if zhconv is None:
        return t or ""
    return zhconv.convert(t or "", "zh-hant")


def _extract_clauses(t: str) -> list[str]:
    out = []
    for c in [x.strip() for x in _PUNCT_RE.split(t or "") if len(x.strip()) >= 3]:
        for v in (c, _to_simp(c), _to_trad(c)):
            if v and v not in out:
                out.append(v)
    return out


def _extract_anchors(q_simp: str) -> list[str]:
    win = 4 if len(q_simp) >= 7 else 3
    bases = [q_simp[i : i + win] for i in range(0, max(1, len(q_simp) - win + 1), 2)]
    if len(q_simp) >= win:
        bases.append(q_simp[-win:])
    out = []
    for b in bases:
        if len(b) >= win:
            for v in (b, _to_trad(b)):
                if v not in out:
                    out.append(v)
    return out[:8]


def _extract_best_window(q_simp: str, full_text: str) -> tuple[str, str, float]:
    full_clean = _clean_text(full_text)
    full_simp = _to_simp(full_clean)
    if not q_simp or not full_simp:
        return "", "", 0.0
    idx = full_simp.find(q_simp)
    if idx != -1:
        return full_clean[idx : idx + len(q_simp)], q_simp, 1.0
    ql = len(q_simp)
    if len(full_simp) <= ql:
        return full_clean, full_simp, difflib.SequenceMatcher(None, q_simp, full_simp).ratio()
    # 短文直接滑窗；长文先用 3/2 字切片定位候选点，避免 O(N) 全文卡死
    if len(full_simp) <= ql + 60:
        positions = range(len(full_simp) - ql + 1)
    else:
        step = max(2, ql // 4)
        probes = [q_simp[i : i + 3] for i in range(0, max(1, ql - 2), step)] + [
            q_simp[:2],
            q_simp[-2:],
        ]
        pos_set = set()
        for p in probes:
            if len(p) < 2:
                continue
            start = 0
            for _ in range(8):
                hit = full_simp.find(p, start)
                if hit == -1:
                    break
                lo = max(0, hit - ql)
                hi = min(len(full_simp) - ql, hit + 2)
                for pos in range(lo, hi + 1):
                    pos_set.add(pos)
                start = hit + 1
                if len(pos_set) >= 120:
                    break
        positions = sorted(pos_set)
    best_r, best_i = 0.0, 0
    for i in positions:
        r = difflib.SequenceMatcher(None, q_simp, full_simp[i : i + ql]).ratio()
        if r > best_r:
            best_r, best_i = r, i
            if best_r >= 0.99:
                break
    return full_clean[best_i : best_i + ql], full_simp[best_i : best_i + ql], best_r


def _compute_diff_spans(a: str, b: str) -> list[dict[str, Any]]:
    return [
        {"type": tag, "input": a[i1:i2], "canonical": b[j1:j2], "pos": i1}
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b).get_opcodes()
        if tag != "equal"
    ]


def _score_rows(rows, db_label: str, table_label: str, q_simp: str) -> list[dict[str, Any]]:
    res, seen = [], set()
    for r in rows:
        rid = str(r["id"])
        if rid in seen:
            continue
        seen.add(rid)
        orig_seg, simp_seg, score = _extract_best_window(q_simp, r["content"] or "")
        if score >= 0.65:
            res.append(
                {
                    "db": db_label,
                    "table": table_label,
                    "record_id": rid,
                    "title": r["title"] or "",
                    "author": r["author"] or "",
                    "dynasty": r["dynasty"] or "",
                    "matched_segment": orig_seg,
                    "matched_segment_simp": simp_seg,
                    "full_excerpt": (r["content"] or "")[:120],
                    "similarity": round(score, 4),
                }
            )
    return res


def _search_fts(
    db_path: str | Path,
    fts_sql: str,
    db_label: str,
    table_label: str,
    q_raw: str,
    q_simp: str,
    limit: int,
) -> list[dict[str, Any]]:
    clauses = _extract_clauses(q_raw)
    if not clauses:
        return []
    with readonly_conn(db_path) as conn:
        try:
            fts_q = " OR ".join(f'"{c}"' for c in clauses)
            rows = conn.execute(fts_sql, (fts_q, limit * 5)).fetchall()
        except sqlite3.OperationalError:
            rows = []
    return _score_rows(rows, db_label, table_label, q_simp)


def _search_trigram(
    q_simp: str,
    limit: int,
    *,
    works_db: str | Path,
    poems_db: str | Path,
    trigram_db: Path,
    mart_mode: bool,
) -> list[dict[str, Any]]:
    if not trigram_db.exists():
        return []
    anchors = _extract_anchors(q_simp)
    if not anchors:
        return []
    fts_q = " OR ".join(f'"{a}"' for a in anchors)
    with readonly_conn(trigram_db) as tconn:
        try:
            hits = tconn.execute(
                "SELECT src_db, record_id FROM trigram_fts WHERE trigram_fts MATCH ? ORDER BY rank LIMIT ?",
                (fts_q, limit * 25),
            ).fetchall()
        except sqlite3.OperationalError:
            return []

    out: list[dict[str, Any]] = []
    db_lbl = active_db_label(str(works_db))

    if mart_mode:
        m_ids = [h["record_id"] for h in hits if h["src_db"] in ("mart_a", "works")][: limit * 12]
        if m_ids:
            ph = ",".join("?" for _ in m_ids)
            with readonly_conn(works_db) as conn:
                rows = conn.execute(
                    f"""
                    SELECT w.id, w.title, COALESCE(NULLIF(w.author, ''), fg.name, '') AS author,
                           w.dynasty, w.content
                    FROM works w
                    LEFT JOIN figures fg ON w.figure_id = fg.id
                    WHERE w.id IN ({ph})
                    """,
                    m_ids,
                ).fetchall()
                out.extend(_score_rows(rows, db_lbl, "works", q_simp))
        return out

    p_ids = [h["record_id"] for h in hits if h["src_db"] == "poems"][: limit * 10]
    w_ids = [h["record_id"] for h in hits if h["src_db"] in ("works", "mart_a")][: limit * 10]
    if p_ids:
        ph = ",".join("?" for _ in p_ids)
        with readonly_conn(poems_db) as conn:
            rows = conn.execute(
                f"SELECT id, title, author, dynasty, content FROM poems WHERE id IN ({ph})",
                p_ids,
            ).fetchall()
            out.extend(_score_rows(rows, "poems.db", "poems", q_simp))
    if w_ids:
        ph = ",".join("?" for _ in w_ids)
        with readonly_conn(works_db) as conn:
            rows = conn.execute(
                f"""
                SELECT w.id, w.title, COALESCE(fg.name, '') AS author, w.dynasty, w.content
                FROM works w
                LEFT JOIN figures fg ON w.figure_id = fg.id
                WHERE w.id IN ({ph})
                """,
                w_ids,
            ).fetchall()
            out.extend(_score_rows(rows, "works.db", "works", q_simp))
    return out


def verify_quote(
    quote: str,
    claimed_author: Optional[str] = None,
    claimed_title: Optional[str] = None,
    top_k: int = 3,
    *,
    works_db: Optional[str | Path] = None,
    poems_db: Optional[str | Path] = None,
    trigram_db: Optional[str | Path] = None,
    mart_mode: Optional[bool] = None,
    license_profile: Optional[str] = None,
    hub_base_url: Optional[str] = None,
    snapshot_version: Optional[str] = None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    q_simp = _to_simp(_clean_text(quote))
    top_k = max(1, min(top_k, 10))
    if len(q_simp) < 3:
        return make_response(
            "error",
            {"message": "引文过短，请至少提供 3 个有效汉字"},
            [],
            [],
            t0,
            license_profile=license_profile,
            snapshot_version=snapshot_version,
        )

    w_db = Path(works_db) if works_db else Path(WORKS_DB_PATH)
    p_db = Path(poems_db) if poems_db else Path(POEMS_DB_PATH)
    t_db = Path(trigram_db) if trigram_db else TRIGRAM_DB_PATH
    use_mart = is_mart_mode() if mart_mode is None else mart_mode

    cands: list[dict[str, Any]] = []
    if use_mart:
        cands = _search_fts(
            w_db,
            """
            SELECT w.id, w.title, COALESCE(NULLIF(w.author, ''), fg.name, '') AS author,
                   w.dynasty, w.content
            FROM works_fts_v2 f
            JOIN works w ON w.id = f.rowid
            LEFT JOIN figures fg ON w.figure_id = fg.id
            WHERE works_fts_v2 MATCH ?
            LIMIT ?
            """,
            active_db_label(str(w_db)),
            "works",
            quote,
            q_simp,
            top_k,
        )
    else:
        cands = _search_fts(
            p_db,
            "SELECT p.id, p.title, p.author, p.dynasty, p.content FROM poems_fts f JOIN poems p ON p.id = f.rowid WHERE poems_fts MATCH ? LIMIT ?",
            "poems.db",
            "poems",
            quote,
            q_simp,
            top_k,
        )
        if not any(c["similarity"] == 1.0 for c in cands):
            cands.extend(
                _search_fts(
                    w_db,
                    "SELECT w.id, w.title, COALESCE(fg.name, '') AS author, w.dynasty, w.content FROM works_fts_v2 f JOIN works w ON w.id = f.rowid LEFT JOIN figures fg ON w.figure_id = fg.id WHERE works_fts_v2 MATCH ? LIMIT ?",
                    "works.db",
                    "works",
                    quote,
                    q_simp,
                    top_k,
                )
            )

    if not cands:
        cands = _search_trigram(
            q_simp,
            top_k,
            works_db=w_db,
            poems_db=p_db,
            trigram_db=t_db,
            mart_mode=use_mart,
        )

    # 去重同 (db, record_id) 并优先高相似度、有作者归属的记录
    deduped: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()
    for c in cands:
        k = (c["db"], c["record_id"])
        if k not in seen_keys:
            seen_keys.add(k)
            deduped.append(c)

    deduped.sort(key=lambda x: (x["similarity"], 1 if x["author"] else 0), reverse=True)
    cands = deduped[:top_k]
    if not cands:
        return make_response(
            "not_found",
            {
                "match_type": "not_found",
                "input_quote": quote,
                "best_match": None,
                "alternatives": [],
            },
            [],
            ["当前诗文库中未收录该引文，请警惕伪作或异文"],
            t0,
            license_profile=license_profile,
            snapshot_version=snapshot_version,
        )

    best = cands[0]
    diffs = _compute_diff_spans(q_simp, best["matched_segment_simp"])
    author_check = "unchecked"
    if claimed_author:
        ca, ba = _to_simp(claimed_author.strip()), _to_simp(best["author"])
        author_check = "matched" if ca and ca in ba else "mismatched"

    match_type = (
        "exact"
        if best["similarity"] == 1.0 and author_check != "mismatched"
        else ("author_mismatch" if author_check == "mismatched" else "fuzzy_diff")
    )
    locators = [
        build_locator(
            db=c["db"],
            table=c["table"],
            record_id=c["record_id"],
            source_label=f"《{c['title']}》·{c['author']}" if c["author"] else f"《{c['title']}》",
            excerpt=c["full_excerpt"],
            entity_type="work",
            hub_base_url=hub_base_url,
        )
        for c in cands
    ]
    return make_response(
        "ok",
        {
            "match_type": match_type,
            "input_quote": quote,
            "best_match": {
                "title": best["title"],
                "author": best["author"],
                "dynasty": best["dynasty"],
                "canonical_segment": best["matched_segment"],
                "similarity": best["similarity"],
                "diff_spans": diffs,
                "author_check": author_check,
                "claimed_author": claimed_author,
            },
            "alternatives": [
                {k: v for k, v in c.items() if k != "matched_segment_simp"} for c in cands[1:]
            ],
        },
        locators,
        [],
        t0,
        license_profile=license_profile,
        snapshot_version=snapshot_version,
    )
