# Proposal 022: Stdlib Offline Query-Filter Validation in `regrid.offline.fields`

| Field | Value |
|---|---|
| **Proposal ID** | 022 |
| **Status** | Accepted & Implemented — Option A with defaults (`2026-12-26`) |
| **Maintainer Decision** | Option A selected (`2026-12-26`): stdlib filter + catalog validation in `src/regrid/offline/fields.py` with `src/regrid/query_catalog.py` delegation and Open Questions #1–#4 defaults accepted |
| **Scope** | Offline US `/parcels/query` filter validation in stdlib `src/regrid/offline/fields.py` (synced to the skill via `make sync`) for Cowork and standalone-skill parity with `regrid validate-query` |

---

## 1. Maintainer Decision Table

| Decision Gate | Options / Recommendation | Maintainer Choice |
|---|---|---|
| **1. Stdlib Query Validation Scope** | **Option A *(Recommended)***: Add `validate-query` subcommand to `src/regrid/offline/fields.py` (stdlib-only: full filter structural + US catalog validation + `--paging` + `--allow-unknown-fields`, accepting `--fields JSON\|@FILE` and optional `--catalog FILE`, rejecting non-parcel `--schema`); have `src/regrid/query_catalog.py` delegate directly to `regrid.offline.fields.validate_catalog_filters()` so SDK and skill share one canonical rule table (ADR 0005); sync via `make sync`; keep full HTTP option/GeoJSON/CA validation in Pydantic `regrid validate-query`.<br>**Option B**: Option A plus duplicate basic `/parcels/query` option validation (`path`, `limit`, `return_count`, `return_geometry`, `return_parcels`, `offset_id` including `MAX_OFFSET_ID = (1 << 63) - 1`) in stdlib `fields.py`.<br>**Option C**: Defer — keep `validate-query` SDK-CLI-only and continue maintaining the prose operator matrix in `references/mcp-tools.md`.<br>**Recommendation**: **Option A** — closes the Cowork/standalone-skill gap with one canonical rule table and zero Pydantic option-validation drift. | `[x] Option A`<br>`[ ] Option B`<br>`[ ] Option C` |
| **2. CLI, Defaults & Docs Details *(Option A/B)*** | Confirm Open Questions #1–#4 below (whether `regrid fields` stays `explain\|search`-only, whether `fields.py validate-query` enables catalog validation by default, stdout JSON key parity, and prose retention in `references/mcp-tools.md`). | `[x] Accept defaults`<br>`[ ] Specify overrides` |

---

## 2. Background & Grounding

### A. The Four-of-Five Offline Parity Gap
`src/regrid/cli.py:503-509` defines five offline CLI commands (`_OFFLINE`: `map`, `fields`, `export`, `merge`, `validate-query`) that run locally without a token or `RegridClient`. Four (`map`, `export`, `merge`, `fields`) are implemented in stdlib-only `src/regrid/offline/` and synced verbatim into `plugins/regrid-research/skills/property-research/scripts/` under [ADR 0005](../adr/0005-stdlib-offline-helpers-single-source.md), so they run identically in Claude Code, Cowork, and standalone skill installs without third-party dependencies.

`validate-query` is the sole exception (`src/regrid/cli.py:159-179`): it delegates to Pydantic-backed `endpoints.validate_query_offline()` (`src/regrid/endpoints.py:296-319`). As a result, Cowork and standalone-skill sessions without the installed SDK cannot execute pre-flight filter validation and must rely on a manually maintained prose operator matrix in `plugins/regrid-research/skills/property-research/references/mcp-tools.md:122-134`.

### B. Why Filter Validation Is Uniquely Suited for Stdlib Parity
- **MCP schemas cannot express filter rules**: In `plugins/regrid-research/skills/property-research/references/endpoints.json:510-636`, all 16 US `/parcels/query` query options (`limit`, `radius`, `offset_id`, `path`, `geojson`, `return_*`) already have explicit OpenAPI parameter definitions, whereas field filters appear only as the wildcard pattern `fields[:field_name][:operator]` (`endpoints.json:515, 635`).
- **`src/regrid/query_catalog.py` is already stdlib-only at runtime**: Prior to Phase B delegation it used zero Pydantic (`66` lines; now `45` lines delegating to `regrid.offline.fields.validate_catalog_filters()` via a precomputed read-only `PARCEL_FIELDS` index from `src/regrid/catalog.py:149-151`).
- **Exact data parity already exists in `references/fields.json`**: Auditing all 169 US parcel fields across `src/regrid/data/parcel_fields.json` and `plugins/regrid-research/skills/property-research/references/fields.json` confirms identical `name` sets, identical `datatype` values (across all 10 `SQLDatatype` values in `src/regrid/catalog.py:12-23`), and full 3-state `queryable` parity (`34` `true`, `132` `false`, `3` `null`/omitted: `census_elementary_school_district`, `census_secondary_school_district`, `census_unified_school_district`).

