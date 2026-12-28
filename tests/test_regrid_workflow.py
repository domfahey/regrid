"""Offline handoffs retain identity, evidence, and one budget across resumed stages."""

import importlib.util
import json
import os
from copy import deepcopy
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "plugins/regrid-research/skills/property-research/scripts/workflow.py"
)
SPEC = importlib.util.spec_from_file_location("regrid_workflow", SCRIPT)
assert SPEC and SPEC.loader
workflow = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(workflow)


def request(address="12 Example Ave, Example NJ 08033"):
    return {"address": address, "parcel_id": None, "scope": None}


def state():
    return workflow.new_workflow("test-run", [request(), request("14 Example Ave")], 2, 2)


def success(row):
    result = deepcopy(row)
    result.update(lookup_status="success", match_status="confirmed")
    result["candidates"] = [
        {
            "parcel_id": "TEST-1",
            "address": row["requested"]["address"],
            "facts": {"recorded_owner": "Example LLC"},
            "provenance": {
                "provider": "Regrid",
                "retrieved_at": "2026-10-27T18:00:00Z",
                "source_refreshed_at": None,
                "source_url": None,
                "evidence_id": "e-1",
            },
        }
    ]
    return result


def test_stable_input_ids_and_duplicate_id_rejection():
    first = state()
    assert [r["input_id"] for r in first["results"]] == ["input-000001", "input-000002"]
    assert state() == first
    first["results"][1]["input_id"] = first["results"][0]["input_id"]
    with pytest.raises(ValueError, match=r"results\[1\]\.input_id: Invalid or duplicate input ID"):
        workflow.validate(first)


def test_shared_budget_reserves_uncertain_records_and_does_not_mutate_on_failure():
    doc = workflow.reserve_attempt(state(), ["input-000001"], 2)
    assert doc["budget"]["attempted_requests"] == 1
    assert doc["budget"]["uncertain_records"] == 2
    uncertain = workflow.complete_attempt(doc, "attempt-000001", "uncertain")
    before = deepcopy(uncertain)
    with pytest.raises(ValueError, match="Record budget exhausted"):
        workflow.reserve_attempt(uncertain, ["input-000002"], 1)
    assert uncertain == before
    assert workflow.pending_input_ids(uncertain) == ["input-000002"]


def test_resume_skips_success_and_pending_without_resetting_budget(tmp_path):
    doc = workflow.reserve_attempt(state(), ["input-000001"], 1)
    doc = workflow.complete_attempt(doc, "attempt-000001", "success", 1)
    doc = workflow.set_result(doc, success(doc["results"][0]))
    path = tmp_path / "checkpoint.json"
    workflow.save_checkpoint(doc, path, requested=True)
    resumed = workflow.load_checkpoint(path)
    assert resumed == doc
    assert workflow.pending_input_ids(resumed) == ["input-000002"]
    resumed = workflow.reserve_attempt(resumed, ["input-000002"], 1)
    assert resumed["budget"]["attempted_requests"] == 2
    workflow.save_checkpoint(resumed, path, requested=True, replace=True)
    assert workflow.pending_input_ids(workflow.load_checkpoint(path)) == []


def test_supplied_evidence_and_duplicate_input_reuse_need_no_attempt():
    doc = workflow.new_workflow("supplied", [request(), request()], 1, 1)
    original = deepcopy(doc)
    source = success(doc["results"][0])
    source["missing_fields"] = ["sale_price"]
    source["notes"] = ["Supplied by caller"]
    doc = workflow.set_result(doc, source)
    reused = workflow.reuse_result(doc, "input-000001", "input-000002")
    assert workflow.pending_input_ids(reused) == []
    assert reused == {
        **original,
        "results": [source, {**source, "input_id": "input-000002"}],
    }
    # Updating a duplicate must not retroactively edit the original observation.
    reused["results"][1]["candidates"][0]["facts"]["recorded_owner"] = "Corrected LLC"
    assert reused["results"][0] == source
    assert doc == {**original, "results": [source, original["results"][1]]}


def test_reuse_rejects_different_requested_property():
    doc = workflow.set_result(state(), success(state()["results"][0]))
    with pytest.raises(ValueError, match="Cannot reuse different requested identity"):
        workflow.reuse_result(doc, "input-000001", "input-000002")


def test_checkpoint_requires_request_and_never_overwrites_implicitly(tmp_path):
    path = tmp_path / "checkpoint.json"
    with pytest.raises(ValueError, match="Checkpoint must be explicitly requested"):
        workflow.save_checkpoint(state(), path)
    assert not path.exists()
    workflow.save_checkpoint(state(), path, requested=True)
    original = path.read_bytes()
    changed = workflow.reserve_attempt(state(), ["input-000002"], 1)
    with pytest.raises(FileExistsError):
        workflow.save_checkpoint(changed, path, requested=True)
    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]


def test_invalid_checkpoint_does_not_replace_existing_file(tmp_path):
    path = tmp_path / "checkpoint.json"
    workflow.save_checkpoint(state(), path, requested=True)
    original = path.read_bytes()
    invalid = state()
    invalid["budget"]["attempted_requests"] = 8
    with pytest.raises(ValueError, match="ledger"):
        workflow.save_checkpoint(invalid, path, requested=True, replace=True)
    assert path.read_bytes() == original
    path.write_text(json.dumps(invalid), encoding="utf-8")
    with pytest.raises(ValueError, match="ledger"):
        workflow.load_checkpoint(path)


def test_error_is_not_unmatched_and_success_requires_evidence():
    doc = state()
    doc["results"][0].update(lookup_status="error", match_status="unmatched")
    with pytest.raises(ValueError, match="Inconsistent status pair"):
        workflow.validate(doc)
    doc = state()
    doc["results"][0].update(lookup_status="success", match_status="confirmed")
    with pytest.raises(ValueError, match="Match requires candidate evidence"):
        workflow.validate(doc)


def test_record_overrun_is_retained_and_blocks_further_requests():
    doc = workflow.reserve_attempt(state(), ["input-000001"], 1)
    doc = workflow.complete_attempt(doc, "attempt-000001", "success", 3)
    assert doc["budget"]["returned_records"] == 3
    with pytest.raises(ValueError, match="Record budget exhausted"):
        workflow.reserve_attempt(doc, ["input-000002"], 1)


def test_request_cannot_be_repeated_or_settled_twice():
    doc = workflow.reserve_attempt(state(), ["input-000001"], 1)
    with pytest.raises(ValueError, match="already attempted or resolved"):
        workflow.reserve_attempt(doc, ["input-000001"], 1)
    doc = workflow.complete_attempt(doc, "attempt-000001", "error", 0)
    with pytest.raises(ValueError, match="Attempt is not pending"):
        workflow.complete_attempt(doc, "attempt-000001", "success", 1)


def test_caller_ids_survive_reordering_and_budget_tightening_keeps_consumption():
    doc = workflow.new_workflow(
        "caller",
        [request(), request("14 Example Ave")],
        4,
        4,
        input_ids=["sheet-row-12", "sheet-row-8"],
    )
    doc = workflow.reserve_attempt(doc, ["sheet-row-12"], 1)
    doc = workflow.complete_attempt(doc, "attempt-000001", "success", 1)
    doc["results"].reverse()
    assert [r["input_id"] for r in doc["results"]] == ["sheet-row-8", "sheet-row-12"]
    narrowed = workflow.tighten_budget(doc, max_requests=1, max_records=0)
    assert narrowed["budget"]["attempted_requests"] == 1
    assert narrowed["budget"]["returned_records"] == 1
    with pytest.raises(ValueError, match="Request budget exhausted"):
        workflow.reserve_attempt(narrowed, ["sheet-row-8"], 1)
    with pytest.raises(ValueError, match="Cannot increase caller budget"):
        workflow.tighten_budget(narrowed, max_requests=4, max_records=4)


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d.update(extra=True), r"^\$: Invalid handoff fields"),
        (lambda d: d["results"][0].pop("error"), r"results\[0\]: Invalid result fields"),
        (lambda d: d["results"][0].update(extra=True), r"results\[0\]: Invalid result fields"),
        (
            lambda d: d["results"][0].update(missing_fields=["owner", "owner"]),
            r"results\[0\]: Duplicate missing fields",
        ),
        (
            lambda d: d["results"][0].update(candidates=success(d["results"][0])["candidates"]),
            r"results\[0\]: Not-attempted status cannot contain candidate evidence",
        ),
        (lambda d: d["budget"].update(max_requests=True), r"budget: Invalid budget counters"),
    ],
)
def test_malformed_handoff_rejected(mutate, message):
    doc = state()
    mutate(doc)
    with pytest.raises(ValueError, match=message):
        workflow.validate(doc)


