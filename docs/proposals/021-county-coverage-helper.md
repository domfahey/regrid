# Proposal 021: County-Level Parcel Attribute Coverage Helper (`DIR-04` Phase B)

| Field | Value |
|---|---|
| **Proposal ID** | 021 |
| **Status** | Proposed — awaiting maintainer decision |
| **Maintainer Decision Required** | Select Option A (bounded live fetcher), Option B (offline CSV parser), or Option C (defer) |
| **Scope** | Optional county-level field fill-rate lookup keyed by `ParcelField.coverage_column` (`{field}_pct`); `DIR-04` Phase A (`units` & `aliases`) is already implemented |

---

## 1. Maintainer Decision Table

| Decision Gate | Options / Recommendation | Maintainer Choice |
|---|---|---|
| **1. County Coverage Helper Architecture** | **Option A**: Bounded single-state/county live coverage fetcher with explicit cache (similar to `regrid freshness`).<br>**Option B**: Offline-only CSV parser (`regrid coverage FILE --path /us/<st>/<county> --field FIELD`) over a user-downloaded Regrid coverage CSV.<br>**Option C**: Defer — retain `ParcelField.coverage_column` as catalog metadata only.<br>**Recommendation**: **Option B** (if scripted fill-rate inspection is wanted) or **Option C** (to avoid maintaining a parser for an external non-OpenAPI surface); avoid **Option A**'s brittle external scraping. | `[ ] Option A`<br>`[ ] Option B`<br>`[ ] Option C` |
| **2. Live Coverage URL Probe *(Option A only)*** | Authorize a bounded, zero-parcel-charge check of Regrid's current external coverage download/API URL before writing any network client code? | `[ ] N/A (Option B/C)`<br>`[ ] Authorize probe` |

---

## 2. Background & Grounding

### A. Existing Catalog & Guidance Surface
- **`src/regrid/catalog.py:58-61`**: Every `ParcelField` in the 169-field US parcel catalog already exposes `coverage_column -> str`, returning `f"{self.name}_pct"` (`"Column to inspect in the separately maintained coverage report."`).
- **`DIR-04` Phase A (completed on `feat/improve-round-2`)**: Grounded `units` (26 fields; 143 explicitly `null`) and local-search-only `aliases` (48 fields) are now populated in `src/regrid/data/parcel_fields.json`, validated by `regrid.catalog`, emitted into compact skill references via `scripts/generate_skill_fields.py`, and matched locally by `regrid.offline.fields.search()`.
- **`docs/parcel-schema-guidance.md:37, 60, 62`**: Documents the `{fieldname}_pct` convention from Regrid's [schema landing page](https://support.regrid.com/docs/regrid-parcel-schemas) and sets explicit guardrails for any future coverage helper:
  1. Scope to one state or county; avoid fetching the entire nationwide spreadsheet by default.
  2. Locate columns by header name rather than positional column index.
  3. Retain the retrieval date explicitly.
  4. Distinguish a reported `0%` fill rate from a missing coverage column or county row.
  5. Keep coverage inspection completely separate from parcel retrieval and response validation — a published county fill rate does not establish the availability or accuracy of any individual parcel record.

### B. Contract Boundary
Regrid's county attribute coverage report is published separately from the Parcel API v2 OpenAPI specification (`docs/reference.md`, `docs/api-coverage.md`, `plugins/regrid-research/skills/property-research/references/endpoints.json`) and is not exposed by `/schemas/*` or Regrid's MCP server. Any integration must therefore decide whether to depend on an uncontracted external download surface (Option A), parse user-supplied local CSV exports offline (Option B), or leave coverage lookup outside the SDK/CLI surface (Option C).

---

## 3. Options Comparison