---

## 3. Options Comparison

| Dimension | Option A: Filter + Catalog Validation in `fields.py` *(Recommended)* | Option B: Option A + Duplicate Query-Option Validation in `fields.py` | Option C: Defer *(SDK-CLI-Only)* |
|---|---|---|---|
| **Skill / Cowork UX** | `python3 "<skill>/scripts/fields.py" validate-query --fields JSON\|@FILE [--allow-unknown-fields] [--paging] [--catalog FILE]` | Adds `--options JSON\|@FILE` checking `path`, `limit`, `return_count`, `return_geometry`, `return_parcels`, `offset_id` (partial or full subset of 16 US query options) | No executable validator in Cowork or standalone skill; agents read prose matrix in `references/mcp-tools.md:122-134` |
| **Architecture & ADR 0005** | **Clean single source of truth.** `src/regrid/offline/fields.py` owns canonical filter/catalog rules; `src/regrid/query_catalog.py` delegates to it; `make sync` mirrors verbatim to the skill; `regrid validate-query` retains full Pydantic HTTP option/GeoJSON/CA validation. | **Splits option validation across two engines.** Because `fields.py` cannot import Pydantic or `regrid` (ADR 0005), option bounds and types must be reimplemented in stdlib alongside `requests.py` and `endpoints.py`. | **Preserves current asymmetry.** 4 of 5 `_OFFLINE` commands ship in the skill; `validate-query` remains CLI-only and prose in `mcp-tools.md` remains a manual duplicate of `query_catalog.py`. |
| **Drift risk vs `requests.py` / `endpoints.py`** | **Minimal.** Filter rules are centralized in one stdlib module (`fields.py`); only the small structural `QueryRequest` invariant (1–4 fields, ASCII field/op regex, finite UTF-8 JSON) is shared with `requests.py:49-50, 152-165`. | **High.** Any change to `Limit`, `Radius`, `Offset` (including `MAX_OFFSET_ID = (1 << 63) - 1` at `src/regrid/requests.py:47-48`), `PathText`, `GeometryInput`, or `endpoints.py:223-233` allowlists must be updated in two places. Partial option support also creates a confusing third contract where valid options like `geojson` or `return_stacked` behave differently. | **Moderate (doc drift).** Catalog or operator rule changes in `query_catalog.py` must be manually mirrored in `references/mcp-tools.md:122-134` with no automated parity test. |
| **Security & privacy impact** | Zero network, zero credentials, zero filter-value echo, `__context__ is None`, finite JSON + `_MAX_JSON_DEPTH` + UTF-8 surrogate checks, `python -I -S` clean. | Same baseline plus extra attack surface for parsing arbitrary `--options` (and GeoJSON if included) without Pydantic's `StrictRequest` / `safe_validate`. | Zero runtime change. |
| **Test & coverage cost** | **Low–Medium.** Focused unit/CLI/parity tests in `test_offline_fields.py`, `test_query_catalog.py`, `test_claude_plugins.py`, plus `python -I` archive test; easily meets `>= 95%` per-module line/branch coverage. | **High.** Must mirror `test_requests.py` and `test_endpoints.py` boundary matrices (`limit`, `offset_id` including `10**5000`, booleans, blank `path`, extra keys) inside `test_offline_fields.py` to hold `>= 95%` branch coverage. | Zero. |
| **`SKILL.md` word budget** | **+0 words** if routed in `references/mcp-tools.md:122-134` only, or **+6–10 words** if also noted on `SKILL.md:36` (currently `814` words vs `< 950` cap; `135` words headroom). | Same (`+0` to `+15` words), plus longer `--options` caveats in `mcp-tools.md`. | +0 words. |

