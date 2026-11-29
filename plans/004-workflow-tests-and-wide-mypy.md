# Plan 004: Close untested `workflow.py` security/contract paths and extend `mypy` to `workflow.py`, `evals/`, and `scripts/`

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat d891122..HEAD -- Makefile plugins/regrid-research/skills/property-research/scripts/workflow.py plugins/regrid-research/evals/run.py tests/test_regrid_workflow.py tests/test_regrid_workflow_composition.py`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P1
- **Effort**: S
- **Risk**: LOW
- **Depends on**: none
- **Category**: tests
- **Planned at**: commit `d891122`, 2026-11-29

## Why this matters

`plugins/regrid-research/skills/property-research/scripts/workflow.py` (711 LOC) ships in all three Claude plugin/skill archives as the budget-accounting and atomic-checkpoint safety boundary, yet it is excluded from `src/regrid` coverage and unchecked by `make typecheck` (`mypy src`). Running `mypy` across `scripts/`, `plugins/regrid-research/evals/`, and `plugins/regrid-research/skills/property-research/scripts/` currently surfaces 12 real type errors (11 in `workflow.py`, 1 in `evals/run.py`), and critical security/contract branches in `workflow.py` (symlink destination refusal, malformed `error` rows, diagnostic reconciliation, `reuse_result` error guards, CLI `UnicodeError`/`OSError`/`ValidationError` save exits) have zero tests. Landing these tests and type gates first creates the characterization safety net needed by Plans 005 and 014.

## Current state

- Relevant files:
  - `Makefile:35-36` — `typecheck` runs `$(PYTHON) -m mypy src` only.
  - `plugins/regrid-research/skills/property-research/scripts/workflow.py` — 11 mypy errors (lines 151, 172, 264, 270, 315, 364, 368, 400, 555, 556, 559) and untested branches at lines 82–91, 243–253, 355–356, 594–600, 608, 674–699.
  - `plugins/regrid-research/evals/run.py:321-334` — 1 mypy error at line 325 because `result` is inferred as `dict[str, Sequence[Collection[Any]]]` before assigning `result["references"] = {...}`.
  - `tests/test_regrid_workflow.py` & `tests/test_regrid_workflow_composition.py` — existing test suites for `workflow.py`.

Excerpts from `d891122`:

```makefile
# Makefile:35-36
typecheck:
	$(PYTHON) -m mypy src
