import hashlib
import hmac
import ipaddress
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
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
    DAILY_LIMIT = int(os.getenv("WENWEN_DAILY_LIMIT", "3"))
except ValueError:
    DAILY_LIMIT = 3
try:
    WEB_CODE_DAILY_LIMIT = int(os.getenv("WENWEN_WEB_CODE_DAILY_LIMIT", "50"))
except ValueError:
    WEB_CODE_DAILY_LIMIT = 50
try:
    WEB_SESSION_TTL_SECONDS = int(os.getenv("WENWEN_WEB_SESSION_TTL", "7200"))
except ValueError:
    WEB_SESSION_TTL_SECONDS = 7200

# 默认信任反向代理写入的 X-Real-IP / X-Forwarded-For；直连暴露时应设为 0
TRUST_PROXY = os.getenv("WENWEN_TRUST_PROXY", "1") == "1"
try:
    WENWEN_TZ = ZoneInfo(os.getenv("WENWEN_TZ", "Asia/Shanghai"))
except Exception:
    # 缺少 tzdata 时回退到固定 UTC+8（中国无夏令时），避免静默漂移到 UTC
    WENWEN_TZ = timezone(timedelta(hours=8))

_WEB_CODE_HEX_RE = re.compile(r"^ww_web_([0-9a-fA-F]{16})$")
_INIT_LOCK = threading.Lock()
_INITIALIZED_DB: Path | None = None
_SESSION_SECRET_CACHE: tuple[Path, str] | None = None


def _today() -> str:
    """按业务时区返回日期，避免服务器 UTC 导致「次日 0 点」漂移。"""
    return datetime.now(WENWEN_TZ).date().isoformat()


def normalize_web_code(raw_code: str) -> str:
    """归一化标准 ww_web_ 十六进制口令大小写，兼容小写粘贴；非标测试串保持原样。"""
    code = (raw_code or "").strip()
    m = _WEB_CODE_HEX_RE.match(code)
    if m:
        return f"ww_web_{m.group(1).upper()}"
    return code


@contextmanager
def _conn():
    """显式管理连接生命周期并开启 busy_timeout，避免 sqlite3 连接泄漏。"""
    QUOTA_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(QUOTA_DB), timeout=10.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout = 5000;")
        yield conn
    finally:
        conn.close()


@contextmanager
def _immediate_tx(conn: sqlite3.Connection):
    """BEGIN IMMEDIATE 写事务，防止并发读-改-写超发配额。"""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def init_db(force: bool = False) -> None:
    """按 DB 路径单次初始化表结构与 WAL 模式，避免每次请求重复 DDL。"""
    global _INITIALIZED_DB
    target = QUOTA_DB.resolve()
    if not force and _INITIALIZED_DB == target and QUOTA_DB.exists():
        return

    with _INIT_LOCK:
        target = QUOTA_DB.resolve()
        if not force and _INITIALIZED_DB == target and QUOTA_DB.exists():
            return
        with _conn() as conn:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA synchronous = NORMAL;")
            with _immediate_tx(conn):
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
                    f"""
                    CREATE TABLE IF NOT EXISTS web_codes (
                        code_hash TEXT PRIMARY KEY,
                        code_prefix TEXT NOT NULL,
                        owner TEXT NOT NULL,
                        expires_at TEXT,
                        duration_days INTEGER NOT NULL DEFAULT 0,
                        first_used_at TEXT,
                        daily_limit INTEGER NOT NULL DEFAULT {WEB_CODE_DAILY_LIMIT},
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
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS server_meta (
                        k TEXT PRIMARY KEY,
                        v TEXT NOT NULL
                    )
                    """
                )
                # 兼容已存在的旧表：逐列补齐，避免 CREATE IF NOT EXISTS 不生效
                cols = {r["name"] for r in conn.execute("PRAGMA table_info(web_codes)").fetchall()}
                if "duration_days" not in cols:
                    conn.execute("ALTER TABLE web_codes ADD COLUMN duration_days INTEGER NOT NULL DEFAULT 0")
                if "first_used_at" not in cols:
                    conn.execute("ALTER TABLE web_codes ADD COLUMN first_used_at TEXT")
                if "daily_limit" not in cols:
                    conn.execute(
                        f"ALTER TABLE web_codes ADD COLUMN daily_limit INTEGER NOT NULL DEFAULT {WEB_CODE_DAILY_LIMIT}"
                    )
        _INITIALIZED_DB = target


