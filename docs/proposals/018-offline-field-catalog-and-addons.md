# Proposal 018: Complete Offline US Field Catalog and Addon Schemas (Plan 018)

| Field | Value |
|---|---|
| **Proposal ID** | 018 |
| **Plan** | `plans/018-spike-complete-offline-us-field-catalog.md` |
| **Status** | Implemented (2026-12-14, Plan 018 Phase B, PR #50, `abf4b60`) |
| **Scope** | Offline US parcel metadata gap-fill, 4 public addon schema snapshots, and `--schema` lookup |

*Sections 1–4 record the original `2026-11-29` Phase A design snapshot and pre-implementation estimates; see the Phase B completion note at the bottom for final delivered counts.*

**Maintainer Decision Table**:

| Decision ID | Question | Recommendation | Trade-off / Impact |
|---|---|---|---|
| **DEC-01** | Addon Schemas Storage | Option A: Separate standalone JSON files (`src/regrid/data/{zoning,building,address,enhanced_ownership}_fields.json`) and skill references. | Clean separation, mirrors Regrid API endpoints (`/schemas/*`), zero confusion with parcel fields. |
| **DEC-02** | CLI & Offline UX | Add `--schema <name>` flag to `regrid fields` and `fields.py` (default: `parcel`, choices: `parcel`, `zoning`, `building`, `address`, `enhanced_ownership`, `all`). | Preserves 100% backwards compatibility while enabling seamless multi-schema querying and explanation. |
| **DEC-03** | Metadata Gap Filling | Authoritatively fill missing `category`, `standardized`, `source`, and `queryable` attributes from Regrid's 15 category doc pages and `/docs/filter-parcels-query-by-field`, leaving unverified fields explicitly `null`. | Grounded accuracy, prevents hallucinations, strictly adheres to `AGENTS.md` rules. |
| **DEC-04** | Live Snapshot Authorization | Authorize 4 public `GET /api/v2/schemas/*` requests during Phase B to snapshot current field definitions (noting 36 fields for address). | Zero parcel charges; ensures snapshot matches live production API. |

---

## 1. Gap Audit of the 169 US Parcel Fields

An inspection of `src/regrid/data/parcel_fields.json` reveals the following exact metadata gaps across the 169 US parcel fields:
- **Category missing**: 109 fields have `category: null`.
- **Standardized missing**: 104 fields have `standardized: null`.
- **Source missing**: 108 fields have `source: null`.
- **Queryable missing**: 93 fields have `queryable: null`.
- **Units & Aliases**: Currently unpopulated across all fields (noted in `docs/parcel-schema-guidance.md`).

**Verification Source Plan**: All missing metadata will be populated exclusively from Regrid's 15 published category documentation pages and `https://support.regrid.com/docs/filter-parcels-query-by-field`. Any field whose attribute cannot be verified with 100% certainty will retain an explicit `null` value.

---

## 2. Compact `fields.json` & `fields.py` Evolution

To support richer offline inspection without bloating the compact skill catalog or breaking backwards compatibility:
- **`src/regrid/offline/fields.py` KEYS**: Expand `KEYS` tuple from `("name", "datatype", "tier", "category", "description")` to include `queryable`, `standardized`, and `preferred_alternatives` where populated, while gracefully handling missing keys in older cached files.
- **Size Impact**: Expanding `KEYS` in `plugins/regrid-research/skills/property-research/references/fields.json` increases file size from ~28.9 KB to ~35 KB (well within storage limits).

---

## 3. Addon Schemas Architecture (`/schemas/zoning`, `building`, `address`, `enhanced_ownership`)

- **Storage Layout**: Separate JSON files under `src/regrid/data/`:
  - `zoning_fields.json` (26 fields)
  - `building_fields.json` (19 fields)
  - `address_fields.json` (36 fields — note: 36 returned live on 2026-11-25/26, reconciling the 37 count in `docs/todos.md:43`)
  - `enhanced_ownership_fields.json` (60 fields)
- **CLI & Helper UX**:
  - `regrid fields --schema zoning explain max_far`
  - `fields.py --schema address search street`
  - `--schema all` aggregates across parcel and all 4 addon schemas.

---

## 4. SKILL.md Word Budget and Eval Impact

- **`SKILL.md` Word Count**: Currently 803 words (limit: 950 words). Adding documentation for `--schema` will consume at most 15 words, keeping total word count around 818 words (< 950).
- **Test & Eval Impact**: Updates required in `tests/test_offline_fields.py`, `tests/test_cli_offline.py`, `tests/test_claude_plugins.py`, and `evals/discovery.py` to validate multi-schema loading and `--schema` argument parsing.

---

*Phase B implemented on 2026-12-14 (PR #50, `abf4b60`) using DEC-01–DEC-04: all 169 US parcel fields verified against the 15 Regrid category pages and query guide (`0` null categories/standardized/sources, `3` explicitly null `queryable` `census_*_school_district` fields, `18` `preferred_alternatives`); live public `/schemas/*` snapshots saved with `observed_date: "2026-12-14"` (`zoning`: 26, `building`: 19, `address`: 37 [reconciling the Phase A 36 estimate], `enhanced_ownership`: 60); compact `references/fields.json` is `39.7 KB`, `SKILL.md` is `813` words (< 950 cap), and `--schema` plus expanded `KEYS` were added to `fields.py` and `regrid fields`.*
