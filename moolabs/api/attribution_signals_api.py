"""Generated API client for tag AttributionSignals."""

from __future__ import annotations

from typing import Any

from moolabs.api_client import ApiClient
from moolabs.models._generated import (
    AttributionSignalRequest,
    AttributionSignalResponse,
)


class AttributionSignalsApi:
    """Endpoints for the AttributionSignals tag."""

    def __init__(self, api_client: ApiClient | None = None) -> None:
        self.api_client = api_client or ApiClient()

    def ingest_signals(self, attribution_signal_request: AttributionSignalRequest, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> AttributionSignalResponse:
        """Ingest Signals"""
        _path_params = None
        _query_params = None
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'POST',
            '/api/v1/attribution/signals',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=attribution_signal_request,
            content_type='application/json',
            response_model=AttributionSignalResponse,
            response_is_array=False,
            timeout=_request_timeout,
        )
