# Plan 005: Fix `workflow.py` and `offline/map.py` correctness bugs (bool/int equality, pre-`deepcopy` nesting, and fallback atomic writes)

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat d891122..HEAD -- plugins/regrid-research/skills/property-research/scripts/workflow.py src/regrid/offline/map.py tests/test_regrid_workflow.py tests/test_regrid_workflow_composition.py tests/test_regrid_map.py`
> If any in-scope file changed since this plan was written (note Plan 004 edits `workflow.py` and `tests/test_regrid_workflow*.py`), compare the "Current state" excerpts against the live code before proceeding; on an unexpected mismatch, treat it as a STOP condition.

## Status

- **Priority**: P1
- **Effort**: S
- **Risk**: LOW
- **Depends on**: `plans/004-workflow-tests-and-wide-mypy.md`
- **Category**: bug
- **Planned at**: commit `d891122`, 2026-11-29

## Why this matters

Three real correctness/durability bugs affect the stdlib checkpoint and map helpers:
1. `workflow.py` uses Python `==` and `in` on JSON structures, where `True == 1` and `False == 0`: `reuse_result()` treats filter `{"eq": True}` as identical to `{"eq": 1}` and silently overwrites the target row's `requested` query, while `validate()` and `set_result()` accept bool/int candidate mismatches.
2. `workflow.py` calls `deepcopy()` on unvalidated `requested`, `proof`, and `row` inputs before `_check_nesting()` runs, omits `tuple` in `_check_nesting()` (allowing 150-deep tuples to save a checkpoint that `load_checkpoint()` immediately rejects), and lets `RecursionError` from `json.load()` escape `load_checkpoint()` instead of raising `ValidationError`.
3. On filesystems where `os.link()` raises `OSError`, both `workflow.py:_write_checkpoint` and `src/regrid/offline/map.py:_write_atomic_bytes` fall back to `open(path, "xb")` without unlinking the temp file first (doubling peak disk usage), without unlinking `path` if `handle.write()` fails mid-write (leaving a corrupt file that blocks future non-`--replace` runs), and without `fsync()` in `workflow.py`.

## Current state

- Relevant files:
  - `plugins/regrid-research/skills/property-research/scripts/workflow.py` — `_check_nesting` (lines 94–113), candidate/request equality checks (lines 228, 571, 575, 598), pre-validation `deepcopy` calls (lines 403, 442, 578), `_write_checkpoint` (lines 606–631), `_load_checkpoint` (lines 644–650).
  - `src/regrid/offline/map.py` — `_write_atomic_bytes` (lines 591–612). **Always edit `src/regrid/offline/map.py`, NEVER the skill copy**, then run `.venv/bin/python scripts/sync_skill_helpers.py`.
  - `tests/test_regrid_workflow.py`, `tests/test_regrid_workflow_composition.py`, `tests/test_regrid_map.py`.

Excerpts from `d891122`:

```python
# plugins/regrid-research/skills/property-research/scripts/workflow.py:94-113
def _check_nesting(value: Any, max_depth: int = 100) -> None:
    """Reject deeply nested containers iteratively before deepcopy or json.dumps."""
    stack: list[tuple[Any, int]] = [(value, 0)]
    while stack:
        current, depth = stack.pop()
        if isinstance(current, dict):
            next_depth = depth + 1
            if next_depth > max_depth:
                raise ValidationError("$: Handoff nesting exceeds checkpoint limit")
            for item in current.values():
                if isinstance(item, (dict, list)):
                    stack.append((item, next_depth))
        elif isinstance(current, list):
            next_depth = depth + 1
            if next_depth > max_depth:
                raise ValidationError("$: Handoff nesting exceeds checkpoint limit")
            for item in current:
                if isinstance(item, (dict, list)):
                    stack.append((item, next_depth))
```

```python
# plugins/regrid-research/skills/property-research/scripts/workflow.py:618-630
        if replace:
            os.replace(temporary, path)
        else:
            try:
                os.link(temporary, path)
            except FileExistsError:
                raise
            except OSError:
                with open(path, "xb") as handle:
                    handle.write(data.encode("utf-8"))
    finally:
        if temporary is not None:
            Path(temporary).unlink(missing_ok=True)
