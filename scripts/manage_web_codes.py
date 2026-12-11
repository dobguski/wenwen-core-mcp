import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT_DIR = str(Path(__file__).resolve().parents[1])
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from dotenv import load_dotenv

# 与 app.py 读取同一份 DB 配置；必须在导入 quota 之前加载
load_dotenv(Path(ROOT_DIR) / "config" / ".env")

from src.verify_api.quota import (  # noqa: E402
    WEB_CODE_DAILY_LIMIT,
    _conn,
    _init_db,
    _today,
    generate_web_code,
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _normalize_prefix(prefix: str) -> str:
    value = (prefix or "").strip()
    if len(value) < 12:
        raise SystemExit("前缀至少 12 位（例如 ww_web_AB12CD），避免误伤其他口令")
    return value


def _find_matches(conn, prefix: str):
    pattern = _escape_like(prefix) + "%"
    return conn.execute(
        "SELECT * FROM web_codes WHERE code_prefix LIKE ? ESCAPE '\\' ORDER BY created_at DESC",
        (pattern,),
    ).fetchall()


def _print_rows(rows) -> None:
    for row in rows:
        print(f"  {row['code_prefix']}  {row['owner']}  active={row['is_active']}")


def cmd_create(args):
    _init_db()
    raw_code, code_hash, prefix = generate_web_code()
    now = _now()
    if args.days < 0:
        raise SystemExit("--days 不能为负数；永久卡请用 0")
    days = args.days
    if args.activate_now:
        first_used_at = now.isoformat()
        expires_at = None if days == 0 else (now + timedelta(days=days)).isoformat()
    else:
        first_used_at = None
        expires_at = None

    with _conn() as conn:
        conn.execute(
            """
            INSERT INTO web_codes(
                code_hash, code_prefix, owner, expires_at, duration_days,
                first_used_at, daily_limit, is_active, created_at
            ) VALUES(?,?,?,?,?,?,?,1,?)
            """,
            (
                code_hash,
                prefix,
                args.owner,
                expires_at,
                days,
                first_used_at,
                args.daily,
                now.isoformat(),
            ),
        )
        conn.commit()

    if days == 0:
        plan = "永久"
    elif args.activate_now:
        plan = f"已激活，至 {expires_at}"
    else:
        plan = f"未激活，首次使用后 {days} 天"
    print("=== 新建 Web 口令成功（明文仅显示这一次，请立即保存） ===")
    print(f"Owner       : {args.owner}")
    print(f"Code        : {raw_code}")
    print(f"Plan        : {plan}")
    print(f"Daily Limit : {args.daily}（0 表示不限）")


def cmd_list(_args):
    _init_db()
    today = _today()
    with _conn() as conn:
        rows = conn.execute(
            """
            SELECT w.*, COALESCE((
                SELECT u.count FROM web_code_usage u
                WHERE u.code_hash = w.code_hash AND u.day = ?
            ), 0) AS today_used
            FROM web_codes w
            ORDER BY w.created_at DESC
            """,
            (today,),
        ).fetchall()
    if not rows:
        print("暂无 Web 口令记录")
        return
    print(f"{'Prefix':<20} {'Owner':<16} {'Active':<6} {'Plan':<30} {'Today':<8} {'LastUsed'}")
    print("-" * 120)
    for r in rows:
        if r["expires_at"]:
            plan = f"至 {r['expires_at'][:19]}"
        elif (r["duration_days"] or 0) > 0:
            plan = f"未激活/{r['duration_days']}天"
        else:
            plan = "永久"
        daily_limit = r["daily_limit"] if r["daily_limit"] > 0 else "∞"
        print(
            f"{r['code_prefix']:<20} {r['owner']:<16} {r['is_active']:<6} {plan:<30} "
            f"{r['today_used']}/{daily_limit:<5} {r['last_used_at'] or '-'}"
        )


def cmd_revoke(args):
    prefix = _normalize_prefix(args.prefix)
    _init_db()
    with _conn() as conn:
        rows = _find_matches(conn, prefix)
        if not rows:
            print(f"未找到匹配前缀 {prefix} 的口令（注意：前缀只保留前 14 位）")
            return
        if len(rows) > 1 and not args.force:
            print(f"匹配到 {len(rows)} 条，未执行。请加长前缀，或加 --force 确认全部吊销：")
            _print_rows(rows)
            return
        for row in rows:
            conn.execute("UPDATE web_codes SET is_active=0 WHERE code_hash=?", (row["code_hash"],))
        conn.commit()
    print(f"已吊销匹配前缀 {prefix} 的口令数量: {len(rows)}")


def _parse_expiry(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _extend_action(row, days: int, now: datetime) -> tuple[str, object]:
    """返回 (kind, value)：expires=新到期时间；duration=新天数；noop=永久卡。"""
    expires_at = row["expires_at"]
    duration_days = row["duration_days"] or 0
    if expires_at:
        current = _parse_expiry(expires_at)
        base = max(now, current) if current else now
        return "expires", (base + timedelta(days=days)).isoformat()
    if row["first_used_at"] is None and duration_days > 0:
        return "duration", duration_days + days
    return "noop", None


def cmd_extend(args):
    if args.days <= 0:
        raise SystemExit("--days 必须大于 0")
    prefix = _normalize_prefix(args.prefix)
    _init_db()
    now = _now()
    with _conn() as conn:
        rows = _find_matches(conn, prefix)
        if not rows:
            print(f"未找到匹配前缀 {prefix} 的口令（注意：前缀只保留前 14 位）")
            return
        if len(rows) > 1 and not args.force:
            print(f"匹配到 {len(rows)} 条，未执行。请加长前缀，或加 --force 确认全部续期：")
            _print_rows(rows)
            return
        for row in rows:
            kind, value = _extend_action(row, args.days, now)
            if kind == "expires":
                conn.execute(
                    "UPDATE web_codes SET expires_at=? WHERE code_hash=?",
                    (value, row["code_hash"]),
                )
                result = f"已延期至 {value}"
            elif kind == "duration":
                conn.execute(
                    "UPDATE web_codes SET duration_days=? WHERE code_hash=?",
                    (value, row["code_hash"]),
                )
                result = f"未激活，有效期延长为 {value} 天"
            else:
                result = "永久卡，无需延期"
            if args.reactivate:
                conn.execute("UPDATE web_codes SET is_active=1 WHERE code_hash=?", (row["code_hash"],))
                result += "，并已重新激活"
            print(f"{row['code_prefix']}（{row['owner']}）：{result}")
        conn.commit()


def main():
    parser = argparse.ArgumentParser(description="问问有文化 Web 月卡口令管理工具")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_create = sub.add_parser("create", help="签发新的 Web 口令")
    p_create.add_argument("--owner", required=True, help="买家/客户名称")
    p_create.add_argument("--days", type=int, default=30, help="有效天数；0 表示永久")
    p_create.add_argument(
        "--activate-now",
        action="store_true",
        help="立即开始计时（默认首次使用时才开始计时，适合预制卡密池）",
    )
    p_create.add_argument(
        "--daily",
        type=int,
        default=WEB_CODE_DAILY_LIMIT,
        help=f"每日核查上限；0 表示不限（默认 {WEB_CODE_DAILY_LIMIT}）",
    )
    p_create.set_defaults(func=cmd_create)

    p_list = sub.add_parser("list", help="列出所有 Web 口令及用量")
    p_list.set_defaults(func=cmd_list)

    p_revoke = sub.add_parser("revoke", help="吊销指定前缀的 Web 口令")
    p_revoke.add_argument("prefix", help="至少 12 位，如 ww_web_AB12CD")
    p_revoke.add_argument("--force", action="store_true", help="匹配到多条时确认全部吊销")
    p_revoke.set_defaults(func=cmd_revoke)

    p_extend = sub.add_parser("extend", help="延长指定前缀的 Web 口令")
    p_extend.add_argument("prefix", help="至少 12 位，如 ww_web_AB12CD")
    p_extend.add_argument("--days", type=int, required=True, help="延长天数")
    p_extend.add_argument("--force", action="store_true", help="匹配到多条时确认全部续期")
    p_extend.add_argument("--reactivate", action="store_true", help="同时把已吊销的口令重新激活")
    p_extend.set_defaults(func=cmd_extend)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
