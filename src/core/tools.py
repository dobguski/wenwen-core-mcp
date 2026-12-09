import time
from typing import Any, Optional
from .db import POEMS_DB_PATH, WORKS_DB_PATH, make_response, readonly_conn


def search_works(
    query: Optional[str] = None,
    author: Optional[str] = None,
    title: Optional[str] = None,
    dynasty: Optional[str] = None,
    limit: int = 10,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    limit = max(1, min(limit, 20))
    items, locators, warnings = [], [], []
    seen = set()

    where, params = [], []
    if author:
        where.append("author LIKE ?")
        params.append(f"%{author}%")
    if title:
        where.append("title LIKE ?")
        params.append(f"%{title}%")
    if dynasty:
        where.append("dynasty LIKE ?")
        params.append(f"%{dynasty}%")
    if query:
        where.append("(title LIKE ? OR content LIKE ?)")
        params.extend([f"%{query}%", f"%{query}%"])

    if not where:
        return make_response("error", {"message": "至少提供一个检索条件(query/author/title/dynasty)"}, [], [], t0)

    with readonly_conn(POEMS_DB_PATH) as conn:
        rows = conn.execute(
            f"SELECT id, title, author, dynasty, content FROM poems WHERE {' AND '.join(where)} LIMIT ?",
            params + [limit],
        ).fetchall()
        for r in rows:
            key = (r["author"] or "", r["title"] or "")
            if key in seen:
                continue
            seen.add(key)
            items.append({
                "work_id": f"poems:{r['id']}",
                "title": r["title"],
                "author": r["author"],
                "dynasty": r["dynasty"],
                "snippet": (r["content"] or "")[:120],
                "year": None,
                "location_name": None,
            })
            locators.append({
                "db": "poems.db",
                "table": "poems",
                "record_id": str(r["id"]),
                "source_label": f"《{r['title']}》·{r['author']}",
                "excerpt": (r["content"] or "")[:80],
            })

    if len(items) < limit:
        w_where, w_params = [], []
        if author:
            w_where.append("fg.name LIKE ?")
            w_params.append(f"%{author}%")
        if title:
            w_where.append("w.title LIKE ?")
            w_params.append(f"%{title}%")
        if dynasty:
            w_where.append("w.dynasty LIKE ?")
            w_params.append(f"%{dynasty}%")
        if query:
            w_where.append("(w.title LIKE ? OR w.content LIKE ?)")
            w_params.extend([f"%{query}%", f"%{query}%"])

        with readonly_conn(WORKS_DB_PATH) as conn:
            rows = conn.execute(
                f"""
                SELECT w.id, w.title, COALESCE(fg.name, '') AS author, w.dynasty,
                       w.year, w.location_name, w.content
                FROM works w
                LEFT JOIN figures fg ON w.figure_id = fg.id
                WHERE {' AND '.join(w_where)}
                LIMIT ?
                """,
                w_params + [limit - len(items)],
            ).fetchall()
            for r in rows:
                key = (r["author"] or "", r["title"] or "")
                if key in seen:
                    continue
                seen.add(key)
                items.append({
                    "work_id": f"works:{r['id']}",
                    "title": r["title"],
                    "author": r["author"],
                    "dynasty": r["dynasty"],
                    "snippet": (r["content"] or "")[:120],
                    "year": r["year"],
                    "location_name": r["location_name"],
                })
                locators.append({
                    "db": "works.db",
                    "table": "works",
                    "record_id": str(r["id"]),
                    "source_label": f"《{r['title']}》·{r['author']}",
                    "excerpt": (r["content"] or "")[:80],
                })

    if any(i["year"] is None for i in items):
        warnings.append("部分作品在当前库中缺少创作年代或创作地点记录")

    status = "ok" if items else "not_found"
    return make_response(status, {"total_hits": len(items), "items": items}, locators, warnings, t0)


def check_entity_ambiguity(name: str, limit: int = 5) -> dict[str, Any]:
    t0 = time.perf_counter()
    limit = max(1, min(limit, 15))
    with readonly_conn(WORKS_DB_PATH) as conn:
        rows = conn.execute(
            """
            SELECT id, cbdb_id, name, dynasty, birth_year, death_year, zi, hao,
                   COALESCE(works_count, 0) + COALESCE(poems_count, 0) AS total_works
            FROM figures
            WHERE name = ? OR alt_names LIKE ? OR zi LIKE ? OR hao LIKE ?
            ORDER BY (name = ?) DESC, total_works DESC
            LIMIT ?
            """,
            (name, f"%{name}%", f"%{name}%", f"%{name}%", name, limit),
        ).fetchall()

    candidates = [
        {
            "figure_id": r["id"],
            "cbdb_id": r["cbdb_id"],
            "name": r["name"],
            "dynasty": r["dynasty"],
            "birth_year": r["birth_year"],
            "death_year": r["death_year"],
            "zi": r["zi"],
            "hao": r["hao"],
            "total_works": r["total_works"],
        }
        for r in rows
    ]
    locators = [
        {
            "db": "works.db",
            "table": "figures",
            "record_id": str(c["figure_id"]),
            "source_label": f"{c['name']}（{c['dynasty'] or '朝代未知'}）",
            "excerpt": f"字:{c['zi'] or '-'} 号:{c['hao'] or '-'} 作品数:{c['total_works']}",
        }
        for c in candidates
    ]
    status = "ambiguous" if len(candidates) > 1 else ("ok" if candidates else "not_found")
    return make_response(status, {"is_ambiguous": len(candidates) > 1, "candidates": candidates}, locators, [], t0)


def get_person_profile(
    name: str,
    dynasty: Optional[str] = None,
    figure_id: Optional[int] = None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    warnings = []
    with readonly_conn(WORKS_DB_PATH) as conn:
        if figure_id is not None:
            row = conn.execute("SELECT * FROM figures WHERE id = ?", (figure_id,)).fetchone()
        elif dynasty:
            row = conn.execute(
                "SELECT * FROM figures WHERE name = ? AND dynasty LIKE ? ORDER BY works_count DESC LIMIT 1",
                (name, f"%{dynasty}%"),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM figures WHERE name = ? ORDER BY works_count DESC LIMIT 1",
                (name,),
            ).fetchone()

        if not row:
            return make_response("not_found", {"message": f"未找到人物: {name}"}, [], [], t0)

        cbdb = None
        if row["cbdb_id"]:
            cbdb = conn.execute(
                "SELECT addr_name, office_highest, alt_names_json, cbdb_notes FROM cbdb_personae WHERE cbdb_id = ?",
                (row["cbdb_id"],),
            ).fetchone()

        top_works = [
            r["title"]
            for r in conn.execute(
                "SELECT title FROM works WHERE figure_id = ? LIMIT 5", (row["id"],)
            ).fetchall()
        ]

    birth_year = row["birth_year"]
    birthplace = row["birthplace"] or (cbdb["addr_name"] if cbdb else None)
    if not birth_year:
        warnings.append("该人物生年未收录")
    if not birthplace:
        warnings.append("该人物籍贯未收录")

    data = {
        "figure_id": row["id"],
        "cbdb_id": row["cbdb_id"],
        "canonical_name": row["name"],
        "dynasty": row["dynasty"],
        "zi": row["zi"],
        "hao": row["hao"],
        "alt_names": row["alt_names"],
        "birth_year": birth_year,
        "death_year": row["death_year"],
        "birthplace": birthplace,
        "office_highest": cbdb["office_highest"] if cbdb else None,
        "bio": (row["bio"] or "")[:300],
        "works_count": row["works_count"],
        "poems_count": row["poems_count"],
        "top_works": top_works,
    }
    locators = [{
        "db": "works.db",
        "table": "figures",
        "record_id": str(row["id"]),
        "source_label": f"{row['name']}（{row['dynasty'] or '朝代未知'}）",
        "excerpt": (row["bio"] or "")[:100],
    }]
    return make_response("ok", data, locators, warnings, t0)


def search_shiji_events(
    keyword: str,
    chapter_title: Optional[str] = None,
    limit: int = 10,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    limit = max(1, min(limit, 20))
    where = ["(e.name LIKE ? OR e.description LIKE ? OR e.quote LIKE ?)"]
    params: list[Any] = [f"%{keyword}%", f"%{keyword}%", f"%{keyword}%"]

    if chapter_title:
        where.append("e.chapter_name LIKE ?")
        params.append(f"%{chapter_title}%")

    with readonly_conn(WORKS_DB_PATH) as conn:
        rows = conn.execute(
            f"""
            SELECT e.id, e.shiji_id, e.name, e.year, e.chapter_id, e.chapter_name,
                   e.description, e.quote, e.era
            FROM shiji_events e
            WHERE {' AND '.join(where)}
            LIMIT ?
            """,
            params + [limit],
        ).fetchall()

    items = [
        {
            "event_id": r["id"],
            "shiji_id": r["shiji_id"],
            "name": r["name"],
            "year": r["year"],
            "era": r["era"],
            "chapter_id": r["chapter_id"],
            "chapter_title": r["chapter_name"],
            "summary": r["description"],
            "original_excerpt": r["quote"],
        }
        for r in rows
    ]
    locators = [
        {
            "db": "works.db",
            "table": "shiji_events",
            "record_id": str(r["id"]),
            "source_label": f"《史记·{r['chapter_name']}》",
            "excerpt": (r["quote"] or r["description"] or "")[:100],
        }
        for r in rows
    ]
    status = "ok" if items else "not_found"
    return make_response(status, {"items": items}, locators, [], t0)