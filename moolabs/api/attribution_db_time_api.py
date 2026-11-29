"""Generated API client for tag AttributionDbTime."""

from __future__ import annotations

from typing import Any

from moolabs.api_client import ApiClient
from moolabs.models._generated import (
    DbTimeEvidenceBatchRequest,
    DbTimeEvidenceBatchResponse,
)


class AttributionDbTimeApi:
    """Endpoints for the AttributionDbTime tag."""

    def __init__(self, api_client: ApiClient | None = None) -> None:
        self.api_client = api_client or ApiClient()

    def ingest_db_time_batch_api_v1(self, db_time_evidence_batch_request: DbTimeEvidenceBatchRequest, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> DbTimeEvidenceBatchResponse:
        """Ingest Db Time Batch"""
        _path_params = None
        _query_params = None
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'POST',
            '/api/v1/attribution/db-time/evidence-batches',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=db_time_evidence_batch_request,
            content_type='application/json',
            response_model=DbTimeEvidenceBatchResponse,
            response_is_array=False,
            timeout=_request_timeout,
        )