---

## 4. Detailed Filter-vs-Option Split & Option Analysis

### A. Filter-vs-Option Split Audit (Verified Citations)

| Rule Category | Exact Rule | Canonical SDK Location | Option A (`fields.py validate-query`) | Option A (`regrid validate-query`) |
|---|---|---|---|---|
| **Filter envelope & cardinality** | Top-level mapping/dict with `1 <= len(fields) <= 4`; each value is a non-empty mapping/dict of `{operator: value}` | `src/regrid/requests.py:56, 152-160`; `src/regrid/endpoints.py:237-242` | **Enforced (stdlib)** | Enforced (`QueryRequest`) |
| **Field & operator name syntax** | Strict ASCII strings: field `^[A-Za-z_][A-Za-z0-9_]*$`, operator `^[a-z_]+$` (no trailing `\n`) | `src/regrid/requests.py:49-50, 153` | **Enforced (stdlib `re.fullmatch(..., re.ASCII)`)** | Enforced (`StringConstraints`) |
| **Finite UTF-8 JSON & depth** | Rejects `NaN`, `Infinity`, `-Infinity`, `1e400`, lone UTF-8 surrogates (`\ud800`), non-JSON values, oversized ints, nesting `>= 1_000` (offline `fields.py`) | `src/regrid/requests.py:66, 161-164`; `src/regrid/cli.py:42-67, 70-94`; `src/regrid/offline/fields.py:17, 41-52, 223-224` | **Enforced (stdlib, including `_MAX_JSON_DEPTH = 1_000`)** | Enforced (`_object` + `QueryRequest`; C recursion limit on input, `_dumps_indented` on stdout) |
| **US parcel catalog 3-state `queryable`** | `True` allowed; `False` always rejected; `None` (3 `census_*_school_district` fields) or absent field rejected unless `--allow-unknown-fields`; US-only | `src/regrid/query_catalog.py:24-31`; `src/regrid/catalog.py:36, 149-151`; `scripts/generate_skill_fields.py:49-52` | **Canonical owner (stdlib)** | Delegates via `query_catalog.py` |
| **Catalog operator matrix & exceptions** | `_TEXT` (`eq, ne, isnull, in, nin, ilike`); `_ORDERED` (`numeric` + `date` + `timestamp with time zone`: `eq, ne, isnull, in, nin, between, gt, gte, lt, lte, order`, replacing `ilike`); `_BOOLEAN` (`eq, ne, isnull`); `usps_vacancy` & `rdi` restricted to `_BOOLEAN` with `str` operands; `zoning` adds `between, order` | `src/regrid/query_catalog.py:9-12, 32-45` | **Canonical owner (stdlib)** | Delegates via `query_catalog.py` |
| **Catalog operand types & shapes** | `isnull` -> strict `bool`; `order` -> `"ASC" \| "DESC"` (disallowed with paging); `in`/`nin` -> non-empty list/tuple; `between` -> 2-item list/tuple; element types: `type(x) in {int, float}` (rejects `bool`) for numeric, `type(x) is bool` for `boolean`, `isinstance(x, str)` otherwise | `src/regrid/query_catalog.py:46-66` | **Canonical owner (stdlib)** | Delegates via `query_catalog.py` |
| **Paging (`order` conflict across all fields)** | When `--paging` is set, reject `"order"` on **any** field — including unknown/`queryable: null` fields permitted by `--allow-unknown-fields` — after unpaged checks pass | `src/regrid/endpoints.py:252-255, 285-293` (`QueryPagingError`) | **Enforced (stdlib two-pass)** | Enforced (`_validate_query`) |
| **Query options allowlist (16 US / 10 CA)** | Strict typing & allowlist for `limit` (`1..1000` & `<= max_limit`), `radius` (`0..32000`), `offset_id` (`0..MAX_OFFSET_ID`, where `MAX_OFFSET_ID = (1 << 63) - 1`), `path` (nonblank `str`), `return_count`, `return_geometry`, `return_custom`, `return_field_labels`, `return_stacked`, plus US-only `_PREMIUM` (5 flags, `return_parcels` default `True`) and `return_custom_id` | `src/regrid/requests.py:30-48, 182-222`; `src/regrid/endpoints.py:27-34, 138-139, 223-234, 276-278`; `src/regrid/config.py:86-94` | Out of scope *(MCP uses `endpoints.json` / `get-endpoint`)* | **Enforced (Pydantic)** |
| **GeoJSON option validation** | `geojson` object or JSON string: non-empty string `type`, string keys at all depths, finite UTF-8 JSON | `src/regrid/requests.py:80-98`; `src/regrid/endpoints.py:74-131, 235-236` | Out of scope | **Enforced (Pydantic + `_geometry_with_json`)** |
| **Country routing (`us` \| `ca`) & CLI reserved-key guard** | `--country ca` (structural-only, 10 options, rejects `--validate-fields`); rejects reserved keys in `--options` | `src/regrid/requests.py:76-77`; `src/regrid/endpoints.py:49-52`; `src/regrid/cli.py:154-163, 591` | US parcel schema only (rejects non-parcel `--schema`) | **Enforced (`regrid validate-query`)** |

