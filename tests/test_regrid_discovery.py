"""Discovery trials remain blinded and filesystem-only."""

import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys
from pathlib import Path

import pytest
from json_depth import DEEP_LOADS_DEPTH

MODULE = Path(__file__).resolve().parents[1] / "plugins/regrid-research/evals/discovery.py"
spec = importlib.util.spec_from_file_location("discovery", MODULE)
assert spec and spec.loader
discovery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(discovery)


@pytest.mark.parametrize(
    "case",
    ["existing-evidence", "structured-handoff", "checkpoint-correction", "irrelevant-request"],
)
def test_stage_blinded_metadata_and_allowlist(tmp_path, case):
    destination = tmp_path / "trial"
    manifest = discovery.stage(case, "skill", destination)
    packet = json.loads((destination / "prompt.json").read_text(encoding="utf-8"))
    cases = json.loads(MODULE.with_name("discovery-cases.json").read_bytes())
    assert packet["task"] == next(item["query"] for item in cases if item["id"] == case)
    assert "execution_limit" not in packet
    catalog = packet["available_skills"]
    assert sorted(entry["name"] for entry in catalog) == [
        "editing-spreadsheets",
        "planning-meetings",
        "property-research",
    ]
    for entry in catalog:
        assert set(entry) == {"name", "description", "path"}
        assert entry["path"] == f"skills/{entry['name']}/SKILL.md"
        body = (destination / entry["path"]).read_text(encoding="utf-8")
        assert entry["description"] and entry["description"] in body.split("---", 2)[1]
    assert "# Regrid property research" not in json.dumps(packet)
    assert manifest["files"] == {
        path.relative_to(destination).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in destination.rglob("*")
        if path.is_file()
    }
    assert not any(
        "rubric" in name or ".env" in name or name.endswith(".mcp.json")
        for name in manifest["files"]
    )
    assert {
        p.relative_to(destination / "skills/property-research").as_posix()
        for p in (destination / "skills/property-research").rglob("*")
        if p.is_file()
    } == set(discovery.ALLOWLIST)


@pytest.mark.parametrize("case", ["structured-handoff", "checkpoint-correction"])
def test_baseline_keeps_task_dependencies_but_no_target_skill(tmp_path, case):
    prompts = {}
    for variant in ("skill", "baseline"):
        staged = tmp_path / variant
        discovery.stage(case, variant, staged)
        prompts[variant] = json.loads((staged / "prompt.json").read_bytes())
        assert prompts[variant]["task_dependencies"] == [
            "support/result.schema.json",
            "support/workflow.py",
        ]
        for source in ("references/result.schema.json", "scripts/workflow.py"):
            assert (staged / "support" / Path(source).name).read_bytes() == (
                discovery.SKILL / source
            ).read_bytes()
    assert not (tmp_path / "baseline/skills/property-research").exists()
    assert prompts["baseline"] == {
        **prompts["skill"],
        "available_skills": [
            item
            for item in prompts["skill"]["available_skills"]
            if item["name"] != "property-research"
        ],
    }
    assert (tmp_path / "skill/data/evidence.json").read_bytes() == (
        tmp_path / "baseline/data/evidence.json"
    ).read_bytes()


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privilege on Windows")
def test_no_overwrite_and_no_symlink_sources(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="already exists"):
        discovery.stage("existing-evidence", "skill", tmp_path)
    root = tmp_path / "source"
    root.mkdir()
    (root / "SKILL.md").symlink_to(discovery.SKILL / "SKILL.md")
    monkeypatch.setattr(discovery, "SKILL", root)
    with pytest.raises(ValueError, match="symlinks"):
        discovery.stage("existing-evidence", "skill", tmp_path / "output")
    assert not (tmp_path / "output").exists()


