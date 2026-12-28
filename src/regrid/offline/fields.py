"""Offline US parcel and addon field catalog: explain, search, and validate query filters.

Uses only the standard library, makes no network requests, and never reads credentials.
Accepts compact skill catalogs (references/fields.json, references/*_fields.json)
or packaged SDK catalogs (data/*_fields.json).
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

_MAX_JSON_DEPTH = 1_000
_FIELD_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*", re.ASCII)
_OPERATOR_RE = re.compile(r"[a-z_]+", re.ASCII)

_TEXT: frozenset[str] = frozenset({"eq", "ne", "isnull", "in", "nin", "ilike"})
_ORDERED: frozenset[str] = frozenset(
    {"eq", "ne", "isnull", "in", "nin", "between", "gt", "gte", "lt", "lte", "order"}
)
_BOOLEAN: frozenset[str] = frozenset({"eq", "ne", "isnull"})
_NUMERIC: frozenset[str] = frozenset(
    {"serial primary key", "integer", "bigint", "double precision", "numeric"}
)

SCHEMAS: tuple[str, ...] = ("parcel", "zoning", "building", "address", "enhanced_ownership")
SCHEMA_CHOICES: tuple[str, ...] = (*SCHEMAS, "all")
REF_FILES: dict[str, str] = {
    "parcel": "fields.json",
    "zoning": "zoning_fields.json",
    "building": "building_fields.json",
    "address": "address_fields.json",
    "enhanced_ownership": "enhanced_ownership_fields.json",
}
DATA_FILES: dict[str, str] = {name: f"{name}_fields.json" for name in SCHEMAS}

BASE_KEYS: tuple[str, ...] = ("name", "datatype", "tier", "category", "description")
OPTIONAL_KEYS: tuple[str, ...] = (
    "queryable",
    "standardized",
    "preferred_alternatives",
    "units",
    "aliases",
)
KEYS: tuple[str, ...] = (*BASE_KEYS, *OPTIONAL_KEYS)


def _check_json_depth(value: Any) -> None:
    """Reject deeply nested containers before str() or indented json.dumps()."""
    stack: list[tuple[Any, int]] = [(value, 0)]
    while stack:
        current, depth = stack.pop()
        if depth >= _MAX_JSON_DEPTH:
            raise RecursionError("JSON nesting depth limit exceeded")
        if isinstance(current, dict):
            # JSON converts numeric, boolean and null keys to strings.
            for key in current:
                if not isinstance(key, str) and json.dumps(key, allow_nan=False) in current:
                    raise ValueError("Duplicate JSON object key")
        children = current.values() if isinstance(current, dict) else current
        next_depth = depth + 1
        for item in children:
            if isinstance(item, (dict, list, tuple)):
                stack.append((item, next_depth))


def default_catalog(here: Path | None = None, schema: str = "parcel") -> Path:
    """The skill's ../references/<file>, else the SDK's packaged ../data/<file>."""
    if not isinstance(schema, str) or schema not in REF_FILES:
        raise ValueError(f"Unknown schema: {schema}")
    base = (Path(__file__).resolve().parent if here is None else here).parent
    ref_name = REF_FILES[schema]
    data_name = DATA_FILES[schema]
    for candidate in (base / "references" / ref_name, base / "data" / data_name):
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        f"No field catalog found for schema '{schema}' "
        f"(expected ../references/{ref_name} or ../data/{data_name})"
    )


if TYPE_CHECKING:
    DEFAULT_CATALOG: Path
else:

    def __getattr__(name: str) -> Path:
        if name == "DEFAULT_CATALOG":
            try:
                return default_catalog()
            except FileNotFoundError:
                return Path(__file__).resolve().parent.parent / "references" / "fields.json"
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted({*globals(), "DEFAULT_CATALOG"})


def _compact_entry(entry: dict[str, Any], *, schema_tag: str | None = None) -> dict[str, Any]:
    compact: dict[str, Any] = {}
    if schema_tag is not None:
        compact["schema"] = schema_tag
    for key in BASE_KEYS:
        compact[key] = entry.get(key)
    for key in OPTIONAL_KEYS:
        value = entry.get(key)
        if value is not None and value != []:
            compact[key] = value
    return compact


def load_catalog(path: Path, *, schema_tag: str | None = None) -> list[dict[str, Any]]:
    """Load field definitions, reduced to compact keys (plus populated optional keys) and sorted."""
    document = json.loads(
        Path(path).read_text(encoding="utf-8"), object_pairs_hook=unique_json_object
    )
    entries = document.get("fields") if isinstance(document, dict) else None
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        raise ValueError("Unrecognized field catalog format")
    if not all(isinstance(e.get("name"), str) and e["name"] for e in entries):
        raise ValueError("Each field catalog entry needs a non-empty string name")
    compact = [_compact_entry(entry, schema_tag=schema_tag) for entry in entries]
    return sorted(compact, key=lambda entry: str(entry["name"]))


def load_schema(schema: str = "parcel", *, here: Path | None = None) -> list[dict[str, Any]]:
    """Load one bundled schema catalog, or combine all schemas tagged with their schema name."""
    if schema == "all":
        combined: list[dict[str, Any]] = []
        for name in SCHEMAS:
            path = default_catalog(here, name)
            combined.extend(load_catalog(path, schema_tag=name))
        return sorted(
            combined,
            key=lambda entry: (str(entry["name"]), str(entry.get("schema") or "")),
        )
    if not isinstance(schema, str) or schema not in REF_FILES:
        raise ValueError(f"Unknown schema: {schema}")
    path = (
        default_catalog()
        if (here is None and schema == "parcel")
        else default_catalog(here, schema)
    )
    return load_catalog(path)


def explain(catalog: list[dict[str, Any]], names: list[str]) -> dict[str, Any]:
    """Return the definitions of ``names`` and the names absent from the catalog."""
    by_name: dict[str, list[dict[str, Any]]] = {}
    for entry in catalog:
        by_name.setdefault(entry["name"], []).append(entry)
    found: list[dict[str, Any]] = []
    unknown: list[str] = []
    for name in names:
        matches = by_name.get(name)
        if matches:
            found.extend(matches)
        else:
            unknown.append(name)
    return {"found": found, "unknown": unknown}


def _matches_term(entry: dict[str, Any], needle: str) -> bool:
    if any(
        needle in str(entry.get(key) or "").lower() for key in ("name", "description", "category")
    ):
        return True
    aliases = entry.get("aliases")
    if isinstance(aliases, (list, tuple)):
        return any(needle in str(alias or "").lower() for alias in aliases)
    return False


def search(catalog: list[dict[str, Any]], term: str) -> list[dict[str, Any]]:
    """Return fields whose name, description, category or aliases contain ``term``."""
    needle = term.lower()
    hits = [entry for entry in catalog if _matches_term(entry, needle)]
    return sorted(hits, key=lambda entry: (str(entry["name"]), str(entry.get("schema") or "")))


def _finite_float(value: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Non-finite JSON number")
    return result


def _reject_json_constant(value: str) -> None:
    raise ValueError("Nonstandard JSON number")


def unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON object key")
    return result


def _load_json_object(value: str) -> dict[str, Any]:
    """Load a JSON object string or @file without echoing raw input or retaining context."""
    valid = True
    result: Any = None
    try:
        raw = Path(value[1:]).read_text(encoding="utf-8") if value.startswith("@") else value
        result = json.loads(
            raw,
            parse_float=_finite_float,
            parse_constant=_reject_json_constant,
            object_pairs_hook=unique_json_object,
        )
    except (OSError, ValueError, UnicodeError, RecursionError):
        valid = False
    # Raise outside the except block: __context__ would retain the raw input.
    if not valid:
        raise ValueError("Expected valid JSON or @file containing JSON")
    if not isinstance(result, dict):
        raise ValueError("JSON input must be an object")
    return result


def validate_filter_structure(fields: Any) -> dict[str, dict[str, Any]]:
    """Validate /parcels/query filter structure, ASCII names, depth, finiteness, and UTF-8."""
    if not isinstance(fields, Mapping) or not (1 <= len(fields) <= 4):
        raise ValueError("Invalid Regrid request parameters")
    normalized: dict[str, dict[str, Any]] = {}
    for name, operators in fields.items():
        if not isinstance(name, str) or _FIELD_NAME_RE.fullmatch(name) is None:
            raise ValueError("Invalid Regrid request parameters")
        if not isinstance(operators, Mapping) or not operators:
            raise ValueError("Invalid Regrid request parameters")
        op_map: dict[str, Any] = {}
        for operator, operand in operators.items():
            if not isinstance(operator, str) or _OPERATOR_RE.fullmatch(operator) is None:
                raise ValueError("Invalid Regrid request parameters")
            op_map[operator] = operand
        normalized[name] = op_map
    valid = True
    try:
        _check_json_depth(normalized)
        json.dumps(normalized, allow_nan=False, ensure_ascii=False).encode("utf-8")
    except (TypeError, ValueError, OverflowError, RecursionError, UnicodeError):
        valid = False
    # Raise outside the except block: __context__ must not retain raw input.
    if not valid:
        raise ValueError("Invalid Regrid request parameters")
    return normalized


def _catalog_index(
    catalog: Mapping[str, Mapping[str, Any]] | Sequence[Mapping[str, Any]],
) -> Mapping[str, Mapping[str, Any]]:
    if isinstance(catalog, Mapping):
        return catalog
    if isinstance(catalog, Sequence) and not isinstance(catalog, (str, bytes, bytearray)):
        index: dict[str, Mapping[str, Any]] = {}
        for entry in catalog:
            if not isinstance(entry, Mapping):
                raise ValueError("Unrecognized field catalog format")
            name = entry.get("name")
            if not isinstance(name, str) or not name:
                raise ValueError("Each field catalog entry needs a non-empty string name")
            if name in index:
                raise ValueError("Duplicate field name in catalog")
            index[name] = entry
        return index
    raise ValueError("Unrecognized field catalog format")


def validate_catalog_filters(
    fields: Mapping[str, Mapping[str, Any]],
    *,
    catalog: Mapping[str, Mapping[str, Any]] | Sequence[Mapping[str, Any]],
    country: str = "us",
    allow_unknown: bool = False,
    paging: bool = False,
) -> None:
    """Validate US parcel query filters against a field catalog without echoing filter values."""
    if type(allow_unknown) is not bool or type(paging) is not bool:
        raise ValueError("Catalog validation flags must be booleans")
    if country != "us":
        raise ValueError("The field catalog currently covers US queries only")
    by_name = _catalog_index(catalog)
    for name, filters in fields.items():
        field = by_name.get(name)
        if field is not None and not isinstance(field, Mapping):
            raise ValueError("Unrecognized field catalog format")
        queryable = field.get("queryable") if field is not None else None
        if field is None or queryable is not True:
            if allow_unknown and (field is None or queryable is None):
                continue
            raise ValueError("Field is not queryable in the local catalog")
        datatype = field.get("datatype")
        if not isinstance(datatype, str) or not datatype.strip():
            raise ValueError("Catalog field is missing a valid datatype")
        boolean_like = name in {"usps_vacancy", "rdi"}
        numeric = datatype in _NUMERIC
        ordered = numeric or datatype in {"date", "timestamp with time zone"}
        operators = (
            _BOOLEAN if boolean_like or datatype == "boolean" else (_ORDERED if ordered else _TEXT)
        )
        # Regrid's text table omits these, but its zoning example explicitly supports them.
        if name == "zoning":
            operators = operators | {"between", "order"}
        for operator, value in filters.items():
            if operator not in operators:
                raise ValueError("Operator is not supported for this catalog field")
            if operator == "isnull":
                valid = type(value) is bool
            elif operator == "order":
                valid = isinstance(value, str) and value in {"ASC", "DESC"} and not paging
            else:
                values = value if operator in {"in", "nin", "between"} else [value]
                valid = isinstance(values, (list, tuple)) and bool(values)
                if operator == "between":
                    valid = valid and len(values) == 2
                if valid:
                    for item in values:
                        if numeric:
                            valid = type(item) is int or (
                                type(item) is float and math.isfinite(item)
                            )
                        elif datatype == "boolean":
                            valid = type(item) is bool
                        else:
                            valid = isinstance(item, str)
                        if not valid:
                            break
            if not valid:
                raise ValueError("Invalid value or pagination combination for catalog operator")


def validate_query_filters(
    fields: Any,
    *,
    catalog: Mapping[str, Mapping[str, Any]] | Sequence[Mapping[str, Any]],
    allow_unknown: bool = False,
    paging: bool = False,
) -> dict[str, dict[str, Any]]:
    """Validate US /parcels/query filters structurally, against the catalog, and for paging."""
    if type(paging) is not bool:
        raise ValueError("paging must be a boolean")
    if type(allow_unknown) is not bool:
        raise ValueError("Catalog validation flags must be booleans")
    normalized = validate_filter_structure(fields)
    validate_catalog_filters(
        normalized,
        catalog=catalog,
        country="us",
        allow_unknown=allow_unknown,
        paging=False,
    )
    if paging:
        paging_ok = True
        try:
            validate_catalog_filters(
                normalized,
                catalog=catalog,
                country="us",
                allow_unknown=allow_unknown,
                paging=True,
            )
        except ValueError:
            paging_ok = False
        if not paging_ok or any("order" in operators for operators in normalized.values()):
            raise ValueError("Query filters are incompatible with offset_id paging")
    return normalized


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Explain, search, or validate Regrid US parcel and addon fields offline."
    )
    parser.add_argument(
        "--schema",
        choices=SCHEMA_CHOICES,
        default=None,
        help="Bundled field schema to inspect (default: parcel)",
    )
    parser.add_argument(
        "--catalog",
        default=None,
        help="Catalog JSON file with unique object keys (default: bundled catalog)",
    )
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--schema",
        choices=SCHEMA_CHOICES,
        default=argparse.SUPPRESS,
        help="Bundled field schema to inspect (default: parcel)",
    )
    common.add_argument(
        "--catalog",
        default=argparse.SUPPRESS,
        help="Catalog JSON file with unique object keys (default: bundled catalog)",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    explain_parser = commands.add_parser(
        "explain", parents=[common], help="Show definitions of named fields"
    )
    explain_parser.add_argument("names", nargs="+", metavar="NAME")
    search_parser = commands.add_parser(
        "search", parents=[common], help="Find fields by name, description, category or alias"
    )
    search_parser.add_argument("term")
    validate_parser = commands.add_parser(
        "validate-query",
        parents=[common],
        help="Validate US /parcels/query filters against the parcel field catalog",
    )
    validate_parser.add_argument(
        "--fields",
        required=True,
        help='JSON object or @file: {"field":{"operator":"value"}}',
    )
    validate_parser.add_argument(
        "--allow-unknown-fields",
        action="store_true",
        help="Allow fields absent from the catalog or with null queryability",
    )
    validate_parser.add_argument(
        "--paging",
        action="store_true",
        help="Also check offset_id paging compatibility (rejects order filters)",
    )
    args = parser.parse_args(argv)
    try:
        if args.catalog is not None and args.schema is not None:
            raise ValueError("Cannot combine --catalog with --schema")
        if args.command == "validate-query" and args.schema is not None and args.schema != "parcel":
            raise ValueError("Query validation applies to the US parcel schema only")
        if args.catalog is not None:
            if args.catalog == "":
                raise ValueError("Catalog path cannot be empty")
            catalog = load_catalog(Path(args.catalog))
        else:
            catalog = load_schema(args.schema or "parcel")
    except (OSError, ValueError, RecursionError) as exc:
        print(f"fields: {' '.join(str(exc).split()) or type(exc).__name__}", file=sys.stderr)
        return 1
    try:
        _check_json_depth(catalog)
        if args.command == "explain":
            result: dict[str, Any] = explain(catalog, args.names)
        elif args.command == "search":
            result = {"matches": search(catalog, args.term)}
        else:
            raw_fields = _load_json_object(args.fields)
            validate_query_filters(
                raw_fields,
                catalog=catalog,
                allow_unknown=args.allow_unknown_fields,
                paging=args.paging,
            )
            result = {
                "valid": True,
                "country": "us",
                "paging": args.paging,
                "validate_fields": True,
            }
        text = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False)
        text.encode("utf-8")
        print(text)
    except (ValueError, RecursionError) as exc:
        print(f"fields: {' '.join(str(exc).split()) or type(exc).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
