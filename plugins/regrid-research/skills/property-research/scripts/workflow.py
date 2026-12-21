"""Offline, immutable handoff and checkpoint helpers. Never calls APIs or reads credentials."""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tempfile
from copy import deepcopy
from pathlib import Path
from typing import Any, TypeVar, cast

Document = dict[str, Any]
_T = TypeVar("_T")
MAX_NESTING_DEPTH = 100
_FINITE_JSON_ERROR = "$: Handoff must contain finite JSON values"
_NESTING_LIMIT_ERROR = "$: Handoff nesting exceeds checkpoint limit"
_IMMUTABLE_JSON_TYPES: frozenset[type[Any]] = frozenset({str, int, bool, float, type(None)})

_V10_ROOT_KEYS = frozenset({"schema_version", "workflow_id", "results", "budget", "attempts"})
_V11_ROOT_KEYS = _V10_ROOT_KEYS | {"reconciliations"}
_LEGACY_REQUEST_KEYS = frozenset({"address", "parcel_id", "scope"})
_OWNER_REQUEST_KEYS = frozenset({"query_type", "owner", "scope"})
_POINT_REQUEST_KEYS = frozenset({"query_type", "lat", "lon", "radius"})
_AREA_REQUEST_KEYS = frozenset({"query_type", "bbox"})
_FILTER_REQUEST_KEYS = frozenset({"query_type", "scope", "filters"})
_CANDIDATE_KEYS = frozenset({"parcel_id", "address", "facts", "provenance"})
_PROVENANCE_KEYS = frozenset(
    {"provider", "retrieved_at", "source_refreshed_at", "source_url", "evidence_id"}
)
_RESULT_ROW_KEYS = frozenset(
    {
        "input_id",
        "requested",
        "lookup_status",
        "match_status",
        "candidates",
        "missing_fields",
        "error",
        "notes",
    }
)
_LOOKUP_STATUSES = frozenset({"success", "error", "not_attempted"})
_MATCH_STATUSES = frozenset({"confirmed", "ambiguous", "unmatched", "not_assessed"})
_ERROR_KEYS = frozenset({"category", "message", "outcome_uncertain"})
_BUDGET_KEYS = frozenset(
    {
        "max_requests",
        "max_records",
        "attempted_requests",
        "returned_records",
        "uncertain_records",
    }
)
_V10_ATTEMPT_KEYS = frozenset(
    {"attempt_id", "input_ids", "state", "record_limit", "returned_records"}
)
_V11_ATTEMPT_KEYS = _V10_ATTEMPT_KEYS | {"kind"}
_ATTEMPT_STATES = frozenset({"pending", "success", "error", "uncertain"})
_RECONCILIATION_KEYS = frozenset({"attempt_id", "proof"})
_PROOF_KEYS = frozenset(
    {
        "provider",
        "evidence_id",
        "retrieved_at",
        "attempt_id",
        "returned_records",
        "source_url",
    }
)


