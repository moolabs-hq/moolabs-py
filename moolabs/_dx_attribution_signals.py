"""Fail-open, buffered attribution demand-signal emitter.

This module owns signal windowing and identity only. HTTP and retry policy are
intentionally delegated to the injected flush callback.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
from datetime import date, datetime, time as datetime_time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from enum import Enum
import json
import math
import socket
import threading
import time
from typing import Any, Callable, Optional
import uuid

from ._dx_attribution_delta import (
    _AccumulatedDelta,
    _DeltaAccumulator,
    _OVERFLOW_KEY,
    _RESERVED_CUSTOMER_FEATURE,
)


_BIGINT_MAX = 2**63 - 1
_MAX_DAILY_WEIGHT = Decimal("99999999999999.9999")

Logger = Callable[[str, dict[str, Any]], None]
UuidFactory = Callable[[], uuid.UUID]


class _FlushOutcome(str, Enum):
    DELIVERED = "delivered"
    TERMINAL_DROP = "terminal_drop"
    RETRY_EXHAUSTED = "retry_exhausted"
    ABANDONED = "abandoned"


@dataclass(frozen=True, slots=True)
class _FrozenSignalFlush:
    body: bytes
    flush_id: uuid.UUID
    flush_seq: int
    pod_instance_id: uuid.UUID
    service: str
    pod_id: str
    attempted_count: int
    dropped_count: int
    raw_delta_count: int


FlushCallback = Callable[[_FrozenSignalFlush], _FlushOutcome]


@dataclass(slots=True)
class _ActiveWindow:
    started_monotonic: float
    window_start: datetime
    start_fractional_offset: float
    attempted_count: int
    dropped_count: int
    deltas: _DeltaAccumulator
    measure_totals: dict[tuple[str, str], list[int]]


@dataclass(frozen=True, slots=True)
class _DetachedSignalWindow:
    window_start: datetime
    start_fractional_offset: float
    attempted_count: int
    dropped_count: int
    deltas: tuple[_AccumulatedDelta, ...]
    flush_id: uuid.UUID
    flush_seq: int
    elapsed: float

    @property
    def raw_delta_count(self) -> int:
        return sum(delta.observations for delta in self.deltas)


def _validated_identifier(name: str, value: Any, *, max_length: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a non-empty string")
    result = value.strip()
    if not result or len(result) > max_length:
        raise ValueError(
            f"{name} must contain 1..{max_length} non-whitespace characters"
        )
    return result


def _validated_integer(name: str, value: Any, *, minimum: int) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}, got {value!r}")
    return value


def _validated_time(
    name: str,
    value: Any,
    *,
    positive: bool,
    maximum: Optional[float] = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number, got {value!r}")
    result = float(value)
    valid_bound = result > 0 if positive else result >= 0
    if (
        not math.isfinite(result)
        or not valid_bound
        or (maximum is not None and result > maximum)
    ):
        raise ValueError(f"{name} has an invalid finite bound, got {value!r}")
    return result


def _validated_sample_rate(value: Any) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError(f"sample_rate must be a finite number, got {value!r}")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"sample_rate must be a finite number, got {value!r}") from exc
    if not result.is_finite() or not 0 < result <= 1:
        raise ValueError(f"sample_rate must be finite and in (0, 1], got {value!r}")
    if result.normalize().as_tuple().exponent < -5:
        raise ValueError(
            f"sample_rate must have at most five decimal places, got {value!r}"
        )
    return result


class _AttributionSignalEmitter:
    """Single-worker state machine for C1b attribution signal windows."""

    def __init__(
        self,
        *,
        service: str,
        sample_rate: float,
        flush_callback: FlushCallback,
        pod_id: Optional[str] = None,
        source: str = "http_request",
        logger: Optional[Logger] = None,
        queue_capacity: int = 1000,
        flush_size: int = 500,
        flush_interval_sec: float = 5.0,
        shutdown_timeout_sec: float = 60.0,
        monotonic: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        uuid_factory: UuidFactory = uuid.uuid4,
    ) -> None:
        self._service = _validated_identifier("service", service, max_length=128)
        self._pod_id = _validated_identifier(
            "pod_id",
            socket.gethostname() if pod_id is None else pod_id,
            max_length=128,
        )
        self._source = _validated_identifier("source", source, max_length=64)
        self._sample_rate_decimal = _validated_sample_rate(sample_rate)
        self._sample_rate = float(self._sample_rate_decimal)
        self._max_raw_measure = _MAX_DAILY_WEIGHT * self._sample_rate_decimal
        if not callable(flush_callback):
            raise ValueError("flush_callback must be callable")
        if logger is not None and not callable(logger):
            raise ValueError("logger must be callable")
        if not callable(monotonic):
            raise ValueError("monotonic must be callable")
        if not callable(wall_clock):
            raise ValueError("wall_clock must be callable")
        if not callable(uuid_factory):
            raise ValueError("uuid_factory must be callable")

        self._queue_capacity = _validated_integer(
            "queue_capacity", queue_capacity, minimum=1
        )
        if self._queue_capacity > 5_000:
            raise ValueError(f"queue_capacity must be <= 5000, got {queue_capacity!r}")
        self._flush_size = _validated_integer("flush_size", flush_size, minimum=1)
        if self._flush_size > self._queue_capacity:
            raise ValueError(
                "flush_size must be <= queue_capacity "
                f"({self._queue_capacity}), got {flush_size!r}"
            )
        self._flush_interval_sec = _validated_time(
            "flush_interval_sec",
            flush_interval_sec,
            positive=True,
            maximum=86_400,
        )
        self._shutdown_timeout_sec = _validated_time(
            "shutdown_timeout_sec", shutdown_timeout_sec, positive=False
        )
        self._flush_callback = flush_callback
        self._logger = logger or (lambda _event, _fields: None)
        self._monotonic = monotonic
        self._wall_clock = wall_clock
        self._uuid_factory = uuid_factory
        self._pod_instance_id = self._new_uuid("uuid_factory")

        self._condition = threading.Condition()
        self._active: Optional[_ActiveWindow] = None
        self._pending: deque[_DetachedSignalWindow] = deque()
        self._closing = False
        self._shutdown_deadline: Optional[float] = None
        self._drain_deadline: Optional[float] = None
        self._shutdown_accounted = False
        self._shutdown_unfinished_candidates = 0
        self._shutdown_contract_ok = True
        self._next_flush_seq = 1
        self._in_flight: Optional[_DetachedSignalWindow | _FrozenSignalFlush] = None
        self._worker_ident: Optional[int] = None
        self._stats = {
            "observed_attempts": 0,
            "windowed_attempts": 0,
            "valid_sampled_enqueued": 0,
            "invalid_sampled_drops": 0,
            "overflow_drops": 0,
            "closed_emits": 0,
            "internal_emit_failures": 0,
            "internal_clock_failures": 0,
            "flushes_frozen": 0,
            "delivered_flushes": 0,
            "terminal_dropped_flushes": 0,
            "retry_exhausted_flushes": 0,
            "internal_dropped_flushes": 0,
            "callback_failures": 0,
            "worker_failures": 0,
            "delivered_attempts": 0,
            "terminal_dropped_attempts": 0,
            "retry_exhausted_attempts": 0,
            "internal_dropped_attempts": 0,
            "worker_failure_attempts": 0,
            "abandoned_on_shutdown": 0,
            "unfinished_on_shutdown": 0,
            "delivered_raw_deltas": 0,
            "terminal_dropped_raw_deltas": 0,
            "retry_exhausted_raw_deltas": 0,
            "internal_dropped_raw_deltas": 0,
            "worker_failure_raw_deltas": 0,
            "abandoned_raw_deltas": 0,
        }

        self._worker = threading.Thread(
            target=self._worker_loop,
            name="moolabs-attribution-signals",
            daemon=True,
        )
        self._worker.start()

    def emit(
        self,
        *,
        sampled: bool,
        customer_external_key: Any = None,
        feature_key: Any = None,
        route: Any = None,
        count: Any = 1,
        duration_ms_sum: Any = 0,
        bytes_out_sum: Any = 0,
    ) -> bool:
        """Observe one request without invoking delivery code on its thread."""
        try:
            with self._condition:
                self._stats["observed_attempts"] += 1
                if self._closing:
                    self._stats["closed_emits"] += 1
                    accepted = False
                else:
                    now = self._safe_utc_now_locked()
                    now_monotonic = self._safe_scheduling_monotonic_locked(
                        emit_path=True
                    )
                    if (
                        self._active is not None
                        and self._active.window_start.date() != now.date()
                    ):
                        elapsed = max(
                            0.0,
                            now_monotonic - self._active.started_monotonic,
                        )
                        self._append_pending_locked(
                            self._detach_active_locked(elapsed=elapsed)
                        )
                    window = self._ensure_active_locked(
                        now=now,
                        now_monotonic=now_monotonic,
                    )
                    window.attempted_count += 1
                    self._stats["windowed_attempts"] += 1
                    delta = self._validated_delta(
                        sampled=sampled,
                        customer_external_key=customer_external_key,
                        feature_key=feature_key,
                        route=route,
                        count=count,
                        duration_ms_sum=duration_ms_sum,
                        bytes_out_sum=bytes_out_sum,
                    )
                    if sampled is not False and delta is None:
                        window.dropped_count += 1
                        self._stats["invalid_sampled_drops"] += 1
                        accepted = False
                    elif delta is not None:
                        resolved_key = window.deltas.resolve_key(*delta.key)
                        delta = replace(
                            delta,
                            customer_external_key=resolved_key[0],
                            feature_key=resolved_key[1],
                            route=resolved_key[2],
                        )
                        is_new_key = not window.deltas.contains_key(resolved_key)
                        oldest_queued = (
                            self._oldest_queued_delta_locked()
                            if is_new_key
                            and self._queued_delta_key_count_locked()
                            >= self._queue_capacity
                            else None
                        )
                        if not self._delta_fits_window_locked(
                            window,
                            delta,
                            oldest=(
                                oldest_queued[2]
                                if oldest_queued is not None
                                and oldest_queued[0] == "active"
                                else None
                            ),
                        ):
                            window.dropped_count += 1
                            self._stats["invalid_sampled_drops"] += 1
                            accepted = False
                        else:
                            accepted = True
                            if oldest_queued is not None:
                                self._drop_oldest_queued_delta_locked(oldest_queued)
                            window.deltas.register_resolved(delta)
                            self._update_measure_totals_locked(
                                window,
                                delta,
                                multiplier=1,
                            )
                            self._stats["valid_sampled_enqueued"] += 1
                    else:
                        accepted = True
                    self._condition.notify()
        except Exception:  # noqa: BLE001 - request-facing API is fail-open
            self._record_internal_emit_failure()
            accepted = False

        return accepted

    def stats(self) -> dict[str, int]:
        with self._condition:
            snapshot = dict(self._stats)
            snapshot["queue_size"] = (
                self._active.deltas.observation_count if self._active is not None else 0
            ) + sum(window.raw_delta_count for window in self._pending)
            snapshot["queued_delta_keys"] = self._queued_delta_key_count_locked()
            snapshot["active_attempted_count"] = (
                self._active.attempted_count if self._active is not None else 0
            )
            snapshot["active_dropped_count"] = (
                self._active.dropped_count if self._active is not None else 0
            )
            snapshot["pending_flushes"] = len(self._pending)
            snapshot["pending_attempted_count"] = sum(
                window.attempted_count for window in self._pending
            )
            snapshot["pending_raw_delta_count"] = sum(
                window.raw_delta_count for window in self._pending
            )
            snapshot["in_flight"] = int(self._in_flight is not None)
            snapshot["in_flight_attempted_count"] = (
                self._in_flight.attempted_count if self._in_flight is not None else 0
            )
            snapshot["in_flight_raw_delta_count"] = (
                self._in_flight.raw_delta_count if self._in_flight is not None else 0
            )
            return snapshot

    def close(self) -> None:
        """Stop accepting requests and ask the sole worker for a final flush."""
        try:
            with self._condition:
                self._closing = True
                if self._shutdown_deadline is None:
                    self._shutdown_deadline = time.monotonic() + self._shutdown_timeout_sec
                    acknowledgement_window = min(
                        2.0, self._shutdown_timeout_sec / 2.0
                    )
                    self._drain_deadline = (
                        self._shutdown_deadline - acknowledgement_window
                    )
                deadline = self._shutdown_deadline
                drain_deadline = self._drain_deadline
                self._condition.notify_all()
            set_drain_deadline = getattr(self._flush_callback, "set_drain_deadline", None)
            if callable(set_drain_deadline) and drain_deadline is not None:
                set_drain_deadline(drain_deadline)
            if threading.current_thread() is self._worker:
                return
            remaining = max(0.0, drain_deadline - time.monotonic())
            if self._worker.is_alive() and remaining > 0:
                self._worker.join(timeout=remaining)
            if self._worker.is_alive():
                request_stop = getattr(self._flush_callback, "request_stop", None)
                if callable(request_stop):
                    request_stop()
                remaining = max(0.0, deadline - time.monotonic())
                if remaining > 0:
                    self._worker.join(timeout=remaining)
            with self._condition:
                if self._worker.is_alive():
                    self._shutdown_contract_ok = False
                    self._account_shutdown_deadline_locked(include_in_flight=True)
        except Exception:  # noqa: BLE001 - lifecycle is fail-open
            return

    @property
    def pod_instance_id(self) -> uuid.UUID:
        return self._pod_instance_id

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


    def _ensure_active_locked(
        self,
        *,
        now: datetime,
        now_monotonic: float,
    ) -> _ActiveWindow:
        if self._active is None:
            window_start = now.replace(microsecond=0)
            self._active = _ActiveWindow(
                started_monotonic=now_monotonic,
                window_start=window_start,
                start_fractional_offset=(now - window_start).total_seconds(),
                attempted_count=0,
                dropped_count=0,
                deltas=_DeltaAccumulator(),
                measure_totals={},
            )
        return self._active

    def _delta_fits_window_locked(
        self,
        window: _ActiveWindow,
        delta: _AccumulatedDelta,
        *,
        oldest: Optional[_AccumulatedDelta],
    ) -> bool:
        key = (delta.customer_external_key, delta.feature_key)
        projected = list(window.measure_totals.get(key, (0, 0, 0)))
        if (
            oldest is not None
            and (oldest.customer_external_key, oldest.feature_key) == key
        ):
            projected[0] -= oldest.count
            projected[1] -= oldest.duration_ms_sum
            projected[2] -= oldest.bytes_out_sum
        projected[0] += delta.count
        projected[1] += delta.duration_ms_sum
        projected[2] += delta.bytes_out_sum
        return all(Decimal(value) <= self._max_raw_measure for value in projected)

    def _queued_delta_key_count_locked(self) -> int:
        return (len(self._active.deltas) if self._active is not None else 0) + sum(
            len(window.deltas) for window in self._pending
        )

    def _oldest_queued_delta_locked(
        self,
    ) -> Optional[tuple[str, int, _AccumulatedDelta]]:
        for index, window in enumerate(self._pending):
            if window.deltas:
                return ("pending", index, window.deltas[0])
        if self._active is not None:
            oldest = self._active.deltas.oldest()
            if oldest is not None:
                return ("active", -1, oldest)
        return None

    def _drop_oldest_queued_delta_locked(
        self,
        oldest: tuple[str, int, _AccumulatedDelta],
    ) -> None:
        owner, index, delta = oldest
        if owner == "pending":
            window = self._pending[index]
            self._pending[index] = replace(
                window,
                dropped_count=window.dropped_count + delta.observations,
                deltas=window.deltas[1:],
            )
        else:
            if self._active is None or self._active.deltas.oldest() is not delta:
                raise RuntimeError("active signal queue ownership changed")
            self._active.deltas.pop_oldest()
            self._update_measure_totals_locked(
                self._active,
                delta,
                multiplier=-1,
            )
            self._active.dropped_count += delta.observations
        self._stats["overflow_drops"] += delta.observations

    @staticmethod
    def _update_measure_totals_locked(
        window: _ActiveWindow,
        delta: _AccumulatedDelta,
        *,
        multiplier: int,
    ) -> None:
        key = (delta.customer_external_key, delta.feature_key)
        totals = window.measure_totals.setdefault(key, [0, 0, 0])
        totals[0] += multiplier * delta.count
        totals[1] += multiplier * delta.duration_ms_sum
        totals[2] += multiplier * delta.bytes_out_sum
        if totals == [0, 0, 0]:
            del window.measure_totals[key]

    @staticmethod
    def _validated_delta(
        *,
        sampled: Any,
        customer_external_key: Any,
        feature_key: Any,
        route: Any,
        count: Any,
        duration_ms_sum: Any,
        bytes_out_sum: Any,
    ) -> Optional[_AccumulatedDelta]:
        if sampled is False:
            return None
        if sampled is not True:
            return None
        try:
            customer = _validated_identifier(
                "customer_external_key",
                customer_external_key,
                max_length=256,
            )
            feature = _validated_identifier("feature_key", feature_key, max_length=256)
            normalized_route = _validated_identifier("route", route, max_length=512)
            valid_count = _validated_integer("count", count, minimum=0)
            valid_duration = _validated_integer(
                "duration_ms_sum", duration_ms_sum, minimum=0
            )
            valid_bytes = _validated_integer("bytes_out_sum", bytes_out_sum, minimum=0)
            if (customer, feature) == _RESERVED_CUSTOMER_FEATURE:
                return None
        except (TypeError, ValueError):
            return None
        return _AccumulatedDelta(
            customer_external_key=customer,
            feature_key=feature,
            route=normalized_route,
            count=valid_count,
            duration_ms_sum=valid_duration,
            bytes_out_sum=valid_bytes,
            observations=1,
        )

    def _worker_loop(self) -> None:
        self._worker_ident = threading.get_ident()
        try:
            while True:
                detached = self._next_window()
                if detached is None:
                    return
                frozen = self._freeze_window(detached)
                with self._condition:
                    if self._in_flight is not detached:
                        raise RuntimeError("detached signal window lost ownership")
                    self._in_flight = frozen
                    self._stats["flushes_frozen"] += 1
                self._invoke_callback(frozen)
        except Exception as exc:  # noqa: BLE001 - worker cannot affect app code
            self._record_worker_failure()
            self._safe_log(
                "moolabs.attribution.signal.worker_failure",
                {"error_type": type(exc).__name__},
            )

    def _next_window(
        self,
    ) -> Optional[_DetachedSignalWindow]:
        with self._condition:
            while True:
                if (
                    self._drain_deadline is not None
                    and time.monotonic() >= self._drain_deadline
                ):
                    self._account_shutdown_deadline_locked()
                    return None
                if self._pending:
                    detached = self._pending.popleft()
                    self._in_flight = detached
                    return detached
                if self._closing and self._active is None:
                    return None
                if self._active is None:
                    self._condition.wait()
                    continue

                elapsed = max(
                    0.0,
                    self._safe_scheduling_monotonic_locked(emit_path=False)
                    - self._active.started_monotonic,
                )
                midnight_elapsed = max(
                    0.0,
                    self._seconds_until_next_midnight(self._active.window_start)
                    - self._active.start_fractional_offset,
                )
                deadline_elapsed = min(
                    self._flush_interval_sec,
                    midnight_elapsed,
                )
                waiting_for_midnight = midnight_elapsed <= self._flush_interval_sec
                ready = (
                    self._closing
                    or len(self._active.deltas) >= self._flush_size
                    or elapsed >= deadline_elapsed
                )
                if ready:
                    break
                notified = self._condition.wait(
                    timeout=max(0.0, deadline_elapsed - elapsed)
                )
                if not notified and waiting_for_midnight:
                    elapsed = midnight_elapsed
                    break

            detached = self._detach_active_locked(elapsed=elapsed)
            self._in_flight = detached
            return detached

    def _detach_active_locked(self, *, elapsed: float) -> _DetachedSignalWindow:
        if self._active is None:
            raise RuntimeError("cannot detach an empty signal window")
        if self._next_flush_seq > _BIGINT_MAX:
            raise OverflowError("flush_seq exhausted BIGINT range")
        flush_seq = self._next_flush_seq
        self._next_flush_seq += 1
        flush_id = uuid.uuid5(self._pod_instance_id, f"flush:{flush_seq}")
        window = self._active
        detached = _DetachedSignalWindow(
            window_start=window.window_start,
            start_fractional_offset=window.start_fractional_offset,
            attempted_count=window.attempted_count,
            dropped_count=window.dropped_count,
            deltas=window.deltas.snapshot(),
            flush_id=flush_id,
            flush_seq=flush_seq,
            elapsed=elapsed,
        )
        self._active = None
        self._condition.notify_all()
        return detached

    def _append_pending_locked(self, window: _DetachedSignalWindow) -> None:
        self._pending.append(window)
        if len(self._pending) <= self._queue_capacity:
            return
        dropped = self._pending.popleft()
        self._stats["internal_dropped_flushes"] += 1
        self._stats["internal_dropped_attempts"] += dropped.attempted_count
        self._stats["internal_dropped_raw_deltas"] += dropped.raw_delta_count

    def _freeze_window(
        self,
        window: _DetachedSignalWindow,
    ) -> _FrozenSignalFlush:
        deltas = [
            {
                "customer_external_key": delta.customer_external_key,
                "feature_key": delta.feature_key,
                "route": delta.route,
                "count": delta.count,
                "duration_ms_sum": delta.duration_ms_sum,
                "bytes_out_sum": delta.bytes_out_sum,
            }
            for delta in sorted(
                window.deltas,
                key=lambda item: (item.key == _OVERFLOW_KEY, item.key),
            )
        ]
        seconds_until_midnight = self._seconds_until_next_midnight(window.window_start)
        window_seconds = min(
            seconds_until_midnight,
            86_400,
            max(
                1,
                math.ceil(window.start_fractional_offset + window.elapsed),
            ),
        )
        payload = {
            "source": self._source,
            "service": self._service,
            "pod_id": self._pod_id,
            "pod_instance_id": str(self._pod_instance_id),
            "flush_seq": window.flush_seq,
            "flush_id": str(window.flush_id),
            "window_start": window.window_start.isoformat().replace("+00:00", "Z"),
            "window_seconds": window_seconds,
            "sample_rate": self._sample_rate,
            "attempted_count": window.attempted_count,
            "dropped_count": window.dropped_count,
            "deltas": deltas,
        }
        body = json.dumps(
            payload,
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        return _FrozenSignalFlush(
            body=body,
            flush_id=window.flush_id,
            flush_seq=window.flush_seq,
            pod_instance_id=self._pod_instance_id,
            service=self._service,
            pod_id=self._pod_id,
            attempted_count=window.attempted_count,
            dropped_count=window.dropped_count,
            raw_delta_count=window.raw_delta_count,
        )

    def _invoke_callback(self, frozen: _FrozenSignalFlush) -> None:
        callback_failed = False
        try:
            outcome = self._flush_callback(frozen)
            if not isinstance(outcome, _FlushOutcome):
                callback_failed = True
                outcome = _FlushOutcome.RETRY_EXHAUSTED
        except Exception:  # noqa: BLE001 - callback is an isolation boundary
            callback_failed = True
            outcome = _FlushOutcome.RETRY_EXHAUSTED

        with self._condition:
            if self._in_flight is not frozen:
                raise RuntimeError("signal flush ownership was orphaned")
            if callback_failed:
                self._stats["callback_failures"] += 1
            if outcome is _FlushOutcome.DELIVERED:
                prefix = "delivered"
            elif outcome is _FlushOutcome.TERMINAL_DROP:
                prefix = "terminal_dropped"
            elif outcome is _FlushOutcome.ABANDONED:
                self._stats["abandoned_on_shutdown"] += frozen.attempted_count
                self._stats["abandoned_raw_deltas"] += frozen.raw_delta_count
                self._in_flight = None
                self._condition.notify_all()
                return
            else:
                prefix = "retry_exhausted"
            self._stats[f"{prefix}_flushes"] += 1
            self._stats[f"{prefix}_attempts"] += frozen.attempted_count
            self._stats[f"{prefix}_raw_deltas"] += frozen.raw_delta_count
            self._in_flight = None
            self._condition.notify_all()

        if callback_failed:
            self._safe_log(
                "moolabs.attribution.signal.callback_failure",
                {"flush_seq": frozen.flush_seq},
            )
        elif outcome is _FlushOutcome.TERMINAL_DROP:
            self._safe_log(
                "moolabs.attribution.signal.terminal_drop",
                {"flush_seq": frozen.flush_seq},
            )
        elif outcome is _FlushOutcome.RETRY_EXHAUSTED:
            self._safe_log(
                "moolabs.attribution.signal.retry_exhausted",
                {"flush_seq": frozen.flush_seq},
            )

    def _account_shutdown_deadline_locked(self, *, include_in_flight: bool = False) -> None:
        if self._shutdown_accounted:
            if include_in_flight:
                self._stats["unfinished_on_shutdown"] = max(
                    self._stats["unfinished_on_shutdown"],
                    self._shutdown_unfinished_candidates
                    + (
                        self._in_flight.attempted_count
                        if self._in_flight is not None
                        else 0
                    ),
                )
            return
        active_attempts = (
            self._active.attempted_count if self._active is not None else 0
        )
        active_raw = (
            self._active.deltas.observation_count if self._active is not None else 0
        )
        pending_attempts = sum(window.attempted_count for window in self._pending)
        pending_raw = sum(window.raw_delta_count for window in self._pending)
        self._stats["abandoned_on_shutdown"] += active_attempts + pending_attempts
        self._stats["abandoned_raw_deltas"] += active_raw + pending_raw
        self._shutdown_unfinished_candidates = active_attempts + pending_attempts
        if include_in_flight:
            self._stats["unfinished_on_shutdown"] = max(
                self._stats["unfinished_on_shutdown"],
                self._shutdown_unfinished_candidates
                + (
                    self._in_flight.attempted_count
                    if self._in_flight is not None
                    else 0
                ),
            )
        self._active = None
        self._pending.clear()
        self._shutdown_accounted = True
        self._condition.notify_all()

    def _record_internal_emit_failure(self) -> None:
        try:
            with self._condition:
                self._stats["internal_emit_failures"] += 1
        except Exception:  # noqa: BLE001
            return

    def _record_worker_failure(self) -> None:
        with self._condition:
            active_attempts = (
                self._active.attempted_count if self._active is not None else 0
            )
            active_raw = (
                self._active.deltas.observation_count if self._active is not None else 0
            )
            pending_attempts = sum(window.attempted_count for window in self._pending)
            pending_raw = sum(window.raw_delta_count for window in self._pending)
            in_flight_attempts = (
                self._in_flight.attempted_count if self._in_flight is not None else 0
            )
            in_flight_raw = (
                self._in_flight.raw_delta_count if self._in_flight is not None else 0
            )
            self._stats["worker_failures"] += 1
            self._stats["worker_failure_attempts"] += (
                active_attempts + pending_attempts + in_flight_attempts
            )
            self._stats["worker_failure_raw_deltas"] += (
                active_raw + pending_raw + in_flight_raw
            )
            self._active = None
            self._pending.clear()
            self._in_flight = None
            self._closing = True
            self._condition.notify_all()

    def _new_uuid(self, name: str) -> uuid.UUID:
        try:
            value = self._uuid_factory()
        except Exception as exc:
            raise ValueError(f"{name} must return UUID values") from exc
        if not isinstance(value, uuid.UUID):
            raise ValueError(f"{name} must return UUID values")
        return value

    def _utc_now(self) -> datetime:
        value = self._wall_clock()
        if not isinstance(value, datetime) or value.tzinfo is None:
            raise ValueError("wall_clock must return a timezone-aware datetime")
        result = value.astimezone(timezone.utc)
        if result.date() == date.max:
            raise ValueError("wall_clock must return a date before datetime.max")
        return result

    def _safe_utc_now_locked(self) -> datetime:
        try:
            return self._utc_now()
        except Exception:  # noqa: BLE001 - standard-library fallback is fail-open
            self._stats["internal_emit_failures"] += 1
            return datetime.now(timezone.utc)

    def _safe_scheduling_monotonic_locked(self, *, emit_path: bool) -> float:
        try:
            value = self._monotonic()
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
            ):
                raise ValueError("scheduling clock must return a finite number")
            return float(value)
        except Exception:  # noqa: BLE001 - standard-library fallback is fail-open
            key = "internal_emit_failures" if emit_path else "internal_clock_failures"
            self._stats[key] += 1
            return time.monotonic()

    @staticmethod
    def _seconds_until_next_midnight(window_start: datetime) -> int:
        next_midnight = datetime.combine(
            window_start.date() + timedelta(days=1),
            datetime_time.min,
            tzinfo=timezone.utc,
        )
        return int((next_midnight - window_start).total_seconds())

    def _safe_log(self, event: str, fields: dict[str, Any]) -> None:
        try:
            self._logger(event, fields)
        except Exception:  # noqa: BLE001 - diagnostics cannot break the SDK
            return
