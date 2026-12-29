from typing import Any, Generator
from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage
from tools._client import invoke_wenwen_endpoint


class SearchPoetryByMeaningTool(Tool):
    def _invoke(self, tool_parameters: dict[str, Any]) -> Generator[ToolInvokeMessage, None, None]:
        payload: dict[str, Any] = {
            "query": (tool_parameters.get("query") or "").strip(),
            "scope": str(tool_parameters.get("scope") or "all").strip(),
            "limit": int(tool_parameters.get("limit") or 8),
        }
        yield from invoke_wenwen_endpoint(self, "/api/tools/search_poetry_by_meaning", payload)
