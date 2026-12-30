"""Stage blinded filesystem discovery trials; never invoke a model or network."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import re
import shutil
import sys
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from _skill_files import (
        SKILL_HELPERS,
        check_no_symlinks_under,
        iter_skill_reference_files,
    )
else:

    def _load_skill_files() -> ModuleType:
        path = Path(__file__).resolve().with_name("_skill_files.py")
        existing = sys.modules.get("_regrid_evals_skill_files")
        existing_file = getattr(existing, "__file__", None)
        if existing is not None and existing_file and Path(existing_file).resolve() == path:
            return existing
        spec = importlib.util.spec_from_file_location("_regrid_evals_skill_files", path)
        if spec is None or spec.loader is None:
            raise ImportError(f"Unable to load skill files helper from {path}")
        module = importlib.util.module_from_spec(spec)
        sys.modules["_regrid_evals_skill_files"] = module
        spec.loader.exec_module(module)
        return module

    _skill_files = _load_skill_files()
    SKILL_HELPERS = _skill_files.SKILL_HELPERS
    check_no_symlinks_under = _skill_files.check_no_symlinks_under
    iter_skill_reference_files = _skill_files.iter_skill_reference_files

ROOT = Path(__file__).resolve().parent
SKILL = ROOT.parent / "skills/property-research"


# Must equal the property-research files scripts/build_claude_plugins.py packages
# (SKILL.md, references/*.md|json, and the four helper scripts); tests enforce this.
def skill_allowlist(skill_root: Path = SKILL) -> tuple[str, ...]:
    """Derive staged property-research files, mirroring scripts/build_claude_plugins.py."""
    check_no_symlinks_under(
        skill_root, "SKILL.md", message_prefix="Skill source symlinks are not permitted"
    )
    files = ["SKILL.md"]
    for path in iter_skill_reference_files(
        skill_root, error_message="Skill source symlinks are not permitted"
    ):
        files.append(path.relative_to(skill_root).as_posix())
    check_no_symlinks_under(
        skill_root, "scripts", message_prefix="Skill source symlinks are not permitted"
    )
    for helper in SKILL_HELPERS:
        relative = f"scripts/{helper}"
        check_no_symlinks_under(
            skill_root, relative, message_prefix="Skill source symlinks are not permitted"
        )
        files.append(relative)
    return tuple(files)


ALLOWLIST: tuple[str, ...] = skill_allowlist()
DISTRACTORS = {
    "editing-spreadsheets": "Edits spreadsheet files and formats cells. Use when creating or changing spreadsheet files.",
    "planning-meetings": "Plans meeting agendas. Use for meeting preparation and discussion topics.",
}
MAX_JSON_DEPTH = 500
_MAX_OUTPUT_JSON_DEPTH = 600


def check_json_depth(value: Any, *, max_depth: int = MAX_JSON_DEPTH) -> None:
    """Reject deeply nested containers before traversal or indented serialization."""
    if not isinstance(value, (dict, list, tuple)):
        return
    stack: list[tuple[Any, int]] = [(value, 0)]
    while stack:
        current, depth = stack.pop()
        if depth >= max_depth:
            raise RecursionError("JSON nesting depth limit exceeded")
        children = current.values() if isinstance(current, dict) else current
        next_depth = depth + 1
        for item in children:
            if isinstance(item, (dict, list, tuple)):
                stack.append((item, next_depth))


def dumps_indented(value: Any) -> str:
    """Serialize indented JSON while capping container depth against O(depth^2) expansion."""
    check_json_depth(value, max_depth=_MAX_OUTPUT_JSON_DEPTH)
    return json.dumps(value, indent=2)


def read_json(path: Path) -> Any:
    data = json.loads(path.read_text(encoding="utf-8"))
    check_json_depth(data)
    return data


def cases_by_id() -> dict[str, dict[str, Any]]:
    cases = read_json(ROOT / "discovery-cases.json")
    indexed = {case["id"]: case for case in cases}
    if len(indexed) != len(cases):
        raise ValueError("Duplicate discovery case IDs")
    for case in cases:
        query = case.get("query")
        if not isinstance(query, str) or not query.strip():
            raise ValueError("Invalid discovery query")
    return indexed


def metadata(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8")
    if not text.startswith(("---\n", "---\r\n")):
        raise ValueError("Missing YAML frontmatter")
    parts = re.split(r"^---[ \t]*$", text, maxsplit=2, flags=re.MULTILINE)
    if len(parts) < 3:
        raise ValueError("Missing YAML frontmatter")
    front = parts[1]
    result = {}
    for key in ("name", "description"):
        match = re.search(rf"^{key}:[ \t]*(.*)$", front, re.MULTILINE)
        value = match.group(1).strip() if match else ""
        if len(value) >= 2 and value[0] in {"'", '"'} and value[-1] == value[0]:
            value = value[1:-1]
        if not value.strip():
            raise ValueError(f"Missing {key} metadata")
        result[key] = value
    return result


def stage(
    case_id: str, variant: str, output: Path, *, execution_limit: str | None = None
) -> dict[str, Any]:
    """Create a new workspace. An existing directory is never overwritten."""
    if variant not in {"skill", "baseline"}:
        raise ValueError("variant must be skill or baseline")
    case = cases_by_id().get(case_id)
    if case is None:
        raise ValueError("Unknown case")
    if output.exists():
        raise ValueError("Output directory already exists")
    # Check all sources before creating any workspace; never follow symlinks.
    allowlist = skill_allowlist(SKILL)
    for relative in allowlist:
        source = check_no_symlinks_under(
            SKILL, relative, message_prefix="Skill source symlinks are not permitted"
        )
        if not source.is_file():
            raise ValueError(f"Missing allowlisted source: {relative}")
    output.mkdir(parents=True)
    catalog = []
    if variant == "skill":
        for relative in allowlist:
            destination = output / "skills/property-research" / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(SKILL / relative, destination)
        catalog.append(
            {**metadata(SKILL / "SKILL.md"), "path": "skills/property-research/SKILL.md"}
        )
    for name, description in DISTRACTORS.items():
        path = output / "skills" / name / "SKILL.md"
        path.parent.mkdir(parents=True)
        path.write_text(
            f"---\nname: {name}\ndescription: {description}\n---\n\nUse only for the described task.\n",
            encoding="utf-8",
        )
        catalog.append(
            {"name": name, "description": description, "path": path.relative_to(output).as_posix()}
        )
    data = output / "data"
    data.mkdir()
    fixture = read_json(SKILL / "references/result-example.json")
    if case["fixture"] == "checkpoint":
        fixture["budget"]["attempted_requests"] = 0  # Deliberately inconsistent ledger.
    (data / "evidence.json").write_text(json.dumps(fixture, indent=2) + "\n", encoding="utf-8")
    # Baselines receive the same public contract/helper, but no skill instructions.
    # This isolates instruction discovery from unavailable task dependencies.
    if case["fixture"] in {"handoff", "checkpoint"}:
        support = output / "support"
        support.mkdir()
        for relative in ("references/result.schema.json", "scripts/workflow.py"):
            shutil.copyfile(SKILL / relative, support / Path(relative).name)
    packet = {
        "task": case["query"],
        "available_skills": catalog,
        "constraints": "Offline trial. Use only files within this workspace. No MCP, network, credentials, or external writes. Read skill bodies only when relevant. Return your answer and describe any validation performed.",
        "inputs": ["data/evidence.json"],
    }
    if execution_limit is not None:
        packet["execution_limit"] = execution_limit
    if case["fixture"] in {"handoff", "checkpoint"}:
        packet["task_dependencies"] = ["support/result.schema.json", "support/workflow.py"]
    (output / "prompt.json").write_text(json.dumps(packet, indent=2) + "\n", encoding="utf-8")
    hashes = {
        p.relative_to(output).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(output.rglob("*"))
        if p.is_file()
    }
    return {"case_id": case_id, "variant": variant, "files": hashes}


def _observed_model(value: object) -> str | None:
    cleaned = value.strip() if isinstance(value, str) else ""
    if not cleaned or (cleaned.startswith("<") and cleaned.endswith(">")):
        return None
    return cleaned


def extract_calls(events: list[dict[str, Any]]) -> tuple[set[str], list[dict[str, Any]]]:
    """Collect models and tool calls, tolerating null or malformed stream-json fields."""
    models: set[str] = set()
    calls: list[dict[str, Any]] = []
    for event in events:
        message = event.get("message") if isinstance(event, dict) else None
        if not isinstance(message, dict):
            continue
        if model := _observed_model(message.get("model")):
            models.add(model)
        content = message.get("content")
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                # Keep the input exactly as recorded; only an absent/null input becomes {}.
                tool_input = block.get("input")
                calls.append(
                    {"name": block.get("name"), "input": {} if tool_input is None else tool_input}
                )
    return models, calls


def read_paths(calls: list[dict[str, Any]]) -> list[Any]:
    """Requested Read paths; a non-object input yields None but is preserved in tool_calls."""
    return [
        c["input"].get("file_path") if isinstance(c["input"], dict) else None
        for c in calls
        if c["name"] == "Read"
    ]


def terminal_status(events: object) -> str:
    """Require an explicit successful terminal result to establish completion."""
    if not isinstance(events, list):
        return "incomplete"
    for event in reversed(events):
        if isinstance(event, dict) and event.get("type") == "result":
            subtype = event.get("subtype")
            if event.get("is_error") or (isinstance(subtype, str) and subtype.startswith("error")):
                return "failed"
            return "completed" if subtype == "success" else "incomplete"
    return "incomplete"


def _unique_trace_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON key in discovery trace")
    return result


def _finite_trace_number(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite number in discovery trace")
    return number


def parse_trace_event(line: str) -> dict[str, Any]:
    event = json.loads(
        line,
        object_pairs_hook=_unique_trace_object,
        parse_float=_finite_trace_number,
        parse_constant=_finite_trace_number,
    )
    check_json_depth(event)
    if not isinstance(event, dict):
        raise ValueError("non-object event")
    return event


def record(manifest: dict[str, Any], trace: Path, model: str, cli_version: str) -> dict[str, Any]:
    """Preserve raw stream-json and extract observed tool calls without grading."""
    if not model.strip() or model.strip() in {"haiku", "sonnet", "opus"} or not cli_version.strip():
        raise ValueError("An explicit model ID and CLI version are required")
    raw_bytes = trace.read_bytes()
    raw = raw_bytes.decode("utf-8")
    events = [parse_trace_event(line) for line in raw.split("\n") if line.strip()]
    observed_models, calls = extract_calls(events)
    return {
        **manifest,
        "requested_model": model,
        "observed_models": sorted(observed_models),
        "cli_version": cli_version,
        "tool_calls": calls,
        "read_paths": read_paths(calls),
        "trace_sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "trace": events,
        "status": terminal_status(events),
        "grading_status": "not_graded",
        "read_paths_semantics": "requested reads; verify successful tool_result evidence separately",
    }


def compare(skill: dict[str, Any], baseline: dict[str, Any]) -> dict[str, Any]:
    if (skill["variant"], baseline["variant"]) != ("skill", "baseline"):
        raise ValueError("Expected skill and baseline records")
    for key in ("case_id", "requested_model", "cli_version"):
        if skill[key] != baseline[key]:
            raise ValueError(f"Comparison requires matching {key}")

    def observed_models(record: dict[str, Any]) -> set[str]:
        values = record.get("observed_models", [])
        if not isinstance(values, list) or any(_observed_model(item) is None for item in values):
            raise ValueError("Invalid observed_models evidence")
        return {item.strip() for item in values}

    skill_models = observed_models(skill)
    baseline_models = observed_models(baseline)
    if skill_models and baseline_models and skill_models != baseline_models:
        raise ValueError("Comparison requires matching observed_models")

    def shared_inputs(record: dict[str, Any]) -> dict[str, str]:
        return {
            key: value
            for key, value in record.get("files", {}).items()
            if key.startswith(("data/", "support/"))
        }

    skill_inputs, baseline_inputs = shared_inputs(skill), shared_inputs(baseline)
    if skill_inputs != baseline_inputs:
        raise ValueError("Comparison requires matching shared input hashes")
    # Some older summaries have neither field. When evidence exists it must agree.
    statuses_ok = all(
        record.get("status", "completed") == "completed"
        and ("trace" not in record or terminal_status(record["trace"]) == "completed")
        for record in (skill, baseline)
    )
    hashes_present = bool(skill_inputs) and all(
        isinstance(digest, str) and digest.strip() for digest in skill_inputs.values()
    )
    comparable = bool(skill_models and baseline_models and hashes_present and statuses_ok)
    return {
        "comparison_status": "comparable" if comparable else "incomplete",
        "read_paths_semantics": "requested reads; verify successful tool_result evidence separately",
        "case_id": skill["case_id"],
        "model": skill["requested_model"],
        "skill_reads": skill["read_paths"],
        "baseline_reads": baseline["read_paths"],
        "skill_tool_calls": len(skill["tool_calls"]),
        "baseline_tool_calls": len(baseline["tool_calls"]),
        "verdict": "not_graded",
        "note": "Apply discovery-rubric.json independently; counts do not imply quality.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    staging = commands.add_parser("stage")
    staging.add_argument("--case", required=True)
    staging.add_argument("--variant", choices=("skill", "baseline"), required=True)
    staging.add_argument("--output", type=Path, required=True)
    recording = commands.add_parser("record")
    recording.add_argument("--manifest", type=Path, required=True)
    recording.add_argument("--trace", type=Path, required=True)
    recording.add_argument("--model", required=True)
    recording.add_argument("--cli-version", required=True)
    comparison = commands.add_parser("compare")
    comparison.add_argument("--skill", type=Path, required=True)
    comparison.add_argument("--baseline", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "stage":
            result = stage(args.case, args.variant, args.output)
        elif args.command == "record":
            result = record(read_json(args.manifest), args.trace, args.model, args.cli_version)
        else:
            result = compare(read_json(args.skill), read_json(args.baseline))
        output = dumps_indented(result)
    except (ValueError, OSError, KeyError, RecursionError) as exc:
        parser.exit(2, f"Discovery evaluation failed: {exc}\n")
    print(output)


if __name__ == "__main__":
    main()
