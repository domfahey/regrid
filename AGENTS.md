# Repository Guidelines

## Project Structure & Module Organization

Python source lives in `src/regrid/`. `client.py` owns HTTPX transport, authentication, read-only client config properties (`base_url`, `tiles_base_url`, `timeout`), and raw responses; `endpoints.py` maps API operations and exposes stateless `validate_query_offline()`; `paging.py` owns explicit opt-in bounded cursor pagination (`paged_search`, `paged_search_typed`, `partial_paged_result`, `PagingError`); `grids.py` handles TileJSON-driven UTFGrid discovery. Strict request validation lives in `requests.py` and `config.py`, while `_uuid.py` provides the shared strict `parcel_uuid()` validator for `endpoints.py` and `parcel_fields.py`. `catalog.py`, `data/parcel_fields.json`, addon `data/{zoning,building,address,enhanced_ownership}_fields.json`, generated `parcel_fields.py`, and `query_catalog.py` own the packaged US field catalogs and opt-in validation. `models.py` defines Pydantic response models; `typed.py` exposes `TypedRegridClient`. `cli.py` and `__main__.py` provide command-line entry points; `doctor.py`, `schema_check.py`, `live.py`, and `live_full.py` provide local setup checks, zero-token public schema-drift checks, and opt-in bounded live smoke tests, sharing the `suppress_logging()` helper in `_diagnostics.py` across `schema_check.py`, `live.py`, and `live_full.py`. `offline/` holds the standard-library-only helpers (`map.py`, `fields.py`, `freshness.py`). They never import `regrid` and are the source of the skill's bundled scripts.

Tests live in `tests/`, grouped by module. Consult `README.md` for usage, `architecture.md` for design boundaries, and `REFERENCE.md` for supplied API details. Build artifacts belong in ignored `dist/`. Canonical Claude skills, contracts, helper scripts, and evaluation fixtures live in `plugins/regrid-research/`; `scripts/build_claude_plugins.py` builds the three plugin/skill archive variants.

## Scope

US parcel data only. Prioritize US endpoints; keep existing Canadian routes working
but do not extend them. Do not add Regrid Global (international) or Batch
Processing API support unless the user explicitly asks.

## Build, Test, and Development Commands

- `make install`: install the editable package and development dependencies using uv.
- `make format`: format Python with Ruff; `make lint` checks expanded Ruff lint rules (`E4`, `E7`, `E9`, `F`, `I`, `B`, `C4`, `UP`, `PIE`, `DTZ`, `RUF007/015/028/059`).
- `make typecheck`: run `mypy --strict` on `src/`, `scripts/`, `plugins/regrid-research/evals/`, and `plugins/regrid-research/skills/property-research/scripts/`.
- `make check`: run lint, formatting checks, type checking, and coverage-gated mocked tests.
- `make e2e`: run CLI subprocess and local HTTPS tests; requires OpenSSL and localhost socket access.
- `make browser-qa`: run opt-in Playwright headless-browser QA tests (`tests/test_map_browser.py`, `@pytest.mark.browser`, excluded from `make check` and non-e2e CI; runs in CI via a dedicated Ubuntu Python 3.12 `browser-qa` job; requires optional `browser` dependency group and Chromium/Chrome; offline route-intercepted by default using `tests/fixtures/leaflet-1.9.4/`, or run `.venv/bin/python -m pytest -m browser --live-cdn`).
- `make schema-check`: run zero-token live drift check across all 5 public US `/schemas/*` catalogs against bundled snapshots (`python -m regrid.schema_check`).
- `uv build`: produce wheel and allowlisted source archives (`[tool.hatch.build.targets.sdist]` `only-include` in `pyproject.toml`, enforced by `tests/test_claude_plugins.py` and `scripts/verify_dist.py` in CI).
- `make verify-dist`: build sdist, wheel, and plugin ZIPs and run `scripts/verify_dist.py --smoke-install --verify-plugins`.
- `.venv/bin/regrid --help`: inspect CLI commands without calling Regrid.
- `make sync` / `.venv/bin/python scripts/sync_skill_helpers.py [--check]`: copy `src/regrid/offline/*.py` into the skill's `scripts/`. Edit only the `src/regrid/offline/` source, never the skill copy; a test fails on drift.
- `make generate`: regenerate `src/regrid/parcel_fields.py`, the skill's `references/fields.json`, and the four addon `references/*_fields.json` catalogs after editing `src/regrid/data/*_fields.json` (or run `.venv/bin/python scripts/generate_parcel_fields.py [--check]` / `.venv/bin/python scripts/generate_skill_fields.py [--check]` directly).

## Coding Style & Naming Conventions

Target Python 3.11+. Use four-space indentation, 100-character lines, and type annotations. Use `snake_case` for functions/modules and `PascalCase` for classes. Let Ruff manage formatting and imports.

