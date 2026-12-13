"""Behavioral regressions for versioned, offline workflow composition."""

import importlib.util
import json
from copy import deepcopy
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "plugins/regrid-research/skills/property-research/scripts/workflow.py"
)
SPEC = importlib.util.spec_from_file_location("composition_workflow", SCRIPT)
assert SPEC and SPEC.loader
workflow = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(workflow)


def legacy():
    return workflow.new_workflow(
        "legacy", [{"address": "12 Example Ave", "parcel_id": None, "scope": None}], 3, 2
    )


QUERIES = [
    {"query_type": "owner", "owner": "Example LLC", "scope": "us/nj/camden"},
    {"query_type": "point", "lat": 39.9, "lon": -75.1, "radius": 10},
    {"query_type": "area", "bbox": [-75.2, 39.8, -75.0, 40.0]},
    {
        "query_type": "filter",
        "scope": "us/nj/camden",
        "filters": {"owner": {"eq": "Example LLC"}},
    },
]


@pytest.mark.parametrize("query", QUERIES)
def test_versioned_query_roundtrip_without_invented_identity(query, tmp_path):
    original = deepcopy(query)
    doc = workflow.new_workflow("query", [query, query], 2, 2, schema_version="1.1")
    assert doc["results"][0]["requested"] == original
    assert query == original
    doc = workflow.reserve_attempt(doc, ["input-000001"], 1)
    workflow.save_checkpoint(doc, tmp_path / "query.json", requested=True)
    resumed = workflow.load_checkpoint(tmp_path / "query.json")
    assert resumed == doc
    assert workflow.pending_input_ids(resumed) == ["input-000002"]


def test_legacy_version_is_preserved_until_explicit_upgrade(tmp_path):
    doc = legacy()
    assert doc["schema_version"] == "1.0"
    workflow.save_checkpoint(doc, tmp_path / "old.json", requested=True)
    assert workflow.load_checkpoint(tmp_path / "old.json") == doc
    upgraded = workflow.upgrade_workflow(doc)
    assert upgraded == {**doc, "schema_version": "1.1", "reconciliations": []}
    assert doc["schema_version"] == "1.0"
    assert workflow.upgrade_workflow(upgraded) == upgraded
    with pytest.raises(ValueError, match="Typed requested query requires schema 1.1"):
        workflow.new_workflow("old", [QUERIES[0]], 1, 1)


@pytest.mark.parametrize(
    ("query", "message"),
    [
        ({"query_type": "owner", "owner": "Example LLC", "scope": None}, "Owner scope required"),
        (
            {"query_type": "point", "lat": 91, "lon": 0, "radius": 1},
            "Invalid point coordinates or radius",
        ),
        (
            {"query_type": "point", "lat": True, "lon": 0, "radius": 1},
            "Invalid point coordinates or radius",
        ),
        (
            {"query_type": "point", "lat": 0, "lon": 0, "radius": 0},
            "Invalid point coordinates or radius",
        ),
        ({"query_type": "area", "bbox": [2, 1, 1, 3]}, "Invalid bounding box bounds"),
        ({"query_type": "filter", "scope": "us/nj", "filters": []}, "Scoped filters required"),
        (
            {
                "query_type": "filter",
                "scope": "us/nj",
                "filters": [{"field": "owner", "operator": "sql", "value": "x"}],
            },
            "Scoped filters required",
        ),
        ({"query_type": "unknown"}, "Invalid requested query type"),
        (
            {"query_type": "filter", "scope": "us/nj", "filters": {}},
            "Scoped filters required",
        ),
        (
            {"query_type": "filter", "scope": "us/nj", "filters": "owner=Example"},
            "Scoped filters required",
        ),
        (
            {"query_type": "filter", "scope": "us/nj", "filters": {"  ": {"eq": "Example"}}},
            "Invalid filter fields or operators",
        ),
        (
            {"query_type": "filter", "scope": "us/nj", "filters": {"owner": "Example LLC"}},
            "Invalid filter fields or operators",
        ),
        (
            {"query_type": "filter", "scope": "us/nj", "filters": {"owner": {}}},
            "Invalid filter fields or operators",
        ),
        (
            {"query_type": "filter", "scope": "us/nj", "filters": {"owner": {"  ": "Example"}}},
            "Invalid filter fields or operators",
        ),
    ],
)
def test_query_rejects_unbounded_or_invalid_input(query, message):
    before = deepcopy(query)
    with pytest.raises(ValueError, match=message):
        workflow.new_workflow("invalid", [query], 1, 1, schema_version="1.1")
    assert query == before