```

```python
# plugins/regrid-research/evals/run.py:321-326
    result = {"instructions": instructions, "cases": cases}
    if include_skill:
        skill = ROOT.parent / "skills/property-research"
        result["skill"] = (skill / "SKILL.md").read_text(encoding="utf-8")
        result["references"] = {
```

```python
# plugins/regrid-research/skills/property-research/scripts/workflow.py:384-404
    document = {
        "schema_version": schema_version,
        "workflow_id": workflow_id,
        "results": [],
        ...
    }
    if schema_version == "1.1":
        document["reconciliations"] = []
    for index, requested in enumerate(requests, 1):
        document["results"].append(
```

```python
# plugins/regrid-research/skills/property-research/scripts/workflow.py:553-560
    attempt = next((a for a in result["attempts"] if a["attempt_id"] == attempt_id), None)
    _require(attempt is not None and attempt["state"] == "pending", "Attempt is not pending")
    attempt["state"] = state
    attempt["returned_records"] = returned_records
    if state != "uncertain":
        _require(_integer(returned_records), "Known returned record count required")
        result["budget"]["uncertain_records"] -= attempt["record_limit"]
```

- Repo conventions:
  - `workflow.py` MUST remain Python 3.10+ and **stdlib-only** (never import `regrid`, `pydantic`, or third-party packages).
  - Mark POSIX-only symlink tests with `@pytest.mark.skipif(os.name == "nt", reason=...)` because `tests/test_regrid_workflow*.py` run in the Windows CI job.
  - Keep `src/regrid/offline/*.py` and `plugins/regrid-research/skills/property-research/scripts/{map,fields,freshness}.py` byte-identical (do NOT edit those three synced files in this plan).

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Baseline mypy outside `src` | `.venv/bin/python -m mypy scripts plugins/regrid-research/evals plugins/regrid-research/skills/property-research/scripts` | currently 12 errors; 0 after Steps 1–2 |
| Workflow tests | `.venv/bin/python -m pytest tests/test_regrid_workflow.py tests/test_regrid_workflow_composition.py` | exit 0, all pass |
| Format | `make format` | exit 0 |
| Full check | `make check` | exit 0, lint + format + widened mypy + pytest + per-module >= 95% pass |

## Scope

**In scope** (the only files you should modify):
- `plugins/regrid-research/skills/property-research/scripts/workflow.py` (type annotations and non-`None` narrowing only — NO behavioral changes)
- `plugins/regrid-research/evals/run.py` (type annotation at line 321 only)
- `Makefile` (widen `typecheck` target at line 36)
- `tests/test_regrid_workflow.py`
- `tests/test_regrid_workflow_composition.py`
- `AGENTS.md` (update `make typecheck` description if needed; 1 line)

**Out of scope** (do NOT touch):
- `src/regrid/offline/*.py` or synced copies `scripts/{map,fields,freshness}.py` — already pass mypy cleanly.
- Functional/behavioral bug fixes in `workflow.py` — those belong in Plan 005.
- Decomposing `_validate()` or changing `json.dumps` cadence in `workflow.py` — that belongs in Plan 014.

## Git workflow

- Branch: `advisor/004-workflow-tests-and-wide-mypy`
- Commit message style: Conventional Commits, e.g. `test: cover workflow.py security/contract paths and widen mypy to scripts and evals`
- Do NOT push or open a PR unless the operator instructed it.

## Steps

### Step 1: Fix the 12 mypy errors in `workflow.py` and `evals/run.py` without changing behavior

1. In `plugins/regrid-research/evals/run.py:321`: annotate `result: dict[str, Any] = {"instructions": instructions, "cases": cases}` (import `Any` from `typing` if not already imported).
2. In `plugins/regrid-research/skills/property-research/scripts/workflow.py`:
   - Annotate `document: Document = {...}` at line 384 and `results: list[Document] = []` (using `results` when appending at line 400).
   - Narrow checked `isinstance(...)` variables before iteration/indexing in `_validate()` (`rows`, `version`, `budget`, `attempts` at lines 145–368) using explicit `if not isinstance(...): raise ValidationError(...)` or local typed checks so mypy knows they are not `None` without changing error messages (keep exact `f"{path}{'.' + field if field else ''}: {message}"` messages!).
   - In `complete_attempt()` (lines 553–560): check `if attempt is None or attempt["state"] != "pending": raise ValidationError("Attempt is not pending")` and `if not _integer(returned_records): raise ValidationError("Known returned record count required")` (or `isinstance(returned_records, int)`) so mypy narrows `attempt` and `returned_records` cleanly.
   - Note: avoid `assert` statements for runtime narrowing because `python -O` strips `assert` (`AGENTS.md:49`).

**Verify**: `.venv/bin/python -m mypy scripts plugins/regrid-research/evals plugins/regrid-research/skills/property-research/scripts` → `Success: no issues found in 12 source files`.

### Step 2: Widen `make typecheck` in `Makefile`

Edit `Makefile:35-36`:

```makefile
typecheck:
	$(PYTHON) -m mypy src scripts plugins/regrid-research/evals plugins/regrid-research/skills/property-research/scripts
```

(Verify `tests/test_ci_config.py` still passes — CI runs `make check` on Python 3.12 which calls `make typecheck`.)

**Verify**: `make typecheck` → exit 0, 0 errors across all checked files.

### Step 3: Add characterization and security/contract tests for `workflow.py`

In `tests/test_regrid_workflow.py` and `tests/test_regrid_workflow_composition.py`, add tests covering:
1. Symlink destination refusal (`workflow.py:608`): both `save_checkpoint(..., requested=True)` and CLI `save` refuse a symlink destination (with and without `--replace`), printing `"Cannot save checkpoint: ... symlink"` and exiting 1 without overwriting the symlink target. Guard symlink creation with `@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink test")`.
2. Malformed `error` objects (`workflow.py:243-253`): `lookup_status="error", match_status="not_assessed"` with missing keys, extra keys, blank `category`, blank `message`, non-bool `outcome_uncertain` (e.g. `1`), AND non-null `error` on `lookup_status="success"` or `"not_attempted"`.
3. Diagnostic reconciliation (`workflow.py:355-356`): reconciling an uncertain `kind="diagnostic"` attempt succeeds with `returned_records=0` and fails with `"Diagnostic cannot return property records"` when `returned_records=1`.
4. `reuse_result` error guards (`workflow.py:594-600`): unknown `source_id` / `target_id`, non-success `source`, already-attempted `target`, and mismatched `requested`.
5. Invalid `query_type` and filter operator validation (`workflow.py:82-91`): unknown `query_type`, non-dict `filters`, invalid operator value, empty filter dict.
6. CLI error exits (`workflow.py:674-699`): invalid UTF-8 input (`UnicodeError` -> exit 1 `"Malformed JSON encoding"`), missing input file (`OSError` -> exit 1 `"Cannot read input"`), `save` to nonexistent parent dir (`OSError` -> exit 1 `"Cannot write checkpoint"`).

**Verify**: `.venv/bin/python -m pytest tests/test_regrid_workflow.py tests/test_regrid_workflow_composition.py` → exit 0, all pass.

### Step 4: Run full verification

Run `make format && make check` and `.venv/bin/python -O plugins/regrid-research/evals/run.py validate --suite all`.

**Verify**: both commands exit 0 with zero errors.

## Test plan

- Files: `tests/test_regrid_workflow.py` and `tests/test_regrid_workflow_composition.py`, modeled after existing `ValidationError` and subprocess/CLI tests in those files.
- Cases: all 6 groups listed in Step 3 (>= 12 new test cases).
- Verification: `.venv/bin/python -m pytest tests/test_regrid_workflow.py tests/test_regrid_workflow_composition.py tests/test_ci_config.py` → all pass.

## Done criteria

- [ ] `make typecheck` checks `src`, `scripts`, `plugins/regrid-research/evals`, and `plugins/regrid-research/skills/property-research/scripts` and exits 0
- [ ] `make check` exits 0
- [ ] `.venv/bin/python -O plugins/regrid-research/evals/run.py validate --suite all` exits 0
- [ ] All 6 untested `workflow.py` path groups have passing regression tests
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row for Plan 004 updated

## STOP conditions

Stop and report back (do not improvise) if:
- Widening `mypy` surfaces errors in `src/regrid/offline/*.py` or `scripts/*.py` that were not listed above.
- Any existing `workflow.py` error message assertion changes when adding type narrowing.
- A step's verification fails twice after a reasonable fix attempt.

## Maintenance notes

- Plans 005 and 014 depend on these characterization tests and mypy checks.
- Note that `plugins/regrid-research/skills/property-research/scripts/{map,fields,freshness}.py` are also checked by the widened `mypy` target; if `src/regrid/offline/*.py` stays mypy-clean, synced copies stay clean too.
