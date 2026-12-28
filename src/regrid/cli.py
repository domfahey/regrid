"""Command line access to the synchronous Regrid SDK."""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import UTC, datetime
from importlib.resources import as_file, files
from pathlib import Path
from typing import Any

from .client import RegridClient, RegridError
from .endpoints import validate_query_offline
from .offline import fields as parcel_fields
from .offline import freshness as county_freshness
from .offline import map as parcel_map
from .paging import (
    PAGING_ERR_INCOMPATIBLE_QUERY,
    PAGING_ERR_INVALID_BOUNDS,
    PAGING_ERR_OFFSET_ID_CONFLICT,
    PAGING_ERR_POST_POINT,
    PAGING_ERR_RETURN_COUNT,
    PAGING_ERR_RETURN_PARCELS,
    PagingError,
    paged_search,
    partial_paged_result,
)


def _max_age_days(value: str) -> float:
    try:
        return county_freshness.check_max_age_days(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"must be a finite number between 0 and {county_freshness.MAX_AGE_DAYS_LIMIT}"
        ) from None


def _finite_float(value: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Non-finite JSON number")
    return result


def _reject_json_constant(value: str) -> None:
    raise ValueError("Nonstandard JSON number")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON object key")
    return result


def _object(value: str) -> dict[str, Any]:
    """Load an object without including possibly sensitive input in errors."""
    valid = True
    result: Any = None
    try:
        raw = Path(value[1:]).read_text(encoding="utf-8") if value.startswith("@") else value
        result = json.loads(
            raw,
            parse_float=_finite_float,
            parse_constant=_reject_json_constant,
            object_pairs_hook=_unique_object,
        )
    except (OSError, ValueError, UnicodeError, RecursionError):
        valid = False
    # Raise outside the except block: __context__ would retain the raw input.
    if not valid:
        raise ValueError("Expected valid JSON or @file containing JSON")
    if not isinstance(result, dict):
        raise ValueError("JSON input must be an object")
    return result


_MAX_JSON_DEPTH = 1_000


def _dumps_indented(value: Any, *, ensure_ascii: bool = False) -> str:
    """Serialize indented JSON while capping container depth against O(depth^2) expansion."""
    stack: list[tuple[Any, int]] = [(value, 0)] if isinstance(value, (dict, list, tuple)) else []
    while stack:
        current, depth = stack.pop()
        if depth >= _MAX_JSON_DEPTH:
            raise RecursionError("JSON nesting depth limit exceeded")
        children = current.values() if isinstance(current, dict) else current
        next_depth = depth + 1
        for item in children:
            if isinstance(item, (dict, list, tuple)):
                stack.append((item, next_depth))
    text = json.dumps(value, indent=2, ensure_ascii=ensure_ascii, allow_nan=False)
    valid_utf8 = True
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        valid_utf8 = False
    # Raise outside the except block: __context__ would retain the serialized payload.
    if not valid_utf8:
        raise ValueError("Output contains characters that cannot be encoded as UTF-8")
    return text


def _print_json(value: Any) -> None:
    """Print indented JSON to stdout, falling back to ASCII escapes on narrow codepages."""
    text = _dumps_indented(value, ensure_ascii=False)
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        text.encode(encoding)
    except (UnicodeEncodeError, LookupError):
        text = _dumps_indented(value, ensure_ascii=True)
    print(text)


def _run_map(args: dict[str, Any]) -> None:
    if not args["response"]:
        raise ValueError("Response path cannot be empty")
    if not args["output"]:
        raise ValueError("Output path cannot be empty")
    neighbours = args["neighbours"]
    if neighbours is not None and not neighbours:
        raise ValueError("Neighbours path cannot be empty")
    summary = parcel_map.render(
        Path(args["response"]),
        Path(args["output"]),
        index=args["feature"],
        all_candidates=args["all_candidates"],
        retrieved_at=args["retrieved_at"],
        replace=args["replace"],
        neighbours_path=Path(neighbours) if neighbours is not None else None,
    )
    _print_json(summary)


def _run_export(args: dict[str, Any]) -> None:
    if not args["response"]:
        raise ValueError("Response path cannot be empty")
    if args["csv"] is not None and not args["csv"]:
        raise ValueError("Output path cannot be empty")
    if args["geojson"] is not None and not args["geojson"]:
        raise ValueError("Output path cannot be empty")
    summary = parcel_map.export(
        Path(args["response"]),
        csv_path=Path(args["csv"]) if args["csv"] is not None else None,
        geojson_path=Path(args["geojson"]) if args["geojson"] is not None else None,
        all_fields=args["all_fields"],
        replace=args["replace"],
    )
    _print_json(summary)


def _run_merge(args: dict[str, Any]) -> None:
    summary = parcel_map.merge_responses(
        args["inputs"],
        args["output"],
        replace=args["replace"],
    )
    _print_json(summary)


_VALIDATE_QUERY_RESERVED: frozenset[str] = frozenset(
    {"fields", "country", "paging", "validate_fields", "allow_unknown_fields", "max_limit"}
)


def _run_validate_query(args: dict[str, Any]) -> None:
    fields = _object(args["fields"])
    options = _object(args["options"])
    if options.keys() & _VALIDATE_QUERY_RESERVED:
        raise ValueError("Invalid Regrid request parameters")
    validate_query_offline(
        fields,
        country=args["country"],
        paging=args["paging"],
        validate_fields=args["validate_fields"],
        allow_unknown_fields=args["allow_unknown_fields"],
        **options,
    )
    _print_json(
        {
            "valid": True,
            "country": args["country"],
            "paging": args["paging"],
            "validate_fields": args["validate_fields"],
        }
    )


def _load_packaged_schema(schema: str) -> list[dict[str, Any]]:
    if schema == "all":
        combined: list[dict[str, Any]] = []
        for name in parcel_fields.SCHEMAS:
            resource = files("regrid").joinpath(f"data/{parcel_fields.DATA_FILES[name]}")
            with as_file(resource) as catalog_path:
                combined.extend(parcel_fields.load_catalog(catalog_path, schema_tag=name))
        return sorted(
            combined,
            key=lambda entry: (str(entry["name"]), str(entry.get("schema") or "")),
        )
    resource = files("regrid").joinpath(f"data/{parcel_fields.DATA_FILES[schema]}")
    with as_file(resource) as catalog_path:
        return parcel_fields.load_catalog(catalog_path)


def _run_fields(args: dict[str, Any]) -> None:
    catalog = _load_packaged_schema(args["schema"])
    if args["action"] == "explain":
        result: dict[str, Any] = parcel_fields.explain(catalog, args["names"])
    else:
        result = {"matches": parcel_fields.search(catalog, args["term"])}
    _print_json(result)


def _client(args: dict[str, Any]) -> RegridClient:
    """Build the client from global options; the token comes only from REGRID_TOKEN."""
    return RegridClient(
        token=(os.environ.get("REGRID_TOKEN") or "").strip() or None,
        timeout=args["timeout"],
        base_url=args["base_url"],
        tiles_base_url=args["tiles_base_url"],
    )


def _error_message(exc: Exception, *, os_error: str, type_error: str) -> str:
    """One credential-free line: SDK messages verbatim, local errors fixed or whitespace-folded."""
    if isinstance(exc, RegridError):
        return str(exc)
    if isinstance(exc, RecursionError):
        return "Response or input is nested too deeply"
    if isinstance(exc, OSError):
        return os_error
    if isinstance(exc, TypeError):
        return type_error
    return " ".join(str(exc).split())


def _save_json(path: Path, text: str, *, replace: bool) -> None:
    """Write atomically (umask-respecting, never following a symlink at ``path``)."""
    parcel_map.write_atomic_bytes(path, text.encode("utf-8"), replace=replace)


def _subject_feature(result: Any) -> Any:
    """The single parcel feature of a response, or None when absent or ambiguous."""
    try:
        features = parcel_map.load_features(result)
    except ValueError:
        return None
    return features[0] if len(features) == 1 else None


def _subject_point(subject: Any) -> list[float] | None:
    """The subject's in-US (lat, lon), or None."""
    return parcel_map.fallback_point(subject) if isinstance(subject, dict) else None


def _subject_mappable(subject: Any) -> bool:
    if not isinstance(subject, dict):
        return False
    try:
        parcel_map.check_mappable(subject)
    except parcel_map.MapError:
        return False
    return True


def _address_map(
    args: dict[str, Any], sent: list[int], saved: list[Path], notes: list[str]
) -> None:
    output = parcel_map.check_output_path(
        args["output"], check_exists=False, dir_error=f"{args['output']} is a directory"
    )
    if args["save_response"] is not None:
        response_path = parcel_map.check_output_path(
            args["save_response"],
            check_exists=False,
            dir_error=f"{args['save_response']} is a directory",
        )
    else:
        response_path = output.with_suffix(".json")
    neighbours_path = (
        output.with_name(f"{output.stem}.neighbours.json") if args["neighbours"] else None
    )
    replace = args["replace"]
    targets = [response_path, output] + ([neighbours_path] if neighbours_path is not None else [])
    if len({parcel_map.same_file_key(target) for target in targets}) != len(targets):
        raise ValueError("Saved response and map output must be different files")
    for target in targets:
        parcel_map.check_output_path(
            target,
            replace=replace,
            dir_error=f"{target} is a directory",
            exists_error=f"{target} exists; pass --replace to overwrite it",
        )
    options: dict[str, Any] = {
        "limit": 1,
        "return_parcels": True,
        "return_stacked": False,
        "return_zoning": False,
        "return_matched_buildings": False,
        "return_matched_addresses": False,
        "return_enhanced_ownership": False,
    }
    if args["path"] is not None:
        options["path"] = args["path"]
    with _client(args) as client:
        neighbours_file: Path | None = None
        try:
            result = client.address(args["address"], **options)
            body = _dumps_indented(result) + "\n"
            _save_json(response_path, body, replace=replace)
            saved.append(response_path)
            if neighbours_path is not None:
                subject = _subject_feature(result)
                point = _subject_point(subject)
                if point is None:
                    if subject is not None:
                        notes.append("neighbours skipped: subject has no coordinates")
                elif not _subject_mappable(subject):
                    notes.append("neighbours skipped: subject is not mappable")
                else:
                    try:
                        around = client.point(
                            lat=point[0],
                            lon=point[1],
                            radius=100,
                            limit=25,
                            return_geometry=True,
                            return_parcels=True,
                            return_stacked=False,
                            return_zoning=False,
                            return_matched_buildings=False,
                            return_matched_addresses=False,
                            return_enhanced_ownership=False,
                        )
                    except RegridError:
                        notes.append("neighbours skipped: request failed")
                    else:
                        text = _dumps_indented(around) + "\n"
                        _save_json(neighbours_path, text, replace=replace)
                        neighbours_file = neighbours_path
                        saved.append(neighbours_path)
        finally:
            sent.append(client.request_count)
    retrieved_at = args["retrieved_at"] or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    summary = parcel_map.render(
        response_path,
        output,
        retrieved_at=retrieved_at,
        replace=replace,
        neighbours_path=neighbours_file,
    )
    _print_json(
        {
            "response": str(response_path),
            **({"neighbours_response": str(neighbours_file)} if neighbours_file else {}),
            **summary,
        }
    )


def _run_address_map(args: dict[str, Any]) -> int:
    sent: list[int] = []
    saved: list[Path] = []
    notes: list[str] = []
    message = None
    try:
        _address_map(args, sent, saved, notes)
    except (
        RegridError,
        ValueError,
        TypeError,
        OSError,
        RecursionError,
    ) as exc:  # MapError is a ValueError
        message = _error_message(
            exc, os_error="Could not write output file", type_error="Invalid input or output file"
        )
    print(f"regrid: requests made: {sent[0] if sent else 0}", file=sys.stderr)
    for note in notes:
        print(f"regrid: {note}", file=sys.stderr)
    if message is not None and saved:
        print(f"regrid: response saved to {saved[0]}", file=sys.stderr)
        if len(saved) > 1:
            print(f"regrid: neighbours saved to {saved[1]}", file=sys.stderr)
    if message is not None:
        print(f"regrid: {message}", file=sys.stderr)
        return 1
    return 0


_CLI_PAGING_MESSAGES = {
    PAGING_ERR_INVALID_BOUNDS: (
        "--max-records requires a positive count and an integer limit in --options"
    ),
    PAGING_ERR_POST_POINT: "--max-records is not supported for POST point searches",
    PAGING_ERR_OFFSET_ID_CONFLICT: "--max-records conflicts with offset_id",
    PAGING_ERR_RETURN_COUNT: "--max-records conflicts with return_count",
    PAGING_ERR_RETURN_PARCELS: "--max-records conflicts with return_parcels=false",
    PAGING_ERR_INCOMPATIBLE_QUERY: "--max-records is incompatible with these query filters",
}


def _cli_paging_note(message: str) -> None:
    print(f"regrid: {message}", file=sys.stderr)


def _paged_search(
    client: RegridClient,
    command: Any,
    args: dict[str, Any],
    options: dict[str, Any],
    total: int,
    progress: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Delegate CLI --max-records pagination to the SDK bounded pager."""
    limit = options.get("limit")
    if type(limit) is not int:
        raise PagingError(
            "paged_search requires positive integer max_records and limit",
            code=PAGING_ERR_INVALID_BOUNDS,
        )
    return paged_search(
        client,
        command,
        max_records=total,
        limit=limit,
        args=args,
        options=options,
        progress=progress,
        on_note=_cli_paging_note,
    )


def _freshness(args: dict[str, Any], sent: list[int]) -> None:
    county = county_freshness.county_path(args["path"])
    if args["cache"] is not None:
        if not args["cache"]:
            raise ValueError("Cache path cannot be empty")
        cache_path = Path(args["cache"])
    else:
        cache_path = county_freshness.default_cache_path()
    base_url = args["base_url"]
    cached = None if args["refresh"] else county_freshness.read_cache(cache_path, base_url)
    max_age = args["max_age_days"]
    if cached is not None and county_freshness.is_stale(cached[0], max_age):
        print(f"regrid: cached verse is older than {max_age:g} days; refetching", file=sys.stderr)
        cached = None
    if cached is not None:
        (retrieved_at, verse), state = cached, "hit"
    else:
        # Only the managed default may replace a corrupt file. A new explicit path
        # must still be absent at publication, even if the request takes a while.
        managed = args["cache"] is None
        replace = managed or os.path.lexists(cache_path)
        protected = (
            not managed and replace and not county_freshness.is_replaceable_cache(cache_path)
        )
        with _client(args) as client:
            try:
                verse = client.verse(return_geometry=False)
            finally:
                sent.append(client.request_count)
        if not county_freshness.is_verse_response(verse):
            raise ValueError("Invalid verse response")
        retrieved_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        state = "miss"
        try:
            if protected:
                raise county_freshness.CacheConflictError
            county_freshness.write_cache(
                cache_path, retrieved_at, verse, base_url, replace=replace, managed=managed
            )
        except county_freshness.CacheConflictError:
            print(
                "regrid: warning: --cache file is not a verse cache; not overwritten",
                file=sys.stderr,
            )
        except (OSError, ValueError, RecursionError):
            print("regrid: warning: verse cache not saved", file=sys.stderr)
    try:
        dates = county_freshness.county_dates(verse, county)
    except county_freshness.FreshnessError as exc:
        if state == "hit":
            raise ValueError(
                "County not found in cached verse response; use --refresh to refetch"
            ) from exc
        raise
    _print_json({**dates, "verse_retrieved_at": retrieved_at, "cache": state})


def _run_freshness(args: dict[str, Any]) -> int:
    sent: list[int] = []
    message = None
    try:
        _freshness(args, sent)
    except (RegridError, ValueError, TypeError, OSError, RecursionError) as exc:
        message = _error_message(
            exc,
            os_error="Could not read or write the verse cache",
            type_error="Invalid verse response",
        )
    print(f"regrid: requests made: {sent[0] if sent else 0}", file=sys.stderr)
    if message is not None:
        print(f"regrid: {message}", file=sys.stderr)
        return 1
    return 0


# Commands that run locally: no token, no HTTP client.
_OFFLINE = {
    "map": _run_map,
    "fields": _run_fields,
    "export": _run_export,
    "merge": _run_merge,
    "validate-query": _run_validate_query,
}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Regrid API CLI. Authentication uses REGRID_TOKEN; schemas are public."
    )
    parser.add_argument("--timeout", type=float, default=30, help="Request timeout in seconds")
    parser.add_argument(
        "--base-url", default="https://app.regrid.com/api/v2", help="HTTPS API base URL"
    )
    parser.add_argument(
        "--tiles-base-url", default="https://tiles.regrid.com", help="HTTPS tiles base URL"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    offline = commands.add_parser(
        "map",
        help="Render a saved parcel response as an offline satellite map (no API call)",
        description="Render a saved parcel response as a self-contained satellite map HTML file.",
    )
    offline.add_argument("response", help="Saved parcel response JSON file")
    offline.add_argument("output", help="Destination HTML file")
    offline.add_argument("--feature", type=int, metavar="N", help="Zero-based feature index")
    offline.add_argument("--all-candidates", action="store_true", help="Map every feature")
    offline.add_argument("--retrieved-at", metavar="ISO", help="Retrieval timestamp to display")
    offline.add_argument("--neighbours", metavar="FILE", help="Saved neighbouring parcels response")
    offline.add_argument("--replace", action="store_true", help="Overwrite an existing output")
    export = commands.add_parser(
        "export",
        help="Export a saved parcel response to CSV and/or GeoJSON (offline, no API call)",
        description="Write core parcel columns as CSV and/or a GeoJSON FeatureCollection.",
    )
    export.add_argument("response", help="Saved parcel response JSON file")
    export.add_argument("--csv", metavar="FILE", help="Destination CSV file")
    export.add_argument("--geojson", metavar="FILE", help="Destination GeoJSON file")
    export.add_argument("--all-fields", action="store_true", help="Append every other field")
    export.add_argument("--replace", action="store_true", help="Overwrite existing outputs")
    merge = commands.add_parser(
        "merge",
        help="Merge saved parcel responses into one JSON file (offline, no API call)",
        description="Merge saved parcel response JSON files into one deduplicated JSON file.",
    )
    merge.add_argument(
        "inputs", nargs="+", metavar="INPUT", help="Saved parcel response JSON files"
    )
    merge.add_argument(
        "--output", required=True, metavar="FILE", help="Destination merged JSON file"
    )
    merge.add_argument("--replace", action="store_true", help="Overwrite an existing output")
    validate_query = commands.add_parser(
        "validate-query",
        help="Validate query filters and options locally (offline, no API call)",
        description="Validate /parcels/query fields and options offline without sending a request.",
    )
    validate_query.add_argument(
        "--fields",
        required=True,
        help='JSON object or @file: {"field":{"operator":"value"}}',
    )
    validate_query.add_argument(
        "--options",
        default="{}",
        help=(
            "SDK keyword options as JSON object or @file; e.g. "
            '\'{"limit":5,"return_geometry":true}\'. Endpoint-specific validation applies.'
        ),
    )
    validate_query.add_argument(
        "--validate-fields",
        action="store_true",
        help="Validate against the US field catalog",
    )
    validate_query.add_argument(
        "--allow-unknown-fields",
        action="store_true",
        help="Allow fields absent from the queryability snapshot",
    )
    validate_query.add_argument(
        "--paging",
        action="store_true",
        help="Also check offset_id paging compatibility (rejects order filters)",
    )
    validate_query.add_argument("--country", choices=("us", "ca"), default="us")
    field_catalog = commands.add_parser(
        "fields",
        help="Explain or search US parcel and addon field definitions (offline, no API call)",
        description=(
            "Explain or search the packaged US parcel and addon field catalogs without any API call."
        ),
    )
    field_catalog.add_argument(
        "--schema",
        choices=parcel_fields.SCHEMA_CHOICES,
        default="parcel",
        help="Bundled field schema to inspect (default: parcel)",
    )
    field_actions = field_catalog.add_subparsers(dest="action", required=True)
    field_explain = field_actions.add_parser("explain", help="Show definitions of named fields")
    field_explain.add_argument(
        "--schema",
        choices=parcel_fields.SCHEMA_CHOICES,
        default=argparse.SUPPRESS,
        help="Bundled field schema to inspect (default: parcel)",
    )
    field_explain.add_argument("names", nargs="+", metavar="NAME")
    field_search = field_actions.add_parser(
        "search", help="Find fields by name, description, category or alias"
    )
    field_search.add_argument(
        "--schema",
        choices=parcel_fields.SCHEMA_CHOICES,
        default=argparse.SUPPRESS,
        help="Bundled field schema to inspect (default: parcel)",
    )
    field_search.add_argument("term")
    freshness = commands.add_parser(
        "freshness",
        help="Show a county's published data dates from /verse (cached)",
        description="Report county data dates from a cached /verse response; dates only.",
    )
    freshness.add_argument("--path", required=True, help="Regrid path, e.g. /us/nj/camden")
    freshness.add_argument("--cache", metavar="FILE", help="Verse cache file")
    freshness.add_argument("--refresh", action="store_true", help="Ignore the cache and refetch")
    freshness.add_argument(
        "--max-age-days",
        type=_max_age_days,
        default=30,
        metavar="N",
        help="Refetch a cache older than N days (default 30)",
    )
    address_map = commands.add_parser(
        "address-map",
        help=(
            "Look up one address (one API request; two with --neighbours) "
            "and render it as an offline satellite map"
        ),
        description="Make one address lookup, save the response, and render a satellite map.",
    )
    address_map.add_argument("address")
    address_map.add_argument("output", help="Destination HTML file")
    address_map.add_argument("--path", help="Regrid path scope, e.g. /us/nj/camden")
    address_map.add_argument("--save-response", metavar="FILE", help="Response JSON destination")
    address_map.add_argument("--retrieved-at", metavar="ISO", help="Retrieval timestamp to show")
    address_map.add_argument(
        "--neighbours",
        action="store_true",
        help="Also fetch neighbouring parcels (one extra request, up to 25 records)",
    )
    address_map.add_argument("--replace", action="store_true", help="Overwrite existing outputs")
    option_commands = {
        "point",
        "area",
        "address",
        "apn",
        "owner",
        "query",
        "parcel",
        "parcel-path",
        "schema",
        "verse",
        "usage",
    }
    country_commands = option_commands - {"schema"} | {"typeahead"}
    # Each example is accepted by its own command; the allowlists differ per endpoint.
    option_examples = {
        "point": '{"limit":5,"return_geometry":true}',
        "area": '{"limit":5,"return_geometry":true}',
        "query": '{"limit":5,"return_geometry":true}',
        "address": '{"limit":5}',
        "apn": '{"limit":5}',
        "owner": '{"limit":5}',
        "parcel": '{"return_stacked":true}',
        "parcel-path": '{"return_stacked":true}',
        "verse": '{"return_geometry":true}',
        "usage": '{"begin_date":"2026-01-01"}',
        "schema": '{"premium_only":true}',
    }
    descriptions = {
        "point": "Find parcels by coordinates or Point/MultiPoint GeoJSON",
        "area": "Find parcels intersecting GeoJSON geometry",
        "address": "Find parcels by street address",
        "apn": "Find parcels by assessor parcel number (APN)",
        "owner": "Find parcels by owner name",
        "query": 'Query 1-4 fields: --fields \'{"geoid":{"eq":"48113"}}\'',
        "parcel": "Fetch one parcel by Regrid ID (ll_uuid)",
        "parcel-path": "Fetch one parcel by Regrid path",
        "typeahead": "Suggest addresses (Enterprise token)",
        "client-token-typeahead": "Issue a temporary typeahead-only client token (exp in seconds)",
        "schema": "Fetch public schema: parcel, building, address, enhanced_ownership, zoning, ca",
        "verse": "Fetch the raw /verse county/area source list",
        "usage": "Show token usage",
        "report": "Submit a data issue report (creates an external report)",
        "tilejson": "Fetch TileJSON for parcel tiles",
        "tile": "Download binary tile to a file",
        "grid": "Fetch UTFGrid JSON using raster TileJSON metadata",
    }
    for name in (
        "point",
        "area",
        "address",
        "apn",
        "owner",
        "query",
        "parcel",
        "parcel-path",
        "typeahead",
        "client-token-typeahead",
        "schema",
        "verse",
        "usage",
        "report",
        "tilejson",
        "tile",
        "grid",
    ):
        sub = commands.add_parser(
            name, help=descriptions.get(name, name), description=descriptions.get(name)
        )
        if name in option_commands:
            sub.add_argument(
                "--options",
                default="{}",
                help=(
                    "SDK keyword options as JSON object or @file; e.g. "
                    f"'{option_examples[name]}'. Endpoint-specific validation applies."
                ),
            )
        if name in country_commands:
            sub.add_argument("--country", choices=["us", "ca"], default="us")
        if name in {"point", "area"}:
            sub.add_argument(
                "--geojson", required=name == "area", help="GeoJSON object as JSON string or @file"
            )
            sub.add_argument("--method", choices=["GET", "POST"], default="GET")
        if name in {"point", "area", "query"}:
            sub.add_argument(
                "--max-records",
                type=int,
                help="Follow offset_id cursors for up to N records; requires limit in --options",
            )
        if name == "point":
            sub.add_argument("--lat", type=float)
            sub.add_argument("--lon", type=float)
        positional = {
            "address": "query",
            "apn": "parcelnumb",
            "owner": "owner",
            "parcel": "ll_uuid",
            "parcel-path": "path",
            "typeahead": "query",
        }
        if name in positional:
            sub.add_argument(positional[name])
        if name == "query":
            sub.add_argument(
                "--validate-fields",
                action="store_true",
                help="Validate against the US field catalog",
            )
            sub.add_argument(
                "--allow-unknown-fields",
                action="store_true",
                help="Allow fields absent from the queryability snapshot",
            )
            sub.add_argument(
                "--fields",
                required=True,
                help='JSON object or @file: {"field":{"operator":"value"}}',
            )
        if name == "schema":
            sub.add_argument(
                "name",
                nargs="?",
                default="parcel",
                choices=["parcel", "building", "address", "enhanced_ownership", "zoning", "ca"],
            )
        if name == "client-token-typeahead":
            sub.add_argument("--exp", type=float, help="Token lifetime in seconds")
        if name == "usage":
            sub.add_argument(
                "--detailed", action="store_true", help="Include per-endpoint usage detail"
            )
        if name == "report":
            for field in ("comment", "path", "ll-uuid"):
                sub.add_argument("--" + field)
            details = sub.add_mutually_exclusive_group()
            details.add_argument("--details", help="Details JSON object or @file")
            details.add_argument("--details-text", help="Plain text report details")
        if name in {"tile", "tilejson"}:
            sub.add_argument("--format", choices=["mvt", "png"], default="mvt")
        if name in {"tile", "grid"}:
            for field in ("z", "x", "y"):
                sub.add_argument(field, type=int)
        if name == "grid":
            sub.add_argument("--metadata", help="Raster TileJSON object as JSON or @file")
        if name == "tile":
            sub.add_argument("--retina", action="store_true")
            sub.add_argument("--output", required=True, help="Destination for binary tile bytes")
            sub.add_argument("--replace", action="store_true", help="Overwrite an existing output")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the CLI and return its process exit status."""
    parser = _parser()
    try:
        args = vars(parser.parse_args(argv))
    except SystemExit as exc:
        return int(exc.code or 0)
    raw_command = args.pop("command")
    offline_handler = _OFFLINE.get(raw_command)
    if offline_handler is not None:
        try:
            offline_handler(args)
        except (ValueError, OSError, RecursionError) as exc:  # MapError & QueryPagingError
            message = (
                "Response or input is nested too deeply"
                if isinstance(exc, RecursionError)
                else " ".join(str(exc).split())
            )
            print(f"regrid: {message}", file=sys.stderr)
            return 1
        return 0
    command = raw_command.replace("-", "_")
    if command == "freshness":
        return _run_freshness(args)
    if command == "address_map":
        return _run_address_map(args)
    timeout = args.pop("timeout")
    base_url = args.pop("base_url")
    tiles_base_url = args.pop("tiles_base_url")
    output = args.pop("output", None)
    replace = args.pop("replace", False)
    max_records = args.pop("max_records", None)
    count = 0
    progress: dict[str, Any] = {}
    try:
        output_path = (
            parcel_map.check_output_path(output, replace=replace) if output is not None else None
        )
        options = _object(args.pop("options", "{}"))
        for name in ("geojson", "fields", "details", "metadata"):
            if args.get(name) is not None:
                args[name] = _object(args[name])
        details_text = args.pop("details_text", None)
        if details_text is not None:
            args["details"] = details_text
        if options.keys() & args.keys():
            raise ValueError("--options conflicts with an explicit command argument")
        with _client(
            {"timeout": timeout, "base_url": base_url, "tiles_base_url": tiles_base_url}
        ) as client:
            try:
                if max_records is None:
                    result = getattr(client, command)(**args, **options)
                else:
                    result = _paged_search(client, command, args, options, max_records, progress)
            finally:
                count = client.request_count
        if output_path is not None:
            parcel_map.write_atomic_bytes(output_path, result, replace=replace)
        else:
            _print_json(result)
    except (RegridError, ValueError, TypeError, OSError, RecursionError) as exc:
        # SDK messages are sanitized; local messages may contain supplied option names/paths.
        generic = "Invalid input or output file"
        if isinstance(exc, (RegridError, PagingError, parcel_map.MapError, RecursionError)):
            message = _error_message(exc, os_error=generic, type_error=generic)
            if isinstance(exc, PagingError) and exc.code is not None:
                message = _CLI_PAGING_MESSAGES.get(exc.code, message)
        else:
            message = generic
        if isinstance(exc, (RegridError, PagingError)) and progress.get("pages"):
            partial = partial_paged_result(progress, on_note=_cli_paging_note)
            try:
                _print_json(partial)
            except (ValueError, RecursionError, OSError):
                pass
        print(f"regrid: {message}", file=sys.stderr)
        print(f"regrid: requests made: {count}", file=sys.stderr)
        return 1
    print(f"regrid: requests made: {count}", file=sys.stderr)
    return 0
