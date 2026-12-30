"""No real models or credentials are accessed by these runner tests."""

import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from json_depth import DEEP_LOADS_DEPTH

ROOT = Path(__file__).resolve().parents[1] / "plugins/regrid-research/evals"
for name in ("discovery", "run_discovery_claude"):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
runner = sys.modules["run_discovery_claude"]
EXPECTED_TRIALS = {
    (model, case["id"], variant)
    for case in json.loads((ROOT / "discovery-cases.json").read_bytes())
    for model in ("haiku", "sonnet", "opus")
    for variant in ("skill", "baseline")
}
EXPECTED_RUNS = len(EXPECTED_TRIALS)


def success_trace(model="claude-test-20261028"):
    return "\n".join(
        json.dumps(item)
        for item in [
            {
                "type": "assistant",
                "message": {
                    "model": model,
                    "content": [
                        {
                            "type": "tool_use",
                            "name": "Read",
                            "input": {"file_path": "data/evidence.json"},
                        }
                    ],
                },
            },
            {"type": "result", "subtype": "success", "is_error": False},
        ]
    )


def test_suite_uses_restricted_argv_and_records_models(tmp_path, monkeypatch):
    calls = []

    def fake_run(command, **kwargs):
        calls.append(command.copy())
        assert kwargs["encoding"] == "utf-8"
        assert kwargs["errors"] == "replace"
        assert "REGRID_TOKEN" not in kwargs["env"]
        if command[-1] == "--version":
            return SimpleNamespace(stdout="2.test", returncode=0)
        assert kwargs["input"] == (kwargs["cwd"] / "prompt.json").read_text(encoding="utf-8")
        assert "execution is unavailable" in kwargs["input"]
        assert "--safe-mode" in command and "--restricted" in command
        assert "--strict-mcp-config" in command and "--no-session-persistence" in command
        assert command[command.index("--tools") + 1] == "Read,Glob,Grep"
        assert command[command.index("--allowedTools") + 1] == "Read,Glob,Grep"
        assert command[command.index("--mcp-config") + 1] == '{"mcpServers":{}}'
        assert command[command.index("--permission-prompts") + 1] == "none"
        assert kwargs["timeout"] == 90
        model = command[command.index("--model") + 1]
        return SimpleNamespace(stdout=success_trace(f"claude-{model}-5-5"), stderr="", returncode=0)

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    monkeypatch.setenv("REGRID_TOKEN", "test-secret-not-forwarded")
    report = runner.run_suite(tmp_path / "results")
    assert calls[0] == ["claude", "--version"]
    assert len(report["runs"]) == EXPECTED_RUNS
    assert {
        (r["requested_model"], r["case_id"], r["variant"]) for r in report["runs"]
    } == EXPECTED_TRIALS
    for item, command in zip(report["runs"], calls[1:], strict=True):
        assert item["argv"] == command
        assert item["resolved_model_ids"] == [f"claude-{item['requested_model']}-5-5"]
        assert item["status"] == "completed"
        assert item["grading_status"] == "not_graded"


def test_auth_failure_stops_remaining_runs(tmp_path, monkeypatch):
    calls = []

    def fake_run(command, **kwargs):
        calls.append(command)
        if command[-1] == "--version":
            return SimpleNamespace(stdout="2.test", returncode=0)
        return SimpleNamespace(
            stdout="", stderr="OAuth session expired; failed to refresh", returncode=1
        )

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    report = runner.run_suite(tmp_path / "results")
    assert report["runs"][0]["status"] == "blocked"
    assert report["runs"][0]["resolved_model_ids"] == []
    assert report["runs"][0]["auth_blocked"] is True
    assert len(report["runs"]) == EXPECTED_RUNS
    assert all(item["status"] == "not_run" for item in report["runs"][1:])
    assert len(calls) == 2  # --version plus the single blocked trial; nothing after it runs
    assert json.loads((tmp_path / "results/summary.json").read_bytes()) == report


