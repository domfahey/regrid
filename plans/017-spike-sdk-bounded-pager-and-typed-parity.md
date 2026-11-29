# Plan 017: [Design/Spike] Opt-in bounded SDK pagination module and `TypedRegridClient` property parity

> **Executor instructions**: This is a **design/spike plan**, not a blind
> implementation ticket. Produce the written design decision doc and prototype
> interface/tests as specified below, and STOP for maintainer sign-off before
> shipping breaking or public API surface changes unless the operator
> explicitly instructs full implementation. Run every verification command
> before moving on. When done, update the status row for this plan in
> `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat d891122..HEAD -- src/regrid/cli.py src/regrid/typed.py src/regrid/client.py src/regrid/__init__.py architecture.md`
> Note: Plans `003` and `015` modify `src/regrid/cli.py` paging. Re-read `src/regrid/cli.py:282-566` after those plans land before designing the extraction.

## Status

- **Priority**: P3
- **Effort**: M
- **Risk**: MED
- **Depends on**: `plans/003-cli-paging-reject-return-parcels-false.md`, `plans/015-sdk-cli-map-performance-cleanups.md`
- **Category**: direction
- **Planned at**: commit `d891122`, 2026-11-29

## Why this matters

`src/regrid/cli.py` (`:282-566`, ~284 LOC) contains battle-tested, live-verified bounded pagination (`_paged_search`, `_validate_paging`, `_in_cursor_order`, `_merge_page`, `_drop_trimmed_siblings`, `offset_id=0` id-ordered start, exclusive cursor progression, sibling `ll_uuid` trimming, and `return_parcels=False` rejection after Plan 003). Meanwhile, the Python SDK already exports `QueryPagingError` (`src/regrid/__init__.py`) and `validate_query(..., paging=True)`, yet Python SDK consumers have no opt-in bounded pagination API and must re-implement all cursor/dedup/trimming logic from scratch.

Separately, `TypedRegridClient` (`src/regrid/typed.py:48-85`) wraps `self.raw: RegridClient` and documents shared lifetime/transport, but lacks the read-only properties exposed on `RegridClient` (`request_count`, `base_url`, `tiles_base_url`, `timeout` at `src/regrid/client.py:77,85-98`), forcing callers to reach through `.raw` for basic request accounting and inspection.

Extracting an explicit opt-in `regrid.paging` module (keeping `point()`, `area()`, and `query()` strictly single-request) also naturally resolves `cli.py`'s size (~957 LOC) by delegating `_paged_search` to the SDK rather than doing a throwaway CLI-only module split.

## Current state

- Relevant files:
  - `src/regrid/cli.py:282-566` — complete CLI bounded paging implementation and error/progress handling.
  - `src/regrid/typed.py:48-85` — `TypedRegridClient` constructor and context manager; missing read-only delegating properties.
  - `src/regrid/client.py:72-103` — `RegridClient.request_count`, `base_url`, `tiles_base_url`, `timeout`.
  - `src/regrid/__init__.py` — public SDK exports.
  - `architecture.md` — documents the non-negotiable invariant: single-request endpoint methods do NOT auto-paginate, and pagination must always be bounded and explicit.

Excerpts from `d891122`:

```python
# src/regrid/cli.py:465-496
    if total < 1 or type(limit) is not int or limit < 1:
        raise _PagingError(
            "--max-records requires a positive count and an integer limit in --options"
        )
    if command == "point" and args.get("method") == "POST":
        raise _PagingError("--max-records is not supported for POST point searches")
    if "offset_id" in options:
        raise _PagingError("--max-records conflicts with offset_id")
    _validate_paging(client, command, args, options)
    # Verified live: without offset_id, point and area return page 1 in spatial (not id) order,
    # while any request with offset_id returns features with id > offset_id in ascending id
    # order (query is id-ordered either way). So page 1 starts at offset_id=0: every page is
    # id-ordered, the cursor (last id) skips nothing, and each full page adds limit new records,
    # so the worst case is ceil(total / limit) requests.
    requests_cap = -(-total // limit)
```