def test_conflicting_evidence_cannot_be_silently_discarded():
    doc = workflow.set_result(state(), success(state()["results"][0]))
    conflicting = deepcopy(doc["results"][0])
    conflicting["candidates"][0]["facts"]["recorded_owner"] = "Another LLC"
    conflicting["candidates"][0]["provenance"]["evidence_id"] = "e-2"
    with pytest.raises(ValueError, match="Cannot discard existing candidate evidence"):
        workflow.set_result(doc, conflicting)
    conflicting["candidates"].extend(doc["results"][0]["candidates"])
    retained = workflow.set_result(doc, conflicting)
    assert [
        (item["provenance"]["evidence_id"], item["facts"]["recorded_owner"])
        for item in retained["results"][0]["candidates"]
    ] == [("e-2", "Another LLC"), ("e-1", "Example LLC")]


def test_authorized_retry_preserves_old_attempt_and_respects_shared_budget():
    doc = workflow.reserve_attempt(state(), ["input-000001"], 1)
    doc = workflow.complete_attempt(doc, "attempt-000001", "uncertain")
    retried = workflow.reserve_attempt(doc, ["input-000001"], 1, authorized_retry=True)
    assert len(retried["attempts"]) == 2
    assert retried["attempts"][0]["state"] == "uncertain"
    assert retried["budget"]["uncertain_records"] == 2
    with pytest.raises(ValueError, match="Request budget exhausted"):
        workflow.reserve_attempt(retried, ["input-000001"], 1, authorized_retry=True)


@pytest.mark.parametrize("requested", ["false", 1])
def test_checkpoint_requested_flag_must_be_exactly_true(tmp_path, requested):
    path = tmp_path / "checkpoint.json"
    with pytest.raises(ValueError, match="Checkpoint must be explicitly requested"):
        workflow.save_checkpoint(state(), path, requested=requested)
    assert not path.exists()
    assert list(tmp_path.iterdir()) == []


def test_checkpoint_replace_flag_must_be_boolean_and_leaves_file_untouched(tmp_path):
    path = tmp_path / "checkpoint.json"
    workflow.save_checkpoint(state(), path, requested=True)
    original = path.read_bytes()
    replacement = workflow.reserve_attempt(state(), ["input-000001"], 1)
    with pytest.raises(ValueError, match="boolean"):
        workflow.save_checkpoint(replacement, path, requested=True, replace="false")
    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("authorized_retry", ["false", 1])
def test_authorized_retry_flag_must_be_boolean_and_does_not_mutate(authorized_retry):
    doc = workflow.reserve_attempt(state(), ["input-000001"], 1)
    doc = workflow.complete_attempt(doc, "attempt-000001", "uncertain")
    before = deepcopy(doc)
    with pytest.raises(ValueError, match="boolean"):
        workflow.reserve_attempt(doc, ["input-000001"], 1, authorized_retry=authorized_retry)
    assert doc == before
    assert len(doc["attempts"]) == 1


def test_extracted_standalone_helper_validates_and_resumes_checkpoint(tmp_path):
    import subprocess
    import sys
    from zipfile import ZipFile

    build_path = SCRIPT.parents[5] / "scripts/build_claude_plugins.py"
    spec = importlib.util.spec_from_file_location("workflow_test_builder", build_path)
    assert spec and spec.loader
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    archives = builder.build(SCRIPT.parents[3], tmp_path / "archives")
    with ZipFile(archives[-1]) as archive:
        archive.extractall(tmp_path / "extracted")
    helper = tmp_path / "extracted/property-research/scripts/workflow.py"
    checkpoint = tmp_path / "checkpoint.json"
    doc = workflow.reserve_attempt(state(), ["input-000001"], 1)
    workflow.save_checkpoint(doc, checkpoint, requested=True)
    valid = subprocess.run(
        [sys.executable, str(helper), "validate", str(checkpoint)],
        text=True,
        capture_output=True,
        check=True,
    )
    assert valid.stdout.strip() == "Valid handoff/checkpoint"
    resumed = subprocess.run(
        [sys.executable, str(helper), "pending", str(checkpoint)],
        text=True,
        capture_output=True,
        check=True,
    )
    assert json.loads(resumed.stdout) == ["input-000002"]
    destination = tmp_path / "saved-checkpoint.json"
    saved = subprocess.run(
        [sys.executable, str(helper), "save", str(checkpoint), str(destination)],
        text=True,
        capture_output=True,
        check=True,
    )
    assert saved.stdout.strip() == "Saved checkpoint"
    assert json.loads(destination.read_text(encoding="utf-8")) == doc


def test_batch_reservations_keep_caller_ids_and_settle_out_of_order():
    doc = workflow.new_workflow("batch", [request(), request("B"), request("C")], 2, 4)
    inputs = ["input-000001", "input-000003"]
    doc = workflow.reserve_attempt(doc, inputs, 3)
    doc["attempts"][0]["attempt_id"] = "attempt-000002"
    inputs[:] = ["input-000002"]
    assert workflow.pending_input_ids(doc) == ["input-000002"]
    reserved = workflow.reserve_attempt(doc, inputs, 1)
    assert [(a["attempt_id"], a["input_ids"]) for a in reserved["attempts"]] == [
        ("attempt-000002", ["input-000001", "input-000003"]),
        ("attempt-000003", ["input-000002"]),
    ]
    partial = workflow.complete_attempt(reserved, "attempt-000003", "error", 0)
    assert partial["budget"]["uncertain_records"] == 3
    settled = workflow.complete_attempt(partial, "attempt-000002", "success", 2)
    assert settled["attempts"] == [
        {**reserved["attempts"][0], "state": "success", "returned_records": 2},
        {**reserved["attempts"][1], "state": "error", "returned_records": 0},
    ]
    assert settled["budget"]["returned_records"] == 2
    assert settled["budget"]["uncertain_records"] == 0
    assert workflow.pending_input_ids(settled) == []


@pytest.mark.parametrize("across_rows", [False, True])
def test_same_source_observation_cannot_have_conflicting_snapshots(across_rows):
    doc = workflow.new_workflow("evidence", [request(), request()], 1, 1)
    doc = workflow.set_result(doc, success(doc["results"][0]))
    conflicting = deepcopy(doc["results"][0]["candidates"][0])
    conflicting["facts"]["recorded_owner"] = "Conflicting LLC"
    if across_rows:
        row = success(doc["results"][1])
        row["candidates"] = [conflicting]
        with pytest.raises(ValueError, match="Conflicting snapshots share one source observation"):
            workflow.set_result(doc, row)
    else:
        row = deepcopy(doc["results"][0])
        row["candidates"].append(conflicting)
        with pytest.raises(ValueError, match="Conflicting snapshots share one source observation"):
            workflow.set_result(doc, row)


def test_one_response_id_can_cover_distinct_parcels_and_repeat_identical_observation():
    doc = workflow.new_workflow("evidence", [request(), request()], 1, 1)
    row = success(doc["results"][0])
    second = deepcopy(row["candidates"][0])
    second["parcel_id"] = "TEST-2"
    second["facts"]["recorded_owner"] = "Another Parcel LLC"
    row["candidates"].append(second)
    row["match_status"] = "ambiguous"
    doc = workflow.set_result(doc, row)
    doc = workflow.reuse_result(doc, "input-000001", "input-000002")
    workflow.validate(doc)
    assert doc["results"] == [row, {**row, "input_id": "input-000002"}]


def run_cli(monkeypatch, capsys, *args):
    monkeypatch.setattr("sys.argv", [str(SCRIPT), *map(str, args)])
    code = workflow.main()
    return code, capsys.readouterr().out


