"""Thin httpx-backed HTTP transport shared by generated API classes."""

from __future__ import annotations

from enum import Enum
from typing import Any
from urllib.parse import quote

import httpx
from pydantic import BaseModel

from .configuration import Configuration
from .exceptions import ApiException


def _stringify_param(value: Any) -> str:
    """Serialize a scalar/Enum parameter value to its wire string."""
    if isinstance(value, Enum):
        value = value.value
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _format_path_param(name: str, value: Any) -> str:
    """Validate and percent-encode one URL path segment."""
    raw = _stringify_param(value)
    if raw in {"", ".", ".."}:
        raise ValueError(f"path parameter {name!r} must not be empty or dot-segment ({raw!r})")
    return quote(raw, safe="")


def _serialize_body(body: Any) -> Any:
    if isinstance(body, BaseModel):
        return body.model_dump(by_alias=True, exclude_none=True, mode="json")
    if isinstance(body, Enum):
        return body.value
    if isinstance(body, list):
        return [_serialize_body(item) for item in body]
    if isinstance(body, dict):
        return {k: _serialize_body(v) for k, v in body.items()}
    return body


def _deserialize_response(
    data: Any,
    response_model: type[Any] | None,
    is_array: bool,
) -> Any:
    if response_model is None:
        return data
    if is_array and isinstance(data, list):
        out: list[Any] = []
        for item in data:
            if isinstance(response_model, type) and issubclass(response_model, BaseModel):
                try:
                    out.append(response_model.model_validate(item))
                except Exception:
                    out.append(item)
            else:
                out.append(item)
        return out
    if isinstance(response_model, type) and issubclass(response_model, BaseModel):
        try:
            return response_model.model_validate(data)
        except Exception:
            return data
    return data


class ApiClient:
    """Synchronous HTTP client backed by a pooled httpx.Client."""

    def __init__(self, configuration: Configuration | None = None) -> None:
        self.configuration = configuration or Configuration()
        self.default_headers: dict[str, str] = {
            "User-Agent": self.configuration.user_agent,
            "Accept": "application/json",
        }
        self._client = httpx.Client(
            timeout=self.configuration.timeout,
            follow_redirects=True,
        )

    def set_default_header(self, header_name: str, header_value: str) -> None:
        """Set a default header sent with every request."""
        self.default_headers[header_name] = header_value

    def close(self) -> None:
        """Close the underlying httpx connection pool."""
        self._client.close()

    def __enter__(self) -> "ApiClient":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def request(
        self,
        method: str,
        path: str,
        *,
        path_params: dict[str, Any] | None = None,
        query_params: dict[str, Any] | None = None,
        non_exploded_query_params: frozenset[str] | None = None,
        header_params: dict[str, Any] | None = None,
        body: Any = None,
        content_type: str | None = None,
        response_model: type[Any] | None = None,
        response_is_array: bool = False,
        timeout: float | tuple[float, float] | None = None,
    ) -> Any:
        """Execute an HTTP request and deserialize the response."""
        resolved_path = path
        for key, value in (path_params or {}).items():
            encoded = _format_path_param(key, value)
            resolved_path = resolved_path.replace(f"{{{key}}}", encoded)

        url = f"{self.configuration.host}{resolved_path}"
        headers = dict(self.default_headers)
        headers.update(self.configuration.get_auth_headers())
        for key, value in (header_params or {}).items():
            if value is not None:
                headers[key] = _stringify_param(value)

        non_exploded = non_exploded_query_params or frozenset()
        params: list[tuple[str, str]] = []
        for key, value in (query_params or {}).items():
            if value is None:
                continue
            if isinstance(value, (list, tuple)):
                if key in non_exploded:
                    params.append((key, ",".join(_stringify_param(item) for item in value)))
                else:
                    for item in value:
                        params.append((key, _stringify_param(item)))
            else:
                params.append((key, _stringify_param(value)))

        kwargs: dict[str, Any] = {"headers": headers, "params": params or None}
        if timeout is not None:
            kwargs["timeout"] = timeout
        if body is not None:
            if content_type:
                headers["Content-Type"] = content_type
            kwargs["json"] = _serialize_body(body)

        resp = self._client.request(method, url, **kwargs)
        if resp.status_code >= 300:
            raise ApiException(
                status=resp.status_code,
                reason=resp.reason_phrase,
                body=resp.text,
                headers=dict(resp.headers),
            )
        if resp.status_code == 204 or not resp.content:
            return None
        resp_ct = resp.headers.get("content-type", "")
        if "json" in resp_ct.lower():
            data = resp.json()
            return _deserialize_response(data, response_model, response_is_array)
        return resp.text
