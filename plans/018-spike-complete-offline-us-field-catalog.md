# Plan 018: [Design/Spike] Complete offline US field catalog metadata and snapshot 4 addon schemas (`/schemas/zoning`, `building`, `address`, `enhanced_ownership`)

> **Executor instructions**: This is a **design/spike plan**. Produce the
> design/schema spec and size-budget analysis in Phase A without calling any
> live Regrid endpoints or modifying shipped plugin catalogs until the
> maintainer approves the design and (for live `/schemas/*` snapshots)
> explicitly authorizes the 4 public schema requests. When done, update the
> status row for this plan in `plans/README.md` — unless a reviewer dispatched
> you and told you they maintain the index.
>
> **Drift check (run first)**: `git diff --stat d891122..HEAD -- src/regrid/data/parcel_fields.json src/regrid/catalog.py src/regrid/offline/fields.py scripts/generate_skill_fields.py docs/parcel-schema-guidance.md todos.md`
> Note: Plan `009` modifies `src/regrid/offline/fields.py` and `scripts/generate_skill_fields.py`; Plan `013` modifies `docs/parcel-schema-guidance.md`. Re-read those live files before finalizing the spike.

## Status

- **Priority**: P3
- **Effort**: M
- **Risk**: LOW
- **Depends on**: `plans/009-offline-helpers-zipimport-and-lf-generators.md`, `plans/013-fix-stale-freshness-and-readme-docs.md`
- **Category**: direction
- **Planned at**: commit `d891122`, 2026-11-29

## Why this matters