### B. Option Analysis & Recommendation
- **Option A (Recommended)** puts the boundary exactly where the protocol boundary already sits: `fields.py` owns US parcel field-catalog inspection and query-filter validation (the part MCP OpenAPI schemas cannot represent), `src/regrid/query_catalog.py` delegates to `regrid.offline.fields.validate_catalog_filters()` so there is strictly one operator/type rule table across SDK, CLI, Claude Code, Cowork, and standalone skills, and Pydantic `regrid validate-query` continues to own full HTTP option/GeoJSON/Canadian request validation.
- **Option B (Not recommended)** duplicates option validation rules (`Limit`, `Radius`, `Offset` including `MAX_OFFSET_ID = (1 << 63) - 1` at `src/regrid/requests.py:47-48`, `PathText`, `return_*` booleans) outside `requests.py` for minimal real-world benefit over MCP (where `endpoints.json` and `regrid:get-endpoint` already define every option parameter) while introducing ongoing drift risk or forcing a confusing partial-options contract.
- **Option C (Defer)** avoids new code at the cost of leaving Cowork and standalone-skill sessions without executable pre-flight validation for `/parcels/query` and preserving the prose operator matrix in `references/mcp-tools.md:122-134` as an unverified copy of `query_catalog.py`.

---

## 5. Parity & Security Contract (Option A)

### A. Module & Delegation Boundary (ADR 0005)
- `src/regrid/offline/fields.py` MUST remain **standard-library-only** and MUST NEVER import `regrid` (enforced by `tests/test_skill_helper_sync.py:78-86, 116-123` via AST check and `python -I -S`).
- Export three composable stdlib functions in `src/regrid/offline/fields.py`:
  1. `validate_filter_structure(fields: Any) -> dict[str, dict[str, Any]]`: validates mapping structure, 1–4 field count, non-empty per-field operator dicts, ASCII `FieldName`/`Operator` patterns (`re.fullmatch(..., re.ASCII)`), depth cap (`_MAX_JSON_DEPTH = 1_000`), finite JSON values (`allow_nan=False`), and UTF-8 encodability (rejecting lone surrogates). Normalizes nested `Mapping`s to plain `dict`s without mutating caller inputs.
  2. `validate_catalog_filters(fields: Mapping[str, Mapping[str, Any]], *, catalog: Mapping[str, Mapping[str, Any]] | Sequence[Mapping[str, Any]], country: str = "us", allow_unknown: bool = False, paging: bool = False) -> None`: canonical US field/operator/value/paging validator carrying `_TEXT`, `_ORDERED`, `_BOOLEAN`, `_NUMERIC`, `usps_vacancy`/`rdi`, and `zoning` rules with exact SDK error messages.
  3. A thin helper `validate_query_filters(fields: Any, *, catalog: ..., allow_unknown: bool = False, paging: bool = False) -> None` running structural + unpaged catalog checks first, then (when `paging=True`) checking catalog paging rules AND global `"order" in operators` across all fields (including unknown/`queryable: null` fields allowed by `allow_unknown=True`, matching `src/regrid/endpoints.py:252-255, 285-293` and `tests/test_endpoints.py:480-487`).