def auth_phrase_trace():
    phrases = "You are not logged in. authentication_error: please run /login"
    return "\n".join(
        json.dumps(item)
        for item in [
            {
                "type": "assistant",
                "message": {
                    "model": "claude-test-20261028",
                    "content": [{"type": "text", "text": phrases}],
                },
            },
            {
                "type": "user",
                "message": {
                    "content": [
                        {"type": "tool_result", "content": "OAuth token has expired " + phrases}
                    ]
                },
            },
            {"type": "result", "subtype": "success", "is_error": False, "result": phrases},
        ]
    )


def test_successful_trial_mentioning_auth_phrases_stays_completed(tmp_path, monkeypatch):
    def fake_run(command, **kwargs):
        return SimpleNamespace(stdout=auth_phrase_trace(), stderr="", returncode=0)

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    report = runner.run_trial(
        "claude", "haiku", "checkpoint-correction", "skill", tmp_path, "2.test", 1, 0.25
    )
    assert report["status"] == "completed"
    assert report["auth_blocked"] is False


def test_suite_continues_after_successful_trial_mentioning_auth_phrases(tmp_path, monkeypatch):
    def fake_run(command, **kwargs):
        if command[-1] == "--version":
            return SimpleNamespace(stdout="2.test", returncode=0)
        return SimpleNamespace(stdout=auth_phrase_trace(), stderr="", returncode=0)

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    report = runner.run_suite(tmp_path / "results")
    assert len(report["runs"]) == EXPECTED_RUNS
    assert all(item["status"] == "completed" for item in report["runs"])


def test_error_result_event_auth_failure_is_blocked(tmp_path, monkeypatch):
    trace = "\n".join(
        json.dumps(item)
        for item in [
            {"type": "assistant", "message": {"model": "claude-test-20261028", "content": []}},
            {
                "type": "result",
                "subtype": "error_during_execution",
                "is_error": True,
                "result": "Not logged in - Please run /login",
            },
        ]
    )

    def fake_run(command, **kwargs):
        return SimpleNamespace(stdout=trace, stderr="", returncode=1)

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    report = runner.run_trial(
        "claude", "haiku", "checkpoint-correction", "skill", tmp_path, "2.test", 1, 0.25
    )
    assert report["status"] == "blocked"
    assert report["auth_blocked"] is True


def test_timeout_is_not_success(tmp_path, monkeypatch):
    def fake_run(command, **kwargs):
        raise subprocess.TimeoutExpired(command, 1, output=b'{"type":"system"}\n')

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    report = runner.run_trial(
        "claude", "haiku", "checkpoint-correction", "skill", tmp_path, "2.test", 1, 0.25
    )
    assert report["status"] == "timed_out"
    assert report["helper_execution"] == "unavailable_read_only"


@pytest.mark.parametrize(
    ("timeout", "budget", "message"),
    [
        (0, 1, "timeout must be between 1 and 600 seconds"),
        (601, 1, "timeout must be between 1 and 600 seconds"),
        (1, 0, "per-trial budget must be greater than zero"),
        (1, float("nan"), "per-trial budget must be greater than zero"),
    ],
)
def test_invalid_limits(tmp_path, monkeypatch, timeout, budget, message):
    def forbidden(*args, **kwargs):
        pytest.fail("invalid limits must be rejected before any CLI process starts")

    monkeypatch.setattr(runner.subprocess, "run", forbidden)
    with pytest.raises(ValueError, match=message):
        runner.run_suite(tmp_path / "results", timeout=timeout, budget=budget)
    assert not (tmp_path / "results").exists()