# 保持向后兼容：管理脚本与既有测试使用 _init_db()
_init_db = init_db


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.strip().encode("utf-8")).hexdigest()


def generate_api_key() -> tuple[str, str, str]:
    raw_key = f"ww_live_{secrets.token_hex(24)}"
    return raw_key, hash_api_key(raw_key), f"{raw_key[:14]}..."


def generate_web_code() -> tuple[str, str, str]:
    """生成网页月卡口令：ww_web_ + 16 位大写十六进制。"""
    raw_key = f"ww_web_{secrets.token_hex(8).upper()}"
    return raw_key, hash_api_key(raw_key), f"{raw_key[:14]}..."


def _get_session_secret() -> str:
    """获取 Web 会话签名密钥：优先环境变量，否则自动生成并持久化在 quota.db server_meta。"""
    global _SESSION_SECRET_CACHE
    env_secret = (os.getenv("WENWEN_SESSION_SECRET") or "").strip()
    if env_secret:
        return env_secret

    init_db()
    target = QUOTA_DB.resolve()
    if _SESSION_SECRET_CACHE and _SESSION_SECRET_CACHE[0] == target:
        return _SESSION_SECRET_CACHE[1]

    with _conn() as conn:
        with _immediate_tx(conn):
            row = conn.execute("SELECT v FROM server_meta WHERE k = 'web_session_secret'").fetchone()
            if row and row["v"]:
                secret = row["v"]
            else:
                secret = secrets.token_hex(32)
                conn.execute(
                    "INSERT OR REPLACE INTO server_meta(k, v) VALUES('web_session_secret', ?)",
                    (secret,),
                )
    _SESSION_SECRET_CACHE = (target, secret)
    return secret


