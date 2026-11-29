"""Request-scoped attribution context for DX integrations."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import functools
import inspect
from typing import Any, Iterator, Optional, TypeVar
import uuid


@dataclass(frozen=True)
class _AttributionContext:
    customer_external_key: str
    feature_key: str
    thread_id: str
    request_id: str


_attribution_context: ContextVar[Optional[_AttributionContext]] = ContextVar(
    "moolabs_attribution_context", default=None
)

_JobResult = TypeVar("_JobResult")


def _normalized_dimensions(
    customer_external_key: Any,
    feature_key: Any,
    thread_id: Any,
) -> Optional[tuple[str, str, str]]:
    normalized: list[str] = []
    for value in (customer_external_key, feature_key, thread_id):
        if not isinstance(value, str):
            return None
        stripped = value.strip()
        if (
            not 1 <= len(stripped) <= 256
            or not value.isprintable()
            or not stripped.isprintable()
        ):
            return None
        normalized.append(stripped)
    if normalized[:2] == ["__other__", "__other__"]:
        return None
    return normalized[0], normalized[1], normalized[2]


def _normalized_request_id(value: Any) -> str:
    if (
        not isinstance(value, str)
        or value != value.strip()
        or not 1 <= len(value) <= 256
        or not value.isprintable()
    ):
        raise ValueError("request_id must be a trimmed printable string of 1-256 characters")
    return value


def get_attribution_context() -> Optional[_AttributionContext]:
    """Return the attribution context for the current execution context."""
    return _attribution_context.get()


@contextmanager
def attribution_context(
    customer_key: str,
    feature_key: str,
    thread_id: str,
    *,
    request_id: str | None = None,
) -> Iterator[_AttributionContext]:
    """Scope attribution metadata to the current execution context."""
    normalized_request_id = _normalized_request_id(
        request_id if request_id is not None else str(uuid.uuid4())
    )
    context = _AttributionContext(
        customer_external_key=customer_key,
        feature_key=feature_key,
        thread_id=thread_id,
        request_id=normalized_request_id,
    )
    token = _attribution_context.set(context)
    try:
        yield context
    finally:
        _attribution_context.reset(token)


def stamp_job(job: Any) -> Any:
    """Return a shallowly stamped job when complete context is available."""
    if not isinstance(job, Mapping):
        return job
    try:
        context = get_attribution_context()
        if context is None:
            return job
        dimensions = _normalized_dimensions(
            context.customer_external_key,
            context.feature_key,
            context.thread_id,
        )
        if dimensions is None:
            return job
        customer_external_key, feature_key, thread_id = dimensions
        stamped = dict(job)
        stamped["_moolabs_thread"] = {
            "customer_external_key": customer_external_key,
            "feature_key": feature_key,
            "thread_id": thread_id,
        }
        return stamped
    except Exception:
        return job


def _dimensions_from_job(candidate: Any) -> Any:
    if not isinstance(candidate, Mapping):
        return None
    try:
        stamp = candidate.get("_moolabs_thread")
        if not isinstance(stamp, Mapping):
            return None
        return _normalized_dimensions(
            stamp.get("customer_external_key"),
            stamp.get("feature_key"),
            stamp.get("thread_id"),
        )
    except Exception:
        return None


def _job_dimensions(
    signature: Optional[inspect.Signature],
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
) -> Any:
    if signature is None:
        for candidate in args:
            if isinstance(candidate, Mapping):
                return _dimensions_from_job(candidate)
        for candidate in kwargs.values():
            if isinstance(candidate, Mapping):
                return _dimensions_from_job(candidate)
        return None

    try:
        bound = signature.bind_partial(*args, **kwargs)
    except (TypeError, ValueError):
        return None

    if "job" in signature.parameters:
        return _dimensions_from_job(bound.arguments.get("job"))

    for name, parameter in signature.parameters.items():
        if name in {"self", "cls"} or name not in bound.arguments:
            continue
        value = bound.arguments[name]
        if parameter.kind is inspect.Parameter.VAR_KEYWORD:
            if isinstance(value, Mapping):
                for candidate in value.values():
                    if isinstance(candidate, Mapping):
                        return _dimensions_from_job(candidate)
            continue
        if parameter.kind is inspect.Parameter.VAR_POSITIONAL:
            for candidate in value:
                if isinstance(candidate, Mapping):
                    return _dimensions_from_job(candidate)
            continue
        if isinstance(value, Mapping):
            return _dimensions_from_job(value)
    return None


def worker_context(function: Callable[..., _JobResult]) -> Callable[..., _JobResult]:
    """Restore a complete stamped context around a sync or async worker."""
    try:
        signature: Optional[inspect.Signature] = inspect.signature(function)
    except (TypeError, ValueError):
        signature = None

    if inspect.iscoroutinefunction(function):

        @functools.wraps(function)
        async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
            dimensions = _job_dimensions(signature, args, kwargs)
            if dimensions is None:
                return await function(*args, **kwargs)
            with attribution_context(*dimensions):
                return await function(*args, **kwargs)

        return async_wrapper

    @functools.wraps(function)
    def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
        dimensions = _job_dimensions(signature, args, kwargs)
        if dimensions is None:
            return function(*args, **kwargs)
        with attribution_context(*dimensions):
            result = function(*args, **kwargs)
        if not inspect.isawaitable(result):
            return result

        async def await_result() -> Any:
            with attribution_context(*dimensions):
                return await result

        return await_result()

    return sync_wrapper
