from typing import Any, Generator
from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage
from tools._client import invoke_wenwen_endpoint


class VerifyQuoteTool(Tool):
    def _invoke(self, tool_parameters: dict[str, Any]) -> Generator[ToolInvokeMessage, None, None]:
        payload: dict[str, Any] = {
            "quote": (tool_parameters.get("quote") or "").strip(),
            "top_k": int(tool_parameters.get("top_k") or 3),
        }
        if tool_parameters.get("claimed_author"):
            payload["claimed_author"] = str(tool_parameters["claimed_author"]).strip()
        if tool_parameters.get("claimed_title"):
            payload["claimed_title"] = str(tool_parameters["claimed_title"]).strip()
        yield from invoke_wenwen_endpoint(self, "/api/tools/verify_quote", payload)
