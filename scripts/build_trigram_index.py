import re, sqlite3, sys, time
from pathlib import Path

root = Path.cwd()
sys.path.insert(0, str(root))
from src.core.db import POEMS_DB_PATH, WORKS_DB_PATH

PUNCT_RE = re.compile(r"[\s，。！？、；：“”‘’《》【】（）()\[\]\-—·.,!?;:'\"]+")
IDX_PATH = root / "data" / "quote_trigram.db"
if IDX_PATH.exists():
    IDX_PATH.unlink()

t0 = time.perf_counter()
dst = sqlite3.connect(str(IDX_PATH))
dst.executescript("""
    PRAGMA journal_mode=OFF;
    PRAGMA synchronous=OFF;
    PRAGMA temp_store=MEMORY;
    PRAGMA cache_size=-65536;
    CREATE VIRTUAL TABLE trigram_fts USING fts5(
        clean_text, src_db UNINDEXED, record_id UNINDEXED, tokenize='trigram'
    );
""")

def index_source(db_path, src_label, sql):
    src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    cur = src.execute(sql)
    batch, total = [], 0
    for rid, content in cur:
        clean = PUNCT_RE.sub("", content or "")
        if len(clean) >= 4:
            batch.append((clean, src_label, str(rid)))
        if len(batch) >= 20000:
            dst.executemany("INSERT INTO trigram_fts VALUES (?, ?, ?)", batch)
            total += len(batch)
            batch.clear()
            if total % 100000 == 0:
                print(f"[{src_label}] 已索引 {total:,} 条 ({time.perf_counter()-t0:.1f}s)", flush=True)
    if batch:
        dst.executemany("INSERT INTO trigram_fts VALUES (?, ?, ?)", batch)
        total += len(batch)
    dst.commit()
    src.close()
    print(f"[{src_label}] 完成！共 {total:,} 条 ({time.perf_counter()-t0:.1f}s)", flush=True)

index_source(POEMS_DB_PATH, "poems", "SELECT id, content FROM poems WHERE content IS NOT NULL")
index_source(WORKS_DB_PATH, "works", "SELECT id, content FROM works WHERE content IS NOT NULL")

print("正在优化索引结构...", flush=True)
dst.execute("INSERT INTO trigram_fts(trigram_fts) VALUES('optimize')")
dst.commit()
dst.close()
size_mb = IDX_PATH.stat().st_size / (1024 * 1024)
print(f"全部完成！索引文件: {IDX_PATH.name} ({size_mb:.1f} MB)，总耗时 {time.perf_counter()-t0:.1f}s")
