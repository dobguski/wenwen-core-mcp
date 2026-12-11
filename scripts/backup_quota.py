#!/usr/bin/env python3
"""安全热备份 quota.db，并校验备份完整性与保留份数。"""
import os
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

try:
    from dotenv import load_dotenv

    load_dotenv(ROOT_DIR / "config" / ".env")
except ImportError:
    pass


def _resolve_quota_db() -> Path:
    env_path = os.getenv("WENWEN_QUOTA_DB", "").strip()
    if env_path:
        return Path(env_path)
    shared_path = Path("/opt/wenwen-core-mcp/shared/data/quota.db")
    if shared_path.exists():
        return shared_path
    return Path("/opt/wenwen-core-mcp/data/quota.db")


def main() -> int:
    src_path = _resolve_quota_db()
    dst_dir = Path(os.getenv("WENWEN_BACKUP_DIR", "/opt/backups/wenwen"))
    keep_count = int(os.getenv("WENWEN_BACKUP_KEEP", "30"))
    dst_dir.mkdir(parents=True, exist_ok=True)

    if not src_path.exists():
        print(f"SKIP: 源库不存在 {src_path}", file=sys.stderr)
        return 0

    dst_path = dst_dir / f"quota_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
    with closing(sqlite3.connect(str(src_path), timeout=10.0)) as src, closing(
        sqlite3.connect(str(dst_path), timeout=10.0)
    ) as dst:
        src.backup(dst)

    with closing(sqlite3.connect(str(dst_path), timeout=10.0)) as verify_conn:
        check = verify_conn.execute("PRAGMA integrity_check;").fetchone()
        if not check or check[0] != "ok":
            dst_path.unlink(missing_ok=True)
            print(f"FAIL: 备份完整性校验失败: {check}", file=sys.stderr)
            return 1

    backups = sorted(dst_dir.glob("quota_*.db"))
    if keep_count > 0 and len(backups) > keep_count:
        for old in backups[:-keep_count]:
            old.unlink(missing_ok=True)

    print(f"BACKUP_OK: {dst_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