@pytest.mark.parametrize(
    ("mutation", "expected"),
    [
        (lambda d: d["results"][1].update(input_id="input-000001"), "$.results[1].input_id"),
        (
            lambda d: d["results"][0].update(lookup_status=["secret-sentinel"]),
            "$.results[0].lookup_status",
        ),
        (lambda d: d["budget"].update(attempted_requests=1), "$.budget.attempted_requests"),
    ],
)
def test_cli_actionable_redacted_validation(tmp_path, monkeypatch, capsys, mutation, expected):
    doc = state()
    mutation(doc)
    doc["workflow_id"] = "secret-sentinel"
    path = tmp_path / "secret-sentinel.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    code, output = run_cli(monkeypatch, capsys, "validate", path)
    assert code == 1
    assert expected in output
    assert "secret-sentinel" not in output


def test_cli_distinguishes_json_and_unreadable_input(tmp_path, monkeypatch, capsys):
    path = tmp_path / "secret-sentinel.json"
    path.write_text('{"secret-sentinel":', encoding="utf-8")
    code, output = run_cli(monkeypatch, capsys, "validate", path)
    assert code == 1 and "Malformed JSON" in output and "line 1" in output
    assert "secret-sentinel" not in output
    code, output = run_cli(monkeypatch, capsys, "validate", tmp_path / "secret-missing")
    assert code == 1 and "Cannot read input" in output
    assert "secret-missing" not in output


def test_cli_save_explicit_create_and_replace_offline(tmp_path, monkeypatch, capsys):
    def forbidden(*args, **kwargs):
        pytest.fail("Checkpoint commands must not access the network")

    import socket

    monkeypatch.setattr(socket, "socket", forbidden)
    source, destination = tmp_path / "input.json", tmp_path / "checkpoint.json"
    doc = state()
    source.write_text(json.dumps(doc), encoding="utf-8")
    code, output = run_cli(monkeypatch, capsys, "save", source, destination)
    assert code == 0 and "Saved checkpoint" in output
    assert workflow.load_checkpoint(destination) == doc
    original = destination.read_bytes()
    doc["workflow_id"] = "changed"
    source.write_text(json.dumps(doc), encoding="utf-8")
    code, output = run_cli(monkeypatch, capsys, "save", source, destination)
    assert code == 1 and "--replace" in output
    assert destination.read_bytes() == original
    code, _ = run_cli(monkeypatch, capsys, "save", source, destination, "--replace")
    assert code == 0 and workflow.load_checkpoint(destination) == doc
    source.write_text("{}", encoding="utf-8")
    code, _ = run_cli(monkeypatch, capsys, "save", source, destination, "--replace")
    assert code == 1 and workflow.load_checkpoint(destination) == doc


@pytest.mark.parametrize("input_ids", ["input-000001", ("input-000001",), [["input-000001"]], [1]])
def test_reserve_rejects_non_list_or_non_string_input_ids(input_ids):
    original = state()
    before = deepcopy(original)
    with pytest.raises(workflow.ValidationError, match="list of strings"):
        workflow.reserve_attempt(original, input_ids, 1)
    assert original == before


def test_reserve_string_is_not_split_into_matching_character_ids():
    doc = workflow.new_workflow(
        "test-run", [request(), request("14 Example Ave")], 2, 2, input_ids=["a", "b"]
    )
    with pytest.raises(workflow.ValidationError, match="list of strings"):
        workflow.reserve_attempt(doc, "ab", 1)


@pytest.mark.parametrize("row", ["not-a-row", None, ["input-000001"]])
def test_set_result_rejects_non_object_row(row):
    with pytest.raises(workflow.ValidationError, match="must be an object"):
        workflow.set_result(state(), row)


def test_set_result_unknown_input_raises_validation_error():
    row = success(state()["results"][0])
    row["input_id"] = "missing"
    with pytest.raises(workflow.ValidationError, match="Unknown input ID"):
        workflow.set_result(state(), row)


def _deeply_nested_doc(depth: int = 1500):
    doc = workflow.new_workflow("deep-nest", [request()], 1, 1)
    row = success(doc["results"][0])
    nested: list = ["leaf"]
    for _ in range(depth):
        nested = [nested]
    row["candidates"][0]["facts"] = {"nested": nested}
    row["lookup_status"] = "success"
    row["match_status"] = "confirmed"
    doc["results"][0] = row
    return doc


@pytest.mark.parametrize("depth", [500, 1500])
def test_validate_rejects_excessive_nesting(depth):
    doc = _deeply_nested_doc(depth)
    with pytest.raises(workflow.ValidationError, match="nesting|finite JSON"):
        workflow.validate(doc)


@pytest.mark.parametrize("depth", [500, 1500])
def test_save_checkpoint_rejects_excessive_nesting_with_validation_error(tmp_path, depth):
    doc = _deeply_nested_doc(depth)
    dest = tmp_path / "out.json"
    with pytest.raises(workflow.ValidationError, match="nesting"):
        workflow.save_checkpoint(doc, dest, requested=True)
    assert not dest.exists()


@pytest.mark.parametrize("depth", [500, 1500])
def test_cli_save_rejects_excessive_nesting_without_traceback(tmp_path, depth):
    import subprocess
    import sys

    doc = workflow.new_workflow("deep-nest", [request()], 1, 1)
    row = success(doc["results"][0])
    row["candidates"][0]["facts"] = {"nested": "__DEEP__"}
    row["lookup_status"] = "success"
    row["match_status"] = "confirmed"
    doc["results"][0] = row
    source = tmp_path / "deep.json"
    dest = tmp_path / "out.json"
    # Build JSON text directly so Python 3.10's json.dumps does not fail in test setup.
    nested_json = "[" * depth + '"leaf"' + "]" * depth
    source.write_text(json.dumps(doc).replace('"__DEEP__"', nested_json, 1), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "save", str(source), str(dest)],
        text=True,
        capture_output=True,
    )
    assert proc.returncode == 1
    assert "Invalid handoff/checkpoint" in proc.stdout
    assert "nesting" in proc.stdout
    assert "Traceback" not in proc.stdout
    assert "Traceback" not in proc.stderr
    assert not dest.exists()


def test_deep_nesting_cannot_reach_reserve_attempt_or_upgrade_workflow():
    doc = _deeply_nested_doc(500)
    with pytest.raises(workflow.ValidationError, match="nesting"):
        workflow.upgrade_workflow(doc)
    pending_doc = workflow.new_workflow("deep-pending", [request()], 1, 1)
    pending_doc["results"][0]["candidates"] = [
        {
            "parcel_id": None,
            "address": None,
            "facts": {"nested": [[["leaf"]]]},
            "provenance": {
                "provider": "Regrid",
                "retrieved_at": "2026-10-27T18:00:00Z",
                "source_refreshed_at": None,
                "source_url": None,
                "evidence_id": "e-1",
            },
        }
    ]
    nested: list = ["leaf"]
    for _ in range(500):
        nested = [nested]
    pending_doc["results"][0]["candidates"][0]["facts"]["nested"] = nested
    with pytest.raises(workflow.ValidationError, match="nesting"):
        workflow.reserve_attempt(pending_doc, ["input-000001"], 1)


def test_save_checkpoint_falls_back_when_os_link_unsupported(tmp_path, monkeypatch):
    import errno

    def unsupported_link(src, dst):
        raise OSError(errno.ENOTSUP, "hard links not supported")

    monkeypatch.setattr(workflow.os, "link", unsupported_link)
    dest = tmp_path / "checkpoint.json"
    doc = state()
    workflow.save_checkpoint(doc, dest, requested=True)
    assert workflow.load_checkpoint(dest) == doc
    assert list(tmp_path.iterdir()) == [dest]

    original = dest.read_bytes()
    with pytest.raises(FileExistsError):
        workflow.save_checkpoint(doc, dest, requested=True)
    assert dest.read_bytes() == original
    assert list(tmp_path.iterdir()) == [dest]


def test_upgrade_workflow_on_1_1_validates_once(monkeypatch):
    doc = workflow.new_workflow("v11", [request()], 1, 1, schema_version="1.1")
    calls = 0
    real_validate = workflow.validate

    def spy_validate(d):
        nonlocal calls
        calls += 1
        return real_validate(d)

    monkeypatch.setattr(workflow, "validate", spy_validate)
    upgraded = workflow.upgrade_workflow(doc)
    assert upgraded == doc and upgraded is not doc
    assert calls == 1