def test_observed_logged_out_cli_trace_is_blocked(tmp_path, monkeypatch):
    # Shape recorded from Claude CLI 2.1.327 with no login: exit 1, empty stderr, a synthetic
    # assistant message, and an error result that still reports subtype "success".
    trace = "\n".join(
        json.dumps(item)
        for item in [
            {"type": "system", "subtype": "init", "model": "claude-haiku-5-5"},
            {
                "type": "assistant",
                "error": "authentication_failed",
                "message": {
                    "model": "<synthetic>",
                    "content": [{"type": "text", "text": "Not logged in · Please run /login"}],
                },
            },
            {
                "type": "result",
                "subtype": "success",
                "is_error": True,
                "terminal_reason": "api_error",
                "result": "Not logged in · Please run /login",
            },
        ]
    )

    def fake_run(command, **kwargs):
        return SimpleNamespace(stdout=trace, stderr="", returncode=1)

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    report = runner.run_trial(
        "claude", "haiku", "checkpoint-correction", "skill", tmp_path, "2.test", 1, 0.25
    )
    assert report["status"] == "blocked"
    assert report["auth_blocked"] is True


def test_parse_trace_retains_valid_events_around_malformed_and_blank_lines():
    events, invalid = runner.parse_trace('{"type":"a"}\n\n   \n[]\n123\n{bad\n{"type":"b"}\n\n')
    assert events == [{"type": "a"}, {"type": "b"}]
    assert invalid == 3


@pytest.mark.parametrize(
    ("extra_lines", "invalid", "status"),
    [("\n  \n", 0, "completed"), ("[]\n123\n{bad\n", 3, "failed")],
)
def test_trial_distinguishes_blank_and_malformed_trace_lines(
    tmp_path, monkeypatch, extra_lines, invalid, status
):
    assistant, result = success_trace().splitlines()
    trace = f"{assistant}\n{extra_lines}{result}\n"
    monkeypatch.setattr(
        runner.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(stdout=trace, stderr="", returncode=0),
    )
    report = runner.run_trial(
        "claude", "haiku", "existing-evidence", "skill", tmp_path, "2.test", 90, 0.5
    )
    assert report["status"] == status
    assert report["invalid_trace_lines"] == invalid
    assert report["read_paths"] == ["data/evidence.json"]


def test_run_discovery_claude_imports_without_preseeded_discovery(tmp_path, monkeypatch):
    monkeypatch.delitem(sys.modules, "discovery", raising=False)
    monkeypatch.setattr(sys, "path", [entry for entry in sys.path if Path(entry).resolve() != ROOT])
    monkeypatch.chdir(tmp_path)
    fresh_spec = importlib.util.spec_from_file_location(
        "fresh_run_discovery_claude", ROOT / "run_discovery_claude.py"
    )
    assert fresh_spec and fresh_spec.loader
    fresh_module = importlib.util.module_from_spec(fresh_spec)
    fresh_spec.loader.exec_module(fresh_module)
    assert fresh_module.discovery.ROOT == ROOT


def test_run_trial_includes_trace_sha256_and_is_directly_comparable(tmp_path, monkeypatch):
    trace = '{"type":"system","message":"café"}\n' + success_trace() + "\n"
    trace_open_newlines: list[object] = []
    real_open = Path.open

    def spy_open(self, *args, **kwargs):
        if self.name == "trace.jsonl":
            trace_open_newlines.append(kwargs.get("newline"))
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", spy_open)
    monkeypatch.setattr(
        runner.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(stdout=trace, stderr="", returncode=0),
    )
    skill_report = runner.run_trial(
        "claude", "haiku", "existing-evidence", "skill", tmp_path, "2.test", 90, 0.5
    )
    baseline_report = runner.run_trial(
        "claude", "haiku", "existing-evidence", "baseline", tmp_path, "2.test", 90, 0.5
    )
    assert trace_open_newlines == ["\n", "\n"]
    for variant, report in (("skill", skill_report), ("baseline", baseline_report)):
        folder = tmp_path / f"haiku-existing-evidence-{variant}"
        assert json.loads((folder / "record.json").read_bytes()) == report
        assert (folder / "trace.jsonl").read_bytes() == trace.encode("utf-8")
        assert report["trace_sha256"] == hashlib.sha256(trace.encode("utf-8")).hexdigest()
        prompt_bytes = (folder / "prompt.json").read_bytes()
        assert report["files"]["prompt.json"] == hashlib.sha256(prompt_bytes).hexdigest()
    comparison = sys.modules["discovery"].compare(skill_report, baseline_report)
    assert comparison["comparison_status"] == "comparable"
    assert comparison["case_id"] == "existing-evidence"
    assert comparison["model"] == "haiku"


