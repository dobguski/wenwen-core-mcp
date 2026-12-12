import re
import time
from pathlib import Path
from typing import Any, Optional
from .db import (
    POEMS_DB_PATH,
    WORKS_DB_PATH,
    active_db_label,
    build_locator,
    is_mart_mode,
    make_response,
    readonly_conn,
)

_QID_RE = re.compile(r"^Q\d+$")


def search_works(
    query: Optional[str] = None,
    author: Optional[str] = None,
    title: Optional[str] = None,
    dynasty: Optional[str] = None,
    limit: int = 10,
    *,
    works_db: Optional[str | Path] = None,
    poems_db: Optional[str | Path] = None,
    mart_mode: Optional[bool] = None,
    license_profile: Optional[str] = None,
    hub_base_url: Optional[str] = None,
    snapshot_version: Optional[str] = None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    limit = max(1, min(limit, 20))
    items, locators, warnings = [], [], []
    seen: set[tuple[str, str]] = set()

    if not any([query, author, title, dynasty]):
        return make_response(
            "error",
            {"message": "至少提供一个检索条件(query/author/title/dynasty)"},
            [],
            [],
            t0,
            license_profile=license_profile,
            snapshot_version=snapshot_version,
        )

    w_db = Path(works_db) if works_db else Path(WORKS_DB_PATH)
    p_db = Path(poems_db) if poems_db else Path(POEMS_DB_PATH)
    use_mart = is_mart_mode() if mart_mode is None else mart_mode

    if use_mart:
        w_where, w_params = [], []
        if author:
            w_where.append("(w.author LIKE ? OR fg.name LIKE ?)")
            w_params.extend([f"%{author}%", f"%{author}%"])
        if title:
            w_where.append("w.title LIKE ?")
            w_params.append(f"%{title}%")
        if dynasty:
            w_where.append("w.dynasty LIKE ?")
            w_params.append(f"%{dynasty}%")
        if query:
            w_where.append("(w.title LIKE ? OR w.content LIKE ?)")
            w_params.extend([f"%{query}%", f"%{query}%"])

        db_lbl = active_db_label(str(w_db))
        with readonly_conn(w_db) as conn:
            rows = conn.execute(
                f"""
                SELECT w.id, w.title, COALESCE(NULLIF(w.author, ''), fg.name, '') AS author,
                       w.dynasty, w.year, w.location_name, w.content
                FROM works w
                LEFT JOIN figures fg ON w.figure_id = fg.id
                WHERE {' AND '.join(w_where)}
                LIMIT ?
                """,
                w_params + [limit * 2],
            ).fetchall()
            for r in rows:
                key = (r["author"] or "", r["title"] or "")
                if key in seen:
                    continue
                seen.add(key)
                items.append(
                    {
                        "work_id": f"mart_a:{r['id']}",
                        "title": r["title"],
                        "author": r["author"],
                        "dynasty": r["dynasty"],
                        "snippet": (r["content"] or "")[:120],
                        "year": r["year"],
                        "location_name": r["location_name"],
                    }
                )
                locators.append(
                    build_locator(
                        db=db_lbl,
                        table="works",
                        record_id=r["id"],
                        source_label=f"《{r['title']}》·{r['author']}"
                        if r["author"]
                        else f"《{r['title']}》",
                        excerpt=(r["content"] or "")[:80],
                        entity_type="work",
                        hub_base_url=hub_base_url,
                    )
                )
                if len(items) >= limit:
                    break
    else:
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

        with readonly_conn(p_db) as conn:
            rows = conn.execute(
                f"SELECT id, title, author, dynasty, content FROM poems WHERE {' AND '.join(where)} LIMIT ?",
                params + [limit],
            ).fetchall()
            for r in rows:
                key = (r["author"] or "", r["title"] or "")
                if key in seen:
                    continue
                seen.add(key)
                items.append(
                    {
                        "work_id": f"poems:{r['id']}",
                        "title": r["title"],
                        "author": r["author"],
                        "dynasty": r["dynasty"],
                        "snippet": (r["content"] or "")[:120],
                        "year": None,
                        "location_name": None,
                    }
                )
                locators.append(
                    build_locator(
                        db="poems.db",
                        table="poems",
                        record_id=r["id"],
                        source_label=f"《{r['title']}》·{r['author']}",
                        excerpt=(r["content"] or "")[:80],
                        entity_type="work",
                        hub_base_url=hub_base_url,
                    )
                )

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

            with readonly_conn(w_db) as conn:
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
                    items.append(
                        {
                            "work_id": f"works:{r['id']}",
                            "title": r["title"],
                            "author": r["author"],
                            "dynasty": r["dynasty"],
                            "snippet": (r["content"] or "")[:120],
                            "year": r["year"],
                            "location_name": r["location_name"],
                        }
                    )
                    locators.append(
                        build_locator(
                            db="works.db",
                            table="works",
                            record_id=r["id"],
                            source_label=f"《{r['title']}》·{r['author']}",
                            excerpt=(r["content"] or "")[:80],
                            entity_type="work",
                            hub_base_url=hub_base_url,
                        )
                    )

    if any(i["year"] is None for i in items):
        warnings.append("部分作品在当前库中缺少创作年代或创作地点记录")

    status = "ok" if items else "not_found"
    return make_response(
        status,
        {"total_hits": len(items), "items": items},
        locators,
        warnings,
        t0,
        license_profile=license_profile,
        snapshot_version=snapshot_version,
    )


def check_entity_ambiguity(
    name: str,
    limit: int = 5,
    *,
    works_db: Optional[str | Path] = None,
    license_profile: Optional[str] = None,
    hub_base_url: Optional[str] = None,
    snapshot_version: Optional[str] = None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    limit = max(1, min(limit, 15))
    w_db = Path(works_db) if works_db else Path(WORKS_DB_PATH)
    db_lbl = active_db_label(str(w_db))
    with readonly_conn(w_db) as conn:
        rows = conn.execute(
            """
            SELECT id, wikidata_id, name, dynasty, birth_year, death_year, zi, hao,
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
            "wikidata_id": r["wikidata_id"],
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
        build_locator(
            db=db_lbl,
            table="figures",
            record_id=c["figure_id"],
            anchor_id=c["figure_id"],
            source_label=f"{c['name']}（{c['dynasty'] or '朝代未知'}）",
            excerpt=f"字:{c['zi'] or '-'} 号:{c['hao'] or '-'} 作品数:{c['total_works']}",
            entity_type="person",
            hub_base_url=hub_base_url,
        )
        for c in candidates
    ]
    status = "ambiguous" if len(candidates) > 1 else ("ok" if candidates else "not_found")
    return make_response(
        status,
        {"is_ambiguous": len(candidates) > 1, "candidates": candidates},
        locators,
        [],
        t0,
        license_profile=license_profile,
        snapshot_version=snapshot_version,
    )


def get_person_profile(
    name: str,
    dynasty: Optional[str] = None,
    figure_id: Optional[str | int] = None,
    *,
    works_db: Optional[str | Path] = None,
    license_profile: Optional[str] = None,
    hub_base_url: Optional[str] = None,
    snapshot_version: Optional[str] = None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    warnings = []
    w_db = Path(works_db) if works_db else Path(WORKS_DB_PATH)
    db_lbl = active_db_label(str(w_db))
    with readonly_conn(w_db) as conn:
        if figure_id is not None:
            row = conn.execute("SELECT * FROM figures WHERE id = ?", (str(figure_id),)).fetchone()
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
            return make_response(
                "not_found",
                {"message": f"未找到人物: {name}"},
                [],
                [],
                t0,
                license_profile=license_profile,
                snapshot_version=snapshot_version,
            )

        top_works = [
            r["title"]
            for r in conn.execute(
                "SELECT title FROM works WHERE figure_id = ? LIMIT 5", (row["id"],)
            ).fetchall()
        ]

    birth_year = row["birth_year"]
    birthplace = row["birthplace"]
    if birthplace and _QID_RE.match(str(birthplace).strip()):
        birthplace = None
    if not birth_year:
        warnings.append("该人物生年未收录")
    if not birthplace:
        warnings.append("该人物籍贯未收录")

    data = {
        "figure_id": row["id"],
        "wikidata_id": row["wikidata_id"],
        "canonical_name": row["name"],
        "dynasty": row["dynasty"],
        "zi": row["zi"],
        "hao": row["hao"],
        "alt_names": row["alt_names"],
        "birth_year": birth_year,
        "death_year": row["death_year"],
        "birthplace": birthplace,
        "bio": (row["bio"] or "")[:300],
        "works_count": row["works_count"],
        "poems_count": row["poems_count"],
        "top_works": top_works,
    }
    locators = [
        build_locator(
            db=db_lbl,
            table="figures",
            record_id=row["id"],
            anchor_id=row["id"],
            source_label=f"{row['name']}（{row['dynasty'] or '朝代未知'}）",
            excerpt=(row["bio"] or "")[:100],
            entity_type="person",
            hub_base_url=hub_base_url,
        )
    ]
    return make_response(
        "ok",
        data,
        locators,
        warnings,
        t0,
        license_profile=license_profile,
        snapshot_version=snapshot_version,
    )
