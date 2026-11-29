"""Opt-in bounded cursor pagination for US parcel searches."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any, Literal

from pydantic import ValidationError

from .client import RegridClient, RegridDecodeError
from .config import validate_limit
from .endpoints import QueryPagingError
from .models import ParcelSearchResponse, parse_parcel_response
from .typed import TypedRegridClient

_SUPPORTED_OPERATIONS = frozenset({"point", "area", "query"})


class PagingError(ValueError):
    """Fixed, credential-free paging usage or response-shape error."""


def _emit_note(on_note: Callable[[str], None] | None, message: str) -> None:
    if on_note is not None:
        on_note(message)


def _parse_page(result: Any) -> list[Any]:
    """Return a page's features, or raise PagingError when its shape is unusable."""
    parcels = result.get("parcels") if isinstance(result, dict) else None
    if isinstance(result, dict) and parcels is None:
        return []
    page = parcels.get("features") if isinstance(parcels, dict) else None
    if page is None and isinstance(parcels, dict):
        return []
    if not isinstance(page, list):
        raise PagingError("paging stopped: malformed page in response")
    return page


def _is_collection(value: Any) -> bool:
    return isinstance(value, dict) and isinstance(value.get("features"), list)


def _identity(item: Any) -> str:
    """A feature's id when it has one, else the item's JSON form."""
    if isinstance(item, dict) and item.get("id") is not None:
        return "id:" + json.dumps(item["id"], sort_keys=True, default=str)
    return "json:" + json.dumps(item, sort_keys=True, default=str)


def _extend_new(current: list[Any], incoming: list[Any], known: set[str] | None = None) -> None:
    """Append items not already merged; a misbehaving cursor may repeat the previous page's tail.

    Only dict items (features, objects) are de-duplicated; other items are always kept.
    """
    if known is None:
        known = {_identity(item) for item in current if isinstance(item, dict)}
    for item in incoming:
        if isinstance(item, dict):
            identity = _identity(item)
            if identity in known:
                continue
            known.add(identity)
        current.append(item)


def _dedupe(items: list[Any], known: set[str] | None = None) -> list[Any]:
    unique: list[Any] = []
    _extend_new(unique, items, known)
    return unique


def _shape_note(
    key: str,
    noted: set[str],
    on_note: Callable[[str], None] | None = None,
) -> None:
    if key not in noted:
        noted.add(key)
        _emit_note(on_note, f"paging note: {key} shape changed; later pages ignored for it")


def _merge_page(
    merged: dict[str, Any],
    result: dict[str, Any],
    noted: set[str],
    seen: dict[str, set[str]],
    on_note: Callable[[str], None] | None = None,
) -> None:
    """Fold a later page's top-level lists and FeatureCollections into the merged response."""
    for key, value in result.items():
        if key == "parcels" or key in noted or value is None:
            continue
        current = merged.get(key)
        if isinstance(value, list):
            if current is None:
                merged[key] = _dedupe(value, seen.setdefault(key, set()))
            elif isinstance(current, list):
                _extend_new(current, value, seen.setdefault(key, set()))
            else:
                _shape_note(key, noted, on_note)
        elif _is_collection(value):
            if current is None:
                merged[key] = {
                    **value,
                    "features": _dedupe(value["features"], seen.setdefault(key, set())),
                }
            elif _is_collection(current):
                _extend_new(current["features"], value["features"], seen.setdefault(key, set()))
            else:
                _shape_note(key, noted, on_note)
        elif isinstance(current, list) or _is_collection(current):
            _shape_note(key, noted, on_note)


