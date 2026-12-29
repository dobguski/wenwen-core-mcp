from typing import Any, Generator
from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage
from tools._client import invoke_wenwen_endpoint


def _split_csv(raw: Any, limit: int = 10) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        items = [str(x).strip() for x in raw if str(x).strip()]
    else:
        items = [x.strip() for x in str(raw).replace("\uff0c", ",").split(",") if x.strip()]
    return items[:limit]


class AuditCulturalTextTool(Tool):
    def _invoke(self, tool_parameters: dict[str, Any]) -> Generator[ToolInvokeMessage, None, None]:
        payload: dict[str, Any] = {
            "text": (tool_parameters.get("text") or "").strip(),
        }
        figures = _split_csv(tool_parameters.get("check_figures"))
        places = _split_csv(tool_parameters.get("check_places"))
        if figures:
            payload["check_figures"] = figures
        if places:
            payload["check_places"] = places
        yield from invoke_wenwen_endpoint(self, "/api/audit", payload)