def uncertain():
    doc = workflow.reserve_attempt(legacy(), ["input-000001"], 2)
    return workflow.complete_attempt(doc, "attempt-000001", "uncertain")


def proof(count=1):
    return {
        "provider": "Regrid",
        "evidence_id": "receipt-1",
        "retrieved_at": "2026-10-28T12:00:00Z",
        "attempt_id": "attempt-000001",
        "returned_records": count,
        "source_url": None,
    }


@pytest.mark.parametrize(
    "version,state,next_kind",
    [
        (version, state, next_kind)
        for version, state in [("1.0", "success"), ("1.1", "error"), ("1.1", "receipt")]
        for next_kind in ("lookup", "retry", "diagnostic")
        if version == "1.1" or next_kind != "diagnostic"
    ],
)
def test_per_attempt_overrun_blocks_new_retrievals_without_rewriting_history(
    version, state, next_kind, tmp_path
):
    requests = [
        {"address": address, "parcel_id": None, "scope": None}
        for address in ("12 Example Ave", "14 Example Ave")
    ]
    doc = workflow.new_workflow("overrun", requests, 4, 10, schema_version=version)
    doc = workflow.reserve_attempt(doc, ["input-000001"], 1)
    doc = workflow.complete_attempt(
        doc,
        "attempt-000001",
        "uncertain" if state == "receipt" else state,
        None if state == "receipt" else 2,
    )
    original_attempts = deepcopy(doc["attempts"])
    if state == "receipt":
        doc = workflow.reconcile_attempt(doc, "attempt-000001", proof(2), evidence_verified=True)
    before = deepcopy(doc)
    workflow.validate(doc)
    workflow.save_checkpoint(doc, tmp_path / "overrun.json", requested=True)
    assert workflow.load_checkpoint(tmp_path / "overrun.json") == before
    assert doc["attempts"] == original_attempts
    assert doc["budget"]["returned_records"] == 2
    with pytest.raises(workflow.ValidationError, match="Record budget.*overrun"):
        workflow.reserve_attempt(
            doc,
            []
            if next_kind == "diagnostic"
            else ["input-000001" if next_kind == "retry" else "input-000002"],
            0 if next_kind == "diagnostic" else 1,
            authorized_retry=next_kind == "retry",
            kind="diagnostic" if next_kind == "diagnostic" else "lookup",
        )
    assert doc == before


def test_reconciliation_preserves_attempt_history_results_and_exact_counts(tmp_path):
    old = uncertain()
    doc = workflow.upgrade_workflow(old)
    before = deepcopy(doc)
    reconciled = workflow.reconcile_attempt(doc, "attempt-000001", proof(), evidence_verified=True)
    assert doc == before
    assert reconciled["attempts"] == before["attempts"]
    assert reconciled["results"] == before["results"]
    assert reconciled["budget"] == {**doc["budget"], "returned_records": 1, "uncertain_records": 0}
    assert reconciled["reconciliations"] == [{"attempt_id": "attempt-000001", "proof": proof()}]
    assert workflow.pending_input_ids(reconciled) == []
    with pytest.raises(ValueError, match="already attempted or resolved"):
        workflow.reserve_attempt(reconciled, ["input-000001"], 1)
    workflow.save_checkpoint(reconciled, tmp_path / "receipt.json", requested=True)
    assert workflow.load_checkpoint(tmp_path / "receipt.json") == reconciled
    with pytest.raises(ValueError, match="Unknown or already reconciled attempt"):
        workflow.reconcile_attempt(reconciled, "attempt-000001", proof(), evidence_verified=True)
    assert reconciled["reconciliations"] == [{"attempt_id": "attempt-000001", "proof": proof()}]


