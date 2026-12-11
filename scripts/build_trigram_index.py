"""离线构建单篇诗文三字倒排索引（FTS5 trigram）。

默认模式（商业 Mart-A）：
    python scripts/build_trigram_index.py \
        --mart-db E:\\AI探索学习\\_data_hub\\marts\\wenwen_mart_a.db \
        --out E:\\AI探索学习\\_data_hub\\marts\\quote_trigram_poetry.db

若未传 --mart-db 且环境变量 WENWEN_MART_DB 已设置，自动从 WENWEN_MART_DB 构建；
传入 --legacy 时则回退从 WORKS_DB_PATH / POEMS_DB_PATH 构建（自动排除 daizhigev20 总集与无主 hf-poetry）。
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.db import MART_DB_PATH, POEMS_DB_PATH, WORKS_DB_PATH  # noqa: E402

PUNCT_RE = re.compile(r"[\s，。！？、；：“”‘’《》【】（）()\[\]\-—·.,!?;:'\"]+")


def _open_ro(db_path: Path) -> sqlite3.Connection:
    if not db_path.exists():
        raise FileNotFoundError(f"源库不存在: {db_path}")
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA query_only = ON;")
    return conn


def _index_query(
    dst: sqlite3.Connection,
    src_path: Path,
    src_label: str,
    sql: str,
    t0: float,
) -> tuple[int, int]:
    src = _open_ro(src_path)
    cur = src.execute(sql)
    batch: list[tuple[str, str, str]] = []
    total = 0
    chars = 0
    for rid, content in cur:
        clean = PUNCT_RE.sub("", content or "")
        if len(clean) >= 4:
            batch.append((clean, src_label, str(rid)))
            chars += len(clean)
        if len(batch) >= 25000:
            dst.executemany("INSERT INTO trigram_fts VALUES (?, ?, ?)", batch)
            total += len(batch)
            batch.clear()
            if total % 100000 == 0:
                print(
                    f"[{src_label}] 已索引 {total:,} 篇 ({time.perf_counter()-t0:.1f}s)",
                    flush=True,
                )
    if batch:
        dst.executemany("INSERT INTO trigram_fts VALUES (?, ?, ?)", batch)
        total += len(batch)
        batch.clear()
    dst.commit()
    src.close()
    print(
        f"[{src_label}] 完成: {total:,} 篇, {chars:,} 字符 ({time.perf_counter()-t0:.1f}s)",
        flush=True,
    )
    return total, chars


def main() -> None:
    parser = argparse.ArgumentParser(description="构建单篇诗文缩容 FTS5 trigram 索引")
    parser.add_argument("--mart-db", type=Path, default=Path(MART_DB_PATH) if MART_DB_PATH else None)
    parser.add_argument(
        "--out",
        type=Path,
        default=ROOT / "data" / "quote_trigram_poetry.db",
    )
    parser.add_argument("--legacy", action="store_true", help="回退读取 WORKS_DB_PATH + POEMS_DB_PATH")
    args = parser.parse_args()

    out_path: Path = args.out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_suffix(".db.tmp")
    if tmp_path.exists():
        tmp_path.unlink()

    t0 = time.perf_counter()
    dst = sqlite3.connect(str(tmp_path))
    dst.executescript(
        """
        PRAGMA journal_mode=OFF;
        PRAGMA synchronous=OFF;
        PRAGMA temp_store=MEMORY;
        PRAGMA cache_size=-131072;
        CREATE VIRTUAL TABLE trigram_fts USING fts5(
            clean_text, src_db UNINDEXED, record_id UNINDEXED, tokenize='trigram'
        );
        """
    )

    if args.mart_db and not args.legacy:
        _index_query(
            dst,
            args.mart_db,
            "mart_a",
            "SELECT id, content FROM works WHERE doc_layer = 'single_work' AND content IS NOT NULL",
            t0,
        )
    else:
        _index_query(
            dst,
            Path(WORKS_DB_PATH),
            "works",
            "SELECT id, content FROM works WHERE content IS NOT NULL AND source NOT LIKE '%daizhigev20%'",
            t0,
        )
        if Path(POEMS_DB_PATH).exists() and Path(POEMS_DB_PATH) != Path(WORKS_DB_PATH):
            _index_query(
                dst,
                Path(POEMS_DB_PATH),
                "poems",
                "SELECT id, content FROM poems WHERE source = 'chinese-poetry' AND content IS NOT NULL",
                t0,
            )

    print("正在优化索引结构...", flush=True)
    dst.execute("INSERT INTO trigram_fts(trigram_fts) VALUES('optimize')")
    dst.commit()
    qc = dst.execute("PRAGMA quick_check;").fetchone()[0]
    if qc != "ok":
        dst.close()
        raise RuntimeError(f"trigram quick_check 失败: {qc}")
    dst.execute("PRAGMA journal_mode=DELETE;")
    dst.close()

    os.replace(tmp_path, out_path)
    size_mb = out_path.stat().st_size / (1024 * 1024)
    print(f"全部完成！索引文件: {out_path} ({size_mb:.2f} MB)，总耗时 {time.perf_counter()-t0:.1f}s")


if __name__ == "__main__":
    main()
