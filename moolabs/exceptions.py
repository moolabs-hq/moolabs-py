"""HTTP exception hierarchy for generated Moolabs SDK API clients."""

from __future__ import annotations

from typing import Any


class ApiException(Exception):
    """Raised when a backend endpoint returns an HTTP error status."""

    def __init__(
        self,
        status: int | None = None,
        reason: str | None = None,
        body: str | None = None,
        headers: dict[str, str] | None = None,
        data: Any = None,
    ) -> None:
        self.status = status
        self.reason = reason
        self.body = body
        self.headers = headers or {}
        self.data = data
        msg = f"HTTP {status} {reason or ''}".strip()
        if body:
            msg = f"{msg}: {body[:500]}"
        super().__init__(msg)