@pytest.mark.parametrize("count", [0, 7])
def test_reconciliation_retains_zero_and_provider_overshoot(count):
    doc = workflow.upgrade_workflow(uncertain())
    reconciled = workflow.reconcile_attempt(
        doc, "attempt-000001", proof(count), evidence_verified=True
    )
    assert reconciled["budget"]["returned_records"] == count
    assert reconciled["budget"]["uncertain_records"] == 0
    if count > 2:
        with pytest.raises(ValueError, match="budget"):
            workflow.reserve_attempt(reconciled, ["input-000001"], 0, authorized_retry=True)


@pytest.mark.parametrize(
    "receipt,verified,message",
    [
        (proof(), False, "Authoritative per-attempt proof must be verified"),
        (None, True, "Invalid reconciliation proof"),
        ({}, True, "Invalid reconciliation proof"),
        (
            {**proof(), "attempt_id": "forged-other-attempt"},
            True,
            "Reconciliation proof attempt or count mismatch",
        ),
        ({**proof(), "provider": " "}, True, "Missing reconciliation proof provenance"),
        (
            {**proof(), "returned_records": -1},
            True,
            "Reconciliation proof attempt or count mismatch",
        ),
        (
            {**proof(), "returned_records": True},
            True,
            "Reconciliation proof attempt or count mismatch",
        ),
    ],
)
def test_reconciliation_rejects_unverified_missing_and_mismatched_proof(receipt, verified, message):
    doc = workflow.upgrade_workflow(uncertain())
    before = deepcopy(doc)
    with pytest.raises(ValueError, match=message):
        workflow.reconcile_attempt(doc, "attempt-000001", receipt, evidence_verified=verified)
    assert doc == before


def test_reconciliation_requires_explicit_upgrade_and_uncertain_attempt():
    old = uncertain()
    with pytest.raises(ValueError, match="Reconciliation requires explicit schema upgrade"):
        workflow.reconcile_attempt(old, "attempt-000001", proof(), evidence_verified=True)
    doc = workflow.upgrade_workflow(legacy())
    doc = workflow.reserve_attempt(doc, ["input-000001"], 1)
    for state in ["pending", "success", "error"]:
        settled = (
            doc
            if state == "pending"
            else workflow.complete_attempt(doc, "attempt-000001", state, 0)
        )
        with pytest.raises(ValueError, match="Only uncertain attempts can be reconciled"):
            workflow.reconcile_attempt(settled, "attempt-000001", proof(), evidence_verified=True)


def test_diagnostic_attempt_is_charged_without_consuming_property_input():
    doc = workflow.upgrade_workflow(legacy())
    doc = workflow.reserve_attempt(doc, [], 0, kind="diagnostic")
    assert doc["attempts"][0]["kind"] == "diagnostic"
    assert doc["budget"]["attempted_requests"] == 1
    assert workflow.pending_input_ids(doc) == ["input-000001"]
    doc = workflow.complete_attempt(doc, "attempt-000001", "success", 0)
    doc = workflow.reserve_attempt(doc, ["input-000001"], 1)
    assert doc["attempts"][1]["kind"] == "lookup"
    for inputs, count in [(["input-000001"], 0), ([], 1)]:
        with pytest.raises(ValueError, match="Diagnostic must have no property inputs or records"):
            workflow.reserve_attempt(
                workflow.upgrade_workflow(legacy()), inputs, count, kind="diagnostic"
            )


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (
            lambda d: d["reconciliations"].append(deepcopy(d["reconciliations"][0])),
            "Unknown or already reconciled attempt",
        ),
        (
            lambda d: d["reconciliations"][0]["proof"].update(attempt_id="unknown"),
            "Reconciliation proof attempt or count mismatch",
        ),
        (
            lambda d: d["reconciliations"][0]["proof"].update(returned_records=0),
            "Budget does not match attempt ledger",
        ),
        (
            lambda d: d["attempts"][0].update(state="success", returned_records=1),
            "Only uncertain attempts can be reconciled",
        ),
        (
            lambda d: d["reconciliations"][0]["proof"].pop("evidence_id"),
            "Invalid reconciliation proof",
        ),
        (lambda d: d["budget"].update(uncertain_records=2), "Budget does not match attempt ledger"),
    ],
)
def test_checkpoint_rejects_forged_reconciliation_links_and_accounting(mutate, message, tmp_path):
    doc = workflow.reconcile_attempt(
        workflow.upgrade_workflow(uncertain()), "attempt-000001", proof(), evidence_verified=True
    )
    mutate(doc)
    before = deepcopy(doc)
    path = tmp_path / "tampered.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        workflow.load_checkpoint(path)
    assert doc == before


