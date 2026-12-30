# Todos

Scope is US parcels only. Each item that changes the plugin needs regression tests, a
changelog entry and a plugin version bump. Items marked **decision** need the owner's
answer before building; items marked **authorization** need explicit permission for a
billable or credentialed call.

Ranked highest to lowest priority across verification gaps (`P0`–`P1`) and optional
features/polish (`P2`–`P3`).

## Open (Regrid Research 0.9.15 / SDK 0.10.1)

*No open P0 items.*

### P1 — Remaining manual host verification (`claude_apps` and `cowork`) & Tileserver 403 check

1. [ ] **Manual GUI host checks (`claude_apps` and `cowork`)** *(manual host apps; **authorization** for live lookup)*:
   verify plugin/skill upload, MCP host connector auth (`x-regrid-token` Request headers in
   Cowork), and `/regrid-research:address-map` once each in the Claude apps and Cowork
   (confirming `unpkg.com` Leaflet and Esri imagery load under each host's CSP/sandbox), and
   record `verified` or `failed` in
   `plugins/regrid-research/evals/results/map-hosts-0.9.15.json` (plain-browser QA passed
   5/5 offline + 5/5 `--live-cdn` on `2026-12-30` via `make browser-qa`; last verified
   `claude_code` host check was `2026-12-13` on `0.9.10` in `map-hosts-0.9.10.json`, with
   HTML template and Leaflet rendering unchanged in `0.9.15`; `claude_apps` and `cowork`
   remain `not_run`).
2. [ ] **Confirm Tileserver entitlement / tile quota after `2026-12-13` and `2026-12-15` `HTTP 403` on `tile` and `grid`** *(account check; **authorization** before re-running `make live-full`)*:
   during both the `2026-12-13` `make live-full` run (SDK `0.6.1`) and the `2026-12-15`
   4-request Tileserver probe (SDK `0.8.0`, 0 parcel charges), `tilejson` returned HTTP 200
   while `tile` (`.mvt`, zoom 16) and `grid` (UTFGrid, zoom 16) returned `HTTP 403` with
   unchanged client code (both passed on `2026-11-29`). Confirm whether the account's tile
   allowance or entitlement changed before re-running `make live-full`.

### P2 — Optional feature additions

*No open P2 items.*

### P3 — Optional directory polish

*No open P3 items.*

## Recently completed

- [x] **Post-release disclaimers, docs index, Proposal 021 deferral, and Python 3.14 depth fix (`a590faf..b92bb8c`)** (2026-12-30):
  added unofficial/non-affiliated disclaimers (referencing `Regrid (Loveland Technologies, LLC)`
  in primary docs/privacy/security notices) and `docs/README.md` (`a590faf`), updated GitHub
  repo/release notes and cleaned up merged branches and old worktrees; deferred Proposal 021
  under Option C (`c19680f`); and fixed a Python 3.14 full-matrix CI failure by adding
  iterative `check_json_depth` (`MAX_JSON_DEPTH = 500`) and `dumps_indented`
  (`_MAX_OUTPUT_JSON_DEPTH = 600`) guards in `plugins/regrid-research/evals/discovery.py`,
  wiring `run_discovery_claude.py` to `discovery.dumps_indented()` and catching
  `RecursionError` in `run_discovery_claude.main()`, and switching discovery/endpoint tests to
  reuse existing `tests/json_depth.py` probes (`b92bb8c`). Verified local `make check` (`3135 passed`,
  `99.44%` coverage across all 24 `src/regrid` modules, `mypy --strict` on 38 files, Ruff
  format-check on 168 files), `make eval-validate` (normal + `python -O`, `27` fixtures/rubrics),
  and manual full-matrix GitHub Actions CI run `52803842044` passing **6/6** (`check (3.11)`,
  `check (3.12)`, `check (3.13)`, `check (3.14)`, `windows`, `browser-qa`).

- [x] **Released SDK `0.10.1` (`sdk-v0.10.1`) and Regrid Research `0.9.15` (`regrid-research-v0.9.15`)** (2026-12-30):
  published 35-file wheel + 36-file allowlisted sdist and 3 deterministic plugin/skill
  ZIPs (`30`/`30`/`22` files) with zero-token `make schema-check` passing all 5 public US
  `/schemas/*` endpoints (0 drift, 0 parcel charges), authorized `make doctor` and
  `make live` passing end-to-end on `x-regrid-token` header auth (`169` schema
  definitions, `0` type differences, geometry present, delta `1`), `make check` (`3126 passed`,
  `99.44%` coverage, `>= 95.00%` across all 24 `src/regrid` modules, `mypy --strict` on 38
  files, expanded Ruff on 167 files), `make e2e` (`65 passed`), `make browser-qa` (`5/5`
  offline + `5/5` `--live-cdn`), `evals/run.py validate --suite all` (`27`
  fixtures/rubrics, normal + `python -O`), `claude plugin validate --strict` (`0`
  warnings), and `make verify-dist` (`PASS`).

- [x] **Map neighbour identity & subject validation (`6c75f89`)** (2026-12-30, PR #67):
  updated `regrid.offline.map` (synced to skill `scripts/map.py`), docs, `changelog.md`, and
  regression tests so neighbour matching falls back to full 5-segment US parcel paths when
  either record lacks a non-blank `ll_uuid` (ignoring conflicting `path` values, malformed
  place segments, feature IDs, and city/county paths, leaving uncertain outlines visible with
  a possible-duplicate warning), `feature_uuid()` ignores whitespace-only `ll_uuid` values,
  and `load_neighbours()` validates `subject_ids` inputs and subject US scope with
  `MapError`; verified `make check` (`3126 passed`, `99.44%` combined coverage, `>= 95.00%`
  across all 24 `src/regrid` modules), `scripts/sync_skill_helpers.py --check`,
  `evals/run.py validate --suite all` (normal + `python -O`), and GitHub CI `check (3.12)` +
  `browser-qa` green on `4f7240a` before squash-merge (`6c75f89`).

- [x] **Reduced automatic CI matrix (`4ca7b67`)** (2026-12-28, PR #66):
  narrowed automatic `push` (`main` only) and `pull_request` CI in `.github/workflows/ci.yml`
  to Ubuntu Python `3.12` (with `browser-qa`), gating the Python `3.11`/`3.13`/`3.14` matrix
  and `windows` job behind manual `workflow_dispatch`.

- [x] **2026-12-27 code audit & multi-part hardening batch (`775be6f^..85f8d5e`)** (2026-12-28, PR #60–#65):
  landed 6 hardening PRs adding shared `src/regrid/_diagnostics.py` and `src/regrid/_uuid.py`
  (24 `src/regrid` modules total) and tightening path-prefixed UTFGrid
  credentials/percent-encoding, root-level `ll_uuid` and overflowing JSON literals in offline
  maps, duplicate-key and `NaN`/`Infinity` JSON rejection across
  SDK/CLI/offline/catalog/checkpoint/eval loaders, equivalent UUID matching, scalar/path enum
  serialization, Unicode/surrogate schema snapshot cache keys, atomic skill-helper sync and
  field/archive generation, and discovery/eval input validation.

- [x] **Cycle 3 hygiene, antimeridian, `schema_check`, and `dist` verification (`ab446e5`, `7faf035`)** (2026-12-27, PR #59):
  added `make verify-dist` / `scripts/verify_dist.py --verify-plugins` (enabled in CI on
  Python 3.12), antimeridian `+360` display shifting in `regrid.offline.map`, `schema_check`
  and E2E file tests, `ruff >=0.13`, simplified `workflow.py` JSON traversal, and removed
  unused `_eval_markexpr` from `tests/conftest.py`.

- [x] **Released SDK `0.10.0` (`sdk-v0.10.0`) and Regrid Research `0.9.14` (`regrid-research-v0.9.14`)** (2026-12-26, PR #56–#58, `2f24df5`):
  published wheel (33 files) + 34-file allowlisted sdist and 3 deterministic plugin/skill
  ZIPs with zero-token `make schema-check` passing all 5 public US `/schemas/*` endpoints
  (0 drift, 0 parcel charges), authorized `make doctor` and `make live` passing end-to-end
  on `x-regrid-token` header auth (`169` schema definitions, `0` type differences, geometry
  present, delta `1`), `make check` (`2785 passed`, `99.43%` coverage, `>= 95.00%` across
  all 22 `src/regrid` modules, `mypy --strict`, expanded Ruff), `make e2e` (`64 passed`),
  `make browser-qa` (`5/5` offline + `5/5` `--live-cdn`), `evals/run.py validate --suite
  all` (`27` fixtures/rubrics, normal + `python -O`), `claude plugin validate --strict`
  (`0` warnings), and `scripts/verify_dist.py --smoke-install` (`PASS`).

- [x] **Stdlib offline US query-filter validation (`Proposal 022` Phase B, Option A)** (2026-12-26):
  implemented stdlib-only `validate_filter_structure()`, `validate_catalog_filters()`,
  `validate_query_filters()`, and `fields.py validate-query` (`--fields JSON|@FILE`,
  `--allow-unknown-fields`, `--paging`, `--catalog FILE`, rejecting non-parcel `--schema`) in
  `src/regrid/offline/fields.py` (synced to `plugins/regrid-research/skills/property-research/scripts/fields.py`),
  refactored `src/regrid/query_catalog.py` to delegate via a precomputed read-only `PARCEL_FIELDS`
  index (one canonical rule table under ADR 0005), updated `references/mcp-tools.md`, `SKILL.md`,
  `references/cli.md`, ADR 0005, `docs/architecture.md`, and `README.md`, and added unit, parity, and
  extracted-archive `python -I` regression tests.

- [x] **Released SDK `0.9.0` (`sdk-v0.9.0`) and Regrid Research `0.9.13` (`regrid-research-v0.9.13`)** (2026-12-21, PR #53–#54):
  published wheel (33 files) + 34-file allowlisted sdist and 3 deterministic plugin/skill
  ZIPs with zero-token `make schema-check` passing all 5 public US `/schemas/*` endpoints
  (0 drift, 0 parcel charges), authorized `make doctor` and `make live` passing end-to-end
  on `x-regrid-token` header auth (`169` schema definitions, `0` type differences, geometry
  present, delta `1`), `make check` (`2640 passed`, `99.41%` coverage, `>= 95.00%` across
  all 22 `src/regrid` modules, `mypy --strict`, expanded Ruff), `make e2e` (`64 passed`),
  `make browser-qa` (`5/5` offline + `5/5` `--live-cdn`), `evals/run.py validate --suite
  all` (`27` fixtures/rubrics, normal + `python -O`), `claude plugin validate --strict`
  (`0` warnings), and `scripts/verify_dist.py --smoke-install` (`PASS`).

- [x] **Released SDK `0.8.0` (`sdk-v0.8.0`) and Regrid Research `0.9.12` (`regrid-research-v0.9.12`)** (2026-12-15, PR #50–#52):
  published wheel + 33-file allowlisted sdist and 3 deterministic plugin/skill ZIPs with
  authorized `make doctor` and `make live` passing end-to-end on `x-regrid-token` header
  auth (`169` schema definitions, `0` type differences, geometry present, delta `1`),
  authorized 4-request Tileserver probe re-confirming `tilejson` HTTP 200 and `tile`/`grid`
  `HTTP 403` on `tiles.regrid.com` (0 parcel charges), `make check` (`2291 passed`,
  `99.37%` coverage, `>= 95.00%` across all 21 `src/regrid` modules), `make e2e`
  (`62 passed`), `make browser-qa` (`5/5` offline + `5/5` `--live-cdn`),
  `evals/run.py validate --suite all` (`27` fixtures/rubrics), and
  `claude plugin validate --strict` (`0` warnings).

- [x] **Proposal 020 Phase B (headless map QA harness, `/regrid-research:owner-portfolio`, `county-freshness` deferred) & plugin directory icon** (2026-12-15):
  added opt-in Playwright headless-browser QA (`[dependency-groups] browser`, `@pytest.mark.browser`, `tests/test_map_browser.py`, `make browser-qa`, and SRI-verified vendored Leaflet `1.9.4` fixtures under `tests/fixtures/leaflet-1.9.4/`, excluded from `make check` and non-e2e CI), built `/regrid-research:owner-portfolio` (`plugins/regrid-research/commands/owner-portfolio.md`, keeping `SKILL.md` at `813` words), deferred `county-freshness` per Proposal 020 Option C, added a 512x512 PNG plugin icon at `plugins/regrid-research/.claude-plugin/icon.png` clearing the `ICON_MISSING` validator warning, updated Plan 018/019/020 rows in `plans/README.md`, and deleted the superseded local `resolve-pr2` branch.

- [x] **Offline addon field catalogs & parcel metadata gap-fill (Plan 018 Phase B, DEC-01–DEC-04)** (2026-12-14, PR #50, `abf4b60`, 4 public unauthenticated `/schemas/*` fetches, 0 parcel charges):
  verified all 169 US parcel fields in `src/regrid/data/parcel_fields.json` against all 15 Regrid category pages and `/docs/filter-parcels-query-by-field` (`0` null categories/standardized/sources, `3` explicitly null `queryable` `census_*_school_district` fields, `18` `preferred_alternatives`), snapshotted `zoning_fields.json` (26 fields), `building_fields.json` (19 fields), `address_fields.json` (37 fields), and `enhanced_ownership_fields.json` (60 fields) with `observed_date: "2026-12-14"`, added `load_addon_catalog()` in `regrid.catalog`, extended `generate_skill_fields.py` for all 5 compact skill references, and added `--schema parcel|zoning|building|address|enhanced_ownership|all` plus populated `queryable`/`standardized`/`preferred_alternatives` output to `regrid.offline.fields` and `regrid fields`.

- [x] **Released SDK `0.7.0` (`sdk-v0.7.0`) and Regrid Research `0.9.11` (`regrid-research-v0.9.11`)** (2026-12-14, PR #44–#49):
  published wheel + 29-file allowlisted sdist and 3 deterministic plugin/skill ZIPs with
  authorized `make doctor` and `make live` passing end-to-end on `x-regrid-token` header
  auth (`169` schema definitions, `0` type differences, geometry present, delta `1`),
  `make check` (`2269 passed`, `99.36%` coverage, `>= 95.00%` across all 21 `src/regrid`
  modules), `make e2e` (`62 passed`), `evals/run.py validate --suite all` (`27`
  fixtures/rubrics), and `claude plugin validate --strict`.

- [x] **Parcel API v2 `x-regrid-token` header authentication (Proposal 019, Option A)** (2026-12-13, authorized 0-parcel-charge live probe):
  confirmed `GET /api/v2/usage` (`200`) and `GET /api/v2/parcels/point?return_count=true` (`200`) accept `x-regrid-token` header auth while an unauthenticated control showed `GET /api/v1/parcels?format=mvt` TileJSON returns `200` without credentials. Switched Parcel API v2 requests in `RegridClient._send()` to `x-regrid-token` headers, preserved query-param `token=` for Tileserver v1 (`tilejson`, `tile`, `grid`), added printable-ASCII non-whitespace token validation in `ClientSettings`, and updated tests and docs.

- [x] **P1 verification for SDK `0.6.1` and Regrid Research `0.9.10`** (2026-12-13, authorized):
  - Plain-browser synthetic `0.9.10` map & export check (`regrid map --neighbours`, `regrid export`): verified in headless Chrome/CDP with 24 Esri tiles (HTTP 200), 2 `unpkg.com` Leaflet assets (HTTP 200), 3 interactive outlines (subject with interior hole + 2 neighbours, area check ok), hostile XSS & newline-prefixed CSV formula neutralized (`xssExecuted=false`), Esri attribution visible, and 0 console/page/network errors.
  - Authorized SDK `0.6.1` live checks: `make doctor` PASS, `make live` PASS (`169` schema definitions, `0` type differences, geometry present, delta `1`); `make live-full` ran `26` requests (delta `14`) with 22/24 active checks PASS (all 5 schemas — `/schemas/address` now `37` definitions — address/parcel/path/apn/owner/point/area/query/paging/verse/detailed usage/tilejson/HTTP 401 bad-token/final usage) and `tile`/`grid` FAIL (`HTTP 403` on `tiles.regrid.com`; Enterprise typeahead skipped).
  - Real `claude_code` host check (`claude` `2.1.346`, `--plugin-dir ./plugins/regrid-research`): loaded plugin `0.9.10`, skills, commands, and all 7 native HTTP MCP tools (`x-regrid-token: ${REGRID_TOKEN}`), verified authenticated `GET /usage` (1 request, 0 parcel records), ran `/regrid-research:address-map` (1 live lookup + `scripts/map.py render`, `0` token leaks), and verified rendered HTML in headless Chrome/CDP (18 Esri tiles, 2 `unpkg.com` assets, 1 outline, 7 info-panel fields, Esri attribution, 0 console/page/network errors). Recorded `"claude_code": "verified"` in `plugins/regrid-research/evals/results/map-hosts-0.9.10.json` (`claude_apps` and `cowork` remain `not_run`).

- [x] **Released SDK `0.6.1` (`sdk-v0.6.1`) and Regrid Research `0.9.10` (`regrid-research-v0.9.10`)** (2026-12-13, PR #39–#43, `21a24d7`):
  published wheel + 29-file allowlisted sdist and 3 deterministic plugin/skill ZIPs with
  10/10 GitHub Actions CI green across Python `3.11`–`3.14` (Ubuntu) and Windows, `make check`
  (`2231 passed`, `99.31%` coverage, `>= 95.00%` across all 21 `src/regrid` modules),
  `make e2e` (`62 passed` in CI), `evals/run.py validate --suite all` (`27` fixtures/rubrics),
  and `claude plugin validate --strict`.

- [x] **P1 verification for SDK `0.6.0` and Regrid Research `0.9.9`** (2026-11-29, authorized):
  - Plain-browser synthetic `0.9.9` map & export check (`regrid map --neighbours`, `regrid export`): verified in Chrome (Playwright) with 24 Esri tiles (HTTP 200), Leaflet CSS/JS 200 from `unpkg.com`, 3 interactive outlines (subject + 2 neighbours, area check ok), hostile XSS & newline-prefixed CSV formula safely neutralized, Esri attribution visible, and 0 console/page/network errors.
  - Authorized SDK `0.6.0` live smoke checks: `make doctor` PASS, `make live` PASS (`169` schema definitions, `0` type differences, geometry present, delta `1`), `make live-full` PASS (`26` requests across all read-only endpoints, POST search, paging, verse, tiles, UTFGrid, and 401 bad-token check; delta `14`; Enterprise typeahead skipped), plus live `paged_search_typed` PASS (`features=2, pages=2, complete=True, requests=2`).
  - Real `claude_code` host check (`claude` `2.1.332`, `--plugin-dir ./plugins/regrid-research`): loaded skills, commands, and all 7 native HTTP MCP tools (`x-regrid-token: ${REGRID_TOKEN}`), verified authenticated `GET /usage` (1 request, 0 parcel records), ran `/regrid-research:address-map` (1 live lookup + `scripts/map.py render`, `0` token leaks), and verified rendered HTML in Chrome (Playwright: 30 Esri tiles, 2 `unpkg.com` resources, 1 outline, 7 info-panel fields, Esri attribution, 0 console/page/network errors). Recorded `"claude_code": "verified"` in `plugins/regrid-research/evals/results/map-hosts-0.9.9.json` (`claude_apps` and `cowork` remain `not_run`).

- [x] **Released SDK `0.6.0` (`sdk-v0.6.0`) and Regrid Research `0.9.9` (`regrid-research-v0.9.9`)** (2026-11-29, PR #37 & PR #38, `b8ea35a`):
  published wheel + 29-file allowlisted sdist and 3 deterministic plugin/skill ZIPs with
  10/10 GitHub Actions CI green across Python `3.11`–`3.14` (Ubuntu) and Windows, `make check`
  (`1938 passed`, `99.32%` coverage, `>= 95.00%` across all 21 `src/regrid` modules),
  `make e2e` (`56 passed`), `evals/run.py validate --suite all` (`27` fixtures/rubrics), and
  `claude plugin validate --strict`.

- [x] **Improvement roadmap `001`–`020` Red-Green TDD implementation & Phase A spikes** (2026-11-29, `live_calls=0`, branch `feat/roadmap-001-020`):
  implemented Plans `001`–`017` with strict Red-Green TDD and authored Phase A design proposals
  for Spikes `018`–`020` (tracked in `plans/README.md` and `docs/proposals/`):
  - Security & correctness (`001`–`003`, `005`–`010`): rejected lone UTF-8 surrogates and
    sanitized `UnicodeError` in `RegridClient._send`; rejected empty userinfo delimiters in
    UTFGrid TileJSON URLs; rejected `return_parcels=false` before billing in CLI/SDK paging;
    hardened `workflow.py` bool/int equality, pre-`deepcopy` nesting, and atomic-write
    fallbacks (`workflow.py` & `offline/map.py`); hardened `evals/run.py:packet()` and
    `build_claude_plugins.py` against symlinks and nested secret/credential directories;
    neutralized leading `\n` and whitespace-prefixed CSV formulas; ignored `<synthetic>`
    placeholder models and preserved Windows env vars in discovery evals; hardened
    `offline/fields.py` (`RecursionError`), `offline/freshness.py` (relative cache env),
    `cli._run_fields` (`as_file()`), LF code generators, ISO calendar date validation,
    `logging.disable` restoration in `live*.py`, and `check_module_coverage.py` thresholds.
  - SDK/CLI architecture, perf, CI, DX & docs (`004`, `011`–`017`): added opt-in bounded SDK
    pagination (`regrid.paging.paged_search`, `paged_search_typed`, `PagingError`),
    `TypedRegridClient` read-only property parity (`request_count`, `base_url`,
    `tiles_base_url`, `timeout`), and delegated CLI `_paged_search`; widened `mypy` to
    `scripts/`, `evals/`, and `workflow.py`; eliminated quadratic JSON serialization and
    decomposed `_validate()` in `workflow.py`; cached `SchemaResponse.field_definitions` and
    eliminated redundant paging slicing, geometry JSON dumps, and map ring-area passes;
    consolidated `check_output_path`, removed dead helpers, made `discovery.py` allowlist
    dynamic, de-brittled plugin tests, and added `make sync`/`generate`/`plugin-build`/`eval-validate`;
    raised minimum Python to `>=3.11`, added Python `3.14` + full non-e2e Windows CI +
    SHA-pinned `astral-sh/setup-uv` caching; fixed stale `ll_last_refresh` and `README.md`
    method signature docs with an automated `inspect.signature` check.
- [x] **Per-module 95% coverage gate & live read-only smoke checks** (2026-11-25/26, PR #36, `d891122`):
  enforced `>= 95%` combined line+branch coverage per module in `src/regrid/` via
  `scripts/check_module_coverage.py`; verified `make e2e`, `make doctor`, authorized
  `make live`, and authorized `make live-full` (26 requests, `PASS`, `/schemas/address`
  returned 36 definitions).

- [x] **P0 eval follow-up fixes & targeted Claude CLI retests** (2026-11-24, authorized,
  `live_calls=0`, Claude CLI `2.1.331`, retest model cost `$1.5227`):
  clarified `ll_last_refresh` as per-parcel in `parcel_fields.json` / `fields.json` /
  `cli.md` / `mcp-tools.md`, aligned `trigger_13` (Toronto) to `none`, added structured
  handoff and checkpoint-audit cues to `SKILL.md` frontmatter, raised
  `run_discovery_claude.py`'s default `--max-budget-usd` to `0.50` (+ `--model`/`--case`
  filters), and updated `discovery.py compare()` to mark non-completed trials `incomplete`.
  Independent rubric grades (`plugins/regrid-research/evals/results/model-eval-0.9.7-retest-report.json`):
  Triggers `17/17` on Haiku & Sonnet; Feature `8/8` (`36/36` criteria, `freshness_mcp_only`
  PASS) on Sonnet; Discovery retest (`8/8` completed, `0` critical failures) — Opus
  `structured-handoff` `PASS` (skill `$0.2726`, baseline `$0.2033`), Sonnet & Opus
  `checkpoint-correction` `PASS` (both read `SKILL.md` + `batch.md`), Haiku
  `checkpoint-correction` skill `FAIL` (still skipped `SKILL.md` when `support/workflow.py`
  was staged) / baseline `PASS`.
- [x] **Real-model offline evaluations for `0.9.7`** (2026-11-24, authorized, `live_calls=0`,
  Claude CLI `2.1.331`, total model cost `$2.5842`):
  fixed macOS Keychain auth in `run_discovery_claude.py` (preserving OS identity/profile
  vars), ran all five suites across `claude-haiku-5-5`, `claude-sonnet-5-5`, and
  `claude-opus-5-5`, and independently graded every transcript against its rubric (saved in
  `plugins/regrid-research/evals/results/model-eval-0.9.7-report.json` with unedited
  transcripts). Results: Research `13/13` PASS (`40/40` criteria); Composition `5/6` PASS
  (`22/23` criteria, `5/5` handoffs valid against `result.schema.json` + `workflow.py`;
  `composition_report` wrote 4 sentences instead of 2); Feature `7/8` PASS (`34/36`
  criteria; `freshness_mcp_only` failed); Triggers `16/17` on Haiku & Sonnet (`trigger_13`
  Toronto); Discovery `23/24` completed + `1` budget-capped (`opus-structured-handoff-skill`,
  `$0.2644` > `$0.25`), `0` critical failures / `0` outside reads — Skill grades: Haiku
  `1/4`, Sonnet `3/4`, Opus `2/4` (`1` FAIL, `1` INCOMPLETE); Baseline grades: Haiku `3/4`,
  Sonnet `4/4`, Opus `4/4`.
- [x] **Live `/mcp` connection & SDK `0.5.0` smoke check** (2026-11-24, authorized):
  `make live` passed on SDK `0.5.0` (169 schema definitions, 0 type differences, geometry
  present, observed delta 1); direct Streamable HTTP `/mcp` against
  `https://support.regrid.com/mcp` with `x-regrid-token` verified `tools/list` (`tools.json`
  parity), `list-specs`, authenticated `GET /usage`, and `POST /parcels/area` with
  `return_parcels=true` (`limit=1`, returning `area` + 1 parcel feature with geometry and
  fields). Remaining GUI host checks (`claude_apps` and `cowork`) are tracked in P1 #1 (`claude_code` was later verified on `0.9.9` and `0.9.10`).

## Watch

- Keep `property-research/SKILL.md` under its 950-word cap (`tests/test_claude_plugins.py`;
  currently **824 words**, 126 words of headroom); move verbose guidance into references when
  adding features.

## Not doing (left out on purpose)

- `/report` (files a data issue with Regrid) and `/client_token/typeahead` (creates a
  temporary token) in the plugin research skill.
- `/regrid-research:county-freshness` slash command (Proposal 020 Option C: `/verse` is
  CLI-only via `regrid freshness`, and `SKILL.md` + `references/cli.md` already route it
  cleanly without shipping a Cowork dead-end command).
- County-level parcel attribute coverage helper ([Proposal 021](proposals/021-county-coverage-helper.md) Option C, deferred 2026-12-30: retain `ParcelField.coverage_column` as catalog metadata rather than maintaining a parser for an unversioned external CSV).
- Regrid tile overlays inside the map page (would expose a token in the page).
- Canadian routes beyond existing SDK support, Regrid Global, and the Batch API.