def _spy_validation_and_dumps(monkeypatch):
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
    return counts


def test_reserve_attempt_validates_once_without_dumps(monkeypatch):
    doc = state()
    counts = _spy_validation_and_dumps(monkeypatch)
    workflow.reserve_attempt(doc, ["input-000001"], 1)
    assert counts["validate"] == 1
    assert counts["dumps"] == 0


def test_complete_attempt_validates_once_without_dumps(monkeypatch):
    doc = workflow.reserve_attempt(state(), ["input-000001"], 1)
    counts = _spy_validation_and_dumps(monkeypatch)
    workflow.complete_attempt(doc, "attempt-000001", "success", 1)
    assert counts["validate"] == 1
    assert counts["dumps"] == 0


def test_set_result_and_reuse_result_validate_once_without_dumps(monkeypatch):
    doc = workflow.new_workflow("supplied", [request(), request()], 1, 1)
    row = success(doc["results"][0])
    counts = _spy_validation_and_dumps(monkeypatch)
    doc = workflow.set_result(doc, row)
    assert counts["validate"] == 1
    assert counts["dumps"] == 0

    counts["validate"] = 0
    counts["dumps"] = 0
    workflow.reuse_result(doc, "input-000001", "input-000002")
    assert counts["validate"] == 1
    assert counts["dumps"] == 0


def test_reconcile_attempt_validates_once_without_dumps(monkeypatch):
    doc = workflow.upgrade_workflow(
        workflow.complete_attempt(
            workflow.reserve_attempt(state(), ["input-000001"], 1),
            "attempt-000001",
            "uncertain",
        )
    )
    proof = {
        "provider": "Regrid",
        "evidence_id": "receipt-1",
        "retrieved_at": "2026-10-28T12:00:00Z",
        "attempt_id": "attempt-000001",
        "returned_records": 1,
        "source_url": None,
    }
    counts = _spy_validation_and_dumps(monkeypatch)
    workflow.reconcile_attempt(doc, "attempt-000001", proof, evidence_verified=True)
    assert counts["validate"] == 1
    assert counts["dumps"] == 0


def test_load_and_cli_validate_do_not_dump_json(tmp_path, monkeypatch, capsys):
    expected = state()
    path = tmp_path / "checkpoint.json"
    workflow.save_checkpoint(expected, path, requested=True)
    counts = _spy_validation_and_dumps(monkeypatch)
    loaded = workflow.load_checkpoint(path)
    assert loaded == expected
    assert counts["validate"] == 1
    assert counts["dumps"] == 0

    counts["validate"] = 0
    counts["dumps"] = 0
    code, output = run_cli(monkeypatch, capsys, "validate", path)
    assert code == 0 and "Valid handoff/checkpoint" in output
    assert counts["validate"] == 1
    assert counts["dumps"] == 0


def test_batch_workflow_does_not_serialize_json_until_save_checkpoint(tmp_path, monkeypatch):
    n = 100
    requests = [request(f"{i} Example Ave") for i in range(n)]
    counts = _spy_validation_and_dumps(monkeypatch)

    doc = workflow.new_workflow("batch-100", requests, n, n)
    for i in range(n):
        input_id = f"input-{i + 1:06}"
        doc = workflow.reserve_attempt(doc, [input_id], 1)
        doc = workflow.complete_attempt(doc, f"attempt-{i + 1:06}", "success", 1)
        row = success(doc["results"][i])
        row["candidates"][0]["provenance"]["evidence_id"] = f"e-{i + 1}"
        doc = workflow.set_result(doc, row)

    workflow.validate(doc)
    assert counts["dumps"] == 0
    assert workflow.pending_input_ids(doc) == []

    dest = tmp_path / "batch.json"
    workflow.save_checkpoint(doc, dest, requested=True)
    assert counts["dumps"] == 1
    assert workflow.load_checkpoint(dest) == doc
    assert counts["dumps"] == 1


@pytest.mark.parametrize(
    "bad_value",
    [
        object(),
        {1, 2},
        float("nan"),
        float("inf"),
        float("-inf"),
        {1: "x"},
        "\ud800",
        {"\ud800": "x"},
    ],
)
def test_non_json_values_rejected_without_calling_dumps(monkeypatch, bad_value):
    doc = workflow.new_workflow("non-json", [request()], 1, 1)
    row = success(doc["results"][0])
    row["candidates"][0]["facts"] = {"bad": bad_value}

    counts = _spy_validation_and_dumps(monkeypatch)
    with pytest.raises(
        workflow.ValidationError, match=r"^\$: Handoff must contain finite JSON values$"
    ):
        workflow.set_result(doc, row)
    assert counts["dumps"] == 0

    doc["results"][0] = row
    counts["dumps"] = 0
    with pytest.raises(
        workflow.ValidationError, match=r"^\$: Handoff must contain finite JSON values$"
    ):
        workflow.validate(doc)
    assert counts["dumps"] == 0


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_load_checkpoint_rejects_non_finite_json_without_dumps(tmp_path, monkeypatch, constant):
    doc = workflow.set_result(state(), success(state()["results"][0]))
    doc["results"][0]["candidates"][0]["facts"] = {"num": "__CONST__"}
    path = tmp_path / "nonfinite.json"
    path.write_text(json.dumps(doc).replace('"__CONST__"', constant, 1), encoding="utf-8")

    counts = _spy_validation_and_dumps(monkeypatch)
    with pytest.raises(
        workflow.ValidationError, match=r"^\$: Handoff must contain finite JSON values$"
    ):
        workflow.load_checkpoint(path)
    assert counts["dumps"] == 0


def test_json_compatible_edge_types_accepted_and_saved(tmp_path):
    from enum import IntEnum

    class Code(IntEnum):
        ONE = 1

    class SubFloat(float):
        pass

    doc = workflow.new_workflow("edge-json", [request()], 1, 1)
    row = success(doc["results"][0])
    row["candidates"][0]["facts"] = {
        "tuple_val": ("a", [1, True, None]),
        "enum_val": Code.ONE,
        "float_sub": SubFloat(2.5),
    }
    doc = workflow.set_result(doc, row)
    workflow.validate(doc)
    dest = tmp_path / "edge.json"
    workflow.save_checkpoint(doc, dest, requested=True)
    loaded = workflow.load_checkpoint(dest)
    facts = loaded["results"][0]["candidates"][0]["facts"]
    assert facts == {"tuple_val": ["a", [1, True, None]], "enum_val": 1, "float_sub": 2.5}
    assert type(facts["enum_val"]) is int
    assert facts["tuple_val"][1][1] is True


def test_save_checkpoint_dumps_once(tmp_path, monkeypatch):
    doc = state()
    counts = _spy_validation_and_dumps(monkeypatch)
    workflow.save_checkpoint(doc, tmp_path / "checkpoint.json", requested=True)
    assert counts["validate"] == 1
    assert counts["dumps"] == 1


def test_cli_save_validates_and_dumps_once(tmp_path, monkeypatch, capsys):
    source = tmp_path / "input.json"
    destination = tmp_path / "checkpoint.json"
    source.write_text(json.dumps(state()), encoding="utf-8")
    counts = _spy_validation_and_dumps(monkeypatch)
    code, output = run_cli(monkeypatch, capsys, "save", source, destination)
    assert code == 0 and "Saved checkpoint" in output
    assert counts["validate"] == 1
    assert counts["dumps"] == 1


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink test")
@pytest.mark.parametrize("replace", [False, True])
def test_save_checkpoint_and_cli_refuse_symlink_destination(tmp_path, monkeypatch, capsys, replace):
    target = tmp_path / "target.json"
    target.write_text("do-not-overwrite", encoding="utf-8")
    link = tmp_path / "checkpoint-link.json"
    link.symlink_to(target)

    doc = state()
    with pytest.raises(workflow.ValidationError, match="symlink"):
        workflow.save_checkpoint(doc, link, requested=True, replace=replace)
    assert target.read_text(encoding="utf-8") == "do-not-overwrite"

    source = tmp_path / "input.json"
    source.write_text(json.dumps(doc), encoding="utf-8")
    args = ["save", source, link, *(["--replace"] if replace else [])]
    code, output = run_cli(monkeypatch, capsys, *args)
    assert code == 1
    assert "Cannot save checkpoint:" in output
    assert "symlink" in output
    assert target.read_text(encoding="utf-8") == "do-not-overwrite"


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink test")
def test_save_checkpoint_refuses_dangling_symlink_destination(tmp_path, monkeypatch, capsys):
    target = tmp_path / "missing-target.json"
    link = tmp_path / "dangling-link.json"
    link.symlink_to(target)

    doc = state()
    with pytest.raises(workflow.ValidationError, match="symlink"):
        workflow.save_checkpoint(doc, link, requested=True, replace=True)
    assert not target.exists()

    source = tmp_path / "input.json"
    source.write_text(json.dumps(doc), encoding="utf-8")
    code, output = run_cli(monkeypatch, capsys, "save", source, link, "--replace")
    assert code == 1
    assert "Cannot save checkpoint:" in output
    assert "symlink" in output
    assert not target.exists()


