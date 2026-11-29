"""Client configuration for generated Moolabs SDK API classes."""

from __future__ import annotations


class Configuration:
    """Connection and authentication settings for an ApiClient."""

    def __init__(
        self,
        host: str = "https://api.moolabs.com",
        access_token: str | None = None,
        api_key: dict[str, str] | None = None,
        api_key_prefix: dict[str, str] | None = None,
        timeout: float | tuple[float, float] | None = 30.0,
    ) -> None:
        self.host = host.rstrip("/")
        self.access_token = access_token
        self.api_key: dict[str, str] = dict(api_key or {})
        self.api_key_prefix: dict[str, str] = dict(api_key_prefix or {})
        self.timeout = timeout
        self.user_agent = "moolabs-python/0.4.0"

    def get_auth_headers(self) -> dict[str, str]:
        """Build Authorization headers from access_token or api_key."""
        if self.access_token:
            return {"Authorization": f"Bearer {self.access_token}"}
        for key_name, key_val in self.api_key.items():
            if not key_val:
                continue
            prefix = self.api_key_prefix.get(key_name, "Bearer")
            return {"Authorization": f"{prefix} {key_val}".strip()}
        return {}
