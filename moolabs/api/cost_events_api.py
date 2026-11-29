"""Generated API client for tag CostEvents."""

from __future__ import annotations

from typing import Any

from moolabs.api_client import ApiClient
from moolabs.models._generated import (
    BatchIngestRequest,
    CostAdjustmentCreate,
    CostAdjustmentResponse,
    CostEventIngest,
    CostEventResponse,
)


class CostEventsApi:
    """Endpoints for the CostEvents tag."""

    def __init__(self, api_client: ApiClient | None = None) -> None:
        self.api_client = api_client or ApiClient()

    def ingest_event(self, cost_event_ingest: CostEventIngest, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> CostEventResponse:
        """Ingest Cost Event"""
        _path_params = None
        _query_params = None
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'POST',
            '/api/v1/cost/ingest',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=cost_event_ingest,
            content_type='application/json',
            response_model=CostEventResponse,
            response_is_array=False,
            timeout=_request_timeout,
        )

    def ingest_events_batch(self, batch_ingest_request: BatchIngestRequest, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> object:
        """Batch Ingest Cost Events"""
        _path_params = None
        _query_params = None
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'POST',
            '/api/v1/cost/ingest/batch',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=batch_ingest_request,
            content_type='application/json',
            response_model=None,
            response_is_array=False,
            timeout=_request_timeout,
        )

    def submit_adjustment(self, cost_adjustment_create: CostAdjustmentCreate, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> CostAdjustmentResponse:
        """Submit Adjustment"""
        _path_params = None
        _query_params = None
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'POST',
            '/api/v1/cost/adjustments',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=cost_adjustment_create,
            content_type='application/json',
            response_model=CostAdjustmentResponse,
            response_is_array=False,
            timeout=_request_timeout,
        )