@pytest.mark.parametrize(
    ("error_value", "message"),
    [
        (None, r"results\[0\]: Invalid error fields"),
        ({"category": "rate_limit", "message": "429"}, r"results\[0\]: Invalid error fields"),
        (
            {
                "category": "rate_limit",
                "message": "429",
                "outcome_uncertain": False,
                "extra": 1,
            },
            r"results\[0\]: Invalid error fields",
        ),
        (
            {"category": "   ", "message": "429", "outcome_uncertain": False},
            r"results\[0\]: Missing error details",
        ),
        (
            {"category": "rate_limit", "message": "", "outcome_uncertain": False},
            r"results\[0\]: Missing error details",
        ),
        (
            {"category": "rate_limit", "message": "429", "outcome_uncertain": 1},
            r"results\[0\]: Missing error details",
        ),
        (
            {"category": "rate_limit", "message": "429", "outcome_uncertain": "false"},
            r"results\[0\]: Missing error details",
        ),
    ],
)
def test_error_row_rejects_malformed_error_objects(error_value, message):
    doc = state()
    doc["results"][0].update(lookup_status="error", match_status="not_assessed", error=error_value)
    with pytest.raises(workflow.ValidationError, match=message):
        workflow.validate(doc)


def test_valid_error_row_passes_and_non_error_rows_reject_error_object():
    valid_error = {
        "category": "rate_limit",
        "message": "Upstream returned 429",
        "outcome_uncertain": False,
    }
    doc = state()
    doc["results"][0].update(lookup_status="error", match_status="not_assessed", error=valid_error)
    workflow.validate(doc)

    not_attempted = state()
    not_attempted["results"][0]["error"] = valid_error
    with pytest.raises(
        workflow.ValidationError, match=r"results\[0\]: Error details conflict with lookup status"
    ):
        workflow.validate(not_attempted)

    succeeded = workflow.set_result(state(), success(state()["results"][0]))
    succeeded["results"][0]["error"] = valid_error
    with pytest.raises(
        workflow.ValidationError, match=r"results\[0\]: Error details conflict with lookup status"
    ):
        workflow.validate(succeeded)


def test_reuse_result_error_guards():
    base = workflow.new_workflow("reuse-guards", [request(), request()], 2, 2)
    with pytest.raises(workflow.ValidationError, match="Unknown input ID"):
        workflow.reuse_result(base, "missing-src", "input-000002")

    with_success = workflow.set_result(base, success(base["results"][0]))
    with pytest.raises(workflow.ValidationError, match="Unknown input ID"):
        workflow.reuse_result(with_success, "input-000001", "missing-dst")

    with pytest.raises(workflow.ValidationError, match="Only successful evidence can be reused"):
        workflow.reuse_result(base, "input-000001", "input-000002")

    errored = deepcopy(base)
    errored["results"][0].update(
        lookup_status="error",
        match_status="not_assessed",
        error={"category": "timeout", "message": "timed out", "outcome_uncertain": True},
    )
    with pytest.raises(workflow.ValidationError, match="Only successful evidence can be reused"):
        workflow.reuse_result(errored, "input-000001", "input-000002")

    reserved = workflow.reserve_attempt(with_success, ["input-000002"], 1)
    with pytest.raises(workflow.ValidationError, match="Target already attempted or resolved"):
        workflow.reuse_result(reserved, "input-000001", "input-000002")

    with pytest.raises(workflow.ValidationError, match="Target already attempted or resolved"):
        workflow.reuse_result(with_success, "input-000001", "input-000001")


def test_cli_unicode_missing_and_unwritable_save_error_exits(tmp_path, monkeypatch, capsys):
    bad_utf8 = tmp_path / "secret-bad.json"
    bad_utf8.write_bytes(b"\xff\xfe\x00\x00")
    code, output = run_cli(monkeypatch, capsys, "validate", bad_utf8)
    assert code == 1
    assert "Malformed JSON encoding" in output
    assert "secret-bad" not in output

    missing = tmp_path / "secret-missing.json"
    code, output = run_cli(monkeypatch, capsys, "pending", missing)
    assert code == 1
    assert "Cannot read input" in output
    assert "secret-missing" not in output

    source = tmp_path / "valid.json"
    source.write_text(json.dumps(state()), encoding="utf-8")
    nonexistent_parent = tmp_path / "no-such-dir" / "checkpoint.json"
    code, output = run_cli(monkeypatch, capsys, "save", source, nonexistent_parent)
    assert code == 1
    assert "Cannot write checkpoint" in output
    assert "no-such-dir" not in output


@pytest.mark.parametrize(("old_val", "new_val"), [(1, True), (0, False), (True, 1), (False, 0)])
def test_validate_and_set_result_reject_bool_int_candidate_mismatches(old_val, new_val):
    doc = workflow.new_workflow("bool-int", [request()], 1, 1)
    base_row = success(doc["results"][0])
    base_row["candidates"][0]["facts"] = {"active": old_val}
    doc = workflow.set_result(doc, base_row)

    # Same source observation with bool vs int in facts must fail validate().
    conflicting_doc = deepcopy(doc)
    duplicate = deepcopy(base_row["candidates"][0])
    duplicate["facts"] = {"active": new_val}
    conflicting_doc["results"][0]["candidates"].append(duplicate)
    with pytest.raises(
        workflow.ValidationError, match="Conflicting snapshots share one source observation"
    ):
        workflow.validate(conflicting_doc)

    # set_result() must not accept mutating candidate facts from int to bool (or vice versa).
    mutated_row = deepcopy(base_row)
    mutated_row["candidates"][0]["facts"] = {"active": new_val}
    with pytest.raises(
        workflow.ValidationError, match="Cannot discard existing candidate evidence"
    ):
        workflow.set_result(doc, mutated_row)


def _nested_list(depth: int):
    value: object = "leaf"
    for _ in range(depth):
        value = [value]
    return value


def _nested_tuple(depth: int):
    value: object = "leaf"
    for _ in range(depth):
        value = (value,)
    return value


@pytest.mark.parametrize("depth", [150, 1500])
def test_set_result_rejects_deeply_nested_row_before_deepcopy(depth):
    doc = workflow.new_workflow("deep-row", [request()], 1, 1)
    row = success(doc["results"][0])
    row["candidates"][0]["facts"] = {"nested": _nested_list(depth)}
    with pytest.raises(workflow.ValidationError, match="nesting"):
        workflow.set_result(doc, row)


def test_tuple_nesting_over_limit_rejected_everywhere(tmp_path):
    doc = workflow.new_workflow("deep-tuple", [request()], 1, 1)
    row = success(doc["results"][0])
    row["candidates"][0]["facts"] = {"nested": _nested_tuple(150)}
    with pytest.raises(workflow.ValidationError, match="nesting"):
        workflow.set_result(doc, row)
    doc["results"][0] = row
    with pytest.raises(workflow.ValidationError, match="nesting"):
        workflow.validate(doc)
    dest = tmp_path / "tuple.json"
    with pytest.raises(workflow.ValidationError, match="nesting"):
        workflow.save_checkpoint(doc, dest, requested=True)
    assert not dest.exists()


