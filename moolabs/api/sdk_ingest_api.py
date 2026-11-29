"""Generated API client for tag SdkIngest."""

from __future__ import annotations

from typing import Any

from moolabs.api_client import ApiClient
from moolabs.models._generated import (
    SDKBatchIngestRequest,
    SDKBatchIngestResponse,
)


class SdkIngestApi:
    """Endpoints for the SdkIngest tag."""

    def __init__(self, api_client: ApiClient | None = None) -> None:
        self.api_client = api_client or ApiClient()

    def ingest_sdk_spans(self, sdk_batch_ingest_request: SDKBatchIngestRequest, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> SDKBatchIngestResponse:
        """Ingest Sdk Batch"""
        _path_params = None
        _query_params = None
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'POST',
            '/api/v1/ingest/batch',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=sdk_batch_ingest_request,
            content_type='application/json',
            response_model=SDKBatchIngestResponse,
            response_is_array=False,
            timeout=_request_timeout,
        )
