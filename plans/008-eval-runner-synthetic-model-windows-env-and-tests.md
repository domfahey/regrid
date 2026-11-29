# Plan 008: Fix eval runner `"<synthetic>"` placeholder models, Windows system env vars, and untested CLI/deadline guards

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat d891122..HEAD -- plugins/regrid-research/evals/discovery.py plugins/regrid-research/evals/run_discovery_claude.py tests/test_regrid_discovery.py tests/test_regrid_discovery_claude.py`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P1
- **Effort**: S
- **Risk**: LOW
- **Depends on**: `plans/004-workflow-tests-and-wide-mypy.md` (optional — keeps widened `mypy` checking `evals/` active)
- **Category**: bug
- **Planned at**: commit `d891122`, 2026-11-29

## Why this matters

`run_discovery_claude.py` drives paid 24-trial Claude CLI evaluation suites, so its early-stop and OS-isolation logic directly protects against wasted spend and Windows breakage:
1. `discovery.py:extract_calls()` records Claude CLI's synthetic error sentinel `"<synthetic>"` into `models`, causing `run_discovery_claude.py:190,288` to classify non-auth CLI/provider blocks as `"failed"` instead of `"blocked"` — so `run_suite()` keeps launching all remaining trials instead of halting — and polluting `observed_models`/`resolved_model_ids` with `["<synthetic>"]`.
2. `run_discovery_claude.py:environment()` strips Windows OS runtime variables (`SYSTEMROOT`, `WINDIR`, `SYSTEMDRIVE`, `TEMP`, `TMP`, `PATHEXT`, `COMSPEC`) while keeping `USERPROFILE`/`APPDATA`, breaking Winsock/TLS, temp dirs, and `.cmd`/`.exe` resolution on Windows.
3. Critical guards in `run_discovery_claude.py` (CLI `--version` failure, 15-minute wall-clock deadline cap, `OSError` on spawn, `parse_trace` non-object/invalid JSON, `main()` CLI) and `discovery.py:main()` have zero unit tests.

## Current state

- Relevant files:
  - `plugins/regrid-research/evals/discovery.py` — `extract_calls()` (lines 134–153), `main()` (lines 226–255).
  - `plugins/regrid-research/evals/run_discovery_claude.py` — `environment()` (lines 67–84), `parse_trace()` (lines 91–103), `run_trial()` (lines 125–219), `run_suite()` (lines 222–293), `main()` (lines 296–330).
  - `tests/test_regrid_discovery.py` & `tests/test_regrid_discovery_claude.py` — both run on Ubuntu AND Windows CI!

Excerpts from `d891122`:

```python
# plugins/regrid-research/evals/discovery.py:134-145
def extract_calls(events: list[dict[str, Any]]) -> tuple[set[str], list[dict[str, Any]]]:
    """Collect models and tool calls, tolerating null or malformed stream-json fields."""
    models: set[str] = set()
    calls: list[dict[str, Any]] = []
    for event in events:
        message = event.get("message") if isinstance(event, dict) else None
        if not isinstance(message, dict):
            continue
        model = message.get("model")
        if isinstance(model, str) and model:
            models.add(model)
```

```python
# plugins/regrid-research/evals/run_discovery_claude.py:67-84
def environment() -> dict[str, str]:
    # CLI retains its normal OAuth store (including macOS Keychain account lookup via USER/LOGNAME
    # and Windows profile vars), while project/API credentials are never inherited.
    allowed = {
        "HOME",
        "PATH",
        "TMPDIR",
        "LANG",
        "LC_ALL",
        "USER",
        "LOGNAME",
        "USERNAME",
        "USERPROFILE",
        "LOCALAPPDATA",
        "APPDATA",
        "CLAUDE_CONFIG_DIR",
    }
    return {key: value for key, value in os.environ.items() if key in allowed}
