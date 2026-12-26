"""Opt-in checks against the versioned US field catalog; no network access."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from .catalog import PARCEL_FIELDS
from .offline.fields import validate_catalog_filters as _validate_catalog_filters

_CATALOG_INDEX: Mapping[str, Mapping[str, Any]] = MappingProxyType(
    {
        name: MappingProxyType(
            {
                "name": field.name,
                "datatype": field.datatype,
                "queryable": field.queryable,
            }
        )
        for name, field in PARCEL_FIELDS.items()
    }
)


def validate_catalog_filters(
    fields: Mapping[str, Mapping[str, Any]],
    *,
    country: str,
    allow_unknown: bool,
    paging: bool,
) -> None:
    """Validate known filters without echoing potentially sensitive filter values.

    The escape hatch permits fields whose queryability is unknown to this
    snapshot. Explicitly nonqueryable fields still fail. Existing structural
    validation (including the four-field maximum) always runs first.
    """
    _validate_catalog_filters(
        fields,
        catalog=_CATALOG_INDEX,
        country=country,
        allow_unknown=allow_unknown,
        paging=paging,
    )
