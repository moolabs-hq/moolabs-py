"""Dependency-free ASGI middleware for request attribution."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from decimal import Decimal
import hashlib
import inspect
import re
import socket
import time
from typing import Any, Iterator, Optional
import uuid

from . import _dx_attribution_context as _attribution
from ._dx_attribution_deposits import _AttributionDepositTransport
from ._dx_attribution_signals import (
    _AttributionSignalEmitter,
    _validated_identifier,
    _validated_sample_rate,
)


_HTTP_TOKEN = r"[!#$%&'*+\-.^_`|~0-9A-Z]{1,32}"
_HTTP_METHOD = re.compile(rf"^{_HTTP_TOKEN}$", re.IGNORECASE | re.ASCII)
_CANONICAL_ROUTE = re.compile(
    rf"^(?P<method>{_HTTP_TOKEN}) (?P<path>/[^\s?#]*)$"
)
_TEMPLATE_PARAMETER = re.compile(
    r"^\{(?P<name>[A-Za-z_][A-Za-z0-9_]*)(?::(?P<converter>[a-z]+))?\}$"
)
_UUID_SEGMENT = (
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
_CONVERTER_PATTERNS = {
    "str": r"[^/]+",
    "int": r"[0-9]+",
    "float": r"[0-9]+(?:\.[0-9]+)?",
    "uuid": _UUID_SEGMENT,
    "path": r".*",
}
_SEGMENT_PATTERNS = {
    name: re.compile(rf"^(?:{pattern})$")
    for name, pattern in _CONVERTER_PATTERNS.items()
    if name != "path"
}
_ACTIVATION_REASONS = frozenset({"instrument", "inject"})
_STANDARD_METHODS = frozenset(
    {"CONNECT", "DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "POST", "PUT", "TRACE"}
)
_UNMATCHED_PATH = "/__moolabs_unmatched__"
_monotonic = time.monotonic
_RUNTIME_UNSET = object()


@dataclass(frozen=True)
class _ReceiverAttributionContext:
    customer_external_key: str
    feature_key: str
    thread_id: str


@dataclass(frozen=True)
class _AttributionRuntime:
    service: str
    pod_id: str
    deposit_transport: Any


@dataclass(frozen=True)
class _TemplateSegment:
    kind: str
    value: str = ""


@dataclass(frozen=True)
class _CompiledFeatureRoute:
    canonical_route: str
    method: str
    path_template: str
    feature_key: str
    pattern: re.Pattern[str]
    segments: tuple[_TemplateSegment, ...]


_receiver_context: ContextVar[Optional[_ReceiverAttributionContext]] = ContextVar(
    "moolabs_receiver_attribution_context",
    default=None,
)
_runtime_context: ContextVar[Optional[_AttributionRuntime]] = ContextVar(
    "moolabs_attribution_runtime",
    default=None,
)


@contextmanager
def _receiver_attribution_context(
    customer_external_key: str,
    feature_key: str,
    thread_id: str,
) -> Iterator[_ReceiverAttributionContext]:
    """Bind dimensions that a future authenticated receiver has verified."""
    context = _ReceiverAttributionContext(
        customer_external_key=customer_external_key,
        feature_key=feature_key,
        thread_id=thread_id,
    )
    token = _receiver_context.set(context)
    try:
        yield context
    finally:
        _receiver_context.reset(token)


def _get_attribution_runtime() -> Optional[_AttributionRuntime]:
    """Return middleware-owned runtime metadata for future DX integrations."""
    return _runtime_context.get()


def _activate_attribution_runtime(
    reason: str,
    *,
    dimensions: Optional[tuple[str, str, str]] = None,
    runtime: Any = _RUNTIME_UNSET,
) -> bool:
    """Lazily enqueue a context deposit for instrumentation or propagation."""
    if reason not in _ACTIVATION_REASONS:
        return False
    try:
        if runtime is _RUNTIME_UNSET:
            runtime = _runtime_context.get()
        if runtime is None or runtime.deposit_transport is None:
            return False
        if dimensions is None:
            context = _attribution.get_attribution_context()
            if context is None:
                return False
            dimensions = (
                context.customer_external_key,
                context.feature_key,
                context.thread_id,
            )
        customer_external_key, feature_key, thread_id = dimensions
        return bool(
            runtime.deposit_transport.emit(
                thread_id=thread_id,
                customer_external_key=customer_external_key,
                feature_key=feature_key,
            )
        )
    except Exception:  # noqa: BLE001 - request instrumentation is fail-open
        return False


def _is_thread_sampled(thread_id: str, sample_rate: float | Decimal) -> bool:
    """Return a stable sampling decision based only on the thread identifier."""
    rate = _validated_sample_rate(sample_rate)
    if rate == 1:
        return True
    digest = hashlib.sha256(thread_id.encode("utf-8")).digest()
    bucket = int.from_bytes(digest[:8], "big")
    threshold = int(rate * (1 << 64))
    return bucket < threshold


def _compile_feature_route(route: Any, feature_key: Any) -> _CompiledFeatureRoute:
    try:
        canonical_route = _validated_identifier(
            "feature_map route",
            route,
            max_length=512,
        )
        normalized_feature = _validated_identifier(
            "feature_map feature_key",
            feature_key,
            max_length=256,
        )
    except ValueError as exc:
        raise ValueError(f"invalid feature_map entry: {exc}") from exc

    route_match = _CANONICAL_ROUTE.fullmatch(canonical_route)
    if route_match is None:
        raise ValueError(
            "invalid feature_map route; expected canonical 'METHOD /template'"
        )

    method = route_match.group("method")
    path_template = route_match.group("path")
    raw_segments = () if path_template == "/" else tuple(path_template[1:].split("/"))
    segments: list[_TemplateSegment] = []
    regex_parts = ["^"]
    parameter_names: set[str] = set()

    if not raw_segments:
        regex_parts.append("/")
    for index, segment in enumerate(raw_segments):
        regex_parts.append("/")
        parameter_match = _TEMPLATE_PARAMETER.fullmatch(segment)
        if parameter_match is None:
            if "{" in segment or "}" in segment:
                raise ValueError(
                    f"invalid feature_map route template segment {segment!r}"
                )
            regex_parts.append(re.escape(segment))
            segments.append(_TemplateSegment("literal", segment))
            continue

        name = parameter_match.group("name")
        if name in parameter_names:
            raise ValueError(f"invalid feature_map route; duplicate parameter {name!r}")
        parameter_names.add(name)
        converter = parameter_match.group("converter") or "str"
        converter_pattern = _CONVERTER_PATTERNS.get(converter)
        if converter_pattern is None:
            raise ValueError(
                f"invalid feature_map route; unknown converter {converter!r}"
            )
        if converter == "path" and index != len(raw_segments) - 1:
            raise ValueError(
                "invalid feature_map route; the path converter must be the tail"
            )
        regex_parts.append(f"(?:{converter_pattern})")
        segments.append(_TemplateSegment(converter))

    regex_parts.append("$")
    return _CompiledFeatureRoute(
        canonical_route=canonical_route,
        method=method,
        path_template=path_template,
        feature_key=normalized_feature,
        pattern=re.compile("".join(regex_parts)),
        segments=tuple(segments),
    )


def _segments_overlap(left: _TemplateSegment, right: _TemplateSegment) -> bool:
    if left.kind == "literal" and right.kind == "literal":
        return left.value == right.value
    if left.kind == "literal":
        return bool(_SEGMENT_PATTERNS[right.kind].fullmatch(left.value))
    if right.kind == "literal":
        return bool(_SEGMENT_PATTERNS[left.kind].fullmatch(right.value))
    if left.kind == "str" or right.kind == "str":
        return True
    if left.kind == right.kind:
        return True
    return {left.kind, right.kind} == {"int", "float"}


def _templates_overlap(
    left: _CompiledFeatureRoute,
    right: _CompiledFeatureRoute,
) -> bool:
    if left.method != right.method:
        return False

    left_index = 0
    right_index = 0
    while left_index < len(left.segments) and right_index < len(right.segments):
        left_segment = left.segments[left_index]
        right_segment = right.segments[right_index]
        if left_segment.kind == "path" or right_segment.kind == "path":
            return True
        if not _segments_overlap(left_segment, right_segment):
            return False
        left_index += 1
        right_index += 1
    if left_index == len(left.segments) and right_index == len(right.segments):
        return True
    if not left.segments and right.segments == (_TemplateSegment("path"),):
        return True
    return not right.segments and left.segments == (_TemplateSegment("path"),)


def _valid_receiver_context(
    context: Optional[_ReceiverAttributionContext],
) -> bool:
    if context is None:
        return False
    return all(
        isinstance(value, str) and 1 <= len(value.strip()) <= 256
        for value in (
            context.customer_external_key,
            context.feature_key,
            context.thread_id,
        )
    )


def _explicit_route_template(scope: Mapping[str, Any]) -> Optional[str]:
    for key in ("route_template", "path_template"):
        candidate = scope.get(key)
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()

    route = scope.get("route")
    if isinstance(route, str) and route.strip():
        return route.strip()
    for attribute in ("path", "path_format"):
        candidate = getattr(route, attribute, None)
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return None


def _requested_method(scope: Mapping[str, Any]) -> tuple[str, bool]:
    method = scope.get("method")
    if not isinstance(method, str) or not _HTTP_METHOD.fullmatch(method):
        return "HTTP", False
    normalized = method.upper()
    return normalized, True


def _fallback_feature(route: str, method: str) -> str:
    if len(route) <= 256:
        return route
    return f"{method} {_UNMATCHED_PATH}"


def _route_dimensions(
    scope: Mapping[str, Any],
    feature_map: Mapping[str, str],
    compiled_routes: tuple[_CompiledFeatureRoute, ...],
) -> tuple[str, str]:
    requested_method, method_is_valid = _requested_method(scope)
    label_method = (
        requested_method
        if method_is_valid and requested_method in _STANDARD_METHODS
        else "HTTP"
    )
    explicit = _explicit_route_template(scope)
    if explicit is not None:
        path_template = explicit if explicit.startswith("/") else "/" + explicit
        requested_route = f"{requested_method} {path_template}"
        if (
            method_is_valid
            and requested_method not in _STANDARD_METHODS
            and requested_route in feature_map
        ):
            return requested_route, feature_map[requested_route]
        if method_is_valid and requested_method in _STANDARD_METHODS:
            route = f"{label_method} {path_template}"
            if len(route) <= 512:
                return route, feature_map.get(
                    route,
                    _fallback_feature(route, label_method),
                )
        sentinel = f"{label_method} {_UNMATCHED_PATH}"
        return sentinel, sentinel

    raw_path = scope.get("path")
    if method_is_valid and isinstance(raw_path, str):
        for candidate in compiled_routes:
            if candidate.method == requested_method and candidate.pattern.fullmatch(
                raw_path
            ):
                return candidate.canonical_route, candidate.feature_key

    sentinel = f"{label_method} {_UNMATCHED_PATH}"
    return sentinel, sentinel


@contextmanager
def _without_attribution_context() -> Iterator[None]:
    token = _attribution._attribution_context.set(None)
    try:
        yield
    finally:
        _attribution._attribution_context.reset(token)


class MoolabsAttributionMiddleware:
    """Resolve and bind attribution dimensions around one HTTP request."""

    def __init__(
        self,
        app: Callable[[dict[str, Any], Any, Any], Awaitable[None]],
        resolve_customer: Callable[[dict[str, Any]], Any],
        *,
        service: str,
        feature_map: Optional[Mapping[str, str]] = None,
        sample_rate: float = 0.05,
        pod_id: Optional[str] = None,
        emitter: Any = None,
        deposit_transport: Any = None,
    ) -> None:
        self._app = app
        self._resolve_customer = resolve_customer
        self._service = _validated_identifier("service", service, max_length=128)
        self._pod_id = _validated_identifier(
            "pod_id",
            socket.gethostname() if pod_id is None else pod_id,
            max_length=128,
        )
        self._sample_rate = _validated_sample_rate(sample_rate)
        self._feature_map, self._compiled_feature_routes = self._validated_feature_map(
            feature_map
        )
        self._emitter = emitter
        self._deposit_transport = deposit_transport
        self._validate_component_configuration()

    @staticmethod
    def _validated_feature_map(
        feature_map: Optional[Mapping[str, str]],
    ) -> tuple[dict[str, str], tuple[_CompiledFeatureRoute, ...]]:
        if feature_map is None:
            return {}, ()
        if not isinstance(feature_map, Mapping):
            raise ValueError("feature_map must be a mapping")
        result: dict[str, str] = {}
        compiled: list[_CompiledFeatureRoute] = []
        for route, feature_key in feature_map.items():
            candidate = _compile_feature_route(route, feature_key)
            if candidate.canonical_route in result:
                raise ValueError(
                    f"duplicate feature_map route {candidate.canonical_route!r}"
                )
            for existing in compiled:
                if _templates_overlap(existing, candidate):
                    raise ValueError(
                        "ambiguous feature_map routes "
                        f"{existing.canonical_route!r} and "
                        f"{candidate.canonical_route!r}"
                    )
            result[candidate.canonical_route] = candidate.feature_key
            compiled.append(candidate)
        return result, tuple(compiled)

    def _validate_component_configuration(self) -> None:
        if isinstance(self._deposit_transport, _AttributionDepositTransport):
            if self._deposit_transport._service != self._service:
                raise ValueError(
                    "deposit transport service must match middleware service"
                )

        if isinstance(self._emitter, _AttributionSignalEmitter):
            if self._emitter._service != self._service:
                raise ValueError("emitter service must match middleware service")
            if self._emitter._pod_id != self._pod_id:
                raise ValueError("emitter pod_id must match middleware pod_id")
            if self._emitter._sample_rate_decimal != self._sample_rate:
                raise ValueError(
                    "emitter sample_rate must match middleware sample_rate"
                )

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self._app(scope, receive, send)
            return

        started_at = _monotonic()
        route, route_feature_key = _route_dimensions(
            scope,
            self._feature_map,
            self._compiled_feature_routes,
        )
        receiver_context = _receiver_context.get()
        if _valid_receiver_context(receiver_context):
            assert receiver_context is not None
            customer_external_key = receiver_context.customer_external_key.strip()
            feature_key = receiver_context.feature_key.strip()
            thread_id = receiver_context.thread_id.strip()
        else:
            try:
                resolved = self._resolve_customer(scope)
                if inspect.isawaitable(resolved):
                    resolved = await resolved
            except Exception:  # noqa: BLE001 - customer resolution is fail-open
                await self._call_without_attribution(scope, receive, send)
                return
            if (
                not isinstance(resolved, str)
                or not resolved.strip()
                or len(resolved.strip()) > 256
            ):
                await self._call_without_attribution(scope, receive, send)
                return
            customer_external_key = resolved.strip()
            feature_key = route_feature_key
            thread_id = str(uuid.uuid4())

        sampled = _is_thread_sampled(thread_id, self._sample_rate)
        bytes_out = 0

        async def counting_send(message: dict[str, Any]) -> None:
            nonlocal bytes_out
            await send(message)
            if message.get("type") == "http.response.body":
                body = message.get("body", b"")
                if isinstance(body, (bytes, bytearray, memoryview)):
                    bytes_out += len(body)

        runtime = _AttributionRuntime(
            service=self._service,
            pod_id=self._pod_id,
            deposit_transport=self._deposit_transport,
        )
        runtime_token = _runtime_context.set(runtime)
        try:
            with _attribution.attribution_context(
                customer_external_key,
                feature_key,
                thread_id,
            ):
                try:
                    await self._app(scope, receive, counting_send)
                finally:
                    duration_ms = max(0, int((_monotonic() - started_at) * 1000))
                    self._safe_emit(
                        sampled=sampled,
                        customer_external_key=customer_external_key,
                        feature_key=feature_key,
                        route=route,
                        count=1,
                        duration_ms_sum=duration_ms,
                        bytes_out_sum=bytes_out,
                    )
        finally:
            _runtime_context.reset(runtime_token)

    async def _call_without_attribution(
        self,
        scope: dict[str, Any],
        receive: Any,
        send: Any,
    ) -> None:
        with _without_attribution_context():
            await self._app(scope, receive, send)

    def _safe_emit(self, **fields: Any) -> None:
        if self._emitter is None:
            return
        try:
            self._emitter.emit(**fields)
        except Exception:  # noqa: BLE001 - request completion is fail-open
            return