def _copy_first_page(result: dict[str, Any], seen: dict[str, set[str]]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for key, value in result.items():
        if key != "parcels" and isinstance(value, list):
            merged[key] = _dedupe(value, seen.setdefault(key, set()))
        elif key != "parcels" and _is_collection(value):
            merged[key] = {
                **value,
                "features": _dedupe(value["features"], seen.setdefault(key, set())),
            }
        else:
            merged[key] = value
    return merged


def _validate_paging(
    client: RegridClient,
    operation: str,
    args: dict[str, Any],
    options: dict[str, Any],
    limit: int,
) -> None:
    """Run page 2's validation up front so it cannot fail after page 1 is billed."""
    if "paging" in options:
        raise PagingError("Invalid Regrid request parameters")
    if options.get("return_count"):
        raise PagingError("paged_search conflicts with return_count")
    if options.get("return_parcels") is False:
        raise PagingError("paged_search conflicts with return_parcels=False")
    try:
        validate_limit(limit, client.max_limit)
    except ValueError as exc:
        raise PagingError(" ".join(str(exc).split())) from None
    if operation == "query":
        try:
            client.validate_query(**args, paging=True, **{**options, "limit": limit})
        except QueryPagingError:
            raise PagingError("paged_search is incompatible with these query filters") from None
        except ValueError as exc:
            raise PagingError(" ".join(str(exc).split())) from None


def _feature_id(feature: Any) -> Any:
    return feature.get("id") if isinstance(feature, dict) else None


def _cursor(feature: Any) -> int | None:
    """A usable offset_id from a feature id: a non-negative int or ASCII decimal digits."""
    value = _feature_id(feature)
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and value.isascii() and value.isdigit():
        return int(value)
    return None


def _in_cursor_order(page: list[Any], cursor: int) -> bool:
    """True unless numeric ids are not strictly ascending or not all above the cursor.

    Features without a usable numeric id are skipped by this check.
    """
    numbers = [cursor]
    for feature in page:
        value = _cursor(feature)
        if value is not None:
            numbers.append(value)
    return all(a < b for a, b in zip(numbers, numbers[1:]))


def _feature_uuid(feature: Any) -> str | None:
    """Return a feature's non-empty ll_uuid from properties or properties.fields."""
    properties = feature.get("properties") if isinstance(feature, dict) else None
    if not isinstance(properties, dict):
        return None
    for source in (properties, properties.get("fields")):
        value = source.get("ll_uuid") if isinstance(source, dict) else None
        if isinstance(value, str) and value:
            return value
    return None


def _only_dropped(referenced: set[Any], dropped: set[Any], kept: set[Any]) -> bool:
    """True when a feature references a dropped parcel and no kept one."""
    return bool(referenced & dropped) and not referenced & kept


def _drop_trimmed_siblings(merged: dict[str, Any], kept: list[Any], trimmed: list[Any]) -> None:
    """Remove sibling features that belong to parcels trimmed off the end."""
    if not trimmed:
        return

    def uuids(features: list[Any]) -> set[Any]:
        found = set()
        for feature in features:
            if (own := _feature_uuid(feature)) is not None:
                found.add(own)
            properties = feature.get("properties") if isinstance(feature, dict) else None
            many = properties.get("ll_uuids") if isinstance(properties, dict) else None
            if isinstance(many, list):
                found.update(u for u in many if isinstance(u, str) and u)
        return found

    kept_uuids = uuids(kept)
    dropped = uuids(trimmed) - kept_uuids
    if not dropped:
        return
    for key, value in merged.items():
        if key != "parcels" and _is_collection(value):
            value["features"] = [
                f for f in value["features"] if not _only_dropped(uuids([f]), dropped, kept_uuids)
            ]


def _paged_result(
    merged: dict[str, Any],
    features: list[Any],
    pages: int,
    complete: bool,
    on_note: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """The first page's response with parcels.features replaced by the merged features."""
    parcels = merged.get("parcels")
    collection = {**(parcels if isinstance(parcels, dict) else {}), "features": features}
    collection.setdefault("type", "FeatureCollection")
    result = {**merged, "parcels": collection}
    present = [key for key in ("pages", "complete") if key in merged]
    lost = [key for key in present if f"response_{key}" in merged]
    moved = [key for key in present if key not in lost]
    for key in moved:
        result[f"response_{key}"] = merged[key]
    for keys, text in ((lost, "not kept"), (moved, "kept")):
        if keys:
            names = "/".join(keys)
            renamed = "/".join(f"response_{key}" for key in keys)
            detail = f"({renamed} already present)" if keys is lost else f"as {renamed}"
            _emit_note(on_note, f"paging note: response {names} {text} {detail}")
    return {**result, "pages": pages, "complete": complete}


def paged_search(
    client: RegridClient,
    operation: Literal["point", "area", "query"],
    *,
    max_records: int,
    limit: int,
    args: Mapping[str, Any] | None = None,
    options: Mapping[str, Any] | None = None,
    progress: dict[str, Any] | None = None,
    on_note: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Follow ``offset_id`` cursors up to ``max_records`` records with explicit page bounds.

    Single-request methods (``point``, ``area``, ``query``) never auto-paginate; this helper
    performs explicit, bounded cursor pagination starting at ``offset_id=0``.
    """
    if operation not in _SUPPORTED_OPERATIONS:
        raise PagingError("paged_search is only supported for point, area, and query searches")
    if type(max_records) is not int or max_records < 1 or type(limit) is not int or limit < 1:
        raise PagingError("paged_search requires positive integer max_records and limit")
    args_dict = dict(args) if args is not None else {}
    opts_dict = dict(options) if options is not None else {}
    if "limit" in opts_dict and (
        type(opts_dict["limit"]) is not int or opts_dict["limit"] != limit
    ):
        raise PagingError("paged_search limit conflicts with options['limit']")
    if args_dict.keys() & opts_dict.keys():
        raise PagingError("paged_search args and options have conflicting keys")
    if operation == "point" and (
        args_dict.get("method") == "POST" or opts_dict.get("method") == "POST"
    ):
        raise PagingError("paged_search is not supported for POST point searches")
    if "offset_id" in opts_dict:
        raise PagingError("paged_search conflicts with offset_id")
    _validate_paging(client, operation, args_dict, opts_dict, limit)
    # Verified live: without offset_id, point and area return page 1 in spatial (not id) order,
    # while any request with offset_id returns features with id > offset_id in ascending id
    # order (query is id-ordered either way). So page 1 starts at offset_id=0: every page is
    # id-ordered, the cursor (last id) skips nothing, and each full page adds limit new records,
    # so the worst case is ceil(max_records / limit) requests.
    requests_cap = -(-max_records // limit)
    _emit_note(on_note, f"up to {requests_cap} requests for {max_records} records")
    features: list[Any] = []
    seen_ids: set[str] = set()
    seen: dict[str, set[str]] = {}
    merged: dict[str, Any] = {}
    noted: set[str] = set()
    pages = 0
    cursor: Any = 0
    complete = False
    state = progress if progress is not None else {}
    while pages < requests_cap and len(features) < max_records:
        remaining = max_records - len(features)
        page_options = {**opts_dict, "limit": min(limit, remaining), "offset_id": cursor}
        result = getattr(client, operation)(**args_dict, **page_options)
        page = _parse_page(result)
        pages += 1
        if pages == 1:
            merged = _copy_first_page(result, seen)
        else:
            _merge_page(merged, result, noted, seen, on_note=on_note)
        new = []
        for feature in page:
            if _feature_id(feature) is not None:
                identity = _identity(feature)
                if identity in seen_ids:
                    continue
                seen_ids.add(identity)
            new.append(feature)
        features.extend(new)
        ordered = _in_cursor_order(page, cursor)
        if len(features) > max_records:
            trimmed = features[max_records:]
            del features[max_records:]
            _drop_trimmed_siblings(merged, features, trimmed)
        state.update(merged=merged, features=features, pages=pages)
        if not ordered:
            # Never skip silently: with offset_id the API promises ascending ids above it.
            _emit_note(on_note, "paging stopped: results not in cursor order")
            break
        if not new and page:
            # Reachable for repeat-only pages with no usable numeric id (skipped by the order check).
            _emit_note(on_note, "paging stopped: cursor did not advance")
            break
        if len(page) < page_options["limit"] or len(features) >= max_records:
            complete = True
            break
        last = _cursor(page[-1])
        if last is None:
            _emit_note(on_note, "paging stopped: no cursor in response")
            break
        cursor = last
    return _paged_result(merged, features, pages, complete, on_note=on_note)


def paged_search_typed(
    client: TypedRegridClient,
    operation: Literal["point", "area", "query"],
    *,
    max_records: int,
    limit: int,
    args: Mapping[str, Any] | None = None,
    options: Mapping[str, Any] | None = None,
    progress: dict[str, Any] | None = None,
    on_note: Callable[[str], None] | None = None,
) -> ParcelSearchResponse:
    """Run bounded cursor pagination via ``client.raw`` and validate into a typed response."""
    raw_result = paged_search(
        client.raw,
        operation,
        max_records=max_records,
        limit=limit,
        args=args,
        options=options,
        progress=progress,
        on_note=on_note,
    )
    try:
        return parse_parcel_response(raw_result)
    except ValidationError:
        pass
    # Raising after the handler also discards the sensitive exception context.
    raise RegridDecodeError("Regrid response failed schema validation")
