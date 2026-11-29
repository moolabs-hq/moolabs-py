"""Authenticated cross-service propagation for attribution dimensions."""

from __future__ import annotations

import base64
import binascii
from collections.abc import Awaitable, Callable, Iterable, Mapping, MutableMapping
from dataclasses import dataclass
import hashlib
import hmac
import inspect
import ipaddress
import math
import re
import time
from typing import Any, Optional
from urllib.parse import SplitResult, urlsplit

from ._dx_attribution_context import (
    _normalized_dimensions,
    get_attribution_context,
)
from . import _dx_attribution_middleware as _middleware
from ._dx_attribution_middleware import _activate_attribution_runtime


_THREAD_HEADER = "X-Moolabs-Thread"
_CUSTOMER_HEADER = "X-Moolabs-Customer-External-Key"
_FEATURE_HEADER = "X-Moolabs-Feature-Key"
_AUDIENCE_HEADER = "X-Moolabs-Audience"
_TIMESTAMP_HEADER = "X-Moolabs-Timestamp"
_KEY_ID_HEADER = "X-Moolabs-Key-Id"
_SIGNATURE_HEADER = "X-Moolabs-Signature"

_SIGNED_HEADERS = (
    _THREAD_HEADER,
    _CUSTOMER_HEADER,
    _FEATURE_HEADER,
    _AUDIENCE_HEADER,
    _TIMESTAMP_HEADER,
    _KEY_ID_HEADER,
    _SIGNATURE_HEADER,
)
_SIGNED_HEADER_NAMES = frozenset(name.lower() for name in _SIGNED_HEADERS)
_DIMENSION_ENCODING_PREFIX = "v1."
_BASE64URL_PAYLOAD = re.compile(r"^[A-Za-z0-9_-]+$")
_DNS_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_SIGNATURE_TTL_SECONDS = 300
_MIN_HMAC_SECRET_BYTES = 32
_MAX_WIRE_HEADER_LENGTH = 2_048


@dataclass(frozen=True, slots=True)
class _NormalizedKeyring:
    active_key_id: str
    keys: dict[str, bytes]


@dataclass(frozen=True, slots=True)
class _PropagatedContext:
    thread_id: str
    customer_external_key: str
    feature_key: str


Verifier = Callable[[dict[str, Any], _PropagatedContext], Any]


def _header_safe_identifier(value: Any, *, max_length: int) -> Optional[str]:
    if not isinstance(value, str) or value != value.strip():
        return None
    if (
        not 1 <= len(value) <= max_length
        or not value.isascii()
        or not value.isprintable()
    ):
        return None
    return value


def _normalize_keyring(value: Any) -> _NormalizedKeyring:
    if not isinstance(value, Mapping):
        raise ValueError("keyring must be a mapping")
    active_key_id = _header_safe_identifier(
        value.get("active_key_id"),
        max_length=128,
    )
    if active_key_id is None:
        raise ValueError("keyring must define active_key_id explicitly")
    raw_keys = value.get("keys")
    if not isinstance(raw_keys, Mapping) or not raw_keys:
        raise ValueError("keyring keys must be a non-empty mapping")

    keys: dict[str, bytes] = {}
    for raw_key_id, raw_secret in raw_keys.items():
        key_id = _header_safe_identifier(raw_key_id, max_length=128)
        if key_id is None:
            raise ValueError("keyring key ids must be header-safe strings")
        if isinstance(raw_secret, str):
            secret = raw_secret.encode("utf-8")
        elif isinstance(raw_secret, bytes):
            secret = raw_secret
        else:
            raise ValueError("keyring secrets must be non-empty strings or bytes")
        if len(secret) < _MIN_HMAC_SECRET_BYTES:
            raise ValueError("keyring secrets must be at least 32 bytes")
        keys[key_id] = secret
    if active_key_id not in keys:
        raise ValueError("keyring active_key_id is absent from keys")
    return _NormalizedKeyring(active_key_id=active_key_id, keys=keys)


def _canonical_host(host: str) -> tuple[str, bool]:
    candidate = host.rstrip(".")
    if not candidate:
        raise ValueError("URL host is empty")
    try:
        address = ipaddress.ip_address(candidate)
    except ValueError:
        try:
            ascii_host = candidate.encode("idna").decode("ascii").lower()
        except UnicodeError as exc:
            raise ValueError("URL host is not valid IDNA") from exc
        if len(ascii_host) > 253 or any(
            _DNS_LABEL.fullmatch(label) is None for label in ascii_host.split(".")
        ):
            raise ValueError("URL host is not a valid DNS name")
        return ascii_host, False
    return address.compressed.lower(), address.version == 6


