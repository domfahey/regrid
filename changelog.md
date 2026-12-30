# Changelog

User-visible changes are grouped by release using the categories from [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Version numbering follows [Semantic Versioning](https://semver.org/); the current `0.x` API remains under development.

The Python SDK/CLI and the Regrid Research plugin are versioned independently. The latest tagged releases are SDK `0.10.0` (`sdk-v0.10.0`) and Regrid Research `0.9.14` (`regrid-research-v0.9.14`); the first were SDK `0.3.0` and Regrid Research `0.8.0`. Keep pending changes under Unreleased until the next release is prepared.

## Unreleased

### Added

- **Distribution & plugin verification (`Makefile`, `scripts/verify_dist.py`, `.github/workflows/ci.yml`)**: added `make verify-dist` and `scripts/verify_dist.py --verify-plugins` (enabled in CI on Python 3.12) to verify built Cowork, Claude Code, and standalone skill ZIPs in `dist/` for archive integrity, required layout, credential-free `.mcp.json` templates, and embedded secrets.

### Changed

- **Development tooling & internal hygiene (`pyproject.toml`, `plugins/regrid-research/skills/property-research/scripts/workflow.py`, `tests/conftest.py`)**: raised the `ruff` dev dependency floor to `>=0.13` to match enabled `RUF059`, collapsed duplicated dict/list traversal branches in `workflow.py` (`_check_json_value()` and `_clone_json()`), and removed the unused `_eval_markexpr` test helper from `tests/conftest.py`.

### Fixed

- Neighbour matching falls back to the full US parcel path when either record lacks a non-blank `ll_uuid`, ignoring conflicting `path` values, feature IDs, and city or county paths (leaving uncertain outlines visible with a possible-duplicate warning). `feature_uuid()` ignores whitespace-only `ll_uuid` values, and `load_neighbours()` validates `subject_ids` inputs and subject US scope with `MapError`.

- Replacing a supplementary Unicode field name with its raw surrogate pair no longer causes a schema cache lookup error.

- Direct schema definitions reflect reordered fields and nested example keys after edits.

- Malformed list and object TileJSON formats now return the standard format validation error.

- List and object schema selectors raise the same validation error as other unknown schema names.

- Query geometry validation rejects non-JSON objects that option serialization previously converted into request data.

- Addon catalog lookup uses the schema string value for the packaged filename.

- Public schema requests use the selected schema string even when supplied as an enum.

- UTFGrid coordinate placeholders use the validated integers even for numeric enums.

- Tile paths use validated coordinates and extensions when callers supply enum members.

- Scalar parcel filters send string and numeric enum values consistently with array filters.

- The plugin builder and verifier reject NaN and Infinity literals in JSON manifests.
- Discovery readers reject non-finite trace numbers before they can produce invalid JSON records.
- Manual discovery records reject non-object event lines consistently with the automated runner.
- Manual and automated discovery trials reject conflicting JSON keys in trace events, including duplicate terminal statuses.
- Discovery validation and staging reject blank or non-text tasks before creating trial workspaces.
- Plugin builds and distribution checks reject duplicate JSON keys in manifests and MCP configurations.
- Distribution checks report corrupt LZMA streams in wheels and plugin ZIPs as archive errors.
- GET and POST smoke comparisons treat decimal strings and integers as the same parcel ID and keep booleans distinct.
- Direct calls to `load_neighbours` accept unmodified subject UUIDs just like the map renderer.
- SDK report details reject non-string object keys before transmission to prevent duplicate JSON keys.
- A non-object parcel in a later page now returns an error and preserves the earlier pages for recovery.
- Paging now retains shared records and removes records linked only to trimmed parcels across UUID spelling differences.
- Full smoke lookups recognize the same parcel across compact and mixed-case UUID spellings.
- Neighbour maps exclude the subject even when its UUID changes case or uses compact notation. Exported spelling stays unchanged.
- Reusing SDK clients no longer consumes the full smoke check’s request budget with earlier calls.
- Full smoke searches fail on malformed feature entries even when the first result is valid.
- The full smoke check accepts long zero-padded decimal page IDs consistently with the SDK pager.
- Unhashable paging operations now produce the same invalid-operation error as unknown names.
- SDK response decoding rejects duplicate JSON keys that could hide an API error or discard results.
- Freshness rejects duplicate JSON keys in saved county data and preserves ambiguous explicit cache files.
- Offline map, export and merge reject duplicate JSON keys before conflicting IDs or fields can silently replace each other.
- Paging rejects a shared progress and request dictionary before it can erase request options.
- Bounded searches reject invalid progress containers before clearing them or making a request.
- Packet and composability validation require nonblank text for the request and context.
- Standalone fields and freshness commands report output encoding errors without a traceback.
- Manual discovery commands report JSON nesting failures when reading or serializing records.
- Matching empty or non-text input hashes now leave discovery comparisons incomplete.
- Freshness limits cache reads to the original file size and discards changed snapshots.
- Discovery comparisons reject malformed model lists and synthetic placeholders.
- Failed checkpoint writes check file identity before removing a partial file on systems without hard links.
- Checkpoint loading rejects duplicate JSON keys so one request total cannot silently replace another.
- Custom field catalogs reject duplicate JSON keys before query validation, lookup or search.
- Discovery validation and trial setup reject duplicate case IDs before selecting a prompt or invoking the CLI.
- Trigger validation checks IDs and prompts for nonblank text before checking uniqueness.
- Discovery validation rejects blank and non-text critical failure criteria.
- The discovery runner keeps valid events around a trace line that exceeds the JSON nesting limit.
- Discovery metadata rejects blank values and preserves apostrophes within unquoted text.
- Discovery staging recognizes closing frontmatter markers only on their own line.
- Wheel and plugin checks report encrypted ZIP entries and unsupported compression without a traceback.
- Distribution checks report excessively nested plugin and smoke-test JSON as validation failures.
- Plugin builds reject metadata encodings that would fail UTF-8 archive verification before publishing ZIPs.
- Field generators limit stale output reads to the expected byte count plus one.
- Distribution verification rejects files that also serve as directories, regardless of archive order.
- Field generation replaces each output atomically so rewriting a linked target preserves the other file.

- SDK GeoJSON strings reject duplicate keys before a second geometry can silently replace the first.
- Parcel lookup rejects malformed numeric UUID spellings before they can be converted to another ID and sent.
- UTFGrid discovery reports malformed IDNA hostnames through the sanitized template error.
- Opt-in parcel validation rejects UUIDs containing signs, underscores, numeric prefixes or non-ASCII digits.
- CLI JSON arguments and standalone `fields.py validate-query` inputs reject repeated object keys so later values cannot silently replace earlier filters.
- Fixture validation no longer accepts JSON true as schema version 1.
- Evaluation packets now reject malformed grading criteria just like composability fixtures.
- Manual discovery recording rejects model aliases even when padded with whitespace.
- The 15-minute discovery suite budget now includes the CLI version probe.
- The discovery runner skips trials if the version probe returns only whitespace.
- Discovery trace readers preserve Unicode line separators inside JSON strings.
- Plugin rebuilds publish each ZIP atomically so interrupted or overlapping writes cannot corrupt it.
- Plugin builds and verification reject Unicode digits and leading zeros in release versions.
- The coverage gate rejects impossible percentages before converting them to floats.
- Smoke checks retain same-cycle usage deltas when unrelated response metadata changes.

- The full smoke check fails immediately if the first page does not advance strictly beyond offset zero.

- Workflow updates check each distinct prior observation once when rejecting conflicting evidence.

- Workflow creation rejects malformed input ID containers before a string can be split into individual row IDs.

- Workflow checkpoints accept resubmitted tuple evidence after JSON reload while still distinguishing booleans from numbers.

- Overlapping schema and smoke checks keep request logging disabled until all checks finish and restore the original logging level.

- Query validation rejects nested object keys that would serialize to the same name and silently lose an operand.
- The pager now removes list entries linked only to trimmed parcels, just as it does for FeatureCollections.
- On filesystems without hard links, failed exclusive writes check file identity before removing partial output.
- Paging and offline merge recognize numeric parcel IDs even when leading zeros exceed Python's integer digit limit.
- Direct schema maps containing a field named `schema_` no longer acquire a null `schema` during serialization.
- County date lookup now skips records rejected by the verse feature type check.
- Parcel area checks now accept differences of exactly 5% in either direction.
- **UTFGrid credential path boundary (`src/regrid/grids.py`)**: when `tiles_base_url` has a non-root path, `grid()` now rejects TileJSON templates that resolve outside that path (sibling paths, dot segments, encoded `/`) or contain nested percent-encoding such as `%252e` before sending the account token.
- **Root-level `ll_uuid` in offline maps (`src/regrid/offline/map.py`, synced `scripts/map.py`)**: `feature_uuid()` and CSV/GeoJSON export now fall back to a feature-root `ll_uuid` after `properties` and `properties.fields`, matching `paging.py`, so such subjects export their identifier and are excluded from neighbours.
- **Paging preflight matches the bounded pager (`src/regrid/endpoints.py`)**: `validate_query(..., paging=True)`, `validate_query_offline(..., paging=True)`, and `regrid validate-query --paging` now raise `QueryPagingError` for `offset_id`, `return_count=True`, or `return_parcels=False` (which `paged_search()` rejects), and an explicit `offset_id` alongside an `order` filter is reported as a paging conflict rather than a plain `ValueError`.
- **Overflowing JSON numbers in offline maps (`src/regrid/offline/map.py`, synced `scripts/map.py`)**: saved responses with exponent-overflow literals such as `1e999` are now rejected as non-finite at load time, so `map` no longer displays `inf` facts while `export`/`merge` reject the same file.
- **Coherent antimeridian map rendering (`src/regrid/offline/map.py`, synced `scripts/map.py`)**: computed the `+360` antimeridian longitude shift once across all displayed subject geometries, fallback marker points, and neighbour outlines in `render_html()` so adjacent parcels on opposite sides of `180°` stay aligned.
- **Schema check error classification (`src/regrid/schema_check.py`)**: validated `--base-url` via `ClientSettings` before constructing `RegridClient` so transport/proxy initialization `ValueError`s report `FAIL schema check initialization` (exit `1`) rather than `invalid --base-url` (exit `2`).
- **Documentation alignment (`README.md`, `AGENTS.md`, `docs/adr/0001`–`0003`, `docs/proposals/020`, `docs/parcel-schema-guidance.md`)**: documented `paging stopped: record budget reached` in ADR `0003` and `README.md`, updated ADR `0001`–`0002` version notes, recorded Cycle 2 updates in Proposal `020`, and linked Proposal `021` from `docs/parcel-schema-guidance.md`.

## [SDK 0.10.0][sdk-v0.10.0] and [Regrid Research 0.9.14][regrid-research-v0.9.14] - 2026-12-26

Minor SDK/CLI release adding stdlib offline US `/parcels/query` filter validation (`regrid.offline.fields.validate_filter_structure()`, `validate_catalog_filters()`, `validate_query_filters()`, and `fields.py validate-query`) shared as the single source of truth with `regrid.query_catalog` (Proposal 022 Option A, PR #57), alongside Cycle 3 hardening across `scripts/verify_dist.py`, CLI JSON stdout encoding and finite JSON parsing (`src/regrid/cli.py`), offline map export UTF-8 `MapError` wrapping (`src/regrid/offline/map.py`), and bounded signed-64-bit `offset_id` validation & paging cursor guards (`src/regrid/requests.py`, `src/regrid/paging.py`) (PR #56), paired with Regrid Research `0.9.14` shipping synced `scripts/fields.py validate-query`, `scripts/map.py` UTF-8 export hardening, and updated `mcp-tools.md`/`SKILL.md`/`cli.md` routing. Verified at release:
- zero-token live `make schema-check` on `2026-12-26` (0 credentials, 0 parcel charges): all 5 public US `/schemas/*` catalogs passed with `0` missing, `0` extra, and `0` type differences (`parcel` 169, `zoning` 26, `building` 19, `address` 37, `enhanced_ownership` 60)
- authorized `make doctor` and `make live` on `2026-12-26` against SDK `0.10.0` using `x-regrid-token` header auth (`169` schema definitions, `0` type differences, geometry present, observed record delta `1`)
- `make check` (`2,785` mocked tests, `99.43%` combined coverage, all 22 module gates `>= 95.00%`, `mypy --strict` on 36 files, expanded Ruff on 163 files), `make e2e` (`64` passed), `make browser-qa` (`5/5` passed offline using SRI-verified Leaflet `1.9.4` fixtures and `5/5` passed with `--live-cdn` against live `unpkg.com` and Esri World_Imagery), `make eval-validate` (`27` fixtures/rubrics, normal and `python -O`), `claude plugin validate --strict` (`0` warnings), and `scripts/verify_dist.py --smoke-install` (`34`-file sdist, `33`-file wheel, isolated wheel install PASS)

Unverified at release:
- fresh `make live-full` against `0.10.0` (`tile`/`grid` returned `HTTP 403` during the `2026-12-13` `make live-full` run on `0.6.1` and the `2026-12-15` 4-request Tileserver probe on `0.8.0`; prior `2026-11-29` `0.6.0` run passed all 24 active checks)
- fresh Claude Code, Claude apps, and Cowork host UI/map checks against `0.9.14` (HTML template and Leaflet rendering are unchanged since `0.9.10` and `make browser-qa` verified plain-browser rendering offline and `--live-cdn` on `2026-12-26`; last verified Claude Code host check was `2026-12-13` on `0.9.10` in `map-hosts-0.9.10.json`; `claude_apps` and `cowork` remain `not_run`)
- Enterprise typeahead (`/parcels/typeahead`) and fresh offline model evaluations against `0.9.14` (last real Claude CLI model evals were recorded for `0.9.7`/`0.9.8` on `2026-11-24`)

### Added

- **Stdlib offline query-filter validation (`regrid.offline.fields`, synced `scripts/fields.py`, `Proposal 022` Option A)**: added `validate_filter_structure()`, `validate_catalog_filters()`, `validate_query_filters()`, and the `fields.py validate-query` subcommand (`--fields JSON|@FILE`, `--allow-unknown-fields`, `--paging`, `--catalog FILE`, rejecting non-parcel `--schema`) so Cowork and standalone-skill installs can validate US `/parcels/query` filters offline without third-party dependencies, matching `regrid validate-query` 4-key stdout JSON and sanitized zero-value-echo error invariants; refactored `regrid.query_catalog.validate_catalog_filters()` to delegate to `regrid.offline.fields.validate_catalog_filters()` via a precomputed read-only `PARCEL_FIELDS` index so SDK, CLI, and skill share one canonical rule table.
- **Proposal 022 (`docs/proposals/022-stdlib-offline-query-validation.md`)**: documented maintainer options and recorded acceptance/implementation of Option A for offline `fields.py validate-query`.

### Fixed

- **Distribution verification hardening (`scripts/verify_dist.py`)**: expanded `_is_forbidden_path()` to reject case-insensitive `.env*`, `*.pem`, `*.key`, `secrets*.json`, `credentials*.json`, `.DS_Store`, and hidden dotfiles (preserving top-level `.gitignore`), added `rg_` token and PEM private-key byte scans across sdist and wheel members, rejected non-regular Unix file modes in wheels (`S_IFIFO`/`S_IFCHR`/`S_IFBLK`/`S_IFSOCK`/`S_IFDIR`), drained sdist gzip streams to EOF to verify CRC-32/ISIZE trailers and catch `EOFError`/`zlib.error`, and hardened `smoke_install_wheel()` (`wheel_path.resolve()`, raw-bytes capture with explicit UTF-8 stdout decoding, stripping `REGRID_TOKEN` from child `env`, and a 120s timeout without context leakage).
- **CLI JSON stdout encoding & finite JSON parsing (`src/regrid/cli.py`)**: validated UTF-8 inside `_dumps_indented()` (raising outside `except` so `__context__` never retains payloads), routed all CLI JSON stdout (including `--max-records` partial recovery, which also catches `OSError` to preserve stderr accounting on broken pipes) through `_print_json()` with ASCII-escape fallback on narrow codepages such as Windows `cp1252`, and rejected non-finite JSON numbers (`NaN`, `Infinity`, `-Infinity`, `1e400`) inside `_object()`.
- **Offline map export UTF-8 error wrapping (`src/regrid/offline/map.py`, synced `scripts/map.py`)**: wrapped `UnicodeEncodeError` in `export()` (CSV and GeoJSON), `_write_atomic()`, and `_encode_merged_json()` as fixed-invariant `MapError` with `__context__ is None`.
- **Bounded `offset_id` validation & paging cursor guard (`src/regrid/requests.py`, `src/regrid/paging.py`)**: capped `Offset` (`offset_id`) at signed 64-bit PostgreSQL `bigint` max (`MAX_OFFSET_ID = (1 << 63) - 1`) so oversized integers such as `10**5000` fail deterministically in `safe_validate` and `validate_query_offline` instead of crashing inside `httpx.QueryParams`, and stopped `paged_search()` cleanly with `complete=False` when a response returns a parcel `id` exceeding `MAX_OFFSET_ID` instead of failing page 2 validation.

## [SDK 0.9.0][sdk-v0.9.0] and [Regrid Research 0.9.13][regrid-research-v0.9.13] - 2026-12-21

Minor SDK/CLI release adding offline multi-page response merging (`regrid merge`, `regrid.offline.map.merge_responses`), stateless offline query validation (`regrid validate-query`, `regrid.endpoints.validate_query_offline`), zero-token 5-catalog public schema-drift checking (`regrid.schema_check`, `make schema-check`), grounded parcel catalog `units` (26 fields) and local-search `aliases` (48 fields), 9 additive typed addon response fields, `mypy --strict`, expanded Ruff lint checks, CI distribution/smoke-install verification (`scripts/verify_dist.py`), and a dedicated Ubuntu `browser-qa` CI job (PR #53–#54), paired with Regrid Research `0.9.13` syncing `scripts/map.py merge`, `scripts/fields.py` alias lookup, iterative `workflow.py` cloning (~3.6× faster batch loops), `/regrid-research:owner-portfolio` Step 1/4 fixes, and documentation/reference alignment. Verified at release:
- zero-token live `make schema-check` on `2026-12-21` (0 credentials, 0 parcel charges): all 5 public US `/schemas/*` catalogs passed with `0` missing, `0` extra, and `0` type differences (`parcel` 169, `zoning` 26, `building` 19, `address` 37, `enhanced_ownership` 60)
- authorized `make doctor` and `make live` on `2026-12-21` against SDK `0.9.0` using `x-regrid-token` header auth (`169` schema definitions, `0` type differences, geometry present, observed record delta `1`)
- `make check` (`2,640` mocked tests, `99.41%` combined coverage, all 22 module gates `>= 95.00%`, `mypy --strict` on 36 files, expanded Ruff on 157 files), `make e2e` (`64` passed), `make browser-qa` (`5/5` passed offline using SRI-verified Leaflet `1.9.4` fixtures and `5/5` passed with `--live-cdn` against live `unpkg.com` and Esri World_Imagery), `make eval-validate` (`27` fixtures/rubrics, normal and `python -O`), `claude plugin validate --strict` (`0` warnings), and `scripts/verify_dist.py --smoke-install` (`34`-file sdist, `33`-file wheel, isolated wheel install PASS)

Unverified at release:
- fresh `make live-full` against `0.9.0` (`tile`/`grid` returned `HTTP 403` during the `2026-12-13` `make live-full` run on `0.6.1` and the `2026-12-15` 4-request Tileserver probe on `0.8.0`; prior `2026-11-29` `0.6.0` run passed all 24 active checks)
- fresh Claude Code, Claude apps, and Cowork host UI/map checks against `0.9.13` (HTML template and Leaflet rendering are unchanged since `0.9.10` and `make browser-qa` verified plain-browser rendering offline and `--live-cdn` on `2026-12-21`; last verified Claude Code host check was `2026-12-13` on `0.9.10` in `map-hosts-0.9.10.json`; `claude_apps` and `cowork` remain `not_run`)
- Enterprise typeahead (`/parcels/typeahead`) and fresh offline model evaluations against `0.9.13` (last real Claude CLI model evals were recorded for `0.9.7`/`0.9.8` on `2026-11-24`)

### Added

- **Offline multi-page response merge (`regrid.offline.map.merge_responses`, `regrid merge`, synced `scripts/map.py merge`)**: added offline merging of saved multi-page Regrid parcel responses (`INPUT [INPUT ...] --output OUTPUT [--replace]`) with canonical parcel-ID and sibling deduplication, non-parcel key preservation, and atomic non-symlink output protection; updated `/regrid-research:owner-portfolio` Step 4 to merge multi-page MCP responses before CSV export.
- **Offline CLI query validation (`regrid.endpoints.validate_query_offline`, `regrid validate-query`)**: added stateless offline query and paging validation without constructing a client or requiring `REGRID_TOKEN`.
- **Zero-token public schema-drift check (`regrid.schema_check`, `make schema-check`, `regrid.live_full`)**: added `python -m regrid.schema_check` comparing all five live public US `/schemas/*` endpoints (`parcel`, `zoning`, `building`, `address`, `enhanced_ownership`) against bundled snapshots without credentials or parcel charges, and extended `regrid.live_full` to check all five catalogs using UTC dates.
- **Parcel catalog `units` and local search `aliases` (`regrid.catalog`, `src/regrid/data/parcel_fields.json`, `scripts/generate_skill_fields.py`, `regrid.offline.fields`)**: added grounded `units` on 26 parcel fields (143 explicitly `null`) and human-readable `aliases` on 48 fields matched strictly during local `regrid fields search` / `fields.py search` lookup (never rewritten into API field names).
- **CI, distribution, and plugin-builder verification (`scripts/verify_dist.py`, `.github/workflows/ci.yml`, `tests/test_claude_plugins.py`)**: added wheel/sdist member verification and isolated wheel install smoke tests in CI, a dedicated Ubuntu Python 3.12 `browser-qa` CI job running offline headless Playwright map QA, and security-guard regression tests for `scripts/build_claude_plugins.py`.
- **Proposal 021 (`docs/proposals/021-county-coverage-helper.md`)**: documented maintainer options (bounded live fetcher vs offline CSV parser vs defer) for an optional county-level parcel attribute coverage helper keyed by `ParcelField.coverage_column`.

### Changed

- **Typed addon response models (`src/regrid/models.py`, `docs/model-coverage.md`)**: additively declared all 9 live-observed `/schemas/*` addon fields (`ZoningProperties` +5: `geoid`, `zoning_objective`, `permitted_land_uses`, `permitted_land_uses_as_of_right`, `permitted_land_uses_conditional`; `MatchedAddress` +3: `a_dp_digits`, `a_dp_check`, `regrid_address_uuid`; `BuildingProperties` +1: `ed_max_height`) with a catalog-to-model parity test in `tests/test_complete_models.py`.
- **Static analysis & Pydantic hygiene (`pyproject.toml`, `src/regrid/catalog.py`)**: enabled `mypy` `strict = true`, expanded Ruff lint checks (`B`, `C4`, `UP`, `PIE`, `DTZ`, `RUF007/015/028/059`), and replaced soft-deprecated Pydantic `populate_by_name=True` on `AddonCatalog` with `validate_by_name=True, validate_by_alias=True`.
- **Workflow helper performance (`plugins/regrid-research/skills/property-research/scripts/workflow.py`)**: replaced `copy.deepcopy` with iterative `_clone_json()` and fast-path validation for batch ledger loops (~3.6× faster at `N=250`).

### Fixed

- **Documentation & plugin reference accuracy (`plugins/regrid-research/`, `README.md`, `REFERENCE.md`, `AGENTS.md`, `CONTRIBUTING.md`, `architecture.md`, `docs/`, `plans/README.md`, `todos.md`)**: removed the unverified "free count" billing phrasing in `commands/owner-portfolio.md` and documented its `1.1` ledger prerequisite for `kind="diagnostic"` (`upgrade_workflow`); aligned `references/mcp-tools.md`, `references/map.md`, and `SKILL.md` with exact `POST /parcels/area`, `POST /parcels/point`, and `/parcels/path` option support; aligned `references/cli.md` (`--allow-unknown-fields` null-queryable fields and `query --max-records` `order` rejection), `references/batch.md` / `composition.md` (`1.1` diagnostic intro), `PRIVACY.md` (CLI fallback hosts), `evals/README.md` (historical tense and runner filters), `REFERENCE.md` (`x-regrid-token` header auth and `return_parcels=True` default), `docs/utfgrid.md`, `docs/model-coverage.md`, ADRs `0001`/`0002`/`0008`, Proposals `017`–`020`, `AGENTS.md`, `README.md`, `CONTRIBUTING.md`, `architecture.md`, and `todos.md`; added `CLAUDE.md -> AGENTS.md` symlink.
- **Offline map geometry validation (`regrid.offline.map`, synced `scripts/map.py`)**: rejected degenerate outer rings that contain real (`>= 0.01 m²`) interior holes and aligned `geometry_area_sqft()` with `_prune_geometry_with_area()`.
- **Bounded pagination & pre-validation (`regrid.paging`)**: checked `return_count is True` and pre-validated `point`/`area` arguments before emitting budget notes, checked record/request budget exhaustion before extracting the next cursor (emitting `paging stopped: record budget reached`), and fell back to top-level `feature["ll_uuid"]` in `_feature_uuid()` when trimming overrun sibling records.
- **URL port validation & offline freshness UTF-8 safety (`regrid.config`, `regrid.offline.freshness`, synced `scripts/freshness.py`)**: rejected out-of-range TCP ports (`0` and `> 65535`) in `ClientSettings.https_url` and validated UTF-8 inside `freshness._dumps_indented()` so lone surrogates yield clean `freshness:` stderr errors.
- **Plugin command, eval traversal & test harness (`plugins/regrid-research/commands/owner-portfolio.md`, `plugins/regrid-research/evals/_skill_files.py`, `tests/conftest.py`, `tests/test_map_browser.py`)**: updated `/regrid-research:owner-portfolio` Step 1 diagnostic count check to pass `return_parcels=false` (omitting `limit=1`), extracted a shared skill-file traversal helper fixing `discovery.py`'s over-broad ancestor symlink check, switched `tests/test_map_browser.py` to `context.route()` so `context.unroute_all()` cleans up routes reliably, and replaced naive marker parsing in `tests/conftest.py` with a bounded boolean AST evaluator (`tests/test_conftest_markers.py`).

## [SDK 0.8.0][sdk-v0.8.0] and [Regrid Research 0.9.12][regrid-research-v0.9.12] - 2026-12-15

Minor SDK/CLI release bundling offline US addon field catalogs (`zoning`, `building`, `address`, `enhanced_ownership`), full 169-field US parcel metadata gap-fill, and multi-schema `regrid fields --schema` lookup (Plan 018 Phase B, PR #50), paired with Regrid Research `0.9.12` adding `/regrid-research:owner-portfolio`, opt-in Playwright headless-browser map QA (`make browser-qa`), and `.claude-plugin/icon.png` (Proposal 020 Phase B, PR #51). Verified at release:
- authorized `make doctor` and `make live` on `2026-12-15` against SDK `0.8.0` using `x-regrid-token` header auth (`169` schema definitions, `0` type differences, geometry present, observed record delta `1`)
- authorized 4-request read-only Tileserver probe on `2026-12-15` (0 parcel charges): `tilejson` (`mvt`) returned HTTP 200 (`1` template) while `tile` (`.mvt`, zoom 16) and `grid` (UTFGrid, zoom 16) still returned `HTTP 403` on `tiles.regrid.com` (re-confirming the ongoing account entitlement/quota limit first observed `2026-12-13`)
- `make check` (`2,291` mocked tests, `99.37%` combined coverage, all 21 module gates `>= 95.00%`), `make e2e` (`62` passed), `make browser-qa` (`5/5` passed offline using SRI-verified Leaflet `1.9.4` fixtures and `5/5` passed with `--live-cdn` against live `unpkg.com` and Esri World_Imagery), `make eval-validate` (`27` fixtures/rubrics), and `claude plugin validate --strict` (`0` warnings)

Unverified at release:
- fresh `make live-full` against `0.8.0` (`tile`/`grid` still returned `HTTP 403` on `2026-12-15`; prior `2026-12-13` `0.6.1` run passed 22/24 active checks across 26 requests; prior `2026-11-29` `0.6.0` run passed all 24 active checks)
- fresh Claude Code, Claude apps, and Cowork host UI/map checks against `0.9.12` (HTML `render()` output is unchanged since `0.9.10` and `make browser-qa` verified plain-browser rendering on `2026-12-15`; last verified Claude Code host check was `2026-12-13` on `0.9.10` in `map-hosts-0.9.10.json`; `claude_apps` and `cowork` remain `not_run`)
- Enterprise typeahead (`/parcels/typeahead`) and fresh offline model evaluations against `0.9.12` (last real Claude CLI model evals were recorded for `0.9.7`/`0.9.8` on `2026-11-24`)

### Added

- **Opt-in headless-browser map QA harness (`pyproject.toml`, `Makefile`, `tests/conftest.py`, `tests/test_map_browser.py`, `tests/fixtures/leaflet-1.9.4/`)**: added optional `[dependency-groups] browser = ["playwright>=1.49,<2"]`, `@pytest.mark.browser` (excluded from `make check` and `pytest -m "not e2e"`), and `make browser-qa` verifying Leaflet initialization, subject/neighbour outlines, `--all-candidates`, null-geometry markers, area-mismatch banners, adversarial XSS neutralization, clean console/pageerror logs, and SRI-verified offline Leaflet `1.9.4` fixtures (with optional `--live-cdn` mode).
- **Plugin `/regrid-research:owner-portfolio` command (`plugins/regrid-research/commands/owner-portfolio.md`)**: added a bounded US owner-portfolio workflow requiring both an owner string and geographic scope (`path` or `geojson`), starting with a count-only `return_count=true` diagnostic on `/parcels/query` (`fields[owner][ilike]`), requiring explicit record-budget approval with substring and beneficial-owner caveats, paging safely over MCP or CLI, and exporting offline to CSV. Ships in Claude Code and Cowork archives only (`SKILL.md` unchanged at 813 words).
- **Plugin directory icon (`plugins/regrid-research/.claude-plugin/icon.png`, `scripts/build_claude_plugins.py`)**: added a 512x512 square PNG plugin icon included in the Claude Code and Cowork archives, clearing the `ICON_MISSING` warning in `claude plugin validate --strict`.
- **Offline US addon field catalogs (`src/regrid/data/{zoning,building,address,enhanced_ownership}_fields.json`, `regrid.catalog`)**: added bundled snapshots of Regrid's four public US addon schemas (`zoning`: 26 fields, `building`: 19 fields, `address`: 37 fields, `enhanced_ownership`: 60 fields; `observed_date: "2026-12-14"`), typed Pydantic models (`AddonField`, `AddonCatalog`, `ADDON_SCHEMAS`, `load_addon_catalog()`), and compact skill reference catalogs under `plugins/regrid-research/skills/property-research/references/`.
- **Multi-schema offline field lookup (`regrid.offline.fields`, `regrid fields`, synced `scripts/fields.py`)**: added `--schema parcel|zoning|building|address|enhanced_ownership|all` (default `parcel`; `--schema all` tags each returned field with its `schema` and retains overlapping names such as `ll_uuid` and `zoning` across schemas) and rejected conflicting `--catalog` + `--schema` combinations.

### Changed

- **US parcel field catalog gap-fill (`src/regrid/data/parcel_fields.json`)**: verified all 169 US parcel fields on `2026-12-14` against all 15 Regrid category documentation pages and `/docs/filter-parcels-query-by-field`, filling all 109 missing categories and category-specific `documentation_url`s, all 104 missing `standardized` states, all 108 missing `source` values, 90 of 93 missing `queryable` flags (`34` queryable, `132` non-queryable; leaving the three `census_*_school_district` fields explicitly `null` due to an upstream doc discrepancy), and 5 additional documented `preferred_alternatives` (`usecode`, `usedesc`, `zoning`, `unmodified_owner`, `numunits`).
- **Compact field catalog output (`regrid.offline.fields`, `scripts/generate_skill_fields.py`, `plugins/regrid-research/`)**: expanded `fields.py` and generated skill catalogs to include `queryable`, `standardized`, and `preferred_alternatives` where populated (preserving backwards compatibility with older custom catalog files lacking those keys), updated `evals/run.py:packet()` to omit addon `*_fields.json` data payloads when `include_fields=False`, and updated `SKILL.md`, `references/cli.md`, `references/mcp-tools.md`, `references/premium.md`, `docs/parcel-schema-guidance.md`, `README.md`, and `architecture.md`.

## [SDK 0.7.0][sdk-v0.7.0] and [Regrid Research 0.9.11][regrid-research-v0.9.11] - 2026-12-14

Minor SDK/CLI release switching Parcel API v2 authentication to the `x-regrid-token` HTTP header (Proposal 019 Option A, PR #45) with strict printable-ASCII token validation, bundled with audit bug fixes across bounded pagination and `map.area_check()` (PR #46), changelog history reconciliation (PR #47), and Architecture Decision Records + `architecture.md` audit (PR #48). Verified at release:
- authorized `make doctor` and `make live` on `2026-12-14` against SDK `0.7.0` using `x-regrid-token` header auth (`169` schema definitions, `0` type differences, geometry present, observed record delta `1`)
- `make check` (`2,269` mocked tests, `99.36%` combined coverage, all 21 module gates `>= 95.00%`), `make e2e` (`62` passed), `make eval-validate` (`27` fixtures/rubrics), and `claude plugin validate --strict`

Unverified at release:
- fresh `make live-full` against `0.7.0` (prior `2026-12-13` `0.6.1` run passed 22/24 active checks across 26 requests while `tile`/`grid` returned `HTTP 403` on `tiles.regrid.com`; prior `2026-11-29` `0.6.0` run passed all 24 active checks)
- fresh plain-browser map render and Claude Code, Claude apps, and Cowork host UI/map checks against `0.9.11` (HTML `render()` output is unchanged since `0.9.10`; last verified plain-browser and Claude Code host check was `2026-12-13` on `0.9.10` in `map-hosts-0.9.10.json`; `claude_apps` and `cowork` remain `not_run`)
- Enterprise typeahead (`/parcels/typeahead`) and fresh offline model evaluations against `0.9.11` (last real Claude CLI model evals were recorded for `0.9.7`/`0.9.8` on `2026-11-24`)

### Added

- Documentation (`docs/adr/`, `architecture.md`): added 8 Architecture Decision Records (`0001`–`0008`) and index (`docs/adr/README.md`) capturing settled SDK, CLI, offline helper, map/export, freshness cache, transport auth, and plugin design choices, and updated `architecture.md` with the raw-dict return edge, plugin/helper boundary, and enforced CI extension gates.

### Changed

- **SDK & CLI (`regrid.client`, `regrid.config`, `regrid.grids`)**: Parcel API v2 requests now authenticate with the `x-regrid-token` HTTP header instead of a `token` query parameter, removing credentials from Parcel API v2 URLs; Tileserver v1 requests (`tilejson`, `tile`, `grid`) continue using the `token` query parameter, and public `/schemas/*` requests remain unauthenticated. `ClientSettings` now requires tokens to contain only printable ASCII characters without whitespace so malformed or control characters cannot reach HTTP headers (direct SDK callers passing surrounding whitespace now raise `ValueError`; CLI and live runners continue stripping `REGRID_TOKEN`).
- Plugin & docs (`plugins/regrid-research/`, `README.md`, `changelog.md`): updated `cli.md` and `map.md` CSV formula neutralization notes to include LF (`\n`) and leading-whitespace prefixes, recorded `0.6.1`/`0.9.10` verification results (`map-hosts-0.9.10.json` -> `claude_code: verified`), added `map-hosts-0.9.11.json` while pruning superseded `map-hosts-0.9.9.json`, and reconciled historical changelog entries and release-maintenance guidance with git history.

### Fixed

- Bounded pagination (`regrid.paging`): `_merge_page()` now retains non-null scalar or non-collection dict metadata appearing on later pages even when an earlier page contained an explicit `null` for that key (matching list and `FeatureCollection` merging and preserving subsequent shape-change detection).
- Offline parcel map (`regrid.offline.map`, synced to `plugins/regrid-research/skills/property-research/scripts/map.py`): `area_check()` now prunes degenerate rings consistently with `validate_geometry()` and `render()`, so a valid `MultiPolygon` containing a degenerate zero-area member no longer degrades to `"unavailable"` when `area_check()` is called directly.
- Tests (`tests/test_client.py`, `tests/test_cli_docs.py`, `tests/test_regrid_discovery_claude.py`): strengthened transport-failure token redaction coverage across both Parcel API v2 headers and Tileserver v1 query URLs, stripped `omits` parentheticals in CLI option doc drift checks, and restored cross-platform `newline="\n"` verification on `trace.jsonl`.

## [SDK 0.6.1][sdk-v0.6.1] and [Regrid Research 0.9.10][regrid-research-v0.9.10] - 2026-12-13

Patch release bundling audit bug fixes across bounded pagination, GeoJSON/UUID validation, county freshness cache safety, map/export US-scope and polygon-hole validation, Regrid Research record-overrun enforcement, live runner billing-cycle comparisons, and expanded regression test coverage (`2,231` mocked tests; PR #39–#42). Unverified at release:
- live Regrid API checks against `0.6.1` (last authorized live checks were `make live`, `make live-full`, and `paged_search_typed` on `2026-11-29` against SDK `0.6.0`, and direct `/mcp` on `2026-11-24`)
- fresh plain-browser map render and Claude Code, Claude apps, and Cowork host UI/map checks against `0.9.10` (last verified plain-browser and Claude Code host check was `2026-11-29` on `0.9.9`; `claude_apps` and `cowork` remain `not_run`)
- Enterprise typeahead (`/parcels/typeahead`) and fresh offline model evaluations against `0.9.10` (last real Claude CLI model evals were recorded for `0.9.7`/`0.9.8` on `2026-11-24`)

### Changed

- Development & evals (`pyproject.toml`, `plugins/regrid-research/evals/results/`): added `ruamel.yaml>=0.19,<0.20` to the `dev` dependency group for YAML-parsed CI workflow guard tests, added `map-hosts-0.9.10.json`, and pruned the superseded `map-hosts-0.9.3.json` record.

### Fixed

- Bounded SDK and CLI searches count every returned row toward the record budget, including duplicates. They retain the first representation of numeric parcel IDs and preserve metadata first seen on later pages. A missing continuation list or a page larger than requested stops paging with `complete: false`. The typed pager validates each original page before merging or fetching another.
- GET and POST point searches reject malformed GeoJSON positions before transport. Invalid parcel UUID errors no longer retain the rejected input in chained exceptions.
- `regrid freshness --cache` preserves unrelated files and symlinks and checks for changes during validation, including during `--refresh`. It still returns valid fetched dates with a warning. Valid bare responses with null optional fields remain cacheable, and new caches work on filesystems without hard links. An unusable `/verse` response leaves the previous cache intact.
- Maps, neighbour popups (which now also display `Path`), and exports use the cataloged parcel path when needed and check both path locations for US scope before rendering, exporting or requesting neighbours. HTML uses only validated geometry types and coordinates. A polygon whose holes consume its entire area now fails boundary validation, even within a MultiPolygon or when a hole has extra vertices along a straight edge.
- Regrid Research stops new reservations after a provider exceeds an attempt's record limit, even when a later receipt establishes the overrun. Historical consumption and checkpoints remain intact.
- The full live-check runner rejects invalid request caps before dispatch and reports an unknown match when either UUID is missing. Manual discovery comparisons require successful completion in any supplied trace.
- `make live` and `make live-full` no longer report a record delta when both usage summaries omit billing-cycle dates or supply incomplete dates.
- The per-module coverage checker closes its SQLite connection even when loading a corrupt coverage file fails.

## [SDK 0.6.0][sdk-v0.6.0] and [Regrid Research 0.9.9][regrid-research-v0.9.9] - 2026-11-29

Minor SDK/CLI release adding explicit opt-in bounded cursor pagination (`regrid.paging`), raising the minimum Python version to `>=3.11` (with CI across Python `3.11`–`3.14` and full mocked Windows CI), enforcing a 95% per-module coverage gate across all 21 `src/regrid` modules, and bundling security, performance, and Python 3.14 hardening across the SDK, CLI, offline helpers, workflow helper, and eval harness (PR #36 and PR #37). Unverified at release:
- live Regrid API checks against `0.6.0` (last authorized live checks were `make live` and `/mcp` on `2026-11-24`, and `make live-full` on `2026-11-25` and `2026-11-26` prior to PR #37)
- the Claude Code, Claude apps and Cowork host UI/map checks (and Cowork connector header support), plus a fresh plain-browser map render since `0.9.7`/`0.9.9` `map.py` hardening (last plain-browser render check was `0.9.3`)
- Enterprise typeahead (`/parcels/typeahead`) and fresh offline model evaluations against `0.9.9` (last real Claude CLI model evals were recorded for `0.9.7`/`0.9.8` on `2026-11-24`)

### Added

- SDK (`regrid.paging`, `regrid.typed`): added explicit opt-in bounded cursor pagination helpers `paged_search()`, `paged_search_typed()`, `partial_paged_result()`, and `PagingError` (re-exported from `regrid`; single-request `point()`/`area()`/`query()` methods never auto-paginate) and added read-only `request_count`, `base_url`, `tiles_base_url`, and `timeout` properties on `TypedRegridClient` mirroring `RegridClient`.
- Development (`Makefile`): added `make sync`, `make generate`, `make plugin-build`, and `make eval-validate` targets honoring `PYTHON`, and widened `make typecheck` to check `scripts/`, `plugins/regrid-research/evals/`, and `plugins/regrid-research/skills/property-research/scripts/`.

### Changed

- Packaging & CI (`pyproject.toml`, `.github/workflows/ci.yml`): raised minimum Python version from `>=3.10` to `>=3.11` (updating `[tool.mypy] python_version` from `"3.10"` to `"3.11"` and the shipped plugin helper requirement in `SKILL.md`, `plugins/regrid-research/README.md`, and `evals/README.md` from Python `3.10+` to `3.11+`), updated the Ubuntu CI matrix to `['3.11', '3.12', '3.13', '3.14']`, expanded the Windows CI job to the full mocked non-e2e suite (`pytest -m "not e2e"`), switched CI uv setup to SHA-pinned `astral-sh/setup-uv` with dependency caching, removed the unused `build>=1` dev dependency, and simplified `tests/test_claude_plugins.py` to use stdlib `tomllib`.
- Development & CI (`Makefile`, `scripts/check_module_coverage.py`): `make test` and `make check` now enforce at least 95% combined line and branch coverage for every individual module in `src/regrid` alongside the 95% overall gate; added mocked unit tests bringing `doctor.py`, `live.py`, `live_full.py`, and `offline/fields.py` above 95% coverage.
- Performance & maintainability (`workflow.py`, `models.py`, `cli.py`, `endpoints.py`, `offline/map.py`, `offline/fields.py`, `evals/discovery.py`): eliminated quadratic JSON serialization and decomposed `_validate()` in `workflow.py`; cached `SchemaResponse.field_definitions`, avoided redundant paging list slicing, geometry JSON serialization, and duplicate map ring-area passes; consolidated output-path prechecks in `offline/map.py:check_output_path`, lazy-loaded `fields.DEFAULT_CATALOG`, delegated CLI paging to `regrid.paging`, and derived `discovery.py`'s skill allowlist dynamically.
- Docs (`README.md`, `docs/parcel-schema-guidance.md`): aligned `README.md` SDK method signatures with `RegridClient` (backed by an `inspect.signature` test), clarified `ll_last_refresh` as per-parcel in `docs/parcel-schema-guidance.md`, and resolved the stale live-verification note in `README.md`.

### Fixed

- SDK & CLI security/validation (`config.py`, `client.py`, `requests.py`, `grids.py`, `endpoints.py`, `models.py`, `typed.py`, `paging.py`, `cli.py`, `live.py`, `live_full.py`): rejected lone Unicode surrogates in tokens/GeoJSON/query filters/report details and sanitized `UnicodeError`/`httpx.InvalidURL` inside `RegridClient._send`; rejected backslashes/control chars in HTTPS URLs and empty userinfo delimiters (`@` / `:@`) in UTFGrid TileJSON URLs; validated `args`-supplied paging conflicts (`return_count`, `return_parcels=false`, `offset_id`, `limit`, `paging`, lowercase `POST`) before billing, guarded >4300-digit cursors, sanitized non-printable chars in paging notes, converted `RecursionError` to context-free `RegridDecodeError`, and deep-copied cached `SchemaResponse.field_definitions`; bounded indented JSON output depth (`_MAX_JSON_DEPTH = 1_000`) to prevent Python 3.14 O(depth^2) OOM expansion; enforced real calendar dates on `begin_date`/`end_date`; restored prior `logging.disable` levels in `live.py`/`live_full.py`; loaded packaged `parcel_fields.json` via `importlib.resources.as_file()` in `regrid fields`.
- Offline helpers, plugin builder & evals (`offline/map.py`, `offline/fields.py`, `offline/freshness.py`, `workflow.py`, `build_claude_plugins.py`, `evals/run.py`, `evals/discovery.py`, `evals/run_discovery_claude.py`, `scripts/generate_*.py`, `scripts/check_module_coverage.py`): neutralized leading `\n` and whitespace-prefixed CSV formula cells; fixed quadratic ReDoS in `_PLAIN_NUMBER`, rejected NUL/surrogate map paths, and guarded atomic-write fallback cleanup (`0o600` in `workflow.py`); fixed bool/int equality, >4300-digit int guards, pre-`deepcopy` nesting checks, and O(M+N) candidate reconciliation in `workflow.py`; hardened plugin packaging and recursive eval packets against symlinks and nested secret/credential directories; ignored `<synthetic>` placeholder models and preserved Windows system env vars in discovery evals; bounded nesting depth in `fields.py`/`freshness.py`, enforced strict ASCII Windows drive letters in `freshness.py`, enforced LF line endings via `.gitattributes` and code generators, rotated `map-hosts-0.9.8.json` to `map-hosts-0.9.9.json`, and parsed active coverage config files in `check_module_coverage.py`.

## [SDK 0.5.1][sdk-v0.5.1] and [Regrid Research 0.9.8][regrid-research-v0.9.8] - 2026-11-24

Patch release following authorized live `/mcp` + SDK `0.5.0` smoke verification and real Claude CLI (`2.1.331`) offline model evaluations + targeted post-fix retests. Verified in this cycle: direct Streamable HTTP `/mcp` (`tools/list`, `list-specs`, authenticated `GET /usage`, and `POST /parcels/area` with `return_parcels=true`), SDK `make live`, and offline Claude CLI evaluations across Haiku/Sonnet/Opus (`model-eval-0.9.7-report.json` and `model-eval-0.9.7-retest-report.json`). Unverified at release:
- the Claude Code, Claude apps and Cowork host UI/map checks (and Cowork connector header support), plus a fresh plain-browser map render since `0.9.7`'s `map.py` hardening (last plain-browser render check was `0.9.3`)
- Enterprise typeahead (`/parcels/typeahead`)
- Haiku skill discovery on `checkpoint-correction` (Haiku still skips `SKILL.md` when `support/workflow.py` is staged in `task_dependencies`; Sonnet and Opus pass)

### Changed

- Skill (`mcp-tools.md`): updated the `POST /parcels/area` example and notes to include `return_parcels=true` and recorded the 2026-11-24 authorized live direct `/mcp` check (`tools/list`, `list-specs`, `GET /usage`, and `POST /parcels/area` with `return_parcels=true`) plus SDK `0.5.0` `make live` verification.
- SDK & skill catalog (`parcel_fields.json`, `fields.json`, `cli.md`, `mcp-tools.md`, `SKILL.md`): clarified `ll_last_refresh` as a per-parcel refresh date (never county-wide freshness; county pull dates come from `/verse` / `regrid freshness`), and added structured handoff and checkpoint budget-ledger audit cues to `property-research/SKILL.md` frontmatter description.
- Evals (`plugins/regrid-research/evals/`): recorded the 2026-11-24 pre-fix real Claude CLI (`2.1.331`) evaluation report (`model-eval-0.9.7-report.json`) and targeted post-fix retest report (`model-eval-0.9.7-retest-report.json`) with unedited transcripts (`live_calls: 0`), updated `trigger_13` (Toronto) to expect `none` matching US-only frontmatter, raised `run_discovery_claude.py`'s default `--max-budget-usd` from `0.25` to `0.50`, added optional `--model` and `--case` filters, and rotated `map-hosts-0.9.7.json` to `map-hosts-0.9.8.json`.

### Fixed

- Evals (`run_discovery_claude.py`, `discovery.py`): preserved OS user/profile environment variables (`USER`, `LOGNAME`, `USERNAME`, `USERPROFILE`, `LOCALAPPDATA`, `APPDATA`) in the child process allowlist while continuing to strip API and project credentials (fixing macOS Keychain OAuth authentication for Claude CLI discovery runs), and updated `discovery.py compare()` to mark pairs `incomplete` when either trial's `status` is not `"completed"`.

## [SDK 0.5.0][sdk-v0.5.0] and [Regrid Research 0.9.7][regrid-research-v0.9.7] - 2026-11-24

Minor SDK/CLI release (`TypedRegridClient.validate_query()`, read-only `RegridClient` configuration properties, and `regrid tile --replace` overwrite protection) and plugin hardening release (PR #33 and PR #34). Unverified at release:
- the Claude Code, Claude apps and Cowork map host checks, plus a fresh browser render after `0.9.7`'s `map.py` hardening (last plain-browser render check was `0.9.3`)
- live Regrid API checks against `0.5.0`, a live `/mcp` connection, typeahead (needs an Enterprise token), and POST area `return_parcels`
- model and Cowork acceptance evaluations

### Added

- SDK: `TypedRegridClient.validate_query()` now mirrors `RegridClient.validate_query()` for offline query and paging validation; `RegridClient` exposes read-only `base_url`, `tiles_base_url`, and `timeout` properties.
- CLI (`regrid tile`): added `--replace` to explicitly opt into overwriting an existing output file, matching `map`, `export`, and `address-map`.

### Changed

- **Breaking CLI defaults (from `0.4.5`):** `regrid tile --output` now refuses to overwrite an existing file and exits `1` unless `--replace` is passed (previously it silently overwrote and exited `0`); `fields[...][order]` is now rejected whenever `offset_id` paging or `--max-records` is used; empty-string path flags (`--csv ""`, `--geojson ""`, `--save-response ""`, `--cache ""`, `--neighbours ""`, `--catalog ""`, and empty `map`/`export`/`address-map`/`tile`/`freshness` paths) now fail cleanly instead of falling back or resolving `.`.
- Packaging: `pyproject.toml` now declares an explicit `[tool.hatch.build.targets.sdist]` `only-include` allowlist (`src/regrid`, `pyproject.toml`, `README.md`, `LICENSE`, `changelog.md`) so untracked local or `.git/info/exclude` files outside `src/regrid` cannot be bundled into source distributions.
- Plugin docs, evals, and CI: tightened `SKILL.md` (to 786 words) and `batch.md`; aligned `return_parcels=true` (keeping `POST /parcels/area` explicitly unverified), exact per-command CLI `--options` keys, and ambiguous `address-map` handling across skill references; expanded `evals/run.py validate --suite all` to check `composability-regressions.json`, `composability-rubric.json`, and `discovery-rubric.json` plus Canadian routes on all suites (enforced even under `python -O`); added data-issue and legal-ownership exclusion prompts to `trigger-cases.json`; reduced redundant validation/JSON serialization passes in `workflow.py`; pinned `uv==0.13.9`, gated duplicate lint/type/build steps to Python 3.12, and added plugin/discovery/eval tests to Windows CI; pruned superseded planning docs and intermediate `not_run` map-host records.

### Fixed

- CLI (`regrid tile`): `--output` is now validated (non-empty, existing parent directory, not a directory, and not overwriting existing files without `--replace`) before sending a billable tile request, surfaces path-free `MapError` guidance (including the `--replace` hint) on stderr, and writes bytes atomically without following symlinks.
- CLI & SDK: `fields[...][order]` is now rejected whenever `offset_id` paging or `--max-records` is used, even without `--validate-fields` / `validate_fields=True` or when `allow_unknown_fields=True`; `--options '{"paging":...}'` with `--max-records` now returns a clean error instead of `TypeError`; empty-string path flags (`--csv ""`, `--geojson ""`, `--save-response ""`, `--cache ""`, `--neighbours ""`, `--catalog ""`, empty `map`/`export`/`address-map`/`tile`/`freshness` paths) are now rejected cleanly instead of silently falling back or resolving `.`.
- CLI & SDK: `@file` JSON arguments (`--options`, `--fields`, `--geojson`, `--details`, `--metadata`) now read explicitly as UTF-8 instead of the platform default encoding; `RegridClient.query`/`point`/`area` recursively normalize nested `Mapping` GeoJSON values; offline CLI commands (`map`, `export`, `fields`, `freshness`) and `map.py`/`fields.py`/`freshness.py` now catch `RecursionError` and non-finite JSON cleanly and enforce `allow_nan=False` on JSON output (and reject non-JSON `NaN`/`Infinity` on load in `map.py`).
- Offline map helper (`regrid export --csv` and `scripts/map.py`): scalar `NaN`, `Infinity`, and `-Infinity` values now raise `MapError` on CSV-only exports instead of writing non-JSON literals, and `_json_for_script()` enforces `allow_nan=False`.
- Offline map helper (`same_file_key`): `FileNotFoundError` and `NotADirectoryError` from `Path.resolve()` now raise `MapError` instead of crashing with `UnboundLocalError`.
- CLI paging (`--max-records`): `_merge_page()` no longer emits a false shape-change note when a later page returns `null` for a sibling collection/list, actually ignores later pages for keys whose shape changed, and de-duplicates merged collections in linear time instead of rescanning prior pages.
- CLI `address-map`: `--neighbours` no longer sends a second `/parcels/point` request when `/parcels/address` returns multiple parcels (which `render()` rejects), and directory paths such as `.` or `/` now report `<target> is a directory` instead of a raw `pathlib` empty-name error.
- Offline helpers (`fields.py`, `freshness.py`): `fields.py` and `freshness.py` now serialize CLI output with `allow_nan=False` inside their error handlers (no unhandled tracebacks), and `freshness.county_path()` rejects whitespace-only state or county segments before making a `/verse` request.
- `regrid.live_full`: `run()` now forwards `client.base_url`, `client.tiles_base_url`, and `client.timeout` to its default `bad_client`, and `by_path()` requires `ll_uuid` on the subject before comparing parcel IDs.
- Plugin helper, docs, and evals: `workflow.py` enforces an iterative nesting depth limit (100, below `copy.deepcopy()`'s Python recursion limit on every Python 3.10–3.13 runtime) and falls back to exclusive create (`"xb"`) when `os.link` is unsupported; `evals/run.py`'s Canadian-route guard inspects HAR `queryString`, `country`, standalone `/ca`, percent-encoded query params, `--options`/`--fields`/`--geojson` JSON, `schema` with flags, and `-c` commands without false-positiving on California addresses; `discovery.py` and `run_discovery_claude.py` use POSIX path keys, strict frontmatter checks, UTF-8 subprocess decoding, raw-byte `trace.jsonl` hashing (with LF output in `run_discovery_claude.py`), and sibling module loading; `cli.md` documents `regrid grid`'s two-request default when `--metadata` is omitted; `mcp-tools.md` keeps dated observations in `## Observed history`; `scripts/build_claude_plugins.py` applies dotfile/secret filtering to `commands/`.

## [SDK 0.4.5][sdk-v0.4.5] and [Regrid Research 0.9.6][regrid-research-v0.9.6] - 2026-11-20

Patch release: CLI paging and `--options` help fixes, a live-verified POST point `return_parcels` note, and more drift tests (PR #31 and this release). The map helper is unchanged since 0.9.3. Unverified at release:
- the Claude Code, Claude apps and Cowork map host checks
- a live `/mcp` connection, and typeahead (needs an Enterprise token)
- whether POST area search accepts `return_parcels`
- model and Cowork acceptance evaluations

### Fixed

- CLI: `--max-records` paging now accepts `limit` 1. The old floor of 2 assumed an inclusive cursor; `offset_id` was verified live to be exclusive. A missing, zero, negative or non-integer `limit` is still rejected.
- CLI: each command's `--options` help now shows an example that command accepts (the shared `{"limit":5,"return_geometry":true}` example was rejected by `address`, `apn`, `owner`, `parcel`, `parcel-path`, `usage`, `verse` and `schema`).

### Changed

- CI tests Python 3.13 as well as 3.10 and 3.12.
- Skill: `mcp-tools.md` records that POST point accepts `return_parcels=true` (verified live 2026-11-20 with one request); POST area remains unverified.
- Tests: deep-nesting tests use 20,000 levels so they fail on every supported Python (3.13 handles 1,500).
- Tests: the `mcp-tools.md` tools table is checked against `tools.json` (names, required arguments, which tool makes API requests), and every `return_*`, `offset_id` and `radius` named in `mcp-tools.md` and `premium.md` must exist for that endpoint in `endpoints.json`. No drift was found.

## [Regrid Research 0.9.5][regrid-research-v0.9.5] - 2026-11-19

Plugin-only patch release with the skill best-practice audit fixes (PR #28); the SDK stays at 0.4.4 (no SDK changes). Unverified at release:
- the Claude Code, Claude apps and Cowork map host checks (map helper unchanged since 0.9.3, which passed a plain-browser render check)
- a live `/mcp` connection, typeahead (needs an Enterprise token), and POST geometry search over MCP
- model and Cowork acceptance evaluations

### Changed

- Skill (best-practice audit): MCP paging now says how to pick the next `offset_id` (the last feature's `id`) and when to stop and report a search incomplete; "parcel ID" is defined (the county `parcelnumb`) in `answers.md` and `result.schema.json`; the neighbours rule is single-sourced in `batch.md` (proceed if the user asked, otherwise offer and wait); `cli.md` has a contents list and notes that `--max-records` rejects `offset_id`; `SKILL.md` reads only the needed `mcp-tools.md` sections, its description no longer embeds a workflow step, and the helper note covers Windows; `/regrid-research:address-map` asks for a missing address first, treats "with neighbours" as a flag, saves the response in the working directory, and falls back to `regrid address-map` when MCP tools are missing in Claude Code. Duplicated and dated text removed.

## [SDK 0.4.4][sdk-v0.4.4] and [Regrid Research 0.9.4][regrid-research-v0.9.4] - 2026-11-19

Patch release with fixes found by the new `make live-full` live check (PR #26). Unverified at release:
- the Claude Code, Claude apps and Cowork map host checks (map code unchanged since 0.9.3, which passed a plain-browser render check)
- a live `/mcp` connection over the native HTTP transport, and typeahead (needs an Enterprise token)
- model and Cowork acceptance evaluations
- whether POST geometry search accepts `return_parcels`

### Fixed

- `--max-records` paging now starts at `offset_id=0` (verified live: point and area return a spatially ordered first page without `offset_id`, which could repeat records and skip ids below the cursor); it stops with `complete: false` and `regrid: paging stopped: results not in cursor order` if a page is not ascending past the cursor. `make live-full` checks the same ordering.
- `regrid freshness` and the skill's `freshness.py` now read the live `/verse` response, which wraps the county collection as `{"verse": FeatureCollection}`; before, every county lookup failed against the real API with "No verse entry found".
- SDK models: `VerseResponse` validates the wrapped `/verse` body and `DetailedUsageRow.area` accepts the live integer, so typed `verse` and `usage --detailed` validate real responses.
- Tests: an autouse `tests/conftest.py` points HOME, USERPROFILE, XDG_CACHE_HOME and LOCALAPPDATA at a temp dir so no test can write the real `~/.cache/regrid`.

### Added

- `make live-full`: an opt-in, bounded (about 26 requests, hard cap 30) live check of every read-only endpoint that prints only aggregate PASS/FAIL/SKIP/NOTE lines.

## [SDK 0.4.3][sdk-v0.4.3] and [Regrid Research 0.9.3][regrid-research-v0.9.3] - 2026-11-19

Patch release with the fixes from the live checks (PR #21) and the 24-hour audit (PR #24), end-to-end coverage of every CLI subcommand (PR #22), higher-signal tests (PR #23) and skill drift guards (PRs #19, #20). Unverified at release:
- the Claude Code, Claude apps and Cowork map host checks (the map page passed a plain-browser render check)
- a live `/mcp` connection over the native HTTP transport
- model and Cowork acceptance evaluations
- whether POST geometry search accepts `return_parcels`

### Fixed

- Offline helpers: a path through a symlink loop gives a clean `Path contains a symlink loop` error in `map`, `export`, `address-map` (zero requests) and the skill's `map.py`, instead of a `RuntimeError` traceback. `render()`/`regrid map` refuse an output path that is a directory before rendering, like `export`. Exports fall back to `properties.fields.ll_uuid` when the top-level `ll_uuid` is an empty string, matching `feature_uuid`.
- `fields.py`/`regrid fields`: a custom `--catalog` too deeply nested to print gives the clean `fields:` error instead of a `RecursionError` traceback.
- CLI: the `--max-records` paging note about `pages`/`complete` keys in Regrid's response is computed from the final merged result, so it matches the output when those keys first appear on a later page.
- Evals: `_is_canadian_route` checks only route-bearing values (`url`, `path`, `endpoint`, and the tokens of shell `command`/`args`, including `--path=`), URL-decodes them, skips empty segments and flags `/schemas/ca`; free-text address fields such as `Los Angeles/CA/90001` are no longer flagged.
- Docs: `references/cli.md` says `address` defaults to 1 record (the other searches to 5); `references/mcp-tools.md` no longer says `fields.py` marks queryability (use `regrid query --validate-fields`) and notes that `return_parcels` on POST search is unverified.
- Changelog: the 0.4.2 `export` bullet no longer says the summary lists only core columns when no CSV is written; `columns` includes the extra fields whenever `--all-fields` is used.
- SDK: typed parcel validation accepts `ll_updated_at` timestamps with a space before a numeric offset (`2025-03-14 09:26:53 -0400`), the shape the live API returns. Before this, `ParcelFields`, `TypedRegridClient` and `make live` rejected real parcel responses.
- CLI: `--max-records` paging treats `offset_id` as exclusive, as verified live: later pages no longer request (and bill) one extra record, the printed worst case is `ceil(N / limit)` requests, and a page that adds no new records stops with `complete: false`.
- Skill: `references/batch.md` budgets `--max-records` paging as K = ceil(N / limit) requests and N records (it reserved N + (K - 1) records for the old extra-record behaviour).

### Verified

- Live, 2026-11-19: a default `/parcels/address` lookup includes the parcel `geometry` (a Polygon), and `offset_id` paging uses the feature `id` as an exclusive cursor with ascending ids across pages.

### Added

- Tests: the non-e2e suite's low-signal tests (bare `raises`, loose substrings, truthiness, tests asserting nothing) now assert exact messages, exact requests sent and negative outcomes (no request, no token, no file); each upgrade was mutation-tested.
- Tests: `make e2e` now runs every CLI subcommand end to end (subprocess or SDK over real local TLS against a fake Regrid server in `tests/e2e_support.py`): parcel searches incl. POST and `--max-records` paging, `TypedRegridClient`, `address-map`, `map`, `export`, `fields`, `freshness` caching, `schema`, `usage`, `verse`, tiles, `grid`, `report` and `client-token-typeahead` (local server only), plus redirect, error, timeout and missing-token safety. `tests/test_e2e_inventory.py` (in `make check`) fails if a subcommand has no e2e test.
- Tests: `tests/test_cli_docs.py` now fails unless `references/cli.md` shows every CLI subcommand as code (`regrid <cmd>` or a backtick before it) and every long option on one line that is word-bounded with that code subcommand (global options need only the flag). It checks presence, not accuracy.
- Tests: `tests/test_cli_docs.py` also checks the per-command `--options` keys listed in `references/cli.md` against the keys the client accepts (exact sets for `verse`, `usage` and `schema`; `parcel` and `parcel-path` reject `limit`). New `tests/test_mcp_docs.py` checks that the endpoint table in `references/mcp-tools.md` matches `references/endpoints.json` and that every API path it names is known or explicitly forbidden.

### Changed

- Docs: `references/cli.md` covers the remaining CLI flags (global `--timeout`, `--base-url`, `--tiles-base-url`, `--country`, `area --method`, `query --validate-fields` and `--allow-unknown-fields`, `address-map --path`, `--save-response` and `--retrieved-at`, tile `--format`, `--retina` and `--metadata`, `usage`/`schema --options`, `@file` values).
- Docs: `references/mcp-tools.md` adds recipes for `/parcels/query` operators, `/parcels/area` geometry, `/parcels/{ll_uuid}`, `/usage/detailed` dates and `/schemas` `premium_only`; POST geometry search on `/parcels/point` and `/parcels/area` for geometry too large for a URL; and the `return_field_labels`, `return_custom`, `return_custom_id` and `return_stacked` response options.
- CLI: `address`, `apn`, `owner`, `parcel`, `parcel-path`, `typeahead`, `client-token-typeahead`, `verse`, `usage` and `tilejson` now have descriptive `--help` text instead of their own name.
- Skill: `SKILL.md` is reworded to about 910 words (from 949) with the same rules, leaving room under the 950-word limit. `references/mcp-tools.md` folds the duplicate query-operator sentence into the query recipe.

## [SDK 0.4.2][sdk-v0.4.2] and [Regrid Research 0.9.2][regrid-research-v0.9.2] - 2026-11-19

Patch release with the fixes from the third audit (PR #17). Unverified at release:
- the live geometry check and a live `/mcp` connection over the native HTTP transport
- the Claude Code, Claude apps and Cowork map host checks (the map page passed a plain-browser render check)
- the live `offset_id` paging cursor
- model and Cowork acceptance evaluations

### Fixed

- Offline helpers: `export`, `map` and the paging sibling trim now read a parcel's `ll_uuid` from `properties.fields` when `properties.ll_uuid` is absent (new `regrid.offline.map.feature_uuid`), so exports keep the ID as Regrid gave it (any type), `--all-fields` no longer drops it and neighbour maps exclude the subject.
- `export --all-fields` now also adds the extra fields to GeoJSON properties, and the summary `columns` lists what was written.
- `export` refuses a directory as an output path before writing anything, even with `--replace`, reports NaN/Infinity in GeoJSON as a clean error.
- SDK: `validate_query` requires a boolean `paging` and checks a non-null `limit` against the client's `max_limit`, like `query`.
- CLI: `--max-records` paging rejects a `limit` above the client maximum before any request.
- `freshness` rejects booleans for `max_age_days`.

### Changed

- The property-research skill description now covers parcel field definitions and codes; the CLI reference states exactly where the `regrid: requests made: N` line appears.

## [SDK 0.4.1][sdk-v0.4.1] and [Regrid Research 0.9.1][regrid-research-v0.9.1] - 2026-11-19

Patch release with the fixes from the second 24-hour bug audit (PR #15). Unverified at release:
- the live geometry check and a live `/mcp` connection over the native HTTP transport
- the Claude Code, Claude apps and Cowork map host checks (the map page passed a plain-browser render check)
- the live `offset_id` paging cursor
- model and Cowork acceptance evaluations

### Fixed

- CLI and SDK:
  - Deeply nested JSON now fails with one sanitized error instead of a traceback: in the CLI (API responses, a freshness cache, `--options`/`--fields`/`--geojson`, followed by the usual `regrid: requests made: N` line), in the SDK request encoders and validators (`geojson=`, `fields=`; a `ValueError` with no chained input), and in the `fields.py` and `freshness.py` helpers.
  - `address-map`, `map` and `export` share one same-file check (`regrid.offline.map.same_file_key`: resolved path, Unicode NFC, case-folded), so names differing only by letter case or Unicode form are refused before any request or write.
  - Paging keeps a response's own `pages`/`complete` values as `response_pages`/`response_complete`, never overwrites a `response_pages`/`response_complete` already in the response (it prints a note instead), de-duplicates parcels with one id rule (ids that are unhashable are accepted, and `True`, `1` and `1.0` stay distinct).
- Offline helpers:
  - `map.py render` reports a missing output folder clearly. Rings under 0.01 square metres are degenerate: degenerate holes and member polygons are dropped with a "Degenerate ring skipped" warning, and a parcel fails with "Polygon ring has zero area" only when no usable polygon remains.
  - Freshness caches dated in the future are treated as stale.
  - The field catalog rejects entries without a string name.
- Packaging: the credential scan no longer flags words that merely contain `rg_`, and it now catches RSA, EC and OpenSSH private keys.
- Skill guidance:
  - Paged searches and refresh-by-path now use `authorized_retry=True`, and paged searches budget for one extra record per later page, matching the workflow helper.
  - Single-result search examples (address, apn, owner, point) pass `limit` 1, Regrid ID and path lookups need no limit, and the notes say the CLI doesn't turn paid datasets off by default.
- Evals: the Canadian-route check looks at path segments (including URL paths and `path=` values): a `ca` segment followed by more segments is flagged unless it follows `us`, and text such as `CA/ something` is not. A fixture now uses the real error message.

## [SDK 0.4.0][sdk-v0.4.0] and [Regrid Research 0.9.0][regrid-research-v0.9.0] - 2026-11-19

Unverified at release:
- the live geometry check and a live `/mcp` connection over the new native HTTP transport
- the Claude Code, Claude apps and Cowork map host checks (the map page passed a plain-browser render check)
- the live `offset_id` paging cursor
- model and Cowork acceptance evaluations

### Added

- Regrid Research plugin: archives now include the repository `LICENSE` (at the root of the plugin archives and inside the standalone skill folder), and `plugin.json` declares `license`, `repository` and `homepage`. No icon is set; one is needed only for directory submission.

- SDK: `RegridClient.validate_query(fields, *, paging=False, ...)` validates a query exactly as `query()` would without sending a request, and `QueryPagingError` (exported from `regrid`, a `ValueError`) marks filters that can't be paged with `offset_id`. `regrid.offline.map.write_atomic_bytes`, `regrid.offline.map.check_mappable` and `regrid.offline.freshness.check_max_age_days` are new public helpers.

- Regrid Research plugin: `PRIVACY.md` (the plugin collects, stores and sends no data of its own; lookups go to Regrid's MCP server under Regrid's privacy policy; map pages load Leaflet from unpkg.com and imagery from Esri) ships in both plugin archives, and `plugin.json` declares `privacyPolicyUrl`.

- Regrid Research plugin README: MCP server coverage summary (tools, endpoints, options, and deliberately unused features), linking to the skill references.

### Changed

- Regrid Research Claude Code package: the MCP config now uses Claude Code's native HTTP transport with an `x-regrid-token: ${REGRID_TOKEN}` header instead of an unpinned `npx -y mcp-remote` bridge. Security: the token no longer appears in process arguments, no npm package is downloaded, and Node.js is no longer required. The Cowork MCP config is unchanged.
- Regrid Research plugin README: "Validation and acceptance" now leads with the current 0.9.0 status, the builder allowlist lists every shipped file, and the 0.2.0 to 0.5.0 verification logs moved to a "Historical verification" section in `evals/README.md`. The map host checklist now names `results/map-hosts-0.9.0.json`.
- Regrid Research skills: both descriptions now state exclusions (property-research: Batch API jobs, data-issue reports, appraisals and legal ownership opinions; setup: not for lookups; non-US requests still load property-research, which states the US-only scope), every helper invocation uses one quoted `python3 "<skill>/scripts/<name>.py"` convention (also in the `address-map` command), `SKILL.md` tells agents not to open `fields.json`, and `evals/run.py packet` no longer inlines `fields.json` unless the packet contains feature cases (including `--suite all`).
- Regrid Research skills: richer trigger descriptions, a shorter `property-research` routing page with match/answer rules in `references/answers.md`, a single budget/ledger source in `batch.md`, and consistent "neighbour" and "premium dataset" terminology.

### Fixed

- Regrid Research docs: the plugin README now lists every endpoint that accepts premium dataset flags, `property-research` routes a user-supplied `/verse` file to `freshness.py` and pairs composition with the answers guide, and the evals README and feature rubric use current counts and terminology.

- Paging and `address-map` edge cases: trimmed-parcel sibling removal also follows `ll_uuids` lists (a building linked to a kept parcel is retained), duplicates within one incoming page are skipped, `address-map --neighbours` skips the neighbours request when the subject outline is invalid or the path is a string outside `/us/` (a non-string path no longer blocks it), and `QueryPagingError` no longer carries the underlying exception as context.

- `--max-records` paging:
  - Never requests more records than still needed.
  - Prints and enforces one honest worst-case request cap, including when the cursor repeats the previous page's last record.
  - Merges `buildings` and `zoning` collections from every page.
  - Stops cleanly (keeping fetched records) when a feature id isn't a usable cursor.
  - Rejects `return_count` and unsupported query filters before the first request.
  - De-duplicates ids within a page and de-duplicates repeated sibling features from an inclusive cursor.
  - Accepts ASCII-digit string cursor ids and `return_count: false`, requires `limit` of at least 2, and drops siblings of parcels trimmed to the record count.
  - Later pages may fetch (and bill) up to one extra record each.
- `address-map`:
  - Skips the neighbours request when the subject parcel isn't mappable (non-US path or no geometry).
  - Rejects directory targets before any request.
  - Saves responses atomically without following symlinks.
- `freshness`:
  - Rejects non-finite, negative or huge `--max-age-days` values up front.
  - Shares one cache across base URLs that differ only by a trailing slash.
- Map helper:
  - Fills page placeholders in one pass, so record text containing a placeholder name can't break the page.
  - Reports a non-finite area ratio as unavailable.
  - Guards CSV cells that start with non-ASCII digits.
  - Rejects NaN inside list/dict CSV cells.
- Discovery evaluations stage every reference file the plugin ships.

## [SDK 0.3.0][sdk-v0.3.0] and [Regrid Research 0.8.0][regrid-research-v0.8.0] - 2026-11-19

First tagged release of both components. It contains every change made before tagging, so earlier plugin versions (0.2.0–0.7.0) and SDK versions (0.1.0–0.2.0) appear as entries below rather than separate releases. Release assets:
- the wheel and source package (SDK)
- the Cowork, Claude Code and standalone-skill archives (plugin)

Unverified at release:
- the live geometry check
- the Claude Code, Claude apps and Cowork map host checks
- the live paging cursor
- model and Cowork acceptance evaluations

### Added

- Regrid Research 0.8.0 and SDK 0.3.0 ship batches 2-4 together on top of 0.7.0 / 0.2.0:
  - CLI commands:
    - `regrid fields explain|search` reads an offline catalog of the 169 US parcel fields.
    - `regrid freshness --path /us/<state>/<county>` reports county pull dates from `/verse`.
      It reports dates only and never labels data stale. It prints the stored
      `verse_retrieved_at`, not a computed cache age.
      - The response is cached atomically. The cache is refetched after 30 days
        (`--max-age-days N`) or when it was stored for another base URL.
    - `regrid export RESPONSE --csv/--geojson [--all-fields]` writes CSV and GeoJSON
      offline from a saved response.
    - `regrid address-map --neighbours` adds one point search (100 m, up to 25 records)
      and draws neighbouring outlines. If that search fails, the subject map still renders.
    - `regrid map --neighbours FILE` does the same from saved files.
  - `--max-records N` pages `point` (GET), `area` and `query` within a request cap:
    - It needs an explicit `limit`.
    - It keeps the first page's top-level keys and removes duplicate features by id.
    - It stops when a page adds nothing new.
    - It adds a `complete` flag, which is true only when results ended or N records were
      reached. A failure on page 2 or later prints the partial result with
      `complete: false` and exits 1.
  - SDK:
    - Public `RegridClient.request_count` counts requests actually sent.
    - New standard-library `regrid.offline` package (`map`, `fields`, `freshness`). It is
      the source of the skill's bundled helpers, which are kept byte-identical by
      `scripts/sync_skill_helpers.py`.
  - Skill: guidance for:
    - paid datasets (`premium.md`)
    - the bundled field catalog (`fields.py`, `fields.json`)
    - refresh by Regrid path, and address suggestions (typeahead, then path; Enterprise only)
    - opt-in neighbours with request-budget accounting
    - export, count before pulling, and paging
    - a full CLI path for Claude Code (`references/cli.md`)

    `endpoints.json` adds `/parcels/path`, `/parcels/typeahead`, `/verse`, `/schemas/*`
    and `/usage/detailed`.
  - A Windows CI job runs the offline helper tests and the offline/freshness CLI tests, and it passes.
  - Verification:
    - The map page passed a render check in a plain browser (Chromium via Playwright, synthetic
      data; `evals/results/map-hosts-0.8.0.json`). This is not a check inside a Claude host.
    - Not run:
      - the live geometry check
      - the Claude Code, Claude apps and Cowork map host checks
      - the live paging cursor (the `offset_id` cursor field is unverified against the live API)
      - model and Cowork acceptance evaluations
- SDK 0.2.0: `regrid map RESPONSE OUTPUT` renders a saved US parcel response as a satellite map page offline, and `regrid address-map ADDRESS OUTPUT` makes one address request, saves the response beside the page (`OUTPUT` with a `.json` suffix, or `--save-response`) and renders it. `address-map` reports `regrid: requests made: N` on stderr. `make live` now also reports whether the parcel geometry was present, null or absent. The live geometry check has not been run (awaiting user: not run).

- Regrid Research 0.7.0 adds the `/regrid-research:address-map` command (Claude Code and Cowork archives only): one address request, the response saved verbatim, rendered with `scripts/map.py`, summarised and presented per the map guide. No neighbouring parcels. Host checks in Claude Code, the Claude apps and Cowork are recorded in `evals/results/map-hosts-0.7.0.json` and are all not run (awaiting user). The SDK is `0.2.0`.

- Regrid Research 0.6.0 adds `scripts/map.py`, a stdlib-only offline helper that renders a saved US parcel response as an interactive Esri satellite map, with boundary validation and a recorded-area cross-check. It refuses parcels whose Regrid path is outside `/us/`, accepts GeoJSON altitude values, handles boundaries that cross 180°, never overwrites an existing page without `--replace`, and leaves the process umask unchanged. The map guide asks for `return_geometry=true` where supported and distinguishes a missing boundary (`null`) from geometry that was not requested. The map guide and packaging cover all three archives; the page loads Leaflet and imagery in the viewer's browser.

- MIT license, public contribution/security/conduct guides, issue and PR templates, pinned GitHub Actions CI, and dependency-update configuration.

- Claude Regrid Research plugin with a bounded property-research skill, setup diagnostics, and a token-free MCP bridge configuration; includes import instructions and acceptance checks.

- `make doctor` checks local `.env` presence and token configuration without revealing credentials or making API calls. Both `make doctor` and `make live` explicitly load `.env` through uv.

- Synchronous SDK and CLI covering all 33 operations in the supplied US/Canada OpenAPI contract, including public schemas, usage, reports, and temporary typeahead tokens.
- TileJSON, raster/vector and retina tile downloads, and UTFGrid retrieval through advertised metadata, with metadata reuse and same-origin enforcement.
- Opt-in `TypedRegridClient` with complete documented response structures and addon properties, lossless serialization, and shared `.raw` dictionary access.
- Versioned catalog of 169 US parcel fields with SQL types, tiers, coverage-column names, and selected verified queryability, source, standardization, and preferred-field metadata.
- Generated `ParcelFields` and opt-in `ParcelProperties.typed_fields`, preserving existing dictionary access, identifiers, unknown fields, and omitted/null distinctions.
- Optional SDK/CLI query validation with an explicit escape hatch for unknown fields; existing queries keep their default behavior.
- Opt-in `make live` smoke test: one-record lookup, premium datasets disabled, validation of the same response, before/after usage checks, and redacted output. Defaults to `24 pennbrook dr haddonfield nj 08033`; `REGRID_LIVE_ADDRESS` optionally overrides it.
- Development commands for installation, lint, formatting, typing, coverage-gated mocked tests, and separate local HTTPS E2E tests.
- Contributor, architecture, API coverage, parcel interpretation, and UTFGrid documentation; placeholder-only `.env.sample`.

### Changed

- SDK 0.3.0: every CLI command that calls the API now ends stderr with `regrid: requests made: N`; `address-map` and `freshness` print it before their error lines. Stdout JSON is unchanged, but tools that compare stderr exactly will see the new line.
- The coverage gate for `make test` and `make check` rises from 90% to 95% (`pyproject.toml` and the Makefile).
- CI uses `actions/checkout` 7.0.1 and `actions/setup-python` 7.1.0, pinned by commit.

- Regrid Research 0.8.0 reverses the satellite-map design's non-goal of GIS export files, by owner decision: `map.py export` and `regrid export` write CSV and GeoJSON from a saved response.

- Regrid Research 0.6.0 adds satellite parcel maps (see Added); request budget and handoff schemas are unchanged.

- Regrid Research 0.5.2 re-audits the MCP references against the live server (Regrid Support 2.3.1, November 18, 2026): all seven tools are documented with their role and request accounting; spec titles, including the setup usage example, carry the ` (reference)` suffix; `fetch` uses `project/section/slug` IDs, an optional `format`, and reports unknown IDs without `isError`; `endpoints.json` now covers the APN, owner, point, area, query, and Regrid ID endpoints the skill advertises, in addition to address and usage, and notes that parcel queries require a field filter. It also states US-only scope and tightens workflow-helper and eval-runner validation (see Fixed). Saved evaluation reports predate these reference changes. Handoff schemas are unchanged.

- Regrid Research 0.5.1 is a fix-only version: strict boolean checkpoint/retry flags in the workflow helper and corrected authentication detection in the discovery runner (see Fixed). Handoff schemas are unchanged. Detection was checked against a logged-out Claude CLI 2.1.327, which records the first trial as blocked; an expired OAuth session was not reproduced.

- Regrid Research 0.5.0 adds opt-in `1.1` query handoffs and explicit upgrades while retaining `1.0` compatibility; caller-verified per-attempt reconciliation preserves uncertain history. Setup diagnostic calls share the workflow request budget without consuming property records. Evidence-only prose avoids loading schemas/examples, and saved tool catalogs load only for unavailable or mismatched live schemas. New regression scenarios cover these composition boundaries; offline evaluations remain separate from Claude/Cowork acceptance.

- Regrid Research 0.4.0 adds metadata-first discovery trials with without-skill baselines and trace/model recording, direct resource links, qualified MCP names, safer actionable validation diagnostics, and an explicit checkpoint save CLI. The helper requires Python 3.10+ with only the standard library; `workflow.py save INPUT DEST` validates before saving and refuses existing destinations unless an explicitly requested update uses `--replace`. The [0.4.0 acceptance report](plugins/regrid-research/evals/results/authoring-0.4.0-report.json) records Claude model evaluations blocked by expired CLI authentication and Cowork import/authenticated lookup unverified because Desktop inspection was unavailable. Passing local tests and structural validation does not establish those acceptance gates.

- Regrid Research 0.3.0 adds composable structured results with independent lookup/match statuses, shared request/record budgets, supplied-evidence provenance, flexible presentation, and explicitly requested checkpoint/resume helpers. Adds downstream handoff evaluations and includes the offline helper in all package variants.

- Regrid Research 0.2.0 separates Cowork HTTP and Claude Code local-bridge packages while sharing one canonical skill and its live MCP references. Adds explicit match states, unit/multiple-parcel handling, finite-list budgets, conditional ownership answers, response reuse, reproducible packaging checks, and offline behavioral evaluations.

- Clarify Cowork web-connector authentication: limited request-header beta, custom-header approval, standalone skill setup, and separation from Desktop Developer JSON and the local Claude Code bridge.

- Adopt Pydantic v2 for strict endpoint-specific requests and optional response validation, retaining raw SDK dictionaries and CLI JSON output.
- Replace weak test assertions with exact SDK/CLI wire contracts, binary-output checks, and meaningful validation regressions. Generated parcel models are checked for drift during tests.
- Expand `.gitignore` for Python build/test artifacts, local research output, editor files, and macOS metadata while retaining `.env.sample`.

### Fixed

- Reject `ll_updated_at` timestamps whose time-zone offset minutes are 60–99 (previously accepted and silently normalized).
- Regrid Research workflow helper: `reserve_attempt` rejects non-list or non-string input IDs instead of splitting a string into characters; `set_result` raises `ValidationError` for non-object rows and unknown input IDs; `reconcile_attempt` runs the validator's reconciliation checks before adjusting budget counters, so it reports the actual reason (for example "Only uncertain attempts can be reconciled") instead of a misleading budget-counter error. `ValidationError` remains a `ValueError` subclass.
- Discovery eval runners ignore blank stream-JSON lines and tolerate explicit nulls in `message`, `content`, `name`, and `input` instead of failing or crashing; non-object tool inputs are kept as recorded rather than replaced with `{}`.
- Restrict automatic parcel-search limits to parcel routes so public address-schema requests receive no search parameters.
- Reject non-finite upstream JSON numbers before serialization can silently convert them to null.
- `TypedRegridClient.grid()` accepts the `TileJSON` model returned by `TypedRegridClient.tilejson()` as `metadata`.
- `query(..., country="US", validate_fields=True)` no longer fails; country case is normalized before catalog validation.
- `ll_updated_at` validation behaves the same on Python 3.10 as on later versions and accepts lowercase `t`/`z`, any fractional-second precision, and `+HH`/`+HHMM` offsets. Only the extended form `YYYY-MM-DD`, `T` or space, `HH:MM:SS`, optional fraction, then `Z` or an hour/minute offset is accepted; basic-format, week-date, seconds-less, and offset-with-seconds timestamps that newer Python versions parsed are rejected.
- The CLI treats an empty or whitespace-only `REGRID_TOKEN` as unset, so public commands work and authenticated commands report the missing-token error. Surrounding whitespace is trimmed from the token.
- UTFGrid discovery falls back to `grids` when TileJSON contains `"grid": null`.
- Reject a `lat` or `lon` supplied without the other on point searches, including when GeoJSON is given, and whitespace-only `path` options on address, APN, owner, and query searches.
- Reject service URLs containing `?`, `#`, whitespace, or userinfo delimiters, which previously moved endpoint paths into the query string or fragment.
- Regrid Research workflow helper requires real booleans for `requested`, `replace`, and `authorized_retry`; truthy non-boolean values such as `"false"` no longer write or replace checkpoints or authorize retries.
- The discovery evaluation runner no longer marks a completed trial as blocked when its output merely mentions an authentication phrase; authentication failures are detected from stderr and error events only.

### Security

- CSV export prefixes `'` to cells, including the header, that start with `=`, `+`, `-`, `@`, tab or carriage return, so spreadsheets don't run them as formulas. Plain numbers such as `-75.03` are left unchanged.
- The `/verse` cache is written atomically to a private directory and never stores the token or request URLs. The cache-write warning omits the path.
- `regrid map`, `map.py render` and `export` refuse to write over their own input files, so a saved paid response can't be destroyed. Export checks every target before writing anything.
- Record text from neighbouring parcels is escaped in the map page, the same way as the subject parcel's.
- Store account tokens as `SecretStr` and mask temporary-token models unless explicitly exported.
- Sanitize request and response-validation failures without retaining input-bearing Pydantic exceptions.
- Transport, JSON-decode, and JSON/GeoJSON input errors, including CLI JSON arguments, no longer retain the original exception as `__context__`, which could hold a token-bearing URL, the response body, or raw input.
- Reject unsafe UTFGrid URLs and replace metadata credentials with the configured client token.
- Keep local environment files and private keys out of Git. The live runner suppresses HTTP logging and prints no credentials, property details, response bodies, or exception text.

## Release Maintenance

SDK/CLI and plugin versions are independent. At release time, move only the relevant pending entries into a component-specific version heading dated `YYYY-MM-DD`; retain other pending work under Unreleased.

- For an SDK/CLI release, synchronize `pyproject.toml` and `src/regrid/__init__.py` (`tests/test_claude_plugins.py:test_versions()` enforces their parity automatically), and update the wheel filename example in `README.md` manually. Keep `[tool.hatch.build.targets.sdist]` `only-include` accurate for packaged files and inspect `tar -tzf dist/*.tar.gz` before publishing.
- For a plugin release, update `plugins/regrid-research/.claude-plugin/plugin.json`, `plugins/regrid-research/evals/results/map-hosts-<version>.json` (pruning superseded intermediate all-`not_run` records), and the documented archive names. Run `.venv/bin/python scripts/build_claude_plugins.py` to rebuild the Cowork, Claude Code, and standalone skill ZIPs in ignored `dist/`; all three archive versions derive from the plugin manifest. Validate the rebuilt artifacts and record model/Cowork acceptance separately from structural checks.

Describe user-facing changes rather than copying commit logs. Add repository comparison links when a remote and release tags exist; do not invent release dates or links.

[sdk-v0.3.0]: https://github.com/domfahey/regrid/releases/tag/sdk-v0.3.0
[regrid-research-v0.8.0]: https://github.com/domfahey/regrid/releases/tag/regrid-research-v0.8.0
[sdk-v0.4.0]: https://github.com/domfahey/regrid/releases/tag/sdk-v0.4.0
[regrid-research-v0.9.0]: https://github.com/domfahey/regrid/releases/tag/regrid-research-v0.9.0
[sdk-v0.4.1]: https://github.com/domfahey/regrid/releases/tag/sdk-v0.4.1
[regrid-research-v0.9.1]: https://github.com/domfahey/regrid/releases/tag/regrid-research-v0.9.1
[sdk-v0.4.2]: https://github.com/domfahey/regrid/releases/tag/sdk-v0.4.2
[regrid-research-v0.9.2]: https://github.com/domfahey/regrid/releases/tag/regrid-research-v0.9.2
[sdk-v0.4.3]: https://github.com/domfahey/regrid/releases/tag/sdk-v0.4.3
[regrid-research-v0.9.3]: https://github.com/domfahey/regrid/releases/tag/regrid-research-v0.9.3
[sdk-v0.4.4]: https://github.com/domfahey/regrid/releases/tag/sdk-v0.4.4
[regrid-research-v0.9.4]: https://github.com/domfahey/regrid/releases/tag/regrid-research-v0.9.4
[regrid-research-v0.9.5]: https://github.com/domfahey/regrid/releases/tag/regrid-research-v0.9.5
[sdk-v0.4.5]: https://github.com/domfahey/regrid/releases/tag/sdk-v0.4.5
[regrid-research-v0.9.6]: https://github.com/domfahey/regrid/releases/tag/regrid-research-v0.9.6
[sdk-v0.5.0]: https://github.com/domfahey/regrid/releases/tag/sdk-v0.5.0
[regrid-research-v0.9.7]: https://github.com/domfahey/regrid/releases/tag/regrid-research-v0.9.7
[sdk-v0.5.1]: https://github.com/domfahey/regrid/releases/tag/sdk-v0.5.1
[regrid-research-v0.9.8]: https://github.com/domfahey/regrid/releases/tag/regrid-research-v0.9.8
[sdk-v0.6.0]: https://github.com/domfahey/regrid/releases/tag/sdk-v0.6.0
[regrid-research-v0.9.9]: https://github.com/domfahey/regrid/releases/tag/regrid-research-v0.9.9
[sdk-v0.6.1]: https://github.com/domfahey/regrid/releases/tag/sdk-v0.6.1
[regrid-research-v0.9.10]: https://github.com/domfahey/regrid/releases/tag/regrid-research-v0.9.10
[sdk-v0.7.0]: https://github.com/domfahey/regrid/releases/tag/sdk-v0.7.0
[regrid-research-v0.9.11]: https://github.com/domfahey/regrid/releases/tag/regrid-research-v0.9.11
[sdk-v0.8.0]: https://github.com/domfahey/regrid/releases/tag/sdk-v0.8.0
[regrid-research-v0.9.12]: https://github.com/domfahey/regrid/releases/tag/regrid-research-v0.9.12
[sdk-v0.9.0]: https://github.com/domfahey/regrid/releases/tag/sdk-v0.9.0
[regrid-research-v0.9.13]: https://github.com/domfahey/regrid/releases/tag/regrid-research-v0.9.13
[sdk-v0.10.0]: https://github.com/domfahey/regrid/releases/tag/sdk-v0.10.0
[regrid-research-v0.9.14]: https://github.com/domfahey/regrid/releases/tag/regrid-research-v0.9.14