def test_receipt_cannot_be_reused_for_another_attempt():
    doc = workflow.upgrade_workflow(uncertain())
    doc = workflow.reconcile_attempt(doc, "attempt-000001", proof(0), evidence_verified=True)
    doc = workflow.reserve_attempt(doc, ["input-000001"], 2, authorized_retry=True)
    doc = workflow.complete_attempt(doc, "attempt-000002", "uncertain")
    before = deepcopy(doc)
    second = {**proof(), "attempt_id": "attempt-000002"}
    with pytest.raises(ValueError, match="receipt"):
        workflow.reconcile_attempt(doc, "attempt-000002", second, evidence_verified=True)
    assert doc == before
    second["evidence_id"] = "receipt-2"
    reconciled = workflow.reconcile_attempt(doc, "attempt-000002", second, evidence_verified=True)
    assert reconciled["reconciliations"][:1] == doc["reconciliations"]
    assert reconciled["budget"]["attempted_requests"] == 2
    assert reconciled["budget"]["returned_records"] == 1
    assert reconciled["budget"]["uncertain_records"] == 0


def test_upgrade_and_reconciliation_preserve_existing_evidence():
    doc = uncertain()
    doc["results"][0].update(lookup_status="success", match_status="confirmed")
    doc["results"][0]["candidates"] = [
        {
            "parcel_id": "parcel-1",
            "address": None,
            "facts": {"owner": "Example LLC"},
            "provenance": {
                "provider": "Supplied",
                "retrieved_at": None,
                "source_refreshed_at": None,
                "source_url": None,
                "evidence_id": "supplied-1",
            },
        }
    ]
    before = deepcopy(doc)
    upgraded = workflow.upgrade_workflow(doc)
    assert upgraded["attempts"] == [{**doc["attempts"][0], "kind": "lookup"}]
    reconciled = workflow.reconcile_attempt(
        upgraded, "attempt-000001", proof(), evidence_verified=True
    )
    assert reconciled["results"] == doc["results"]
    assert doc == before


def test_diagnostic_error_and_uncertainty_remain_charged_without_retry():
    doc = workflow.new_workflow("diagnostic", [QUERIES[0]], 1, 2, schema_version="1.1")
    reserved = workflow.reserve_attempt(doc, [], 0, kind="diagnostic")
    before = deepcopy(reserved)
    for state, count in [("success", 1), ("error", 1)]:
        with pytest.raises(ValueError, match="Diagnostic must have no property inputs or records"):
            workflow.complete_attempt(reserved, "attempt-000001", state, count)
        assert reserved == before
    for state, count in [("uncertain", None), ("error", 0)]:
        complete = workflow.complete_attempt(reserved, "attempt-000001", state, count)
        assert workflow.pending_input_ids(complete) == ["input-000001"]
        with pytest.raises(ValueError, match="Request budget exhausted"):
            workflow.reserve_attempt(complete, ["input-000001"], 1)


def test_filter_preserves_nested_json_and_defers_endpoint_operator_validation():
    query = {
        "query_type": "filter",
        "scope": "us/nj",
        "filters": {"owner": {"future_operator": ["a", {"b": None}]}},
    }
    doc = workflow.new_workflow("filter", [query], 1, 1, schema_version="1.1")
    assert doc["results"][0]["requested"] == query


