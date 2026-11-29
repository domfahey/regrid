# Proposal 020: Automated Headless-Browser Map QA & P2 Plugin Command Decisions

| Field | Value |
|---|---|
| **Proposal ID** | 020 |
| **Plan** | `plans/020-spike-headless-map-qa-and-p2-commands.md` |
| **Status** | Draft (Phase A Spike / Decision Brief) |
| **Scope** | `todos.md` P1 #1 (synthetic plain-browser map QA), P2 #3 (`owner-portfolio`), P2 #5 (`county-freshness`) |

---

## Maintainer Decisions

| Decision | Question | Recommendation | Maintainer Choice |
|---|---|---|---|
| **1. Headless Map QA** | Approve opt-in Playwright/Chromium harness (`@pytest.mark.browser` / `make browser-qa`), excluded from `make check`? | **Approve** (offline route-intercepted default + optional `--live-cdn`; keeps real-host checks separate) | **[ ] Approve / [ ] Defer** |
| **2. `owner-portfolio`** | Build `/regrid-research:owner-portfolio` using `/parcels/query` `fields[owner][ilike]` + required scope (`path` or `geojson`), or Defer? | **Build** *if* county/polygon-scoped substring matching fits the workflow; otherwise **Defer** | **[ ] Build / [ ] Defer** |
| **3. `county-freshness`** | Choose Option A (shared command with host branching), Option B (Claude Code-only packaging in `build_claude_plugins.py`), or Option C (Defer)? | **Option C (Defer)** (`SKILL.md` + `cli.md` already pass `freshness_mcp_only`; choose **Option B** if a slash command is wanted) | **[ ] Option A / [ ] Option B / [ ] Option C** |

---

## 1. Automated Synthetic Plain-Browser Map QA Harness (P1 #1)

### Problem & Drift Context
`plugins/regrid-research/evals/results/map-hosts-0.9.8.json` marks `claude_code`, `claude_apps`, and `cowork` as `not_run` and notes the last plain-browser render check occurred on `0.9.3` (`map-hosts-0.9.3.json`). Since `0.9.3`, `src/regrid/offline/map.py` changed on the `render()` path (`_load_json`, `_check_and_prune_with_area`, `area_check`, `_json_for_script`, `allow_nan=False`, and `_write_atomic_bytes`). Currently `make check` and `make e2e` perform zero DOM, Leaflet, or JS execution checks on the generated HTML.

### Harness Architecture
- **Packaging & Isolation**: Add an optional `[dependency-groups]` entry `browser = ["playwright>=1.49,<2"]` in `pyproject.toml` (never in runtime `dependencies` or `dev`), register `@pytest.mark.browser`, add `tests/test_map_browser.py`, and expose `make browser-qa`. Keep `make check` (`lint`, `format-check`, `typecheck`, `test` with `-m "not e2e and not browser"`) lightweight and browser-free.
- **Zero Live Regrid Calls**: Generate every input via `tests/map_fixtures.py` (`square`, `expected_sqft`, `feature`, `good_feature`, `write_response`) and render via `regrid.offline.map.render()`. Serve rendered files over `http://127.0.0.1:<ephemeral_port>` (returning `204` on `/favicon.ico` to avoid the `0.9.3` missing-favicon console error).

### Offline Determinism vs `--live-cdn`
`src/regrid/offline/map.py` (`_PAGE`, lines 282–299, 447, 472–483) restricts network loads to two hosts (`tests/test_regrid_map.py:192`):
- **Leaflet 1.9.4 (`unpkg.com`)**: `https://unpkg.com/leaflet@1.9.4/dist/leaflet.css` (`integrity="sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY="`) and `leaflet.js` (`integrity="sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo="`).
- **Esri World Imagery (`server.arcgisonline.com`)**: `https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}`.

