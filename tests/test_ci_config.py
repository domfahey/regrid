"""CI workflow guards for the Ubuntu check matrix and Windows non-e2e job."""

import re
from collections import Counter
from pathlib import Path

import pytest
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap
from ruamel.yaml.scalarstring import DoubleQuotedScalarString

ROOT = Path(__file__).resolve().parents[1]
Command = tuple[str, str | bool | None]


def ci_text() -> str:
    """Return the raw contents of `.github/workflows/ci.yml`."""
    return (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")


def load_yaml(text: str) -> CommentedMap:
    """Keep source positions for action version comments and quoted version pins."""
    yaml = YAML(typ="rt")
    yaml.preserve_quotes = True
    return yaml.load(text)


def job_section(workflow: str, name: str) -> CommentedMap:
    # A YAML comment can be less indented than the job or step it interrupts.
    return load_yaml(workflow)["jobs"][name]


def action_step(job: CommentedMap, action: str) -> CommentedMap:
    matches = [step for step in job["steps"] if step.get("uses", "").startswith(f"{action}@")]
    assert len(matches) == 1, f"Expected one {action} step, got {matches}"
    return matches[0]


@pytest.mark.parametrize("job_name", ["check", "windows"])
def test_jobs_use_sha_pinned_setup_uv_with_cache(job_name):
    workflow = ci_text()
    job = job_section(workflow, job_name)
    # Include default shells as well as run steps, without matching YAML comments.
    assert "pip install uv" not in str(job)
    step = action_step(job, "astral-sh/setup-uv")
    line, column = step.lc.value("uses")
    pin = workflow.splitlines()[line][column:]
    assert re.match(r"astral-sh/setup-uv@[0-9a-f]{40}\s+#\s*v\d+\.\d+\.\d+\b", pin)
    options = step["with"]
    assert isinstance(options["version"], DoubleQuotedScalarString)
    assert re.fullmatch(r"\d+\.\d+\.\d+", options["version"])
    assert options["enable-cache"] is True
    assert options["cache-dependency-glob"] == "pyproject.toml"


def test_check_job_matrix_python_versions():
    versions = job_section(ci_text(), "check")["strategy"]["matrix"]["python"]
    assert versions == ["3.11", "3.12", "3.13", "3.14"]


def run_commands(job: CommentedMap) -> list[Command]:
    """Pair each executable line with the guard on its own step."""
    return [
        (line.strip(), step.get("if"))
        for step in job["steps"]
        for line in step.get("run", "").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def assert_run_commands(job: CommentedMap, expected: list[Command]) -> None:
    # Include every executable line. Filtering by prefix would hide shell guards
    # around required steps and extra builds after assignments or other commands.
    assert Counter(run_commands(job)) == Counter(expected)


@pytest.mark.parametrize(
    "extra",
    [
        "uv build --wheel",
        "'uv build --wheel'",
        '"uv build --wheel"',
        "|\n      uv build --wheel",
        ">-\n      uv build\n      --wheel",
    ],
)
def test_extra_build_remains_unguarded_across_yaml_styles(extra):
    body = f"steps:\n  - if: matrix.python == '3.12'\n    run: uv build\n  - run: {extra}\n"
    assert run_commands(load_yaml(body)) == [
        ("uv build", "matrix.python == '3.12'"),
        ("uv build --wheel", None),
    ]


def test_multiline_run_keeps_each_command_with_its_guard():
    body = """steps:
  - run: |
      make test

      # uv build --sdist
      uv build --wheel
    if: always()
"""
    assert run_commands(load_yaml(body)) == [
        ("make test", "always()"),
        ("uv build --wheel", "always()"),
    ]


@pytest.mark.parametrize(
    "extra", ["uv --version && uv build --wheel", "UV_NO_PROGRESS=1 uv build --wheel"]
)
def test_unguarded_build_with_shell_prefix_is_rejected(extra):
    body = f"steps:\n  - if: matrix.python == '3.12'\n    run: uv build\n  - run: {extra}\n"
    with pytest.raises(AssertionError):
        assert_run_commands(load_yaml(body), [("uv build", "matrix.python == '3.12'")])


@pytest.mark.parametrize(
    ("command", "condition", "end"),
    [
        ("make e2e", "if [[ \"${{ matrix.python }}\" == '3.12' ]]; then", "fi"),
        ('uv run pytest -m "not e2e"', "if ($env:RUN_FULL_SUITE -eq 'true') {", "}"),
    ],
    ids=["bash", "powershell"],
)
def test_shell_condition_cannot_satisfy_unconditional_step(command, condition, end):
    body = f"steps:\n  - run: |\n      {condition}\n        {command}\n      {end}\n"
    with pytest.raises(AssertionError):
        assert_run_commands(load_yaml(body), [(command, None)])


def test_check_job_runs_full_matrix_and_limits_builds_to_python_312():
    job = job_section(ci_text(), "check")
    assert job["runs-on"] == "ubuntu-latest"
    assert (
        action_step(job, "actions/setup-python")["with"]["python-version"] == "${{ matrix.python }}"
    )
    assert_run_commands(
        job,
        [
            ("make install", None),
            ("make check", "matrix.python == '3.12'"),
            ("make test", "matrix.python != '3.12'"),
            ("make e2e", None),
            (".venv/bin/python scripts/build_claude_plugins.py", "matrix.python == '3.12'"),
            ("uv build", "matrix.python == '3.12'"),
        ],
    )


def test_windows_job_runs_full_non_e2e_suite_on_python_312():
    job = job_section(ci_text(), "windows")
    assert job["runs-on"] == "windows-latest"
    assert action_step(job, "actions/setup-python")["with"]["python-version"] == "3.12"
    assert_run_commands(job, [("uv sync --group dev", None), ('uv run pytest -m "not e2e"', None)])


def test_job_section_keeps_unguarded_build_after_job_level_comment():
    workflow = """jobs:
  check:
    steps:
      - run: uv build
        if: matrix.python == '3.12'
  # Additional builds
      - run: uv build --wheel
"""
    assert run_commands(job_section(workflow, "check")) == [
        ("uv build", "matrix.python == '3.12'"),
        ("uv build --wheel", None),
    ]


def test_job_section_keeps_windows_step_guard_after_unindented_comment():
    workflow = """jobs:
  windows:
    steps:
      - run: uv run pytest -m "not e2e"
# Temporarily disable Windows tests
        if: false
"""
    assert run_commands(job_section(workflow, "windows")) == [('uv run pytest -m "not e2e"', False)]
