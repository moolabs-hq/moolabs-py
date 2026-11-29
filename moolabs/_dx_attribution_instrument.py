"""Fail-open LLM instrumentation on the canonical DX cost-event wire."""

from __future__ import annotations

import functools
import inspect
import re
import threading
import uuid
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable, Optional

from ._dx_attribution_context import get_attribution_context
from ._dx_attribution_middleware import (
    _activate_attribution_runtime,
    _get_attribution_runtime,
)


_PATCH_LOCK = threading.Lock()
_PROVIDER_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")


@dataclass(frozen=True)
class _CallSnapshot:
    dimensions: tuple[str, str, str]
    runtime: Any
    service: Optional[str]
    pod_id: Optional[str]


class _InstrumentationDispatcher:
    """Bounded single-worker handoff for one instrumented provider client."""

    def __init__(
        self,
        *,
        queue_capacity: int = 1000,
        shutdown_timeout_sec: float = 60.0,
    ) -> None:
        if not isinstance(queue_capacity, int) or isinstance(queue_capacity, bool):
            raise ValueError("queue_capacity must be a positive integer")
        if queue_capacity <= 0:
            raise ValueError("queue_capacity must be a positive integer")
        if shutdown_timeout_sec < 0:
            raise ValueError("shutdown_timeout_sec must be non-negative")
        self._queue_capacity = queue_capacity
        self._shutdown_timeout_sec = shutdown_timeout_sec
        self._queue: deque[Callable[[], None]] = deque()
        self._condition = threading.Condition()
        self._closing = False
        self._worker_in_flight = 0
        self._inline_in_flight = 0
        self._shutdown_accounted = False
        self._worker: Optional[threading.Thread] = None
        self._stats = {
            "enqueued": 0,
            "overflow_drops": 0,
            "closed_drops": 0,
            "callback_failures": 0,
            "abandoned_on_shutdown": 0,
        }

    def submit(self, callback: Callable[[], None]) -> bool:
        try:
            with self._condition:
                if self._closing:
                    self._stats["closed_drops"] += 1
                    return False
                if self._worker is None:
                    self._worker = threading.Thread(
                        target=self._worker_loop,
                        name="moolabs-attribution-instrument",
                        daemon=True,
                    )
                    self._worker.start()
                if len(self._queue) >= self._queue_capacity:
                    self._queue.popleft()
                    self._stats["overflow_drops"] += 1
                self._queue.append(callback)
                self._stats["enqueued"] += 1
                self._condition.notify()
            return True
        except Exception:
            return False

    def deliver_inline(self, callback: Callable[[], None]) -> bool:
        """Run a local buffer handoff unless shutdown has begun."""
        try:
            with self._condition:
                if self._closing:
                    self._stats["closed_drops"] += 1
                    return False
                self._inline_in_flight += 1
            delivered = True
            try:
                callback()
            except Exception:
                delivered = False
                with self._condition:
                    self._stats["callback_failures"] += 1
            finally:
                with self._condition:
                    self._inline_in_flight -= 1
                    self._condition.notify_all()
            return delivered
        except Exception:
            return False

    def close(self) -> None:
        try:
            with self._condition:
                self._closing = True
                worker = self._worker
                self._condition.notify_all()
                while self._inline_in_flight:
                    self._condition.wait()
            if worker is None or threading.current_thread() is worker:
                return
            worker.join(timeout=self._shutdown_timeout_sec)
            with self._condition:
                if worker.is_alive() and not self._shutdown_accounted:
                    self._stats["abandoned_on_shutdown"] += (
                        len(self._queue) + self._worker_in_flight
                    )
                    self._queue.clear()
                    self._shutdown_accounted = True
                    self._condition.notify_all()
        except Exception:
            return

    def stats(self) -> dict[str, int]:
        with self._condition:
            snapshot = dict(self._stats)
            snapshot["queue_size"] = len(self._queue)
            snapshot["in_flight"] = self._worker_in_flight + self._inline_in_flight
            snapshot["worker_alive"] = int(
                self._worker is not None and self._worker.is_alive()
            )
            return snapshot

    def _worker_loop(self) -> None:
        while True:
            with self._condition:
                while not self._queue and not self._closing:
                    self._condition.wait()
                if self._closing and not self._queue:
                    return
                callback = self._queue.popleft()
                self._worker_in_flight = 1
            try:
                callback()
            except Exception:
                with self._condition:
                    self._stats["callback_failures"] += 1
            finally:
                with self._condition:
                    self._worker_in_flight = 0
                    self._condition.notify_all()


