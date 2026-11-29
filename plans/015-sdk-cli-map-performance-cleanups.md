# Plan 015: SDK, CLI, and map performance cleanups (`SchemaResponse` cache, `_paged_search` slicing, `_geometry` double JSON, `map.py` ring-area reuse)

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat d891122..HEAD -- src/regrid/models.py src/regrid/cli.py src/regrid/endpoints.py src/regrid/offline/map.py`
> If any in-scope file changed since this plan was written (note Plans 003 and 005 touch `cli.py` and `map.py`), compare the "Current state" excerpts against the live code before proceeding; on an unexpected mismatch, treat it as a STOP condition.

## Status

- **Priority**: P3
- **Effort**: S
- **Risk**: LOW
- **Depends on**: `plans/003-cli-paging-reject-return-parcels-false.md`, `plans/005-workflow-and-map-correctness-hardening.md`
- **Category**: perf
- **Planned at**: commit `d891122`, 2026-11-29

## Why this matters

Four small algorithmic/redundant-work hotspots add avoidable CPU overhead on large responses and multi-page searches:
1. `src/regrid/models.py:381-399`: `SchemaResponse.field_definitions` runs `SchemaField.model_validate` across all ~169 fields during `validate_direct_fields` and discards the result, then re-validates all ~169 fields again on EVERY property read (`schema.field_definitions[name]`).
2. `src/regrid/cli.py:511-512`: `_paged_search()` slices and shallow-copies the entire accumulated `features` list twice (`features[:total]`) on every page even when `len(features) <= total` (O(N² / limit)).
3. `src/regrid/endpoints.py:84-97`: `_geometry()` runs recursive `_plain_json(value)` even right after `json.loads()` already returned plain dicts/lists, and `GeometryInput` serializes the geometry via `json.dumps` only for `GET` callers (`endpoints.py:160,191,300`) to serialize it a second time.
4. `src/regrid/offline/map.py:172-196,667-679`: `prune_geometry()` computes spherical `_ring_area_m2()` for every outer ring and hole and discards the areas, then `render()` immediately calls `area_check()` -> `geometry_area_sqft()` to recompute the exact same spherical trigonometry a second time (and `address-map --neighbours` does a third pass via `check_mappable`).

## Current state

- Relevant files:
  - `src/regrid/models.py:376-400` (`SchemaResponse`).
  - `src/regrid/cli.py:509-529` (`_paged_search`).
  - `src/regrid/endpoints.py:84-97,158-161,189-192,299-301` (`_geometry` and callers).
  - `src/regrid/offline/map.py:172-245,615-680` (`prune_geometry`, `area_check`, `_check_and_prune`, `render`).

Excerpts from `d891122`:

```python
# src/regrid/models.py:376-400
class SchemaResponse(RegridModel):
    """Schema envelopes and direct schema maps both retain their original keys."""

    schema_: dict[str, SchemaField] | None = Field(default=None, alias="schema")

    @property
    def field_definitions(self) -> dict[str, SchemaField]:
        if self.schema_ is not None:
            return self.schema_
        return {
            key: SchemaField.model_validate(value)
            for key, value in (self.model_extra or {}).items()
            if isinstance(value, dict)
        }

    @model_validator(mode="after")
    def validate_direct_fields(self) -> SchemaResponse:
        self.field_definitions
        return self
```

```python
# src/regrid/cli.py:509-513
        features.extend(new)
        ordered = _in_cursor_order(page, cursor)
        _drop_trimmed_siblings(merged, features[:total], features[total:])
        state.update(merged=merged, features=features[:total], pages=pages)
```

```python
# src/regrid/endpoints.py:84-96
def _geometry(value: Mapping[str, Any] | str) -> dict[str, Any]:
    if isinstance(value, str):
        valid = True
        try:
            value = json.loads(value)
        except (ValueError, TypeError, RecursionError):
            valid = False
        # Raise outside the except block: __context__ would retain the raw input.
        if not valid:
            raise ValueError("Invalid Regrid GeoJSON request")
    if isinstance(value, Mapping):
        value = _plain_json(value)
    return safe_validate(GeometryInput, {"geojson": value}).geojson
