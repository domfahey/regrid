# Plan 014: Eliminate quadratic JSON serialization in `workflow.py` and decompose its 250-LOC `_validate()`

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat d891122..HEAD -- plugins/regrid-research/skills/property-research/scripts/workflow.py tests/test_regrid_workflow.py tests/test_regrid_workflow_composition.py`
> Note: Plans 004 and 005 modify `workflow.py` and its tests and MUST land before this plan. Read `workflow.py` in full after those plans land before starting edits.

## Status

- **Priority**: P2
- **Effort**: M
- **Risk**: LOW
- **Depends on**: `plans/004-workflow-tests-and-wide-mypy.md`, `plans/005-workflow-and-map-correctness-hardening.md`
- **Category**: perf
- **Planned at**: commit `d891122`, 2026-11-29

## Why this matters

`plugins/regrid-research/skills/property-research/scripts/workflow.py` currently has two compounding performance and maintainability problems:
1. `_validate()` defaults to `check_json=True`, calling `json.dumps(document, indent=2, allow_nan=False)` and discarding the multi-line formatted string on every mutation. `reserve_attempt()`, `complete_attempt()`, `set_result()`, `reuse_result()`, `tighten_budget()`, `upgrade_workflow()`, and `reconcile_attempt()` each validate/dump on entry AND again on exit (`reconcile_attempt()` validates 3 times and dumps twice; `reuse_result()` deep-copies the reused row 3 times and allocates the full `_pending_input_ids()` list to check one target). On a batch of `N` properties, that produces ~`6N` full `O(N)` pretty-JSON serializations (`O(N²)` CPU and memory).
2. `_validate()` spans 250 lines (`workflow.py:120-369`) with 5 levels of nesting and mutates a closure-captured `path` string across 10 reassignment points, making schema maintenance error-prone.

## Current state

- Relevant files:
  - `plugins/regrid-research/skills/property-research/scripts/workflow.py` — `_check_nesting` (lines 94–113), `_validate` (lines 120–369), mutation helpers (`new_workflow`, `upgrade_workflow`, `reconcile_attempt`, `tighten_budget`, `reserve_attempt`, `complete_attempt`, `_set_result_validated`, `set_result`, `reuse_result`, `save_checkpoint`, `_load_checkpoint`).
  - `tests/test_regrid_workflow.py` — note spy tests around lines 575–611 that currently pin exact call counts (`counts["dumps"]`, `counts["validate"]`)! Read lines 560–630 of `tests/test_regrid_workflow.py` BEFORE editing so you update only the exact spy count expectations while preserving every invariant check!
  - `tests/test_regrid_workflow_composition.py` — full handoff/reconciliation/budget test suite.

- Repo conventions:
  - `workflow.py` MUST remain a **single standalone stdlib-only file** (executed under `python -I`, shipped in all three plugin archives). Do NOT split it into multiple modules.
  - Every `ValidationError` path prefix (`$:`, `$.results[i]:`, `$.results[i].candidates[j]:`, `$.budget.attempted_requests:`, `$.attempts[i]:`, `$.reconciliations[i]:`) and error message MUST remain identical to existing tests.
  - All `mypy` checks widened by Plan 004 MUST continue passing with 0 errors.

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Workflow tests | `.venv/bin/python -m pytest tests/test_regrid_workflow.py tests/test_regrid_workflow_composition.py` | exit 0, all pass |
| Eval validation | `.venv/bin/python -O plugins/regrid-research/evals/run.py validate --suite all` | exit 0 |
| Format & full check | `make format && make check` | exit 0 (including widened `mypy`) |

## Scope

**In scope** (the only files you should modify):
- `plugins/regrid-research/skills/property-research/scripts/workflow.py`
- `tests/test_regrid_workflow.py`
- `tests/test_regrid_workflow_composition.py`

**Out of scope** (do NOT touch):
- `plugins/regrid-research/skills/property-research/references/result.schema.json` — contract schema does not change.
- `scripts/build_claude_plugins.py` — still packages the single `workflow.py` file.

## Git workflow

- Branch: `advisor/014-workflow-perf-and-validate-decomposition`
- Commit message style: Conventional Commits, e.g. `refactor: decompose workflow._validate and remove redundant full-document JSON dumps`
- Do NOT push or open a PR unless the operator instructed it.

## Steps

### Step 1: Decompose `_validate()` into pure internal helper functions with explicit `path` arguments

Inside `plugins/regrid-research/skills/property-research/scripts/workflow.py`, extract focused private helpers (all within the same single file):
- `_validate_results(rows, version)` -> returns `(ids, observations)`
- `_validate_candidate(candidate, path, observations)`
- `_validate_budget_shape(budget)`
- `_validate_attempts(attempts, version, ids)` -> returns `(consumed, uncertain)`
- `_validate_reconciliations(entries, attempts, consumed, uncertain)` -> returns `(consumed, uncertain)`
- `_validate_budget_totals(budget, attempted_requests, consumed, uncertain)`

Pass `path: str` explicitly into each helper instead of mutating a closure variable. Keep every error message and `path` string identical.

**Verify**: `.venv/bin/python -m pytest tests/test_regrid_workflow.py tests/test_regrid_workflow_composition.py` → exit 0, all existing tests pass unchanged!

### Step 2: Replace non-saving `json.dumps(..., indent=2)` checks with iterative JSON-value validation

1. Extend `_check_nesting` (or add `_check_json_value(value, max_depth=100)`) to verify iteratively in one pass that:
   - Container depth `<= max_depth` (dicts, lists, tuples; note dict keys MUST be `str` for JSON).
   - Leaf values are strictly JSON-serializable finite values: `None`, `bool`, `int`, finite `float` (`math.isfinite`), or UTF-8-encodable `str` (rejecting non-JSON objects, `NaN`, `Infinity`, `-Infinity`, and non-string dict keys with `ValidationError("$: Handoff must contain finite JSON values")`).
2. Keep `json.dumps(document, indent=2, allow_nan=False)` ONLY where serialized text is actually needed (`save_checkpoint()` and CLI `save` via `_serialize_checkpoint()`).
3. In `_load_checkpoint()`, pass `parse_constant=_reject_non_finite` to `json.load()` so `NaN`/`Infinity` fail immediately during load without re-dumping the entire JSON to check finiteness (only serialize in CLI `save`, not in `load_checkpoint()` / CLI `validate` / CLI `pending`!).
4. In mutation helpers (`reserve_attempt`, `complete_attempt`, `tighten_budget`, `upgrade_workflow`, `reconcile_attempt`, `set_result`, `reuse_result`):
   - Validate entry `document` once (`_validate(document, check_budget=True)` — now without pretty-printing JSON).
   - Avoid unnecessary redundant full-document re-validations and redundant `deepcopy` calls (e.g. in `reuse_result`, check target pending status in O(1) against `target["lookup_status"] == "not_attempted"` and attempted set rather than allocating the whole `_pending_input_ids` list, and copy `source` once instead of three times; in `reconcile_attempt`, validate the new reconciliation entry without validating the whole document 3 times).

**Verify**: `.venv/bin/python -m pytest tests/test_regrid_workflow.py tests/test_regrid_workflow_composition.py` → inspect if only the spy call-count tests at `tests/test_regrid_workflow.py:575-611` fail because fewer `json.dumps` / `_validate` calls occurred.

### Step 3: Update spy call-count assertions and add regression tests

1. Update the spy tests in `tests/test_regrid_workflow.py:575-611` to assert the reduced (non-quadratic) `json.dumps` / `_validate` counts (`0` `json.dumps` calls during `validate()` / `reserve_attempt()` / `complete_attempt()` / `load_checkpoint()`, and `1` `json.dumps` during `save_checkpoint()`).
2. Add tests verifying that non-JSON values (`object()`, `set()`, `float("nan")`, `float("inf")`, non-string dict key `{1: "x"}`) are still rejected with `ValidationError("$: Handoff must contain finite JSON values")` without invoking `json.dumps`.
3. Add a batch scale check (e.g. 100-item `new_workflow` -> `reserve` -> `complete` -> `set_result` loop) asserting all invariants hold and `json.dumps` is called `0` times until `save_checkpoint()`.

**Verify**: `make format && make check && .venv/bin/python -O plugins/regrid-research/evals/run.py validate --suite all` → all exit 0.

## Test plan

- Files: `tests/test_regrid_workflow.py` and `tests/test_regrid_workflow_composition.py`.
- Cases: non-JSON types (`object()`, `set()`, non-str dict keys, `NaN`, `Inf`, `-Inf`), updated spy count assertions proving 0 `json.dumps` calls on non-saving mutations/loads and 1 on `save_checkpoint()`, 100-row batch cycle, and full existing schema/composition/reconciliation suites.
- Verification: `.venv/bin/python -m pytest tests/test_regrid_workflow.py tests/test_regrid_workflow_composition.py` → all pass.

## Done criteria

- [ ] `_validate()` is decomposed into pure helpers with explicit `path` parameters (no closure-mutated `path`)
- [ ] `validate()`, `load_checkpoint()`, and in-memory mutations call `json.dumps` `0` times; `save_checkpoint()` calls it once
- [ ] `make check` exits 0 (including widened `mypy` from Plan 004)
- [ ] `.venv/bin/python -O plugins/regrid-research/evals/run.py validate --suite all` exits 0
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row for Plan 014 updated

## STOP conditions

Stop and report back (do not improvise) if:
- Plans 004 and 005 have not landed yet.
- Any existing validation error path or message changes unintentionally during Step 1.
- A JSON-serializable edge case (e.g. `tuple` in `facts` or `int`/`float` subclasses) behaves differently between `_check_json_value` and `json.dumps(allow_nan=False)`.

## Maintenance notes

- Keep `workflow.py` strictly single-file and stdlib-only.
- If a future schema version `1.2` is added, each section validator (`_validate_results`, `_validate_attempts`, `_validate_reconciliations`) can be extended independently without risking `path` state leakage.