def _fire_and_forget(
    callback: Callable[[], None],
    *,
    dispatcher: _InstrumentationDispatcher,
) -> None:
    dispatcher.submit(callback)


def _read_usage_value(usage: Any, name: str) -> Any:
    if isinstance(usage, dict):
        return usage.get(name)
    return getattr(usage, name, None)


def _normalized_provider(value: Optional[str], default: str) -> Optional[str]:
    if value is None:
        return default
    if not isinstance(value, str):
        return None
    normalized = value.strip().lower()
    return normalized if _PROVIDER_PATTERN.fullmatch(normalized) else None


def _snapshot_dimensions(
    *,
    customer_id: Optional[str],
    feature_key: Optional[str],
    thread_id: Optional[str],
) -> Optional[tuple[str, str, str]]:
    ambient = get_attribution_context()
    resolved_customer = (
        customer_id
        if customer_id is not None
        else (ambient.customer_external_key if ambient is not None else None)
    )
    resolved_feature = (
        feature_key
        if feature_key is not None
        else (ambient.feature_key if ambient is not None else None)
    )
    resolved_thread = (
        thread_id
        if thread_id is not None
        else (ambient.thread_id if ambient is not None else None)
    )
    normalized: list[str] = []
    for value in (resolved_customer, resolved_feature, resolved_thread):
        if not isinstance(value, str):
            return None
        stripped = value.strip()
        if not 1 <= len(stripped) <= 256:
            return None
        normalized.append(stripped)
    return normalized[0], normalized[1], normalized[2]


def _snapshot_call(
    *,
    customer_id: Optional[str],
    feature_key: Optional[str],
    thread_id: Optional[str],
) -> Optional[_CallSnapshot]:
    dimensions = _snapshot_dimensions(
        customer_id=customer_id,
        feature_key=feature_key,
        thread_id=thread_id,
    )
    if dimensions is None:
        return None
    runtime = _get_attribution_runtime()
    return _CallSnapshot(
        dimensions=dimensions,
        runtime=runtime,
        service=getattr(runtime, "service", None) if runtime is not None else None,
        pod_id=getattr(runtime, "pod_id", None) if runtime is not None else None,
    )


def _schedule_cost_event(
    *,
    response: Any,
    provider: str,
    usage_provider: str,
    operation_type: str,
    cost_namespace: Any,
    snapshot: _CallSnapshot,
    dispatcher: _InstrumentationDispatcher,
) -> None:
    dimensions = snapshot.dimensions
    service = snapshot.service
    pod_id = snapshot.pod_id
    model = getattr(response, "model", None) or "unknown"
    provider_request_id = getattr(response, "id", None)
    usage = getattr(response, "usage", None) or {}
    input_tokens = _read_usage_value(
        usage,
        "prompt_tokens" if usage_provider == "openai" else "input_tokens",
    )
    output_tokens = _read_usage_value(
        usage,
        "completion_tokens" if usage_provider == "openai" else "output_tokens",
    )
    total_tokens = _read_usage_value(usage, "total_tokens")
    span = {
        "span_id": f"span_{uuid.uuid4().hex}",
        "provider": provider,
        "model": model,
        "operation_type": operation_type,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
    }
    if service is not None:
        span["service"] = service
    if pod_id is not None:
        span["pod_id"] = pod_id

    def emit() -> None:
        try:
            _activate_attribution_runtime(
                "instrument",
                dimensions=dimensions,
                runtime=snapshot.runtime,
            )
            resolved_customer, resolved_feature, resolved_thread = dimensions
            cost_namespace.ingest_event(
                event_type="ai.completion",
                customer_id=resolved_customer,
                entity_id=resolved_thread,
                spans=[span],
                provider=provider,
                model=model,
                total_input_tokens=input_tokens,
                total_output_tokens=output_tokens,
                total_tokens=total_tokens,
                feature_key=resolved_feature,
                provider_request_id=provider_request_id,
                source=service,
            )
        except Exception:
            return

    if getattr(cost_namespace, "_ingest_buffer", None) is not None:
        dispatcher.deliver_inline(emit)
    else:
        _fire_and_forget(emit, dispatcher=dispatcher)