def test_json_schema_and_runtime_agree_on_versioned_structural_contract():
    import jsonschema

    schema = json.loads(
        (SCRIPT.parent.parent / "references/result.schema.json").read_text(encoding="utf-8")
    )
    validator = jsonschema.Draft202012Validator(schema)
    validator.check_schema(schema)
    old = legacy()
    new = workflow.upgrade_workflow(uncertain())
    reconciled = workflow.reconcile_attempt(new, "attempt-000001", proof(), evidence_verified=True)
    diagnostic = workflow.reserve_attempt(workflow.upgrade_workflow(old), [], 0, kind="diagnostic")
    valid = [old, new, reconciled, diagnostic] + [
        workflow.new_workflow("query", [query], 1, 1, schema_version="1.1") for query in QUERIES
    ]
    for doc in valid:
        validator.validate(doc)
        workflow.validate(doc)
    invalid = []
    for doc in valid:
        item = deepcopy(doc)
        item["extra"] = True
        invalid.append(item)
    item = deepcopy(new)
    item["schema_version"] = "1.0"
    invalid.append(item)
    item = deepcopy(new)
    del item["attempts"][0]["kind"]
    invalid.append(item)
    item = deepcopy(valid[-1])
    item["schema_version"] = "1.0"
    item.pop("reconciliations")
    invalid.append(item)
    for doc in invalid:
        assert not validator.is_valid(doc)
        with pytest.raises(ValueError):
            workflow.validate(doc)


def test_reconciliation_reports_actual_reason_not_budget_counters():
    doc = workflow.upgrade_workflow(legacy())
    doc = workflow.reserve_attempt(doc, ["input-000001"], 1)
    for state in ["success", "error"]:
        settled = workflow.complete_attempt(doc, "attempt-000001", state, 0)
        with pytest.raises(workflow.ValidationError, match="Only uncertain attempts"):
            workflow.reconcile_attempt(settled, "attempt-000001", proof(), evidence_verified=True)
    reconciled = workflow.reconcile_attempt(
        workflow.upgrade_workflow(uncertain()), "attempt-000001", proof(), evidence_verified=True
    )
    with pytest.raises(workflow.ValidationError, match="already reconciled"):
        workflow.reconcile_attempt(reconciled, "attempt-000001", proof(), evidence_verified=True)


def test_reconcile_unknown_attempt_and_bad_proof_use_validator_messages():
    doc = workflow.upgrade_workflow(uncertain())
    with pytest.raises(workflow.ValidationError, match="Unknown or already reconciled attempt"):
        workflow.reconcile_attempt(doc, "attempt-999999", proof(), evidence_verified=True)
    with pytest.raises(workflow.ValidationError, match="Invalid reconciliation proof"):
        workflow.reconcile_attempt(doc, "attempt-000001", {"x": 1}, evidence_verified=True)
    before = deepcopy(doc)
    with pytest.raises(workflow.ValidationError):
        workflow.reconcile_attempt(doc, "attempt-000001", None, evidence_verified=True)
    assert doc == before


def test_cli_freshness_zero_record_attempt_keeps_ledger_valid():
    doc = workflow.reserve_attempt(workflow.upgrade_workflow(legacy()), [], 0, kind="diagnostic")
    workflow.validate(doc)
    doc = workflow.complete_attempt(doc, "attempt-000001", "success", 0)
    workflow.validate(doc)
    assert doc["budget"]["attempted_requests"] == 1
    assert doc["budget"]["returned_records"] == 0
    assert doc["budget"]["uncertain_records"] == 0


def test_cli_freshness_diagnostic_uncertain_validates():
    doc = workflow.reserve_attempt(workflow.upgrade_workflow(legacy()), [], 0, kind="diagnostic")
    doc = workflow.complete_attempt(doc, "attempt-000001", "uncertain", None)
    workflow.validate(doc)
    assert doc["budget"]["attempted_requests"] == 1
    assert doc["budget"]["uncertain_records"] == 0


