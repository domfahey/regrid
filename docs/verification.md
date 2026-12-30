# Verification, Development Commands, and Live Smoke Tests

Reference for development checks, CI coverage, release verification snapshots, and bounded live smoke tests. For setup and overview, see [README.md](../README.md).

## Development commands

| Command | Purpose |
| --- | --- |
| `make install` | Install the editable SDK, CLI, and development tools with uv |
| `make lint` | Run Ruff lint checks |
| `make format` | Format source and tests |
| `make format-check` | Verify formatting without editing files |
| `make typecheck` or `make type` | Run `mypy --strict` on `src/`, `scripts/`, plugin evals, and bundled skill helpers |
| `make test` | Run mocked tests and require at least 95% combined line and branch coverage overall and per module |
| `make doctor` | Check `.env` presence and a nonblank, non-placeholder effective token locally; no API calls |
| `make live` | Explicit bounded live Regrid smoke test; requires token; uses the default test address |
| `make live-full` | Explicit live check of every read-only endpoint (about 26 requests, hard cap 30); requires token |
| `make schema-check` | Zero-token live check of all 5 public US `/schemas/*` catalogs against bundled snapshots |
| `make e2e` | Run subprocess and real local HTTPS tests |
| `make browser-qa` | Run opt-in Playwright headless-browser QA tests for rendered HTML maps (`uv sync --group dev --group browser`; use `.venv/bin/python -m pytest -m browser --live-cdn` to check live `unpkg.com`/Esri) |
| `make check` | Run lint, format-check, typecheck, and the coverage-gated mocked suite |
| `uv build` | Build wheel and allowlisted source archives into `dist/` |
| `make verify-dist` | Build sdist, wheel, and plugin ZIPs, then run `scripts/verify_dist.py --smoke-install --verify-plugins` |
| `make plugin-build` (`.venv/bin/python scripts/build_claude_plugins.py`) | Build the Cowork, Claude Code, and standalone skill ZIPs into `dist/` |
| `make sync` (`.venv/bin/python scripts/sync_skill_helpers.py [--check]`) | Copy `src/regrid/offline/*.py` into the skill's `scripts/` (byte-identical); `--check` fails on drift |
| `make generate` | Regenerate `src/regrid/parcel_fields.py` and the skill's compact `references/fields.json` + addon `*_fields.json` catalogs from `src/regrid/data/` |
| `.venv/bin/python scripts/generate_{parcel,skill}_fields.py [--check]` | Run or drift-check the parcel-fields and skill-catalog generators individually |
| `make eval-validate` (`.venv/bin/python plugins/regrid-research/evals/run.py validate --suite all`) | Validate plugin eval fixtures, schemas, and rubrics |

Coverage includes every SDK and CLI module; XML output is written to ignored `coverage.xml`. E2E tests are separate from `make check`: they require `openssl` and permission to bind a localhost port, generate temporary TLS keys, and verify TLS using a temporary trusted certificate. They do not contact Regrid or incur API charges. Run `make check && make e2e` for the full offline suite. `make live` is a separate, explicitly invoked service check that can incur a parcel charge. Override `PYTHON` if using a virtual environment other than `.venv`.

## CI matrix

CI runs on pull requests and pushes to `main` using Ubuntu with Python 3.12, including the offline `browser-qa` job. A manual run (`workflow_dispatch`) also tests Python 3.11, 3.13, and 3.14 on Ubuntu and Python 3.12 on Windows.

## Release verification snapshot

For Regrid Research 0.9.15 and SDK 0.10.1:

