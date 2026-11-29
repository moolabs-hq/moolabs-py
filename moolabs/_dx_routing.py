"""Capability → backing-class routing map for the normalized Moolabs SDK.

This module is the **single source of truth** for which generated API classes
back each customer-facing capability namespace. The DX layer reads it to:

  1. Construct capability namespace objects with the right backing classes.
  2. Derive the per-class backend (bff / meter / arc) so each call goes to
     the right host via the SUBDOMAIN_MAP.
  3. Carry the REGION_INGEST_MAP as forward-compat metadata mirroring BFF's
     own REGION_INGEST_MAP (the SDK no longer composes regional ingest URLs
     locally — see contracts §3.5 historical note for the 2026-06-20 removal).

Adding a new capability or new backing class:
  - Append to ``CAPABILITY_MAP`` with the correct ``BackingClass(name, backend)``.
  - The class name must match an existing module under ``moolabs.api``; the
    routing-map unit test asserts this.
  - For the Go generator, ensure the tag is in ``stitch-specs.py``'s
    ``KNOWN_TAG_RENAMES_{SOURCE}`` if it collides with another source's tag.

Adding a new backend:
  - Register in ``SUBDOMAIN_MAP`` with the subdomain prefix.
  - Update ``stitch-specs.py``'s ``SOURCE_RENAMES`` registry to declare which
    schemas/tags need renaming when stitched after BFF.
  - Per-language ``_dx_routing`` modules must stay in sync (cross-language
    parity check, BE Task H).

This file is mirrored manually across Python / TypeScript / Go DX layers.
The automated cross-language parity job (BE Task H) fails the build on drift.
"""

from __future__ import annotations

from typing import NamedTuple


class BackingClass(NamedTuple):
    """One generated API class backing a capability namespace.

    Attributes:
        api_class: The class name as emitted by openapi-generator-cli's
            Python generator (e.g. ``"EventsApi"``). Must match an actual
            module path ``moolabs.api.<snake_case>_api.<api_class>``.
        backend: Which Moolabs service hosts these endpoints — used to look
            up the host via ``SUBDOMAIN_MAP``. Must be one of the keys in
            that map.
    """

    api_class: str
    backend: str


# ── Backend → subdomain ───────────────────────────────────────────────────
#
# Customer's ``base_url`` is the root domain (default ``"moolabs.com"``).
# Each backend gets a fixed subdomain prefix; the SDK derives the full host
# as ``https://{subdomain}.{base_url}`` per call. Customer code never types
# any of these subdomain strings — the entire point of the normalization.
SUBDOMAIN_MAP: dict[str, str] = {
    "bff":   "api",
    "meter": "meter",
    "arc":   "arc",
    # ACUTE — per sdk-cost-capability-acute-backing US-008 (T-11).
    # Drives the cost capability direct to ``acute.{base_url}`` instead of
    # going through BFF's cost-ingest-proxy router. Customer code never
    # types this string; ``derive_host`` reads SUBDOMAIN_MAP to compose
    # ``https://acute.{base_url}`` per call.
    "acute": "acute",
}


# ── Region → ingest-host subdomain ────────────────────────────────────────
#
# Retained for cross-language parity and as forward-compat metadata for
# discovery-returned regional URLs. The SDK no longer composes
# ``https://ingest.{region_code}.{base_url}`` locally — regional URL
# selection is BFF's responsibility (the F2 chain's step 2 discovery).
# When discovery is unavailable or fails, the SDK falls through directly to
# ``meter.{base_url}/api/v1/events`` (see ``_dx_urls.py`` step 4 and
# contracts §3.5 historical note).
#
# Mirrors BFF's ``REGION_INGEST_MAP`` in
# ``services/moolabs-app/bff/app/api/v1/tenant_config.py``. Drift between
# the two would still surface as wrong-region ingest in discovery responses;
# values are kept identical by convention. Update both sides together.
REGION_INGEST_MAP: dict[str, str] = {
    "us-east-1":      "us",
    "us-west-2":      "us",
    "ap-southeast-1": "ap",
    "eu-west-1":      "eu",
}

# Fallback region when the SDK has no other signal (no key-derived region
# marker available today; future Task can swap this for key-payload parsing).
DEFAULT_REGION: str = "us-east-1"


# ── Capability → backing classes ──────────────────────────────────────────
#
# The 11 customer-facing capability namespaces frozen by contracts §3.2.
# ``portal`` is intentionally excluded (UI-only per requirements §8 Q-A
# closure 2026-05-15).
#
# Verified zero method-name collisions across all multi-class capabilities
# (O4 / 2026-05-15, enumerated against moolabs-py@main). Sub-accessor
# fallback (BE §3.2 / G4 bend) stays as a documented contingency for Arc
# when its generated classes land — not needed today.
CAPABILITY_MAP: dict[str, list[BackingClass]] = {
    # Event ingest (F2 fallback chain + G5 in-memory buffer).
    "usage": [
        BackingClass("EventsApi", "meter"),
    ],

    # Customer and subject create, read, and update operations.
    "customers": [
        BackingClass("CustomersApi", "meter"),
        BackingClass("SubjectsApi",  "meter"),
    ],

    # Subscription create, read, and update operations (no delete or cancel).
    "subscriptions": [
        BackingClass("MeterSubscriptionsApi", "meter"),
    ],

    # Feature-access and remaining balance checks.
    "entitlements": [
        BackingClass("EntitlementsApi", "meter"),
    ],

    # Read-only wallet lookup and balance resolution.
    "wallets": [
        BackingClass("WalletsApi", "bff"),
    ],

    # Read-only credit ledger balance and wallet state reads.
    "credits": [
        BackingClass("LedgerApi", "bff"),
    ],

    # AI cost-intelligence ingestion — DIRECT to acute.{base_url}.
    "cost": [
        BackingClass("CostEventsApi", "acute"),
        BackingClass("SdkIngestApi",  "acute"),
    ],
}


# Ordered list of public runtime capabilities for stable iteration.
CAPABILITY_ORDER: list[str] = [
    "usage",
    "customers",
    "subscriptions",
    "entitlements",
    "wallets",
    "credits",
    "cost",
]


# ── Self-consistency invariants (cheap runtime check) ─────────────────────
#
# Run as soon as the module is imported — if a backend referenced by a
# BackingClass is not in SUBDOMAIN_MAP, we fail fast with a clear message
# rather than emit a mysterious AttributeError on a downstream call.
def _validate_routing() -> None:
    valid_backends = set(SUBDOMAIN_MAP.keys())
    cap_set = set(CAPABILITY_MAP.keys())
    order_set = set(CAPABILITY_ORDER)
    if cap_set != order_set:
        missing = cap_set - order_set
        extra = order_set - cap_set
        raise RuntimeError(
            f"CAPABILITY_MAP keys vs CAPABILITY_ORDER drift: "
            f"in_map_not_ordered={sorted(missing)}, "
            f"in_order_not_mapped={sorted(extra)}"
        )
    for capability, classes in CAPABILITY_MAP.items():
        if not classes:
            raise RuntimeError(
                f"capability {capability!r} has no backing classes — every "
                f"namespace must back at least one class"
            )
        for bc in classes:
            if bc.backend not in valid_backends:
                raise RuntimeError(
                    f"capability {capability!r} backing class "
                    f"{bc.api_class!r} declares backend {bc.backend!r} "
                    f"which is not in SUBDOMAIN_MAP (known: "
                    f"{sorted(valid_backends)})"
                )


_validate_routing()