def test_neighbours_reservation_after_subject_lookup_needs_authorized_retry_and_budget():
    def settled(max_records):
        doc = workflow.new_workflow(
            "map", [{"address": "12 Example Ave", "parcel_id": None, "scope": None}], 3, max_records
        )
        doc = workflow.reserve_attempt(doc, ["input-000001"], 1)
        return workflow.complete_attempt(doc, "attempt-000001", "success", 1)

    doc = settled(30)
    with pytest.raises(ValueError, match="already attempted or resolved"):
        workflow.reserve_attempt(doc, ["input-000001"], 25)
    doc = workflow.reserve_attempt(doc, ["input-000001"], 25, authorized_retry=True)
    doc = workflow.complete_attempt(doc, "attempt-000002", "success", 12)
    workflow.validate(doc)
    assert doc["budget"]["returned_records"] == 13
    with pytest.raises(ValueError, match="Record budget exhausted"):
        workflow.reserve_attempt(settled(20), ["input-000001"], 25, authorized_retry=True)


def test_paged_search_reserves_one_attempt_per_page_with_page_limit():
    query = {"query_type": "area", "bbox": [-75.2, 39.8, -75.0, 40.0]}
    doc = workflow.new_workflow("paged", [query], 3, 30, schema_version="1.1")
    for page in range(1, 4):
        doc = workflow.reserve_attempt(doc, ["input-000001"], 10, authorized_retry=page > 1)
        assert doc["attempts"][-1]["record_limit"] == 10
        workflow.validate(doc)
        doc = workflow.complete_attempt(doc, f"attempt-{page:06}", "success", 10)
        workflow.validate(doc)
    assert len(doc["attempts"]) == 3
    assert doc["budget"]["attempted_requests"] == 3
    assert doc["budget"]["returned_records"] == 30


def _paged(max_requests, max_records):
    query = {"query_type": "area", "bbox": [-75.2, 39.8, -75.0, 40.0]}
    return workflow.new_workflow("paged", [query], max_requests, max_records, schema_version="1.1")


def test_two_page_search_fits_n_records_and_refuses_when_short():
    # N=8, limit=5: page 1 asks 5, page 2 asks the remaining 3, so the budget is N = 8.
    doc = workflow.reserve_attempt(_paged(2, 8), ["input-000001"], 5)
    doc = workflow.complete_attempt(doc, "attempt-000001", "success", 5)
    with pytest.raises(ValueError, match="already attempted"):
        workflow.reserve_attempt(doc, ["input-000001"], 3)
    doc = workflow.reserve_attempt(doc, ["input-000001"], 3, authorized_retry=True)
    doc = workflow.complete_attempt(doc, "attempt-000002", "success", 3)
    workflow.validate(doc)
    assert doc["budget"]["returned_records"] == 8
    # One record short of N, or one request short of K: the second page is refused.
    short = workflow.reserve_attempt(_paged(2, 7), ["input-000001"], 5)
    short = workflow.complete_attempt(short, "attempt-000001", "success", 5)
    with pytest.raises(ValueError, match="Record budget"):
        workflow.reserve_attempt(short, ["input-000001"], 3, authorized_retry=True)
    one = workflow.reserve_attempt(_paged(1, 8), ["input-000001"], 5)
    one = workflow.complete_attempt(one, "attempt-000001", "success", 5)
    with pytest.raises(ValueError, match="Request budget"):
        workflow.reserve_attempt(one, ["input-000001"], 3, authorized_retry=True)


def test_parcels_path_refresh_of_a_resolved_input_needs_authorized_retry():
    doc = workflow.new_workflow(
        "refresh", [{"address": "12 Example Ave", "parcel_id": None, "scope": None}], 2, 2
    )
    doc = workflow.reserve_attempt(doc, ["input-000001"], 1)
    doc = workflow.complete_attempt(doc, "attempt-000001", "success", 1)
    with pytest.raises(ValueError, match="already attempted or resolved"):
        workflow.reserve_attempt(doc, ["input-000001"], 1)
    doc = workflow.reserve_attempt(doc, ["input-000001"], 1, authorized_retry=True)
    doc = workflow.complete_attempt(doc, "attempt-000002", "success", 1)
    workflow.validate(doc)
    assert doc["budget"]["attempted_requests"] == 2


