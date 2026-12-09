import json
import sys
from pathlib import Path
from typing import Optional

ROOT_DIR = str(Path(__file__).resolve().parents[2])
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

try:
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:
    from mcp.server.fastmcp import FastMCP
from src.core.quotes import verify_quote as _verify_quote
from src.core.tools import (
    check_entity_ambiguity as _check_entity_ambiguity,
    get_person_profile as _get_person_profile,
    search_shiji_events as _search_shiji_events,
    search_works as _search_works,
)

mcp = FastMCP("wenwen-culture-verifier")


@mcp.tool()
def verify_quote(
    quote: str,
    claimed_author: Optional[str] = None,
    claimed_title: Optional[str] = None,
    top_k: int = 3,
) -> str:
    """核查古诗文、名句的原文真伪、逐字错漏及作者归属，返回标准原文、差异与出处锚点。"""
    return json.dumps(_verify_quote(quote, claimed_author, claimed_title, top_k), ensure_ascii=False, indent=2)


@mcp.tool()
def search_works(
    query: Optional[str] = None,
    author: Optional[str] = None,
    title: Optional[str] = None,
    dynasty: Optional[str] = None,
    limit: int = 10,
) -> str:
    """按作者、题名、朝代或正文关键词确定性检索诗词与古籍作品。"""
    return json.dumps(_search_works(query, author, title, dynasty, limit), ensure_ascii=False, indent=2)


@mcp.tool()
def get_person_profile(
    name: str,
    dynasty: Optional[str] = None,
    figure_id: Optional[int] = None,
) -> str:
    """查询历史人物权威档案（朝代、字号、生卒、籍贯、CBDB 官职及代表作）。"""
    return json.dumps(_get_person_profile(name, dynasty, figure_id), ensure_ascii=False, indent=2)


@mcp.tool()
def search_shiji_events(
    keyword: str,
    chapter_title: Optional[str] = None,
    limit: int = 10,
) -> str:
    """检索《史记》历史事件并返回具体章节与原文出处锚点。"""
    return json.dumps(_search_shiji_events(keyword, chapter_title, limit), ensure_ascii=False, indent=2)


@mcp.tool()
def check_entity_ambiguity(name: str, limit: int = 5) -> str:
    """对同名或字号历史人物进行消歧，返回候选实体列表。"""
    return json.dumps(_check_entity_ambiguity(name, limit), ensure_ascii=False, indent=2)


if __name__ == "__main__":
    mcp.run()