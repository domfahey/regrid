# Plan 003: Reject `return_parcels=False` before billing in CLI `--max-records` paging

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat d891122..HEAD -- src/regrid/cli.py tests/test_cli_paging.py`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P1
- **Effort**: S
- **Risk**: LOW
- **Depends on**: none
- **Category**: bug
- **Planned at**: commit `d891122`, 2026-11-29

## Why this matters

CLI `--max-records` paging on `point`, `area`, and `query` relies on parcel feature IDs as `offset_id` cursors. Today, `_validate_paging()` rejects `return_count` before sending page 1, but allows `return_parcels=False`. When a user runs `regrid point|area|query --max-records N --options '{"limit": K, "return_parcels": false, ...}'`, the CLI bills page 1, converts the omitted `"parcels"` key to `[]`, stops after one page, fabricates an empty `"parcels": {"type": "FeatureCollection", "features": []}`, and falsely prints `"complete": true` with exit code `0`.

## Current state

- Relevant files:
  - `src/regrid/cli.py` — `_validate_paging()` (lines 388–406) performs pre-flight validation before page 1 is sent; `_parse_page()` (lines 286–296) and `_paged_result()` (lines 545–564) assume parcel features drive pagination.
  - `tests/test_cli_paging.py` — existing mocked paging tests (`return_count` conflict, `offset_id` conflict, ordering, deduplication, partial failures).

Excerpt from `d891122`:

```python
# src/regrid/cli.py:388-406
def _validate_paging(
    client: RegridClient, command: str, args: dict[str, Any], options: dict[str, Any]
) -> None:
    """Run page 2's validation up front so it cannot fail after page 1 is billed."""
    if "paging" in options:
        raise _PagingError("Invalid Regrid request parameters")
    if options.get("return_count"):
        raise _PagingError("--max-records conflicts with return_count")
    try:
        validate_limit(options.get("limit"), client.max_limit)
    except ValueError as exc:
        raise _PagingError(_error_message(exc, os_error="", type_error="")) from None
    if command == "query":
        try:
            client.validate_query(**args, paging=True, **options)
        except QueryPagingError:
            raise _PagingError("--max-records is incompatible with these query filters") from None
        except ValueError as exc:
            raise _PagingError(_error_message(exc, os_error="", type_error="")) from None
```

- Repo conventions:
  - `_PagingError` messages must be fixed, credential-free strings printed as `regrid: <message>` on stderr followed by `regrid: requests made: 0` with exit code `1`.
  - Check options before making any API request (`AGENTS.md:32`).
  - Maintain >= 95% combined line and branch coverage on `src/regrid/cli.py`.

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Focused tests | `.venv/bin/python -m pytest tests/test_cli_paging.py` | exit 0, all pass |
| Format | `make format` | exit 0 |
| Full check | `make check` | exit 0, lint + format + mypy + pytest + per-module >= 95% pass |

## Scope

**In scope** (the only files you should modify):
- `src/regrid/cli.py`
- `tests/test_cli_paging.py`
- `README.md` (optional 1-line note next to the `return_count` rejection at line 121 if appropriate; keep concise)

**Out of scope** (do NOT touch):
- `src/regrid/requests.py` / `src/regrid/endpoints.py` — `return_parcels=False` remains valid for non-paged single-request calls.
- `plugins/regrid-research/` — plugin docs do not suggest combining `--max-records` with `return_parcels=false`.

## Git workflow

- Branch: `advisor/003-cli-paging-reject-return-parcels-false`
- Commit message style: Conventional Commits, e.g. `fix: reject return_parcels=false before billing in CLI --max-records paging`
- Do NOT push or open a PR unless the operator instructed it.

## Steps

### Step 1: Reject `return_parcels=False` in `_validate_paging()`

In `src/regrid/cli.py:394-396`, right after the `if options.get("return_count"):` check, add:

```python
    if options.get("return_parcels") is False:
        raise _PagingError("--max-records conflicts with return_parcels=false")
```

Note: use `is False` (not `not options.get("return_parcels")`) so omitting `return_parcels` (`None`) continues to work (default is `True`), non-boolean values like `0` or `""` still hit normal strict request validation, and explicit `False` fails immediately with 0 requests before printing `regrid: up to ... requests`.

**Verify**: `.venv/bin/python -m pytest tests/test_cli_paging.py` → exit 0, all existing tests pass.

### Step 2: Update `README.md` note (1 clause)

At `README.md:121`, update `"A truthy return_count is rejected with --max-records."` to `"A truthy return_count or return_parcels=false is rejected with --max-records."`.

**Verify**: `git diff README.md` → single-line update only.

### Step 3: Add regression tests in `tests/test_cli_paging.py`

Add parametrized tests across `point`, `area`, and `query` with `--max-records 10 --options '{"limit": 5, "return_parcels": false}'`, asserting exit code `1`, `"--max-records conflicts with return_parcels=false"` in stderr, `"regrid: requests made: 0"` as the last stderr line, empty stdout, and `0` transport calls. Also verify `--options '{"limit": 5, "return_parcels": true}'` continues to page normally.

**Verify**: `make format && make check` → exit 0, all tests pass, `src/regrid/cli.py` coverage >= 95%.

## Test plan

- File: `tests/test_cli_paging.py`, modeled after the existing `return_count` conflict test in that file.
- Cases: `point`, `area`, and `query` with `return_parcels=false` (exit 1, 0 requests, empty stdout); `point` with `return_parcels=true` (exit 0, normal paging).
- Verification: `.venv/bin/python -m pytest tests/test_cli_paging.py` → all pass, including >= 4 new test cases.

## Done criteria

- [ ] `make check` exits 0
- [ ] `regrid point|area|query --max-records ... --options '{"limit": 5, "return_parcels": false}'` fails with exit 1 and 0 requests made
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row for Plan 003 updated

## STOP conditions

Stop and report back (do not improvise) if:
- `src/regrid/cli.py:388-406` does not match the "Current state" excerpt.
- Any existing test in `tests/test_cli_paging.py` or `tests/test_cli_docs.py` expects `return_parcels=false` to succeed with `--max-records`.
- A step's verification fails twice after a reasonable fix attempt.

## Maintenance notes

- If Plan 017 extracts `_paged_search` into an SDK helper, carry this `return_parcels is False` pre-flight check into the shared paging validator.
- Verify in review that `is False` (not falsiness) is used so omitted `return_parcels` still defaults to `True`.