class ValidationError(ValueError):
    """A diagnostic containing only fixed invariants and structural field paths."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValidationError(message)


def _require_at(path: str, condition: bool, message: str, field: str = "") -> None:
    if not condition:
        raise ValidationError(f"{path}{'.' + field if field else ''}: {message}")


def _integer(value: Any) -> bool:
    return type(value) is int and value >= 0


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value) and not value.isspace()


def _keys(value: Any, expected: frozenset[str], message: str) -> None:
    if not (isinstance(value, dict) and value.keys() == expected):
        raise ValidationError(message)


def _keys_at(path: str, value: Any, expected: frozenset[str], message: str) -> None:
    if not (isinstance(value, dict) and value.keys() == expected):
        raise ValidationError(f"{path}: {message}")


def _number(value: Any) -> bool:
    t = type(value)
    return t is int or t is float


def _validate_request(request: Any, version: str) -> None:
    _require(isinstance(request, dict), "Invalid requested query")
    if "query_type" not in request:
        _keys(request, _LEGACY_REQUEST_KEYS, "Invalid requested fields")
        address = request["address"]
        parcel_id = request["parcel_id"]
        scope = request["scope"]
        _require(
            (address is None or _text(address))
            and (parcel_id is None or _text(parcel_id))
            and (scope is None or _text(scope)),
            "Invalid requested value",
        )
        _require(bool(address or parcel_id), "Missing requested identity")
        return
    _require(version == "1.1", "Typed requested query requires schema 1.1")
    kind = request["query_type"]
    if kind == "owner":
        _keys(request, _OWNER_REQUEST_KEYS, "Invalid owner query fields")
        _require(_text(request["owner"]) and _text(request["scope"]), "Owner scope required")
    elif kind == "point":
        _keys(request, _POINT_REQUEST_KEYS, "Invalid point query fields")
        _require(
            _number(request["lat"])
            and -90 <= request["lat"] <= 90
            and _number(request["lon"])
            and -180 <= request["lon"] <= 180
            and _number(request["radius"])
            and request["radius"] > 0,
            "Invalid point coordinates or radius",
        )
    elif kind == "area":
        _keys(request, _AREA_REQUEST_KEYS, "Invalid area query fields")
        box = request["bbox"]
        _require(
            isinstance(box, list) and len(box) == 4 and all(_number(x) for x in box),
            "Invalid bounding box",
        )
        west, south, east, north = box
        _require(
            -180 <= west < east <= 180 and -90 <= south < north <= 90, "Invalid bounding box bounds"
        )
    elif kind == "filter":
        _keys(request, _FILTER_REQUEST_KEYS, "Invalid filter query fields")
        filters = request["filters"]
        _require(
            _text(request["scope"]) and isinstance(filters, dict) and bool(filters),
            "Scoped filters required",
        )
        for field, operators in filters.items():
            _require(
                _text(field)
                and isinstance(operators, dict)
                and bool(operators)
                and all(_text(operator) for operator in operators),
                "Invalid filter fields or operators",
            )
    else:
        raise ValidationError("Invalid requested query type")


def _check_utf8(value: str) -> None:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValidationError(_FINITE_JSON_ERROR) from exc


def _check_int_digits(value: int, bit_threshold: int) -> None:
    if bit_threshold > 0 and value.bit_length() > bit_threshold:
        try:
            str(value)
        except ValueError as exc:
            raise ValidationError(_FINITE_JSON_ERROR) from exc


def _check_json_scalar(value: Any) -> None:
    t = type(value)
    if t is str:
        if not value.isascii():
            _check_utf8(value)
        return
    if value is None or t is bool:
        return
    if t is int:
        _check_int_digits(value, sys.get_int_max_str_digits() * 3)
        return
    if t is float:
        if not math.isfinite(value):
            raise ValidationError(_FINITE_JSON_ERROR)
        return
    if isinstance(value, int):
        _check_int_digits(value, sys.get_int_max_str_digits() * 3)
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValidationError(_FINITE_JSON_ERROR)
        return
    if isinstance(value, str):
        if not value.isascii():
            _check_utf8(value)
        return
    raise ValidationError(_FINITE_JSON_ERROR)


def _check_json_value(value: Any, max_depth: int = MAX_NESTING_DEPTH) -> None:
    """Verify container depth and finite JSON serializability iteratively in one pass."""
    _type = type
    dict_t = dict
    list_t = list
    str_t = str
    bool_t = bool
    int_t = int
    float_t = float
    root_type = _type(value)
    if (
        root_type is not dict_t
        and root_type is not list_t
        and not isinstance(value, (dict_t, list_t, tuple))
    ):
        _check_json_scalar(value)
        return
    int_bit_threshold = sys.get_int_max_str_digits() * 3
    isfinite = math.isfinite
    stack: list[tuple[Any, int]] = [(value, 0)]
    stack_append = stack.append
    stack_pop = stack.pop
    while stack:
        current, depth = stack_pop()
        next_depth = depth + 1
        if next_depth > max_depth:
            raise ValidationError(_NESTING_LIMIT_ERROR)
        if _type(current) is dict_t or isinstance(current, dict_t):
            for key, item in current.items():
                if _type(key) is str_t:
                    if not key.isascii():
                        _check_utf8(key)
                elif isinstance(key, str_t):
                    if not key.isascii():
                        _check_utf8(key)
                else:
                    raise ValidationError(_FINITE_JSON_ERROR)
                t = _type(item)
                if t is str_t:
                    if not item.isascii():
                        _check_utf8(item)
                elif item is None or t is bool_t:
                    continue
                elif t is dict_t or t is list_t:
                    if item or next_depth >= max_depth:
                        stack_append((item, next_depth))
                elif t is int_t:
                    if int_bit_threshold > 0 and item.bit_length() > int_bit_threshold:
                        _check_int_digits(item, int_bit_threshold)
                elif t is float_t:
                    if not isfinite(item):
                        raise ValidationError(_FINITE_JSON_ERROR)
                elif isinstance(item, (dict_t, list_t, tuple)):
                    stack_append((item, next_depth))
                else:
                    _check_json_scalar(item)
        else:
            for item in current:
                t = _type(item)
                if t is str_t:
                    if not item.isascii():
                        _check_utf8(item)
                elif item is None or t is bool_t:
                    continue
                elif t is dict_t or t is list_t:
                    if item or next_depth >= max_depth:
                        stack_append((item, next_depth))
                elif t is int_t:
                    if int_bit_threshold > 0 and item.bit_length() > int_bit_threshold:
                        _check_int_digits(item, int_bit_threshold)
                elif t is float_t:
                    if not isfinite(item):
                        raise ValidationError(_FINITE_JSON_ERROR)
                elif isinstance(item, (dict_t, list_t, tuple)):
                    stack_append((item, next_depth))
                else:
                    _check_json_scalar(item)


def _clone_json(value: _T) -> _T:
    """Iteratively deep-copy a validated JSON-like structure without deepcopy memo overhead."""
    raw: Any = value
    _type = type
    immutable = _IMMUTABLE_JSON_TYPES
    root_type = _type(raw)
    if root_type in immutable:
        return value

    dict_t = dict
    list_t = list
    tuple_t = tuple
    tuple_fixups: list[tuple[Any, Any, list[Any]]] | None = None
    stack: list[Any]
    root: Any
    if root_type is dict_t:
        if not raw:
            return cast(_T, {})
        root = raw.copy()
        stack = [root]
    elif root_type is list_t:
        if not raw:
            return cast(_T, [])
        root = raw.copy()
        stack = [root]
    elif root_type is tuple_t:
        if not raw:
            return value
        root = list(raw)
        tuple_fixups = [(None, None, root)]
        stack = [root]
    elif isinstance(raw, dict_t):
        root = dict(raw)
        if not root:
            return cast(_T, root)
        stack = [root]
    elif isinstance(raw, list_t):
        root = list(raw)
        if not root:
            return cast(_T, root)
        stack = [root]
    elif isinstance(raw, tuple_t):
        if not raw:
            return cast(_T, ())
        root = list(raw)
        tuple_fixups = [(None, None, root)]
        stack = [root]
    elif isinstance(raw, (str, int, float)):
        return value
    else:
        return deepcopy(value)

    stack_append = stack.append
    stack_pop = stack.pop
    while stack:
        current = stack_pop()
        if _type(current) is dict_t:
            for key, item in current.items():
                item_type = _type(item)
                if item_type in immutable:
                    continue
                if item_type is dict_t:
                    if item:
                        copied_dict = item.copy()
                        current[key] = copied_dict
                        stack_append(copied_dict)
                    else:
                        current[key] = {}
                elif item_type is list_t:
                    if item:
                        copied_list = item.copy()
                        current[key] = copied_list
                        stack_append(copied_list)
                    else:
                        current[key] = []
                elif item_type is tuple_t:
                    if item:
                        buf = list(item)
                        current[key] = buf
                        stack_append(buf)
                        if tuple_fixups is None:
                            tuple_fixups = [(current, key, buf)]
                        else:
                            tuple_fixups.append((current, key, buf))
                elif isinstance(item, dict_t):
                    copied_sub_dict = dict(item)
                    current[key] = copied_sub_dict
                    if copied_sub_dict:
                        stack_append(copied_sub_dict)
                elif isinstance(item, list_t):
                    copied_sub_list = list(item)
                    current[key] = copied_sub_list
                    if copied_sub_list:
                        stack_append(copied_sub_list)
                elif isinstance(item, tuple_t):
                    if item:
                        buf = list(item)
                        current[key] = buf
                        stack_append(buf)
                        if tuple_fixups is None:
                            tuple_fixups = [(current, key, buf)]
                        else:
                            tuple_fixups.append((current, key, buf))
                    else:
                        current[key] = ()
                elif not isinstance(item, (str, int, float)):
                    current[key] = deepcopy(item)
        else:
            for index, item in enumerate(current):
                item_type = _type(item)
                if item_type in immutable:
                    continue
                if item_type is dict_t:
                    if item:
                        copied_dict = item.copy()
                        current[index] = copied_dict
                        stack_append(copied_dict)
                    else:
                        current[index] = {}
                elif item_type is list_t:
                    if item:
                        copied_list = item.copy()
                        current[index] = copied_list
                        stack_append(copied_list)
                    else:
                        current[index] = []
                elif item_type is tuple_t:
                    if item:
                        buf = list(item)
                        current[index] = buf
                        stack_append(buf)
                        if tuple_fixups is None:
                            tuple_fixups = [(current, index, buf)]
                        else:
                            tuple_fixups.append((current, index, buf))
                elif isinstance(item, dict_t):
                    copied_sub_dict = dict(item)
                    current[index] = copied_sub_dict
                    if copied_sub_dict:
                        stack_append(copied_sub_dict)
                elif isinstance(item, list_t):
                    copied_sub_list = list(item)
                    current[index] = copied_sub_list
                    if copied_sub_list:
                        stack_append(copied_sub_list)
                elif isinstance(item, tuple_t):
                    if item:
                        buf = list(item)
                        current[index] = buf
                        stack_append(buf)
                        if tuple_fixups is None:
                            tuple_fixups = [(current, index, buf)]
                        else:
                            tuple_fixups.append((current, index, buf))
                    else:
                        current[index] = ()
                elif not isinstance(item, (str, int, float)):
                    current[index] = deepcopy(item)

    if tuple_fixups is not None:
        for parent, key_or_index, buf in reversed(tuple_fixups):
            frozen = tuple(buf)
            if parent is None:
                root = frozen
            else:
                parent[key_or_index] = frozen

    return cast(_T, root)


def _json_equal(left: Any, right: Any) -> bool:
    """Compare JSON-like values strictly so bool (True/False) never equals int/float (1/0)."""
    stack: list[tuple[Any, Any]] = [(left, right)]
    while stack:
        a, b = stack.pop()
        if isinstance(a, bool) or isinstance(b, bool):
            if type(a) is not type(b) or a != b:
                return False
            continue
        if isinstance(a, dict) and isinstance(b, dict):
            if a.keys() != b.keys():
                return False
            for key in a:
                stack.append((a[key], b[key]))
            continue
        if (isinstance(a, list) and isinstance(b, list)) or (
            isinstance(a, tuple) and isinstance(b, tuple)
        ):
            if len(a) != len(b):
                return False
            stack.extend(zip(a, b, strict=True))
            continue
        if isinstance(a, (dict, list, tuple)) or isinstance(b, (dict, list, tuple)):
            return False
        if a != b:
            return False
    return True


def _validate_candidate(
    candidate: Any,
    path: str,
    observations: dict[tuple[str, str, str | None, str | None], Document],
) -> None:
    _keys_at(path, candidate, _CANDIDATE_KEYS, "Invalid candidate fields")
    parcel_id = candidate["parcel_id"]
    address = candidate["address"]
    _require_at(
        path,
        (parcel_id is None or _text(parcel_id)) and (address is None or _text(address)),
        "Invalid candidate identity",
    )
    _require_at(path, isinstance(candidate["facts"], dict), "Invalid candidate facts")
    provenance = candidate["provenance"]
    _keys_at(path, provenance, _PROVENANCE_KEYS, "Invalid evidence provenance fields")
    provider = provenance["provider"]
    evidence_id = provenance["evidence_id"]
    _require_at(path, _text(provider) and _text(evidence_id), "Missing evidence provenance")
    retrieved_at = provenance["retrieved_at"]
    source_refreshed_at = provenance["source_refreshed_at"]
    source_url = provenance["source_url"]
    _require_at(
        path,
        (retrieved_at is None or _text(retrieved_at))
        and (source_refreshed_at is None or _text(source_refreshed_at))
        and (source_url is None or _text(source_url)),
        "Invalid evidence provenance",
    )
    observation_key = (provider, evidence_id, parcel_id, address)
    previous = observations.get(observation_key)
    _require_at(
        path,
        previous is None or _json_equal(previous, candidate),
        "Conflicting snapshots share one source observation",
    )
    observations[observation_key] = candidate


def _validate_result_row(
    row: Any,
    path: str,
    version: str,
    observations: dict[tuple[str, str, str | None, str | None], Document],
    ids: set[str] | None,
) -> None:
    _keys_at(path, row, _RESULT_ROW_KEYS, "Invalid result fields")
    key = row["input_id"]
    if ids is not None:
        _require_at(
            path, _text(key) and key not in ids, "Invalid or duplicate input ID", "input_id"
        )
        ids.add(key)
    else:
        _require_at(path, _text(key), "Invalid or duplicate input ID", "input_id")
    request = row["requested"]
    try:
        _validate_request(request, version)
    except ValidationError as exc:
        raise ValidationError(f"{path}.requested: {exc}") from exc
    lookup, match = row["lookup_status"], row["match_status"]
    _require_at(
        path,
        isinstance(lookup, str) and lookup in _LOOKUP_STATUSES,
        "Invalid lookup status; expected success, error, or not_attempted",
        "lookup_status",
    )
    _require_at(
        path,
        isinstance(match, str) and match in _MATCH_STATUSES,
        "Invalid match status; expected confirmed, ambiguous, unmatched, or not_assessed",
        "match_status",
    )
    _require_at(
        path, (lookup == "success") == (match != "not_assessed"), "Inconsistent status pair"
    )
    candidates = row["candidates"]
    _require_at(path, isinstance(candidates, list), "Invalid candidates")
    if lookup == "not_attempted":
        _require_at(path, not candidates, "Not-attempted status cannot contain candidate evidence")
    if match in ("confirmed", "ambiguous"):
        _require_at(path, bool(candidates), "Match requires candidate evidence")
    for candidate_index, candidate in enumerate(candidates):
        _validate_candidate(candidate, f"{path}.candidates[{candidate_index}]", observations)
    missing_fields = row["missing_fields"]
    _require_at(
        path,
        isinstance(missing_fields, list)
        and (not missing_fields or all(_text(x) for x in missing_fields)),
        "Invalid result annotations",
    )
    notes = row["notes"]
    _require_at(
        path,
        isinstance(notes, list) and (not notes or all(_text(x) for x in notes)),
        "Invalid result annotations",
    )
    if len(missing_fields) > 1:
        _require_at(
            path,
            len(set(missing_fields)) == len(missing_fields),
            "Duplicate missing fields",
        )
    error = row["error"]
    if lookup == "error":
        _keys_at(path, error, _ERROR_KEYS, "Invalid error fields")
        _require_at(
            path,
            _text(error["category"])
            and _text(error["message"])
            and type(error["outcome_uncertain"]) is bool,
            "Missing error details",
        )
    else:
        _require_at(path, error is None, "Error details conflict with lookup status")


def _validate_results(
    rows: Any, version: str
) -> tuple[set[str], dict[tuple[str, str, str | None, str | None], Document]]:
    if not isinstance(rows, list):
        raise ValidationError("$.results: Invalid results")
    ids: set[str] = set()
    observations: dict[tuple[str, str, str | None, str | None], Document] = {}
    for row_index, row in enumerate(rows):
        _validate_result_row(row, f"$.results[{row_index}]", version, observations, ids)
    return ids, observations


def _validate_budget_shape(budget: Any) -> None:
    path = "$.budget"
    if not isinstance(budget, dict) or budget.keys() != _BUDGET_KEYS:
        raise ValidationError(f"{path}: Invalid budget")
    _require_at(path, all(_integer(v) for v in budget.values()), "Invalid budget counters")


def _validate_attempts(attempts: Any, version: str, ids: set[str]) -> tuple[int, int]:
    if not isinstance(attempts, list):
        raise ValidationError("$.attempts: Invalid attempt ledger")
    attempt_ids: set[str] = set()
    consumed = uncertain = 0
    is_v11 = version == "1.1"
    expected_keys = _V11_ATTEMPT_KEYS if is_v11 else _V10_ATTEMPT_KEYS
    for attempt_index, attempt in enumerate(attempts):
        path = f"$.attempts[{attempt_index}]"
        _keys_at(path, attempt, expected_keys, "Invalid attempt ledger entry")
        key = attempt["attempt_id"]
        _require_at(path, _text(key) and key not in attempt_ids, "Invalid attempt ID", "attempt_id")
        attempt_ids.add(key)
        inputs = attempt["input_ids"]
        kind = attempt["kind"] if is_v11 else "lookup"
        _require_at(path, kind in ("lookup", "diagnostic"), "Invalid attempt kind")
        _require_at(
            path,
            isinstance(inputs, list)
            and (bool(inputs) or kind == "diagnostic")
            and (_text(inputs[0]) if len(inputs) == 1 else all(_text(x) for x in inputs)),
            "Invalid attempt input IDs",
        )
        if len(inputs) == 1:
            _require_at(path, inputs[0] in ids, "Unknown attempt input IDs")
        elif inputs:
            input_set = set(inputs)
            _require_at(
                path,
                len(input_set) == len(inputs) and input_set <= ids,
                "Unknown attempt input IDs",
            )
        state = attempt["state"]
        _require_at(
            path,
            isinstance(state, str) and state in _ATTEMPT_STATES,
            "Invalid attempt state; expected pending, success, error, or uncertain",
            "state",
        )
        limit, returned = attempt["record_limit"], attempt["returned_records"]
        _require_at(path, _integer(limit), "Invalid record reservation")
        if kind == "diagnostic":
            _require_at(
                path,
                not inputs and limit == 0 and returned in (None, 0),
                "Diagnostic must have no property inputs or records",
            )
        if state in ("pending", "uncertain"):
            _require_at(path, returned is None, "Uncertain result cannot claim known consumption")
            uncertain += limit
        else:
            _require_at(path, _integer(returned), "Settled result requires known consumption")
            consumed += returned
    return consumed, uncertain


def _validate_reconciliation_entry(
    entry: Any,
    path: str,
    by_id: dict[str, Document],
    reconciled: set[str],
    receipts: set[tuple[str, str]],
) -> tuple[int, int]:
    _keys_at(path, entry, _RECONCILIATION_KEYS, "Invalid reconciliation fields")
    key = entry["attempt_id"]
    _require_at(
        path,
        _text(key) and key in by_id and key not in reconciled,
        "Unknown or already reconciled attempt",
    )
    attempt = by_id[key]
    _require_at(path, attempt["state"] == "uncertain", "Only uncertain attempts can be reconciled")
    proof = entry["proof"]
    _keys_at(path, proof, _PROOF_KEYS, "Invalid reconciliation proof")
    _require_at(
        path,
        _text(proof["provider"]) and _text(proof["evidence_id"]) and _text(proof["retrieved_at"]),
        "Missing reconciliation proof provenance",
    )
    _require_at(
        path,
        proof["attempt_id"] == key and _integer(proof["returned_records"]),
        "Reconciliation proof attempt or count mismatch",
    )
    _require_at(
        path,
        proof["source_url"] is None or _text(proof["source_url"]),
        "Invalid reconciliation proof source",
    )
    receipt = (proof["provider"], proof["evidence_id"])
    _require_at(path, receipt not in receipts, "Reconciliation receipt already used")
    receipts.add(receipt)
    if attempt.get("kind") == "diagnostic":
        _require_at(
            path,
            proof["returned_records"] == 0,
            "Diagnostic cannot return property records",
        )
    reconciled.add(key)
    return proof["returned_records"], attempt["record_limit"]


def _validate_reconciliations(
    entries: Any, attempts: list[Document], consumed: int, uncertain: int
) -> tuple[int, int]:
    path = "$.reconciliations"
    _require_at(path, isinstance(entries, list), "Invalid reconciliation ledger")
    reconciled: set[str] = set()
    by_id = {a["attempt_id"]: a for a in attempts}
    receipts: set[tuple[str, str]] = set()
    for index, entry in enumerate(entries):
        returned, reserved = _validate_reconciliation_entry(
            entry, f"$.reconciliations[{index}]", by_id, reconciled, receipts
        )
        uncertain -= reserved
        consumed += returned
    return consumed, uncertain


def _validate_budget_totals(
    budget: Document, attempted_requests: int, consumed: int, uncertain: int
) -> None:
    path = "$.budget"
    for field, expected in (
        ("attempted_requests", attempted_requests),
        ("returned_records", consumed),
        ("uncertain_records", uncertain),
    ):
        _require_at(path, budget[field] == expected, "Budget does not match attempt ledger", field)


def validate(document: Document) -> None:
    """Check identity, evidence, status, and ledger invariants without changing data."""
    version = document.get("schema_version") if isinstance(document, dict) else None
    _keys_at(
        "$",
        document,
        _V11_ROOT_KEYS if version == "1.1" else _V10_ROOT_KEYS,
        "Invalid handoff fields",
    )
    _check_json_value(document)
    if not isinstance(version, str) or version not in ("1.0", "1.1"):
        raise ValidationError("$.schema_version: Unsupported schema version")
    _require_at("$", _text(document["workflow_id"]), "Missing workflow ID", "workflow_id")
    ids, _observations = _validate_results(document["results"], version)
    budget = document["budget"]
    _validate_budget_shape(budget)
    attempts = document["attempts"]
    consumed, uncertain = _validate_attempts(attempts, version, ids)
    if version == "1.1":
        assert isinstance(attempts, list)
        consumed, uncertain = _validate_reconciliations(
            document["reconciliations"], attempts, consumed, uncertain
        )
    assert isinstance(budget, dict)
    assert isinstance(attempts, list)
    _validate_budget_totals(budget, len(attempts), consumed, uncertain)


def new_workflow(
    workflow_id: str,
    requests: list[Document],
    max_requests: int,
    max_records: int,
    *,
    input_ids: list[str] | None = None,
    schema_version: str = "1.0",
) -> Document:
    """Keep caller IDs, or assign positional IDs once and retain them on every handoff."""
    if input_ids is not None:
        _require(len(input_ids) == len(requests), "Input ID count does not match requests")
    results: list[Document] = []
    document: Document = {
        "schema_version": schema_version,
        "workflow_id": workflow_id,
        "results": results,
        "budget": {
            "max_requests": max_requests,
            "max_records": max_records,
            "attempted_requests": 0,
            "returned_records": 0,
            "uncertain_records": 0,
        },
        "attempts": [],
    }
    if schema_version == "1.1":
        document["reconciliations"] = []
    for index, requested in enumerate(requests, 1):
        _check_json_value(requested)
        results.append(
            {
                "input_id": input_ids[index - 1] if input_ids is not None else f"input-{index:06}",
                "requested": _clone_json(requested),
                "lookup_status": "not_attempted",
                "match_status": "not_assessed",
                "candidates": [],
                "missing_fields": [],
                "error": None,
                "notes": [],
            }
        )
    validate(document)
    return document


def upgrade_workflow(document: Document) -> Document:
    """Explicitly migrate a legacy checkpoint; preserve its inputs, evidence and accounting."""
    validate(document)
    result = _clone_json(document)
    if result["schema_version"] != "1.0":
        return result
    result["schema_version"] = "1.1"
    result["reconciliations"] = []
    for attempt in result["attempts"]:
        attempt["kind"] = "lookup"
    return result


def reconcile_attempt(
    document: Document, attempt_id: str, proof: Document, *, evidence_verified: bool = False
) -> Document:
    """Record a caller-verified per-attempt receipt, retaining the original uncertain attempt.

    The caller must authenticate the authoritative receipt; structural validation cannot do so.
    No network call, retry, result replacement, or automatic version upgrade occurs here.
    """
    validate(document)
    _require(document["schema_version"] == "1.1", "Reconciliation requires explicit schema upgrade")
    _require(evidence_verified is True, "Authoritative per-attempt proof must be verified")
    _check_json_value(proof)
    by_id = {a["attempt_id"]: a for a in document["attempts"]}
    reconciled = {e["attempt_id"] for e in document["reconciliations"]}
    receipts = {
        (e["proof"]["provider"], e["proof"]["evidence_id"]) for e in document["reconciliations"]
    }
    entry = {"attempt_id": attempt_id, "proof": proof}
    returned, reserved = _validate_reconciliation_entry(
        entry,
        f"$.reconciliations[{len(document['reconciliations'])}]",
        by_id,
        reconciled,
        receipts,
    )
    new_returned = document["budget"]["returned_records"] + returned
    _check_json_scalar(new_returned)
    result = _clone_json(document)
    result["reconciliations"].append({"attempt_id": attempt_id, "proof": _clone_json(proof)})
    result["budget"]["uncertain_records"] -= reserved
    result["budget"]["returned_records"] = new_returned
    return result


def _pending_input_ids(document: Document) -> list[str]:
    attempted = {key for attempt in document["attempts"] for key in attempt["input_ids"]}
    return [
        row["input_id"]
        for row in document["results"]
        if row["lookup_status"] == "not_attempted" and row["input_id"] not in attempted
    ]


def pending_input_ids(document: Document) -> list[str]:
    """Return only untouched inputs; pending/uncertain/error attempts never auto-retry."""
    validate(document)
    return _pending_input_ids(document)


def tighten_budget(document: Document, *, max_requests: int, max_records: int) -> Document:
    """Honor a narrower caller budget without refunding historical consumption."""
    validate(document)
    _require(_integer(max_requests) and _integer(max_records), "Invalid budget limits")
    _require(
        max_requests <= document["budget"]["max_requests"]
        and max_records <= document["budget"]["max_records"],
        "Cannot increase caller budget",
    )
    result = _clone_json(document)
    result["budget"].update(max_requests=max_requests, max_records=max_records)
    return result


def reserve_attempt(
    document: Document,
    input_ids: list[str],
    record_limit: int,
    *,
    authorized_retry: bool = False,
    kind: str = "lookup",
) -> Document:
    """Reserve before dispatch. Persist this copy before a call when checkpoints are requested."""
    validate(document)
    _require(isinstance(authorized_retry, bool), "Authorized retry flag must be a boolean")
    _require(_integer(record_limit), "Invalid record limit")
    _require(kind in ("lookup", "diagnostic"), "Invalid attempt kind")
    _require(
        kind == "lookup" or document["schema_version"] == "1.1",
        "Diagnostic requires explicit schema upgrade",
    )
    _require(
        isinstance(input_ids, list) and all(isinstance(item, str) for item in input_ids),
        "Input IDs must be a list of strings",
    )
    _require(
        (bool(input_ids) or kind == "diagnostic") and len(set(input_ids)) == len(input_ids),
        "Invalid input IDs",
    )
    _require(
        kind != "diagnostic" or (not input_ids and record_limit == 0),
        "Diagnostic must have no property inputs or records",
    )
    allowed = (
        {row["input_id"] for row in document["results"]}
        if authorized_retry
        else set(_pending_input_ids(document))
    )
    _require(set(input_ids) <= allowed, "Input unknown, already attempted or resolved")
    budget = document["budget"]
    _require(budget["attempted_requests"] < budget["max_requests"], "Request budget exhausted")
    _require(
        budget["returned_records"] + budget["uncertain_records"] + record_limit
        <= budget["max_records"],
        "Record budget exhausted",
    )
    # Preserve historical ledgers and actual consumption, but stop dispatch after any
    # provider response exceeded its reservation, even when the total budget has room.
    receipt_counts = {
        entry["attempt_id"]: entry["proof"]["returned_records"]
        for entry in document.get("reconciliations", [])
    }
    for attempt in document["attempts"]:
        returned = receipt_counts.get(attempt["attempt_id"], attempt["returned_records"])
        _require(
            returned is None or returned <= attempt["record_limit"],
            "Record budget exhausted after per-attempt overrun",
        )
    result = _clone_json(document)
    existing_ids = {attempt["attempt_id"] for attempt in result["attempts"]}
    serial = len(result["attempts"]) + 1
    while f"attempt-{serial:06}" in existing_ids:
        serial += 1
    result["attempts"].append(
        {
            "attempt_id": f"attempt-{serial:06}",
            "input_ids": list(input_ids),
            "state": "pending",
            "record_limit": record_limit,
            "returned_records": None,
        }
    )
    result["budget"]["attempted_requests"] += 1
    result["budget"]["uncertain_records"] += record_limit
    if result["schema_version"] == "1.1":
        result["attempts"][-1]["kind"] = kind
    return result


def complete_attempt(
    document: Document, attempt_id: str, state: str, returned_records: int | None = None
) -> Document:
    """Settle known counts, or retain the reservation for an uncertain outcome."""
    validate(document)
    _require(
        isinstance(state, str) and state in {"success", "error", "uncertain"},
        "Invalid completion state",
    )
    attempt_index: int | None = None
    target_attempt: Document | None = None
    for index, attempt in enumerate(document["attempts"]):
        if attempt["attempt_id"] == attempt_id:
            attempt_index = index
            target_attempt = attempt
            break
    if target_attempt is None or target_attempt["state"] != "pending":
        raise ValidationError("Attempt is not pending")
    assert attempt_index is not None
    if state != "uncertain" and (
        not isinstance(returned_records, int)
        or type(returned_records) is not int
        or returned_records < 0
    ):
        raise ValidationError("Known returned record count required")
    if target_attempt.get("kind") == "diagnostic":
        _require_at(
            f"$.attempts[{attempt_index}]",
            returned_records in (None, 0),
            "Diagnostic must have no property inputs or records",
        )
    if state == "uncertain":
        _require_at(
            f"$.attempts[{attempt_index}]",
            returned_records is None,
            "Uncertain result cannot claim known consumption",
        )
    new_returned: int | None = None
    if state != "uncertain":
        assert isinstance(returned_records, int)
        _check_json_scalar(returned_records)
        new_returned = document["budget"]["returned_records"] + returned_records
        _check_json_scalar(new_returned)
    result = _clone_json(document)
    settled = result["attempts"][attempt_index]
    settled["state"] = state
    settled["returned_records"] = returned_records
    if new_returned is not None:
        result["budget"]["uncertain_records"] -= settled["record_limit"]
        result["budget"]["returned_records"] = new_returned
    return result


def _observation_key(candidate: Any) -> tuple[str, str, str | None, str | None] | None:
    if not isinstance(candidate, dict):
        return None
    provenance = candidate.get("provenance")
    if not isinstance(provenance, dict):
        return None
    provider = provenance.get("provider")
    evidence_id = provenance.get("evidence_id")
    parcel_id = candidate.get("parcel_id")
    address = candidate.get("address")
    if (
        not isinstance(provider, str)
        or not isinstance(evidence_id, str)
        or (parcel_id is not None and not isinstance(parcel_id, str))
        or (address is not None and not isinstance(address, str))
    ):
        return None
    return (provider, evidence_id, parcel_id, address)


def set_result(document: Document, row: Document) -> Document:
    """Attach supplied/retrieved evidence without creating or refunding an API attempt."""
    validate(document)
    _require(isinstance(row, dict), "Result row must be an object")
    _check_json_value(row, max_depth=MAX_NESTING_DEPTH - 2)
    target_id = row.get("input_id")
    for index, current in enumerate(document["results"]):
        if current["input_id"] == target_id:
            _require(
                _json_equal(current["requested"], row.get("requested")),
                "Cannot change requested identity",
            )
            candidates = row.get("candidates")
            if not isinstance(candidates, list):
                raise ValidationError("Cannot discard existing candidate evidence")
            by_obs: dict[tuple[str, str, str | None, str | None], list[Document]] = {}
            for candidate in candidates:
                obs_key = _observation_key(candidate)
                if obs_key is not None:
                    by_obs.setdefault(obs_key, []).append(candidate)
            for old in current["candidates"]:
                old_key = _observation_key(old)
                _require(
                    old_key is not None
                    and any(_json_equal(old, new) for new in by_obs.get(old_key, ())),
                    "Cannot discard existing candidate evidence",
                )
            observations: dict[tuple[str, str, str | None, str | None], Document] = {}
            if candidates:
                for other_index, other in enumerate(document["results"]):
                    if other_index == index:
                        continue
                    for candidate in other["candidates"]:
                        obs_key = _observation_key(candidate)
                        if obs_key is not None:
                            observations[obs_key] = candidate
            _validate_result_row(
                row,
                f"$.results[{index}]",
                document["schema_version"],
                observations,
                None,
            )
            result = _clone_json(document)
            result["results"][index] = _clone_json(row)
            return result
    raise ValidationError("Unknown input ID")


def reuse_result(document: Document, source_id: str, target_id: str) -> Document:
    """Reuse success evidence only for identical requested identities; preserve output rows."""
    validate(document)
    rows: dict[str, tuple[int, Document]] = {
        row["input_id"]: (index, row) for index, row in enumerate(document["results"])
    }
    _require(source_id in rows and target_id in rows, "Unknown input ID")
    source_idx, source = rows[source_id]
    target_idx, target = rows[target_id]
    _require(source["lookup_status"] == "success", "Only successful evidence can be reused")
    _require(
        _json_equal(source["requested"], target["requested"]),
        "Cannot reuse different requested identity",
    )
    _require(
        target["lookup_status"] == "not_attempted"
        and all(target_id not in attempt["input_ids"] for attempt in document["attempts"]),
        "Target already attempted or resolved",
    )
    result = _clone_json(document)
    copied = _clone_json(result["results"][source_idx])
    copied["input_id"] = target_id
    result["results"][target_idx] = copied
    return result


def _write_checkpoint(data: str, path: Path, *, replace: bool) -> None:
    path = Path(path)
    _require(not path.is_symlink(), "Checkpoint destination cannot be a symlink")
    temporary: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=".regrid-checkpoint-", delete=False
        ) as stream:
            temporary = stream.name
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            os.replace(temporary, path)
            temporary = None
        else:
            try:
                os.link(temporary, path)
            except FileExistsError:
                raise
            except OSError:
                Path(temporary).unlink(missing_ok=True)
                temporary = None
                fd = os.open(
                    path,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                    0o600,
                )
                handle = None
                try:
                    handle = os.fdopen(fd, "wb")
                    with handle:
                        handle.write(data.encode("utf-8"))
                        handle.flush()
                        os.fsync(handle.fileno())
                except BaseException:
                    if handle is None:
                        os.close(fd)
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        pass
                    raise
    finally:
        if temporary is not None:
            Path(temporary).unlink(missing_ok=True)


def _reject_non_finite(_token: str) -> Any:
    raise ValidationError("$: Handoff must contain finite JSON values")


def save_checkpoint(
    document: Document, path: Path, *, requested: bool = False, replace: bool = False
) -> None:
    """Write atomically only on explicit request; no implicit overwrite or directory creation."""
    _require(requested is True, "Checkpoint must be explicitly requested")
    _require(isinstance(replace, bool), "Checkpoint replace flag must be a boolean")
    validate(document)
    try:
        serialized = json.dumps(document, indent=2, allow_nan=False)
    except ValueError as exc:
        raise ValidationError("$: Handoff must contain finite JSON values") from exc
    _write_checkpoint(serialized + "\n", path, replace=replace)


def load_checkpoint(path: Path) -> Document:
    """Load a caller-selected checkpoint; never reset its ledger or issue requests."""
    with Path(path).open(encoding="utf-8") as stream:
        try:
            document = json.load(stream, parse_constant=_reject_non_finite)
        except RecursionError as exc:
            raise ValidationError(_NESTING_LIMIT_ERROR) from exc
    validate(document)
    if not isinstance(document, dict):
        raise ValidationError("$: Invalid handoff fields")
    return document


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("validate", "pending", "save"):
        subparser = commands.add_parser(command)
        subparser.add_argument("checkpoint", type=Path, help="Input contract JSON")
        if command == "save":
            subparser.add_argument("destination", type=Path, help="Explicit checkpoint destination")
            subparser.add_argument(
                "--replace", action="store_true", help="Replace an existing file"
            )
    args = parser.parse_args()
    try:
        document = load_checkpoint(args.checkpoint)
    except json.JSONDecodeError as exc:
        print(f"Malformed JSON at line {exc.lineno}, column {exc.colno}; repair JSON syntax")
        return 1
    except UnicodeError:
        print("Malformed JSON encoding; save input as UTF-8")
        return 1
    except OSError:
        print("Cannot read input; check that the file exists and is readable")
        return 1
    except ValidationError as exc:
        print(f"Invalid handoff/checkpoint: {exc}")
        return 1
    except (ValueError, TypeError, KeyError, RecursionError):
        print("Invalid handoff/checkpoint at $; check JSON types and nesting")
        return 1
    if args.command == "save":
        try:
            try:
                serialized = json.dumps(document, indent=2, allow_nan=False)
            except ValueError as exc:
                raise ValidationError("$: Handoff must contain finite JSON values") from exc
            _write_checkpoint(serialized + "\n", args.destination, replace=args.replace)
        except FileExistsError:
            print(
                "Checkpoint already exists; choose another destination or explicitly use --replace"
            )
            return 1
        except ValidationError as exc:
            print(f"Cannot save checkpoint: {exc}")
            return 1
        except OSError:
            print("Cannot write checkpoint; check the destination parent exists and is writable")
            return 1
        print("Saved checkpoint")
    else:
        print(
            json.dumps(_pending_input_ids(document))
            if args.command == "pending"
            else "Valid handoff/checkpoint"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
