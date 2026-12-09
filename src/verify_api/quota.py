import os, sqlite3
from datetime import date
from pathlib import Path
from fastapi import Request

QUOTA_DB = Path(__file__).resolve().parents[2] / "data" / "quota.db"
DAILY_LIMIT = int(os.getenv("WENWEN_DAILY_LIMIT", "5"))

def _init_db():
    QUOTA_DB.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(QUOTA_DB)) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS ip_quota (day TEXT, ip TEXT, count INTEGER, PRIMARY KEY (day, ip))"
        )

def get_client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "unknown")

def check_and_consume(request: Request) -> dict:
    _init_db()
    today, ip = date.today().isoformat(), get_client_ip(request)
    with sqlite3.connect(str(QUOTA_DB)) as conn:
        row = conn.execute("SELECT count FROM ip_quota WHERE day=? AND ip=?", (today, ip)).fetchone()
        used = row[0] if row else 0
        if used >= DAILY_LIMIT:
            return {"allowed": False, "used": used, "limit": DAILY_LIMIT, "remaining": 0}
        new_used = used + 1
        conn.execute(
            "INSERT INTO ip_quota(day, ip, count) VALUES(?,?,?) ON CONFLICT(day, ip) DO UPDATE SET count=?",
            (today, ip, new_used, new_used),
        )
        conn.commit()
    return {"allowed": True, "used": new_used, "limit": DAILY_LIMIT, "remaining": max(0, DAILY_LIMIT - new_used)}
