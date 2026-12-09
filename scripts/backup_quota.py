import sqlite3
from datetime import datetime
from pathlib import Path

src_path = Path("/opt/wenwen-core-mcp/data/quota.db")
dst_dir = Path("/opt/backups/wenwen")
dst_dir.mkdir(parents=True, exist_ok=True)

if src_path.exists():
    dst_path = dst_dir / f"quota_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
    with sqlite3.connect(str(src_path)) as src, sqlite3.connect(str(dst_path)) as dst:
        src.backup(dst)
    # 仅保留最近 30 份备份
    for old in sorted(dst_dir.glob("quota_*.db"))[:-30]:
        old.unlink()
    print(f"BACKUP_OK: {dst_path}")