```

- Repo conventions:
  - Preserve `SchemaResponse.to_dict()` and `model_extra` untouched.
  - Preserve sanitized `ValueError` (no raw GeoJSON in error message or `__context__`) in `endpoints._geometry()`.
  - Edit ONLY `src/regrid/offline/map.py` and run `.venv/bin/python scripts/sync_skill_helpers.py` so the skill copy stays identical.
  - Keep every module in `src/regrid/` >= 95% combined line + branch coverage (`make check`).

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Sync offline helper | `.venv/bin/python scripts/sync_skill_helpers.py` | exit 0 |
| Focused tests | `.venv/bin/python -m pytest tests/test_complete_models.py tests/test_cli_paging.py tests/test_endpoints.py tests/test_regrid_map.py tests/test_skill_helper_sync.py` | exit 0, all pass |
| Format & full check | `make format && make check` | exit 0 |

## Scope

**In scope** (the only files you should modify):
- `src/regrid/models.py`
- `src/regrid/cli.py`
- `src/regrid/endpoints.py`
- `src/regrid/offline/map.py`
- `plugins/regrid-research/skills/property-research/scripts/map.py` (via `sync_skill_helpers.py` ONLY)
- `tests/test_complete_models.py`
- `tests/test_cli_paging.py`
- `tests/test_endpoints.py`
- `tests/test_regrid_map.py`

**Out of scope** (do NOT touch):
- `ParcelProperties.typed_fields` in `src/regrid/models.py` — intentionally validates lazily on access because `properties.fields` is a mutable dict (`architecture.md:74`).
- `src/regrid/offline/freshness.py` — `<1 ms` scan; intentionally not indexed.

## Git workflow

- Branch: `advisor/015-sdk-cli-map-performance-cleanups`
- Commit message style: Conventional Commits, e.g. `perf: cache SchemaResponse field_definitions, trim paging slices, and reuse map ring areas`
- Do NOT push or open a PR unless the operator instructed it.

## Steps

### Step 1: Cache direct-map `SchemaResponse.field_definitions` in a `PrivateAttr`

In `src/regrid/models.py:376-400`:
- Add `_direct_fields: dict[str, SchemaField] = PrivateAttr(default_factory=dict)` (import `PrivateAttr` from `pydantic`).
- In `validate_direct_fields(self)`, when `self.schema_ is None`, populate `self._direct_fields = {key: SchemaField.model_validate(value) for key, value in (self.model_extra or {}).items() if isinstance(value, dict)}`.
- In `field_definitions`, return `self.schema_` if `self.schema_ is not None` else `dict(self._direct_fields)` (or `self._direct_fields`; returning `self._direct_fields` matches `self.schema_`, and returning a shallow copy or `MappingProxyType` avoids mutation — keep return type `dict[str, SchemaField]` so mypy and callers stay 100% compatible, e.g. `dict(self._direct_fields)` copies only the top-level dict without re-running 169 Pydantic validations!).

**Verify**: `.venv/bin/python -m pytest tests/test_complete_models.py tests/test_models.py` → exit 0.

### Step 2: Eliminate redundant per-page list slicing in `src/regrid/cli.py:_paged_search`

At `src/regrid/cli.py:509-513`:

```python
        features.extend(new)
        ordered = _in_cursor_order(page, cursor)
        if len(features) > total:
            trimmed = features[total:]
            del features[total:]
            _drop_trimmed_siblings(merged, features, trimmed)
        state.update(merged=merged, features=features, pages=pages)
