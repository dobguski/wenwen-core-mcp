from typing import Any, Generator
from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage
from tools._client import invoke_wenwen_endpoint


class VerifyArticleTool(Tool):
    def _invoke(self, tool_parameters: dict[str, Any]) -> Generator[ToolInvokeMessage, None, None]:
        text = (tool_parameters.get("text") or "").strip()
        yield from invoke_wenwen_endpoint(self, "/api/verify", {"text": text})
