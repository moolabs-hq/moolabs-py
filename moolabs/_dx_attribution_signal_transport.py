"""Fail-open HTTP delivery for frozen attribution signal windows."""

from __future__ import annotations

import math
import threading
import time
from typing import Any, Callable, Optional
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ._dx_attribution_signals import _FlushOutcome, _FrozenSignalFlush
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


class _AttributionSignalTransport:
    """Deliver one immutable C1b flush with bounded retries.

    The Task 10 emitter owns window identity and accounting. This callback owns
    only HTTP classification: 2xx is delivered, non-retryable responses are
    terminal drops, and transient failures exhaust into a retry drop. It never
    raises into the emitter worker.
    """

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        max_retries: int = 3,
        initial_backoff_sec: float = 0.1,
        request_timeout_sec: float = 10.0,
        http_post: Optional[HttpPost] = None,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if not isinstance(api_key, str) or not api_key:
            raise ValueError("api_key must be a non-empty string")
        if not callable(http_post or _default_http_post):
            raise ValueError("http_post must be callable")
        if not callable(sleep):
            raise ValueError("sleep must be callable")
        if not callable(monotonic):
            raise ValueError("monotonic must be callable")

        self._url = f"{derive_host('acute', base_url)}/api/v1/attribution/signals"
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
        self._monotonic = monotonic
        self._stop_event = threading.Event()
        self._deadline_lock = threading.Lock()
        self._drain_deadline: Optional[float] = None
        self._stats_lock = threading.Lock()
        self._stats = {
            "http_attempts": 0,
            "delivered": 0,
            "retries": 0,
            "terminal_drops": 0,
            "retry_exhausted_drops": 0,
            "network_errors": 0,
        }

    def __call__(self, frozen: _FrozenSignalFlush) -> _FlushOutcome:
        try:
            if not isinstance(frozen, _FrozenSignalFlush):
                return self._retry_exhausted()

            for attempt in range(self._max_retries + 1):
                if self._stop_event.is_set():
                    return _FlushOutcome.ABANDONED
                request_timeout = self._request_timeout_for_attempt()
                if request_timeout is None:
                    return _FlushOutcome.ABANDONED
                status: Optional[int] = None
                self._increment("http_attempts")
                try:
                    status = self._http_post(
                        self._url,
                        dict(self._headers),
                        frozen.body,
                        request_timeout,
                    )
                except Exception:  # noqa: BLE001 - transport is fail-open
                    self._increment("network_errors")

                if type(status) is int and 200 <= status < 300:
                    self._increment("delivered")
                    return _FlushOutcome.DELIVERED
                if self._stop_event.is_set():
                    return _FlushOutcome.ABANDONED
                if type(status) is int and self._is_terminal_status(status):
                    self._increment("terminal_drops")
                    return _FlushOutcome.TERMINAL_DROP
                if attempt >= self._max_retries:
                    return self._retry_exhausted()

                self._increment("retries")
                try:
                    delay = self._bounded_backoff_delay(attempt)
                    if delay is None:
                        return _FlushOutcome.ABANDONED
                    if self._sleep is time.sleep:
                        if self._stop_event.wait(delay):
                            return _FlushOutcome.ABANDONED
                    else:
                        self._sleep(delay)
                except Exception:  # noqa: BLE001 - transport is fail-open
                    return self._retry_exhausted()
        except Exception:  # noqa: BLE001 - callback cannot affect app code
            return self._retry_exhausted()

        return self._retry_exhausted()

    def request_stop(self) -> None:
        self._stop_event.set()

    def set_drain_deadline(self, deadline: float) -> None:
        """Prevent new HTTP attempts past the shared emitter drain deadline."""
        with self._deadline_lock:
            self._drain_deadline = (
                deadline
                if self._drain_deadline is None
                else min(self._drain_deadline, deadline)
            )

    @property
    def stop_event(self) -> threading.Event:
        return self._stop_event

    def stats(self) -> dict[str, int]:
        with self._stats_lock:
            return dict(self._stats)

    @staticmethod
    def _is_terminal_status(status: int) -> bool:
        if status in _RETRYABLE_STATUSES or 500 <= status < 600:
            return False
        return 300 <= status < 500

    def _retry_exhausted(self) -> _FlushOutcome:
        self._increment("retry_exhausted_drops")
        return _FlushOutcome.RETRY_EXHAUSTED

    def _request_timeout_for_attempt(self) -> Optional[float]:
        with self._deadline_lock:
            deadline = self._drain_deadline
        if deadline is None:
            return self._request_timeout_sec
        remaining = deadline - self._monotonic()
        if remaining <= 0:
            return None
        return min(self._request_timeout_sec, remaining)

    def _bounded_backoff_delay(self, attempt: int) -> Optional[float]:
        delay = self._initial_backoff_sec * (2**attempt)
        with self._deadline_lock:
            deadline = self._drain_deadline
        if deadline is None:
            return delay
        remaining = deadline - self._monotonic()
        if remaining <= 0:
            return None
        return min(delay, remaining)

    def _increment(self, name: str) -> None:
        with self._stats_lock:
            self._stats[name] += 1