def test_load_checkpoint_rejects_recursion_depth_json_with_validation_error(tmp_path, monkeypatch):
    doc = state()
    doc["results"][0] = success(doc["results"][0])
    doc["results"][0]["candidates"][0]["facts"] = {"nested": "__DEEP__"}
    path = tmp_path / "deep.json"
    depth = 1500
    nested_json = "[" * depth + '"leaf"' + "]" * depth
    path.write_text(json.dumps(doc).replace('"__DEEP__"', nested_json, 1), encoding="utf-8")
    with pytest.raises(workflow.ValidationError, match="nesting"):
        workflow.load_checkpoint(path)

    # On Python versions/parsers where json.load() raises RecursionError directly,
    # load_checkpoint() must still convert it to ValidationError.
    def boom(_stream, **_kwargs):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(workflow.json, "load", boom)
    with pytest.raises(workflow.ValidationError, match="nesting"):
        workflow.load_checkpoint(path)


def test_save_checkpoint_fallback_cleans_up_on_write_failure_and_fsyncs_on_success(
    tmp_path, monkeypatch
):
    import errno

    def exdev_link(src, dst):
        raise OSError(errno.EXDEV, "cross-device link")

    monkeypatch.setattr(workflow.os, "link", exdev_link)
    real_open = os.open
    real_fdopen = os.fdopen
    real_fsync = os.fsync

    # 1. Write failure after os.open/os.fdopen must remove partial dest and temp file.
    dest_fail = tmp_path / "fail.json"

    class FailingHandle:
        def __init__(self, inner):
            self._inner = inner

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            self._inner.close()
            return False

        def write(self, _data):
            self._inner.write(b"partial")
            raise OSError(errno.ENOSPC, "no space left on device")

    def fdopen_failing(fd, mode="r", *args, **kwargs):
        handle = real_fdopen(fd, mode, *args, **kwargs)
        if mode == "wb" and dest_fail.exists():
            return FailingHandle(handle)
        return handle

    monkeypatch.setattr(workflow.os, "fdopen", fdopen_failing)
    with pytest.raises(OSError, match="no space"):
        workflow.save_checkpoint(state(), dest_fail, requested=True)
    assert not dest_fail.exists()
    assert list(tmp_path.iterdir()) == []

    # 2. Write success must unlink temp file BEFORE os.open(..., 0o600) and call os.fsync.
    monkeypatch.setattr(workflow.os, "fdopen", real_fdopen)
    dest_ok = tmp_path / "ok.json"
    fsync_calls = 0
    temp_files_at_open = []
    open_modes = []

    def spy_fsync(fd):
        nonlocal fsync_calls
        fsync_calls += 1
        return real_fsync(fd)

    def open_recording(file, flags, mode=0o777, *args, **kwargs):
        if Path(file) == dest_ok:
            open_modes.append(mode)
            temp_files_at_open.extend(
                p.name for p in tmp_path.iterdir() if p.name.startswith(".regrid-checkpoint-")
            )
        return real_open(file, flags, mode, *args, **kwargs)

    monkeypatch.setattr(workflow.os, "fsync", spy_fsync)
    monkeypatch.setattr(workflow.os, "open", open_recording)
    doc = state()
    workflow.save_checkpoint(doc, dest_ok, requested=True)
    assert temp_files_at_open == []
    assert open_modes == [0o600]
    assert fsync_calls == 2  # once for NamedTemporaryFile, once for fallback handle
    assert workflow.load_checkpoint(dest_ok) == doc
    assert list(tmp_path.iterdir()) == [dest_ok]

    # 3. FileExistsError during os.open(..., O_CREAT | O_EXCL) must preserve pre-existing destination.
    dest_ok.write_bytes(b"existing-checkpoint")
    with pytest.raises(FileExistsError):
        workflow.save_checkpoint(doc, dest_ok, requested=True)
    assert dest_ok.read_bytes() == b"existing-checkpoint"


def test_max_depth_evidence_survives_caller_mutation_and_checkpoint_round_trip(tmp_path):
    doc = workflow.new_workflow("boundary-ok", [request()], 1, 1)
    row = success(doc["results"][0])
    row["candidates"][0]["facts"] = {"nested": _nested_list(94)}
    updated = workflow.set_result(doc, row)
    row["candidates"][0]["facts"]["nested"].clear()
    workflow.validate(updated)
    path = tmp_path / "checkpoint.json"
    workflow.save_checkpoint(updated, path, requested=True)
    restored = workflow.load_checkpoint(path)
    assert restored["results"][0]["candidates"][0]["facts"] == {"nested": _nested_list(94)}
    assert restored["budget"] == doc["budget"] and restored["attempts"] == []
    assert doc["results"][0]["candidates"] == []


@pytest.mark.parametrize("depth", [95, 96])
def test_set_result_rejects_nesting_that_would_exceed_document_limit(depth):
    doc = workflow.new_workflow("boundary-fail", [request()], 1, 1)
    row = success(doc["results"][0])
    row["candidates"][0]["facts"] = {"nested": _nested_list(depth)}
    with pytest.raises(workflow.ValidationError, match="nesting"):
        workflow.set_result(doc, row)


def test_oversized_int_rejected_in_new_validate_set_result_and_save(tmp_path, monkeypatch):
    huge = 10**5000
    msg = r"^\$: Handoff must contain finite JSON values$"

    with pytest.raises(workflow.ValidationError, match=msg):
        workflow.new_workflow("huge-budget", [request()], huge, 1)

    doc = workflow.new_workflow("huge-fact", [request()], 1, 1)
    row = success(doc["results"][0])
    row["candidates"][0]["facts"] = {"huge": huge}
    with pytest.raises(workflow.ValidationError, match=msg):
        workflow.set_result(doc, row)

    doc["results"][0] = row
    with pytest.raises(workflow.ValidationError, match=msg):
        workflow.validate(doc)

    dest = tmp_path / "huge.json"
    with pytest.raises(workflow.ValidationError, match=msg):
        workflow.save_checkpoint(doc, dest, requested=True)
    assert not dest.exists()

    # Even if json.dumps fails directly during serialization, save_checkpoint wraps ValueError.
    def boom_dumps(*_args, **_kwargs):
        raise ValueError("Exceeds the limit")

    monkeypatch.setattr(workflow.json, "dumps", boom_dumps)
    with pytest.raises(workflow.ValidationError, match=msg):
        workflow.save_checkpoint(state(), dest, requested=True)
    assert not dest.exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX file mode test")
def test_save_checkpoint_fallback_uses_owner_only_permissions(tmp_path, monkeypatch):
    import errno
    import stat

    def unsupported_link(src, dst):
        raise OSError(errno.ENOTSUP, "hard links not supported")

    monkeypatch.setattr(workflow.os, "link", unsupported_link)
    dest = tmp_path / "fallback.json"
    workflow.save_checkpoint(state(), dest, requested=True)
    assert stat.S_IMODE(dest.stat().st_mode) == 0o600


def test_save_checkpoint_fallback_suppresses_secondary_unlink_error(tmp_path, monkeypatch):
    import errno

    def exdev_link(src, dst):
        raise OSError(errno.EXDEV, "cross-device link")

    monkeypatch.setattr(workflow.os, "link", exdev_link)
    dest = tmp_path / "fail.json"
    real_fdopen = os.fdopen
    real_unlink = Path.unlink

    class FailingHandle:
        def __init__(self, inner):
            self._inner = inner

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            self._inner.close()
            return False

        def write(self, _data):
            raise OSError(errno.ENOSPC, "no space left on device")

    def fdopen_failing(fd, mode="r", *args, **kwargs):
        handle = real_fdopen(fd, mode, *args, **kwargs)
        if mode == "wb" and dest.exists():
            return FailingHandle(handle)
        return handle

    def failing_unlink(self, *args, **kwargs):
        if self == dest:
            raise OSError(errno.EIO, "unlink failed")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(workflow.os, "fdopen", fdopen_failing)
    monkeypatch.setattr(Path, "unlink", failing_unlink)
    with pytest.raises(OSError, match="no space"):
        workflow.save_checkpoint(state(), dest, requested=True)


