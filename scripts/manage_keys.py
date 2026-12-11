import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT_DIR = str(Path(__file__).resolve().parents[1])
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from dotenv import load_dotenv

# 与管理端应用读取同一份 DB 配置；必须在导入 quota 之前加载
load_dotenv(Path(ROOT_DIR) / "config" / ".env")

from src.verify_api.quota import _conn, _init_db, generate_api_key  # noqa: E402


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _normalize_prefix(prefix: str) -> str:
    value = (prefix or "").strip()
    if len(value) < 12:
        raise SystemExit("前缀至少 12 位（例如 ww_live_ab12），避免误伤其他密钥")
    return value


def _find_matches(conn, prefix: str):
    pattern = _escape_like(prefix) + "%"
    return conn.execute(
        "SELECT * FROM api_keys WHERE key_prefix LIKE ? ESCAPE '\\' ORDER BY created_at DESC",
        (pattern,),
    ).fetchall()


def _print_rows(rows) -> None:
    for row in rows:
        print(f"  {row['key_prefix']}  {row['owner']}  active={row['is_active']}")


def cmd_create(args):
    _init_db()
    raw_key, k_hash, prefix = generate_api_key()
    now_iso = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute(
            """
            INSERT INTO api_keys(key_hash, key_prefix, owner, daily_limit, total_quota, total_used, is_active, created_at)
            VALUES(?,?,?,?,?,0,1,?)
            """,
            (k_hash, prefix, args.owner, args.daily, args.total, now_iso),
        )
        conn.commit()
    print("=== 新建 API Key 成功（明文仅显示这一次，请妥善保存） ===")
    print(f"Owner      : {args.owner}")
    print(f"API Key    : {raw_key}")
    print(f"Daily Limit: {args.daily} (-1为不限)")
    print(f"Total Quota: {args.total} (-1为不限)")


def cmd_list(_args):
    _init_db()
    with _conn() as conn:
        rows = conn.execute("SELECT * FROM api_keys ORDER BY created_at DESC").fetchall()
    if not rows:
        print("暂无 API Key 记录")
        return
    print(f"{'Prefix':<18} {'Owner':<14} {'Active':<6} {'Daily':<7} {'TotalUsed/Quota':<18} {'LastUsed'}")
    print("-" * 85)
    for r in rows:
        tq = "∞" if r["total_quota"] < 0 else str(r["total_quota"])
        dl = "∞" if r["daily_limit"] < 0 else str(r["daily_limit"])
        print(
            f"{r['key_prefix']:<18} {r['owner']:<14} {r['is_active']:<6} {dl:<7} "
            f"{r['total_used']}/{tq:<15} {r['last_used_at'] or '-'}"
        )


def cmd_revoke(args):
    prefix = _normalize_prefix(args.prefix)
    _init_db()
    with _conn() as conn:
        rows = _find_matches(conn, prefix)
        if not rows:
            print(f"未找到匹配前缀 {prefix} 的 API Key（注意：前缀只保留前 14 位）")
            return
        if len(rows) > 1 and not args.force:
            print(f"匹配到 {len(rows)} 条，未执行。请加长前缀，或加 --force 确认全部吊销：")
            _print_rows(rows)
            return
        for row in rows:
            conn.execute("UPDATE api_keys SET is_active=0 WHERE key_hash=?", (row["key_hash"],))
        conn.commit()
    print(f"已吊销匹配前缀 {prefix} 的密钥数量: {len(rows)}")


def cmd_topup(args):
    prefix = _normalize_prefix(args.prefix)
    _init_db()
    with _conn() as conn:
        rows = _find_matches(conn, prefix)
        if not rows:
            print(f"未找到匹配前缀 {prefix} 的 API Key（注意：前缀只保留前 14 位）")
            return
        if len(rows) > 1 and not args.force:
            print(f"匹配到 {len(rows)} 条，未执行。请加长前缀，或加 --force 确认全部更新：")
            _print_rows(rows)
            return
        for row in rows:
            new_daily = args.daily if args.daily is not None else row["daily_limit"]
            new_total = row["total_quota"]
            if args.add_total is not None:
                new_total = args.add_total if new_total < 0 else new_total + args.add_total
            conn.execute(
                "UPDATE api_keys SET daily_limit=?, total_quota=? WHERE key_hash=?",
                (new_daily, new_total, row["key_hash"]),
            )
            if args.reactivate:
                conn.execute("UPDATE api_keys SET is_active=1 WHERE key_hash=?", (row["key_hash"],))
            flag = "（已重新激活）" if args.reactivate else ""
            print(
                f"已更新 {row['key_prefix']} ({row['owner']}): "
                f"daily_limit={new_daily}, total_quota={new_total}{flag}"
            )
        conn.commit()


def main():
    parser = argparse.ArgumentParser(description="问问有文化 Remote MCP API Key 管理工具")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_create = sub.add_parser("create", help="签发新 API Key")
    p_create.add_argument("--owner", required=True, help="持有人或客户名称")
    p_create.add_argument("--daily", type=int, default=100, help="每日调用上限（-1 为不限）")
    p_create.add_argument("--total", type=int, default=-1, help="总调用次数包（-1 为不限）")
    p_create.set_defaults(func=cmd_create)

    p_list = sub.add_parser("list", help="列出所有 API Key 及用量")
    p_list.set_defaults(func=cmd_list)

    p_revoke = sub.add_parser("revoke", help="吊销指定前缀的 API Key")
    p_revoke.add_argument("prefix", help="至少 12 位，如 ww_live_ab12")
    p_revoke.add_argument("--force", action="store_true", help="匹配到多条时确认全部吊销")
    p_revoke.set_defaults(func=cmd_revoke)

    p_topup = sub.add_parser("topup", help="调整日限额或追加总次数包")
    p_topup.add_argument("prefix", help="至少 12 位，如 ww_live_ab12")
    p_topup.add_argument("--daily", type=int, default=None, help="新的每日上限")
    p_topup.add_argument("--add-total", type=int, default=None, help="追加的总次数")
    p_topup.add_argument("--force", action="store_true", help="匹配到多条时确认全部更新")
    p_topup.add_argument("--reactivate", action="store_true", help="同时把已吊销的密钥重新激活")
    p_topup.set_defaults(func=cmd_topup)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
