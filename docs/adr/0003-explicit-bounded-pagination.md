# 0003: Explicit Bounded Cursor Pagination Separate from Single-Request Methods

- **Status:** Accepted
- **Date:** 2026-11-29 (CLI `--max-records` in `e72fd20`, `2026-11-19`; SDK `regrid.paging` in `e8631b1`, `2026-11-29`; row-budget hardening in `931f1d8`, `2026-12-13`)

## Context

Regrid bills by returned parcel records and requests. Live verification (`2026-11-19`) showed that without `offset_id`, `/parcels/point` and `/parcels/area` return page 1 in spatial order rather than ascending ID order (causing cursor skips or duplicates), whereas any request with `offset_id` returns features with `id > offset_id` in strictly ascending ID order (exclusive cursor). Silent auto-pagination or retries inside basic client methods would risk unexpected billing.

## Decision

Keep single-request client methods strictly single-request, and isolate bounded cursor pagination in `src/regrid/paging.py`:

- `RegridClient` and `TypedRegridClient` single-request methods (`point`, `area`, `query`, etc.) never auto-paginate, never auto-retry, and never follow redirects (`follow_redirects=False`).
- Explicit opt-in bounded paging lives in `paged_search()`, `paged_search_typed()`, `partial_paged_result()`, and `PagingError`, shared by CLI `--max-records`.
- Paging starts at `offset_id=0`, validates incompatible options (`return_count`, `return_parcels=False`, `offset_id`, `fields[...][order]`, POST `point`, limit bounds) before page 1 is sent, and caps requests at `ceil(max_records / limit)`.
- Every returned parcel row counts against `max_records` before deduplication. Numeric cursor IDs (int or ASCII digits) deduplicate by numeric value while retaining the first representation.
- Paging stops with `complete: false` (never skipping silently) on missing continuation lists, provider over-returns (`len(page) > requested_limit`), record budget exhaustion (`record budget reached`), non-ascending cursor IDs, missing or out-of-range (`> MAX_OFFSET_ID`) cursors, or repeat-only pages. `paged_search_typed` validates each raw page before merging or updating `progress`.

## Consequences

- **Positive:** Predictable upper bounds on request and record spend, single shared paging implementation between SDK and CLI, and recoverable partial results via `progress` / `partial_paged_result()`.
- **Negative:** Callers wanting multi-page results must explicitly supply `max_records` and `limit` and handle `complete: false` outcomes.

## References

- [docs/proposals/017-sdk-bounded-pager.md](../proposals/017-sdk-bounded-pager.md)
- [docs/architecture.md](../architecture.md#request-and-response-flow)
- `src/regrid/paging.py`, `src/regrid/cli.py`