def test_set_result_large_multi_candidate_preserves_strictness_and_handles_malformed():
    doc = workflow.new_workflow("multi-cand", [request()], 1, 1)
    base_row = success(doc["results"][0])
    base_cand = base_row["candidates"][0]
    candidates = []
    for i in range(260):
        cand = deepcopy(base_cand)
        cand["parcel_id"] = f"TEST-{i}"
        cand["facts"] = {"recorded_owner": f"Owner {i}", "active": 1 if i == 0 else False}
        candidates.append(cand)
    base_row["candidates"] = candidates
    base_row["match_status"] = "ambiguous"
    doc = workflow.set_result(doc, base_row)

    # Appending an additional candidate preserves all 260 efficiently.
    added_row = deepcopy(doc["results"][0])
    extra = deepcopy(base_cand)
    extra["parcel_id"] = "TEST-260"
    extra["facts"] = {"recorded_owner": "Owner 260", "active": False}
    added_row["candidates"].append(extra)
    updated = workflow.set_result(doc, added_row)
    assert len(updated["results"][0]["candidates"]) == 261

    # Bool vs int strictness preserved at scale.
    bool_flipped = deepcopy(added_row)
    bool_flipped["candidates"][0]["facts"]["active"] = True
    with pytest.raises(
        workflow.ValidationError, match="Cannot discard existing candidate evidence"
    ):
        workflow.set_result(doc, bool_flipped)

    # Dropping one existing candidate is rejected.
    dropped = deepcopy(added_row)
    dropped["candidates"].pop(125)
    with pytest.raises(
        workflow.ValidationError, match="Cannot discard existing candidate evidence"
    ):
        workflow.set_result(doc, dropped)

    # Malformed candidate entries in incoming row are rejected with ValidationError, not TypeError.
    for bad_cand in [
        "not-a-dict",
        {"parcel_id": "X", "address": None, "facts": {}, "provenance": "not-a-dict"},
        {
            "parcel_id": "X",
            "address": None,
            "facts": {},
            "provenance": {"provider": 123, "evidence_id": "e-1"},
        },
        {
            "parcel_id": 999,
            "address": None,
            "facts": {},
            "provenance": {"provider": "Regrid", "evidence_id": "e-1"},
        },
    ]:
        with_bad = deepcopy(added_row)
        with_bad["candidates"].append(bad_cand)
        with pytest.raises(workflow.ValidationError):
            workflow.set_result(doc, with_bad)

        missing_old = deepcopy(doc["results"][0])
        missing_old["candidates"] = [bad_cand]
        with pytest.raises(workflow.ValidationError, match="Cannot discard existing candidate"):
            workflow.set_result(doc, missing_old)


def test_complete_attempt_rejects_unhashable_state_and_huge_int():
    doc = workflow.new_workflow("huge-complete", [request(), request("14 Example Ave")], 2, 2)
    doc = workflow.reserve_attempt(doc, ["input-000001"], 1)
    doc = workflow.reserve_attempt(doc, ["input-000002"], 1)
    before = deepcopy(doc)
    with pytest.raises(workflow.ValidationError, match="^Invalid completion state$"):
        workflow.complete_attempt(doc, "attempt-000001", ["success"], 1)  # type: ignore[arg-type]
    with pytest.raises(
        workflow.ValidationError, match=r"^\$: Handoff must contain finite JSON values$"
    ):
        workflow.complete_attempt(doc, "attempt-000001", "success", 10**5000)
    assert doc == before

    # Even when individual values fit within 4300 digits, a sum crossing the limit is rejected.
    doc = workflow.complete_attempt(doc, "attempt-000001", "success", 10**4300 - 1)
    with pytest.raises(
        workflow.ValidationError, match=r"^\$: Handoff must contain finite JSON values$"
    ):
        workflow.complete_attempt(doc, "attempt-000002", "success", 1)


def test_clone_json_mutation_isolation_across_containers_and_workflow_ops():
    class SubDict(dict):
        pass

    class SubList(list):
        pass

    class SubTuple(tuple):
        pass

    shared = {"k": [1, 2]}
    original = {
        "empty_dict": {},
        "empty_list": [],
        "empty_tuple": (),
        "nested_dict": {"inner": [1, {"deep": "v"}]},
        "nested_tuple": ("head", [10, {"flag": True}], (("inner_t", [20]), ())),
        "shared_a": shared,
        "shared_b": shared,
        "sub_dict": SubDict(a=[3]),
        "sub_list": SubList([{"b": 4}]),
        "sub_tuple": SubTuple(([5],)),
        "fallback_set": {1, 2},
    }
    snapshot = deepcopy(original)

    cloned = workflow._clone_json(original)
    assert cloned == snapshot
    assert cloned is not original
    assert cloned["empty_dict"] is not original["empty_dict"]
    assert cloned["empty_list"] is not original["empty_list"]
    assert type(cloned["nested_tuple"]) is tuple
    assert type(cloned["nested_tuple"][2]) is tuple
    assert type(cloned["nested_tuple"][2][0]) is tuple
    assert cloned["shared_a"] is not cloned["shared_b"]

    # Mutate every mutable container in the clone; original must remain untouched.
    cloned["empty_dict"]["x"] = 1
    cloned["empty_list"].append("x")
    cloned["nested_dict"]["inner"][1]["deep"] = "changed"
    cloned["nested_tuple"][1].append(99)
    cloned["nested_tuple"][1][1]["flag"] = False
    cloned["nested_tuple"][2][0][1].append(999)
    cloned["shared_a"]["k"].append(3)
    cloned["sub_dict"]["a"].append(4)
    cloned["sub_list"][0]["b"] = 99
    cloned["sub_tuple"][0].append(6)
    cloned["fallback_set"].add(3)
    assert original == snapshot
    assert cloned["shared_b"] == {"k": [1, 2]}

    # Root-level list, tuple, and scalar cloning.
    root_tuple = ({"a": [1]}, ("b", [2]))
    cloned_tuple = workflow._clone_json(root_tuple)
    assert type(cloned_tuple) is tuple and type(cloned_tuple[1]) is tuple
    cloned_tuple[0]["a"].append(9)
    cloned_tuple[1][1].append(8)
    assert root_tuple == ({"a": [1]}, ("b", [2]))
    assert workflow._clone_json([]) == []
    assert workflow._clone_json({}) == {}
    assert workflow._clone_json(()) == ()
    assert workflow._clone_json("plain") == "plain"

    # Workflow operations isolate returned docs from caller-held input docs.
    req = {"address": "12 Example Ave, Example NJ 08033", "parcel_id": None, "scope": None}
    doc = workflow.new_workflow("iso", [req], 2, 2, schema_version="1.1")
    req["address"] = "MUTATED"
    assert doc["results"][0]["requested"]["address"] == "12 Example Ave, Example NJ 08033"

    reserved = workflow.reserve_attempt(doc, ["input-000001"], 1)
    settled = workflow.complete_attempt(reserved, "attempt-000001", "success", 1)
    row = success(settled["results"][0])
    updated = workflow.set_result(settled, row)
    row["candidates"][0]["facts"]["recorded_owner"] = "MUTATED"
    updated["results"][0]["candidates"][0]["facts"]["extra"] = [1]
    assert settled["results"][0]["candidates"] == []
    assert updated["results"][0]["candidates"][0]["facts"]["recorded_owner"] == "Example LLC"
    assert reserved["attempts"][0]["state"] == "pending"
    assert doc["attempts"] == []