- **Tests:** `make check` passed **3,126 tests** with **99.44%** combined SDK/CLI line/branch coverage (`>= 95.00%` per module across all 24 `src/regrid` modules, `mypy --strict` on 38 files, expanded Ruff lint on 167 files), `make e2e` passed **65**, `make browser-qa` passed **5/5** offline (SRI-verified vendored Leaflet `1.9.4`) and **5/5** with `--live-cdn` (live `unpkg.com` and Esri World_Imagery), `claude plugin validate --strict` passed with **0 warnings**, and the 27 eval fixtures/rubrics validated (normal and `python -O`).
- **Packaging:** `make verify-dist` (`uv build`, `scripts/build_claude_plugins.py`, and `scripts/verify_dist.py --smoke-install --verify-plugins`) verified a 36-file allowlisted sdist (`[tool.hatch.build.targets.sdist]` `only-include`, including all 5 bundled US field catalog JSON files), a 35-file wheel, an isolated wheel CLI smoke install with 0 leaked local files, and all 3 deterministic plugin/skill archives (`30`, `30`, and `22` files).
- **Live (zero-token & authorized, `2026-12-30`, SDK `0.10.1`):** zero-token `make schema-check` (0 parcel charges) passed all 5 public US `/schemas/*` endpoints with `0` missing, `0` extra, and `0` type differences (`parcel` 169, `zoning` 26, `building` 19, `address` 37, `enhanced_ownership` 60); authorized `make doctor` and `make live` passed end-to-end using `x-regrid-token` header authentication (`169` schema definitions, `0` type differences, geometry present, observed record delta `1`). Earlier `2026-12-15` 4-request read-only Tileserver probe (0 parcel charges, SDK `0.8.0`) re-confirmed `tilejson` (`mvt`) HTTP 200 (`1` template) while `tile` (`.mvt`, zoom 16) and `grid` (UTFGrid, zoom 16) returned `HTTP 403` on `tiles.regrid.com` (unchanged since the `2026-12-13` `make live-full` run on SDK `0.6.1`, which passed 22/24 active checks across `26` requests; prior `2026-11-29` `0.6.0` run passed all 24 active checks including `tile`/`grid` and live `paged_search_typed`).
- **Prior offline model evaluations (authorized, `2026-11-24`, `live_calls: 0`, on `0.9.7`/`0.9.8`):** real Claude CLI (`2.1.331`) evaluations and targeted post-fix retests across Haiku, Sonnet, and Opus are recorded with unedited transcripts and independent rubric grades in [model-eval-0.9.7-report.json](../plugins/regrid-research/evals/results/model-eval-0.9.7-report.json) and [model-eval-0.9.7-retest-report.json](../plugins/regrid-research/evals/results/model-eval-0.9.7-retest-report.json). Post-fix retests passed `17/17` triggers (Haiku & Sonnet), `8/8` feature cases (`36/36` criteria, Sonnet), Opus `structured-handoff` discovery (`PASS`, `$0.2726`), and Sonnet/Opus `checkpoint-correction` discovery (`PASS`; Haiku still skips `SKILL.md` when `support/workflow.py` is staged).
- **Map render & prior Claude Code host check (`2026-12-30` browser QA on `0.9.15`; `2026-12-13` Claude Code on `0.9.10`):** automated headless Chromium/Chrome QA (`make browser-qa`, offline + `--live-cdn`) verified Leaflet init, subject + neighbours outlines, `--all-candidates`, null-geometry markers, area-mismatch banners, adversarial XSS neutralization, SRI enforcement, and 0 console/pageerror logs on `2026-12-30`. Earlier Claude Code (`2.1.346`, `--plugin-dir ./plugins/regrid-research`) check on `0.9.10` verified native HTTP MCP `GET /usage` (1 request, 0 parcels) and `/regrid-research:address-map` end-to-end (1 lookup, 18 Esri tiles, 2 `unpkg.com` assets, 1 parcel outline, 7 info-panel fields, 0 console/page/network errors, 0 token leaks). HTML template and Leaflet rendering are unchanged since `0.9.10`; see [map-hosts-0.9.10.json](../plugins/regrid-research/evals/results/map-hosts-0.9.10.json) and [map-hosts-0.9.15.json](../plugins/regrid-research/evals/results/map-hosts-0.9.15.json).
- **Not run for `0.10.1` / `0.9.15`:** fresh `make live-full` against `0.10.1` (`tile`/`grid` returned `HTTP 403` on `2026-12-13` and `2026-12-15`), fresh `0.9.15` Claude Code / Claude apps / Cowork host UI/map checks, fresh offline model evaluations against `0.9.15`, Enterprise typeahead, and Cowork acceptance.
- **Post-release `main` (`b92bb8c`, `2026-12-30`):** local `make check` passed **3,135 tests** (`99.44%` coverage across all 24 `src/regrid` modules, `mypy --strict` on 38 files, Ruff format-check on 168 files), `make eval-validate` passed (`27` synthetic fixtures/rubrics, normal and `python -O`), and manual full-matrix GitHub Actions CI (`workflow_dispatch`, run `52803842044`) passed **6/6** (`check (3.11)`, `check (3.12)` including `make check`, `make e2e`, plugin/dist builds and smoke install, `check (3.13)`, `check (3.14)`, `windows`, and `browser-qa`).

