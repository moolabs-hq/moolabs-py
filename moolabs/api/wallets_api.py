"""Generated API client for tag Wallets."""

from __future__ import annotations

from typing import Any

from moolabs.api_client import ApiClient
from moolabs.models._generated import (
    BatchWalletsBySubjectsRequest,
    WalletResponse,
)


class WalletsApi:
    """Endpoints for the Wallets tag."""

    def __init__(self, api_client: ApiClient | None = None) -> None:
        self.api_client = api_client or ApiClient()

    def resolve_tenant_and_pool(self, subject_id: str, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> object:
        """Resolve Tenant And Pool"""
        _path_params = None
        _query_params: dict[str, Any] = {'subject_id': subject_id}
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'GET',
            '/v1/wallets/resolve',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=None,
            content_type=None,
            response_model=None,
            response_is_array=False,
            timeout=_request_timeout,
        )

    def list_wallets_by_subjects_v1(self, batch_wallets_by_subjects_request: BatchWalletsBySubjectsRequest, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> object:
        """List Wallets By Subjects"""
        _path_params = None
        _query_params = None
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'POST',
            '/v1/wallets/by-subjects',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=batch_wallets_by_subjects_request,
            content_type='application/json',
            response_model=None,
            response_is_array=False,
            timeout=_request_timeout,
        )

    def get_wallet(self, wallet_id: str, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> WalletResponse:
        """Get Wallet"""
        _path_params: dict[str, Any] = {'wallet_id': wallet_id}
        _query_params = None
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'GET',
            '/v1/wallets/{wallet_id}',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=None,
            content_type=None,
            response_model=WalletResponse,
            response_is_array=False,
            timeout=_request_timeout,
        )