def test_run_discovery_claude_ignores_shadowing_discovery_on_sys_path(tmp_path, monkeypatch):
    (tmp_path / "discovery.py").write_text('raise RuntimeError("shadowed")\n', encoding="utf-8")
    monkeypatch.delitem(sys.modules, "discovery", raising=False)
    monkeypatch.setattr(
        sys, "path", [str(tmp_path), *[e for e in sys.path if Path(e).resolve() != ROOT]]
    )
    monkeypatch.chdir(tmp_path)
    fresh_spec = importlib.util.spec_from_file_location(
        "shadow_safe_run_discovery_claude", ROOT / "run_discovery_claude.py"
    )
    assert fresh_spec and fresh_spec.loader
    fresh_module = importlib.util.module_from_spec(fresh_spec)
    fresh_spec.loader.exec_module(fresh_module)
    assert Path(fresh_module.discovery.__file__).resolve() == (ROOT / "discovery.py").resolve()


def test_environment_preserves_os_identity_vars_but_strips_credentials(monkeypatch):
    monkeypatch.setenv("USER", "tester")
    monkeypatch.setenv("LOGNAME", "tester")
    monkeypatch.setenv("REGRID_TOKEN", "rg_secret_token_never_forward")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-never-forward")
    env = runner.environment()
    assert env.get("USER") == "tester"
    assert env.get("LOGNAME") == "tester"
    assert "REGRID_TOKEN" not in env
    assert "ANTHROPIC_API_KEY" not in env


def test_suite_defaults_to_half_dollar_budget_and_supports_filters(tmp_path, monkeypatch):
    commands = []

    def fake_run(command, **kwargs):
        commands.append(command)
        if command[-1] == "--version":
            return SimpleNamespace(stdout="2.test", returncode=0)
        return SimpleNamespace(stdout=success_trace(), stderr="", returncode=0)

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    report = runner.run_suite(
        tmp_path / "filtered",
        models=("opus", "opus"),
        case_ids=("structured-handoff",),
    )
    assert len(report["runs"]) == 2
    assert {(r["requested_model"], r["case_id"], r["variant"]) for r in report["runs"]} == {
        ("opus", "structured-handoff", "skill"),
        ("opus", "structured-handoff", "baseline"),
    }
    trial_commands = [cmd for cmd in commands if "--max-budget-usd" in cmd]
    assert len(trial_commands) == 2
    assert all(cmd[cmd.index("--max-budget-usd") + 1] == "0.5" for cmd in trial_commands)


@pytest.mark.parametrize(
    ("models", "case_ids", "message"),
    [
        (("unknown",), None, "Unknown model filter"),
        ((), None, "Unknown model filter"),
        (None, ("missing-case",), "Unknown case filter"),
        (None, (), "Unknown case filter"),
    ],
)
def test_invalid_suite_filters_fail_before_creating_output(
    tmp_path, monkeypatch, models, case_ids, message
):
    def forbidden(*args, **kwargs):
        pytest.fail("invalid filters must be rejected before starting CLI")

    monkeypatch.setattr(runner.subprocess, "run", forbidden)
    with pytest.raises(ValueError, match=message):
        runner.run_suite(tmp_path / "out", models=models, case_ids=case_ids)
    assert not (tmp_path / "out").exists()