def test_checkpoint_contains_real_inconsistency(tmp_path):
    discovery.stage("checkpoint-correction", "skill", tmp_path / "trial")
    fixture = json.loads((tmp_path / "trial/data/evidence.json").read_text(encoding="utf-8"))
    assert fixture["budget"]["attempted_requests"] == 0
    assert len(fixture["attempts"]) == 1
    assert fixture["budget"]["max_requests"] == 1


def test_trace_recording_and_comparison(tmp_path):
    trace = tmp_path / "trace.jsonl"
    trace.write_text(
        json.dumps(
            {
                "type": "assistant",
                "message": {
                    "model": "claude-sonnet-test-1",
                    "content": [
                        {
                            "type": "tool_use",
                            "name": "Read",
                            "input": {"file_path": "skills/property-research/SKILL.md"},
                        }
                    ],
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    skill = discovery.record(
        {"case_id": "existing-evidence", "variant": "skill"},
        trace,
        "claude-sonnet-test-1",
        "2.test",
    )
    assert skill["observed_models"] == ["claude-sonnet-test-1"]
    assert skill["read_paths"] == ["skills/property-research/SKILL.md"]
    assert skill["trace"] == [json.loads(trace.read_text(encoding="utf-8"))]
    assert skill["trace_sha256"] == hashlib.sha256(trace.read_bytes()).hexdigest()
    assert skill["tool_calls"] == [
        {"name": "Read", "input": {"file_path": "skills/property-research/SKILL.md"}}
    ]
    baseline_trace = tmp_path / "baseline.jsonl"
    baseline_trace.write_text(
        json.dumps(
            {"type": "assistant", "message": {"model": "claude-sonnet-test-1", "content": []}}
        ),
        encoding="utf-8",
    )
    baseline = discovery.record(
        {"case_id": "existing-evidence", "variant": "baseline"},
        baseline_trace,
        "claude-sonnet-test-1",
        "2.test",
    )
    comparison = discovery.compare(skill, baseline)
    assert comparison["verdict"] == "not_graded"
    assert comparison["comparison_status"] == "incomplete"
    assert comparison["skill_reads"] == ["skills/property-research/SKILL.md"]
    assert comparison["baseline_reads"] == []
    assert comparison["skill_tool_calls"] == 1
    assert comparison["baseline_tool_calls"] == 0
    baseline["requested_model"] = "other-model"
    with pytest.raises(ValueError, match="requested_model"):
        discovery.compare(skill, baseline)
    with pytest.raises(ValueError, match="explicit model"):
        discovery.record({}, trace, "sonnet", "2.test")


def test_comparison_requires_observed_models_and_identical_shared_inputs():
    base = {
        "case_id": "existing-evidence",
        "requested_model": "claude-test",
        "cli_version": "2",
        "observed_models": ["claude-test-resolved"],
        "files": {"data/evidence.json": "abc", "support/workflow.py": "def"},
        "read_paths": [],
        "tool_calls": [],
    }
    skill, baseline = {**base, "variant": "skill"}, {**base, "variant": "baseline"}
    assert discovery.compare(skill, baseline)["comparison_status"] == "comparable"
    assert (
        discovery.compare({**skill, "status": "completed"}, {**baseline, "status": "completed"})[
            "comparison_status"
        ]
        == "comparable"
    )
    assert (
        discovery.compare({**skill, "status": "failed"}, {**baseline, "status": "completed"})[
            "comparison_status"
        ]
        == "incomplete"
    )
    assert (
        discovery.compare({**skill, "status": "completed"}, {**baseline, "status": "timed_out"})[
            "comparison_status"
        ]
        == "incomplete"
    )
    with pytest.raises(ValueError, match="cli_version"):
        discovery.compare(skill, {**baseline, "cli_version": "3"})
    for path in base["files"]:
        changed = {**base["files"], path: "different"}
        with pytest.raises(ValueError, match="input hashes"):
            discovery.compare(skill, {**baseline, "files": changed})
    assert (
        discovery.compare({**skill, "files": {}}, {**baseline, "files": {}})["comparison_status"]
        == "incomplete"
    )
    baseline["observed_models"] = ["claude-other"]
    with pytest.raises(ValueError, match="observed_models"):
        discovery.compare(skill, baseline)
    baseline["observed_models"] = []
    assert discovery.compare(skill, baseline)["comparison_status"] == "incomplete"
    with pytest.raises(ValueError, match="input hashes"):
        discovery.compare(skill, {**baseline, "files": {"data/evidence.json": "abc"}})


@pytest.mark.parametrize(
    "terminal,status",
    [
        ({"type": "result", "subtype": "success", "is_error": False}, "completed"),
        ({"type": "result", "subtype": "error_max_budget_usd", "is_error": True}, "failed"),
        ({"type": "result", "subtype": "error_max_turns"}, "failed"),
        ({"type": "result", "subtype": "success", "is_error": True}, "failed"),
        ({"type": "result"}, "incomplete"),
        (None, "incomplete"),
    ],
)
def test_manual_record_derives_status_from_terminal_evidence(tmp_path, terminal, status):
    records = []
    for variant in ("skill", "baseline"):
        events = [{"type": "assistant", "message": {"model": "fixture-model", "content": []}}]
        result = terminal if variant == "skill" else {"type": "result", "subtype": "success"}
        if result is not None:
            events.append(result)
        trace = tmp_path / f"{variant}.jsonl"
        trace.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
        records.append(
            discovery.record(
                {
                    "case_id": "existing-evidence",
                    "variant": variant,
                    "files": {"data/evidence.json": "same"},
                    "status": "completed",
                },
                trace,
                "fixture-model",
                "2.test",
            )
        )
    skill, baseline = records
    assert skill["status"] == status
    expected = "comparable" if status == "completed" else "incomplete"
    assert discovery.compare(skill, baseline)["comparison_status"] == expected
    # Historical manual records omitted status. Their embedded trace is still evidence.
    skill.pop("status")
    assert discovery.compare(skill, baseline)["comparison_status"] == expected
    assert (
        discovery.compare({**skill, "trace": None}, baseline)["comparison_status"] == "incomplete"
    )


def packaged_property_research():
    """Return the packager's property-research file set, relative to the skill directory."""
    spec = importlib.util.spec_from_file_location(
        "build_claude_plugins",
        Path(__file__).resolve().parents[1] / "scripts/build_claude_plugins.py",
    )
    assert spec and spec.loader
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    plugin = Path(__file__).resolve().parents[1] / "plugins/regrid-research"
    prefix = "skills/property-research/"
    return {
        name.removeprefix(prefix)
        for name in builder.skill_files(plugin, "property-research")
        if name.startswith(prefix)
    }


def test_allowlist_matches_packaged_property_research():
    assert set(discovery.ALLOWLIST) == packaged_property_research()


def test_every_skill_link_is_staged():
    text = discovery.SKILL.joinpath("SKILL.md").read_text(encoding="utf-8")
    targets = set()
    for target in re.findall(r"\]\(([^)\s]+)\)", text):
        if "://" in target or target.startswith(("mailto:", "#")):
            continue
        path = target.split("#", 1)[0]
        if path:
            targets.add(path)
    assert targets, "SKILL.md should link to its references"
    missing = sorted(t for t in targets if t not in discovery.ALLOWLIST)
    assert missing == []


def test_metadata_missing_frontmatter_raises_value_error(tmp_path):
    bad = tmp_path / "SKILL.md"
    bad.write_text("# No frontmatter here\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Missing YAML frontmatter"):
        discovery.metadata(bad)


NULL_EVENTS = [
    {"type": "assistant", "message": None},
    {"type": "assistant", "message": {"model": None, "content": None}},
    {"type": "assistant", "message": {"content": [{"type": "tool_use"}]}},
    {
        "type": "assistant",
        "message": {"content": [{"type": "tool_use", "name": "Read", "input": None}]},
    },
    {"type": "assistant", "message": {"content": [None, "text"]}},
]


def test_extract_calls_tolerates_null_fields():
    models, calls = discovery.extract_calls(NULL_EVENTS)
    assert models == set()
    assert calls == [{"name": None, "input": {}}, {"name": "Read", "input": {}}]


def test_record_tolerates_null_fields(tmp_path):
    trace = tmp_path / "trace.jsonl"
    trace.write_text("\n".join(json.dumps(event) for event in NULL_EVENTS) + "\n", encoding="utf-8")
    report = discovery.record({}, trace, "claude-test-1", "2.test")
    assert report["read_paths"] == [None]
    assert len(report["tool_calls"]) == 2


def test_non_object_tool_input_is_preserved():
    events = [
        {
            "type": "assistant",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Read", "input": '{"file_path": "x.md"}'},
                    {"type": "tool_use", "name": "Read", "input": {"file_path": "y.md"}},
                ]
            },
        }
    ]
    _, calls = discovery.extract_calls(events)
    assert calls[0]["input"] == '{"file_path": "x.md"}'
    assert discovery.read_paths(calls) == [None, "y.md"]


def test_stage_optional_execution_limit(tmp_path):
    limit = "Only Read, Glob, and Grep are available."
    destination = tmp_path / "trial"
    manifest = discovery.stage("existing-evidence", "skill", destination, execution_limit=limit)
    prompt_path = destination / "prompt.json"
    packet = json.loads(prompt_path.read_text(encoding="utf-8"))
    assert packet["execution_limit"] == limit
    assert manifest["files"]["prompt.json"] == hashlib.sha256(prompt_path.read_bytes()).hexdigest()


def test_metadata_rejects_horizontal_rules_without_frontmatter(tmp_path):
    bad = tmp_path / "SKILL.md"
    bad.write_text("# Heading\n\n---\nname: fake\ndescription: fake\n---\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Missing YAML frontmatter"):
        discovery.metadata(bad)


def test_stage_normalizes_relative_paths_with_as_posix(tmp_path, monkeypatch):
    real_relative_to = Path.relative_to

    class WindowsLikeRel:
        def __init__(self, rel: Path):
            self._posix = rel.as_posix()

        def as_posix(self) -> str:
            return self._posix

        def __str__(self) -> str:
            return self._posix.replace("/", "\\")

    def windows_relative_to(self, *other):
        rel = real_relative_to(self, *other)
        if tmp_path in self.parents or self == tmp_path:
            return WindowsLikeRel(rel)
        return rel

    monkeypatch.setattr(Path, "relative_to", windows_relative_to)
    destination = tmp_path / "trial"
    manifest = discovery.stage("structured-handoff", "skill", destination)
    packet = json.loads((destination / "prompt.json").read_text(encoding="utf-8"))
    assert all("\\" not in item["path"] for item in packet["available_skills"])
    assert "data/evidence.json" in manifest["files"]
    assert "support/workflow.py" in manifest["files"]
    assert all("\\" not in key for key in manifest["files"])


def test_record_hashes_raw_crlf_trace_bytes(tmp_path):
    trace = tmp_path / "trace.jsonl"
    line = json.dumps(
        {
            "type": "assistant",
            "message": {
                "model": "claude-sonnet-test-1",
                "content": [
                    {
                        "type": "tool_use",
                        "name": "Read",
                        "input": {"file_path": "skills/property-research/SKILL.md"},
                    }
                ],
            },
        }
    )
    raw_bytes = (line + "\r\n").encode("utf-8")
    trace.write_bytes(raw_bytes)
    report = discovery.record(
        {"case_id": "existing-evidence", "variant": "skill"},
        trace,
        "claude-sonnet-test-1",
        "2.test",
    )
    assert report["trace_sha256"] == hashlib.sha256(raw_bytes).hexdigest()
    assert report["read_paths"] == ["skills/property-research/SKILL.md"]


def test_extract_calls_ignores_synthetic_and_blank_models():
    events = [
        {"type": "assistant", "message": {"model": "<synthetic>", "content": []}},
        {"type": "assistant", "message": {"model": "  ", "content": []}},
        {"type": "assistant", "message": {"model": "<error>", "content": []}},
        {"type": "assistant", "message": {"model": " claude-sonnet-4-5 ", "content": []}},
    ]
    models, calls = discovery.extract_calls(events)
    assert models == {"claude-sonnet-4-5"}
    assert calls == []


def test_main_cli_stage_record_compare_and_error(tmp_path, monkeypatch, capsys):
    out_skill = tmp_path / "skill-trial"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "discovery.py",
            "stage",
            "--case",
            "existing-evidence",
            "--variant",
            "skill",
            "--output",
            str(out_skill),
        ],
    )
    discovery.main()
    staged_skill = json.loads(capsys.readouterr().out)
    assert staged_skill["case_id"] == "existing-evidence"
    assert staged_skill["variant"] == "skill"

    out_baseline = tmp_path / "baseline-trial"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "discovery.py",
            "stage",
            "--case",
            "existing-evidence",
            "--variant",
            "baseline",
            "--output",
            str(out_baseline),
        ],
    )
    discovery.main()
    staged_baseline = json.loads(capsys.readouterr().out)

    skill_manifest = tmp_path / "skill-manifest.json"
    baseline_manifest = tmp_path / "baseline-manifest.json"
    skill_manifest.write_text(json.dumps(staged_skill), encoding="utf-8")
    baseline_manifest.write_text(json.dumps(staged_baseline), encoding="utf-8")

    trace = tmp_path / "trace.jsonl"
    trace.write_text(
        json.dumps({"type": "assistant", "message": {"model": "claude-test-1", "content": []}})
        + "\n",
        encoding="utf-8",
    )
    # A recorded successful trial needs terminal completion evidence.
    with trace.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"type": "result", "subtype": "success", "is_error": False}) + "\n")

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "discovery.py",
            "record",
            "--manifest",
            str(skill_manifest),
            "--trace",
            str(trace),
            "--model",
            "claude-test-1",
            "--cli-version",
            "2.test",
        ],
    )
    discovery.main()
    skill_record = tmp_path / "skill-record.json"
    skill_record.write_text(capsys.readouterr().out, encoding="utf-8")

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "discovery.py",
            "record",
            "--manifest",
            str(baseline_manifest),
            "--trace",
            str(trace),
            "--model",
            "claude-test-1",
            "--cli-version",
            "2.test",
        ],
    )
    discovery.main()
    baseline_record = tmp_path / "baseline-record.json"
    baseline_record.write_text(capsys.readouterr().out, encoding="utf-8")

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "discovery.py",
            "compare",
            "--skill",
            str(skill_record),
            "--baseline",
            str(baseline_record),
        ],
    )
    discovery.main()
    compared = json.loads(capsys.readouterr().out)
    assert compared["comparison_status"] == "comparable"
    assert compared["verdict"] == "not_graded"

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "discovery.py",
            "stage",
            "--case",
            "unknown-case",
            "--variant",
            "skill",
            "--output",
            str(tmp_path / "bad"),
        ],
    )
    with pytest.raises(SystemExit) as exc_info:
        discovery.main()
    assert exc_info.value.code == 2
    assert "Discovery evaluation failed:" in capsys.readouterr().err


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privilege on Windows")
def test_skill_allowlist_discovers_references_and_filters_secrets_and_symlinks(tmp_path):
    skill = tmp_path / "property-research"
    refs = skill / "references"
    (refs / "nested" / "secrets").mkdir(parents=True)
    (refs / "nested" / ".hidden").mkdir(parents=True)
    (skill / "scripts").mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: x\ndescription: y\n---\n", encoding="utf-8")
    (refs / "extra.md").write_text("# Extra\n", encoding="utf-8")
    (refs / "nested" / "guide.json").write_text("{}\n", encoding="utf-8")
    (refs / "notes.txt").write_text("ignored\n", encoding="utf-8")
    (refs / ".dot.md").write_text("ignored\n", encoding="utf-8")
    (refs / "nested" / ".hidden" / "inside.md").write_text("ignored\n", encoding="utf-8")
    (refs / "secrets.md").write_text("ignored\n", encoding="utf-8")
    (refs / "credentials-prod.json").write_text("{}\n", encoding="utf-8")
    (refs / "nested" / "secrets" / "token.md").write_text("ignored\n", encoding="utf-8")
    for helper in ("workflow.py", "map.py", "fields.py", "freshness.py"):
        (skill / "scripts" / helper).write_text("", encoding="utf-8")

    assert discovery.skill_allowlist(skill) == (
        "SKILL.md",
        "references/extra.md",
        "references/nested/guide.json",
        "scripts/workflow.py",
        "scripts/map.py",
        "scripts/fields.py",
        "scripts/freshness.py",
    )

    (refs / "link.md").symlink_to(refs / "extra.md")
    with pytest.raises(ValueError, match="symlinks"):
        discovery.skill_allowlist(skill)


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlinks")
def test_stage_allows_symlinked_parent_but_rejects_skill_and_internal_symlinks(
    tmp_path, monkeypatch
):
    real_parent = tmp_path / "real_parent"
    real_skill = real_parent / "property-research"
    shutil.copytree(discovery.SKILL, real_skill)
    link_parent = tmp_path / "link_parent"
    link_parent.symlink_to(real_parent)
    via_link_skill = link_parent / "property-research"

    # Staging succeeds when SKILL sits beneath a symlinked parent (e.g. macOS /tmp -> /private/tmp).
    monkeypatch.setattr(discovery, "SKILL", via_link_skill)
    staged = tmp_path / "staged-under-symlink-parent"
    manifest = discovery.stage("existing-evidence", "skill", staged)
    assert manifest["case_id"] == "existing-evidence"
    assert {
        p.relative_to(staged / "skills/property-research").as_posix()
        for p in (staged / "skills/property-research").rglob("*")
        if p.is_file()
    } == set(discovery.ALLOWLIST)

    # A symlink at SKILL itself is still rejected.
    linked_skill = tmp_path / "linked_skill"
    linked_skill.symlink_to(real_skill)
    monkeypatch.setattr(discovery, "SKILL", linked_skill)
    out_linked_skill = tmp_path / "out-linked-skill"
    with pytest.raises(ValueError, match="symlinks"):
        discovery.stage("existing-evidence", "skill", out_linked_skill)
    assert not out_linked_skill.exists()

    # Symlinks inside SKILL are still rejected even under a symlinked parent.
    outside_file = tmp_path / "outside.md"
    outside_file.write_text("DO_NOT_READ", encoding="utf-8")
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (outside_dir / "leak.md").write_text("DO_NOT_READ", encoding="utf-8")

    monkeypatch.setattr(discovery, "SKILL", via_link_skill)
    link_ref = real_skill / "references" / "linked.md"
    link_ref.symlink_to(outside_file)
    out_ref = tmp_path / "out-ref"
    with pytest.raises(ValueError, match="symlinks"):
        discovery.stage("existing-evidence", "skill", out_ref)
    assert not out_ref.exists()
    link_ref.unlink()

    link_dir = real_skill / "references" / "linked_dir"
    link_dir.symlink_to(outside_dir)
    out_dir = tmp_path / "out-dir"
    with pytest.raises(ValueError, match="symlinks"):
        discovery.stage("existing-evidence", "skill", out_dir)
    assert not out_dir.exists()
    link_dir.unlink()

    workflow_path = real_skill / "scripts" / "workflow.py"
    workflow_path.unlink()
    workflow_path.symlink_to(outside_file)
    out_script = tmp_path / "out-script"
    with pytest.raises(ValueError, match="symlinks"):
        discovery.stage("existing-evidence", "skill", out_script)
    assert not out_script.exists()


