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

from src.core.engine import WenwenEngine, get_default_engine


def create_mcp_server(engine: Optional[WenwenEngine] = None) -> FastMCP:
    """按可用集市动态注册 MCP 工具：未配 Stage 2 集市时严格保持 4 工具基线不变。"""
    eng = engine or get_default_engine()
    server = FastMCP("wenwen-culture-verifier")
    enabled = set(eng.available_tools())

    @server.tool()
    def verify_quote(
        quote: str,
        claimed_author: Optional[str] = None,
        claimed_title: Optional[str] = None,
        top_k: int = 3,
    ) -> str:
        """核查古诗文、名句的原文真伪、逐字错漏及作者归属，返回标准原文、差异与带 evidence_url 的出处锚点。"""
        return json.dumps(
            eng.verify_quote(quote, claimed_author, claimed_title, top_k),
            ensure_ascii=False,
            indent=2,
        )

    @server.tool()
    def search_works(
        query: Optional[str] = None,
        author: Optional[str] = None,
        title: Optional[str] = None,
        dynasty: Optional[str] = None,
        limit: int = 10,
    ) -> str:
        """按作者、题名、朝代或正文关键词确定性检索公版诗词与单篇诗文作品。"""
        return json.dumps(
            eng.search_works(query, author, title, dynasty, limit),
            ensure_ascii=False,
            indent=2,
        )

    @server.tool()
    def get_person_profile(
        name: str,
        dynasty: Optional[str] = None,
        figure_id: Optional[str] = None,
    ) -> str:
        """查询历史人物基础档案（朝代、字号、生卒、籍贯、Wikidata QID、简介与代表作）。"""
        return json.dumps(
            eng.get_person_profile(name, dynasty, figure_id),
            ensure_ascii=False,
            indent=2,
        )

    @server.tool()
    def check_entity_ambiguity(name: str, limit: int = 5) -> str:
        """对同名或字号历史人物进行消歧，返回候选实体列表与母站人物深链。"""
        return json.dumps(eng.check_entity_ambiguity(name, limit), ensure_ascii=False, indent=2)

    if "audit_cultural_text" in enabled:
        @server.tool()
        def audit_cultural_text(
            text: str,
            check_figures: Optional[list[str]] = None,
            check_places: Optional[list[str]] = None,
            max_quotes: int = 20,
        ) -> str:
            """长文/脚本综合文史体检：抽取引号引文并同步核查诗文、125部典籍、人物消歧与显式地名，返回结构化问题清单与 Markdown 体检报告。"""
            return json.dumps(
                eng.audit_cultural_text(
                    text=text,
                    check_figures=check_figures,
                    check_places=check_places,
                    max_quotes=max_quotes,
                ),
                ensure_ascii=False,
                indent=2,
            )

    if "verify_classic_quote" in enabled:
        @server.tool()
        def verify_classic_quote(
            quote: str,
            book_title: Optional[str] = None,
            top_k: int = 3,
        ) -> str:
            """核查公版经史子集典籍原句与史书出处，返回书名、篇目、原文片段与逐字差异。"""
            return json.dumps(
                eng.verify_classic_quote(quote, book_title, top_k),
                ensure_ascii=False,
                indent=2,
            )

    if "search_by_imagery" in enabled:
        @server.tool()
        def search_by_imagery(
            imageries: list[str],
            dynasty: Optional[str] = None,
            limit: int = 10,
        ) -> str:
            """按多个诗词意象交集（及可选朝代）检索带出处与名句摘录的古诗文作品。"""
            return json.dumps(
                eng.search_by_imagery(imageries, dynasty, limit),
                ensure_ascii=False,
                indent=2,
            )

    if "get_literary_school" in enabled:
        @server.tool()
        def get_literary_school(name: str, limit: int = 20) -> str:
            """查询文学流派或并称（如唐宋八大家、婉约派）的权威成员名单与书目引文。"""
            return json.dumps(
                eng.get_literary_school(name, limit),
                ensure_ascii=False,
                indent=2,
            )

    if "resolve_historical_place" in enabled:
        @server.tool()
        def resolve_historical_place(
            name: str,
            dynasty: Optional[str] = None,
            limit: int = 10,
        ) -> str:
            """将古地名换算为今地名、省区、经纬度坐标与历史别名（商业合规切片，零非商数据）。"""
            return json.dumps(
                eng.resolve_historical_place(name, dynasty, limit),
                ensure_ascii=False,
                indent=2,
            )

    if "search_poetry_by_meaning" in enabled:
        @server.tool()
        def search_poetry_by_meaning(
            query: str,
            scope: str = "all",
            limit: int = 8,
        ) -> str:
            """按白话意境或主题语义检索公版名句、精选古诗文与经史典籍片段（scope 可选 all / famous_lines / poems / classic_passages）。"""
            return json.dumps(
                eng.search_poetry_by_meaning(query, scope, limit),
                ensure_ascii=False,
                indent=2,
            )

    return server


engine = get_default_engine()
mcp = create_mcp_server(engine)


if __name__ == "__main__":
    mcp.run()