```python
# src/regrid/typed.py:48-85
class TypedRegridClient:
    def __init__(self, ...):
        self.raw = RegridClient(...)

    def __enter__(self) -> TypedRegridClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the shared typed/raw HTTP transport."""
        self.raw.close()
```

```python
# src/regrid/client.py:77, 85-98
        self.request_count = 0
...
    @property
    def base_url(self) -> str:
        """Configured API base URL."""
        return self._base_url

    @property
    def tiles_base_url(self) -> str:
        """Configured tileserver base URL."""
        return self._tiles_base_url

    @property
    def timeout(self) -> float:
        """Configured request timeout in seconds."""
        return self._timeout
```

- Documented design constraints (from `AGENTS.md` and `architecture.md`):
  - US parcel endpoints only (do not add Canadian-specific paging extensions or Global/Batch APIs).
  - Never add implicit/automatic pagination to `RegridClient.point()`, `area()`, `query()`, or `TypedRegridClient` equivalents.
  - Preserve bounded requests, zero token leakage, and exact CLI stderr/JSON compatibility (`pages`, `complete`, `response_pages`/`response_complete` collision handling, partial-progress dump on mid-stream failure).
  - Maintain >= 95% per-module line + branch coverage on every module in `src/regrid/`.

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Inspect existing paging tests | `.venv/bin/python -m pytest tests/test_cli_paging.py tests/test_typed_client.py` | exit 0, all pass |
| Typecheck (during/after implementation phase) | `make typecheck` | exit 0 |
| Full check (if approved to implement) | `make format && make check` | exit 0 |

## Scope

**In scope for the spike (Phase A — design deliverable)**:
- Create `docs/proposals/017-sdk-bounded-pager.md` containing:
  1. Proposed public API for `regrid.paging` (or `RegridClient.paginate_*` — compare both and recommend one): mandatory keyword-only `max_records: int` and `limit: int`, supported endpoints (`point` GET, `area`, `query`), return object shape (raw dict vs dataclass with `.response`, `.pages`, `.complete`, `.notes`), and optional `TypedRegridClient` wrapper returning `ParcelSearchResponse`.
  2. Mid-stream failure contract: how partial pages already fetched (and paid for!) are exposed to SDK callers (e.g., `RegridPagingInterruptedError` carrying `.partial_response`, `.pages`, `.cause_status` — without leaking tokens or raw `httpx` errors) vs optional `on_page` callback / progress dict.
  3. Exact migration map showing how `src/regrid/cli.py:_paged_search` delegates to the new SDK helper with zero CLI JSON or stderr regressions (including `regrid: up to N requests...`, `regrid: paging stopped:...`, and `regrid: paging note:...`).
  4. `TypedRegridClient` property parity spec: read-only properties `request_count`, `base_url`, `tiles_base_url`, `timeout` (and check whether `default_limit` / `max_limit` should also be exposed).
  5. Coverage and backward-compatibility impact assessment (confirming `src/regrid/paging.py` can cleanly hit >= 95% branch coverage).

**In scope ONLY after explicit maintainer approval of the design (Phase B)**:
- `src/regrid/paging.py` (create)
- `src/regrid/cli.py`, `src/regrid/typed.py`, `src/regrid/__init__.py`
- `tests/test_paging.py` (create), `tests/test_typed_client.py`, `tests/test_cli_paging.py`
- `README.md`, `architecture.md`, `changelog.md`

**Out of scope** (do NOT touch):
- `src/regrid/client.py` single-request semantics (no auto-pagination on `point()`/`area()`/`query()`).
- `plugins/regrid-research/` skills or helper scripts (plugin continues to use CLI `--max-records` or MCP explicit paging).
- Regrid Batch Processing API or Canadian-route extensions.

## Git workflow

- Branch: `advisor/017-spike-sdk-bounded-pager`
- Phase A commit: `docs: add design proposal for opt-in SDK bounded pager and TypedRegridClient parity`
- Do NOT proceed to Phase B implementation without explicit maintainer sign-off on the open API decisions in the proposal.
- Do NOT push or open a PR unless instructed.

## Steps

### Step 1: Inventory every edge case in `src/regrid/cli.py` paging and `tests/test_cli_paging.py`