def test_diagnostic_reconciliation_accepts_zero_and_rejects_nonzero_records():
    doc = workflow.new_workflow("diag-reconcile", [QUERIES[0]], 1, 1, schema_version="1.1")
    doc = workflow.reserve_attempt(doc, [], 0, kind="diagnostic")
    doc = workflow.complete_attempt(doc, "attempt-000001", "uncertain")
    before = deepcopy(doc)

    with pytest.raises(workflow.ValidationError, match="Diagnostic cannot return property records"):
        workflow.reconcile_attempt(doc, "attempt-000001", proof(1), evidence_verified=True)
    assert doc == before

    reconciled = workflow.reconcile_attempt(doc, "attempt-000001", proof(0), evidence_verified=True)
    assert doc == before
    assert reconciled["budget"]["returned_records"] == 0
    assert reconciled["budget"]["uncertain_records"] == 0
    assert reconciled["reconciliations"] == [{"attempt_id": "attempt-000001", "proof": proof(0)}]
    assert workflow.pending_input_ids(reconciled) == ["input-000001"]


@pytest.mark.parametrize(("src_val", "dst_val"), [(True, 1), (False, 0), (1, True), (0, False)])
def test_reuse_and_set_result_distinguish_bool_and_int_in_filter_queries(src_val, dst_val):
    q_src = {
        "query_type": "filter",
        "scope": "us/nj/camden",
        "filters": {"active": {"eq": src_val}},
    }
    q_dst = {
        "query_type": "filter",
        "scope": "us/nj/camden",
        "filters": {"active": {"eq": dst_val}},
    }
    doc = workflow.new_workflow("bool-int-query", [q_src, q_dst], 1, 1, schema_version="1.1")
    row = deepcopy(doc["results"][0])
    row.update(lookup_status="success", match_status="confirmed")
    row["candidates"] = [
        {
            "parcel_id": "TEST-1",
            "address": "12 Example Ave",
            "facts": {"active": src_val},
            "provenance": {
                "provider": "Regrid",
                "retrieved_at": "2026-10-27T18:00:00Z",
                "source_refreshed_at": None,
                "source_url": None,
                "evidence_id": "e-1",
            },
        }
    ]
    doc = workflow.set_result(doc, row)

    with pytest.raises(workflow.ValidationError, match="Cannot reuse different requested identity"):
        workflow.reuse_result(doc, "input-000001", "input-000002")

    mutated = deepcopy(doc["results"][1])
    mutated["requested"] = deepcopy(q_src)
    with pytest.raises(workflow.ValidationError, match="Cannot change requested identity"):
        workflow.set_result(doc, mutated)


@pytest.mark.parametrize("depth", [150, 1500])
def test_new_workflow_and_reconcile_reject_deep_nesting_before_deepcopy(depth):
    nested: object = "leaf"
    for _ in range(depth):
        nested = [nested]

    deep_query = {
        "query_type": "filter",
        "scope": "us/nj/camden",
        "filters": {"owner": {"eq": nested}},
    }
    with pytest.raises(workflow.ValidationError, match="nesting"):
        workflow.new_workflow("deep-query", [deep_query], 1, 1, schema_version="1.1")

    doc = workflow.upgrade_workflow(uncertain())
    deep_proof = {**proof(), "extra": nested}
    with pytest.raises(workflow.ValidationError, match="nesting"):
        workflow.reconcile_attempt(doc, "attempt-000001", deep_proof, evidence_verified=True)