Preserve dictionary responses and CLI JSON compatibility. CLI commands that call the API print `regrid: requests made: N` on stderr, counted with `RegridClient.request_count`. It is the last stderr line, except in `address-map` and `freshness`, which can print final notes (`address-map`) or error lines afterward; offline commands (`map`, `export`, `fields`, `merge`, `validate-query`) never construct a client. Check output paths before sending any request, never overwrite a response file with its own output, and refuse overwriting existing output files without `--replace` (`map`, `export`, `merge`, `address-map`, `tile`) using atomic non-symlink writes. Keep strict, endpoint-specific request models separate from forward-compatible response models. Retain unknown response fields and distinguish omitted values from explicit nulls.

## Testing Guidelines

Use pytest with `test_*.py` files and `test_*` functions. Add regression tests for behavior changes, especially request serialization, validation, and credential redaction. Use `httpx.MockTransport`; ordinary tests must not contact Regrid.

`make test` requires at least 95% combined line and branch coverage overall and for every individual module in `src/regrid` (`scripts/check_module_coverage.py`). `src/regrid/offline/` counts toward coverage. The skill-only `workflow.py` is tested but excluded. CI runs Ubuntu Python 3.12 on PRs and main pushes (make check, e2e, plugin builds, uv build, and dist verification), plus the dedicated Ubuntu Python 3.12 browser-qa job. Manual workflow_dispatch additionally runs the Python 3.11, 3.13, and 3.14 test/e2e matrix and the Windows Python 3.12 non-e2e suite. Mark POSIX-only assertions with `skipif(os.name == "nt")`. Mark HTTPS integration tests `e2e`; they run separately. Report blocked tests explicitly rather than treating them as passed.

## Plugin Changes

Keep skill instructions concise and load references conditionally. Preserve legacy
handoff compatibility and shared request accounting; changes to the schema and
helper must agree. The SDK and plugin have independent versions.

- Build archives: `make plugin-build` (or `.venv/bin/python scripts/build_claude_plugins.py`).
- Focused checks: `.venv/bin/python -m pytest tests/test_claude_plugins.py tests/test_regrid_workflow.py tests/test_regrid_workflow_composition.py tests/test_regrid_map.py tests/test_skill_helper_sync.py tests/test_cli_docs.py tests/test_mcp_docs.py tests/test_regrid_feature_evals.py tests/test_regrid_discovery.py tests/test_regrid_discovery_claude.py tests/test_offline_fields.py tests/test_offline_freshness.py tests/test_cli_offline.py tests/test_cli_freshness.py`.
- Plugin commands live in `plugins/regrid-research/commands/`. They ship in the Claude Code and Cowork archives, not the standalone skill. `references/cli.md`'s command map is checked against the real CLI parser.
- Validate packet fixtures and rubrics: `make eval-validate` (or `.venv/bin/python plugins/regrid-research/evals/run.py validate --suite all`; also checks `composability-regressions.json`, `composability-rubric.json`, `discovery-rubric.json`, and Canadian-route guards, including under `python -O`).
- Validate plugin structure, when Claude CLI is installed: `claude plugin validate ./plugins/regrid-research --strict`.

Run `make check` after helper/schema changes; `make install` includes the development
JSON Schema validator. The shipped helper remains standard-library-only. Follow
[evals/README.md](plugins/regrid-research/evals/README.md) for discovery and
composability scenarios; the packet fixture command above does not execute those
model evaluations. Report fixture validation, structural checks, offline model
decisions, and actual Claude/Cowork acceptance separately. Record map host checks
in `evals/results/map-hosts-<version>.json` as `verified`, `failed` or `not_run`
(prune superseded intermediate all-`not_run` records when cutting a release, keeping
the last verified browser record plus the current version). Never label a skipped
or blocked gate passed. Do not invoke credentialed or model-billed evaluations
without task authorization. Keep generated ZIPs and credentials out of commits.

## Commit & Pull Request Guidelines

Follow the existing Conventional Commit style: `feat:`, `fix:`, `docs:`, `test:`, or `chore:` with a concise description. Preserve unrelated changes and commit only authorized work.

PRs should explain behavior changes, compatibility effects, and verification results; link relevant issues. Update usage documentation and `changelog.md` for user-visible changes. Screenshots are unnecessary unless they clarify output.

## Security & Configuration

Never commit secrets. Use `REGRID_TOKEN` and placeholder-only `.env.sample`; local `.env`, `.gstack/`, and `.superpowers/` paths are ignored. `make live`, `make live-full`, and `make doctor` explicitly load `.env` through uv. For authenticated CLI/API work, use `uv run --env-file .env --no-sync regrid ...` or `uv run --env-file .env --no-sync python ...`. Never display or inspect the token; load it only into the child process. The SDK and CLI do not load `.env` themselves. Parcel API v2 sends credentials in the `x-regrid-token` HTTP header and Tileserver v1 uses the `token` query parameter; do not log token-bearing URLs or request headers. Preserve bounded requests, disabled redirects, and explicit pagination/retries.