Read `src/regrid/cli.py:282-566` and `tests/test_cli_paging.py` in full. List every invariant that the CLI currently enforces:
- Pre-billing rejections (`total < 1`, non-int/non-positive `limit`, `POST point`, `offset_id` conflict, `return_count=True`, `return_parcels=False`, invalid `fields` / `validate_query(..., paging=True)`).
- Page merging (`_copy_first_page`, `_merge_page`, sibling collections like `zoning`/`buildings`/`addresses`/`enhanced_ownership`, `seen` dedup, `_drop_trimmed_siblings`).
- Ordering & stopping (`offset_id=0` start, `_in_cursor_order`, non-advancing cursor, missing numeric cursor, short page `< page_options["limit"]`).
- Output envelope (`pages`, `complete`, `response_pages`/`response_complete` collision handling, stderr notes, partial dump on mid-stream error).

**Verify**: `.venv/bin/python -m pytest tests/test_cli_paging.py tests/test_typed_client.py` → exit 0 (confirms live baseline).

### Step 2: Draft `docs/proposals/017-sdk-bounded-pager.md`

Write a concise, decision-oriented proposal (~100–200 lines) covering:
1. API shape comparison (`regrid.paging.paged_search(client, ...)` function vs `client.paged_point/paged_area/paged_query` methods) with a clear recommendation and rationale.
2. Exact type signatures (including `TypedRegridClient` parity: `request_count`, `base_url`, `tiles_base_url`, `timeout`).
3. Structured mid-stream partial-result exception vs callback design (preserving credential redaction — never wrapping raw `httpx.HTTPError`).
4. Explicit decision table for the maintainer (3–4 yes/no or A/B choices needed before Phase B).
5. Concrete file-by-file Phase B implementation checklist and test matrix.

**Verify**: `test -s docs/proposals/017-sdk-bounded-pager.md && git status --short` → proposal file exists and is non-empty; zero source files under `src/` or `tests/` modified during Phase A.

### Step 3: Present proposal and STOP for maintainer decision

Summarize the recommended API and the 3–4 decision questions for the maintainer. Do NOT edit `src/` until approved.

**Verify**: `make check` → exit 0 (working tree remains clean on `src/` and `tests/`).

## Test plan

- **Phase A (spike)**: no code tests added; existing `tests/test_cli_paging.py` and `tests/test_typed_client.py` verified passing as baseline.
- **Phase B (post-approval)**:
  - `tests/test_paging.py` (modeled on `tests/test_cli_paging.py` using `httpx.MockTransport`): every pre-billing guard, multi-page merge, sibling trimming, cursor ordering stop, mid-stream error with partial results, and typed wrapper.
  - `tests/test_typed_client.py`: assert `typed.request_count`, `typed.base_url`, `typed.tiles_base_url`, `typed.timeout` mirror `typed.raw` and are read-only (`pytest.raises(AttributeError)` on assignment).
  - `tests/test_cli_paging.py`: all existing CLI paging tests continue to pass unchanged after delegating `_paged_search` to `regrid.paging`.

## Done criteria

- [ ] `docs/proposals/017-sdk-bounded-pager.md` exists and covers API shape, partial-result error contract, CLI delegation map, `TypedRegridClient` parity, and explicit maintainer decision questions
- [ ] Every invariant from `src/regrid/cli.py:282-566` is accounted for in the proposal
- [ ] `make check` exits 0
- [ ] No files outside Phase A in-scope list are modified (`git status`) unless Phase B was explicitly approved
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report back (do not improvise) if:
- `src/regrid/cli.py` paging was already refactored into another module since `d891122`.
- You are tempted to implement Phase B (`src/regrid/paging.py` or `src/regrid/typed.py`) without explicit maintainer approval of the design choices — STOP after Step 3 instead.
- Any proposed API would require automatic pagination on existing single-request methods (`point`, `area`, `query`) or violate US-only scope.

## Maintenance notes

- If the maintainer approves `TypedRegridClient` property parity (`request_count`, `base_url`, `tiles_base_url`, `timeout`) independently of `regrid.paging`, that subset is a trivial standalone PR (~25 LOC + tests) that can ship immediately.
- Once `regrid.paging` lands, update `architecture.md` to document the explicit opt-in paging boundary alongside single-request transport methods.