For earlier release verification history and retained reports (`composability-0.5.0-report.json`, `authoring-0.4.0-report.json`, `final-report.json`, `forward-report.json`), see [changelog.md](../changelog.md) and [historical verification](../plugins/regrid-research/evals/README.md#historical-verification).

### Local Claude CLI discovery suite

To run the 24-trial discovery suite locally with an authenticated Claude CLI:

```sh
python3 plugins/regrid-research/evals/run_discovery_claude.py --output /tmp/regrid-discovery-results
```

Use a new output directory for each run. The runner attempts 24 trials across Haiku, Sonnet, and Opus, with a default USD 0.50 CLI budget per trial (plus optional `--model` and `--case` filters for targeted retests). It never loads `.env` or enables Regrid tools. Completed trials still require independent [rubric grading](../plugins/regrid-research/evals/README.md#reproducible-claude-cli-runner); they do not establish Cowork acceptance.

## Live smoke tests (`make doctor`, `make live`, `make live-full`)

Set `REGRID_TOKEN` locally, then run `make live`. The default test address is `24 pennbrook dr haddonfield nj 08033`; optionally set `REGRID_LIVE_ADDRESS` to override it. An unset or blank override uses the default. `make live`, `make live-full`, and `make doctor` load your ignored `.env` through `uv`; exported environment values take precedence. For authenticated CLI calls use `uv run --env-file .env --no-sync regrid usage`; for SDK scripts use `uv run --env-file .env --no-sync python your_script.py`. `make doctor` checks configuration presence only, not token validity with Regrid. Loader errors are suppressed to avoid exposing credentials; failures return a generic diagnostic. Never paste tokens into reports or commit populated environment files.

Check local configuration, then run the explicitly authenticated smoke test:

```sh
make doctor
make live
# Optional: use another known complete US address
REGRID_LIVE_ADDRESS="your complete US property address" make live
```

The `regrid.live` runner fetches the public parcel schema, records usage, looks up one address with `limit=1` and premium datasets disabled, validates the same response using Pydantic and opt-in parcel fields, then checks usage again. It makes at most four requests with no retries, pagination, or expanded searches. A parcel lookup may incur a charge. A single result is not proof of an exact address match, and usage can lag or include concurrent clients. Schema type drift is reported as a count. After the lookup it prints whether the parcel's geometry is present, null (no boundary on file), or absent (the satellite map would fail), without printing coordinates.

Both `make live` and `make live-full` report a record delta only when both usage responses include result counts and the same billing-cycle start and end dates. If either summary lacks a count or date, or the cycle changes, the runner reports `comparable record counters unavailable` and can still succeed.

Output contains only status and aggregate counts, not credentials, addresses, owners, response bodies, or exception details. HTTP logging is disabled in the runner process. The underlying `regrid.live` module exits `2` for a missing or placeholder token before any network request, `1` for request/validation failures, and `0` on success. The `Makefile` recipe wraps any nonzero module or environment-loader result in a generic failure; do not rely on the module's exit code propagating through `make live`. If lookup or validation fails, final usage is still attempted. Tiles and premium datasets are not tested. This target runs separately from ordinary checks and local HTTPS E2E tests.

`make live-full` (`regrid.live_full`) exercises every read-only endpoint, including POST search, paging, tiles, and a deliberately invalid token, in about 26 requests with a hard cap of 30; it can incur a few parcel and tile charges, every search returns one or two records without premium datasets, and Enterprise typeahead runs only with `REGRID_LIVE_ENTERPRISE=1`. Its output has the same privacy rules as `make live` and adds `PASS`/`FAIL`/`SKIP`/`NOTE` lines with counts and status codes only, never addresses, coordinates, identifiers, owners, or response bodies.
