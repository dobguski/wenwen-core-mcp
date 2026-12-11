#!/usr/bin/env python3
"""定期清理 quota.db 过期用量与审计记录，履约 PRIVACY.md 数据保留期承诺。

用法：
    python scripts/cleanup_quota.py --dry-run
    python scripts/cleanup_quota.py --ip-days 90 --audit-days 180 --usage-days 365
"""
import argparse
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT_DIR = str(Path(__file__).resolve().parents[1])
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from dotenv import load_dotenv

load_dotenv(Path(ROOT_DIR) / "config" / ".env")

from src.verify_api.quota import WENWEN_TZ, _conn, _immediate_tx, init_db  # noqa: E402


def prune_expired_records(
    ip_days: int = 90,
    audit_days: int = 180,
    usage_days: int = 365,
    dry_run: bool = False,
) -> dict[str, int]:
    """清理超期表记录；不触碰 api_keys / web_codes / server_meta 主表。"""
    init_db()
    today_dt = datetime.now(WENWEN_TZ).date()
    ip_cutoff = (today_dt - timedelta(days=ip_days)).isoformat()
    usage_cutoff = (today_dt - timedelta(days=usage_days)).isoformat()
    audit_cutoff = (datetime.now(timezone.utc) - timedelta(days=audit_days)).isoformat()

    counts: dict[str, int] = {}
    with _conn() as conn:
        if dry_run:
            counts["ip_quota"] = conn.execute(
                "SELECT COUNT(*) FROM ip_quota WHERE day < ?", (ip_cutoff,)
            ).fetchone()[0]
            counts["mcp_audit_log"] = conn.execute(
                "SELECT COUNT(*) FROM mcp_audit_log WHERE ts < ?", (audit_cutoff,)
            ).fetchone()[0]
            counts["api_key_daily_usage"] = conn.execute(
                "SELECT COUNT(*) FROM api_key_daily_usage WHERE day < ?", (usage_cutoff,)
            ).fetchone()[0]
            counts["web_code_usage"] = conn.execute(
                "SELECT COUNT(*) FROM web_code_usage WHERE day < ?", (usage_cutoff,)
            ).fetchone()[0]
            return counts

        with _immediate_tx(conn):
            counts["ip_quota"] = conn.execute(
                "DELETE FROM ip_quota WHERE day < ?", (ip_cutoff,)
            ).rowcount
            counts["mcp_audit_log"] = conn.execute(
                "DELETE FROM mcp_audit_log WHERE ts < ?", (audit_cutoff,)
            ).rowcount
            counts["api_key_daily_usage"] = conn.execute(
                "DELETE FROM api_key_daily_usage WHERE day < ?", (usage_cutoff,)
            ).rowcount
            counts["web_code_usage"] = conn.execute(
                "DELETE FROM web_code_usage WHERE day < ?", (usage_cutoff,)
            ).rowcount
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ip-days", type=int, default=int(os.getenv("WENWEN_RETENTION_IP_DAYS", "90")))
    parser.add_argument("--audit-days", type=int, default=int(os.getenv("WENWEN_RETENTION_AUDIT_DAYS", "180")))
    parser.add_argument("--usage-days", type=int, default=int(os.getenv("WENWEN_RETENTION_USAGE_DAYS", "365")))
    parser.add_argument("--dry-run", action="store_true", help="仅统计待清理行数，不实际删除")
    args = parser.parse_args()

    result = prune_expired_records(
        ip_days=args.ip_days,
        audit_days=args.audit_days,
        usage_days=args.usage_days,
        dry_run=args.dry_run,
    )
    mode = "DRY_RUN" if args.dry_run else "CLEANED"
    summary = ", ".join(f"{k}={v}" for k, v in result.items())
    print(f"{mode}: {summary}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