def test_non_auth_synthetic_error_is_blocked_and_stops_suite(tmp_path, monkeypatch):
    trace = "\n".join(
        json.dumps(item)
        for item in [
            {
                "type": "assistant",
                "error": "server_error",
                "message": {
                    "model": "<synthetic>",
                    "content": [{"type": "text", "text": "Service overloaded"}],
                },
            },
            {
                "type": "result",
                "subtype": "success",
                "is_error": True,
                "result": "Service overloaded",
            },
        ]
    )
    calls = []

    def fake_run(command, **kwargs):
        calls.append(command)
        if command[-1] == "--version":
            return SimpleNamespace(stdout="2.test", returncode=0)
        return SimpleNamespace(stdout=trace, stderr="", returncode=1)

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    report = runner.run_suite(tmp_path / "results")
    assert report["runs"][0]["observed_models"] == []
    assert report["runs"][0]["resolved_model_ids"] == []
    assert report["runs"][0]["auth_blocked"] is False
    assert report["runs"][0]["status"] == "blocked"
    assert len(report["runs"]) == EXPECTED_RUNS
    assert all(item["status"] == "not_run" for item in report["runs"][1:])
    assert len(calls) == 2


def test_environment_preserves_windows_system_vars_and_strips_secrets(monkeypatch):
    windows_vars = {
        "SYSTEMROOT": r"C:\Windows",
        "WINDIR": r"C:\Windows",
        "SYSTEMDRIVE": "C:",
        "TEMP": r"C:\Users\tester\AppData\Local\Temp",
        "TMP": r"C:\Users\tester\AppData\Local\Temp",
        "PATHEXT": ".COM;.EXE;.BAT;.CMD",
        "COMSPEC": r"C:\Windows\system32\cmd.exe",
    }
    for key, value in windows_vars.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("REGRID_TOKEN", "rg_secret")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secret")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-secret")

    env = runner.environment()
    for key, value in windows_vars.items():
        assert env.get(key) == value
    for secret in ("REGRID_TOKEN", "ANTHROPIC_API_KEY", "AWS_SECRET_ACCESS_KEY"):
        assert secret not in env

    # Cross-platform check for mixed-case Windows keys without allowing lowercase POSIX keys.
    monkeypatch.setattr(
        runner.os,
        "environ",
        {
            "SystemRoot": r"C:\Windows",
            "ComSpec": r"C:\Windows\system32\cmd.exe",
            "home": "/should/not/leak",
            "REGRID_TOKEN": "rg_secret",
            "ANTHROPIC_API_KEY": "sk-ant-secret",
            "AWS_SECRET_ACCESS_KEY": "aws-secret",
        },
    )
    mixed_env = runner.environment()
    assert mixed_env == {
        "SystemRoot": r"C:\Windows",
        "ComSpec": r"C:\Windows\system32\cmd.exe",
    }


def test_run_trial_handles_oserror_on_spawn(tmp_path, monkeypatch):
    def fail_spawn(*args, **kwargs):
        raise OSError("No such file or directory: claude")

    monkeypatch.setattr(runner.subprocess, "run", fail_spawn)
    report = runner.run_trial(
        "claude", "haiku", "existing-evidence", "skill", tmp_path, "2.test", 90, 0.5
    )
    assert report["status"] == "blocked"
    assert report["returncode"] is None
    assert "No such file or directory" in (
        tmp_path / "haiku-existing-evidence-skill/stderr.txt"
    ).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "version_outcome",
    [
        SimpleNamespace(stdout="", stderr="missing", returncode=1),
        SimpleNamespace(stdout="  \n", stderr="", returncode=0),
        OSError("claude not found"),
        subprocess.TimeoutExpired(["claude", "--version"], 10),
    ],
)
def test_suite_marks_all_not_run_when_version_check_fails(tmp_path, monkeypatch, version_outcome):
    calls = []

    def fake_run(command, **kwargs):
        calls.append(command)
        if isinstance(version_outcome, Exception):
            raise version_outcome
        return version_outcome

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    report = runner.run_suite(tmp_path / "results")
    assert len(calls) == 1
    assert len(report["runs"]) == EXPECTED_RUNS
    assert all(item["status"] == "not_run" for item in report["runs"])