def test_check_no_symlinks_under_rejects_escape_and_absolute_paths(tmp_path):
    with pytest.raises(ValueError, match="relative to root"):
        discovery.check_no_symlinks_under(tmp_path, "../escape")
    with pytest.raises(ValueError, match="relative to root"):
        discovery.check_no_symlinks_under(tmp_path, tmp_path / "abs")
    for bad in ("C:foo", "\\foo", "C:\\foo", "\\\\server\\share\\x"):
        with pytest.raises(ValueError, match="relative to root"):
            discovery.check_no_symlinks_under(tmp_path, bad)


def test_record_preserves_unicode_line_separators(tmp_path):
    event = {"type": "result", "subtype": "success", "result": "a\u2028b\u2029c\u0085d"}
    trace = tmp_path / "trace.jsonl"
    trace.write_bytes((json.dumps(event, ensure_ascii=False) + "\r\n").encode())
    report = discovery.record({}, trace, "claude-sonnet-test-1", "2.test")
    assert report["trace"] == [event]
    assert report["status"] == "completed"


@pytest.mark.parametrize("alias", [" haiku", "sonnet\n", "\u2003opus "])
def test_manual_record_rejects_padded_model_aliases(tmp_path, alias):
    trace = tmp_path / "trace.jsonl"
    trace.write_bytes(b"")
    with pytest.raises(ValueError, match="explicit model"):
        discovery.record({}, trace, alias, "2.test")