- `src/regrid/query_catalog.py` imports `validate_catalog_filters` from `.offline.fields` and passes a precomputed read-only index built once at import time from `PARCEL_FIELDS` (`{name: {"name": f.name, "datatype": f.datatype, "queryable": f.queryable} ...}`), preserving the exact public signature `validate_catalog_filters(fields, *, country, allow_unknown, paging) -> None`, exact error strings, zero per-call disk I/O, and zero `regrid` imports inside `offline/fields.py`.

### B. CLI Shape, Stdout, Stderr & Exit Codes
- **Invocation**:
  ```text
  python3 "<skill>/scripts/fields.py" validate-query \
    --fields JSON|@FILE \
    [--allow-unknown-fields] \
    [--paging] \
    [--catalog FILE] \
    [--schema parcel]
  ```
  (`--catalog` and `--schema` remain accepted either before or after the subcommand via `parents=[common]`, matching `explain` and `search` in `src/regrid/offline/fields.py:172-203`.)
- **Schema guard**:
  - Combining `--catalog` and `--schema` fails with `fields: Cannot combine --catalog with --schema` (exit `1`, matching `fields.py:206-207`).
  - Passing any non-parcel `--schema` (`zoning`, `building`, `address`, `enhanced_ownership`, `all`) fails cleanly with `fields: Query validation applies to the US parcel schema only` (exit `1`), because `/parcels/query` filters US parcel attributes only and addon catalogs omit `queryable` (`src/regrid/catalog.py:96-104`).
- **Stdout (exit `0`)**: Finite, depth-checked, UTF-8-verified indented JSON (`json.dumps(..., indent=2, ensure_ascii=False, allow_nan=False)` + `.encode("utf-8")`), matching `src/regrid/cli.py:172-179`:
  ```json
  {
    "valid": true,
    "country": "us",
    "paging": false,
    "validate_fields": true
  }
  ```
  Stderr is empty on exit `0`.
- **Stderr & Exit Codes**:
  - Exit `0`: filters valid.
  - Exit `1`: invalid JSON/`@file`, structural violation, catalog violation, paging incompatibility, depth/surrogate/non-finite failure, catalog load error, or non-parcel `--schema`. Stdout is empty; stderr is exactly one newline-terminated line prefixed with `fields: ` (`fields: <sanitized message>\n`, matching `src/regrid/offline/fields.py:215, 226`).
  - Exit `2`: `argparse` usage error (missing `--fields`, unknown flag, invalid `--schema` choice), matching `src/regrid/offline/fields.py:204` and `tests/test_offline_fields.py:336-338`.

### C. `queryable: null` 3-State Parity & Custom Catalogs
- In `src/regrid/data/parcel_fields.json`, the 3 school-district fields (`census_elementary_school_district`, `census_secondary_school_district`, `census_unified_school_district`) carry `"queryable": null`. In `plugins/regrid-research/skills/property-research/references/fields.json`, `scripts/generate_skill_fields.py:49-52` and `src/regrid/offline/fields.py:94-97` omit optional keys whose values are `None` or `[]`.
- `load_catalog()` therefore produces identical 3-state semantics on both files via `entry.get("queryable")`:
  - `is True` (`34` fields): queryable; operator and operand rules enforced.
  - `is False` (`132` fields): explicitly non-queryable; **always rejected**, even with `--allow-unknown-fields`.
  - `is None` (`3` fields, or field absent from catalog): unknown queryability; rejected by default, allowed with `--allow-unknown-fields` (while still subject to structural checks and `--paging` `order` rejection).
- Strict identity checks (`queryable is True`, `queryable is None`) ensure malformed custom `--catalog` entries (e.g. `"queryable": 1` or `"queryable": "true"`) can never silently pass as queryable. Custom `--catalog` entries marked `queryable: true` must also carry a non-empty `str` `datatype` (otherwise fail cleanly with a sanitized `ValueError`).