```

```python
# src/regrid/offline/map.py:598-612
        if replace:
            os.replace(temp, path)
            return
        try:
            os.link(temp, path)  # atomic and never overwrites
        except FileExistsError:
            raise MapError(EXISTS) from None
        except OSError:  # hard links unsupported: exclusive create still never overwrites
            try:
                with open(path, "xb") as handle:
                    handle.write(data)
            except FileExistsError:
                raise MapError(EXISTS) from None
    finally:
        temp.unlink(missing_ok=True)
```

- Repo conventions:
  - Both `workflow.py` and `src/regrid/offline/map.py` are strictly stdlib-only and must work on POSIX and Windows.
  - After editing `src/regrid/offline/map.py`, ALWAYS run `.venv/bin/python scripts/sync_skill_helpers.py` so `plugins/regrid-research/skills/property-research/scripts/map.py` stays byte-identical (`test_skill_helper_sync.py` fails on drift).
  - Never unlink `path` when `open(path, "xb")` itself raises `FileExistsError` (that would delete an existing file!).

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Sync offline helper | `.venv/bin/python scripts/sync_skill_helpers.py` | exit 0 |
| Focused tests | `.venv/bin/python -m pytest tests/test_regrid_workflow.py tests/test_regrid_workflow_composition.py tests/test_regrid_map.py tests/test_skill_helper_sync.py` | exit 0, all pass |
| Format | `make format` | exit 0 |
| Full check | `make check` | exit 0, lint + format + mypy + pytest + per-module >= 95% pass |

## Scope

**In scope** (the only files you should modify):
- `plugins/regrid-research/skills/property-research/scripts/workflow.py`
- `src/regrid/offline/map.py`
- `plugins/regrid-research/skills/property-research/scripts/map.py` (via `scripts/sync_skill_helpers.py` ONLY)
- `tests/test_regrid_workflow.py`
- `tests/test_regrid_workflow_composition.py`
- `tests/test_regrid_map.py`

**Out of scope** (do NOT touch):
- `src/regrid/offline/freshness.py` / `fields.py` — unaffected.
- `workflow.py` quadratic JSON optimization or `_validate()` refactoring — handled in Plan 014.

## Git workflow

- Branch: `advisor/005-workflow-and-map-correctness-hardening`
- Commit message style: Conventional Commits, e.g. `fix: enforce JSON-strict equality, nesting guards, and fallback cleanup in workflow and map`
- Do NOT push or open a PR unless the operator instructed it.

## Steps

### Step 1: Add `_json_equal()` in `workflow.py` and replace bool/int-ambiguous `==` / `in` checks

In `plugins/regrid-research/skills/property-research/scripts/workflow.py`, add an iterative or bounded `_json_equal(left: Any, right: Any) -> bool` helper (safe because callers have already checked nesting, or use an explicit stack to be 100% immune to recursion):
- `if isinstance(left, bool) or isinstance(right, bool): return type(left) is type(right) and left == right`
- `if isinstance(left, dict) and isinstance(right, dict):` same keys and every key's values are `_json_equal`
- `if isinstance(left, list) and isinstance(right, list):` same length and pairwise `_json_equal`
- Otherwise: `return bool(left == right)` (with `type(left) is type(right)` when comparing `int`/`float`? Note: in JSON, `1` and `1.0` are both numbers, while `bool` must never equal `int`/`float`; keeping `isinstance(..., bool)` strict handles `True != 1` and `False != 0` without breaking numeric comparisons).

Use `_json_equal` at:
- `workflow.py:228`: `previous is None or _json_equal(previous, candidate)`
- `workflow.py:571`: `_json_equal(current["requested"], row.get("requested"))`
- `workflow.py:575`: `all(any(_json_equal(old, new) for new in row["candidates"]) for old in current["candidates"])`
- `workflow.py:598`: `_json_equal(source["requested"], target["requested"])`

**Verify**: `.venv/bin/python -m pytest tests/test_regrid_workflow.py tests/test_regrid_workflow_composition.py` → exit 0.

### Step 2: Harden `_check_nesting()`, pre-`deepcopy` checks, and `_load_checkpoint()` in `workflow.py`

1. In `_check_nesting()` (`workflow.py:94-113`), treat `(list, tuple)` identically to `list` (traverse `tuple` items as containers, and recurse into `(dict, list, tuple)`).
2. Call `_check_nesting(...)` BEFORE `deepcopy(...)` on untrusted caller arguments:
   - `new_workflow()` (line 403): `_check_nesting(requested)` before `deepcopy(requested)`.
   - `reconcile_attempt()` (line 442): `_check_nesting(proof)` before `deepcopy(proof)`.
   - `_set_result_validated()` (line 578): `_check_nesting(row)` before `deepcopy(row)` (and before `_json_equal`).
3. In `_load_checkpoint()` (`workflow.py:644-649`), wrap `json.load(stream)` in `try/except RecursionError as exc: raise ValidationError("$: Handoff nesting exceeds checkpoint limit") from exc`.

**Verify**: `.venv/bin/python -m pytest tests/test_regrid_workflow.py tests/test_regrid_workflow_composition.py` → exit 0.

### Step 3: Clean up fallback writes and preserve `fsync` in `workflow.py` and `src/regrid/offline/map.py`

1. In `workflow.py:_write_checkpoint` (lines 620–630), inside `except OSError:` (after `os.link` fails for a non-`FileExistsError` reason):
   - First unlink `temporary` (`Path(temporary).unlink(missing_ok=True); temporary = None`) to avoid doubled peak disk usage.
   - Open `path` with `open(path, "xb")` (if `open` itself raises `FileExistsError` or `OSError`, do NOT unlink `path`).
   - Once opened, write, `handle.flush()`, and `os.fsync(handle.fileno())` inside `try / except BaseException:` that closes and calls `path.unlink(missing_ok=True)` before re-raising!
2. Apply the exact same unlink-temp-first + post-open write-failure cleanup pattern in `src/regrid/offline/map.py:_write_atomic_bytes` (lines 605–612), translating `FileExistsError` from `open(path, "xb")` to `MapError(EXISTS)` without unlinking `path`.
3. Run `.venv/bin/python scripts/sync_skill_helpers.py`.

**Verify**: `.venv/bin/python scripts/sync_skill_helpers.py --check && .venv/bin/python -m pytest tests/test_regrid_map.py tests/test_skill_helper_sync.py` → exit 0.

### Step 4: Add regression tests and run full verification

Add tests per Test Plan below, then run `make format && make check`.

**Verify**: `make check` → exit 0, all tests pass, `src/regrid/offline/map.py` coverage >= 95%, mypy 0 errors.

## Test plan

- `tests/test_regrid_workflow.py` & `tests/test_regrid_workflow_composition.py`:
  - `reuse_result` rejects `{"eq": True}` vs `{"eq": 1}` (and `False` vs `0`); `validate()` rejects conflicting candidate snapshots differing between `bool` and `0`/`1`; `set_result()` rejects changing `requested` or candidate `facts` from `1` to `True`.
  - Deeply nested (`>100`) `requested` in `new_workflow()`, `proof` in `reconcile_attempt()`, `row` in `set_result()`, 150-deep `tuple` in `facts`, and deeply nested JSON file in `load_checkpoint()` all raise `ValidationError` (never `RecursionError`).
  - Mocked `os.link` raising `OSError(errno.EXDEV, ...)` + mocked write failure after `open(path, "xb")` leaves no partial file at `path`; mocked `os.link` failure + write success calls `os.fsync` and removes temp file.
- `tests/test_regrid_map.py`:
  - Mocked `os.link` raising `OSError` + write failure during `open(path, "xb")` cleans up `path` (does not leave truncated file), while `FileExistsError` on `open(path, "xb")` raises `MapError(EXISTS)` and preserves the pre-existing file untouched.
- Verification: `.venv/bin/python -m pytest tests/test_regrid_workflow.py tests/test_regrid_workflow_composition.py tests/test_regrid_map.py tests/test_skill_helper_sync.py` → all pass.

## Done criteria

- [ ] `make check` exits 0
- [ ] `.venv/bin/python scripts/sync_skill_helpers.py --check` exits 0
- [ ] All regression tests for bool/int equality, pre-`deepcopy` nesting/tuples/`json.load`, and fallback cleanup/`fsync` pass
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row for Plan 005 updated

## STOP conditions

Stop and report back (do not improvise) if:
- Any `open(path, "xb")` error-cleanup branch could unlink a pre-existing file when `FileExistsError` occurs (verify cleanup only runs AFTER `open(path, "xb")` returns a handle).
- `src/regrid/offline/map.py` coverage drops below 95% due to an untested fallback branch.
- A step's verification fails twice after a reasonable fix attempt.

## Maintenance notes

- Plan 014 builds on this plan to eliminate quadratic JSON dumps and decompose `_validate()` in `workflow.py`.
- Reviewers should inspect the `open(path, "xb")` cleanup block carefully to confirm `FileExistsError` is caught around `open()` itself before the cleanup `try:` begins.