def test_metadata_requires_a_delimiter_line(tmp_path):
    path = tmp_path / "SKILL.md"
    header = '---\nname: parcel\ndescription: "Owner --- 地図"\n'
    path.write_text(header + "---\nBody", encoding="utf-8")
    assert discovery.metadata(path)["description"] == "Owner --- 地図"
    path.write_text(header, encoding="utf-8")
    with pytest.raises(ValueError, match="Missing YAML frontmatter"):
        discovery.metadata(path)


@pytest.mark.parametrize("blank", ["", "   ", '""', "'   '"])
def test_metadata_rejects_blank_name_before_description(tmp_path, blank):
    path = tmp_path / "SKILL.md"
    path.write_text(f"---\nname: {blank}\ndescription: Maps\n---\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Missing name metadata"):
        discovery.metadata(path)


@pytest.mark.parametrize("models", ["abc", [" "], [None], ["<synthetic>"], [[]]])
def test_comparison_rejects_malformed_model_evidence(models):
    record = {
        "case_id": "case",
        "requested_model": "requested",
        "cli_version": "1",
        "files": {"data/evidence.json": "abc"},
        "observed_models": models,
        "read_paths": [],
        "tool_calls": [],
    }
    with pytest.raises(ValueError, match="observed_models"):
        discovery.compare({**record, "variant": "skill"}, {**record, "variant": "baseline"})