| Mode | Behaviour | Purpose |
|---|---|---|
| **Default (offline CI)** | Playwright `page.route()` fulfills `unpkg.com` Leaflet CSS/JS from vendored local `1.9.4` assets (preserving Chromium's real SHA-256 SRI checks) and fulfills `server.arcgisonline.com` tile URLs with a synthetic `image/png` tile; aborts and fails on any other external URL. | Deterministic, zero-network CI verification of HTML, JS, CSS, DOM, and XSS. |
| **`--live-cdn` (local release gate)** | Passes through `unpkg.com` and `server.arcgisonline.com` only (still zero Regrid API calls). | Confirms upstream SRI hashes (`LEAFLET_CSS_SRI`, `LEAFLET_JS_SRI`) and live Esri tile availability. |

### Exact Selectors & Synthetic Test Matrix
Targets the live `_PAGE` selectors (`#map`, `#overlay`, `#banners`, `#panel`, `footer`, `#parcel-data`, `#neighbour-data`):
1. **Single US parcel + `--neighbours`**: Subject parcel + 2 neighbour polygons (plus 1 duplicate subject UUID filtered by `load_neighbours`). Assert: `#map .leaflet-container` initialized; `.leaflet-tile-pane img.leaflet-tile` loaded (`complete && naturalWidth > 0`); `.leaflet-overlay-pane svg path.leaflet-interactive` count >= 3 (`#ffeb3b` subject weight `3`, `#ffffff` neighbours weight `1`); `#panel h2` & `#panel dl` (`Headline`, `Owner`, `Parcel number`, `Path`, `Last refreshed`, `GIS acres`, `Retrieved`) populated; `.leaflet-control-attribution` shows `Tiles © Esri — Source: Esri, Maxar, Earthstar Geographics, and the GIS User Community` (`ATTRIBUTION`); `footer` matches `"Imagery date may differ from the parcel record. Recorded owner is not necessarily the beneficial owner."` (`FOOTER`); clicking a layer opens `.leaflet-popup-content`.
2. **`--all-candidates` multi-parcel mode**: 2+ US parcels; assert `"Candidate 1: ..."` / `"Candidate 2: ..."` headings in `#panel h2` and distinct candidate paths rendered using `COLORS`.
3. **Null-geometry fallback & area-mismatch banner**: Feature with `geometry: null` + valid `lat`/`lon`, plus a parcel triggering `area_check()["status"] == "mismatch"`. Assert `#banners .banner` contains `"No boundary on file for this parcel"` (`NO_BOUNDARY`), `.banner[role="alert"]` contains `"area mismatch"`, and `.leaflet-marker-icon` renders.
4. **Adversarial XSS payloads**: Inject `</script><img src=x onerror="window.__xss=1">"'` and `<svg onload="window.__xss=2">` in `headline`, `owner`, `parcelnumb`, `path`, and neighbour fields. Assert `window.__xss === undefined`, zero `<img>` or `<svg onload>` elements inside `#panel` or `.leaflet-popup-content`, and literal payload strings rendered via `_json_for_script()` (`\u003c`, `\u003e`, `\u0026`) and `el(tag, text)` (`textContent`).
5. **Clean console/error gate**: Fail on any `pageerror` or `console.error` event.

### Reporting Boundary
Automated plain-browser QA verifies `map.py` HTML/JS/DOM/XSS behavior only. It does **not** test Claude Code, Claude apps, or Cowork sandboxes, CSP headers, or MCP auth. `plugins/regrid-research/evals/results/map-hosts-<version>.json` MUST keep `"claude_code"`, `"claude_apps"`, and `"cowork"` as `"not_run"` until tested manually in those apps; plain-browser QA results belong only in `notes` (or CI logs).

---

## 2. Decision Brief: `owner-portfolio` Command (`todos.md` P2 #3)

### Endpoint Constraint & Draft Workflow
`endpoints.json` confirms `/parcels/owner` accepts only `owner`, `path`, `limit`, and `return_*` flags—it supports **neither** `return_count` **nor** `offset_id` paging (also reflected in `cli.md:29,53`). Building an `owner-portfolio` command therefore requires `/parcels/query` with `fields[owner][ilike]` (`owner` is `queryable: True`, `datatype: text`, `standardized: "some"` in `src/regrid/data/parcel_fields.json`) plus a required geographic scope (`path` or `geojson`):

1. **Require inputs**: Owner search string + US geographic scope (`path`, e.g. `/us/nj/camden`, or `geojson`); stop and ask if scope is missing (never send an unfiltered `/parcels/query`).
2. **Free count call (1 request, 0 records)**: Reserve 1 `kind="diagnostic"` (`record_limit=0`) attempt in the `batch.md` ledger and call `/parcels/query` with `fields[owner][ilike]=<owner>`, scope, `return_count=true`, `limit=1` (or CLI `regrid query --fields '{"owner":{"ilike":"<owner>"}}' --options '{"path":"/us/...","return_count":true,...}' --validate-fields`).
3. **Budget gate**: Report the matched parcel count and wait for user approval of an explicit record budget `N` (enforcing `K = ceil(N / limit)` requests).
4. **Bounded retrieval**:
   - **MCP**: Page with `offset_id=0` on page 1, advancing `offset_id` to the last feature's `id` (`mcp-tools.md:85-91`), `return_geometry=false`, `return_stacked=false`, and all 4 premium flags `false`; reserve pages `2..K` with `authorized_retry=True`.
   - **CLI fallback (Claude Code)**: `regrid query --fields ... --options '{"path":"/us/...","limit":L,"return_geometry":false,"return_stacked":false,...}' --max-records N --validate-fields`.
5. **Offline CSV export (0 requests)**: Save the response JSON and run `python3 "<skill>/scripts/map.py" export RESPONSE.json --csv PORTFOLIO.csv` (or `regrid export`), retaining formula neutralization (`_csv_cell`).

### Caveats & Trade-offs
- **Substring false positives**: `ilike` matches substrings case-insensitively (`"SMITH"` matches `"BLACKSMITH"`).
- **Incomplete corporate/variant recall**: `owner` has `standardized: "some"`—counties mix `"LAST, FIRST"`, `"FIRST LAST"`, `"LLC"`/`"L.L.C."`, and holding-company trusts (`SKILL.md:93` prohibits inferring LLC membership).
- **Scope & resume limits**: Queries are county/polygon-scoped (not nationwide), and paging cursors are not persisted in checkpoints (`batch.md:110`).

### Recommendation & `SKILL.md` Word Budget
- **Recommendation**: **Build** `commands/owner-portfolio.md` *if* county/polygon-scoped substring matching reflects the intended workflow (all SDK/CLI/MCP/export primitives already exist, and the slash command enforces the `return_count` + budget gate before paging). **Defer** if cross-county entity resolution or exact owner normalization is expected.
- **`SKILL.md` & test compliance**: **0 words added to `SKILL.md`** (`SKILL.md` remains **803 words**, 147 words below the 950-word cap at `tests/test_claude_plugins.py:370`). Keep `commands/owner-portfolio.md` self-contained using `<skill>` (`${CLAUDE_PLUGIN_ROOT}/skills/property-research` unquoted, `"<skill>/scripts/map.py"` quoted at call sites, no bare `scripts/` or `references/` paths per `tests/test_claude_plugins.py:546-573`) and linking `<skill>/references/batch.md`, `<skill>/references/mcp-tools.md`, and `<skill>/references/map.md`.

---

## 3. Decision Brief: `county-freshness` Command & Host-Scoped Packaging (`todos.md` P2 #5)

### Constraint
`/verse` is CLI-only (`regrid freshness --path /us/<st>/<county>`, cached in `~/.cache/regrid/verse.json`) and forbidden over MCP (`mcp-tools.md:78`, `cli.md:127-148`, `tests/test_claude_plugins.py:437-456`). Currently `scripts/build_claude_plugins.py:60-75,108,121` packages every `plugins/regrid-research/commands/*.md` identically into both `regrid-research-claude-code` and `regrid-research-cowork`.

### Options Comparison

| Dimension | Option A: Shared command with host branching | Option B: Claude Code-only packaging | Option C: Defer (Recommended) |
|---|---|---|---|
| **User experience** | Appears in both Claude Code (`regrid freshness`) and Cowork (offline `freshness.py` on user-supplied `/verse` JSON only). | Appears only in Claude Code (`regrid freshness` / `freshness.py`); hidden in Cowork. | No slash command; users ask naturally and `SKILL.md:34` + `cli.md:127-148` route `regrid freshness` / `freshness.py`. |
| **UX / safety risk** | High friction in Cowork (users rarely have a raw `/verse` file and may expect live lookup). | Clean host fit; requires host-aware filtering in builder. | Lowest risk (`0.9.7` retest already passed `freshness_mcp_only` on Sonnet). |
| **`build_claude_plugins.py`** | Unchanged. | Needs host filter (e.g., `COMMAND_HOSTS` allowlist or frontmatter) in `command_files()` / `build()`. | Unchanged. |
| **`tests/test_claude_plugins.py`** | Add `county-freshness.md` path/MCP-ban checks. | Must relax `assert set(cowork) == set(code)` (`:65-68`) to compare `skills/` + base files while allowing `commands/` to differ; update `plugins/regrid-research/README.md:250`. | Unchanged. |
| **`SKILL.md` word count** | +0 words (803 / 950). | +0 words (803 / 950). | +0 words (803 / 950). |

### Recommendation
**Option C (Defer)** is recommended: `SKILL.md:34` and `cli.md:127-148` already handle `regrid freshness` and `freshness.py` cleanly without risking Cowork dead-end UX (Option A) or complicating `scripts/build_claude_plugins.py` and archive-parity assertions (Option B) for a single CLI-only wrapper. Revisit **Option B** only if additional Claude Code-only slash commands (e.g., tile helpers) are scheduled together.

---

## Phase B Implementation Checklists (Post-Approval Only)

- **If Decision 1 Approved**:
  - Update `pyproject.toml` (`browser` dependency group + `browser` pytest marker) and `Makefile` (`make browser-qa`, keeping `make check` unchanged).
  - Add `tests/test_map_browser.py` + vendored offline Leaflet `1.9.4` fixture matching `LEAFLET_CSS_SRI` / `LEAFLET_JS_SRI`; keep `map-hosts-<version>.json` host statuses `"not_run"`.
- **If Decision 2 Approved**:
  - Author `plugins/regrid-research/commands/owner-portfolio.md` obeying `tests/test_claude_plugins.py:546-573`; generalize `test_command_uses_skill_prefixed_paths_and_states_hosts` + add archive/boundedness assertions.
  - Bump plugin version, update `changelog.md` and `map-hosts-<version>.json`, and verify `evals/run.py validate --suite all`, `claude plugin validate ./plugins/regrid-research --strict`, and `make check`.
- **If Decision 3 = Option B (or A)**:
  - Implement host-scoped `command_files()` filtering in `scripts/build_claude_plugins.py` (Option B), add `commands/county-freshness.md`, update `tests/test_claude_plugins.py:65-68` and `plugins/regrid-research/README.md:250`, bump plugin version + `changelog.md`, and run `evals/run.py validate --suite all` + `make check`.
