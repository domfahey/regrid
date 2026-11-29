"""Offline, immutable handoff and checkpoint helpers. Never calls APIs or reads credentials."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from copy import deepcopy
from pathlib import Path
from typing import Any

Document = dict[str, Any]


class ValidationError(ValueError):
    """A diagnostic containing only fixed invariants and structural field paths."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValidationError(message)


def _integer(value: Any) -> bool:
    return type(value) is int and value >= 0


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _keys(value: Any, expected: set[str], message: str) -> None:
    _require(isinstance(value, dict) and set(value) == expected, message)


def _number(value: Any) -> bool:
    return type(value) in {int, float}


def _validate_request(request: Any, version: str) -> None:
    _require(isinstance(request, dict), "Invalid requested query")
    if "query_type" not in request:
        _keys(request, {"address", "parcel_id", "scope"}, "Invalid requested fields")
        _require(all(v is None or _text(v) for v in request.values()), "Invalid requested value")
        _require(bool(request["address"] or request["parcel_id"]), "Missing requested identity")
        return
    _require(version == "1.1", "Typed requested query requires schema 1.1")
    kind = request["query_type"]
    if kind == "owner":
        _keys(request, {"query_type", "owner", "scope"}, "Invalid owner query fields")
        _require(_text(request["owner"]) and _text(request["scope"]), "Owner scope required")
    elif kind == "point":
        _keys(request, {"query_type", "lat", "lon", "radius"}, "Invalid point query fields")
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
        _keys(request, {"query_type", "bbox"}, "Invalid area query fields")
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
        _keys(request, {"query_type", "scope", "filters"}, "Invalid filter query fields")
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


def _check_nesting(value: Any, max_depth: int = 100) -> None:
    """Reject deeply nested containers iteratively before deepcopy or json.dumps."""
    stack: list[tuple[Any, int]] = [(value, 0)]
    while stack:
        current, depth = stack.pop()
        if isinstance(current, dict):
            next_depth = depth + 1
            if next_depth > max_depth:
                raise ValidationError("$: Handoff nesting exceeds checkpoint limit")
            for item in current.values():
                if isinstance(item, (dict, list, tuple)):
                    stack.append((item, next_depth))
        elif isinstance(current, (list, tuple)):
            next_depth = depth + 1
            if next_depth > max_depth:
                raise ValidationError("$: Handoff nesting exceeds checkpoint limit")
            for item in current:
                if isinstance(item, (dict, list, tuple)):
                    stack.append((item, next_depth))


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
            stack.extend(zip(a, b))
            continue
        if isinstance(a, (dict, list, tuple)) or isinstance(b, (dict, list, tuple)):
            return False
        if a != b:
            return False
    return True


def validate(document: Document) -> None:
    """Check identity, evidence, status, and ledger invariants without changing data."""
    _validate(document, check_budget=True)