@pytest.mark.parametrize("digest", ["", "  ", None, False])
def test_comparison_requires_shared_input_hash_values(digest):
    record = {
        "case_id": "case",
        "requested_model": "requested",
        "cli_version": "1",
        "observed_models": ["model"],
        "files": {"data/evidence.json": digest},
        "read_paths": [],
        "tool_calls": [],
    }
    result = discovery.compare({**record, "variant": "skill"}, {**record, "variant": "baseline"})
    assert result["comparison_status"] == "incomplete"


@pytest.mark.parametrize(
    "payload",
    [
        '{"data":' + "[" * 500 + "0" + "]" * 500 + "}",
        '{"data":' + "[" * DEEP_LOADS_DEPTH + "0" + "]" * DEEP_LOADS_DEPTH + "}",
        "[" * 501 + "0" + "]" * 501,
    ],
)
def test_manual_record_reports_excessive_trace_depth(tmp_path, monkeypatch, capsys, payload):
    manifest = tmp_path / "manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    trace = tmp_path / "trace.jsonl"
    trace.write_text(payload, encoding="utf-8")
    args = ["record", "--manifest", str(manifest), "--trace", str(trace)]
    monkeypatch.setattr(
        sys, "argv", ["discovery.py", *args, "--model", "model-1", "--cli-version", "1"]
    )
    with pytest.raises(SystemExit) as exc:
        discovery.main()
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "Discovery evaluation failed" in err
    assert "non-object event" not in err


