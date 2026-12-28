"""CI workflow guards for the Ubuntu check matrix, browser-qa job, and Windows non-e2e job."""

import re
from pathlib import Path

import pytest
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap
from ruamel.yaml.scalarstring import DoubleQuotedScalarString

ROOT = Path(__file__).resolve().parents[1]


class _EmptyGuard:
    """Distinguish an explicit empty or null `if:` from an omitted step guard."""

    def __repr__(self) -> str:
        return "<empty if>"


EMPTY_GUARD = _EmptyGuard()
Command = tuple[str, str | bool | _EmptyGuard | None]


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
    step = matches[0]
    assert "if" not in step, f"{action} step must not be conditional: {step}"
    assert step.get("continue-on-error", False) is False, (
        f"{action} step must not ignore errors: {step}"
    )
    return step


@pytest.mark.parametrize("job_name", ["check", "browser-qa", "windows"])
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


@pytest.mark.parametrize("job_name", ["check", "browser-qa", "windows"])
def test_jobs_pin_checkout_and_setup_python_and_set_timeout(job_name):
    workflow = ci_text()
    job = job_section(workflow, job_name)
    timeout = job.get("timeout-minutes")
    assert isinstance(timeout, int) and not isinstance(timeout, bool) and timeout > 0
    for action in ("actions/checkout", "actions/setup-python"):
        step = action_step(job, action)
        line, column = step.lc.value("uses")
        pin = workflow.splitlines()[line][column:]
        assert re.match(rf"{re.escape(action)}@[0-9a-f]{{40}}\s+#\s*v\d+\.\d+\.\d+\b", pin)


def test_check_job_matrix_python_versions():
    versions = job_section(ci_text(), "check")["strategy"]["matrix"]["python"]
    assert (
        versions
        == """${{ github.event_name == 'workflow_dispatch' && fromJSON('["3.11", "3.12", "3.13", "3.14"]') || fromJSON('["3.12"]') }}"""
    )


def test_ci_triggers_only_main_pushes_prs_and_manual_runs():
    events = load_yaml(ci_text())["on"]
    assert events["push"]["branches"] == ["main"]
    assert set(events["push"]) == {"branches"}
    assert events["pull_request"] is None
    assert events["workflow_dispatch"] is None
    assert set(events) == {"push", "pull_request", "workflow_dispatch"}


def step_guard(step: CommentedMap) -> str | bool | _EmptyGuard | None:
    """Return a step's `if` value, distinguishing explicit empty/null `if:` from absent."""
    if "if" not in step:
        return None
    guard = step["if"]
    return EMPTY_GUARD if guard is None else guard


def run_commands(job: CommentedMap) -> list[Command]:
    """Pair each executable line with the guard on its own step."""
    return [
        (line.strip(), step_guard(step))
        for step in job["steps"]
        for line in step.get("run", "").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def assert_run_commands(
    job: CommentedMap, expected: list[Command], *, job_guard: str | None = None
) -> None:
    """Require the intended job guard and fail-fast commands in order."""
    if job_guard is None:
        assert "if" not in job, f"Job must not be conditional: {job.get('if')!r}"
    else:
        assert job.get("if") == job_guard
    assert job.get("continue-on-error", False) is False, (
        f"Job must not ignore errors: {job.get('continue-on-error')!r}"
    )
    for step in job["steps"]:
        assert step.get("continue-on-error", False) is False, f"Step must not ignore errors: {step}"
    # Include every executable line in order. Filtering by prefix would hide shell
    # guards around required steps and extra builds after assignments or other commands.
    assert run_commands(job) == expected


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
            (
                ".venv/bin/python scripts/verify_dist.py --smoke-install --verify-plugins",
                "matrix.python == '3.12'",
            ),
        ],
    )


