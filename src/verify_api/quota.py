import hashlib
import os
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import Request

QUOTA_DB = Path(
    os.getenv(
        "WENWEN_QUOTA_DB",
        str(Path(__file__).resolve().parents[2] / "data" / "quota.db"),
    )
)
try:
    DAILY_LIMIT = int(os.getenv("WENWEN_DAILY_LIMIT", "5"))
except ValueError:
    DAILY_LIMIT = 5
try:
    WENWEN_TZ = ZoneInfo(os.getenv("WENWEN_TZ", "Asia/Shanghai"))
except Exception:
    # 缺少 tzdata 时回退到固定 UTC+8（中国无夏令时），避免静默漂移到 UTC
    WENWEN_TZ = timezone(timedelta(hours=8))


def _today() -> str:
    """按业务时区返回日期，避免服务器 UTC 导致「次日 0 点」漂移。"""
    return datetime.now(WENWEN_TZ).date().isoformat()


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
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS web_codes (
                code_hash TEXT PRIMARY KEY,
                code_prefix TEXT NOT NULL,
                owner TEXT NOT NULL,
                expires_at TEXT,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                last_used_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS web_code_usage (
                day TEXT NOT NULL,
                code_hash TEXT NOT NULL,
                count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (day, code_hash)
            )
            """
        )
        conn.commit()


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.strip().encode("utf-8")).hexdigest()


def generate_api_key() -> tuple[str, str, str]:
    raw_key = f"ww_live_{secrets.token_hex(24)}"
    return raw_key, hash_api_key(raw_key), f"{raw_key[:14]}..."


def generate_web_code() -> tuple[str, str, str]:
    """生成网页月卡口令：ww_web_ + 16 位大写十六进制。"""
    raw_key = f"ww_web_{secrets.token_hex(8).upper()}"
    return raw_key, hash_api_key(raw_key), f"{raw_key[:14]}..."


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


def validate_web_code(raw_code: str, record_usage: bool = False) -> dict:
    """校验网页月卡口令；record_usage=True 时累加当日用量并记录最后使用时间。"""
    _init_db()
    code = (raw_code or "").strip()
    if not code:
        return {"allowed": False, "reason": "empty"}

    code_hash = hash_api_key(code)
    now = datetime.now(timezone.utc)
    today = _today()

    with _conn() as conn:
        row = conn.execute("SELECT * FROM web_codes WHERE code_hash = ?", (code_hash,)).fetchone()
        if not row:
            return {"allowed": False, "reason": "not_found"}
        if not row["is_active"]:
            return {"allowed": False, "reason": "revoked"}

        expiry = _parse_expiry(row["expires_at"])
        if row["expires_at"] and expiry is None:
            return {"allowed": False, "reason": "invalid_expiry"}
        if expiry is not None and expiry <= now:
            return {"allowed": False, "reason": "expired"}

        today_used = None
        if record_usage:
            conn.execute(
                """
                INSERT INTO web_code_usage(day, code_hash, count) VALUES(?,?,1)
                ON CONFLICT(day, code_hash) DO UPDATE SET count = count + 1
                """,
                (today, code_hash),
            )
            conn.execute(
                "UPDATE web_codes SET last_used_at = ? WHERE code_hash = ?",
                (now.isoformat(), code_hash),
            )
            conn.commit()
            usage_row = conn.execute(
                "SELECT count FROM web_code_usage WHERE day = ? AND code_hash = ?",
                (today, code_hash),
            ).fetchone()
            today_used = usage_row["count"] if usage_row else None

    return {
        "allowed": True,
        "owner": row["owner"],
        "expires_at": row["expires_at"],
        "today_used": today_used,
    }


def get_client_ip(request: Request) -> str:
    """优先 X-Real-IP；否则取 X-Forwarded-For 的最后一跳（可信代理写入）。"""
    x_real_ip = (request.headers.get("x-real-ip") or "").strip()
    if x_real_ip:
        return x_real_ip
    xff = request.headers.get("x-forwarded-for") or ""
    if xff:
        return xff.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


def check_and_consume(request: Request) -> dict:
    _init_db()
    today, ip = _today(), get_client_ip(request)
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
    today = _today()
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