| Dimension | Option A: Bounded Live Fetcher + Cache | Option B: Offline CSV Parser *(Recommended if built)* | Option C: Defer *(Recommended if minimal surface preferred)* |
|---|---|---|---|
| **CLI / UX** | `regrid coverage --path /us/<st>/<county> --field FIELD [--cache FILE] [--max-age-days N] [--refresh]` | `regrid coverage FILE --path /us/<st>/<county> --field FIELD [--retrieved-at DATE]` | No CLI command; callers use `PARCEL_FIELDS[name].coverage_column` directly |
| **Network & external fragility** | **High.** Depends on an external coverage download/API URL outside the OpenAPI spec; breaks whenever upstream URLs, redirects, auth walls, or spreadsheet layouts change. | **Zero.** Pure stdlib offline CSV parser; no network requests, no external host allowlist changes, no scraping fragility. | **Zero.** No new runtime or network surface. |
| **Compliance with `docs/parcel-schema-guidance.md:60`** | **Blocked until verified.** If Regrid only serves a monolithic nationwide CSV/sheet rather than a per-state/county URL, fetching it violates *"Avoid fetching the entire spreadsheet by default."* | **Full.** Reads only the targeted county row and requested `{field}_pct` header(s) from the local file, preserves `--retrieved-at`, and separates `0%` fill from blank/missing columns. | **Full.** Preserves `coverage_column` metadata and guidance without adding uncontracted fetches. |
| **Security & privacy impact** | Introduces a third external origin beyond `app.regrid.com` and `tiles.regrid.com` (requires HTTPS validation, disabled redirects, cache TOCTOU/symlink guards like `regrid freshness`, and `PRIVACY.md` updates). | Follows existing `regrid.offline` boundary (`no network`, `no token`, symlink-safe local reads, `allow_nan=False` JSON output); works identically in CLI, Claude Code, and Cowork. | Zero security/privacy surface change. |
| **Test & maintenance cost** | High: HTTPX transport/caching/TOCTOU tests, E2E server fixtures, CLI/docs drift tests, ongoing upstream format maintenance. | Low–Medium: stdlib unit tests (`>= 95%` module coverage gate), CLI offline tests, E2E subprocess test, and `references/cli.md` entry. | Zero. |
| **`SKILL.md` word budget** | +10–20 words if routed in skill (CLI-only, creates Cowork asymmetry like `regrid freshness`). | +0 words if CLI-only, or +5–15 words if synced as a skill script (`SKILL.md` sits below its 950-word cap). | +0 words. |

---

## 4. Detailed Option Analysis & Recommendation

### Option A: Bounded Single-State/County Live Fetcher with Explicit Cache
Mirrors `regrid freshness` (`src/regrid/offline/freshness.py` + `cli.py`): checks an explicit or `~/.cache/regrid/` cache (with TTL and TOCTOU/symlink protection) before fetching coverage data for a single state or county.
- **Why it is not recommended**: Because the coverage spreadsheet is outside Regrid's OpenAPI contract, its download URL, export format, and whether per-state/county filtering exists server-side are unverified. Building a live scraper against an undocumented export URL introduces silent breakage, potential ToS/redirect friction, and a new network host outside `app.regrid.com` / `tiles.regrid.com`.

### Option B: Offline-Only CSV Parser (`regrid coverage FILE --path /us/<st>/<county> --field FIELD`)
Adds a standard-library-only offline module (`src/regrid/offline/coverage.py`) and offline CLI command `regrid coverage` (added to `_OFFLINE` in `src/regrid/cli.py`, zero token, zero HTTP client):
- Accepts a user-downloaded Regrid coverage CSV `FILE`, a normalized US county `--path /us/<st>/<county>` (reusing the same county-path normalization rules as `freshness.py`), and one or more `--field FIELD` names validated against the bundled 169-field US parcel catalog (`ParcelField.coverage_column`).
- Locates columns strictly by header name (`{field}_pct`) and outputs structured JSON distinguishing:
  - `"status": "present"` with numeric `fill_pct` (including explicit `0.0` for zero fill),
  - `"status": "blank"` when the column exists for the county row but the cell is empty,
  - `"status": "column_missing"` when `{field}_pct` is absent from the CSV header,
  - `"status": "county_missing"` when the county path/row is not found.
- Records explicit `retrieved_at` only when supplied (`--retrieved-at`), avoiding misrepresentation of local filesystem mtime as Regrid's upstream publication date, and includes a fixed caveat that county fill rates do not guarantee per-parcel presence or accuracy.

