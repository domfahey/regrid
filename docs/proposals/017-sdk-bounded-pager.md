# Design Record 017: Opt-in SDK Bounded Pager (`regrid.paging`) and `TypedRegridClient` Property Parity

- **Status**: Approved and implemented (Plan 017, Phase A + Phase B)
- **Scope**: US parcel search pagination (`point` GET, `area`, `query`) and `TypedRegridClient` parity

## 1. Decision Summary

| Topic | Options Considered | Decision | Rationale |
| --- | --- | --- | --- |
| Public API shape | A) `regrid.paging.paged_search` / `paged_search_typed` module functions<br>B) `RegridClient.paginate_*` methods | **A (`regrid.paging`)** | Keeps `RegridClient` and `TypedRegridClient` endpoint methods strictly single-request; avoids growing client method surfaces and mirrors `regrid.grids` / `regrid.catalog` separation. |
| Return shape | A) Merged `dict` (`pages`, `complete`) / `ParcelResponse`<br>B) New wrapper dataclass | **A (merged dict / `ParcelResponse`)** | Preserves 100% compatibility with existing CLI JSON envelopes, `response_pages`/`response_complete` collision handling, and `ParcelResponse` (`extra="allow"`). |
| Mid-stream partial recovery | A) `progress: dict` updated per page + credential-free `PagingError` / `RegridError`<br>B) Custom exception wrapping raw HTTP errors | **A (`progress` dict + `PagingError`)** | Zero risk of wrapping raw `httpx.HTTPError` or leaking `REGRID_TOKEN`; cleanly powers both CLI partial stdout dumps and SDK recovery. |
| Operational notes | A) Optional `on_note: Callable[[str], None] \| None = None`<br>B) Unconditional stderr printing | **A (`on_note`, silent default)** | SDK callers stay silent by default while `cli.py` injects `regrid: ...` stderr printing. |
| `TypedRegridClient` parity | Expose read-only `request_count`, `base_url`, `tiles_base_url`, `timeout` | **Expose all 4 as `@property`** | Matches `RegridClient` inspection surface; `default_limit` and `max_limit` remain on `.raw` unless promoted later. |

## 2. Finalized Public Signatures

### `src/regrid/paging.py` (re-exported from `regrid`)

```python
class PagingError(ValueError):
    """Fixed, credential-free paging usage or page-shape error (optional `code` via `PAGING_ERR_*`)."""

    code: str | None

    def __init__(self, message: str, *, code: str | None = None) -> None: ...


def partial_paged_result(
    progress: Mapping[str, Any],
    *,
    on_note: Callable[[str], None] | None = None,
) -> dict[str, Any]: ...


def paged_search(
    client: RegridClient,
    operation: Literal["point", "area", "query"],
    *,
    max_records: int,
    limit: int,
    args: Mapping[str, Any] | None = None,
    options: Mapping[str, Any] | None = None,
    progress: dict[str, Any] | None = None,
    on_note: Callable[[str], None] | None = None,
) -> dict[str, Any]: ...


def paged_search_typed(
    client: TypedRegridClient,
    operation: Literal["point", "area", "query"],
    *,
    max_records: int,
    limit: int,
    args: Mapping[str, Any] | None = None,
    options: Mapping[str, Any] | None = None,
    progress: dict[str, Any] | None = None,
    on_note: Callable[[str], None] | None = None,
) -> ParcelResponse: ...
```

- Single-request methods (`RegridClient.point()`, `area()`, `query()`, and their `TypedRegridClient` counterparts) NEVER auto-paginate.
- `max_records` and `limit` are mandatory keyword-only integers (`type(v) is int and v >= 1`, rejecting `bool`).
- `paged_search_typed` calls `_paged_search(client.raw, ..., typed=True)`, validating each raw page via `_validate(ParcelResponse, ...)` before merging or updating `progress`, and re-validates the final merged `ParcelResponse` (converting `ValidationError` and `RecursionError` outside the `except` block into sanitized `RegridDecodeError("Regrid response failed schema validation")`).

### `TypedRegridClient` Property Parity (`src/regrid/typed.py`)

Read-only `@property` accessors delegating to `self.raw`:
- `request_count -> int`
- `base_url -> str`
- `tiles_base_url -> str`
- `timeout -> float`

Assigning any of these attributes raises `AttributeError`.

## 3. Pre-Billing Guards, Cursor Rules, and Mid-Stream Recovery

All guards execute before page 1 is sent (`client.request_count == 0` on failure):
1. `operation` must be `"point"`, `"area"`, or `"query"`.
2. `max_records` and `limit` must be positive `int` (non-`bool`).
3. If `options` includes `"limit"`, it must be an `int` equal to `limit`; `args` and `options` keys cannot overlap.
4. `POST` `point` searches (`method="POST"` in `args` or `options`) are rejected.
5. `offset_id`, `paging`, `return_count=True`, and `return_parcels=False` are rejected.
6. `validate_limit(limit, client.max_limit)` runs up front; for `"query"`, `client.validate_query(..., paging=True, ...)` rejects incompatible `order` filters (`QueryPagingError` -> `PagingError`) and invalid fields/options.

During execution:
- Page 1 starts at `offset_id=0` so `point`, `area`, and `query` return ascending `id` order; requests are capped at `ceil(max_records / limit)`, with each page's `limit` capped to `min(limit, remaining)`.
- `_parse_page`, `_copy_first_page`, `_merge_page`, `_in_cursor_order`, `_drop_trimmed_siblings`, and `_paged_result` preserve deduplication, sibling collection merging/trimming (`ll_uuid` / `ll_uuids`), and `pages`/`complete`/`response_pages`/`response_complete` collision notes.
- After each page is processed, `progress` (when supplied) is updated in-place with `merged`, `features`, and `pages`. On any mid-stream `RegridError` or `PagingError`, callers can recover already-billed pages from `progress` without exposing tokens or upstream HTTP bodies.

## 4. CLI Delegation Map (`src/regrid/cli.py`)

- `cli.py` imports `PagingError`, `paged_search`, and `partial_paged_result` directly from `regrid.paging`; `cli._paged_search` delegates to `paged_search(..., on_note=_cli_paging_note)` printing `regrid: <msg>` to stderr.
- `cli.py` maps SDK `PagingError.code` values (`PAGING_ERR_*`) via `_CLI_PAGING_MESSAGES` to preserve exact existing `--max-records` stderr strings and exit status `1`.
- On mid-stream `RegridError` or `PagingError`, `cli.py` calls public `partial_paged_result(progress, on_note=_cli_paging_note)` to print the partial JSON envelope before reporting the sanitized error and `regrid: requests made: N`.

## 5. Coverage & Compatibility Assessment

- Extracting paging out of `src/regrid/cli.py` reduces `cli.py` by ~270 LOC and eliminates duplicated paging logic.
- Both `src/regrid/paging.py` and `src/regrid/cli.py` retain >= 95% combined line and branch coverage via `tests/test_paging.py` and `tests/test_cli_paging.py`.
- `README.md` documents `paged_search` and `paged_search_typed` outside `## Methods` so `tests/test_cli_docs.py::test_readme_methods_match_client_signatures` remains valid.
