from typing import Any
import requests
from dify_plugin import ToolProvider
from dify_plugin.errors.tool import ToolProviderCredentialValidationError


class WenwenCultureProvider(ToolProvider):
    """Validate Wenwen API credentials against /api/quota."""

    def _validate_credentials(self, credentials: dict[str, Any]) -> None:
        api_key = (credentials.get("api_key") or "").strip()
        if not api_key:
            raise ToolProviderCredentialValidationError("API key is required.")
        try:
            resp = requests.get(
                "https://wenwen.aeyoome.com/api/quota",
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=15,
            )
        except requests.RequestException as exc:
            raise ToolProviderCredentialValidationError(f"Connection failed: {exc}") from exc
        if resp.status_code != 200:
            raise ToolProviderCredentialValidationError(
                f"Invalid API key or quota check failed (HTTP {resp.status_code})."
            )
