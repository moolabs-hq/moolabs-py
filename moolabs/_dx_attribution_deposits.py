"""Fail-open background transport for attribution context deposits.

This module is deliberately independent of generated SDK models. Request
threads only enqueue deposits; one private worker owns batching, HTTP, retry,
and shutdown flushing.
"""

from __future__ import annotations

from collections import OrderedDict, deque
from datetime import datetime, timezone
import json
import math
import threading
import time
from typing import Any, Callable, Optional
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener
import uuid

from ._dx_urls import derive_host


# uuid5(uuid.NAMESPACE_DNS, "moolabs.com"), pinned as a literal so every
# runtime and future language implementation uses the same namespace.
NAMESPACE_MOOLABS = uuid.UUID("20b4645b-a93d-562b-8842-1a7b07c1940e")

_EVENT_TYPE = "moolabs.attribution.context_deposit"
_SINGLE_CONTENT_TYPE = "application/cloudevents+json"
_BATCH_CONTENT_TYPE = "application/cloudevents-batch+json"
_RETRYABLE_STATUSES = frozenset({408, 425, 429})

Logger = Callable[[str, dict[str, Any]], None]
HttpPost = Callable[[str, dict[str, str], bytes, float], int]


def _validated_integer(name: str, value: int, *, minimum: int) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}, got {value!r}")
    return value


def _validated_time(name: str, value: float, *, positive: bool) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number, got {value!r}")
    result = float(value)
    valid_bound = result > 0 if positive else result >= 0
    if not math.isfinite(result) or not valid_bound:
        bound = "positive" if positive else "non-negative"
        raise ValueError(f"{name} must be finite and {bound}, got {value!r}")
    return result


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