def test_v11_upgrade_tighten_and_reconcile_avoid_dumps_and_redundant_validation(monkeypatch):
    doc = uncertain()
    counts = {"validate": 0, "dumps": 0}
    real_validate = workflow.validate
    real_dumps = workflow.json.dumps

    def spy_validate(*args, **kwargs):
        counts["validate"] += 1
        return real_validate(*args, **kwargs)

    def spy_dumps(*args, **kwargs):
        counts["dumps"] += 1
        return real_dumps(*args, **kwargs)

    monkeypatch.setattr(workflow, "validate", spy_validate)
    monkeypatch.setattr(workflow.json, "dumps", spy_dumps)

    upgraded = workflow.upgrade_workflow(doc)
    assert counts == {"validate": 1, "dumps": 0}

    counts["validate"] = 0
    narrowed = workflow.tighten_budget(upgraded, max_requests=2, max_records=2)
    assert counts == {"validate": 1, "dumps": 0}

    counts["validate"] = 0
    reconciled = workflow.reconcile_attempt(
        narrowed, "attempt-000001", proof(), evidence_verified=True
    )
    assert counts == {"validate": 1, "dumps": 0}
    assert reconciled["budget"]["returned_records"] == 1
    assert reconciled["budget"]["uncertain_records"] == 0

    before = deepcopy(narrowed)
    counts["validate"] = 0
    for bad_proof in (
        {**proof(), "extra": float("nan")},
        {**proof(), "extra": object()},
        {**proof(), "extra": {1: "bad-key"}},
    ):
        with pytest.raises(
            workflow.ValidationError, match=r"^\$: Handoff must contain finite JSON values$"
        ):
            workflow.reconcile_attempt(
                narrowed, "attempt-000001", bad_proof, evidence_verified=True
            )
    assert narrowed == before
    assert counts["dumps"] == 0


@pytest.mark.parametrize(
    ("kind", "action_state", "record_limit", "returned_records", "input_ids", "expected_pending"),
    [
        ("lookup", "success", 3, 2, ["input-000001"], ["input-000002"]),
        ("lookup", "error", 3, 0, ["input-000001"], ["input-000002"]),
        ("lookup", "error", 3, 1, ["input-000001"], ["input-000002"]),
        ("diagnostic", "success", 0, 0, [], ["input-000001", "input-000002"]),
        ("diagnostic", "error", 0, 0, [], ["input-000001", "input-000002"]),
    ],
)
def test_attempt_ledger_kind_and_completion_matrix(
    kind, action_state, record_limit, returned_records, input_ids, expected_pending
):
    doc = workflow.new_workflow(
        "ledger-matrix",
        [
            {"address": "12 Example Ave", "parcel_id": None, "scope": None},
            {"address": "14 Example Ave", "parcel_id": None, "scope": None},
        ],
        3,
        5,
        schema_version="1.1",
    )
    reserved = workflow.reserve_attempt(doc, input_ids, record_limit, kind=kind)
    before = deepcopy(reserved)

    settled = workflow.complete_attempt(reserved, "attempt-000001", action_state, returned_records)

    assert reserved == before
    assert settled["attempts"] == [
        {
            "attempt_id": "attempt-000001",
            "input_ids": input_ids,
            "state": action_state,
            "record_limit": record_limit,
            "returned_records": returned_records,
            "kind": kind,
        }
    ]
    assert settled["budget"] == {
        "max_requests": 3,
        "max_records": 5,
        "attempted_requests": 1,
        "returned_records": returned_records,
        "uncertain_records": 0,
    }
    assert settled["results"] == before["results"]
    assert workflow.pending_input_ids(settled) == expected_pending
    workflow.validate(settled)


def test_reconcile_attempt_rejects_sum_exceeding_json_int_limit():
    doc = workflow.new_workflow(
        "reconcile-overflow",
        [
            {"address": "12 Example Ave", "parcel_id": None, "scope": None},
            {"address": "14 Example Ave", "parcel_id": None, "scope": None},
        ],
        2,
        2,
        schema_version="1.1",
    )
    doc = workflow.reserve_attempt(doc, ["input-000001"], 1)
    doc = workflow.reserve_attempt(doc, ["input-000002"], 1)
    doc = workflow.complete_attempt(doc, "attempt-000001", "success", 10**4300 - 1)
    doc = workflow.complete_attempt(doc, "attempt-000002", "uncertain")
    before = deepcopy(doc)
    receipt = {
        "provider": "Regrid",
        "evidence_id": "receipt-overflow",
        "retrieved_at": "2026-10-28T12:00:00Z",
        "attempt_id": "attempt-000002",
        "returned_records": 1,
        "source_url": None,
    }
    with pytest.raises(
        workflow.ValidationError, match=r"^\$: Handoff must contain finite JSON values$"
    ):
        workflow.reconcile_attempt(doc, "attempt-000002", receipt, evidence_verified=True)
    assert doc == before