def issue_web_session_token(
    subject_hash: str,
    kind: str = "db",
    ttl_seconds: int = WEB_SESSION_TTL_SECONDS,
) -> str:
    """签发短期 HMAC-SHA256 网页会话令牌（仅含哈希与过期时间戳，不含明文口令）。"""
    exp = int(time.time()) + max(60, int(ttl_seconds))
    payload = f"v1.{kind}.{subject_hash}.{exp}"
    sig = hmac.new(_get_session_secret().encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_web_session_token(token: str) -> dict | None:
    """校验网页会话令牌签名与有效期，合法时返回 {kind, subject_hash, exp}。"""
    if not token or not isinstance(token, str):
        return None
    parts = token.strip().split(".")
    if len(parts) != 5 or parts[0] != "v1":
        return None
    version, kind, subject_hash, exp_str, sig = parts
    if kind not in ("db", "env") or not re.fullmatch(r"[0-9a-f]{64}", subject_hash):
        return None
    try:
        exp = int(exp_str)
    except ValueError:
        return None
    if exp <= int(time.time()):
        return None
    payload = f"{version}.{kind}.{subject_hash}.{exp_str}"
    expected = hmac.new(
        _get_session_secret().encode("utf-8"), payload.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    return {"kind": kind, "subject_hash": subject_hash, "exp": exp}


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


def validate_web_code_by_hash(code_hash: str, record_usage: bool = False) -> dict:
    """按 SHA-256 哈希校验网页月卡口令；record_usage=True 时在 BEGIN IMMEDIATE 事务内原子计次。"""
    init_db()
    if not code_hash:
        return {"allowed": False, "reason": "empty"}

    now = datetime.now(timezone.utc)
    today = _today()

    def _evaluate(conn: sqlite3.Connection) -> dict:
        row = conn.execute("SELECT * FROM web_codes WHERE code_hash = ?", (code_hash,)).fetchone()
        if not row:
            return {"allowed": False, "reason": "not_found"}
        if not row["is_active"]:
            return {"allowed": False, "reason": "revoked"}

        expires_at = row["expires_at"]
        duration_days = row["duration_days"] if "duration_days" in row.keys() else 0
        first_used_at = row["first_used_at"] if "first_used_at" in row.keys() else None
        daily_limit = row["daily_limit"] if "daily_limit" in row.keys() else WEB_CODE_DAILY_LIMIT

        # 预制卡：仅在真实核查（record_usage=True）首次使用时开始计算有效期
        if record_usage and first_used_at is None and duration_days and duration_days > 0:
            first_used_at = now.isoformat()
            expires_at = (now + timedelta(days=duration_days)).isoformat()
            conn.execute(
                "UPDATE web_codes SET first_used_at = ?, expires_at = ? WHERE code_hash = ?",
                (first_used_at, expires_at, code_hash),
            )

        expiry = _parse_expiry(expires_at)
        if expires_at and expiry is None:
            return {"allowed": False, "reason": "invalid_expiry"}
        if expiry is not None and expiry <= now:
            return {"allowed": False, "reason": "expired"}

        usage_row = conn.execute(
            "SELECT count FROM web_code_usage WHERE day = ? AND code_hash = ?",
            (today, code_hash),
        ).fetchone()
        used = usage_row["count"] if usage_row else 0

        if not record_usage:
            if daily_limit > 0 and used >= daily_limit:
                return {
                    "allowed": False,
                    "reason": "daily_limit",
                    "owner": row["owner"],
                    "expires_at": expires_at,
                    "today_used": used,
                    "daily_limit": daily_limit,
                }
            return {
                "allowed": True,
                "owner": row["owner"],
                "expires_at": expires_at,
                "today_used": used,
                "daily_limit": daily_limit,
            }

        if daily_limit > 0 and used >= daily_limit:
            return {
                "allowed": False,
                "reason": "daily_limit",
                "owner": row["owner"],
                "today_used": used,
                "daily_limit": daily_limit,
            }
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
        return {
            "allowed": True,
            "owner": row["owner"],
            "expires_at": expires_at,
            "today_used": used + 1,
            "daily_limit": daily_limit,
        }

    with _conn() as conn:
        if record_usage:
            with _immediate_tx(conn):
                return _evaluate(conn)
        return _evaluate(conn)


def validate_web_code(raw_code: str, record_usage: bool = False) -> dict:
    """校验明文网页月卡口令；record_usage=True 时原子累加当日用量并记录最后使用时间。"""
    code = normalize_web_code(raw_code)
    if not code:
        return {"allowed": False, "reason": "empty"}
    return validate_web_code_by_hash(hash_api_key(code), record_usage=record_usage)


def _valid_ip(value: str) -> str:
    try:
        ipaddress.ip_address(value)
        return value
    except ValueError:
        return ""


def get_client_ip(request: Request) -> str:
    """优先 X-Real-IP；否则取 X-Forwarded-For 的最后一跳，并校验为合法 IP。"""
    fallback = request.client.host if request.client else "unknown"
    if not TRUST_PROXY:
        return fallback
    x_real_ip = _valid_ip((request.headers.get("x-real-ip") or "").strip())
    if x_real_ip:
        return x_real_ip
    xff = request.headers.get("x-forwarded-for") or ""
    if xff:
        last = _valid_ip(xff.split(",")[-1].strip())
        if last:
            return last
    return fallback


def check_and_consume(request: Request) -> dict:
    """按 IP 原子扣减每日免费额度（BEGIN IMMEDIATE 防并发超发）。"""
    init_db()
    today, ip = _today(), get_client_ip(request)
    with _conn() as conn:
        with _immediate_tx(conn):
            row = conn.execute("SELECT count FROM ip_quota WHERE day=? AND ip=?", (today, ip)).fetchone()
            used = row["count"] if row else 0
            if used >= DAILY_LIMIT:
                return {"allowed": False, "used": used, "limit": DAILY_LIMIT, "remaining": 0}
            new_used = used + 1
            conn.execute(
                "INSERT INTO ip_quota(day, ip, count) VALUES(?,?,1) "
                "ON CONFLICT(day, ip) DO UPDATE SET count = count + 1",
                (today, ip),
            )
    return {"allowed": True, "used": new_used, "limit": DAILY_LIMIT, "remaining": max(0, DAILY_LIMIT - new_used)}


def check_api_key_quota(
    raw_key: str,
    count: int = 1,
    rpc_method: str = "",
    tool_name: str = "",
    audit: bool = False,
) -> dict:
    """只读预检：判断密钥合法性及是否有 count 次可用额度，不扣次。

    count=0 时仅做密钥存在性与吊销状态鉴权（用于工具名校验前拦截未授权探测）。
    audit=True 时，额度不足会写一条 mcp_audit_log。
    """
    init_db()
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

        day_row = conn.execute(
            "SELECT count FROM api_key_daily_usage WHERE day=? AND key_hash=?", (today, k_hash)
        ).fetchone()
        day_used = day_row["count"] if day_row else 0
        total_quota = key_row["total_quota"]
        total_used = key_row["total_used"]
        daily_limit = key_row["daily_limit"]

        if count > 0 and total_quota >= 0 and total_used + count > total_quota:
            if audit:
                with _immediate_tx(conn):
                    conn.execute(
                        "INSERT INTO mcp_audit_log(ts, key_prefix, rpc_method, tool_name, status) VALUES(?,?,?,?,?)",
                        (now_iso, key_row["key_prefix"], rpc_method, tool_name, "quota_exceeded_total"),
                    )
            return {
                "allowed": False,
                "code": 429,
                "reason": f"API Key 总调用额度（{total_quota}次）不足（本次批量 {count} 次）",
            }
        if count > 0 and daily_limit >= 0 and day_used + count > daily_limit:
            if audit:
                with _immediate_tx(conn):
                    conn.execute(
                        "INSERT INTO mcp_audit_log(ts, key_prefix, rpc_method, tool_name, status) VALUES(?,?,?,?,?)",
                        (now_iso, key_row["key_prefix"], rpc_method, tool_name, "quota_exceeded_daily"),
                    )
            return {
                "allowed": False,
                "code": 429,
                "reason": f"API Key 今日额度（{daily_limit}次）不足（本次批量 {count} 次）",
            }
    return {
        "allowed": True,
        "code": 200,
        "owner": key_row["owner"],
        "key_prefix": key_row["key_prefix"],
        "daily_used": day_used,
        "daily_limit": daily_limit,
        "total_used": total_used,
        "total_quota": total_quota,
        "remaining_total": None if total_quota < 0 else max(0, total_quota - total_used),
    }


def reserve_api_key_batch(
    raw_key: str,
    tool_names: list[str],
    rpc_method: str = "tools/call",
) -> dict:
    """在单次 BEGIN IMMEDIATE 事务内原子完成鉴权、余额校验、批量扣减与审计写入。"""
    init_db()
    if not raw_key or not raw_key.startswith("ww_live_"):
        return {"allowed": False, "code": 401, "reason": "无效或缺失 Bearer API Key"}

    count = len(tool_names)
    if count <= 0:
        return verify_and_consume_api_key(raw_key, consume=False, rpc_method=rpc_method)

    k_hash = hash_api_key(raw_key)
    today = _today()
    now_iso = datetime.now(timezone.utc).isoformat()
    audit_tool = tool_names[0] if count == 1 else "batch"

    with _conn() as conn:
        with _immediate_tx(conn):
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

            if total_quota >= 0 and total_used + count > total_quota:
                conn.execute(
                    "INSERT INTO mcp_audit_log(ts, key_prefix, rpc_method, tool_name, status) VALUES(?,?,?,?,?)",
                    (now_iso, prefix, rpc_method, audit_tool, "quota_exceeded_total"),
                )
                msg = (
                    f"API Key 总调用额度（{total_quota}次）已耗尽"
                    if count == 1
                    else f"API Key 总调用额度（{total_quota}次）不足（本次批量 {count} 次）"
                )
                return {"allowed": False, "code": 429, "reason": msg}

            if daily_limit >= 0 and day_used + count > daily_limit:
                conn.execute(
                    "INSERT INTO mcp_audit_log(ts, key_prefix, rpc_method, tool_name, status) VALUES(?,?,?,?,?)",
                    (now_iso, prefix, rpc_method, audit_tool, "quota_exceeded_daily"),
                )
                msg = (
                    f"API Key 今日额度（{daily_limit}次）已用完"
                    if count == 1
                    else f"API Key 今日额度（{daily_limit}次）不足（本次批量 {count} 次）"
                )
                return {"allowed": False, "code": 429, "reason": msg}

            new_day_used = day_used + count
            new_total_used = total_used + count
            conn.execute(
                "INSERT INTO api_key_daily_usage(day, key_hash, count) VALUES(?,?,?) "
                "ON CONFLICT(day, key_hash) DO UPDATE SET count = count + ?",
                (today, k_hash, count, count),
            )
            conn.execute(
                "UPDATE api_keys SET total_used = total_used + ?, last_used_at = ? WHERE key_hash = ?",
                (count, now_iso, k_hash),
            )
            for tname in tool_names:
                conn.execute(
                    "INSERT INTO mcp_audit_log(ts, key_prefix, rpc_method, tool_name, status) VALUES(?,?,?,?,?)",
                    (now_iso, prefix, rpc_method, tname, "ok"),
                )

    return {
        "allowed": True,
        "code": 200,
        "key_hash": k_hash,
        "owner": key_row["owner"],
        "key_prefix": prefix,
        "day": today,
        "reserved": count,
        "daily_used": new_day_used,
        "daily_limit": daily_limit,
        "total_used": new_total_used,
        "total_quota": total_quota,
        "remaining_total": None if total_quota < 0 else max(0, total_quota - new_total_used),
    }


def refund_api_key_batch(
    key_hash: str,
    count: int,
    day: str | None = None,
    rpc_method: str = "tools/call",
    tool_name: str = "",
    reason: str = "error",
) -> dict:
    """在下游执行失败/异常时原子回补本次预扣额度并写入审计日志。"""
    if not key_hash or count <= 0:
        return {"refunded": 0}

    init_db()
    target_day = day or _today()
    now_iso = datetime.now(timezone.utc).isoformat()
    audit_status = f"refunded_{reason}"

    with _conn() as conn:
        with _immediate_tx(conn):
            key_row = conn.execute(
                "SELECT key_prefix, total_used, total_quota, daily_limit FROM api_keys WHERE key_hash=?",
                (key_hash,),
            ).fetchone()
            if not key_row:
                return {"refunded": 0}
            conn.execute(
                "UPDATE api_keys SET total_used = MAX(0, total_used - ?) WHERE key_hash = ?",
                (count, key_hash),
            )
            conn.execute(
                "UPDATE api_key_daily_usage SET count = MAX(0, count - ?) WHERE day = ? AND key_hash = ?",
                (count, target_day, key_hash),
            )
            conn.execute(
                "INSERT INTO mcp_audit_log(ts, key_prefix, rpc_method, tool_name, status) VALUES(?,?,?,?,?)",
                (now_iso, key_row["key_prefix"], rpc_method, tool_name, audit_status),
            )
            updated = conn.execute("SELECT total_used FROM api_keys WHERE key_hash=?", (key_hash,)).fetchone()
            day_row = conn.execute(
                "SELECT count FROM api_key_daily_usage WHERE day=? AND key_hash=?",
                (target_day, key_hash),
            ).fetchone()

    total_used = updated["total_used"] if updated else 0
    total_quota = key_row["total_quota"]
    return {
        "refunded": count,
        "daily_used": day_row["count"] if day_row else 0,
        "daily_limit": key_row["daily_limit"],
        "total_used": total_used,
        "total_quota": total_quota,
        "remaining_total": None if total_quota < 0 else max(0, total_quota - total_used),
    }


def verify_and_consume_api_key(raw_key: str, consume: bool = False, rpc_method: str = "", tool_name: str = "") -> dict:
    """校验 API Key；仅当 consume=True（如 tools/call 或 REST 调用）时原子扣减日额度与总额度。"""
    if consume:
        return reserve_api_key_batch(raw_key, [tool_name], rpc_method=rpc_method)

    init_db()
    if not raw_key or not raw_key.startswith("ww_live_"):
        return {"allowed": False, "code": 401, "reason": "无效或缺失 Bearer API Key"}

    k_hash = hash_api_key(raw_key)
    today = _today()
    with _conn() as conn:
        key_row = conn.execute("SELECT * FROM api_keys WHERE key_hash=?", (k_hash,)).fetchone()
        if not key_row:
            return {"allowed": False, "code": 401, "reason": "API Key 不存在"}
        if not key_row["is_active"]:
            return {"allowed": False, "code": 403, "reason": "API Key 已被吊销"}

        day_row = conn.execute(
            "SELECT count FROM api_key_daily_usage WHERE day=? AND key_hash=?", (today, k_hash)
        ).fetchone()
        day_used = day_row["count"] if day_row else 0
        total_quota = key_row["total_quota"]
        total_used = key_row["total_used"]

    return {
        "allowed": True,
        "code": 200,
        "key_hash": k_hash,
        "owner": key_row["owner"],
        "key_prefix": key_row["key_prefix"],
        "daily_used": day_used,
        "daily_limit": key_row["daily_limit"],
        "total_used": total_used,
        "total_quota": total_quota,
        "remaining_total": None if total_quota < 0 else max(0, total_quota - total_used),
    }