def test_suite_stops_at_900s_deadline(tmp_path, monkeypatch):
    now = [100.0]
    timeouts_seen = []

    def fake_run(command, **kwargs):
        if command[-1] == "--version":
            return SimpleNamespace(stdout="2.test", returncode=0)
        timeouts_seen.append(kwargs["timeout"])
        now[0] += 870.0 if len(timeouts_seen) == 1 else 29.5
        return SimpleNamespace(stdout=success_trace(), stderr="", returncode=0)

    monkeypatch.setattr(runner.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    report = runner.run_suite(tmp_path / "results", timeout=90)
    assert timeouts_seen == [90, 30.0]
    assert [item["status"] for item in report["runs"][:3]] == ["completed", "completed", "not_run"]
    assert all(item["status"] == "not_run" for item in report["runs"][2:])


def test_main_cli_success_partial_and_errors(tmp_path, monkeypatch, capsys):
    def fake_success_run(command, **kwargs):
        assert command[0] == "test-claude"
        if command[-1] == "--version":
            return SimpleNamespace(stdout="2.test", returncode=0)
        assert kwargs["timeout"] == 23
        assert command[command.index("--max-budget-usd") + 1] == "0.75"
        return SimpleNamespace(stdout=success_trace(), stderr="", returncode=0)

    monkeypatch.setattr(runner.subprocess, "run", fake_success_run)
    out_ok = tmp_path / "ok"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_discovery_claude.py",
            "--output",
            str(out_ok),
            "--cli",
            "test-claude",
            "--timeout",
            "23",
            "--max-budget-usd",
            "0.75",
            "--model",
            "sonnet",
            "--case",
            "existing-evidence",
        ],
    )
    with pytest.raises(SystemExit) as exc_ok:
        runner.main()
    assert exc_ok.value.code == 0
    assert "Completed 2/2 trials" in capsys.readouterr().out
    summary_ok = json.loads((out_ok / "summary.json").read_text(encoding="utf-8"))
    for item in summary_ok["runs"]:
        assert item["timeout_seconds"] == 23
        assert item["max_budget_usd"] == 0.75
    assert {
        (item["requested_model"], item["case_id"], item["variant"]) for item in summary_ok["runs"]
    } == {
        ("sonnet", "existing-evidence", "skill"),
        ("sonnet", "existing-evidence", "baseline"),
    }

    def fake_partial_run(command, **kwargs):
        if command[-1] == "--version":
            return SimpleNamespace(stdout="2.test", returncode=0)
        return SimpleNamespace(stdout="", stderr="failed", returncode=1)

    monkeypatch.setattr(runner.subprocess, "run", fake_partial_run)
    out_fail = tmp_path / "fail"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_discovery_claude.py",
            "--output",
            str(out_fail),
            "--model",
            "haiku",
            "--case",
            "existing-evidence",
        ],
    )
    with pytest.raises(SystemExit) as exc_fail:
        runner.main()
    assert exc_fail.value.code == 1
    assert "Completed 0/2 trials" in capsys.readouterr().out

    # Existing output directory -> SystemExit(2)
    monkeypatch.setattr(
        sys,
        "argv",
        ["run_discovery_claude.py", "--output", str(out_ok)],
    )
    with pytest.raises(SystemExit) as exc_exists:
        runner.main()
    assert exc_exists.value.code == 2
    assert "Discovery runner failed:" in capsys.readouterr().err

    # Invalid case filter -> SystemExit(2)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_discovery_claude.py",
            "--output",
            str(tmp_path / "bad-case"),
            "--case",
            "nonexistent-case",
        ],
    )
    with pytest.raises(SystemExit) as exc_bad_case:
        runner.main()
    assert exc_bad_case.value.code == 2
    assert "Discovery runner failed:" in capsys.readouterr().err