### Option C: Defer (Catalog Metadata Only)
Retains `ParcelField.coverage_column` (`src/regrid/catalog.py:58-61`) and the guidance in `docs/parcel-schema-guidance.md:60` without adding a CLI command or CSV parser. Keeps the SDK/CLI strictly aligned with the supplied OpenAPI contract and existing offline helpers (`map`, `export`, `fields`, `merge`, `validate-query`).

### Recommendation
Choose **Option B** or **Option C**, and **do not build Option A** unless Regrid publishes a documented, contract-backed per-county API endpoint:
- Select **Option C (Defer)** if county fill-rate checks are infrequent and minimal CLI/plugin surface area is preferred.
- Select **Option B (Offline CSV parser)** if researchers routinely download Regrid's coverage CSV and want repeatable, header-checked county fill-rate lookups that work offline in both the CLI and Cowork without scraping fragility.

---

## 5. Open Questions

1. **Current Regrid CSV header & unit format *(if Option B or A)***: Confirm the exact county identifier column(s) (`path`, `geoid`, `state`/`county`) and percentage encoding (`0`–`100`, `0.0`–`1.0`, or `"42.5%"`) in a real Regrid coverage CSV export so values are reported faithfully without silently rescaling ambiguous numbers.
2. **Skill bundling *(if Option B)***: Should `coverage.py` remain CLI-only (`regrid coverage`) or also be synced via `make sync` into `plugins/regrid-research/skills/property-research/scripts/` for Cowork use?
3. **Unknown / custom column names *(if Option B)***: Should `--field` strictly require one of the 169 cataloged US parcel fields (mapping to `{field}_pct`), or also support an explicit `--column` escape hatch for newly added upstream `{field}_pct` columns?
4. **Multiple fields in one invocation *(if Option B)***: Should `--field` be repeatable (`--field parval --field yearbuilt`) to inspect several candidate query fields in a single pass over the CSV?

---

## 6. Phase B Implementation Checklist (Contingent on Maintainer Decision)

### If Option B (Offline CSV Parser) is selected
- [ ] Inspect one real user-supplied Regrid coverage CSV header/sample row to lock county-key and percentage-format handling (zero scraping).
- [ ] Implement stdlib-only `src/regrid/offline/coverage.py` (locating columns by `{field}_pct` header name, distinguishing `0%` fill from blank/missing columns and missing counties, handling malformed/non-UTF-8/deeply nested/symlinked inputs cleanly, never importing `regrid`).
- [ ] Wire `regrid coverage` into `_OFFLINE` in `src/regrid/cli.py` (no client, no token, no `requests made` stderr line).
- [ ] If bundled into the skill: sync via `make sync`, update `plugins/regrid-research/skills/property-research/references/cli.md` (and `SKILL.md` within the 950-word cap), and update plugin/discovery tests.
- [ ] Add unit tests (`>= 95%` module coverage gate), CLI offline tests, and an E2E subprocess test (`tests/test_e2e_inventory.py`).
- [ ] Update `README.md`, `docs/architecture.md`, `docs/parcel-schema-guidance.md`, `docs/todos.md`, and `changelog.md`; run `make check && make e2e`.

### If Option C (Defer) is selected
- [ ] Mark Proposal 021 as `Deferred (Option C)` with decision date.
- [ ] Move the P2 item from `docs/todos.md` `## Open` to `## Not doing (left out on purpose)` with rationale.
- [ ] Update row `041` in `plans/README.md`.

### If Option A (Bounded Live Fetcher) is selected over recommendation
- [ ] Execute authorized zero-parcel-charge probe of Regrid's current coverage download URL to confirm per-state/county scoping, HTTPS stability, auth requirements, and licensing.
- [ ] Stop and fall back to Option B or C if only a monolithic nationwide spreadsheet is served.
- [ ] Otherwise design and implement a bounded fetcher with explicit host allowlist, disabled redirects, cache TOCTOU/symlink guards, `PRIVACY.md` host disclosure, and full mocked + E2E test coverage.
