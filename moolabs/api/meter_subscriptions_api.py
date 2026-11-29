"""Generated API client for tag MeterSubscriptions."""

from __future__ import annotations

from typing import Any

from moolabs.api_client import ApiClient
from moolabs.models._generated import (
    Subscription,
    SubscriptionCreate,
    SubscriptionEdit,
    SubscriptionEditResult,
    SubscriptionExpanded,
    SubscriptionPaginatedResponse,
)


class MeterSubscriptionsApi:
    """Endpoints for the MeterSubscriptions tag."""

    def __init__(self, api_client: ApiClient | None = None) -> None:
        self.api_client = api_client or ApiClient()

    def list_subscriptions(self, customer_id: str | None = None, quote_origin_key: str | None = None, status: list[Any] | None = None, order: str | None = None, order_by: str | None = None, page: int | None = None, page_size: int | None = None, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> SubscriptionPaginatedResponse:
        """List subscriptions"""
        _path_params = None
        _query_params: dict[str, Any] = {'customerId': customer_id, 'quoteOriginKey': quote_origin_key, 'status': status, 'order': order, 'orderBy': order_by, 'page': page, 'pageSize': page_size}
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'GET',
            '/api/v1/subscriptions',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=None,
            content_type=None,
            response_model=SubscriptionPaginatedResponse,
            response_is_array=False,
            timeout=_request_timeout,
        )

    def create_subscription(self, subscription_create: SubscriptionCreate, idempotency_key: str | None = None, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> Subscription:
        """Create subscription"""
        _path_params = None
        _query_params = None
        _header_params: dict[str, Any] = {'Idempotency-Key': idempotency_key}
        if _headers:
            _header_params.update(_headers)
        return self.api_client.request(
            'POST',
            '/api/v1/subscriptions',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=subscription_create,
            content_type='application/json',
            response_model=Subscription,
            response_is_array=False,
            timeout=_request_timeout,
        )

    def get_subscription(self, subscription_id: str, at: str | None = None, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> SubscriptionExpanded:
        """Get subscription"""
        _path_params: dict[str, Any] = {'subscriptionId': subscription_id}
        _query_params: dict[str, Any] = {'at': at}
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'GET',
            '/api/v1/subscriptions/{subscriptionId}',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=None,
            content_type=None,
            response_model=SubscriptionExpanded,
            response_is_array=False,
            timeout=_request_timeout,
        )

    def edit_subscription(self, subscription_id: str, subscription_edit: SubscriptionEdit, _request_timeout: float | tuple[float, float] | None = None, _headers: dict[str, str] | None = None) -> SubscriptionEditResult:
        """Edit subscription"""
        _path_params: dict[str, Any] = {'subscriptionId': subscription_id}
        _query_params = None
        _header_params = dict(_headers) if _headers else None
        return self.api_client.request(
            'PATCH',
            '/api/v1/subscriptions/{subscriptionId}',
            path_params=_path_params,
            query_params=_query_params,
            header_params=_header_params,
            body=subscription_edit,
            content_type='application/json',
            response_model=SubscriptionEditResult,
            response_is_array=False,
            timeout=_request_timeout,
        )