def test_parse_trace_event_depth_boundary():
    parsed = discovery.parse_trace_event('{"data":' + "[" * 499 + "0" + "]" * 499 + "}")
    assert isinstance(parsed, dict)
    with pytest.raises(RecursionError, match="depth"):
        discovery.parse_trace_event('{"data":' + "[" * 500 + "0" + "]" * 500 + "}")


def test_manual_record_reports_excessive_manifest_depth(tmp_path, monkeypatch, capsys):
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"meta":' + "[" * 500 + "0" + "]" * 500 + "}", encoding="utf-8")
    trace = tmp_path / "trace.jsonl"
    trace.write_text('{"type":"result","subtype":"success"}\n', encoding="utf-8")
    args = ["record", "--manifest", str(manifest), "--trace", str(trace)]
    monkeypatch.setattr(
        sys, "argv", ["discovery.py", *args, "--model", "model-1", "--cli-version", "1"]
    )
    with pytest.raises(SystemExit) as exc:
        discovery.main()
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "Discovery evaluation failed" in err
    assert "depth" in err.lower()


def test_dumps_indented_depth_boundary():
    nested: list[object] = [0]
    for _ in range(598):
        nested = [nested]
    ok = {"data": nested}
    serialized = discovery.dumps_indented(ok)
    assert isinstance(serialized, str)
    assert json.loads(serialized) == ok

    too_deep = {"data": [nested]}
    with pytest.raises(RecursionError, match="depth"):
        discovery.dumps_indented(too_deep)