```

And at line 529, `return _paged_result(merged, features, pages, complete)` (since `features` is already capped to `total`).

**Verify**: `.venv/bin/python -m pytest tests/test_cli_paging.py` → exit 0.

### Step 3: Skip redundant `_plain_json` on `str` inputs in `src/regrid/endpoints.py:_geometry`

In `src/regrid/endpoints.py:84-96`: when `isinstance(value, str)`, `json.loads()` already yields plain Python dicts/lists/primitives, so use `elif isinstance(value, Mapping): value = _plain_json(value)` instead of `if isinstance(value, Mapping):`. (Preserve the exact sanitized `ValueError` and `safe_validate(GeometryInput, ...)` checks, including Plan 001's UTF-8 surrogate check if landed.)

**Verify**: `.venv/bin/python -m pytest tests/test_endpoints.py tests/test_requests.py tests/test_api_contract.py` → exit 0.

### Step 4: Reuse ring areas from `prune_geometry()` in `src/regrid/offline/map.py`

Add internal `_prune_geometry_with_area(geometry: object) -> tuple[dict, list[str], float]` in `src/regrid/offline/map.py` that sums `outer_area - sum(hole_areas)` while pruning degenerate rings (`_ring_area_m2` called ONCE per ring instead of twice). Keep `prune_geometry(geometry)` returning `(pruned, warnings)` unchanged for public compatibility. Have `_check_and_prune` (or an internal helper used by `render()`) pass `computed_sqft=area_m2 * SQFT_PER_SQM` into `area_check(feature, ..., computed_sqft=...)` (default `None` so external callers of `area_check(feature)` keep identical behavior!). Run `.venv/bin/python scripts/sync_skill_helpers.py`.

**Verify**: `.venv/bin/python scripts/sync_skill_helpers.py --check && .venv/bin/python -m pytest tests/test_regrid_map.py tests/test_skill_helper_sync.py` → exit 0.

### Step 5: Add focused regression/efficiency tests and run full check

Add tests confirming:
- `tests/test_complete_models.py`: accessing `schema.field_definitions` 5 times on a direct-map `SchemaResponse` invokes `SchemaField.model_validate` only once per field (during init).
- `tests/test_regrid_map.py`: `render()` invokes `_ring_area_m2` once per ring (not twice) and produces identical `computed_sqft` / `area_checks` values.
- `tests/test_endpoints.py`: `_geometry(json_str)` does not call `_plain_json` while still validating non-finite numbers and GeoJSON shape identically.

**Verify**: `make format && make check` → exit 0, all 20 modules >= 95% coverage.

## Test plan

- `tests/test_complete_models.py`: spy on `SchemaField.model_validate` across repeated `field_definitions` reads.
- `tests/test_regrid_map.py`: spy on `_ring_area_m2` call count during `render()` on a Polygon with a hole + verify exact `area_checks` output parity with `geometry_area_sqft()`.
- `tests/test_endpoints.py`: spy on `_plain_json` for `str` vs `Mapping` GeoJSON inputs.
- Verification: `make check` → exit 0.

## Done criteria

- [ ] `make check` exits 0 (including >= 95% per-module coverage on `models.py`, `cli.py`, `endpoints.py`, `offline/map.py`)
- [ ] `.venv/bin/python scripts/sync_skill_helpers.py --check` exits 0
- [ ] New tests verify cached `SchemaResponse.field_definitions`, single-pass ring area in `render()`, and skipped `_plain_json` on parsed strings
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row for Plan 015 updated

## STOP conditions

Stop and report back (do not improvise) if:
- Any `SchemaResponse` test mutates `model_extra` post-init expecting `field_definitions` to re-parse it.
- Any `area_check` output differs by even rounding epsilon after reusing `area_m2` from `_prune_geometry_with_area`.
- A step's verification fails twice after a reasonable fix attempt.

## Maintenance notes

- Do NOT cache `ParcelProperties.typed_fields` — `architecture.md:74` explicitly requires fresh validation because `properties.fields` is mutable.
- Keep `area_check(feature, tolerance=0.05)` backwards-compatible with optional keyword-only `computed_sqft: float | None = None`.
