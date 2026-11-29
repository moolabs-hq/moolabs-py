"""Generated API client for tag Events."""

from __future__ import annotations

from typing import Any

from moolabs.api_client import ApiClient
from moolabs.models._generated import (
    Event,
)


class EventsApi:
    """Endpoints for the Events tag."""

    def __init__(self, api_client: ApiClient | None = None) -> None:
        self.api_client = api_client or ApiClient()

    def ingest_events(self, event: Event, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> None:
        """Ingest events"""
        _path_params = None
        _query_params = None
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'POST',
            '/api/v1/events',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=event,
            content_type='application/cloudevents+json',
            response_model=None,
            response_is_array=False,
            timeout=_request_timeout,
        )
