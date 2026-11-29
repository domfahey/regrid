# Plan 020: [Design/Spike] Automated headless-browser synthetic map QA and P2 plugin command decisions (`owner-portfolio`, `county-freshness`)

> **Executor instructions**: This is a **design/spike plan**. Produce the
> written QA harness specification and the two P2 command decision briefs in
> Phase A without adding browser dependencies to `pyproject.toml`, without
> editing `plugins/regrid-research/commands/` or `SKILL.md`, and without
> marking manual Claude/Cowork host checks as verified. When done, update the
> status row for this plan in `plans/README.md` — unless a reviewer dispatched
> you and told you they maintain the index.
>
> **Drift check (run first)**: `git diff --stat d891122..HEAD -- todos.md plugins/regrid-research/evals/results/map-hosts-0.9.8.json scripts/build_claude_plugins.py plugins/regrid-research/skills/property-research/SKILL.md plugins/regrid-research/commands/address-map.md`
> Note: Plan `007` modifies `src/regrid/offline/map.py` (CSV formula neutralization) and Plan `005` modifies `map.py` atomic write fallback; check whether `map.py` HTML rendering changed since `d891122`.

## Status

- **Priority**: P3
- **Effort**: M
- **Risk**: LOW
- **Depends on**: `plans/007-csv-formula-whitespace-newline-neutralization.md`
- **Category**: direction
- **Planned at**: commit `d891122`, 2026-11-29

## Why this matters

