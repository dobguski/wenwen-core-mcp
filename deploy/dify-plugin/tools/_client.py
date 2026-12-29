import json
from typing import Any, Generator
import requests
from dify_plugin.entities.tool import ToolInvokeMessage

BASE_URL = "https://wenwen.aeyoome.com"


def invoke_wenwen_endpoint(
    tool,
    path: str,
    payload: dict[str, Any],
) -> Generator[ToolInvokeMessage, None, None]:
    """Send a JSON POST request to wenwen.aeyoome.com and yield Dify tool messages."""
    api_key = (tool.runtime.credentials.get("api_key") or "").strip()
    if not api_key:
        yield tool.create_text_message("Error: Missing Wenwen API key (ww_live_...).")
        return

    try:
        resp = requests.post(
            f"{BASE_URL}{path}",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=30,
        )
    except requests.RequestException as exc:
        yield tool.create_text_message(f"Request error: {exc}")
        return

    try:
        data = resp.json()
    except ValueError:
        yield tool.create_text_message(f"HTTP {resp.status_code}: {resp.text[:500]}")
        return

    if resp.status_code >= 400:
        detail = data.get("detail") or data.get("message") or json.dumps(data, ensure_ascii=False)
        yield tool.create_text_message(f"HTTP {resp.status_code}: {detail}")
        return

    yield tool.create_json_message(data)
    yield tool.create_text_message(json.dumps(data, ensure_ascii=False, indent=2))