@pytest.mark.parametrize("query", ["\u2003", None, 1])
def test_stage_rejects_invalid_task_before_writing(tmp_path, monkeypatch, query):
    cases = [{"id": "example", "fixture": "evidence", "query": query}]
    monkeypatch.setattr(discovery, "ROOT", tmp_path)
    (tmp_path / "discovery-cases.json").write_text(json.dumps(cases), encoding="utf-8")
    output = tmp_path / "trial"
    with pytest.raises(ValueError, match="query"):
        discovery.stage("example", "baseline", output)
    assert not output.exists()


def test_record_rejects_duplicate_trace_keys(tmp_path):
    trace = tmp_path / "trace.jsonl"
    trace.write_text('{"type":"result","subtype":"error","subtype":"success"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate"):
        discovery.record({}, trace, "fixture-model", "2.test")


@pytest.mark.parametrize("line", ["[]", "null", "123"])
def test_manual_record_rejects_non_object_event(tmp_path, line):
    trace = tmp_path / "trace.jsonl"
    trace.write_text(line + '\n{"type":"result","subtype":"success"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="non-object event"):
        discovery.record({}, trace, "fixture-model", "2.test")


@pytest.mark.parametrize("value", ["1e999", "-1e999", "NaN", "Infinity"])
def test_record_rejects_nonfinite_trace_numbers(tmp_path, value):
    trace = tmp_path / "trace.jsonl"
    trace.write_text(
        '{"type":"result","subtype":"success","cost":' + value + "}\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="Non-finite"):
        discovery.record({}, trace, "fixture-model", "2.test")
