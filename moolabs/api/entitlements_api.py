"""Generated API client for tag Entitlements."""

from __future__ import annotations

from typing import Any

from moolabs.api_client import ApiClient
from moolabs.models._generated import (
    CustomerAccess,
    EntitlementValue,
)


class EntitlementsApi:
    """Endpoints for the Entitlements tag."""

    def __init__(self, api_client: ApiClient | None = None) -> None:
        self.api_client = api_client or ApiClient()

    def get_customer_access(self, customer_id_or_key: str, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> CustomerAccess:
        """Get customer access"""
        _path_params: dict[str, Any] = {'customerIdOrKey': customer_id_or_key}
        _query_params = None
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'GET',
            '/api/v1/customers/{customerIdOrKey}/access',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=None,
            content_type=None,
            response_model=CustomerAccess,
            response_is_array=False,
            timeout=_request_timeout,
        )

    def get_customer_entitlement_value(self, customer_id_or_key: str, feature_key: str, time: str | None = None, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> EntitlementValue:
        """Get customer entitlement value"""
        _path_params: dict[str, Any] = {'customerIdOrKey': customer_id_or_key, 'featureKey': feature_key}
        _query_params: dict[str, Any] = {'time': time}
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'GET',
            '/api/v1/customers/{customerIdOrKey}/entitlements/{featureKey}/value',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=None,
            content_type=None,
            response_model=EntitlementValue,
            response_is_array=False,
            timeout=_request_timeout,
        )

    def get_entitlement_value(self, subject_id_or_key: str, entitlement_id_or_feature_key: str, time: str | None = None, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> EntitlementValue:
        """Get subject entitlement value"""
        _path_params: dict[str, Any] = {'subjectIdOrKey': subject_id_or_key, 'entitlementIdOrFeatureKey': entitlement_id_or_feature_key}
        _query_params: dict[str, Any] = {'time': time}
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'GET',
            '/api/v1/subjects/{subjectIdOrKey}/entitlements/{entitlementIdOrFeatureKey}/value',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=None,
            content_type=None,
            response_model=EntitlementValue,
            response_is_array=False,
            timeout=_request_timeout,
        )

    def get_customer_entitlement_value_v2(self, customer_id_or_key: str, entitlement_id_or_feature_key: str, time: str | None = None, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> EntitlementValue:
        """Get customer entitlement value"""
        _path_params: dict[str, Any] = {'customerIdOrKey': customer_id_or_key, 'entitlementIdOrFeatureKey': entitlement_id_or_feature_key}
        _query_params: dict[str, Any] = {'time': time}
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'GET',
            '/api/v2/customers/{customerIdOrKey}/entitlements/{entitlementIdOrFeatureKey}/value',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=None,
            content_type=None,
            response_model=EntitlementValue,
            response_is_array=False,
            timeout=_request_timeout,
        )