def _validate(document: Document, *, check_budget: bool, check_json: bool = True) -> str | None:
    path = "$"

    def require(condition: bool, message: str, field: str = "") -> None:
        _require(condition, f"{path}{'.' + field if field else ''}: {message}")

    def keys(value: Any, expected: set[str], message: str) -> None:
        require(isinstance(value, dict) and set(value) == expected, message)

    version = document.get("schema_version") if isinstance(document, dict) else None
    keys(
        document,
        {"schema_version", "workflow_id", "results", "budget", "attempts"}
        | ({"reconciliations"} if version == "1.1" else set()),
        "Invalid handoff fields",
    )
    _check_nesting(document)
    serialized: str | None = None
    if check_json:
        try:
            serialized = json.dumps(document, indent=2, allow_nan=False)
        except RecursionError as exc:
            raise ValidationError("$: Handoff nesting exceeds checkpoint limit") from exc
        except (TypeError, ValueError) as exc:
            raise ValidationError("$: Handoff must contain finite JSON values") from exc
    if not isinstance(version, str) or version not in ("1.0", "1.1"):
        raise ValidationError(f"{path}.schema_version: Unsupported schema version")
    require(_text(document.get("workflow_id")), "Missing workflow ID", "workflow_id")
    rows = document.get("results")
    if not isinstance(rows, list):
        raise ValidationError(f"{path}.results: Invalid results")
    ids: set[str] = set()
    observations: dict[tuple[str, str, str | None, str | None], Document] = {}
    for row_index, row in enumerate(rows):
        path = f"$.results[{row_index}]"
        keys(
            row,
            {
                "input_id",
                "requested",
                "lookup_status",
                "match_status",
                "candidates",
                "missing_fields",
                "error",
                "notes",
            },
            "Invalid result fields",
        )
        key = row.get("input_id")
        require(_text(key) and key not in ids, "Invalid or duplicate input ID", "input_id")
        ids.add(key)
        request = row.get("requested")
        try:
            _validate_request(request, version)
        except ValidationError as exc:
            raise ValidationError(f"{path}.requested: {exc}") from exc
        lookup, match = row.get("lookup_status"), row.get("match_status")
        require(
            isinstance(lookup, str) and lookup in {"success", "error", "not_attempted"},
            "Invalid lookup status; expected success, error, or not_attempted",
            "lookup_status",
        )
        require(
            isinstance(match, str)
            and match in {"confirmed", "ambiguous", "unmatched", "not_assessed"},
            "Invalid match status; expected confirmed, ambiguous, unmatched, or not_assessed",
            "match_status",
        )
        require((lookup == "success") == (match != "not_assessed"), "Inconsistent status pair")
        candidates = row.get("candidates")
        require(isinstance(candidates, list), "Invalid candidates")
        if lookup == "not_attempted":
            require(not candidates, "Not-attempted status cannot contain candidate evidence")
        if match in {"confirmed", "ambiguous"}:
            require(bool(candidates), "Match requires candidate evidence")
        for candidate_index, candidate in enumerate(candidates):
            path = f"$.results[{row_index}].candidates[{candidate_index}]"
            keys(
                candidate,
                {"parcel_id", "address", "facts", "provenance"},
                "Invalid candidate fields",
            )
            for field in ("parcel_id", "address"):
                require(
                    field in candidate and (candidate[field] is None or _text(candidate[field])),
                    "Invalid candidate identity",
                )
            require(isinstance(candidate.get("facts"), dict), "Invalid candidate facts")
            provenance = candidate.get("provenance")
            keys(
                provenance,
                {"provider", "retrieved_at", "source_refreshed_at", "source_url", "evidence_id"},
                "Invalid evidence provenance fields",
            )
            for field in ("provider", "evidence_id"):
                require(_text(provenance.get(field)), "Missing evidence provenance")
            for field in ("retrieved_at", "source_refreshed_at", "source_url"):
                require(
                    field in provenance and (provenance[field] is None or _text(provenance[field])),
                    "Invalid evidence provenance",
                )
            observation_key = (
                provenance["provider"],
                provenance["evidence_id"],
                candidate["parcel_id"],
                candidate["address"],
            )
            previous = observations.get(observation_key)
            require(
                previous is None or _json_equal(previous, candidate),
                "Conflicting snapshots share one source observation",
            )
            observations[observation_key] = candidate
        path = f"$.results[{row_index}]"
        for field in ("missing_fields", "notes"):
            require(
                isinstance(row.get(field), list) and all(_text(x) for x in row[field]),
                "Invalid result annotations",
            )
        require(
            len(set(row["missing_fields"])) == len(row["missing_fields"]),
            "Duplicate missing fields",
        )
        error = row.get("error")
        if lookup == "error":
            keys(error, {"category", "message", "outcome_uncertain"}, "Invalid error fields")
            require(
                isinstance(error, dict)
                and _text(error.get("category"))
                and _text(error.get("message"))
                and type(error.get("outcome_uncertain")) is bool,
                "Missing error details",
            )
        else:
            require(error is None, "Error details conflict with lookup status")
    path = "$.budget"
    budget = document.get("budget")
    fields = {
        "max_requests",
        "max_records",
        "attempted_requests",
        "returned_records",
        "uncertain_records",
    }
    if not isinstance(budget, dict) or set(budget) != fields:
        raise ValidationError(f"{path}: Invalid budget")
    require(all(_integer(v) for v in budget.values()), "Invalid budget counters")
    path = "$.attempts"
    attempts = document.get("attempts")
    if not isinstance(attempts, list):
        raise ValidationError(f"{path}: Invalid attempt ledger")
    attempt_ids: set[str] = set()
    consumed = uncertain = 0
    for attempt_index, attempt in enumerate(attempts):
        path = f"$.attempts[{attempt_index}]"
        keys(
            attempt,
            {"attempt_id", "input_ids", "state", "record_limit", "returned_records"}
            | ({"kind"} if version == "1.1" else set()),
            "Invalid attempt ledger entry",
        )
        key = attempt.get("attempt_id")
        require(_text(key) and key not in attempt_ids, "Invalid attempt ID", "attempt_id")
        attempt_ids.add(key)
        inputs = attempt.get("input_ids")
        kind = attempt.get("kind", "lookup")
        require(kind in ("lookup", "diagnostic"), "Invalid attempt kind")
        require(
            isinstance(inputs, list)
            and (bool(inputs) or kind == "diagnostic")
            and all(_text(x) for x in inputs),
            "Invalid attempt input IDs",
        )
        require(len(set(inputs)) == len(inputs) and set(inputs) <= ids, "Unknown attempt input IDs")
        state = attempt.get("state")
        require(
            isinstance(state, str) and state in {"pending", "success", "error", "uncertain"},
            "Invalid attempt state; expected pending, success, error, or uncertain",
            "state",
        )
        limit, returned = attempt.get("record_limit"), attempt.get("returned_records")
        require(_integer(limit), "Invalid record reservation")
        if kind == "diagnostic":
            require(
                not inputs and limit == 0 and returned in (None, 0),
                "Diagnostic must have no property inputs or records",
            )
        if state in {"pending", "uncertain"}:
            require(returned is None, "Uncertain result cannot claim known consumption")
            uncertain += limit
        else:
            require(_integer(returned), "Settled result requires known consumption")
            consumed += returned
    if version == "1.1":
        path = "$.reconciliations"
        entries = document["reconciliations"]
        require(isinstance(entries, list), "Invalid reconciliation ledger")
        reconciled: set[str] = set()
        by_id = {a["attempt_id"]: a for a in attempts}
        receipts: set[tuple[str, str]] = set()
        for index, entry in enumerate(entries):
            path = f"$.reconciliations[{index}]"
            keys(entry, {"attempt_id", "proof"}, "Invalid reconciliation fields")
            key = entry["attempt_id"]
            require(
                _text(key) and key in by_id and key not in reconciled,
                "Unknown or already reconciled attempt",
            )
            attempt = by_id[key]
            require(attempt["state"] == "uncertain", "Only uncertain attempts can be reconciled")
            proof = entry["proof"]
            keys(
                proof,
                {
                    "provider",
                    "evidence_id",
                    "retrieved_at",
                    "attempt_id",
                    "returned_records",
                    "source_url",
                },
                "Invalid reconciliation proof",
            )
            require(
                all(_text(proof[f]) for f in ("provider", "evidence_id", "retrieved_at")),
                "Missing reconciliation proof provenance",
            )
            require(
                proof["attempt_id"] == key and _integer(proof["returned_records"]),
                "Reconciliation proof attempt or count mismatch",
            )
            require(
                proof["source_url"] is None or _text(proof["source_url"]),
                "Invalid reconciliation proof source",
            )
            receipt = (proof["provider"], proof["evidence_id"])
            require(receipt not in receipts, "Reconciliation receipt already used")
            receipts.add(receipt)
            if attempt.get("kind") == "diagnostic":
                require(proof["returned_records"] == 0, "Diagnostic cannot return property records")
            reconciled.add(key)
            uncertain -= attempt["record_limit"]
            consumed += proof["returned_records"]
    if not check_budget:
        return serialized
    path = "$.budget"
    for field, expected in (
        ("attempted_requests", len(attempts)),
        ("returned_records", consumed),
        ("uncertain_records", uncertain),
    ):
        require(budget[field] == expected, "Budget does not match attempt ledger", field)
    return serialized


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
        _check_nesting(requested)
        results.append(
            {
                "input_id": input_ids[index - 1] if input_ids is not None else f"input-{index:06}",
                "requested": deepcopy(requested),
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
    result = deepcopy(document)
    if result["schema_version"] != "1.0":
        return result
    result["schema_version"] = "1.1"
    result["reconciliations"] = []
    for attempt in result["attempts"]:
        attempt["kind"] = "lookup"
    validate(result)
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
    _check_nesting(proof)
    result = deepcopy(document)
    result["reconciliations"].append({"attempt_id": attempt_id, "proof": deepcopy(proof)})
    # The validator is the sole authority on the new entry; counters are adjusted only after it.
    _validate(result, check_budget=False, check_json=True)
    attempt = next(a for a in result["attempts"] if a["attempt_id"] == attempt_id)
    result["budget"]["uncertain_records"] -= attempt["record_limit"]
    result["budget"]["returned_records"] += proof["returned_records"]
    _validate(result, check_budget=True, check_json=False)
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
    result = deepcopy(document)
    result["budget"].update(max_requests=max_requests, max_records=max_records)
    validate(result)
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
    result = deepcopy(document)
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
    validate(result)
    return result


def complete_attempt(
    document: Document, attempt_id: str, state: str, returned_records: int | None = None
) -> Document:
    """Settle known counts, or retain the reservation for an uncertain outcome."""
    validate(document)
    _require(state in {"success", "error", "uncertain"}, "Invalid completion state")
    result = deepcopy(document)
    attempt = next((a for a in result["attempts"] if a["attempt_id"] == attempt_id), None)
    if attempt is None or attempt["state"] != "pending":
        raise ValidationError("Attempt is not pending")
    attempt["state"] = state
    attempt["returned_records"] = returned_records
    if state != "uncertain":
        if (
            not isinstance(returned_records, int)
            or type(returned_records) is not int
            or returned_records < 0
        ):
            raise ValidationError("Known returned record count required")
        result["budget"]["uncertain_records"] -= attempt["record_limit"]
        result["budget"]["returned_records"] += returned_records
    validate(result)
    return result


def _set_result_validated(document: Document, row: Document) -> Document:
    _require(isinstance(row, dict), "Result row must be an object")
    _check_nesting(row)
    result = deepcopy(document)
    for index, current in enumerate(result["results"]):
        if current["input_id"] == row.get("input_id"):
            _require(
                _json_equal(current["requested"], row.get("requested")),
                "Cannot change requested identity",
            )
            _require(
                isinstance(row.get("candidates"), list)
                and all(
                    any(_json_equal(old, new) for new in row["candidates"])
                    for old in current["candidates"]
                ),
                "Cannot discard existing candidate evidence",
            )
            result["results"][index] = deepcopy(row)
            validate(result)
            return result
    raise ValidationError("Unknown input ID")


def set_result(document: Document, row: Document) -> Document:
    """Attach supplied/retrieved evidence without creating or refunding an API attempt."""
    validate(document)
    return _set_result_validated(document, row)


def reuse_result(document: Document, source_id: str, target_id: str) -> Document:
    """Reuse success evidence only for identical requested identities; preserve output rows."""
    validate(document)
    rows = {row["input_id"]: row for row in document["results"]}
    _require(source_id in rows and target_id in rows, "Unknown input ID")
    source, target = rows[source_id], rows[target_id]
    _require(source["lookup_status"] == "success", "Only successful evidence can be reused")
    _require(
        _json_equal(source["requested"], target["requested"]),
        "Cannot reuse different requested identity",
    )
    _require(target_id in _pending_input_ids(document), "Target already attempted or resolved")
    copied = deepcopy(source)
    copied["input_id"] = target_id
    return _set_result_validated(document, copied)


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
        else:
            try:
                os.link(temporary, path)
            except FileExistsError:
                raise
            except OSError:
                Path(temporary).unlink(missing_ok=True)
                temporary = None
                handle = open(path, "xb")
                try:
                    with handle:
                        handle.write(data.encode("utf-8"))
                        handle.flush()
                        os.fsync(handle.fileno())
                except BaseException:
                    path.unlink(missing_ok=True)
                    raise
    finally:
        if temporary is not None:
            Path(temporary).unlink(missing_ok=True)


def save_checkpoint(
    document: Document, path: Path, *, requested: bool = False, replace: bool = False
) -> None:
    """Write atomically only on explicit request; no implicit overwrite or directory creation."""
    _require(requested is True, "Checkpoint must be explicitly requested")
    _require(isinstance(replace, bool), "Checkpoint replace flag must be a boolean")
    serialized = _validate(document, check_budget=True, check_json=True)
    assert serialized is not None
    _write_checkpoint(serialized + "\n", path, replace=replace)


def _load_checkpoint(path: Path) -> tuple[Document, str]:
    with Path(path).open(encoding="utf-8") as stream:
        try:
            document = json.load(stream)
        except RecursionError as exc:
            raise ValidationError("$: Handoff nesting exceeds checkpoint limit") from exc
    serialized = _validate(document, check_budget=True, check_json=True)
    assert serialized is not None
    return document, serialized


def load_checkpoint(path: Path) -> Document:
    """Load a caller-selected checkpoint; never reset its ledger or issue requests."""
    return _load_checkpoint(path)[0]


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
        document, serialized = _load_checkpoint(args.checkpoint)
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
