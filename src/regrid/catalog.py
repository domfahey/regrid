"""Versioned US parcel field definitions; unknown metadata is not a negative claim."""

from __future__ import annotations

from collections.abc import Mapping
from importlib.resources import files
from types import MappingProxyType
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SQLDatatype = Literal[
    "serial primary key",
    "text",
    "boolean",
    "integer",
    "double precision",
    "date",
    "bigint",
    "uuid",
    "timestamp with time zone",
    "numeric",
]


class ParcelField(BaseModel):
    """One immutable documented field; standard fields also appear in Premium."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    datatype: SQLDatatype
    tier: Literal["standard", "premium"]
    description: str = Field(min_length=1)
    documentation_url: str
    queryable: bool | None = None
    source: str | None = None
    standardized: Literal["yes", "no", "some", "not-applicable"] | None = None
    category: str | None = None
    preferred_alternatives: tuple[str, ...] = ()
    units: str | None = None
    aliases: tuple[str, ...] = ()

    @field_validator("units")
    @classmethod
    def nonempty_units(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("units must not be empty or blank")
        return value

    @field_validator("aliases")
    @classmethod
    def nonempty_aliases(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any(not alias.strip() for alias in value):
            raise ValueError("aliases must not contain empty or blank strings")
        return value

    @property
    def coverage_column(self) -> str:
        """Column to inspect in the separately maintained coverage report."""
        return f"{self.name}_pct"


class ParcelCatalog(BaseModel):
    """Snapshot metadata and ordered field entries, validated when loaded."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    version: str
    metadata_reviewed_on: str
    query_documentation_url: str
    country: Literal["us"]
    source: str
    fields: tuple[ParcelField, ...]

    @model_validator(mode="after")
    def unique_names_and_known_alternatives(self) -> ParcelCatalog:
        names = {field.name for field in self.fields}
        if len(names) != len(self.fields):
            raise ValueError("Duplicate parcel field names")
        for field in self.fields:
            if not set(field.preferred_alternatives) <= names:
                raise ValueError("Unknown preferred parcel field")
        return self


AddonSchemaName = Literal["zoning", "building", "address", "enhanced_ownership"]
ADDON_SCHEMAS: tuple[AddonSchemaName, ...] = (
    "zoning",
    "building",
    "address",
    "enhanced_ownership",
)


class AddonField(BaseModel):
    """One immutable field from a public US addon schema snapshot."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    datatype: SQLDatatype
    description: str = Field(min_length=1)


class AddonCatalog(BaseModel):
    """Snapshot metadata and ordered field entries for a US addon schema."""

    model_config = ConfigDict(
        strict=True,
        frozen=True,
        extra="forbid",
        validate_by_name=True,
        validate_by_alias=True,
    )

    schema_name: AddonSchemaName = Field(alias="schema")
    observed_date: str
    country: Literal["us"]
    source: str
    fields: tuple[AddonField, ...]

    @model_validator(mode="after")
    def unique_names(self) -> AddonCatalog:
        names = {field.name for field in self.fields}
        if len(names) != len(self.fields):
            raise ValueError("Duplicate addon field names")
        return self


def load_catalog() -> ParcelCatalog:
    """Load packaged data without a network request or working-directory dependency."""
    return ParcelCatalog.model_validate_json(
        files("regrid").joinpath("data/parcel_fields.json").read_text(encoding="utf-8")
    )


def load_addon_catalog(name: AddonSchemaName) -> AddonCatalog:
    """Load a packaged US addon schema snapshot without any network request."""
    if name not in ADDON_SCHEMAS:
        raise ValueError(f"Unknown addon schema: {name}")
    return AddonCatalog.model_validate_json(
        files("regrid").joinpath("data/" + name + "_fields.json").read_text(encoding="utf-8")
    )


_CATALOG = load_catalog()
CATALOG_VERSION: str = _CATALOG.version
PARCEL_FIELDS: Mapping[str, ParcelField] = MappingProxyType(
    {field.name: field for field in _CATALOG.fields}
)