def test_clone_json_and_validation_preserve_scalar_subtypes_and_nesting_depth():
    from enum import IntEnum

    class Code(IntEnum):
        ONE = 1

    class SubFloat(float):
        pass

    class SubInt(int):
        pass

    class SubStr(str):
        pass

    payload = {
        "bool_true": True,
        "bool_false": False,
        "int_one": 1,
        "int_zero": 0,
        "enum_val": Code.ONE,
        "float_sub": SubFloat(2.5),
        "int_sub": SubInt(7),
        "str_sub": SubStr("ok"),
        "utf8": "Café 東京",
        "nested_tuple": (True, 1, Code.ONE, SubFloat(3.5), [False, 0]),
    }
    workflow._check_json_value(payload)
    cloned = workflow._clone_json(payload)
    assert type(cloned["bool_true"]) is bool and cloned["bool_true"] is True
    assert type(cloned["bool_false"]) is bool and cloned["bool_false"] is False
    assert type(cloned["int_one"]) is int and cloned["int_one"] == 1
    assert type(cloned["int_zero"]) is int and cloned["int_zero"] == 0
    assert type(cloned["enum_val"]) is Code and cloned["enum_val"] is Code.ONE
    assert type(cloned["float_sub"]) is SubFloat and cloned["float_sub"] == 2.5
    assert type(cloned["int_sub"]) is SubInt and cloned["int_sub"] == 7
    assert type(cloned["str_sub"]) is SubStr and cloned["str_sub"] == "ok"
    assert cloned["utf8"] == "Café 東京"
    assert type(cloned["nested_tuple"]) is tuple
    assert type(cloned["nested_tuple"][0]) is bool
    assert type(cloned["nested_tuple"][1]) is int
    assert type(cloned["nested_tuple"][2]) is Code
    assert type(cloned["nested_tuple"][3]) is SubFloat
    cloned["nested_tuple"][4].append(2)
    assert payload["nested_tuple"][4] == [False, 0]

    # Subclass invalid values are rejected with the exact finite-JSON error.
    finite_msg = r"^\$: Handoff must contain finite JSON values$"
    for bad in (
        {"x": SubFloat("nan")},
        {"x": SubFloat("inf")},
        {"x": SubInt(10**5000)},
        {"x": SubStr("\ud800")},
        {SubStr("\ud800"): "x"},
        [SubFloat("-inf")],
        [SubStr("\ud800")],
    ):
        with pytest.raises(workflow.ValidationError, match=finite_msg):
            workflow._check_json_value(bad)

    # Exact nesting-depth boundary checks (including empty containers at the limit).
    nesting_msg = r"^\$: Handoff nesting exceeds checkpoint limit$"
    workflow._check_json_value({"a": []}, max_depth=2)
    workflow._check_json_value({"a": {}}, max_depth=2)
    workflow._check_json_value({"a": ()}, max_depth=2)
    for over_limit in ({"a": [[]]}, {"a": [{}]}, {"a": [()]}, [[[]]]):
        with pytest.raises(workflow.ValidationError, match=nesting_msg):
            workflow._check_json_value(over_limit, max_depth=2)

    # Iterative _clone_json handles deep nesting beyond Python's default recursion limit.
    deep_list = _nested_list(1500)
    cloned_deep_list = workflow._clone_json(deep_list)
    assert cloned_deep_list is not deep_list
    deep_tuple = _nested_tuple(1500)
    cloned_deep_tuple = workflow._clone_json(deep_tuple)
    assert type(cloned_deep_tuple) is tuple


def test_batch_loop_100_completes_cleanly_and_accurately(tmp_path):
    import subprocess
    import sys

    n = 100
    requests = [request(f"{i} Example Ave, Example NJ 08033") for i in range(n)]
    doc = workflow.new_workflow("batch-loop-100", requests, n + 1, n, schema_version="1.1")
    doc = workflow.reserve_attempt(doc, [], 0, kind="diagnostic")
    doc = workflow.complete_attempt(doc, "attempt-000001", "success", 0)

    mid_snapshot = None
    for i in range(n):
        input_id = f"input-{i + 1:06}"
        attempt_id = f"attempt-{i + 2:06}"
        doc = workflow.reserve_attempt(doc, [input_id], 1)
        doc = workflow.complete_attempt(doc, attempt_id, "success", 1)
        row = success(doc["results"][i])
        row["candidates"][0]["parcel_id"] = f"TEST-{i + 1}"
        row["candidates"][0]["provenance"]["evidence_id"] = f"e-{i + 1}"
        row["candidates"][0]["facts"] = {
            "recorded_owner": f"Owner Café {i + 1}",
            "active": i % 2 == 0,
            "units": i % 2,
            "acres": round(0.25 + i * 0.01, 2),
        }
        doc = workflow.set_result(doc, row)
        if i == 49:
            mid_snapshot = doc

    workflow.validate(doc)
    assert len(doc["results"]) == n
    assert len(doc["attempts"]) == n + 1
    assert doc["attempts"][0]["kind"] == "diagnostic"
    assert doc["budget"] == {
        "max_requests": n + 1,
        "max_records": n,
        "attempted_requests": n + 1,
        "returned_records": n,
        "uncertain_records": 0,
    }
    assert workflow.pending_input_ids(doc) == []
    assert mid_snapshot is not None
    assert mid_snapshot["budget"]["returned_records"] == 50
    assert mid_snapshot["results"][99]["lookup_status"] == "not_attempted"

    for i, row in enumerate(doc["results"]):
        assert row["input_id"] == f"input-{i + 1:06}"
        assert row["lookup_status"] == "success"
        assert row["match_status"] == "confirmed"
        facts = row["candidates"][0]["facts"]
        assert type(facts["active"]) is bool and facts["active"] is (i % 2 == 0)
        assert type(facts["units"]) is int and facts["units"] == i % 2

    # Standalone stdlib-only check under python3 -I.
    checkpoint = tmp_path / "batch-100.json"
    workflow.save_checkpoint(doc, checkpoint, requested=True)
    proc = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "validate", str(checkpoint)],
        text=True,
        capture_output=True,
        check=True,
    )
    assert proc.stdout.strip() == "Valid handoff/checkpoint"


def test_checkpoint_arrays_can_be_resubmitted_as_original_evidence(tmp_path):
    doc = state()
    row = success(doc["results"][0])
    row["candidates"][0]["facts"]["aliases"] = ("Å", (True, 3))
    doc = workflow.set_result(doc, row)
    path = tmp_path / "resume.json"
    workflow.save_checkpoint(doc, path, requested=True)
    resumed = workflow.load_checkpoint(path)
    workflow.validate(workflow.set_result(resumed, row))
    row["candidates"][0]["facts"]["aliases"] = ("Å", (1, 3))
    with pytest.raises(workflow.ValidationError, match="discard"):
        workflow.set_result(resumed, row)


@pytest.mark.parametrize("ids", ["AB", {0: "A", 1: "B"}, 42])
def test_new_workflow_rejects_non_list_input_ids(ids):
    with pytest.raises(workflow.ValidationError, match="Input IDs"):
        workflow.new_workflow("batch", [request(), request()], 2, 2, input_ids=ids)


def test_conflicting_repeated_evidence_checked_in_linear_work(monkeypatch):
    doc = state()
    row = success(doc["results"][0])
    count = 64
    row["candidates"] *= count
    doc = workflow.set_result(doc, row)
    conflict = deepcopy(row["candidates"][0])
    conflict["facts"]["recorded_owner"] = "Different"
    row["candidates"] = [conflict] * count + row["candidates"][:1]
    comparisons = 0
    equal = workflow._json_equal

    def counted(left, right):
        nonlocal comparisons
        comparisons += 1
        return equal(left, right)

    monkeypatch.setattr(workflow, "_json_equal", counted)
    with pytest.raises(workflow.ValidationError, match="Conflicting snapshots"):
        workflow.set_result(doc, row)
    assert comparisons <= 4 * count


def test_checkpoint_rejects_conflicting_attempt_totals(tmp_path):
    path = tmp_path / "checkpoint.json"
    raw = json.dumps(state()).replace(
        '"attempted_requests": 0', '"attempted_requests": 1, "attempted_requests": 0'
    )
    assert raw.count('"attempted_requests"') == 2
    path.write_text(raw, encoding="utf-8")
    with pytest.raises(workflow.ValidationError, match="Duplicate JSON object key"):
        workflow.load_checkpoint(path)


@pytest.mark.skipif(os.name == "nt", reason="POSIX replacement of an open file")
def test_failed_checkpoint_sync_preserves_concurrent_replacement(tmp_path, monkeypatch):
    path = tmp_path / "checkpoint.json"
    replacement = tmp_path / "replacement.json"
    replacement.write_text("other writer", encoding="utf-8")
    fsync = os.fsync

    def no_links(*args):
        raise OSError("no hard links")

    def fail_after_replacement(fd):
        if path.exists():
            replacement.replace(path)
            raise OSError("sync failed")
        fsync(fd)

    monkeypatch.setattr(os, "link", no_links)
    monkeypatch.setattr(os, "fsync", fail_after_replacement)
    with pytest.raises(OSError, match="sync failed"):
        workflow.save_checkpoint(state(), path, requested=True)
    assert path.read_text(encoding="utf-8") == "other writer"