class _AttributionDepositTransport:
    """Single-worker, bounded context-deposit transport.

    ``emit`` is intentionally boolean and fail-open: ``True`` means the
    deposit was accepted into the local queue, while ``False`` means invalid,
    duplicate, or closed. Delivery outcomes remain observable via ``stats``.
    """

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        service: str,
        logger: Optional[Logger] = None,
        queue_capacity: int = 1000,
        seen_capacity: int = 10_000,
        batch_size: int = 100,
        flush_interval_sec: float = 1.0,
        max_retries: int = 3,
        initial_backoff_sec: float = 0.1,
        request_timeout_sec: float = 10.0,
        shutdown_timeout_sec: float = 60.0,
        http_post: Optional[HttpPost] = None,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        if not isinstance(api_key, str) or not api_key:
            raise ValueError("api_key must be a non-empty string")
        if not isinstance(service, str) or not service.strip():
            raise ValueError("service must be a non-empty string")
        queue_capacity = _validated_integer("queue_capacity", queue_capacity, minimum=1)
        seen_capacity = _validated_integer("seen_capacity", seen_capacity, minimum=1)
        batch_size = _validated_integer("batch_size", batch_size, minimum=1)
        max_retries = _validated_integer("max_retries", max_retries, minimum=0)
        flush_interval_sec = _validated_time(
            "flush_interval_sec", flush_interval_sec, positive=False
        )
        initial_backoff_sec = _validated_time(
            "initial_backoff_sec", initial_backoff_sec, positive=False
        )
        request_timeout_sec = _validated_time(
            "request_timeout_sec", request_timeout_sec, positive=True
        )
        shutdown_timeout_sec = _validated_time(
            "shutdown_timeout_sec", shutdown_timeout_sec, positive=False
        )

        self._api_key = api_key
        self._service = service
        self._url = f"{derive_host('meter', base_url)}/api/v1/events"
        self._logger = logger or (lambda _event, _fields: None)
        self._queue_capacity = queue_capacity
        self._seen_capacity = seen_capacity
        self._batch_size = batch_size
        self._flush_interval_sec = flush_interval_sec
        self._max_retries = max_retries
        self._initial_backoff_sec = initial_backoff_sec
        self._request_timeout_sec = request_timeout_sec
        self._shutdown_timeout_sec = shutdown_timeout_sec
        self._http_post = http_post or _default_http_post
        self._sleep = sleep
        self._monotonic = monotonic
        self._wall_clock = wall_clock

        self._queue: deque[dict[str, Any]] = deque()
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._condition = threading.Condition()
        self._close_lock = threading.Lock()
        self._closing = False
        self._shutdown_deadline: Optional[float] = None
        self._drain_deadline: Optional[float] = None
        self._shutdown_accounted = False
        self._shutdown_unfinished_candidates = 0
        self._shutdown_contract_ok = True
        self._stop_event = threading.Event()
        self._cancellation_acknowledged = False
        self._first_queued_at: Optional[float] = None
        self._in_flight = 0
        self._worker_ident: Optional[int] = None
        self._stats = {
            "emit_attempts": 0,
            "enqueued": 0,
            "delivered": 0,
            "overflow_drops": 0,
            "duplicate_suppressed": 0,
            "retries": 0,
            "retry_exhausted_drops": 0,
            "terminal_drops": 0,
            "abandoned_on_shutdown": 0,
            "unfinished_on_shutdown": 0,
            "worker_failures": 0,
            "worker_failure_drops": 0,
            "invalid_emits": 0,
            "closed_emits": 0,
            "http_attempts": 0,
            "network_errors": 0,
        }

        self._worker = threading.Thread(
            target=self._worker_loop,
            name="moolabs-attribution-deposits",
            daemon=True,
        )
        self._worker.start()

    def emit(
        self,
        *,
        thread_id: str,
        customer_external_key: str,
        feature_key: str,
    ) -> bool:
        """Enqueue one deposit without performing HTTP on the caller thread."""
        self._increment("emit_attempts")
        if not all(
            isinstance(value, str) and bool(value.strip())
            for value in (thread_id, customer_external_key, feature_key)
        ):
            self._increment("invalid_emits")
            self._safe_log("moolabs.attribution.deposit.invalid_emit", {})
            return False

        try:
            with self._condition:
                if self._closing:
                    self._stats["closed_emits"] += 1
                    closed = True
                    duplicate = False
                    dropped = 0
                elif thread_id in self._seen:
                    self._seen.move_to_end(thread_id)
                    self._stats["duplicate_suppressed"] += 1
                    closed = False
                    duplicate = True
                    dropped = 0
                else:
                    closed = False
                    duplicate = False
                    event = self._build_event(
                        thread_id=thread_id,
                        customer_external_key=customer_external_key,
                        feature_key=feature_key,
                    )
                    dropped = 0
                    if len(self._queue) >= self._queue_capacity:
                        self._queue.popleft()
                        self._stats["overflow_drops"] += 1
                        dropped = 1
                    was_empty = not self._queue
                    self._queue.append(event)
                    if was_empty or self._first_queued_at is None:
                        self._first_queued_at = self._monotonic()
                    self._stats["enqueued"] += 1

                    # Seen is updated only after append succeeds.
                    self._seen[thread_id] = None
                    if len(self._seen) > self._seen_capacity:
                        self._seen.popitem(last=False)
                    self._condition.notify()

            if closed:
                self._safe_log("moolabs.attribution.deposit.closed_emit", {})
                return False
            if duplicate:
                return False
            if dropped:
                self._safe_log(
                    "moolabs.attribution.deposit.drop_oldest",
                    {"count": dropped, "queue_capacity": self._queue_capacity},
                )
            return True
        except Exception:  # noqa: BLE001 - request-facing API is fail-open
            self._increment("invalid_emits")
            self._safe_log("moolabs.attribution.deposit.invalid_emit", {})
            return False

    def stats(self) -> dict[str, int]:
        with self._condition:
            snapshot = dict(self._stats)
            snapshot["queue_size"] = len(self._queue)
            snapshot["in_flight"] = self._in_flight
            return snapshot

    def close(self) -> None:
        """Stop accepting events and let the sole worker flush the queue."""
        try:
            if threading.current_thread() is self._worker:
                with self._condition:
                    self._begin_close_locked()
                return

            with self._close_lock:
                with self._condition:
                    deadline = self._begin_close_locked()
                    drain_deadline = self._drain_deadline or deadline
                    remaining = max(0.0, drain_deadline - self._monotonic())
                if self._worker.is_alive() and remaining > 0:
                    self._worker.join(timeout=remaining)
                if self._worker.is_alive():
                    self._stop_event.set()
                    remaining = max(0.0, deadline - self._monotonic())
                    if remaining > 0:
                        self._worker.join(timeout=remaining)
                with self._condition:
                    if self._monotonic() >= deadline:
                        self._account_shutdown_deadline_locked(include_in_flight=True)
                    if self._worker.is_alive() or self._in_flight:
                        self._shutdown_contract_ok = False
        except Exception:  # noqa: BLE001 - lifecycle is fail-open
            return

    def _begin_close_locked(self) -> float:
        self._closing = True
        if self._shutdown_deadline is None:
            self._shutdown_deadline = self._monotonic() + self._shutdown_timeout_sec
            acknowledgement_window = min(2.0, self._shutdown_timeout_sec / 2.0)
            self._drain_deadline = self._shutdown_deadline - acknowledgement_window
        self._condition.notify_all()
        return self._shutdown_deadline

    def _account_shutdown_deadline_locked(self, *, include_in_flight: bool = False) -> None:
        if self._shutdown_accounted:
            if include_in_flight:
                self._stats["unfinished_on_shutdown"] = max(
                    self._stats["unfinished_on_shutdown"],
                    self._shutdown_unfinished_candidates + self._in_flight,
                )
            return
        queued = len(self._queue)
        self._queue.clear()
        self._first_queued_at = None
        self._stats["abandoned_on_shutdown"] += queued
        self._shutdown_unfinished_candidates = queued
        if include_in_flight:
            self._stats["unfinished_on_shutdown"] = max(
                self._stats["unfinished_on_shutdown"], queued + self._in_flight
            )
        self._shutdown_accounted = True
        self._condition.notify_all()

    @property
    def worker_ident(self) -> Optional[int]:
        return self._worker_ident

    @property
    def worker_alive(self) -> bool:
        return self._worker.is_alive()

    @property
    def shutdown_contract_ok(self) -> bool:
        with self._condition:
            return self._shutdown_contract_ok

    @property
    def stop_event(self) -> threading.Event:
        return self._stop_event

    def acknowledge_stop(self) -> None:
        with self._condition:
            self._cancellation_acknowledged = True


    def _build_event(
        self,
        *,
        thread_id: str,
        customer_external_key: str,
        feature_key: str,
    ) -> dict[str, Any]:
        timestamp = self._wall_clock().astimezone(timezone.utc)
        return {
            "id": str(uuid.uuid5(NAMESPACE_MOOLABS, f"deposit:{thread_id}")),
            "source": f"//moolabs/attribution/{self._service}",
            "specversion": "1.0",
            "type": _EVENT_TYPE,
            "subject": customer_external_key,
            "time": timestamp.isoformat().replace("+00:00", "Z"),
            "data": {
                "request_id": thread_id,
                "customer_external_key": customer_external_key,
                "feature_key": feature_key,
                "service": self._service,
                "value": 0,
            },
        }

    def _worker_loop(self) -> None:
        self._worker_ident = threading.get_ident()
        try:
            while True:
                batch = self._next_batch()
                if batch is None:
                    return
                self._deliver_batch(batch)
        except Exception as exc:  # noqa: BLE001 - worker must not affect app code
            self._record_worker_failure()
            self._safe_log(
                "moolabs.attribution.deposit.worker_failure",
                {"error_type": type(exc).__name__},
            )

    def _record_worker_failure(self) -> None:
        with self._condition:
            owned = self._in_flight + len(self._queue)
            self._stats["worker_failures"] += 1
            self._stats["worker_failure_drops"] += owned
            self._queue.clear()
            self._in_flight = 0
            self._first_queued_at = None
            self._closing = True
            self._condition.notify_all()

    def _next_batch(self) -> Optional[list[dict[str, Any]]]:
        with self._condition:
            while True:
                if (
                    self._drain_deadline is not None
                    and self._monotonic() >= self._drain_deadline
                ):
                    self._account_shutdown_deadline_locked()
                    return None
                if self._closing and not self._queue:
                    return None
                if not self._queue:
                    self._condition.wait()
                    continue

                queued_at = self._first_queued_at or self._monotonic()
                elapsed = self._monotonic() - queued_at
                ready = (
                    self._closing
                    or len(self._queue) >= self._batch_size
                    or elapsed >= self._flush_interval_sec
                )
                if ready:
                    break
                self._condition.wait(timeout=self._flush_interval_sec - elapsed)

            count = min(len(self._queue), self._batch_size)
            batch = [self._queue.popleft() for _ in range(count)]
            self._in_flight += len(batch)
            self._first_queued_at = self._monotonic() if self._queue else None
            return batch

    def _deliver_batch(self, batch: list[dict[str, Any]]) -> None:
        is_single = len(batch) == 1
        payload: Any = batch[0] if is_single else batch
        content_type = _SINGLE_CONTENT_TYPE if is_single else _BATCH_CONTENT_TYPE
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": content_type,
        }

        for attempt in range(self._max_retries + 1):
            if self._cancellation_is_acknowledged():
                self._finalize_batch("abandoned_on_shutdown", len(batch))
                return
            request_timeout = self._request_timeout_for_attempt(batch)
            if request_timeout is None:
                return
            status: Optional[int] = None
            network_error = False
            try:
                self._increment("http_attempts")
                status = self._http_post(
                    self._url,
                    headers,
                    body,
                    request_timeout,
                )
            except Exception:  # noqa: BLE001 - network errors are retryable
                network_error = True
                self._increment("network_errors")

            if status == 204:
                self._finalize_batch("delivered", len(batch))
                return
            if self._cancellation_is_acknowledged():
                self._finalize_batch("abandoned_on_shutdown", len(batch))
                return

            retryable = (
                network_error
                or status in _RETRYABLE_STATUSES
                or (status is not None and 500 <= status <= 599)
            )
            if retryable and attempt < self._max_retries:
                delay = self._bounded_backoff_delay(attempt)
                if delay is None:
                    self._abandon_in_flight_for_shutdown(batch)
                    return
                self._increment("retries")
                if self._sleep is time.sleep:
                    if self._stop_event.wait(delay):
                        # A retry wait is SDK-owned: no HTTP request is in
                        # flight, so stop settles the owned batch directly.
                        self._finalize_batch("abandoned_on_shutdown", len(batch))
                        return
                else:
                    self._sleep(delay)
                continue

            if retryable:
                self._finalize_batch("retry_exhausted_drops", len(batch))
                self._safe_log(
                    "moolabs.attribution.deposit.retry_exhausted",
                    {"count": len(batch)},
                )
            else:
                self._finalize_batch("terminal_drops", len(batch))
                self._safe_log(
                    "moolabs.attribution.deposit.terminal_drop",
                    {"count": len(batch), "status": status},
                )
            return

    def _request_timeout_for_attempt(
        self, batch: list[dict[str, Any]]
    ) -> Optional[float]:
        with self._condition:
            if self._drain_deadline is None:
                return self._request_timeout_sec
            remaining = self._drain_deadline - self._monotonic()
            if remaining > 0:
                return min(self._request_timeout_sec, remaining)
            self._account_shutdown_deadline_locked()
        return None

    def _bounded_backoff_delay(self, attempt: int) -> Optional[float]:
        delay = self._initial_backoff_sec * (2**attempt)
        with self._condition:
            if self._drain_deadline is None:
                return delay
            remaining = self._drain_deadline - self._monotonic()
            if remaining <= 0:
                return None
            return min(delay, remaining)

    def _cancellation_is_acknowledged(self) -> bool:
        with self._condition:
            return self._stop_event.is_set() and self._cancellation_acknowledged

    def _abandon_in_flight_for_shutdown(self, batch: list[dict[str, Any]]) -> None:
        with self._condition:
            self._account_shutdown_deadline_locked()
        # This path is reached between attempts, never during an HTTP call.
        self._finalize_batch("abandoned_on_shutdown", len(batch))

    def _finalize_batch(self, outcome: str, count: int) -> None:
        with self._condition:
            if count <= 0 or count > self._in_flight:
                raise RuntimeError(
                    f"invalid batch finalization count {count}; "
                    f"in_flight={self._in_flight}"
                )
            self._stats[outcome] += count
            self._in_flight -= count
            self._condition.notify_all()

    def _increment(self, key: str, count: int = 1) -> None:
        with self._condition:
            self._stats[key] += count

    def _safe_log(self, event: str, fields: dict[str, Any]) -> None:
        try:
            self._logger(event, fields)
        except Exception:  # noqa: BLE001 - diagnostics cannot break the SDK
            return