def _patch_create(
    owner: Any,
    *,
    provider: str,
    usage_provider: str,
    operation_type: str,
    cost_namespace: Any,
    customer_id: Optional[str],
    feature_key: Optional[str],
    thread_id: Optional[str],
) -> None:
    with _PATCH_LOCK:
        create = owner.create
        if getattr(create, "__moolabs_attribution_instrumented__", False):
            return

        dispatcher = _InstrumentationDispatcher()

        def schedule(response: Any, snapshot: Optional[_CallSnapshot]) -> None:
            if snapshot is None:
                return
            try:
                _schedule_cost_event(
                    response=response,
                    provider=provider,
                    usage_provider=usage_provider,
                    operation_type=operation_type,
                    cost_namespace=cost_namespace,
                    snapshot=snapshot,
                    dispatcher=dispatcher,
                )
            except Exception:
                pass

        @functools.wraps(create)
        def patched_create(*args: Any, **kwargs: Any) -> Any:
            try:
                snapshot = _snapshot_call(
                    customer_id=customer_id,
                    feature_key=feature_key,
                    thread_id=thread_id,
                )
            except Exception:
                snapshot = None
            result = create(*args, **kwargs)
            if inspect.isawaitable(result):

                async def await_and_schedule() -> Any:
                    response = await result
                    schedule(response, snapshot)
                    return response

                return await_and_schedule()

            schedule(result, snapshot)
            return result

        setattr(patched_create, "__moolabs_attribution_instrumented__", True)
        setattr(patched_create, "__moolabs_attribution_dispatcher__", dispatcher)
        register = getattr(cost_namespace, "_register_attribution_dispatcher", None)
        registered = False
        if callable(register):
            try:
                if register(dispatcher) is False:
                    dispatcher.close()
                    return
                registered = True
            except Exception:
                dispatcher.close()
                return
        try:
            owner.create = patched_create
        except Exception:
            if registered:
                unregister = getattr(
                    cost_namespace,
                    "_unregister_attribution_dispatcher",
                    None,
                )
                if callable(unregister):
                    try:
                        unregister(dispatcher)
                    except Exception:
                        pass
            dispatcher.close()
            return


def instrument(
    client: Any,
    cost_namespace: Any,
    *,
    customer_id: Optional[str] = None,
    feature_key: Optional[str] = None,
    thread_id: Optional[str] = None,
    provider: Optional[str] = None,
) -> Any:
    """Patch a supported LLM client and return it unchanged."""
    try:
        if hasattr(client, "chat") and hasattr(client.chat, "completions"):
            resolved_provider = _normalized_provider(provider, "openai")
            if resolved_provider is None:
                return client
            _patch_create(
                client.chat.completions,
                provider=resolved_provider,
                usage_provider="openai",
                operation_type="chat_completion",
                cost_namespace=cost_namespace,
                customer_id=customer_id,
                feature_key=feature_key,
                thread_id=thread_id,
            )
        elif hasattr(client, "messages"):
            resolved_provider = _normalized_provider(provider, "anthropic")
            if resolved_provider is None:
                return client
            _patch_create(
                client.messages,
                provider=resolved_provider,
                usage_provider="anthropic",
                operation_type="message_create",
                cost_namespace=cost_namespace,
                customer_id=customer_id,
                feature_key=feature_key,
                thread_id=thread_id,
            )
    except Exception:
        return client
    return client
