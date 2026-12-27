"""Zero-token, zero-parcel-charge drift check across all five public US schemas.

Compares live public ``/schemas/<name>`` definitions against the bundled US parcel
and addon field catalogs. Output contains only status labels, schema names, counts,
and HTTP status codes: never response bodies, URLs, or exception details.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from .catalog import ADDON_SCHEMAS, load_addon_catalog, load_catalog
from .client import RegridClient, RegridDecodeError, RegridError, RegridHTTPError
from .config import ClientSettings
from .models import SchemaField, SchemaResponse
from .requests import safe_validate

SchemaName = Literal["parcel", "zoning", "building", "address", "enhanced_ownership"]
SCHEMA_NAMES: tuple[SchemaName, ...] = ("parcel", *ADDON_SCHEMAS)


@dataclass(frozen=True)
class SchemaDiff:
    """Comparison summary between live schema definitions and a bundled catalog."""

    definitions: int
    missing: tuple[str, ...]
    extra: tuple[str, ...]
    type_differences: tuple[str, ...]

    @property
    def has_drift(self) -> bool:
        return bool(self.missing or self.extra or self.type_differences)

    def summary(self) -> str:
        return (
            f"{self.definitions} definitions; "
            f"{len(self.missing)} missing, "
            f"{len(self.extra)} extra, "
            f"{len(self.type_differences)} type differences"
        )


def expected_datatypes(name: SchemaName) -> dict[str, str]:
    """Return expected field-name to SQL-datatype mapping from the bundled catalog."""
    if name == "parcel":
        return {field.name: field.datatype for field in load_catalog().fields}
    return {field.name: field.datatype for field in load_addon_catalog(name).fields}


def compare_schema(name: SchemaName, definitions: Mapping[str, SchemaField]) -> SchemaDiff:
    """Compare live schema field definitions against the bundled catalog for ``name``."""
    expected = expected_datatypes(name)
    expected_keys = set(expected)
    live_keys = set(definitions)
    missing = tuple(sorted(expected_keys - live_keys))
    extra = tuple(sorted(live_keys - expected_keys))
    type_differences = tuple(
        sorted(
            field_name
            for field_name in expected_keys & live_keys
            if definitions[field_name].type is not None
            and definitions[field_name].type != expected[field_name]
        )
    )
    return SchemaDiff(
        definitions=len(definitions),
        missing=missing,
        extra=extra,
        type_differences=type_differences,
    )


def _check_all(client: RegridClient) -> int:
    failed = False
    for name in SCHEMA_NAMES:
        try:
            schema = SchemaResponse.model_validate(client.schema(name))
            definitions = schema.field_definitions
        except RegridHTTPError as error:
            print(f"FAIL {name}: HTTP {error.status_code}")
            failed = True
            continue
        except RegridDecodeError:
            print(f"FAIL {name}: invalid JSON response")
            failed = True
            continue
        except RegridError:
            print(f"FAIL {name}: transport request failed")
            failed = True
            continue
        except Exception:
            print(f"FAIL {name}: response validation failed")
            failed = True
            continue

        if not definitions:
            print(f"FAIL {name}: no field definitions")
            failed = True
            continue

        try:
            diff = compare_schema(name, definitions)
        except Exception:
            print(f"FAIL {name}: catalog comparison failed")
            failed = True
            continue
        status = "DRIFT" if diff.has_drift else "PASS"
        print(f"{status} {name}: {diff.summary()}")
        if diff.has_drift:
            failed = True
    return 1 if failed else 0


def _build_client(base_url: str | None) -> RegridClient:
    kwargs: dict[str, Any] = {}
    if base_url is not None:
        kwargs["base_url"] = base_url
    return RegridClient(token=None, **kwargs)


def run(client: RegridClient | None = None, *, base_url: str | None = None) -> int:
    """Run the 5-catalog public schema-drift check; exit 0 only when all 5 match."""
    if client is not None and base_url is not None:
        raise ValueError("Pass either client or base_url, not both")
    # Suppress HTTPX debug logging during requests and restore the prior disable level.
    previous_level = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        if client is not None:
            return _check_all(client)
        with _build_client(base_url) as owned:
            return _check_all(owned)
    finally:
        logging.disable(previous_level)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m regrid.schema_check",
        description=(
            "Check all five public US Regrid schemas against bundled catalogs "
            "(zero token, zero parcel charges)."
        ),
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help="Optional HTTPS Regrid API v2 base URL (defaults to https://app.regrid.com/api/v2).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint; never reads .env or REGRID_TOKEN."""
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    if args.base_url is not None:
        try:
            safe_validate(ClientSettings, {"base_url": args.base_url})
        except ValueError:
            print("FAIL schema check: invalid --base-url", file=sys.stderr)
            return 2
    try:
        owned = _build_client(args.base_url)
    except Exception:
        print("FAIL schema check initialization")
        return 1
    with owned:
        return run(owned)


if __name__ == "__main__":
    raise SystemExit(main())