def test_browser_qa_job_runs_offline_playwright_on_ubuntu_python_312():
    job = job_section(ci_text(), "browser-qa")
    assert job["runs-on"] == "ubuntu-latest"
    timeout = job.get("timeout-minutes")
    assert isinstance(timeout, int) and not isinstance(timeout, bool) and timeout > 0
    assert action_step(job, "actions/setup-python")["with"]["python-version"] == "3.12"
    expected_commands: list[Command] = [
        ("uv sync --group dev --group browser", None),
        (".venv/bin/playwright install --with-deps chromium", None),
        ("make browser-qa", None),
    ]
    assert_run_commands(job, expected_commands)
    assert all("--live-cdn" not in cmd for cmd, _guard in run_commands(job))


@pytest.mark.parametrize("job_name", ["check", "windows"])
def test_non_browser_jobs_do_not_install_or_run_browser_qa(job_name):
    job = job_section(ci_text(), job_name)
    commands = [cmd for cmd, _guard in run_commands(job)]
    for forbidden in ("--group browser", "playwright", "browser-qa"):
        assert all(forbidden not in cmd for cmd in commands), (
            f"Unexpected {forbidden!r} in {job_name} job: {commands}"
        )


def test_windows_job_runs_full_non_e2e_suite_on_python_312():
    job = job_section(ci_text(), "windows")
    assert job["runs-on"] == "windows-latest"
    assert action_step(job, "actions/setup-python")["with"]["python-version"] == "3.12"
    assert_run_commands(
        job,
        [("uv sync --group dev", None), ('uv run pytest -m "not e2e"', None)],
        job_guard="github.event_name == 'workflow_dispatch'",
    )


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


@pytest.mark.parametrize("guard", ["if: # temporarily removed", "if: null"])
def test_empty_step_guard_cannot_satisfy_unconditional_step(guard):
    body = f'steps:\n  - run: uv run pytest -m "not e2e"\n    {guard}\n'
    job = load_yaml(body)
    assert run_commands(job) == [('uv run pytest -m "not e2e"', EMPTY_GUARD)]
    with pytest.raises(AssertionError):
        assert_run_commands(job, [('uv run pytest -m "not e2e"', None)])


@pytest.mark.parametrize(
    "workflow",
    [
        pytest.param(
            """jobs:
  windows:
    if: false
    steps:
      - run: uv sync --group dev
      - run: uv run pytest -m "not e2e"
""",
            id="job-if-false",
        ),
        pytest.param(
            """jobs:
  windows:
    if:
    steps:
      - run: uv sync --group dev
      - run: uv run pytest -m "not e2e"
""",
            id="job-empty-if",
        ),
        pytest.param(
            """jobs:
  windows:
    continue-on-error: true
    steps:
      - run: uv sync --group dev
      - run: uv run pytest -m "not e2e"
""",
            id="job-continue-on-error",
        ),
        pytest.param(
            """jobs:
  windows:
    steps:
      - run: uv sync --group dev
      - run: uv run pytest -m "not e2e"
        continue-on-error: true
""",
            id="step-continue-on-error-bool",
        ),
        pytest.param(
            """jobs:
  windows:
    steps:
      - run: uv sync --group dev
      - run: uv run pytest -m "not e2e"
        continue-on-error: ${{ true }}
""",
            id="step-continue-on-error-expr",
        ),
        pytest.param(
            """jobs:
  windows:
    steps:
      - run: uv run pytest -m "not e2e"
      - run: uv sync --group dev
""",
            id="reordered-steps",
        ),
    ],
)
def test_assert_run_commands_rejects_disabled_soft_failing_or_reordered_jobs(workflow):
    with pytest.raises(AssertionError):
        assert_run_commands(
            job_section(workflow, "windows"),
            [("uv sync --group dev", None), ('uv run pytest -m "not e2e"', None)],
        )


@pytest.mark.parametrize("option", ["if: false", "if:", "continue-on-error: true"])
def test_action_step_rejects_conditional_or_soft_failing_setup_action(option):
    body = f"""steps:
  - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0
    {option}
    with:
      python-version: '3.12'
"""
    with pytest.raises(AssertionError):
        action_step(load_yaml(body), "actions/setup-python")
