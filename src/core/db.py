import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote as url_quote

try:
    from dotenv import load_dotenv
except ImportError:  # 允许从精简虚拟环境（如 timeline/.venv）直接桥接导入
    load_dotenv = None

if load_dotenv is not None:
    load_dotenv(Path(__file__).resolve().parents[2] / "config" / ".env")

MART_DB_PATH = os.getenv("WENWEN_MART_DB", "").strip()
_LEGACY_WORKS_DB = os.getenv("WORKS_DB_PATH", r"E:\AI探索学习\timeline\data\works.db")
_LEGACY_POEMS_DB = os.getenv("POEMS_DB_PATH", r"E:\AI探索学习\timeline\data\poetry\poems.db")

# 启用商业单库 Mart-A 时，同时兼容外部仅检查 WORKS_DB_PATH / POEMS_DB_PATH 的健康探针
WORKS_DB_PATH = MART_DB_PATH if MART_DB_PATH else _LEGACY_WORKS_DB
POEMS_DB_PATH = MART_DB_PATH if MART_DB_PATH else _LEGACY_POEMS_DB
DB_SNAPSHOT_VERSION = os.getenv("DB_SNAPSHOT_VERSION", "2026-12-11")
HUB_BASE_URL = os.getenv("WENWEN_HUB_BASE_URL", "https://aeyoome.com").strip().rstrip("/") or "https://aeyoome.com"

# Stage 2 可选扩展集市路径（未配置或文件不存在时优雅降级，保持 4 工具基线不变）
CLASSICS_MART_DB_PATH = os.getenv("WENWEN_CLASSICS_MART_DB", "").strip()
CLASSICS_TRIGRAM_DB_PATH = os.getenv("WENWEN_CLASSICS_TRIGRAM_DB", "").strip()
IMAGERY_MART_DB_PATH = os.getenv("WENWEN_IMAGERY_MART_DB", "").strip()
GEO_MART_DB_PATH = os.getenv("WENWEN_GEO_MART_DB", "").strip()


def is_mart_mode(mart_db_path: Optional[str] = None) -> bool:
    """是否已切换到单一商业数据集市 Mart-A（WENWEN_MART_DB）。"""
    if mart_db_path is not None:
        return bool(str(mart_db_path).strip())
    return bool(MART_DB_PATH)


def active_db_label(db_path: Optional[str] = None) -> str:
    target = db_path if db_path is not None else WORKS_DB_PATH
    return Path(target).name if target else "works.db"


def resolve_hub_base_url(hub_base_url: Optional[str] = None) -> str:
    raw = hub_base_url if hub_base_url is not None else os.getenv("WENWEN_HUB_BASE_URL", HUB_BASE_URL)
    cleaned = (raw or "https://aeyoome.com").strip().rstrip("/")
    return cleaned or "https://aeyoome.com"


def build_locator(
    *,
    db: str,
    table: str,
    record_id: str | int,
    source_label: str,
    excerpt: str,
    entity_type: Optional[str] = None,
    anchor_id: Optional[str | int] = None,
    hub_base_url: Optional[str] = None,
    utm_source: str = "wenwen_mcp",
) -> dict[str, Any]:
    """构造带双向深链契约（anchor_ref + evidence_url）的统一出处锚点。"""
    rid = str(record_id)
    aid = str(anchor_id) if anchor_id is not None and str(anchor_id).strip() else rid
    hub = resolve_hub_base_url(hub_base_url)

    etype = entity_type
    if not etype:
        if table in ("works", "poems", "mart_works"):
            etype = "work"
        elif table in ("figures", "mart_figures", "person_anchor", "persons"):
            etype = "person"
        elif table in ("classic_passages", "classics", "passages", "chapters"):
            etype = "classic"
        elif table in ("literary_schools", "schools", "groups", "literary_groups"):
            etype = "school"
        elif table in ("places", "place_anchor", "geo_places"):
            etype = "place"
        else:
            etype = table

    if etype == "work":
        anchor_ref = f"work:{aid}"
        # poems.db 独有补录作品在 Mart-A 中使用 >= 10_000_000 偏移 ID，主站 /gallery/work/<id> 未收录，回退检索落地页防 404
        if aid.isdigit() and int(aid) >= 10_000_000:
            evidence_url = f"{hub}/gallery?q={url_quote(source_label or aid, safe='')}&utm_source={utm_source}"
        else:
            evidence_url = f"{hub}/gallery/work/{url_quote(aid, safe='')}?utm_source={utm_source}"
    elif etype == "person":
        anchor_ref = f"person:{aid}"
        evidence_url = f"{hub}/figure/{url_quote(aid, safe='')}?utm_source={utm_source}"
    elif etype == "classic":
        anchor_ref = f"classic:{aid}"
        evidence_url = f"{hub}/ask-v3?q={url_quote(source_label or aid, safe='')}&utm_source={utm_source}"
    elif etype == "school":
        anchor_ref = f"school:{aid}"
        evidence_url = f"{hub}/ask-v3?q={url_quote(source_label or aid, safe='')}&utm_source={utm_source}"
    elif etype == "place":
        anchor_ref = f"place:{aid}"
        evidence_url = f"{hub}/gallery?place={url_quote(source_label or aid, safe='')}&utm_source={utm_source}"
    else:
        anchor_ref = f"{etype}:{aid}"
        evidence_url = f"{hub}/ask-v3?q={url_quote(source_label or aid, safe='')}&utm_source={utm_source}"

    return {
        "db": db,
        "table": table,
        "record_id": rid,
        "anchor_ref": anchor_ref,
        "evidence_url": evidence_url,
        "source_label": source_label,
        "excerpt": excerpt,
    }


@contextmanager
def readonly_conn(db_path: str | Path):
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
    *,
    license_profile: Optional[str] = None,
    snapshot_version: Optional[str] = None,
) -> dict[str, Any]:
    """统一返回信封"""
    profile = license_profile or ("commercial" if is_mart_mode() else "legacy_readonly")
    return {
        "status": status,
        "data": data,
        "locators": locators,
        "coverage_warning": warnings,
        "meta": {
            "query_mode": "deterministic_readonly",
            "license_profile": profile,
            "db_snapshot": snapshot_version or DB_SNAPSHOT_VERSION,
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        },
    }
