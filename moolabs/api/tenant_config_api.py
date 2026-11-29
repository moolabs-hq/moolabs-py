"""Generated API client for tag TenantConfig."""

from __future__ import annotations

from typing import Any

from moolabs.api_client import ApiClient
from moolabs.models._generated import (
    TenantConfigResponse,
)


class TenantConfigApi:
    """Endpoints for the TenantConfig tag."""

    def __init__(self, api_client: ApiClient | None = None) -> None:
        self.api_client = api_client or ApiClient()

    def get_tenant_config(self, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> TenantConfigResponse:
        """Get tenant regional config for SDK auto-discovery"""
        _path_params = None
        _query_params = None
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'GET',
            '/v1/tenant/config',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=None,
            content_type=None,
            response_model=TenantConfigResponse,
            response_is_array=False,
            timeout=_request_timeout,
        )