```

- Repo conventions:
  - Never execute a live/billed `claude` CLI in unit tests; mock `subprocess.run` and `time.monotonic`.
  - Keep all tests Windows-compatible (`tests/test_regrid_discovery*.py` run on `windows-latest`).
  - Note: on Windows, `os.environ` keys are case-insensitive (normalized uppercase in Python on `nt`, case-sensitive on POSIX); matching `key.upper() in allowed` (or checking `allowed` with uppercase Windows names) handles mixed-case Windows keys cleanly on POSIX tests too!

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Focused tests | `.venv/bin/python -m pytest tests/test_regrid_discovery.py tests/test_regrid_discovery_claude.py` | exit 0, all pass |
| Eval validation | `.venv/bin/python -O plugins/regrid-research/evals/run.py validate --suite all` | exit 0 |
| Format | `make format` | exit 0 |
| Full check | `make check` | exit 0 |

## Scope

**In scope** (the only files you should modify):
- `plugins/regrid-research/evals/discovery.py`
- `plugins/regrid-research/evals/run_discovery_claude.py`
- `tests/test_regrid_discovery.py`
- `tests/test_regrid_discovery_claude.py`

**Out of scope** (do NOT touch):
- `plugins/regrid-research/evals/results/*` — never edit committed historical eval reports or transcripts.
- `plugins/regrid-research/evals/run.py` — handled in Plans 004 and 006.

## Git workflow

- Branch: `advisor/008-eval-runner-synthetic-model-windows-env-and-tests`
- Commit message style: Conventional Commits, e.g. `fix: ignore synthetic placeholder models, preserve Windows system env, and test eval CLI guards`
- Do NOT push or open a PR unless the operator instructed it.

## Steps

### Step 1: Ignore placeholder model IDs (e.g. `"<synthetic>"`) in `discovery.py:extract_calls()`

Edit `plugins/regrid-research/evals/discovery.py:142-144`:

```python
        model = message.get("model")
        if isinstance(model, str):
            cleaned = model.strip()
            if cleaned and not (cleaned.startswith("<") and cleaned.endswith(">")):
                models.add(cleaned)
```

Verify any existing test in `tests/test_regrid_discovery_claude.py` (especially around lines 205–218 where `"<synthetic>"` appears in a fixture) still passes or update its `observed_models` assertion if it previously checked `["<synthetic>"]` — wait: check lines 200–230 of `tests/test_regrid_discovery_claude.py` first before editing!

**Verify**: `.venv/bin/python -m pytest tests/test_regrid_discovery.py tests/test_regrid_discovery_claude.py` → exit 0 (note if an existing test asserted `"<synthetic>"` in `observed_models`, update it intentionally to assert `[]` and verify why).

### Step 2: Preserve required Windows OS runtime vars in `run_discovery_claude.py:environment()`

Edit `plugins/regrid-research/evals/run_discovery_claude.py:70-84` to add `"SYSTEMROOT"`, `"WINDIR"`, `"SYSTEMDRIVE"`, `"TEMP"`, `"TMP"`, `"PATHEXT"`, and `"COMSPEC"` to `allowed`. To handle mixed-case Windows env names (e.g. `SystemRoot`) safely in cross-platform tests, match `key in allowed or key.upper() in windows_allowed` (keeping POSIX env keys exact-cased so `home` doesn't leak if undesired, while Windows keys like `SystemRoot`/`ComSpec` pass cleanly!).

**Verify**: `.venv/bin/python -m pytest tests/test_regrid_discovery_claude.py` → exit 0.

### Step 3: Add unit tests for synthetic models, Windows env, and untested CLI/deadline guards

1. In `tests/test_regrid_discovery.py`:
   - `extract_calls` ignores `"<synthetic>"`, `"  "`, and `"<error>"` while keeping real model IDs.
   - `discovery.main()` CLI tests (using `monkeypatch.setattr(sys, "argv", ...)`): `stage`, `record`, `compare`, and invalid-input `SystemExit(2)` with `"Discovery evaluation failed:"`.
2. In `tests/test_regrid_discovery_claude.py`:
   - Non-auth provider error emitting `"<synthetic>"` yields `observed_models == []`, `status == "blocked"`, and halts `run_suite()` so subsequent trials are recorded `"not_run"`.
   - `environment()` preserves `SYSTEMROOT`, `SystemRoot`, `WINDIR`, `SYSTEMDRIVE`, `TEMP`, `TMP`, `PATHEXT`, `COMSPEC` while still stripping `REGRID_TOKEN`, `ANTHROPIC_API_KEY`, `AWS_SECRET_ACCESS_KEY`.
   - `parse_trace()` increments `invalid` on malformed JSON lines and non-object JSON lines (`"[]\n123\n{bad\n"` -> `invalid == 3`).
   - `run_trial()` handles `OSError` on `subprocess.run` cleanly (`status == "blocked"`, `returncode is None`, error in `stderr.txt`).
   - `run_suite()` marks all trials `"not_run"` when `claude --version` fails (`returncode != 0`, `OSError`, or `TimeoutExpired`), and stops launching remaining trials once mocked `time.monotonic()` crosses the 900s deadline.
   - `run_discovery_claude.main()` CLI tests: success (`SystemExit(0)`), partial/failed (`SystemExit(1)`), invalid filter/existing output (`SystemExit(2)`), verifying `--model` and `--case` forwarding.

**Verify**: `make format && make check` → exit 0, all tests pass, mypy 0 errors.

## Test plan

- Files: `tests/test_regrid_discovery.py` and `tests/test_regrid_discovery_claude.py`, modeled after existing `monkeypatch` + mocked `subprocess.run` tests in `tests/test_regrid_discovery_claude.py`.
- Verification: `.venv/bin/python -m pytest tests/test_regrid_discovery.py tests/test_regrid_discovery_claude.py` → all pass, including >= 10 new tests.

## Done criteria

- [ ] `make check` exits 0
- [ ] `.venv/bin/python -O plugins/regrid-research/evals/run.py validate --suite all` exits 0
- [ ] `discovery.extract_calls` ignores `"<synthetic>"` and `run_suite` stops on synthetic error blocks
- [ ] Windows runtime env vars are preserved by `environment()` while secret env vars remain stripped
- [ ] `discovery.main()`, `run_discovery_claude.main()`, `--version` failure, 15-minute deadline cap, `OSError`, and `parse_trace` invalid-JSON paths are all unit-tested
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row for Plan 008 updated

## STOP conditions

Stop and report back (do not improvise) if:
- `discovery.py:134-153` or `run_discovery_claude.py:67-84` do not match the "Current state" excerpts.
- Any real Claude model ID in `plugins/regrid-research/evals/results/*` starts with `<` and ends with `>`.
- A step's verification fails twice after a reasonable fix attempt.

## Maintenance notes

- `environment()` is security-sensitive: never allow `ANTHROPIC_*`, `REGRID_*`, `OPENAI_*`, `CLAUDE_CODE_OAUTH_TOKEN`, or generic credential env vars into child eval processes.
- Reviewers should check that no test invokes a real `claude` binary on PATH.
