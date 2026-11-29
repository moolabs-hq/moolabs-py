"""Shared Pydantic v2 base models for generated Moolabs SDK models."""

from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, RootModel

_T = TypeVar("_T", bound="MoolabsBaseModel")
_RT = TypeVar("_RT", bound="MoolabsRootModel[Any]")
_InnerT = TypeVar("_InnerT")


class MoolabsBaseModel(BaseModel):
    """Base model preserving alias compatibility and from_dict/to_dict helpers."""

    model_config = ConfigDict(
        populate_by_name=True,
        protected_namespaces=(),
        use_enum_values=True,
        extra="ignore",
    )

    @classmethod
    def from_dict(cls: type[_T], obj: dict[str, Any] | None) -> _T | None:
        """Create a model instance from a dictionary."""
        if obj is None:
            return None
        return cls.model_validate(obj)

    def to_dict(self) -> dict[str, Any]:
        """Serialize the model to a JSON-compatible dictionary."""
        return self.model_dump(by_alias=True, exclude_none=True, mode="json")

    def to_json(self) -> str:
        """Serialize the model to a JSON string."""
        return self.model_dump_json(by_alias=True, exclude_none=True)


class MoolabsRootModel(RootModel[_InnerT], Generic[_InnerT]):
    """RootModel subclass providing from_dict/to_dict/to_json parity."""

    @classmethod
    def from_dict(cls: type[_RT], obj: Any) -> _RT | None:
        """Create a root model instance from a raw Python value."""
        if obj is None:
            return None
        return cls.model_validate(obj)

    def to_dict(self) -> Any:
        """Serialize the root model to JSON-compatible Python data."""
        return self.model_dump(by_alias=True, exclude_none=True, mode="json")

    def to_json(self) -> str:
        """Serialize the root model to a JSON string."""
        return self.model_dump_json(by_alias=True, exclude_none=True)
