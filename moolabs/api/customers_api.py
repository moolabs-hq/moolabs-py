"""Generated API client for tag Customers."""

from __future__ import annotations

from typing import Any

from moolabs.api_client import ApiClient
from moolabs.models._generated import (
    Customer,
    CustomerCreate,
    CustomerPaginatedResponse,
    CustomerReplaceUpdate,
    SubscriptionPaginatedResponse,
)


class CustomersApi:
    """Endpoints for the Customers tag."""

    def __init__(self, api_client: ApiClient | None = None) -> None:
        self.api_client = api_client or ApiClient()

    def create_customer(self, customer_create: CustomerCreate, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> Customer:
        """Create customer"""
        _path_params = None
        _query_params = None
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'POST',
            '/api/v1/customers',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=customer_create,
            content_type='application/json',
            response_model=Customer,
            response_is_array=False,
            timeout=_request_timeout,
        )

    def list_customers(self, page: int | None = None, page_size: int | None = None, order: str | None = None, order_by: str | None = None, include_deleted: bool | None = None, key: str | None = None, keys: list[Any] | None = None, name: str | None = None, primary_email: str | None = None, subject: str | None = None, plan_key: str | None = None, expand: list[Any] | None = None, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> CustomerPaginatedResponse:
        """List customers"""
        _path_params = None
        _query_params: dict[str, Any] = {'page': page, 'pageSize': page_size, 'order': order, 'orderBy': order_by, 'includeDeleted': include_deleted, 'key': key, 'keys': keys, 'name': name, 'primaryEmail': primary_email, 'subject': subject, 'planKey': plan_key, 'expand': expand}
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'GET',
            '/api/v1/customers',
            path_params=_path_params,
            query_params=_query_params,
            non_exploded_query_params=frozenset(('keys',)),
            header_params=_header_params,
            body=None,
            content_type=None,
            response_model=CustomerPaginatedResponse,
            response_is_array=False,
            timeout=_request_timeout,
        )

    def get_customer(self, customer_id_or_key: str, expand: list[Any] | None = None, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> Customer:
        """Get customer"""
        _path_params: dict[str, Any] = {'customerIdOrKey': customer_id_or_key}
        _query_params: dict[str, Any] = {'expand': expand}
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'GET',
            '/api/v1/customers/{customerIdOrKey}',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=None,
            content_type=None,
            response_model=Customer,
            response_is_array=False,
            timeout=_request_timeout,
        )

    def update_customer(self, customer_id_or_key: str, customer_replace_update: CustomerReplaceUpdate, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> Customer:
        """Update customer"""
        _path_params: dict[str, Any] = {'customerIdOrKey': customer_id_or_key}
        _query_params = None
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'PUT',
            '/api/v1/customers/{customerIdOrKey}',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=customer_replace_update,
            content_type='application/json',
            response_model=Customer,
            response_is_array=False,
            timeout=_request_timeout,
        )

    def list_customer_subscriptions(self, customer_id_or_key: str, status: list[Any] | None = None, order: str | None = None, order_by: str | None = None, page: int | None = None, page_size: int | None = None, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> SubscriptionPaginatedResponse:
        """List customer subscriptions"""
        _path_params: dict[str, Any] = {'customerIdOrKey': customer_id_or_key}
        _query_params: dict[str, Any] = {'status': status, 'order': order, 'orderBy': order_by, 'page': page, 'pageSize': page_size}
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'GET',
            '/api/v1/customers/{customerIdOrKey}/subscriptions',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=None,
            content_type=None,
            response_model=SubscriptionPaginatedResponse,
            response_is_array=False,
            timeout=_request_timeout,
        )