def _canonical_origin(url: Any) -> str:
    if not isinstance(url, str) or not url:
        raise ValueError("destination URL must be a non-empty string")
    try:
        parsed: SplitResult = urlsplit(url)
        scheme = parsed.scheme.lower()
        if scheme not in {"http", "https"}:
            raise ValueError("destination URL scheme must be http or https")
        if (
            not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("destination URL must contain only an authority")
        host = parsed.hostname
        port = parsed.port
    except (TypeError, ValueError) as exc:
        raise ValueError("destination URL has an invalid authority") from exc
    if host is None:
        raise ValueError("destination URL must contain a host")
    canonical_host, is_ipv6 = _canonical_host(host)
    authority = f"[{canonical_host}]" if is_ipv6 else canonical_host
    default_port = 443 if scheme == "https" else 80
    if port is not None and port != default_port:
        authority = f"{authority}:{port}"
    return f"{scheme}://{authority}"


def _canonical_host_header(value: Any, *, scheme: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or any(character in value for character in "/?#@")
    ):
        raise ValueError("Host header is invalid")
    return _canonical_origin(f"{scheme}://{value}")


def _canonical_message(
    thread_id: str,
    customer_external_key: str,
    feature_key: str,
    audience: str,
    timestamp: str,
    key_id: str,
) -> bytes:
    fields = (
        thread_id,
        customer_external_key,
        feature_key,
        audience,
        timestamp,
        key_id,
    )
    encoded = [field.encode("utf-8") for field in fields]
    return b"MAT1" + b"".join(
        len(field).to_bytes(4, "big") + field for field in encoded
    )


def _encode_dimension(value: str) -> str:
    payload = base64.urlsafe_b64encode(value.encode("utf-8")).decode("ascii")
    return f"{_DIMENSION_ENCODING_PREFIX}{payload.rstrip('=')}"


def _decode_dimension(value: Any) -> Optional[str]:
    if (
        not isinstance(value, str)
        or len(value) > _MAX_WIRE_HEADER_LENGTH
        or not value.isascii()
        or not value.startswith(_DIMENSION_ENCODING_PREFIX)
    ):
        return None
    payload = value[len(_DIMENSION_ENCODING_PREFIX) :]
    if not payload or _BASE64URL_PAYLOAD.fullmatch(payload) is None:
        return None
    padded = payload + "=" * (-len(payload) % 4)
    try:
        decoded = base64.b64decode(
            padded.encode("ascii"),
            altchars=b"-_",
            validate=True,
        ).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None
    if _encode_dimension(decoded) != value:
        return None
    return decoded


def _existing_header_values(
    headers: Mapping[str, str],
    name: str,
) -> list[str]:
    return [
        value
        for key, value in headers.items()
        if isinstance(key, str) and key.lower() == name.lower()
    ]


def _allowed_audiences(allowlist: Any) -> set[str]:
    if isinstance(allowlist, (str, bytes)) or not isinstance(allowlist, Iterable):
        raise ValueError("allowlist must be an explicit iterable of URL origins")
    return {_canonical_origin(entry) for entry in allowlist}


def inject(
    url: str,
    headers: MutableMapping[str, str],
    *,
    allowlist: Iterable[str],
    keyring: Mapping[str, Any],
) -> bool:
    """Inject a signed complete attribution context into mutable headers."""
    try:
        if not isinstance(headers, MutableMapping):
            return False
        audience = _canonical_origin(url)
        if audience not in _allowed_audiences(allowlist):
            return False
        parsed = urlsplit(url)
        host_values = _existing_header_values(headers, "Host")
        if len(host_values) > 1:
            return False
        if (
            host_values
            and _canonical_host_header(
                host_values[0],
                scheme=parsed.scheme.lower(),
            )
            != audience
        ):
            return False
        if any(_existing_header_values(headers, name) for name in _SIGNED_HEADERS):
            return False

        context = get_attribution_context()
        if context is None:
            return False
        dimensions = _normalized_dimensions(
            context.customer_external_key,
            context.feature_key,
            context.thread_id,
        )
        if dimensions is None:
            return False
        customer_external_key, feature_key, thread_id = dimensions
        normalized_keyring = _normalize_keyring(keyring)
        timestamp_number = time.time()
        if not math.isfinite(timestamp_number):
            return False
        timestamp = str(int(timestamp_number))
        key_id = normalized_keyring.active_key_id
        message = _canonical_message(
            thread_id,
            customer_external_key,
            feature_key,
            audience,
            timestamp,
            key_id,
        )
        signature = hmac.new(
            normalized_keyring.keys[key_id],
            message,
            hashlib.sha256,
        ).hexdigest()
        additions = {
            _THREAD_HEADER: _encode_dimension(thread_id),
            _CUSTOMER_HEADER: _encode_dimension(customer_external_key),
            _FEATURE_HEADER: _encode_dimension(feature_key),
            _AUDIENCE_HEADER: audience,
            _TIMESTAMP_HEADER: timestamp,
            _KEY_ID_HEADER: key_id,
            _SIGNATURE_HEADER: signature,
        }
        original = dict(headers)
        try:
            headers.update(additions)
        except Exception:
            try:
                headers.clear()
                headers.update(original)
            except Exception:
                pass
            return False
    except Exception:
        return False

    try:
        _activate_attribution_runtime("inject", dimensions=dimensions)
    except Exception:
        pass
    return True


def _read_signed_headers(scope: Mapping[str, Any]) -> Optional[dict[str, str]]:
    raw_headers = scope.get("headers")
    if not isinstance(raw_headers, Iterable):
        return None
    result: dict[str, str] = {}
    try:
        for raw_name, raw_value in raw_headers:
            if not isinstance(raw_name, bytes) or not isinstance(raw_value, bytes):
                return None
            name = raw_name.decode("ascii").lower()
            if name not in _SIGNED_HEADER_NAMES:
                continue
            if name in result:
                return None
            value = raw_value.decode("ascii")
            if not value.isprintable() or len(value) > _MAX_WIRE_HEADER_LENGTH:
                return None
            result[name] = value
    except Exception:
        return None
    return result


def _candidate_from_headers(
    headers: Mapping[str, str],
) -> Optional[_PropagatedContext]:
    decoded_dimensions = (
        _decode_dimension(headers.get(_CUSTOMER_HEADER.lower())),
        _decode_dimension(headers.get(_FEATURE_HEADER.lower())),
        _decode_dimension(headers.get(_THREAD_HEADER.lower())),
    )
    dimensions = _normalized_dimensions(*decoded_dimensions)
    if dimensions is None or decoded_dimensions != dimensions:
        return None
    customer_external_key, feature_key, thread_id = dimensions
    return _PropagatedContext(
        thread_id=thread_id,
        customer_external_key=customer_external_key,
        feature_key=feature_key,
    )


class MoolabsThreadReceiver:
    """Authenticate raw propagation headers before Task 11 middleware runs."""

    def __init__(
        self,
        app: Callable[[dict[str, Any], Any, Any], Awaitable[None]],
        *,
        audience: str,
        keyring: Optional[Mapping[str, Any]] = None,
        mtls_verifier: Optional[Verifier] = None,
        customer_verifier: Optional[Verifier] = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if not callable(app):
            raise ValueError("app must be callable")
        if mtls_verifier is not None and not callable(mtls_verifier):
            raise ValueError("mtls_verifier must be callable")
        if customer_verifier is not None and not callable(customer_verifier):
            raise ValueError("customer_verifier must be callable")
        if not callable(clock):
            raise ValueError("clock must be callable")
        normalized_keyring = None if keyring is None else _normalize_keyring(keyring)
        if (
            normalized_keyring is None
            and mtls_verifier is None
            and customer_verifier is None
        ):
            raise ValueError("receiver requires an authentication mechanism")
        self._app = app
        self._audience = _canonical_origin(audience)
        self._keyring = normalized_keyring
        self._mtls_verifier = mtls_verifier
        self._customer_verifier = customer_verifier
        self._clock = clock

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self._app(scope, receive, send)
            return

        candidate: Optional[_PropagatedContext] = None
        authenticated = False
        try:
            headers = _read_signed_headers(scope)
            if headers is not None:
                candidate = _candidate_from_headers(headers)
            if candidate is not None:
                authenticated = self._verify_hmac(headers, candidate)
                if not authenticated:
                    authenticated = await self._verify_alternative(
                        self._mtls_verifier,
                        scope,
                        candidate,
                    )
                if not authenticated:
                    authenticated = await self._verify_alternative(
                        self._customer_verifier,
                        scope,
                        candidate,
                    )
        except Exception:
            authenticated = False

        if authenticated and candidate is not None:
            with _middleware._receiver_attribution_context(
                candidate.customer_external_key,
                candidate.feature_key,
                candidate.thread_id,
            ):
                await self._app(scope, receive, send)
            return

        token = _middleware._receiver_context.set(None)
        try:
            await self._app(scope, receive, send)
        finally:
            _middleware._receiver_context.reset(token)

    def _verify_hmac(
        self,
        headers: Mapping[str, str],
        candidate: _PropagatedContext,
    ) -> bool:
        if self._keyring is None:
            return False
        audience = headers.get(_AUDIENCE_HEADER.lower())
        timestamp = headers.get(_TIMESTAMP_HEADER.lower())
        key_id = headers.get(_KEY_ID_HEADER.lower())
        signature = headers.get(_SIGNATURE_HEADER.lower())
        if not all(
            isinstance(value, str) for value in (audience, timestamp, key_id, signature)
        ):
            return False
        assert audience is not None
        assert timestamp is not None
        assert key_id is not None
        assert signature is not None
        if audience != self._audience or key_id not in self._keyring.keys:
            return False
        try:
            timestamp_number = int(timestamp)
            if str(timestamp_number) != timestamp:
                return False
            now = float(self._clock())
        except (TypeError, ValueError, OverflowError):
            return False
        if (
            not math.isfinite(now)
            or abs(now - timestamp_number) > _SIGNATURE_TTL_SECONDS
        ):
            return False
        expected = hmac.new(
            self._keyring.keys[key_id],
            _canonical_message(
                candidate.thread_id,
                candidate.customer_external_key,
                candidate.feature_key,
                audience,
                timestamp,
                key_id,
            ),
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(signature, expected)

    @staticmethod
    async def _verify_alternative(
        verifier: Optional[Verifier],
        scope: dict[str, Any],
        candidate: _PropagatedContext,
    ) -> bool:
        if verifier is None:
            return False
        try:
            result = verifier(scope, candidate)
            if inspect.isawaitable(result):
                result = await result
            return result is True
        except Exception:
            return False
