import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / "config" / ".env")

MART_DB_PATH = os.getenv("WENWEN_MART_DB", "").strip()
_LEGACY_WORKS_DB = os.getenv("WORKS_DB_PATH", r"E:\AI探索学习\timeline\data\works.db")
_LEGACY_POEMS_DB = os.getenv("POEMS_DB_PATH", r"E:\AI探索学习\timeline\data\poetry\poems.db")

# 启用商业单库 Mart-A 时，同时兼容外部仅检查 WORKS_DB_PATH / POEMS_DB_PATH 的健康探针
WORKS_DB_PATH = MART_DB_PATH if MART_DB_PATH else _LEGACY_WORKS_DB
POEMS_DB_PATH = MART_DB_PATH if MART_DB_PATH else _LEGACY_POEMS_DB
DB_SNAPSHOT_VERSION = os.getenv("DB_SNAPSHOT_VERSION", "2026-12-11")


def is_mart_mode() -> bool:
    """是否已切换到单一商业数据集市 Mart-A（WENWEN_MART_DB）。"""
    return bool(MART_DB_PATH)


def active_db_label() -> str:
    return Path(WORKS_DB_PATH).name if WORKS_DB_PATH else "works.db"


@contextmanager
def readonly_conn(db_path: str):
    """标准路径 + PRAGMA query_only=ON，避开 Windows 中文路径 URI 坑"""
    p = Path(db_path)
    if not p.exists():
        raise FileNotFoundError(f"数据库文件不存在: {db_path}")

    conn = sqlite3.connect(str(p), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON;")
    try:
        yield conn
    finally:
        conn.close()


def make_response(
    status: str,
    data: Any,
    locators: list[dict[str, Any]],
    warnings: list[str],
    t0: float,
) -> dict[str, Any]:
    """统一返回信封"""
    return {
        "status": status,
        "data": data,
        "locators": locators,
        "coverage_warning": warnings,
        "meta": {
            "query_mode": "deterministic_readonly",
            "license_profile": "commercial" if is_mart_mode() else "legacy_readonly",
            "db_snapshot": DB_SNAPSHOT_VERSION,
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        },
    }
