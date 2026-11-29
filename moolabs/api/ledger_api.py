"""Generated API client for tag Ledger."""

from __future__ import annotations

from typing import Any

from moolabs.api_client import ApiClient
from moolabs.models._generated import (
    BatchWalletStateRequest,
    BatchWalletStateResponse,
)


class LedgerApi:
    """Endpoints for the Ledger tag."""

    def __init__(self, api_client: ApiClient | None = None) -> None:
        self.api_client = api_client or ApiClient()

    def get_wallet_state(self, wallet_id: str, tenant_id: str | None = None, pool_id: str | None = None, as_of: str | None = None, consistency: str | None = None, effective_as_of: str | None = None, recorded_as_of: str | None = None, consistent_view: bool | None = None, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> object:
        """Get Wallet State"""
        _path_params = None
        _query_params: dict[str, Any] = {'wallet_id': wallet_id, 'tenant_id': tenant_id, 'pool_id': pool_id, 'as_of': as_of, 'consistency': consistency, 'effective_as_of': effective_as_of, 'recorded_as_of': recorded_as_of, 'consistent_view': consistent_view}
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'GET',
            '/v1/ledger/state',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=None,
            content_type=None,
            response_model=None,
            response_is_array=False,
            timeout=_request_timeout,
        )

    def get_wallet_states_batch(self, batch_wallet_state_request: BatchWalletStateRequest, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> BatchWalletStateResponse:
        """Get Wallet States Batch"""
        _path_params = None
        _query_params = None
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'POST',
            '/v1/ledger/state/batch',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=batch_wallet_state_request,
            content_type='application/json',
            response_model=BatchWalletStateResponse,
            response_is_array=False,
            timeout=_request_timeout,
        )

    def get_ledger_balance(self, pool_id: str, wallet_id: str, as_of_effective_at: str, tenant_id: str | None = None, as_of_recorded_at: str | None = None, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> object:
        """Get Ledger Balance"""
        _path_params = None
        _query_params: dict[str, Any] = {'tenant_id': tenant_id, 'pool_id': pool_id, 'wallet_id': wallet_id, 'as_of_effective_at': as_of_effective_at, 'as_of_recorded_at': as_of_recorded_at}
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'GET',
            '/v1/ledger/balance',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=None,
            content_type=None,
            response_model=None,
            response_is_array=False,
            timeout=_request_timeout,
        )
