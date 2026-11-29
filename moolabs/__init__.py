"""Moolabs generated Python SDK (moolabs-py)."""

__version__ = "0.4.0"

from moolabs.api_client import ApiClient
from moolabs.configuration import Configuration
from moolabs.exceptions import ApiException

# ── DX wrapper exports (appended by generate.sh) ──
"""Public exports appended to the generated package's __init__.py.

This file is concatenated onto ``moolabs/__init__.py`` by ``generate.sh``'s
DX-injection step (see ``sdks/generator/scripts/generate.sh:177-186``).

Customers see:

    from moolabs import (
        Moolabs,
        # error hierarchy
        MoolabsError,
        MoolabsAPIError,
        AuthenticationError,
        AuthorizationError,
        NotFoundError,
        ValidationError,
        RateLimitError,
        RetryableError,
        # ingest buffer (G5)
        IngestBufferFull,
        # pagination (C-SDK-3)
        Page,
        # webhook verification (R6 unchanged)
        WebhookVerifier,
    )

Capability and attribution namespaces are NOT exported separately. They are
properties on the Moolabs client instance: ``client.billing`` and
``client.attribution``. This keeps one public attribution entry point while
the private ``_dx_attribution_*`` modules remain implementation details.
"""

from ._dx_buffer import IngestBuffer, IngestBufferConfig, IngestBufferFull
from ._dx_client import LoggerFn, Moolabs
from ._dx_exceptions import (
    AuthenticationError,
    AuthorizationError,
    MoolabsAPIError,
    MoolabsError,
    NotFoundError,
    RateLimitError,
    RetryableError,
    ValidationError,
)
from ._dx_namespaces import IngestResult
from ._dx_pagination import Page
from ._dx_routing import (
    CAPABILITY_MAP,
    CAPABILITY_ORDER,
    DEFAULT_REGION,
    REGION_INGEST_MAP,
    SUBDOMAIN_MAP,
    BackingClass,
)
from ._dx_urls import derive_host, resolve_effective_base_url
from ._dx_webhooks import WebhookVerifier

__all__ = [
    # Client
    "Moolabs",
    "LoggerFn",
    "IngestResult",
    # Error hierarchy (frozen — contracts §3.6)
    "MoolabsError",
    "MoolabsAPIError",
    "AuthenticationError",
    "AuthorizationError",
    "NotFoundError",
    "ValidationError",
    "RateLimitError",
    "RetryableError",
    # G5 buffer
    "IngestBuffer",
    "IngestBufferConfig",
    "IngestBufferFull",
    # Pagination (contracts §3.4)
    "Page",
    # Webhook verification (R6 — unchanged from rc7)
    "WebhookVerifier",
    # Runtime routing helpers (reused by moolabs-full-py)
    "BackingClass",
    "CAPABILITY_MAP",
    "CAPABILITY_ORDER",
    "SUBDOMAIN_MAP",
    "REGION_INGEST_MAP",
    "DEFAULT_REGION",
    "derive_host",
    "resolve_effective_base_url",
]
