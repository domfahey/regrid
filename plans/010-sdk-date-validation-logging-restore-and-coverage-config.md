# Plan 010: Tighten `begin_date`/`end_date` calendar validation, restore `logging.disable` in `live*.py`, and reject invalid config thresholds in `check_module_coverage.py`

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat d891122..HEAD -- src/regrid/requests.py src/regrid/live.py src/regrid/live_full.py scripts/check_module_coverage.py tests/test_requests.py tests/test_live.py tests/test_live_full.py tests/test_module_coverage.py`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P2
- **Effort**: S
- **Risk**: LOW
- **Depends on**: none
- **Category**: bug
- **Planned at**: commit `d891122`, 2026-11-29

## Why this matters

Three small correctness gaps weaken local validation and process hygiene:
1. `src/regrid/requests.py:154-155` validates `begin_date` and `end_date` with `^\d{4}-\d{2}-\d{2}$`, accepting impossible calendar dates (`"2026-02-30"`) and non-ASCII Unicode digits and sending avoidable failed requests to `/usage` and `/usage/detailed`.
2. `src/regrid/live.py:104` and `src/regrid/live_full.py:636` call `logging.disable(logging.CRITICAL)` without restoring the prior level in a `finally:` block, permanently silencing all standard-library logging for any in-process caller (forcing autouse cleanup fixtures in `tests/test_live.py` and `tests/test_live_full.py`). Also both modules' line-1 docstrings still say `"never imported by ordinary checks"`, which is stale now that `make check` covers both at 100% under mocks.
3. `scripts/check_module_coverage.py:125-131` uses `if configured > 0` and `if cov.config.precision > 0`, silently replacing invalid negative/`NaN` `report.fail_under` and negative/`0` `report.precision` configs with defaults instead of rejecting negative/`NaN` values and preserving explicit `precision = 0`.

## Current state

- Relevant files:
  - `src/regrid/requests.py` — `_OPTION_TYPES["begin_date"]` and `["end_date"]` (lines 154–155).
  - `src/regrid/live.py` — docstring (line 1), `main()` (lines 96–111).
  - `src/regrid/live_full.py` — docstring (line 1), `main()` (lines 627–643).
  - `scripts/check_module_coverage.py` — `_format_threshold()` (lines 21–24), `_collect_source_files()` (lines 27–37), `evaluate_report()` (lines 40–101), `check_data_file()` (lines 104–144).

Excerpts from `d891122`:

```python
# src/regrid/requests.py:154-155
    "begin_date": Annotated[str, StringConstraints(strict=True, pattern=r"^\d{4}-\d{2}-\d{2}$")],
    "end_date": Annotated[str, StringConstraints(strict=True, pattern=r"^\d{4}-\d{2}-\d{2}$")],
```

```python
# src/regrid/live.py:103-110
    # HTTPX logging can reveal query-string credentials. Suppress it for this process.
    logging.disable(logging.CRITICAL)
    try:
        with RegridClient(token, max_limit=1, default_limit=1) as client:
            return run(client, address)
    except Exception:
        print("FAIL live smoke test initialization")
        return 1
```

```python
# src/regrid/live_full.py:635-642
    # HTTPX logging can reveal query-string credentials. Suppress it for this process.
    logging.disable(logging.CRITICAL)
    try:
        with RegridClient(token, max_limit=2, default_limit=1) as client:
            return run(client, address, enterprise=enterprise)
    except Exception:
        print("FAIL live full check initialization")
        return 1
```

```python
# scripts/check_module_coverage.py:124-131
    if fail_under is None:
        configured = cov.config.fail_under
        threshold = float(configured) if configured > 0 else DEFAULT_FAIL_UNDER
        if not math.isfinite(threshold) or not 0.0 <= threshold <= 100.0:
            raise ValueError(f"Invalid coverage threshold: {threshold}")

    precision = cov.config.precision if cov.config.precision > 0 else DEFAULT_PRECISION
```

- Repo conventions:
  - Keep `src/regrid/requests.py`, `live.py`, and `live_full.py` at >= 95% combined line and branch coverage (`make check`).
  - Match `src/regrid/parcel_fields.py:16-20` (`date.fromisoformat`) for calendar date checking.

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Focused tests | `.venv/bin/python -m pytest tests/test_requests.py tests/test_live.py tests/test_live_full.py tests/test_module_coverage.py` | exit 0, all pass |
| Script mypy | `.venv/bin/python -m mypy scripts/check_module_coverage.py` | exit 0, 0 errors |
| Format & full check | `make format && make check` | exit 0 |

## Scope

**In scope** (the only files you should modify):
- `src/regrid/requests.py`
- `src/regrid/live.py`
- `src/regrid/live_full.py`
- `scripts/check_module_coverage.py`
- `tests/test_requests.py`
- `tests/test_live.py`
- `tests/test_live_full.py`
- `tests/test_module_coverage.py`

**Out of scope** (do NOT touch):
- `src/regrid/live_full.py:169-170` (`if outcome is None`) — keep separate from this focused fix plan (and avoid breaking existing tests unnecessarily).
- `src/regrid/parcel_fields.py` — already validates ISO calendar dates.

## Git workflow

- Branch: `advisor/010-sdk-date-validation-logging-restore-and-coverage-config`
- Commit message style: Conventional Commits, e.g. `fix: validate ISO calendar dates, restore logging level in live runners, and reject bad coverage config`
- Do NOT push or open a PR unless the operator instructed it.

## Steps

### Step 1: Enforce ASCII ISO calendar dates on `begin_date` and `end_date` in `src/regrid/requests.py`

Import `from datetime import date` in `src/regrid/requests.py`, define:

```python
def _iso_date(value: str) -> str:
    date.fromisoformat(value)
    return value


