"""Opt-in bounded cursor pagination for US parcel searches."""

from __future__ import annotations

import itertools
import json
from collections.abc import Callable, Mapping, MutableMapping
from typing import Any, Literal

from .client import RegridClient
from .config import validate_limit
from .endpoints import QueryPagingError, _area_request, _point_request
from .models import ParcelResponse
from .requests import MAX_OFFSET_ID
from .typed import TypedRegridClient, _validate

_SUPPORTED_OPERATIONS = frozenset({"point", "area", "query"})

PAGING_ERR_INVALID_OPERATION = "invalid_operation"
PAGING_ERR_INVALID_BOUNDS = "invalid_bounds"
PAGING_ERR_INVALID_MAPPING = "invalid_mapping"
PAGING_ERR_LIMIT_CONFLICT = "limit_conflict"
PAGING_ERR_KEY_CONFLICT = "key_conflict"
PAGING_ERR_POST_POINT = "post_point"
PAGING_ERR_OFFSET_ID_CONFLICT = "offset_id_conflict"
PAGING_ERR_PAGING_OPTION = "paging_option"
PAGING_ERR_RETURN_COUNT = "return_count"
PAGING_ERR_RETURN_PARCELS = "return_parcels"
PAGING_ERR_INCOMPATIBLE_QUERY = "incompatible_query"
PAGING_ERR_VALIDATION = "validation"
PAGING_ERR_MALFORMED_PAGE = "malformed_page"
PAGING_ERR_INVALID_PROGRESS = "invalid_progress"


class PagingError(ValueError):
    """Fixed, credential-free paging usage or response-shape error."""

    def __init__(self, message: str, *, code: str | None = None) -> None:
        self.code = code
        super().__init__(message)


def _emit_note(on_note: Callable[[str], None] | None, message: str) -> None:
    if on_note is not None:
        on_note(message)


def _parse_page(result: Any) -> list[Any] | None:
    """Return a page's features, distinguishing a missing feature list from an empty one."""
    parcels = result.get("parcels") if isinstance(result, dict) else None
    if isinstance(result, dict) and parcels is None:
        return None
    page = parcels.get("features") if isinstance(parcels, dict) else None
    if page is None and isinstance(parcels, dict):
        return None
    if not isinstance(page, list) or any(not isinstance(item, dict) for item in page):
        raise PagingError(
            "paging stopped: malformed page in response",
            code=PAGING_ERR_MALFORMED_PAGE,
        )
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
        safe_key = "".join(ch if ch.isprintable() else " " for ch in str(key))
        _emit_note(on_note, f"paging note: {safe_key} shape changed; later pages ignored for it")


def _merge_page(
    merged: dict[str, Any],
    result: dict[str, Any],
    noted: set[str],
    seen: dict[str, set[str]],
    on_note: Callable[[str], None] | None = None,
) -> None:
    """Retain new keys and merge matching top-level lists and FeatureCollections."""
    for key, value in result.items():
        if key == "parcels" or key in noted:
            continue
        if value is None:
            merged.setdefault(key, None)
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
        elif current is None:
            merged[key] = value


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