### D. Security & Input Hardening
- **Zero filter-value echo**: Validation failures raise fixed, value-free messages matching `requests.py` / `query_catalog.py` / `endpoints.py` (`"Expected valid JSON or @file containing JSON"`, `"JSON input must be an object"`, `"Invalid Regrid request parameters"`, `"Field is not queryable in the local catalog"`, `"Operator is not supported for this catalog field"`, `"Invalid value or pagination combination for catalog operator"`, `"Query filters are incompatible with offset_id paging"`). Filter values, unknown field names, raw JSON snippets, and `@file` contents never appear on stderr or in exception attributes.
- **No retained exception context**: All parsing/validation failures raise outside `except` blocks (matching `src/regrid/requests.py:64-69`, `src/regrid/cli.py:55-64`, `src/regrid/endpoints.py:287-293`) so `exc.__context__ is None` and `exc.__cause__ is None`.
- **Finite JSON parsing & serialization**: `--fields` JSON parsing supplies both `parse_float=_finite_float` and `parse_constant=_reject_json_constant` (matching `src/regrid/cli.py:42-67`) so `NaN`/`Infinity`/`-Infinity` and overflow floats such as `1e400` fail at parse time; programmatic callers also pass through `json.dumps(..., allow_nan=False, ensure_ascii=False)` (catching `ValueError`, `TypeError`, `OverflowError`, `RecursionError`, `UnicodeError`).
- **Nesting depth cap**: `_check_json_depth()` enforces `_MAX_JSON_DEPTH = 1_000` on parsed `--fields` (and loaded catalogs) before traversal or indented serialization; `RecursionError` returns exit `1` with a single sanitized `fields:` line.
- **UTF-8 surrogate check**: `.encode("utf-8")` runs on both serialized `--fields` input and formatted stdout JSON, rejecting lone surrogates (`\ud800`–`\udfff`) identically to `src/regrid/requests.py:162` and `tests/test_requests.py:268`.
- **ASCII-strict regex parity**: Using `re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name, re.ASCII)` and `re.fullmatch(r"[a-z_]+", op, re.ASCII)` avoids Python's `$`-matches-trailing-newline discrepancy relative to Pydantic's Rust regex engine.

### E. `SKILL.md` Word-Count & Plugin Doc Impact
- `plugins/regrid-research/skills/property-research/SKILL.md` length: **814 words** before Phase B -> **824 words** after adding `validate-query` routing on line `36` (`tests/test_claude_plugins.py:438-439` enforces `< 950` words; **125 words** of headroom).
- Updating `references/mcp-tools.md:122-134` to route `/parcels/query` filter checks to `python3 "<skill>/scripts/fields.py" validate-query --fields ...` adds **0 words** to `SKILL.md` (keeping every non-table line in `references/mcp-tools.md` `<= 100` chars per `tests/test_claude_plugins.py:400-401`, and preserving `python3 "<skill>/scripts/fields.py"` quoting per `tests/test_claude_plugins.py:612-626`).
- Optionally noting `validate-query` on the existing `fields.py` bullet (`SKILL.md:36`) adds **+6–10 words** (`~820–824` words total, still `> 125` words below the cap).

---

## 6. Open Questions

1. **SDK CLI surface (`regrid fields` vs `regrid validate-query`)**: Should `regrid fields` stay `explain|search`-only so `regrid validate-query` remains the single SDK CLI query validator (avoiding two overlapping `regrid` subcommands with different option scopes), while Cowork/standalone-skill users invoke `scripts/fields.py validate-query`? *(Recommended: keep `regrid fields` as `explain|search` only.)*
2. **Default catalog checking in `fields.py validate-query`**: Should `fields.py validate-query` always validate against the US parcel catalog (with `--allow-unknown-fields` as the opt-in escape hatch), or also expose a `--no-validate-fields` structural-only flag? *(Recommended: always catalog-validated; structural-only validation is rarely needed in US skill sessions and risks silent opt-out footguns.)*
3. **Stdout JSON schema**: Keep exact 4-key parity with `regrid validate-query` (`{"valid": true, "country": "us", "paging": ..., "validate_fields": true}` from `src/regrid/cli.py:173-178`), or also include `"allow_unknown_fields"`? *(Recommended: exact 4-key parity.)*
4. **Prose operator matrix in `references/mcp-tools.md:122-134`**: Replace the multi-line prose operator matrix with a concise pointer to `python3 "<skill>/scripts/fields.py" validate-query`, or keep a one-line summary alongside the script command as a fallback for non-Python hosts? *(Recommended: script-first with a compact one-line summary.)*

---

## 7. Phase B Implementation Checklist (Contingent on Maintainer Decision)