IsoDate = Annotated[
    str,
    StringConstraints(strict=True, pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"),
    AfterValidator(_iso_date),
]
```

Use `IsoDate` for `"begin_date"` and `"end_date"` in `_OPTION_TYPES` (lines 154–155).

**Verify**: `.venv/bin/python -m pytest tests/test_requests.py tests/test_endpoints.py` → exit 0.

### Step 2: Restore `logging.disable` level in `try/finally` and refresh docstrings in `live.py` & `live_full.py`

In both `src/regrid/live.py:103-110` and `src/regrid/live_full.py:635-642`:
1. Update the module line-1 docstring wording from `"never imported by ordinary checks"` to `"ordinary checks exercise this module only with mocked transports"`.
2. Wrap the client block in `try / finally`:

```python
    previous_level = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        with RegridClient(...) as client:
            return run(...)
    except Exception:
        print("FAIL ...")
        return 1
    finally:
        logging.disable(previous_level)
```

**Verify**: `.venv/bin/python -m pytest tests/test_live.py tests/test_live_full.py` → exit 0.

### Step 3: Tighten `scripts/check_module_coverage.py` config validation & formatting

1. In `check_data_file()` (lines 124–131):
   - When `fail_under is None`: check `configured = float(cov.config.fail_under)`; validate `math.isfinite(configured) and 0.0 <= configured <= 100.0` BEFORE substituting `DEFAULT_FAIL_UNDER` when `configured == 0.0` (so negative and `NaN` configs raise `ValueError` instead of silently falling back!).
   - Validate `cov.config.precision >= 0` (raising `ValueError` if negative); preserve explicit `0` when a config file was loaded (`cov.config.config_files_read`) and default to `DEFAULT_PRECISION` (`2`) only when no config file was read! Also validate `precision >= 0` in `evaluate_report()`.
2. In `_collect_source_files()` (line 33): check `"__pycache__" not in path.relative_to(source_dir).parts` (not ancestor `path.parts`), and in `evaluate_report()` deduplicate unmeasured `resolved` paths in `measured_resolved` before appending so duplicate `expected_files` cannot double-count.
3. In `_format_threshold()` (lines 21–24): use `str(threshold)` instead of `f"{threshold:g}"` when `round(threshold, precision) != threshold` so `95.00001` does not truncate to `95`.

**Verify**: `.venv/bin/python -m pytest tests/test_module_coverage.py && .venv/bin/python -m mypy scripts/check_module_coverage.py` → exit 0.

### Step 4: Add regression tests and run full check

Add tests per Test Plan below and run `make format && make check`.

**Verify**: `make check` → exit 0, all 20 modules >= 95% coverage.

## Test plan

- `tests/test_requests.py`: parametrized tests rejecting `"2026-02-30"`, `"2026-13-01"`, `"2026-00-10"`, and Arabic-Indic Unicode digits (`"٢٠٢٦-٠١-٠١"`) for `begin_date` and `end_date`, while accepting `"2024-02-29"` and `"2026-11-29"`.
- `tests/test_live.py` & `tests/test_live_full.py`: test that setting `logging.disable(logging.WARNING)` before calling `main()` restores `logging.root.manager.disable == logging.WARNING` after BOTH success and initialization failure.
- `tests/test_module_coverage.py`: test negative/NaN configured `fail_under` (`-5`, `105`), non-default configured `fail_under = 80` and `precision = 0` / `1`, passing `--source-dir` with `'not measured' not in err`, `'failed for 1 of 4 module(s)'` with unmeasured module, empty existing `--source-dir`, and duplicate `expected_files`.
- Verification: `.venv/bin/python -m pytest tests/test_requests.py tests/test_live.py tests/test_live_full.py tests/test_module_coverage.py` → all pass.

## Done criteria

- [ ] `make check` exits 0
- [ ] `.venv/bin/python -m mypy scripts/check_module_coverage.py` exits 0
- [ ] All 3 groups of regression tests exist and pass
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row for Plan 010 updated

## STOP conditions

Stop and report back (do not improvise) if:
- Any excerpt in "Current state" does not match the live file.
- `tests/test_module_coverage.py::test_main_defaults_to_95_when_config_omits_fail_under` fails because `cov.config.config_files_read` behaves unexpectedly with no `pyproject.toml` — verify what `cov.config.config_files_read` returns in `tmp_path` before changing precision fallback.
- A step's verification fails twice after a reasonable fix attempt.

## Maintenance notes

- `coverage.py` defaults `config.fail_under = 0.0` and `config.precision = 0` when unset; distinguishing `config_files_read` vs explicit `0` keeps `report.precision = 0` working in custom configs while defaulting to 2-decimal output outside a repo config.
- Check in review that `tests/test_live.py` / `tests/test_live_full.py` keep their autouse `restore_logging` fixture as test-isolation hygiene even after `main()` restores its own level.
