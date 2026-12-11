import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT_DIR = str(Path(__file__).resolve().parents[1])
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from src.verify_api.quota import _conn, _init_db, generate_web_code


def _now() -> datetime:
    return datetime.now(timezone.utc)


def cmd_create(args):
    _init_db()
    raw_code, code_hash, prefix = generate_web_code()
    now = _now()
    expires_at = None if args.days <= 0 else (now + timedelta(days=args.days)).isoformat()
    with _conn() as conn:
        conn.execute(
            """
            INSERT INTO web_codes(code_hash, code_prefix, owner, expires_at, is_active, created_at)
            VALUES(?,?,?,?,1,?)
            """,
            (code_hash, prefix, args.owner, expires_at, now.isoformat()),
        )
        conn.commit()
    print("=== 新建 Web 口令成功（明文仅显示这一次，请立即保存） ===")
    print(f"Owner   : {args.owner}")
    print(f"Code    : {raw_code}")
    print(f"Expires : {expires_at or '永久'}")


def cmd_list(_args):
    _init_db()
    with _conn() as conn:
        rows = conn.execute(
            """
            SELECT w.code_prefix, w.owner, w.expires_at, w.is_active,
                   w.created_at, w.last_used_at,
                   COALESCE((
                       SELECT SUM(u.count) FROM web_code_usage u
                       WHERE u.code_hash = w.code_hash
                   ), 0) AS total_used
            FROM web_codes w
            ORDER BY w.created_at DESC
            """
        ).fetchall()
    if not rows:
        print("暂无 Web 口令记录")
        return
    print(f"{'Prefix':<18} {'Owner':<16} {'Active':<6} {'Expires':<26} {'Used':<8} {'LastUsed'}")
    print("-" * 110)
    for r in rows:
        print(
            f"{r['code_prefix']:<18} {r['owner']:<16} {r['is_active']:<6} "
            f"{r['expires_at'] or '永久':<26} {r['total_used']:<8} {r['last_used_at'] or '-'}"
        )


def cmd_revoke(args):
    if len(args.prefix) < 10:
        print("前缀过短（至少 10 个字符），为避免误吊销已中止")
        return
    _init_db()
    with _conn() as conn:
        cur = conn.execute(
            "UPDATE web_codes SET is_active=0 WHERE code_prefix LIKE ?",
            (f"{args.prefix}%",),
        )
        conn.commit()
    print(f"已吊销匹配前缀 {args.prefix} 的口令数量: {cur.rowcount}")


def cmd_extend(args):
    if len(args.prefix) < 10:
        print("前缀过短（至少 10 个字符），为避免误操作已中止")
        return
    _init_db()
    now = _now()
    with _conn() as conn:
        row = conn.execute(
            "SELECT * FROM web_codes WHERE code_prefix LIKE ?", (f"{args.prefix}%",)
        ).fetchone()
        if not row:
            print("未找到匹配的 Web 口令")
            return
        if row["expires_at"]:
            try:
                base = datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00"))
                if base.tzinfo is None:
                    base = base.replace(tzinfo=timezone.utc)
            except ValueError:
                base = now
        else:
            base = now
        new_expiry = (base + timedelta(days=args.days)).isoformat()
        conn.execute(
            "UPDATE web_codes SET expires_at=?, is_active=1 WHERE code_hash=?",
            (new_expiry, row["code_hash"]),
        )
        conn.commit()
    print(f"已延长 {row['code_prefix']} ({row['owner']}) 至 {new_expiry}")


def main():
    parser = argparse.ArgumentParser(description="问问有文化 Web 月卡口令管理工具")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_create = sub.add_parser("create", help="签发新的 Web 口令")
    p_create.add_argument("--owner", required=True, help="买家/客户名称")
    p_create.add_argument("--days", type=int, default=31, help="有效天数；0 表示永久")
    p_create.set_defaults(func=cmd_create)

    p_list = sub.add_parser("list", help="列出所有 Web 口令及用量")
    p_list.set_defaults(func=cmd_list)

    p_revoke = sub.add_parser("revoke", help="吊销指定前缀的 Web 口令")
    p_revoke.add_argument("prefix", help="如 ww_web_AB12")
    p_revoke.set_defaults(func=cmd_revoke)

    p_extend = sub.add_parser("extend", help="延长指定前缀的 Web 口令")
    p_extend.add_argument("prefix", help="如 ww_web_AB12")
    p_extend.add_argument("--days", type=int, required=True, help="延长天数")
    p_extend.set_defaults(func=cmd_extend)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
