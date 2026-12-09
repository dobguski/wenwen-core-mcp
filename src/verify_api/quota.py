import hashlib
import os
import secrets
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from fastapi import Request

QUOTA_DB = Path(__file__).resolve().parents[2] / "data" / "quota.db"
DAILY_LIMIT = int(os.getenv("WENWEN_DAILY_LIMIT", "5"))


def _conn():
    QUOTA_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(QUOTA_DB), timeout=10.0)
    conn.row_factory = sqlite3.Row
    return conn


def _init_db():
    with _conn() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS ip_quota (day TEXT, ip TEXT, count INTEGER, PRIMARY KEY (day, ip))"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS api_keys (
                key_hash TEXT PRIMARY KEY,
                key_prefix TEXT NOT NULL,
                owner TEXT NOT NULL,
                daily_limit INTEGER NOT NULL DEFAULT 100,
                total_quota INTEGER NOT NULL DEFAULT -1,
                total_used INTEGER NOT NULL DEFAULT 0,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                last_used_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS api_key_daily_usage (
                day TEXT NOT NULL,
                key_hash TEXT NOT NULL,
                count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (day, key_hash)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS mcp_audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                key_prefix TEXT NOT NULL,
                rpc_method TEXT NOT NULL,
                tool_name TEXT,
                status TEXT NOT NULL
            )
            """
        )
        conn.commit()


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.strip().encode("utf-8")).hexdigest()


def generate_api_key() -> tuple[str, str, str]:
    raw_key = f"ww_live_{secrets.token_hex(24)}"
    return raw_key, hash_api_key(raw_key), f"{raw_key[:14]}..."


def get_client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "unknown")


def check_and_consume(request: Request) -> dict:
    _init_db()
    today, ip = date.today().isoformat(), get_client_ip(request)
    with _conn() as conn:
        row = conn.execute("SELECT count FROM ip_quota WHERE day=? AND ip=?", (today, ip)).fetchone()
        used = row["count"] if row else 0
        if used >= DAILY_LIMIT:
            return {"allowed": False, "used": used, "limit": DAILY_LIMIT, "remaining": 0}
        new_used = used + 1
        conn.execute(
            "INSERT INTO ip_quota(day, ip, count) VALUES(?,?,?) ON CONFLICT(day, ip) DO UPDATE SET count=?",
            (today, ip, new_used, new_used),
        )
        conn.commit()
    return {"allowed": True, "used": new_used, "limit": DAILY_LIMIT, "remaining": max(0, DAILY_LIMIT - new_used)}


def verify_and_consume_api_key(raw_key: str, consume: bool = False, rpc_method: str = "", tool_name: str = "") -> dict:
    """校验 API Key；仅当 consume=True（如 tools/call）时扣减日额度与总额度。"""
    _init_db()
    if not raw_key or not raw_key.startswith("ww_live_"):
        return {"allowed": False, "code": 401, "reason": "无效或缺失 Bearer API Key"}

    k_hash = hash_api_key(raw_key)
    today = date.today().isoformat()
    now_iso = datetime.now(timezone.utc).isoformat()

    with _conn() as conn:
        key_row = conn.execute("SELECT * FROM api_keys WHERE key_hash=?", (k_hash,)).fetchone()
        if not key_row:
            return {"allowed": False, "code": 401, "reason": "API Key 不存在"}
        if not key_row["is_active"]:
            return {"allowed": False, "code": 403, "reason": "API Key 已被吊销"}

        prefix = key_row["key_prefix"]
        daily_limit = key_row["daily_limit"]
        total_quota = key_row["total_quota"]
        total_used = key_row["total_used"]

        day_row = conn.execute(
            "SELECT count FROM api_key_daily_usage WHERE day=? AND key_hash=?", (today, k_hash)
        ).fetchone()
        day_used = day_row["count"] if day_row else 0

        if consume:
            if total_quota >= 0 and total_used >= total_quota:
                conn.execute(
                    "INSERT INTO mcp_audit_log(ts, key_prefix, rpc_method, tool_name, status) VALUES(?,?,?,?,?)",
                    (now_iso, prefix, rpc_method, tool_name, "quota_exceeded_total"),
                )
                conn.commit()
                return {"allowed": False, "code": 429, "reason": f"API Key 总调用额度（{total_quota}次）已耗尽"}

            if daily_limit >= 0 and day_used >= daily_limit:
                conn.execute(
                    "INSERT INTO mcp_audit_log(ts, key_prefix, rpc_method, tool_name, status) VALUES(?,?,?,?,?)",
                    (now_iso, prefix, rpc_method, tool_name, "quota_exceeded_daily"),
                )
                conn.commit()
                return {"allowed": False, "code": 429, "reason": f"API Key 今日额度（{daily_limit}次）已用完"}

            day_used += 1
            total_used += 1
            conn.execute(
                "INSERT INTO api_key_daily_usage(day, key_hash, count) VALUES(?,?,?) ON CONFLICT(day, key_hash) DO UPDATE SET count=?",
                (today, k_hash, day_used, day_used),
            )
            conn.execute(
                "UPDATE api_keys SET total_used=?, last_used_at=? WHERE key_hash=?",
                (total_used, now_iso, k_hash),
            )
            conn.execute(
                "INSERT INTO mcp_audit_log(ts, key_prefix, rpc_method, tool_name, status) VALUES(?,?,?,?,?)",
                (now_iso, prefix, rpc_method, tool_name, "ok"),
            )
            conn.commit()

    return {
        "allowed": True,
        "code": 200,
        "owner": key_row["owner"],
        "key_prefix": prefix,
        "daily_used": day_used,
        "daily_limit": daily_limit,
        "total_used": total_used,
        "total_quota": total_quota,
    }
