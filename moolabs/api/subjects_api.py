"""Generated API client for tag Subjects."""

from __future__ import annotations

from typing import Any

from moolabs.api_client import ApiClient
from moolabs.models._generated import (
    Subject,
    SubjectUpsert,
)


class SubjectsApi:
    """Endpoints for the Subjects tag."""

    def __init__(self, api_client: ApiClient | None = None) -> None:
        self.api_client = api_client or ApiClient()

    def list_subjects(self, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> list[Subject]:
        """List subjects"""
        _path_params = None
        _query_params = None
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'GET',
            '/api/v1/subjects',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=None,
            content_type=None,
            response_model=Subject,
            response_is_array=True,
            timeout=_request_timeout,
        )

    def upsert_subject(self, subject_upsert: list[SubjectUpsert], _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> list[Subject]:
        """Upsert subject"""
        _path_params = None
        _query_params = None
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'POST',
            '/api/v1/subjects',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=subject_upsert,
            content_type='application/json',
            response_model=Subject,
            response_is_array=True,
            timeout=_request_timeout,
        )

    def get_subject(self, subject_id_or_key: str, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> Subject:
        """Get subject"""
        _path_params: dict[str, Any] = {'subjectIdOrKey': subject_id_or_key}
        _query_params = None
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'GET',
            '/api/v1/subjects/{subjectIdOrKey}',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=None,
            content_type=None,
            response_model=Subject,
            response_is_array=False,
            timeout=_request_timeout,
        )