### If Option A (Recommended) is selected
- [x] Implement `validate_filter_structure()`, `validate_catalog_filters()`, `validate_query_filters()`, and the `validate-query` subcommand in `src/regrid/offline/fields.py` (stdlib-only, zero `regrid` imports, strict `re.fullmatch(..., re.ASCII)`, finite JSON parsing, `_MAX_JSON_DEPTH`, UTF-8 surrogate checks, sanitized `fields:` errors, `__context__ is None`, non-parcel `--schema` rejection).
- [x] Refactor `src/regrid/query_catalog.py` to delegate directly to `regrid.offline.fields.validate_catalog_filters()` using a precomputed read-only index from `PARCEL_FIELDS` (preserving exact signature, messages, and zero runtime disk I/O).
- [x] Run `make sync` (`scripts/sync_skill_helpers.py`) to mirror `src/regrid/offline/fields.py` byte-identically into `plugins/regrid-research/skills/property-research/scripts/fields.py`.
- [x] Update `plugins/regrid-research/skills/property-research/references/mcp-tools.md` (lines `122-134`, keeping all non-table lines `<= 100` chars and using `python3 "<skill>/scripts/fields.py"` convention), and optionally `SKILL.md:36` (staying `< 950` words) and `references/cli.md` (noting Cowork/skill parity).
- [x] Add regression & parity tests:
  - `tests/test_offline_fields.py`: `validate-query` CLI happy paths (inline JSON, `@file`, `--catalog`, `--allow-unknown-fields`, `--paging`), 3-state `queryable` parity (`true` / `false` / `null`-omitted `census_*_school_district`), `usps_vacancy`/`rdi` and `zoning` exceptions, 1–4 field limits, trailing-newline field/op names, `NaN`/`Infinity`/`-Infinity`/`1e400`, lone surrogates, deep nesting (`_MAX_JSON_DEPTH`), zero value echo on stderr, non-parcel `--schema` rejection, `--catalog` + `--schema` conflict, and extracted standalone skill archive `python -I` isolated smoke test (`test_fields_helper_runs_from_extracted_archive`).
  - `tests/test_query_catalog.py`: cross-check parity between `regrid.query_catalog.validate_catalog_filters()`, `regrid.endpoints.validate_query_offline()`, and `regrid.offline.fields.validate_query_filters()` across valid, invalid, `allow_unknown`, and `paging` cases (including `{"custom_unknown": {"order": "ASC"}}` with `paging=True`).
  - `tests/test_claude_plugins.py`: assert `mcp-tools.md` routes to `scripts/fields.py` `validate-query`, `SKILL.md` `< 950` words, and `test_skill_helper_sync.py` (`python -I -S` + zero `regrid` imports) stays green.
- [x] Update `README.md`, `docs/architecture.md`, `docs/adr/0005-stdlib-offline-helpers-single-source.md`, `changelog.md`, and `docs/todos.md` (plus plugin version bump & `evals/results/map-hosts-<version>.json` if releasing a plugin version).
- [x] Run verification gates:
  - `make sync` / `.venv/bin/python scripts/sync_skill_helpers.py --check`
  - `make check` (expanded Ruff lint, format-check, `mypy --strict`, pytest with `>= 95%` per-module line+branch coverage)
  - `make e2e`
  - `make plugin-build`
  - `make eval-validate` (normal + `python -O`)
  - `claude plugin validate ./plugins/regrid-research --strict` (when Claude CLI is installed)

### If Option B is selected over recommendation
- [ ] Complete all Option A items above, plus add stdlib `--options JSON|@FILE` validation in `src/regrid/offline/fields.py` matching `src/regrid/requests.py` (including `MAX_OFFSET_ID = (1 << 63) - 1` at `src/regrid/requests.py:47-48`) and `src/regrid/endpoints.py:223-236`.
- [ ] Add an automated parity test in `tests/test_offline_fields.py` verifying every accepted/rejected option key and boundary agrees identically between `regrid.offline.fields` and `regrid.endpoints.validate_query_offline()` so drift breaks CI immediately.

### If Option C (Defer) is selected
- [ ] Mark Proposal 022 as `Deferred (Option C)` with decision date.
- [ ] Record the rationale in `docs/todos.md` under `## Not doing (left out on purpose)` and keep `references/mcp-tools.md:122-134` aligned during future `query_catalog.py` changes.