def _as_str_mapping(value: Mapping[str, Any] | None, *, name: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
        raise PagingError(
            f"paged_search {name} must be a mapping with string keys",
            code=PAGING_ERR_INVALID_MAPPING,
        )
    return dict(value)


def _validate_paging(
    client: RegridClient,
    operation: str,
    args: dict[str, Any],
    options: dict[str, Any],
    limit: int,
) -> None:
    """Run page 2's validation up front so it cannot fail after page 1 is billed."""
    combined = {**args, **options}
    if "paging" in combined:
        raise PagingError("Invalid Regrid request parameters", code=PAGING_ERR_PAGING_OPTION)
    if combined.get("return_count") is True:
        raise PagingError("paged_search conflicts with return_count", code=PAGING_ERR_RETURN_COUNT)
    if combined.get("return_parcels") is False:
        raise PagingError(
            "paged_search conflicts with return_parcels=False",
            code=PAGING_ERR_RETURN_PARCELS,
        )
    incompatible = False
    error_message: str | None = None
    try:
        validate_limit(limit, client.max_limit)
        if operation == "query":
            client.validate_query(**args, paging=True, **{**options, "limit": limit})
        elif operation == "point":
            _point_request(**{**combined, "limit": limit, "offset_id": 0})
        else:
            _area_request(**{**combined, "limit": limit, "offset_id": 0})
    except QueryPagingError:
        incompatible = True
    except ValueError as exc:
        error_message = " ".join(str(exc).split())
    except TypeError:
        error_message = "Invalid Regrid request parameters"
    # Raise outside the except block: __context__/__cause__ must not retain raw input.
    if incompatible:
        raise PagingError(
            "paged_search is incompatible with these query filters",
            code=PAGING_ERR_INCOMPATIBLE_QUERY,
        )
    if error_message is not None:
        raise PagingError(error_message, code=PAGING_ERR_VALIDATION)


def _feature_id(feature: Any) -> Any:
    return feature.get("id") if isinstance(feature, dict) else None


def _cursor(feature: Any) -> int | None:
    """A usable offset_id from a feature id: a non-negative int or ASCII decimal digits."""
    value = _feature_id(feature)
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and value.isascii() and value.isdigit():
        try:
            return int(value.lstrip("0") or "0")
        except ValueError:
            return None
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
    return all(a < b for a, b in itertools.pairwise(numbers))


def _feature_uuid(feature: Any) -> str | None:
    """Return a feature's non-empty ll_uuid from properties, properties.fields, or top-level."""
    if not isinstance(feature, dict):
        return None
    properties = feature.get("properties")
    fields = properties.get("fields") if isinstance(properties, dict) else None
    for source in (properties, fields, feature):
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

    from .offline.map import uuid_key

    def uuids(features: list[Any]) -> set[Any]:
        found = set()
        for feature in features:
            if (own := _feature_uuid(feature)) is not None:
                found.add(uuid_key(own))
            properties = feature.get("properties") if isinstance(feature, dict) else None
            many = properties.get("ll_uuids") if isinstance(properties, dict) else None
            if isinstance(many, list):
                found.update(uuid_key(u) for u in many if isinstance(u, str) and u)
        return found

    kept_uuids = uuids(kept)
    dropped = uuids(trimmed) - kept_uuids
    if not dropped:
        return
    for key, value in merged.items():
        if key == "parcels":
            continue
        siblings = value["features"] if _is_collection(value) else value
        if isinstance(siblings, list):
            siblings[:] = [
                f for f in siblings if not _only_dropped(uuids([f]), dropped, kept_uuids)
            ]


def _snapshot_merged(merged: Mapping[str, Any]) -> dict[str, Any]:
    """Copy top-level lists and FeatureCollection features lists to isolate snapshots."""
    snapshot: dict[str, Any] = {}
    for key, value in merged.items():
        if key != "parcels" and isinstance(value, list):
            snapshot[key] = list(value)
        elif key != "parcels" and _is_collection(value):
            snapshot[key] = {**value, "features": list(value["features"])}
        else:
            snapshot[key] = value
    return snapshot


def _paged_result(
    merged: Mapping[str, Any],
    features: list[Any],
    pages: int,
    complete: bool,
    on_note: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """The first page's response with parcels.features replaced by the merged features."""
    snapshot = _snapshot_merged(merged)
    parcels = snapshot.get("parcels")
    collection = {**(parcels if isinstance(parcels, dict) else {}), "features": list(features)}
    collection.setdefault("type", "FeatureCollection")
    result = {**snapshot, "parcels": collection}
    present = [key for key in ("pages", "complete") if key in snapshot]
    lost = [key for key in present if f"response_{key}" in snapshot]
    moved = [key for key in present if key not in lost]
    for key in moved:
        result[f"response_{key}"] = snapshot[key]
    for keys, text in ((lost, "not kept"), (moved, "kept")):
        if keys:
            names = "/".join(keys)
            renamed = "/".join(f"response_{key}" for key in keys)
            detail = f"({renamed} already present)" if keys is lost else f"as {renamed}"
            _emit_note(on_note, f"paging note: response {names} {text} {detail}")
    return {**result, "pages": pages, "complete": complete}


def partial_paged_result(
    progress: Mapping[str, Any],
    *,
    on_note: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Build an incomplete response from a populated ``paged_search`` ``progress`` dict.

    ``paged_search`` writes ``merged`` (merged non-parcel response keys), ``features`` (a copy
    of collected parcel features), and ``pages`` (integer count of fetched pages) after each page.
    """
    if not isinstance(progress, Mapping):
        raise PagingError(
            "partial_paged_result requires a progress mapping",
            code=PAGING_ERR_INVALID_PROGRESS,
        )
    merged = progress.get("merged")
    features = progress.get("features")
    pages = progress.get("pages")
    if (
        not isinstance(merged, Mapping)
        or not isinstance(features, list)
        or type(pages) is not int
        or pages < 1
    ):
        raise PagingError(
            "partial_paged_result requires populated progress",
            code=PAGING_ERR_INVALID_PROGRESS,
        )
    return _paged_result(merged, features, pages, False, on_note=on_note)


def _paged_search(
    client: RegridClient,
    operation: Literal["point", "area", "query"],
    *,
    max_records: int,
    limit: int,
    args: Mapping[str, Any] | None = None,
    options: Mapping[str, Any] | None = None,
    progress: dict[str, Any] | None = None,
    on_note: Callable[[str], None] | None = None,
    typed: bool = False,
) -> dict[str, Any]:
    if progress is not None:
        if not isinstance(progress, MutableMapping):
            raise PagingError(
                "paged_search requires mutable mapping progress", code=PAGING_ERR_INVALID_PROGRESS
            )
        if progress is args or progress is options:
            raise PagingError(
                "progress must be separate from args and options", code=PAGING_ERR_INVALID_PROGRESS
            )
        progress.clear()
    if not isinstance(operation, str) or operation not in _SUPPORTED_OPERATIONS:
        raise PagingError(
            "paged_search is only supported for point, area, and query searches",
            code=PAGING_ERR_INVALID_OPERATION,
        )
    if type(max_records) is not int or max_records < 1 or type(limit) is not int or limit < 1:
        raise PagingError(
            "paged_search requires positive integer max_records and limit",
            code=PAGING_ERR_INVALID_BOUNDS,
        )
    args_dict = _as_str_mapping(args, name="args")
    opts_dict = _as_str_mapping(options, name="options")
    if args_dict.keys() & opts_dict.keys():
        raise PagingError(
            "paged_search args and options have conflicting keys",
            code=PAGING_ERR_KEY_CONFLICT,
        )
    if "limit" in args_dict:
        raise PagingError(
            "paged_search limit conflicts with args['limit']",
            code=PAGING_ERR_LIMIT_CONFLICT,
        )
    if "limit" in opts_dict and (
        type(opts_dict["limit"]) is not int or opts_dict["limit"] != limit
    ):
        raise PagingError(
            "paged_search limit conflicts with options['limit']",
            code=PAGING_ERR_LIMIT_CONFLICT,
        )
    method = args_dict.get("method", opts_dict.get("method"))
    if operation == "point" and isinstance(method, str) and method.upper() == "POST":
        raise PagingError(
            "paged_search is not supported for POST point searches",
            code=PAGING_ERR_POST_POINT,
        )
    if "offset_id" in args_dict or "offset_id" in opts_dict:
        raise PagingError(
            "paged_search conflicts with offset_id",
            code=PAGING_ERR_OFFSET_ID_CONFLICT,
        )
    _validate_paging(client, operation, args_dict, opts_dict, limit)
    # Verified live: without offset_id, point and area return page 1 in spatial (not id) order,
    # while any request with offset_id returns features with id > offset_id in ascending id
    # order (query is id-ordered either way). So page 1 starts at offset_id=0: every page is
    # id-ordered and the cursor (last id) skips nothing. Each full page uses its requested
    # row allowance, regardless of duplicates, so the cap is ceil(max_records / limit).
    requests_cap = -(-max_records // limit)
    _emit_note(on_note, f"up to {requests_cap} requests for {max_records} records")
    features: list[Any] = []
    seen_ids: set[int | str] = set()
    seen: dict[str, set[str]] = {}
    merged: dict[str, Any] = {}
    noted: set[str] = set()
    pages = 0
    cursor = 0
    complete = False
    remaining = max_records
    while pages < requests_cap and remaining > 0:
        requested_limit = min(limit, remaining)
        page_options = {**opts_dict, "limit": requested_limit, "offset_id": cursor}
        result = getattr(client, operation)(**args_dict, **page_options)
        if typed:
            _validate(ParcelResponse, result)
        page = _parse_page(result)
        if page is None:
            if pages > 0:
                pages += 1
                if progress is not None:
                    progress["pages"] = pages
                _emit_note(on_note, "paging stopped: page has no parcels")
                break
            page = []
        remaining -= len(page)
        over_return = len(page) > requested_limit
        new: list[Any] = []
        page_ids: set[int | str] = set()
        for feature in page:
            if _feature_id(feature) is not None:
                numeric_id = _cursor(feature)
                identity = _identity(feature) if numeric_id is None else numeric_id
                if identity in seen_ids or identity in page_ids:
                    continue
                page_ids.add(identity)
            new.append(feature)
        ordered = _in_cursor_order(page, cursor)
        merge_notes: list[str] = []
        if pages == 0:
            merged = _copy_first_page(result, seen)
        else:
            _merge_page(merged, result, noted, seen, on_note=merge_notes.append)
        seen_ids.update(page_ids)
        features.extend(new)
        if len(features) > max_records:
            trimmed = features[max_records:]
            del features[max_records:]
            _drop_trimmed_siblings(merged, features, trimmed)
        pages += 1
        if progress is not None:
            progress.update(
                merged=_snapshot_merged(merged),
                features=list(features),
                pages=pages,
            )
        for note in merge_notes:
            _emit_note(on_note, note)
        if not ordered:
            # Never skip silently: with offset_id the API promises ascending ids above it.
            _emit_note(on_note, "paging stopped: results not in cursor order")
        if over_return:
            _emit_note(on_note, "paging stopped: page exceeded requested limit")
        if not ordered or over_return:
            break
        if not new and page:
            # Reachable for repeat-only pages with no usable numeric id (skipped by the order check).
            _emit_note(on_note, "paging stopped: cursor did not advance")
            break
        if len(page) < requested_limit or len(features) >= max_records:
            complete = True
            break
        if pages >= requests_cap or remaining <= 0:
            _emit_note(on_note, "paging stopped: record budget reached")
            break
        last = _cursor(page[-1])
        if last is None or last > MAX_OFFSET_ID:
            _emit_note(on_note, "paging stopped: no cursor in response")
            break
        cursor = last
    return _paged_result(merged, features, pages, complete, on_note=on_note)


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
    performs explicit, bounded cursor pagination starting at ``offset_id=0``. When provided,
    ``progress`` is cleared before fetching and updated after each page with ``merged``,
    ``features`` (a copy of collected features), and ``pages`` for ``partial_paged_result()``.
    """
    return _paged_search(
        client,
        operation,
        max_records=max_records,
        limit=limit,
        args=args,
        options=options,
        progress=progress,
        on_note=on_note,
    )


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
) -> ParcelResponse:
    """Validate each page before merging and return the combined ``ParcelResponse``."""
    raw_result = _paged_search(
        client.raw,
        operation,
        max_records=max_records,
        limit=limit,
        args=args,
        options=options,
        progress=progress,
        on_note=on_note,
        typed=True,
    )
    return _validate(ParcelResponse, raw_result)