Three open roadmap items in `todos.md` (`P1 #1`, `P2 #3`, and `P2 #5`) are currently stalled between manual verification debt and unmade architectural choices:
1. **Stale plain-browser map verification (`todos.md:17-22`, `map-hosts-0.9.8.json:8`)**: The standalone HTML map rendered by `src/regrid/offline/map.py` has not been verified in a real browser since plugin `0.9.3`, even though `0.9.7` modified the `render()` path (`_load_json`, `_check_and_prune`, `_json_for_script`, `allow_nan=False`). Today there is zero automated DOM/JS/console check of the generated HTML page, so a JS syntax bug, broken Leaflet setup, or XSS regression in `map.py`'s inline script would pass `make check` and `make e2e` unnoticed.
2. **`owner-portfolio` plugin command (`todos.md:34-40`, P2 #3)**: Blocked on a product decision because `/parcels/owner` supports neither `return_count` nor `offset_id` paging, requiring `/parcels/query` with `fields[owner][ilike]` + geographic scope (`path` or `geojson`), where `owner` is only partially standardized.
3. **`county-freshness` plugin command (`todos.md:46-51`, P2 #5)**: Blocked on a packaging decision because `/verse` is CLI-only (`regrid freshness`) and forbidden over MCP, whereas `scripts/build_claude_plugins.py:106,119` ships every `commands/*.md` identically into both the Claude Code and Cowork archives.

## Current state

- Relevant files:
  - `todos.md:15-58` — open P1/P2/P3 backlog items.
  - `plugins/regrid-research/evals/results/map-hosts-0.9.8.json` — current host check matrix (all `not_run`; notes `0.9.3` was last plain-browser check).
  - `src/regrid/offline/map.py` — generates the self-contained Leaflet HTML page (`render()`, `render_html()`, `_json_for_script()`).
  - `scripts/build_claude_plugins.py:58-73, 103-135` — packages `commands/*.md` identically into `regrid-research-claude-code` and `regrid-research-cowork` (excluding them from `regrid-property-research-skill`).
  - `plugins/regrid-research/commands/address-map.md` — existing single command template (for style/path conventions enforced by `tests/test_claude_plugins.py:557-567`).
  - `plugins/regrid-research/skills/property-research/SKILL.md` — currently ~803 words (hard ceiling 950 words in `tests/test_claude_plugins.py`).

Excerpts from `d891122`:

```json
// plugins/regrid-research/evals/results/map-hosts-0.9.8.json:1-9
{
  "plugin_version": "0.9.8",
  "hosts": {
    "claude_code": "not_run",
    "claude_apps": "not_run",
    "cowork": "not_run"
  },
  "notes": "Map helper unchanged from 0.9.7; not re-rendered in a browser since 0.9.7 hardened `scripts/map.py` and `src/regrid/offline/map.py` (`_load_json`, `_check_and_prune`, `_json_for_script`, `same_file_key`, empty-path guards, `allow_nan=False`). The last plain-browser render check was on 0.9.3 (map-hosts-0.9.3.json). claude_code, claude_apps and cowork hosts: not run (need the user's apps)."
}
```

```python
# scripts/build_claude_plugins.py:103-120
    skills_only = dict(common)
    for name in SKILLS:
        skills_only.update(skill_files(source, name))
    common = {**skills_only, **command_files(source), LICENSE_FILE: license_bytes}
    ...
    cowork = dict(common)
    cowork[".mcp.json"] = json_bytes({"mcpServers": {"regrid": {"type": "http", "url": MCP_URL}}})
```

```markdown
<!-- todos.md:34-51 -->
3. [ ] **`owner-portfolio` command** (**decision**):
   count matching parcels first, then page results to CSV within an agreed budget.
   *Constraint:* `/parcels/owner` supports neither `return_count` nor `offset_id` paging, so
   this command must use `/parcels/query` with `fields[owner][ilike]` (queryable in
   `parcel_fields.json`) plus a geographic scope (`path` or `geojson`). Confirm whether
   substring matching via `/parcels/query` (`owner` is partially standardized) matches the
   intended workflow before building.
...
5. [ ] **`county-freshness` command** (**decision**):
   wrap county freshness lookup as a plugin command.
   *Constraint:* `/verse` is CLI-only (`regrid freshness`) and forbidden over MCP, while
   `plugins/regrid-research/commands/` ships in both Claude Code and Cowork archives. Decide
   whether a Cowork-shared command is worth adding (offline-only via a user-supplied `/verse`
   JSON on Cowork; `regrid freshness` on Claude Code).
```

- Documented design constraints (from `AGENTS.md` and `todos.md`):
  - **Never conflate plain-browser QA with real-host checks**: automated local headless Chromium validates `map.py`'s HTML/JS/DOM/XSS/layout, NOT Claude Code, Claude apps, or Cowork sandbox/CSP policies. `map-hosts-<version>.json` MUST continue reporting `claude_code`, `claude_apps`, and `cowork` accurately (`not_run` until actually tested in those apps).
  - Plain-browser synthetic map QA MUST use zero live Regrid API calls (synthetic US response + neighbours JSON) and MUST handle offline/blocked-CDN environments cleanly (e.g., stubbing/intercepting `unpkg.com` + Esri tiles for deterministic offline CI vs optional live-tile mode for local runs).
  - `SKILL.md` MUST stay `< 950` words; any new plugin command must obey `tests/test_claude_plugins.py:557-567` (`${CLAUDE_PLUGIN_ROOT}/skills/property-research` path rule, no unprefixed `scripts/`/`references/`, explicit host scope).
  - US parcels only; do not propose adding `/report`, `/client_token/typeahead`, Regrid tile overlays, or non-US routes.

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Baseline plugin & map tests | `.venv/bin/python -m pytest tests/test_regrid_map.py tests/test_claude_plugins.py` | exit 0, all pass |
| Inspect current `SKILL.md` word count | `wc -w plugins/regrid-research/skills/property-research/SKILL.md` | `< 950` words |

## Scope

**In scope for the spike (Phase A — design & decision brief deliverable)**:
- Create `docs/proposals/020-headless-map-qa-and-p2-commands.md` containing three clear, decision-ready sections:
  1. **Automated synthetic plain-browser map QA harness (resolves `todos.md` P1 #1 sustainably)**:
     - Architecture of an opt-in pytest marker (`@pytest.mark.browser`, excluded from `make check` so core dev setup stays lightweight and offline) or standalone `scripts/check_map_browser.py` using Playwright/Chromium.
     - Exact synthetic test matrix: (a) single US parcel + `--neighbours`, (b) `--all-candidates` multi-parcel mode, (c) adversarial XSS payloads in `headline`/`owner`/`address`/`parcelnumb` (`</script><img onerror=...>`) verifying zero script execution / zero injected DOM elements, (d) clean `console` + `pageerror` checks, (e) verifying rendered SVG/Canvas Leaflet polygons, info panel text, warning banner, and Esri/Regrid attribution.
     - Offline determinism strategy: serving local stubbed Leaflet/tile responses via Playwright route interception in CI vs optional `--live-cdn` mode for checking real `unpkg.com` SRI hash + Esri tile availability locally.
     - Explicit reporting boundary: what this verifies vs what stays `not_run` in `map-hosts-<version>.json`.
  2. **Decision brief: `owner-portfolio` command (`todos.md` P2 #3)**:
     - Exact workflow draft (1 free count call via `/parcels/query` with `fields[owner][ilike]` + required geographic scope `path` or `geojson` + `return_count=true`, user budget approval, bounded CLI `--max-records` or explicit MCP paging, offline CSV export via `regrid export` / `map.py export`).
     - Concrete edge cases & caveats to present to the maintainer: substring false positives (`"SMITH"` matching `"BLACKSMITH"`), partially standardized county owner formats (`"LAST, FIRST"` vs `"FIRST LAST"` / LLC abbreviations), and why `/parcels/owner` cannot be used (no `return_count`, no `offset_id`).
     - Clear Build vs Defer recommendation + exact `SKILL.md` word-budget impact (0 words in `SKILL.md` if self-contained in `commands/owner-portfolio.md` + `references/batch.md` pointer).
  3. **Decision brief: `county-freshness` command & host-scoped packaging (`todos.md` P2 #5)**:
     - Compare Option A (ship `commands/county-freshness.md` in both Claude Code and Cowork with clear host branching: CLI `regrid freshness` on Claude Code, offline-only supplied `/verse` JSON on Cowork) vs Option B (add optional host-scoping metadata in `scripts/build_claude_plugins.py` so CLI-only commands ship only in `regrid-research-claude-code`, not Cowork) vs Option C (defer — `SKILL.md` already guides `regrid freshness` / `scripts/freshness.py` directly without a slash command).
     - Exact impact on `scripts/build_claude_plugins.py`, `tests/test_claude_plugins.py`, and `SKILL.md` word count.

**Out of scope** (do NOT touch during Phase A):
- Installing Playwright or Chromium or modifying `pyproject.toml`.
- Editing `src/regrid/offline/map.py`, `scripts/build_claude_plugins.py`, `plugins/regrid-research/`, or `todos.md`.
- Marking `claude_code`, `claude_apps`, or `cowork` as `verified` in `map-hosts-0.9.8.json`.

## Git workflow

- Branch: `advisor/020-spike-map-qa-and-p2-commands`
- Phase A commit: `docs: add design brief for headless map QA and P2 plugin commands`
- Do NOT implement any of the three items until the maintainer signs off on the decisions.
- Do NOT push or open a PR unless instructed.

## Steps

### Step 1: Review `map.py` HTML template, `address-map.md` command contract, and `build_claude_plugins.py`

Read `src/regrid/offline/map.py` (`render_html`, `_json_for_script`, Leaflet SRI hash and attribution strings), `plugins/regrid-research/commands/address-map.md`, `plugins/regrid-research/skills/property-research/references/map.md`, and `scripts/build_claude_plugins.py:58-135` to ground every selector, SRI hash, and packaging rule in current code.

**Verify**: `.venv/bin/python -m pytest tests/test_regrid_map.py tests/test_claude_plugins.py` → exit 0, all pass.

### Step 2: Draft `docs/proposals/020-headless-map-qa-and-p2-commands.md`

Write a concise, actionable proposal (~140–220 lines) with the three sections defined in Scope and a single 3-row **Maintainer Decisions** table at the top:
1. Headless browser map QA: Approve opt-in Playwright/Chromium harness (`make browser-qa`)?
2. `owner-portfolio` command: Build with `/parcels/query` `fields[owner][ilike]` + required geographic scope, or Defer?
3. `county-freshness` command: Option A (shared command with host branching), Option B (Claude Code-only command packaging), or Option C (Defer)?

**Verify**: `test -s docs/proposals/020-headless-map-qa-and-p2-commands.md && git status --short` → proposal exists and is non-empty; zero source, plugin, or `pyproject.toml` files modified.

### Step 3: Present decision brief and STOP for maintainer sign-off

Summarize the 3 decisions concisely for the maintainer and await approval before starting any Phase B implementation.

**Verify**: `make check` → exit 0.

## Test plan

- **Phase A (spike)**: baseline `tests/test_regrid_map.py` and `tests/test_claude_plugins.py` verified passing.
- **Phase B (post-approval, per approved item)**:
  - Map QA: opt-in `pytest -m browser` suite (zero live Regrid API calls; asserts outlines rendered, info panel populated, attribution present, zero console/page errors, XSS payload stays escaped text).
  - Any approved P2 command: regression tests in `tests/test_claude_plugins.py` (path convention, host statement, archive membership, `SKILL.md` < 950 words), `evals/run.py validate --suite all`, and `claude plugin validate ./plugins/regrid-research --strict` (when installed), plus plugin version bump and `changelog.md` entry.

## Done criteria

- [ ] `docs/proposals/020-headless-map-qa-and-p2-commands.md` exists with headless map QA architecture, `owner-portfolio` decision brief, `county-freshness` / host-scoping decision brief, and top-level decision table
- [ ] Zero dependencies installed, zero live API calls made, and `map-hosts-0.9.8.json` untouched
- [ ] `make check` exits 0
- [ ] No files outside Phase A in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report back (do not improvise) if:
- `todos.md` P1 #1, P2 #3, or P2 #5 have already been resolved or closed since `d891122`.
- You are tempted to run `playwright install` or modify `pyproject.toml` / `plugins/regrid-research/` before maintainer sign-off.
- Any drafted command design would exceed `SKILL.md`'s 950-word cap or violate `tests/test_claude_plugins.py:557-567`'s `<skill>/` path conventions.

## Maintenance notes

- Automated plain-browser map QA closes the regression gap for `map.py` HTML/JS/CSS changes across every future release, while real-host checks (`claude_code`, `claude_apps`, `cowork`) remain an explicit manual gate in `evals/results/map-hosts-<version>.json`.
- If either P2 command is approved, remember `AGENTS.md`: plugin changes need a plugin version bump, `changelog.md` entry, updated `evals/results/map-hosts-<version>.json` (pruning superseded intermediate all-`not_run` records while keeping the last verified browser record), and `evals/run.py validate --suite all`.
