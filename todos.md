# Todos

Scope is US parcels only. Each item that changes the plugin needs regression tests, a
changelog entry and a plugin version bump. Items marked **decision** need the owner's
answer before building; items marked **authorization** need explicit permission for a
billable or credentialed call.

Ranked highest to lowest priority across verification gaps (`P0`–`P1`) and optional
features/polish (`P2`–`P3`).

## Open (Regrid Research 0.9.9 / SDK 0.6.0)

*No open P0 items.*

### P1 — Verification after SDK `0.6.0` / Regrid Research `0.9.9`

1. [ ] **Synthetic plain-browser map render check for `0.9.9`** *(zero API cost, unblocked; opt-in Playwright harness proposed in `docs/proposals/020-headless-map-qa-and-p2-commands.md`)*:
   render a synthetic US response + neighbours via `regrid map --neighbours` and confirm
   Leaflet, Esri imagery, outlines, info panel, attribution, and clean console in a local
   browser (or approve the opt-in `@pytest.mark.browser` Playwright harness in Proposal 020).
   Both `0.9.7` and `0.9.9` (`_write_atomic_bytes`, `_csv_cell`,
   `_check_and_prune_with_area`, `check_output_path`, `_validate_path_chars`, `_PLAIN_NUMBER`)
   touched `map.py`, so the `0.9.3` browser baseline no longer covers identical code.
2. [ ] **Authorized live smoke check on SDK `0.6.0`** *(**authorization**; `make live` uses <=4 requests / 1 parcel charge, or `make live-full` ~26 requests)*:
   verify the released `0.6.0` SDK and new `regrid.paging` (`paged_search` / `paged_search_typed`)
   live against Regrid. Last authorized live checks were `make live` + `/mcp` on `2026-11-24`
   and `make live-full` on `2026-11-25` and `2026-11-26` (prior to PR #37 / `0.6.0`).
3. [ ] **Real-host plugin & map checks** *(manual host apps; **authorization** for live lookup)*:
   verify plugin loading, MCP host connector auth, and `/regrid-research:address-map` once
   each in Claude Code, the Claude apps, and Cowork (confirming `unpkg.com` Leaflet and Esri
   imagery load under each host's CSP/sandbox), and record `verified` or `failed` in
   `plugins/regrid-research/evals/results/map-hosts-0.9.9.json` (all three hosts remain
   `not_run`). Direct Streamable HTTP `/mcp` transport (`GET /usage` + `POST /parcels/area`
   `return_parcels=true`) and SDK `0.5.0` `make live` were verified on 2026-11-24, and
   `make live-full` passed on 2026-11-25 and 2026-11-26; host UI import and Cowork header
   support remain unverified.

### P2 — Optional feature additions & spike Phase B decisions (proposals ready)

4. [ ] **Evaluate `x-regrid-token` header auth for Parcel API v2** (**authorization** + **decision** — see `docs/proposals/019-header-auth-parcel-api-v2.md`):
   run the bounded 3-request zero-charge live probe (`GET /api/v2/usage`, `GET /api/v1/parcels?format=mvt`,
   and `GET /api/v2/parcels/point?return_count=true`) with `x-regrid-token` header auth to
   confirm Parcel API v2 and Tileserver v1 support, and pick Option A (default-on with
   Tileserver fallback) vs Option B (opt-in `auth_mode="header"`).
5. [ ] **Offline field catalogs for non-parcel schemas & catalog metadata completion** (**decision** + **authorization** — see `docs/proposals/018-offline-field-catalog-and-addons.md`):
   fill verified metadata gaps across the 169 US parcel fields and snapshot `/schemas/zoning`
   (26 fields), `/schemas/building` (19 fields), `/schemas/address` (36 fields observed live
   2026-11-25/26), and `/schemas/enhanced_ownership` (60 fields) alongside `parcel_fields.json`
   so `fields.py` / `regrid fields --schema ...` can answer addon field questions without
   spending a `/schemas/*` request (4 public schema fetches at snapshot time; no parcel charges).
6. [ ] **`owner-portfolio` command** (**decision** — see `docs/proposals/020-headless-map-qa-and-p2-commands.md`):
   count matching parcels first, then page results to CSV within an agreed budget.
   *Constraint:* `/parcels/owner` supports neither `return_count` nor `offset_id` paging, so
   this command must use `/parcels/query` with `fields[owner][ilike]` (queryable in
   `parcel_fields.json`) plus a geographic scope (`path` or `geojson`). Confirm whether
   substring matching via `/parcels/query` (`owner` is partially standardized) matches the
   intended workflow before building.
7. [ ] **`county-freshness` command** (**decision** — see `docs/proposals/020-headless-map-qa-and-p2-commands.md`, recommends deferring):
   wrap county freshness lookup as a plugin command.
   *Constraint:* `/verse` is CLI-only (`regrid freshness`) and forbidden over MCP, while
   `plugins/regrid-research/commands/` ships in both Claude Code and Cowork archives. Decide
   between Option A (shared command with host branching), Option B (Claude Code-only packaging
   in `build_claude_plugins.py`), or Option C (defer — `SKILL.md` + `cli.md` already pass
   `freshness_mcp_only`).

### P3 — Optional directory polish

8. [ ] **Plugin icon (`ICON_MISSING` warning)** *(only if submitting to Claude's plugin directory)*:
   add a square PNG (512–2048 px, <2 MB) at `plugins/regrid-research/.claude-plugin/icon.png`
   to clear the non-blocking `ICON_MISSING` warning from `claude plugin validate --strict`.

## Recently completed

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
  `live_calls=0`, Claude CLI `2.1.331`, retest model cost `$1.5228`):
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
  fields). Claude Code / Cowork host UI import remains tracked in P1 #2.

## Watch

- Keep `property-research/SKILL.md` under its 950-word cap (`tests/test_claude_plugins.py`;
  currently **803 words**, 147 words of headroom); move verbose guidance into references when
  adding features.

## Not doing (left out on purpose)

- `/report` (files a data issue with Regrid) and `/client_token/typeahead` (creates a
  temporary token) in the plugin research skill.
- Regrid tile overlays inside the map page (would expose a token in the page).
- Canadian routes beyond existing SDK support, Regrid Global, and the Batch API.