def test_main_exits_on_recursion_error(tmp_path, monkeypatch, capsys):
    def raise_recursion(*args, **kwargs):
        raise RecursionError("JSON nesting depth limit exceeded")

    monkeypatch.setattr(runner, "run_suite", raise_recursion)
    monkeypatch.setattr(
        sys,
        "argv",
        ["run_discovery_claude.py", "--output", str(tmp_path / "out")],
    )
    with pytest.raises(SystemExit) as exc:
        runner.main()
    err = capsys.readouterr().err
    assert exc.value.code == 2
    assert "Discovery runner failed:" in err
    assert "depth" in err.lower()


def test_parse_trace_preserves_unicode_line_separators():
    event = {"type": "assistant", "message": {"model": "test", "text": "a\u2028b\u2029c\u0085d"}}
    raw = json.dumps(event, ensure_ascii=False) + "\r\n" + '{"type":"result"}\n'
    assert runner.parse_trace(raw) == ([event, {"type": "result"}], 0)


def test_suite_deadline_includes_version_probe(tmp_path, monkeypatch):
    now = [0.0]
    timeouts = []

    def fake_run(command, **kwargs):
        if command[-1] == "--version":
            now[0] += 8
            return SimpleNamespace(stdout="2.test", returncode=0)
        timeouts.append(kwargs["timeout"])
        now[0] += kwargs["timeout"]
        return SimpleNamespace(stdout=success_trace(), stderr="", returncode=0)

    monkeypatch.setattr(runner.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    runner.run_suite(tmp_path / "results", timeout=600)
    assert timeouts == [600, 292]


@pytest.mark.parametrize("depth", [500, 100_000, DEEP_LOADS_DEPTH])
def test_parse_trace_counts_excessive_nesting_as_one_bad_line(depth):
    deep = '{"data":' + "[" * depth + "0" + "]" * depth + "}"
    events, invalid = runner.parse_trace("{}\n" + deep + '\n{"type":"result"}')
    assert events == [{}, {"type": "result"}]
    assert invalid == 1


def test_run_trial_handles_excessively_nested_error_event(tmp_path, monkeypatch):
    deep_error = '{"type":"error","detail":' + "[" * 500 + "0" + "]" * 500 + "}"
    assistant = json.dumps(
        {"type": "assistant", "message": {"model": "claude-test-20261028", "content": []}}
    )
    trace = f"{deep_error}\n{assistant}\n"

    def fake_run(command, **kwargs):
        return SimpleNamespace(stdout=trace, stderr="", returncode=1)

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    report = runner.run_trial(
        "claude", "haiku", "checkpoint-correction", "skill", tmp_path, "2.test", 1, 0.25
    )
    assert report["invalid_trace_lines"] == 1
    assert report["status"] == "failed"
    assert (tmp_path / "haiku-checkpoint-correction-skill" / "record.json").is_file()


def test_duplicate_case_ids_fail_before_cli_probe(tmp_path, monkeypatch):
    cases = [{"id": "same", "query": query} for query in ("first", "second")]
    monkeypatch.setattr(runner.discovery, "read_json", lambda path: cases)
    monkeypatch.setattr(runner.subprocess, "run", lambda *a, **kw: pytest.fail("CLI invoked"))
    with pytest.raises(ValueError, match="Duplicate discovery case"):
        runner.run_suite(tmp_path / "results")


def test_runner_counts_duplicate_trace_keys_as_invalid():
    raw = '{"type":"result","subtype":"error","subtype":"success"}\n'
    assert runner.parse_trace(raw) == ([], 1)


def test_runner_rejects_nonfinite_trace_numbers():
    raw = '{"cost":1e999}\n{"cost":NaN}\n{"cost":1.25e-1}\n'
    assert runner.parse_trace(raw) == ([{"cost": 0.125}], 2)
