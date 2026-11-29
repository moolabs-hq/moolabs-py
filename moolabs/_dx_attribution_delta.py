"""Bounded additive storage for one Task 10 signal window."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Optional


_MAX_EXACT_KEYS = 4_999
_OVERFLOW_KEY = ("__other__", "__other__", "__other__")
_RESERVED_CUSTOMER_FEATURE = _OVERFLOW_KEY[:2]


@dataclass(frozen=True, slots=True)
class _AccumulatedDelta:
    customer_external_key: str
    feature_key: str
    route: str
    count: int
    duration_ms_sum: int
    bytes_out_sum: int
    observations: int = 1

    @property
    def key(self) -> tuple[str, str, str]:
        return (
            self.customer_external_key,
            self.feature_key,
            self.route,
        )


def _additive_measure(name: str, value: object, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} must be a non-negative integer")
    return value


class _DeltaAccumulator:
    """Accumulate dimensional deltas while bounding wire cardinality."""

    def __init__(self) -> None:
        self._deltas: dict[tuple[str, str, str], _AccumulatedDelta] = {}
        self._admitted_exact_keys: set[tuple[str, str, str]] = set()
        self._observation_count = 0

    def __len__(self) -> int:
        return len(self._deltas)

    @property
    def observation_count(self) -> int:
        return self._observation_count

    def resolve_key(
        self,
        customer_external_key: str,
        feature_key: str,
        route: str,
    ) -> tuple[str, str, str]:
        key = (customer_external_key, feature_key, route)
        if key[:2] == _RESERVED_CUSTOMER_FEATURE:
            raise ValueError("the __other__ customer/feature pair is reserved")
        if key in self._admitted_exact_keys:
            return key
        if len(self._admitted_exact_keys) < _MAX_EXACT_KEYS:
            return key
        return _OVERFLOW_KEY

    def contains_key(self, key: tuple[str, str, str]) -> bool:
        return key in self._deltas

    def get(self, key: tuple[str, str, str]) -> Optional[_AccumulatedDelta]:
        return self._deltas.get(key)

    def oldest(self) -> Optional[_AccumulatedDelta]:
        return next(iter(self._deltas.values()), None)

    def pop_oldest(self) -> _AccumulatedDelta:
        if not self._deltas:
            raise RuntimeError("cannot pop an empty delta accumulator")
        key = next(iter(self._deltas))
        removed = self._deltas.pop(key)
        self._observation_count -= removed.observations
        return removed

    def register(
        self,
        *,
        customer_external_key: str,
        feature_key: str,
        route: str,
        count: int,
        duration_ms_sum: int,
        bytes_out_sum: int,
        observations: int = 1,
    ) -> _AccumulatedDelta:
        valid_count = _additive_measure("count", count)
        valid_duration = _additive_measure("duration_ms_sum", duration_ms_sum)
        valid_bytes = _additive_measure("bytes_out_sum", bytes_out_sum)
        valid_observations = _additive_measure(
            "observations",
            observations,
            minimum=1,
        )
        key = self.resolve_key(customer_external_key, feature_key, route)
        return self.register_resolved(
            _AccumulatedDelta(
                customer_external_key=key[0],
                feature_key=key[1],
                route=key[2],
                count=valid_count,
                duration_ms_sum=valid_duration,
                bytes_out_sum=valid_bytes,
                observations=valid_observations,
            )
        )

    def register_resolved(self, delta: _AccumulatedDelta) -> _AccumulatedDelta:
        """Add a caller-validated delta after resolving its dimensional key."""
        key = delta.key
        if key != _OVERFLOW_KEY:
            if key[:2] == _RESERVED_CUSTOMER_FEATURE:
                raise ValueError("the __other__ customer/feature pair is reserved")
            self._admitted_exact_keys.add(key)

        current = self._deltas.get(key)
        if current is None:
            accumulated = delta
        else:
            accumulated = replace(
                current,
                count=current.count + delta.count,
                duration_ms_sum=current.duration_ms_sum + delta.duration_ms_sum,
                bytes_out_sum=current.bytes_out_sum + delta.bytes_out_sum,
                observations=current.observations + delta.observations,
            )
        self._deltas[key] = accumulated
        self._observation_count += delta.observations
        return accumulated

    def snapshot(self) -> tuple[_AccumulatedDelta, ...]:
        return tuple(self._deltas.values())