The offline field catalog (`src/regrid/data/parcel_fields.json`, 169 US parcel fields) powers both `regrid.catalog` / `regrid fields` and the Claude skill's `references/fields.json` + `scripts/fields.py`, saving live `/schemas/*` requests and guiding query construction. Today it has two concrete completeness gaps:
1. **Sparse metadata across the 169 US parcel fields**: 109 fields have `category: null`, 104 have `standardized: null`, 108 have `source: null`, and 93 have `queryable: null`. Furthermore, `src/regrid/offline/fields.py:31` and `scripts/generate_skill_fields.py:16` strip entries to 5 keys (`name`, `datatype`, `tier`, `category`, `description`), dropping `queryable`, `standardized`, and `preferred_alternatives` that are already populated for key fields (e.g., `ogc_fid -> ll_uuid`). `docs/parcel-schema-guidance.md:29-35` also notes that `units` and human-readable `aliases` remain unimplemented.
2. **Missing addon schema snapshots** (tracked in `todos.md:41-45`, P2 #4): `/schemas/zoning` (26 fields), `/schemas/building` (19 fields), `/schemas/address` (36 fields observed live on 2026-11-25/26; `todos.md` lists 37), and `/schemas/enhanced_ownership` (60 fields) are not bundled offline, forcing agents and users to spend live `/schemas/*` requests or guess addon field names.

## Current state

- Relevant files:
  - `src/regrid/data/parcel_fields.json` — 169 US parcel fields (`version: "2026-07-09"`).
  - `src/regrid/catalog.py` — typed field catalog loader and search API (`FieldDefinition`, `load_field_catalog`, `search_fields`).
  - `src/regrid/offline/fields.py` — stdlib-only offline `explain`/`search` helper (`KEYS = ("name", "datatype", "tier", "category", "description")`).
  - `scripts/generate_skill_fields.py` — renders `plugins/regrid-research/skills/property-research/references/fields.json`.
  - `scripts/generate_parcel_fields.py` — generates `src/regrid/parcel_fields.py`.
  - `docs/parcel-schema-guidance.md` — documents all 15 Regrid parcel schema categories (169 fields total) and recommended metadata fields.
  - `todos.md:41-45` — P2 #4 addon schema snapshot item.

Excerpts from `d891122`:

```json
// src/regrid/data/parcel_fields.json:1-31
{
  "version": "2026-07-09",
  "country": "us",
  "source": "User-supplied Parcel Data Schema, updated 2026-07-09T13:22:32.000Z; selected metadata verified against linked Regrid category pages and https://support.regrid.com/docs/filter-parcels-query-by-field on 2026-10-27",
  "fields": [
    {
      "name": "ogc_fid",
      "datatype": "serial primary key",
      "tier": "standard",
      "description": "Object ID",
      "documentation_url": "https://support.regrid.com/docs/identification",
      "queryable": false,
      "source": "Regrid",
      "standardized": "yes",
      "preferred_alternatives": ["ll_uuid"],
      "category": "Identification"
    },
    {
      "name": "geoid",
      ...
      "queryable": true,
      "source": null,
      "standardized": null,
      "preferred_alternatives": [],
      "category": null
    }
```

```python
# scripts/generate_skill_fields.py:16-25
KEYS = ("name", "datatype", "tier", "category", "description")


def render(root: Path) -> str:
    document = json.loads((root / SOURCE).read_text(encoding="utf-8"))
    fields = sorted(
        ({key: entry[key] for key in KEYS} for entry in document["fields"]), key=lambda e: e["name"]
    )
    compact = {"version": document["version"], "country": document["country"], "fields": fields}
    return json.dumps(compact, indent=1, ensure_ascii=False) + "\n"
```

```markdown
<!-- todos.md:41-45 -->
4. [ ] **Offline field catalogs for non-parcel schemas**:
   snapshot `/schemas/zoning` (26 fields), `/schemas/building` (19 fields), `/schemas/address`
   (37 fields), and `/schemas/enhanced_ownership` (60 fields) alongside `parcel_fields.json`
   so `fields.py` / `regrid fields` can answer addon field questions without spending a
   `/schemas/*` request (4 public schema fetches at snapshot time; no parcel charges).
```

- Documented design constraints (from `AGENTS.md` and `docs/parcel-schema-guidance.md`):
  - Keep missing/unverified metadata explicitly `null` — NEVER invent or guess `queryable`, `standardized`, or `source` without citing an authoritative Regrid source and review date.
  - Preserve human-readable aliases for local catalog search only; never silently rewrite them into API field names.
  - `SKILL.md` MUST stay under 950 words (currently ~803 words; enforced by `tests/test_claude_plugins.py`), and `plugins/regrid-research/skills/property-research/scripts/fields.py` MUST stay stdlib-only and byte-identical to `src/regrid/offline/fields.py`.
  - `pyproject.toml` `[tool.hatch.build.targets.sdist]` `only-include` includes `src/regrid`, so new data files under `src/regrid/data/` are automatically packaged in wheels/sdists, but `tests/test_claude_plugins.py` and `evals/discovery.py` check the packaged skill file list.
  - Live `/schemas/*` snapshot fetches require explicit maintainer authorization before execution (even though `/schemas/*` are public endpoints with zero parcel charges).

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Measure current catalog metadata gaps | `.venv/bin/python -c "import json, pathlib; d=json.loads(pathlib.Path('src/regrid/data/parcel_fields.json').read_text()); f=d['fields']; print('total', len(f), {k: sum(e.get(k) is None for e in f) for k in ('category','standardized','source','queryable')})"` | prints exact counts (`169`, `109`, `104`, `108`, `93`) |
| Check current skill catalog size & word count | `wc -c plugins/regrid-research/skills/property-research/references/fields.json && wc -w plugins/regrid-research/skills/property-research/SKILL.md` | prints current byte/word sizes |
| Baseline tests | `.venv/bin/python -m pytest tests/test_catalog.py tests/test_offline_fields.py tests/test_cli_offline.py tests/test_claude_plugins.py` | exit 0, all pass |

## Scope

**In scope for the spike (Phase A — design deliverable)**:
- Create `docs/proposals/018-offline-field-catalog-and-addons.md` containing:
  1. **Gap audit of the 169 US parcel fields**: exact breakdown by missing metadata key (`category`, `standardized`, `source`, `queryable`, `units`, `aliases`) and authoritative verification source plan (Regrid's 15 category doc pages + `/docs/filter-parcels-query-by-field`, zero guesswork).
  2. **Compact `fields.json` & `fields.py` evolution**: evaluate adding `queryable`, `standardized`, and `preferred_alternatives` (omitting null/empty keys or keeping explicit nulls — analyze JSON size delta and backwards compatibility with `regrid fields` JSON output and `tests/test_offline_fields.py` fixtures).
  3. **Addon schemas architecture (`/schemas/zoning`, `building`, `address`, `enhanced_ownership`)**:
     - Storage layout option A (separate `src/regrid/data/{zoning,building,address,enhanced_ownership}_fields.json` vs option B single `src/regrid/data/addon_schemas.json` + skill `references/addon-fields.json` or merged schema tag inside `fields.json`). Recommend one with clear token/size budget for the standalone skill ZIP and Claude context loading.
     - CLI & offline helper UX: `--schema parcel|zoning|building|address|enhanced_ownership|all` on `regrid fields` / `fields.py` (defaulting to `parcel` for full backwards compatibility).
     - Live snapshot procedure (4 public `GET /api/v2/schemas/{zoning,building,address,enhanced_ownership}` requests via a reproducible script, gated behind explicit authorization; note the 36 vs 37 `/schemas/address` count discrepancy observed live on 2026-11-25/26 vs `todos.md:43`).
  4. **Impact on `SKILL.md` word budget and eval suites**: confirm `SKILL.md` stays well below 950 words (0–15 words added at most, details placed in `references/cli.md` / `references/premium.md`) and list every test/eval fixture affected (`tests/test_offline_fields.py`, `tests/test_cli_offline.py`, `tests/test_claude_plugins.py`, `evals/discovery.py`).
  5. **Maintainer decision table** (3–4 explicit decisions needed before Phase B).

**Out of scope** (do NOT touch during Phase A):
- Running live HTTP fetches against `app.regrid.com` or `support.regrid.com` without explicit authorization.
- Modifying `src/regrid/data/parcel_fields.json`, `src/regrid/offline/fields.py`, `plugins/regrid-research/`, or `todos.md`.
- Canadian or Global field schemas.

## Git workflow

- Branch: `advisor/018-spike-offline-field-catalog`
- Phase A commit: `docs: add design proposal for offline field catalog metadata and addon schemas`
- Do NOT proceed to Phase B implementation or live schema fetches without explicit maintainer sign-off.
- Do NOT push or open a PR unless instructed.

## Steps

### Step 1: Quantify current catalog gaps and size budgets

Run the read-only Python inspection command on `src/regrid/data/parcel_fields.json` and measure byte sizes of `src/regrid/data/parcel_fields.json`, `plugins/regrid-research/skills/property-research/references/fields.json`, and word count of `plugins/regrid-research/skills/property-research/SKILL.md`. Also read `src/regrid/catalog.py` and `tests/test_offline_fields.py` to record the exact JSON output contract of `fields.py explain` and `fields.py search`.

**Verify**: `.venv/bin/python -m pytest tests/test_catalog.py tests/test_offline_fields.py tests/test_cli_offline.py` → exit 0, all pass.

### Step 2: Draft `docs/proposals/018-offline-field-catalog-and-addons.md`

Write a concise, self-contained design proposal (~120–200 lines) covering all 5 sections listed in Scope, including concrete before/after JSON examples for `fields.py explain ogc_fid` and `regrid fields --schema zoning search ...`, size estimates for the ~141 addon fields (`26 + 19 + 36 + 60`), and the explicit authorization gate for the 4 live `/schemas/*` requests.

**Verify**: `test -s docs/proposals/018-offline-field-catalog-and-addons.md && git status --short` → proposal exists and is non-empty; zero source/data/plugin files modified.

### Step 3: Present proposal and STOP for maintainer decision

Summarize the recommended storage layout, `fields.py` CLI flag design, and backwards-compatibility trade-offs, and ask the maintainer to approve Phase B (and authorize the 4 public `/schemas/*` fetches if they want addon schemas included).

**Verify**: `make check` → exit 0.

## Test plan

- **Phase A (spike)**: baseline `tests/test_catalog.py`, `tests/test_offline_fields.py`, `tests/test_cli_offline.py`, `tests/test_claude_plugins.py` verified passing.
- **Phase B (post-approval)**:
  - Unit tests for `--schema` selection (`parcel`, `zoning`, `building`, `address`, `enhanced_ownership`, `all`, invalid schema rejection) in `tests/test_offline_fields.py` and `tests/test_cli_offline.py`.
  - Generator freshness check (`generate_skill_fields.py --check`, `generate_parcel_fields.py --check`, `sync_skill_helpers.py --check`).
  - Verify `SKILL.md` word count remains `< 950` and plugin ZIP build (`scripts/build_claude_plugins.py`) succeeds.

## Done criteria

- [ ] `docs/proposals/018-offline-field-catalog-and-addons.md` exists with exact gap counts, storage/UX recommendation, size budget, live-fetch authorization gate, and maintainer decision table
- [ ] Zero live network calls made during Phase A
- [ ] `make check` exits 0
- [ ] No files outside Phase A in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report back (do not improvise) if:
- `src/regrid/data/parcel_fields.json` has changed substantially since `d891122` (e.g., addon schemas already added or null counts changed).
- You are tempted to guess missing `queryable`/`standardized`/`source` values from memory — STOP; every populated attribute in Phase B must come from documented Regrid references or authorized live `/schemas/*` output.
- You are tempted to make live network calls or edit `src/` / `plugins/` before maintainer approval.

## Maintenance notes

- Note the discrepancy between `todos.md:43` (`/schemas/address` listed as 37 fields) and the live observation on 2026-11-25/26 (36 definitions returned) — Phase B should snapshot the live response with an `observed_date` field rather than hardcoding counts in prose.
- Keep `regrid.query_catalog` (`--validate-fields`) strict about `queryable is True` vs `queryable is None` (unknown) so partially filled metadata never causes false rejections.
