"""CI workflow guards for the Ubuntu check matrix and Windows non-e2e job."""

import re
from collections import Counter
from pathlib import Path

import pytest
from ruamel.yaml import YAML

ROOT = Path(__file__).resolve().parents[1]


def ci_text() -> str:
    """Return the raw contents of `.github/workflows/ci.yml`."""
    return (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")


def job_section(name: str) -> str:
    """Return the lines nested under the named job key, whatever the indentation."""
    lines = ci_text().splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == f"{name}:"), None)
    assert start is not None, f"ci.yml has no {name} job"
    indent = len(lines[start]) - len(lines[start].lstrip())
    body = []
    for line in lines[start + 1 :]:
        if line.strip() and len(line) - len(line.lstrip()) <= indent:
            break
        body.append(line)
    return "\n".join(body)


def job_steps(job_body: str) -> list[str]:
    """Split a job body's `steps:` block into individual `- ...` step blocks."""
    lines = job_body.splitlines()
    steps_idx = next((i for i, line in enumerate(lines) if line.strip() == "steps:"), None)
    assert steps_idx is not None, "job has no steps block"
    steps_indent = len(lines[steps_idx]) - len(lines[steps_idx].lstrip())
    blocks: list[list[str]] = []
    for line in lines[steps_idx + 1 :]:
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip())
        if indent <= steps_indent:
            break
        if line.lstrip().startswith("- "):
            blocks.append([line])
        elif blocks:
            blocks[-1].append(line)
    return ["\n".join(block) for block in blocks]


@pytest.mark.parametrize("job_name", ["check", "windows"])
def test_jobs_use_sha_pinned_setup_uv_with_cache(job_name):
    body = job_section(job_name)
    assert "pip install uv" not in body
    steps = job_steps(body)
    uv_steps = [step for step in steps if "astral-sh/setup-uv" in step]
    assert len(uv_steps) == 1, f"{job_name} must have one astral-sh/setup-uv step, got {uv_steps}"
    step = uv_steps[0]
    assert re.search(r"uses:\s*astral-sh/setup-uv@[0-9a-f]{40}\s+#\s*v\d+\.\d+\.\d+", step), (
        f"{job_name} setup-uv is not SHA-pinned with version comment: {step}"
    )
    assert re.search(r'^\s*version:\s*"\d+\.\d+\.\d+"\s*$', step, re.M), (
        f"{job_name} setup-uv missing exact X.Y.Z version: {step}"
    )
    assert re.search(r"^\s*enable-cache:\s*true\s*$", step, re.M), (
        f"{job_name} setup-uv missing enable-cache: true: {step}"
    )
    assert re.search(r"^\s*cache-dependency-glob:\s*pyproject\.toml\s*$", step, re.M), (
        f"{job_name} setup-uv missing cache-dependency-glob: pyproject.toml: {step}"
    )


def test_check_job_matrix_python_versions():
    check_body = job_section("check")
    match = re.search(r"^\s*python:\s*\[([^\]]+)\]", check_body, re.M)
    assert match is not None, "check job has no python matrix"
    versions = [item.strip().strip("'\"") for item in match.group(1).split(",")]
    assert versions == ["3.11", "3.12", "3.13", "3.14"]


def run_commands(job_body: str) -> list[tuple[str, str | None]]:
    """Decode quoted and block scalars before pairing each line with its step's guard."""
    return [
        (line.strip(), step.get("if"))
        for step in YAML(typ="safe").load(job_body)["steps"]
        for line in step.get("run", "").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def assert_run_commands(body: str, expected: list[tuple[str, str | None]]) -> None:
    # Include every executable line. Filtering by prefix would hide shell guards
    # around required steps and extra builds after assignments or other commands.
    assert Counter(run_commands(body)) == Counter(expected)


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
    assert run_commands(body) == [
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
    assert run_commands(body) == [("make test", "always()"), ("uv build --wheel", "always()")]


@pytest.mark.parametrize(
    "extra", ["uv --version && uv build --wheel", "UV_NO_PROGRESS=1 uv build --wheel"]
)
def test_unguarded_build_with_shell_prefix_is_rejected(extra):
    body = f"steps:\n  - if: matrix.python == '3.12'\n    run: uv build\n  - run: {extra}\n"
    with pytest.raises(AssertionError):
        assert_run_commands(body, [("uv build", "matrix.python == '3.12'")])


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
        assert_run_commands(body, [(command, None)])


def test_check_job_runs_full_matrix_and_limits_builds_to_python_312():
    body = job_section("check")
    assert re.search(r"^ +runs-on: ubuntu-latest$", body, re.M)
    assert re.search(r"^ +python-version: \$\{\{ matrix\.python \}\}$", body, re.M)
    assert_run_commands(
        body,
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
    body = job_section("windows")
    assert re.search(r"^ +runs-on: windows-latest$", body, re.M)
    assert re.search(r"""^ +python-version: ['"]3\.12['"]$""", body, re.M)
    assert_run_commands(body, [("uv sync --group dev", None), ('uv run pytest -m "not e2e"', None)])
