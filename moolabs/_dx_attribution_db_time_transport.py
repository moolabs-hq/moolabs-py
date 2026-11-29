"""Fail-open HTTP delivery for immutable DB-time evidence batches."""

from __future__ import annotations

import math
import threading
import time
from typing import Any, Callable
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ._dx_attribution_db_time import _DbTimeFlushOutcome, _FrozenDbTimeBatch
from ._dx_urls import derive_host


_RETRYABLE_STATUSES = frozenset({408, 425, 429})
HttpPost = Callable[[str, dict[str, str], bytes, float], int]


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(
        self,
        _request: Request,
        _file_pointer: Any,
        _code: int,
        _message: str,
        _headers: Any,
        _new_url: str,
    ) -> None:
        return None


def _default_http_post(
    url: str,
    headers: dict[str, str],
    body: bytes,
    timeout: float,
) -> int:
    request = Request(url=url, data=body, headers=headers, method="POST")
    try:
        opener = build_opener(_NoRedirectHandler())
        with opener.open(request, timeout=timeout) as response:  # noqa: S310
            return int(response.status)
    except HTTPError as exc:
        return int(exc.code)


def _validated_integer(name: str, value: Any, *, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(
            f"{name} must be an integer in [{minimum}, {maximum}], got {value!r}"
        )
    return value


def _validated_time(name: str, value: Any, *, positive: bool) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number, got {value!r}")
    result = float(value)
    valid_bound = result > 0 if positive else result >= 0
    if not math.isfinite(result) or not valid_bound:
        bound = "positive" if positive else "non-negative"
        raise ValueError(f"{name} must be finite and {bound}, got {value!r}")
    return result


class _DbTimeEvidenceTransport:
    """Deliver one frozen DB-time batch with bounded fail-open retries."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        max_retries: int = 3,
        initial_backoff_sec: float = 0.1,
        request_timeout_sec: float = 10.0,
        http_post: HttpPost | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not isinstance(api_key, str) or not api_key:
            raise ValueError("api_key must be a non-empty string")
        if not callable(http_post or _default_http_post):
            raise ValueError("http_post must be callable")
        if not callable(sleep):
            raise ValueError("sleep must be callable")

        self._url = (
            f"{derive_host('acute', base_url)}"
            "/api/v1/attribution/db-time/evidence-batches"
        )
        self._headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        self._max_retries = _validated_integer(
            "max_retries", max_retries, minimum=0, maximum=10
        )
        self._initial_backoff_sec = _validated_time(
            "initial_backoff_sec", initial_backoff_sec, positive=False
        )
        self._request_timeout_sec = _validated_time(
            "request_timeout_sec", request_timeout_sec, positive=True
        )
        self._http_post = http_post or _default_http_post
        self._sleep = sleep
        self._stats_lock = threading.Lock()
        self._stats = {
            "http_attempts": 0,
            "delivered": 0,
            "retries": 0,
            "terminal_drops": 0,
            "retry_exhausted_drops": 0,
            "network_errors": 0,
        }

    @property
    def max_blocking_seconds(self) -> float:
        request_time = (self._max_retries + 1) * self._request_timeout_sec
        backoff_time = self._initial_backoff_sec * (2**self._max_retries - 1)
        return request_time + backoff_time

    def __call__(self, frozen: _FrozenDbTimeBatch) -> _DbTimeFlushOutcome:
        try:
            if not isinstance(frozen, _FrozenDbTimeBatch):
                return self._retry_exhausted()
            for attempt in range(self._max_retries + 1):
                status: int | None = None
                self._increment("http_attempts")
                try:
                    status = self._http_post(
                        self._url,
                        dict(self._headers),
                        frozen.body,
                        self._request_timeout_sec,
                    )
                except Exception:  # noqa: BLE001 - transport is fail-open
                    self._increment("network_errors")

                if type(status) is int and 200 <= status < 300:
                    self._increment("delivered")
                    return _DbTimeFlushOutcome.DELIVERED
                if type(status) is int and self._is_terminal_status(status):
                    self._increment("terminal_drops")
                    return _DbTimeFlushOutcome.TERMINAL_DROP
                if attempt >= self._max_retries:
                    return self._retry_exhausted()
                self._increment("retries")
                try:
                    self._sleep(self._initial_backoff_sec * (2**attempt))
                except Exception:  # noqa: BLE001 - transport is fail-open
                    return self._retry_exhausted()
        except Exception:  # noqa: BLE001 - never escape into application code
            return self._retry_exhausted()
        return self._retry_exhausted()

    def stats(self) -> dict[str, int]:
        with self._stats_lock:
            return dict(self._stats)

    @staticmethod
    def _is_terminal_status(status: int) -> bool:
        if status in _RETRYABLE_STATUSES or 500 <= status < 600:
            return False
        return 300 <= status < 500

    def _retry_exhausted(self) -> _DbTimeFlushOutcome:
        self._increment("retry_exhausted_drops")
        return _DbTimeFlushOutcome.RETRY_EXHAUSTED

    def _increment(self, name: str) -> None:
        with self._stats_lock:
            self._stats[name] += 1
