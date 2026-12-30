# Architecture

The SDK separates API transport, endpoint behavior, request validation, and optional response modeling. It is synchronous and uses HTTPX plus Pydantic v2. The CLI deliberately uses the dictionary client so introducing typed models does not change command output.

Scope is US parcel data; see [README](../README.md#scope). Canadian routes are maintained
but not extended, and the Global and Batch APIs are intentionally absent.

## Components

| Module | Responsibility |
| --- | --- |
| `client.py` | HTTP client lifecycle, token injection, HTTP errors, JSON decoding, search limits, and tiles |
| `grids.py` | TileJSON-driven UTFGrid discovery, URL validation, and token replacement |
| `endpoints.py` | US/Canada routes, supported options, query serialization, GET/POST bodies, and stateless `validate_query_offline()` |
| `requests.py` | Strict request models, cached endpoint-option models, and sanitized validation failures |
| `config.py` | Client settings, HTTPS base URLs, limits, tile coordinates, and token storage |
| `_uuid.py` | Shared strict `parcel_uuid()` validator for `endpoints.py` and `parcel_fields.py` |
| `catalog.py`, `data/*_fields.json` | Versioned, immutable US parcel (`parcel_fields.json`, with grounded `units` and local-search `aliases`) and addon (`zoning`, `building`, `address`, `enhanced_ownership`) field definitions and evidence-backed metadata |
| `parcel_fields.py` | Generated opt-in strict parcel attributes, preserving JSON representations |
| `query_catalog.py` | Optional US query field/operator validation before transport (delegates to `regrid.offline.fields.validate_catalog_filters()` using a precomputed read-only `PARCEL_FIELDS` index) |
| `models.py` | Response envelopes, discriminated GeoJSON models, usage, metadata, and serialization |
| `typed.py` | `TypedRegridClient`, which validates raw responses into endpoint-specific models and mirrors read-only client config/count properties |
| `paging.py` | Explicit opt-in bounded cursor pagination (`paged_search`, `paged_search_typed`, `partial_paged_result`, `PagingError`) |
| `cli.py` | Argument parsing, JSON or `@file` input, command dispatch, and output formatting |
| `offline/` (`map.py`, `fields.py`, `freshness.py`) | Standard-library-only offline helpers for satellite map rendering/export/multi-page response merging, field catalog lookup and US query-filter validation (`validate-query`), and cached `/verse` freshness; source of the skill's bundled scripts |
| `doctor.py` | Local `.env` and `REGRID_TOKEN` configuration check without contacting the API |
| `schema_check.py` | Zero-token live drift check comparing all five public US `/schemas/*` endpoints against bundled catalogs (`make schema-check`) |
| `live.py`, `live_full.py` | Opt-in, bounded live-service smoke tests (`make live`, `make live-full`) reporting status and aggregate counts only |
| `_diagnostics.py` | Shared process-wide `suppress_logging()` helper for `schema_check.py`, `live.py`, and `live_full.py` |
| `__init__.py`, `__main__.py` | Public imports and `python -m regrid` entry point |

## Request and Response Flow

```mermaid
flowchart TD
    CLI[CLI] --> Raw[RegridClient]
    App[Python application] --> Raw
    App --> Typed[TypedRegridClient]
    Typed --> Raw
    Raw --> Endpoints[Endpoint selection and strict request validation]
    Endpoints --> HTTP[HTTPX transport]
    HTTP --> API[Regrid Parcel or Tileserver API]
    API --> Decode[HTTP status and JSON validation]
    Decode --> Dict[Raw dictionary]
    Dict --> App
    Dict --> Models[Optional typed response validation]
    Models --> App
    Dict --> CLI
```

`RegridClient` inherits endpoint helpers from `EndpointsMixin` and exposes read-only `base_url`, `tiles_base_url`, and `timeout` properties alongside `request_count`. Helpers validate options against the selected endpoint and country, serialize GeoJSON and field filters, and call `_request`. The transport applies a default search limit on parcel searches, injects the token for authenticated requests, and decodes JSON. Binary tile responses bypass JSON decoding. Offline CLI commands (`map`, `export`, `fields`, `merge`, `validate-query`) invoke `regrid.offline` or `endpoints.validate_query_offline` directly without constructing a `RegridClient`.

`TypedRegridClient` owns a `RegridClient` exposed as `.raw`; both share one transport and lifetime, and `TypedRegridClient` exposes read-only `base_url`, `tiles_base_url`, `timeout`, and `request_count` properties delegating to `.raw`. Its methods delegate to the raw client, then validate the response (`validate_query()` delegates offline query and paging validation without making a request). UTFGrid can first discover its URL through TileJSON. `.to_dict()` serializes an existing model without another API call. Closing the typed client also closes `.raw`.

`regrid.paging` keeps bounded searches separate from the single-request client methods. The SDK helpers and CLI `--max-records` share the same loop. It checks options before transport, limits request count to `ceil(max_records / limit)`, and subtracts every returned parcel row from the allowance before deduplication. The merge preserves the first representation of numeric cursor IDs, merges sibling collections and retains later metadata. A missing continuation list or a page larger than requested stops the search as incomplete.

`paged_search_typed` validates each original page before merging and validates the final response. The optional `progress` dictionary holds `merged`, `features` and `pages` for recovery with `partial_paged_result()`. A rejected typed page never enters progress. The client request counter includes every attempted HTTP request.

## Validation and Compatibility

Request models use strict types and reject extra parameters. Model schemas for endpoint-specific options are cached. APNs remain strings. Booleans cannot substitute for integer limits or coordinates. The client checks coordinate ranges, finite numbers, radius bounds and tile indices locally. Point and MultiPoint searches validate each longitude/latitude pair and optional elevation, including within a GeoJSON Feature.

Response models validate known fields while allowing unknown fields. County attributes remain extensible dictionaries. Serialization uses aliases and excludes unset defaults, preserving omitted versus explicitly null fields. Count-only responses are selected explicitly rather than being interpreted as empty parcel responses.

Address, ownership, building, zoning, typeahead, and county properties are typed while retaining unknown fields. `SchemaResponse.field_definitions` exposes validated definitions for both enveloped schemas (also accessible via `.schema_`) and direct schema maps without changing their serialized shape. The API models check GeoJSON structure and leave polygon topology and area checks to the server.

The offline map helper checks both parcel path locations for US scope and validates boundaries across `render()`, `export()`, and direct `area_check()`. Each retained polygon must have positive net area. For measurement only, the helper removes redundant vertices on straight edges, including edges crossing the antimeridian. When several holes share a polygon, an exact planar check catches holes that consume the entire shell despite spherical rounding. Reported areas still use the spherical calculation. HTML receives only checked geometry types and coordinates; HTML rendering shifts western longitudes by `+360` when displayed subject and neighbour geometries and fallback points span >180° across the antimeridian, while preserving original coordinates for measurement and GeoJSON export. `load_neighbours()` excludes selected subjects by non-blank `ll_uuid` first or else a consistent full 5-segment US parcel path (warning when neither can be compared, and rejecting invalid `subject_ids` or non-US subject paths with `MapError`). GeoJSON export keeps the source geometry, and CSV export neutralizes cells starting with `=`, `+`, `-`, `@`, tab, CR, LF, or leading whitespace before those prefixes (plain numbers stay unprefixed).

The freshness CLI caches only responses containing usable US county data. Validation and county lookup unwrap the same collection. For an explicit cache, the CLI checks the destination before dispatch and again after staging. It opens regular files with `O_NOFOLLOW | O_NONBLOCK`, verifies the open file's identity, and rechecks the path's identity, mode, size, and timestamps after decoding. A detected change prevents replacement. The final check and atomic rename are separate filesystem operations, so callers should avoid concurrent edits to that path. The managed default can recover from corrupt files.

New explicit caches use an exclusive hard link to the staged file. If hard links are unavailable, Windows uses a rename that refuses existing destinations. POSIX uses exclusive creation with mode `0600`. A concurrent reader may see incomplete JSON during that fallback and treat it as a miss.

## Credentials and Errors

Authentication sends the client token in the `x-regrid-token` HTTP header for Parcel API v2 requests and keeps the `token` query parameter for Tileserver v1 requests (`tilejson`, `tile`, `grid`). The client validates tokens as printable ASCII without whitespace, stores them as `SecretStr`, and unwraps them only when constructing authenticated requests. Public schema requests omit authentication. Base URLs must use HTTPS and contain no credentials, query, or fragment; overrides must point to trusted destinations.

HTTP errors expose status codes without upstream bodies or request URLs; missing credentials and HTTP 401/403 raise `AuthenticationError`. Transport, JSON-decode, invalid-UUID, request-validation, and typed-response validation failures discard their underlying `__context__` so raw credentials, URLs, bodies, or rejected inputs cannot leak. Invalid JSON and non-finite upstream numbers are rejected. Temporary-token models (`ClientTokenResponse.token`) and `TokenUsage.token_fragment` mask credentials in normal representations; explicit `ClientTokenResponse.to_dict()` exports reveal the temporary token.

HTTPX request/debug logging can still include Tileserver query URLs or headers, so applications must redact logs. The SDK client implements no automatic retries, redirects, pagination, result caching, or task-level budgets; explicit opt-in bounded pagination lives in `regrid.paging` (used directly or via CLI `--max-records`), and `/verse` caching lives in `freshness`. Applications must manage broader usage limits and licensing obligations.

## Testing and Extension

The [contract inventory](api-coverage.md) maps all 33 supplied operations to exact SDK and CLI wire assertions. Mocked tests exercise endpoint serialization, country differences, model validation, CLI output, and errors. `make check` enforces expanded Ruff lint rules, formatting, `mypy --strict` typing, and 95% combined line/branch coverage overall and per module. Separate `make e2e` tests use a local HTTPS server, temporary trusted certificates, and subprocess CLI calls; they require socket access and never contact Regrid. On Ubuntu Python 3.12, the `check` CI job also runs `scripts/verify_dist.py --smoke-install --verify-plugins` to verify the sdist, wheel, isolated wheel smoke install, and all three plugin/skill ZIP archives, while opt-in `make browser-qa` tests (`tests/test_map_browser.py`, `@pytest.mark.browser`) run in their own dedicated Ubuntu Python 3.12 CI job to verify rendered map HTML/JS/DOM/XSS behavior in headless Chromium/Chrome against SRI-verified vendored Leaflet `1.9.4` fixtures (or live CDN via `--live-cdn`).

For a new endpoint, add its route and exact options, extend request validation, provide an appropriate typed response and facade method, then expose the CLI command. Add mocked request/response tests (`tests/test_api_contract.py`), an E2E test (`tests/test_e2e*.py`, enforced by `tests/test_e2e_inventory.py`), CLI and method docs (`README.md` `## Methods` and `plugins/regrid-research/skills/property-research/references/cli.md`, enforced by `tests/test_cli_docs.py`), [docs/api-coverage.md](api-coverage.md), and `changelog.md`. Preserve raw access for upstream responses that are not yet modeled.

## Field Catalog Maintenance

The parcel and addon field catalogs are bundled package data (`src/regrid/data/parcel_fields.json` plus `zoning_fields.json`, `building_fields.json`, `address_fields.json`, and `enhanced_ownership_fields.json`). `parcel_fields.json` also records grounded `units` (26 fields; `null` where unspecified) and human-readable `aliases` (48 fields) matched strictly during local `fields.search()` lookup and never rewritten into API query parameters. `make generate` runs `scripts/generate_parcel_fields.py` (producing static attributes in `src/regrid/parcel_fields.py` for IDE/type-checker discovery) and `scripts/generate_skill_fields.py` (producing the compact skill references `plugins/regrid-research/skills/property-research/references/fields.json` and `*_fields.json`); tests reject drift in any generated file. Run `make schema-check` (`python -m regrid.schema_check`) for a zero-token live drift check across all five public US `/schemas/*` endpoints. `ParcelProperties.typed_fields` validates on each explicit access, so raw mutable dictionaries remain authoritative. Query catalog checks are opt-in and US-only; the normal structural checks always apply. Unknown metadata remains unknown, and county-level coverage lookup is deferred under Option C (retaining `ParcelField.coverage_column` as catalog metadata only; see [Proposal 021](proposals/021-county-coverage-helper.md)).

## Plugin and Offline Helper Boundary

Canonical Claude skills, slash commands (`commands/`), contracts, and evaluation fixtures live in `plugins/regrid-research/`. Standard-library offline helpers in `src/regrid/offline/` (`map.py`, `fields.py`, `freshness.py`) are synced byte-identically into `plugins/regrid-research/skills/property-research/scripts/` via `make sync` (`scripts/sync_skill_helpers.py`, enforced by `tests/test_skill_helper_sync.py`), while `workflow.py` is skill-only for checkpoint/handoff ledgers. `make plugin-build` (`scripts/build_claude_plugins.py`) builds deterministic Cowork, Claude Code, and standalone skill ZIPs in `dist/` from this single source tree (shipping `commands/` and `.claude-plugin/icon.png` only in the two plugin archives).

## Architecture Decision Records

Settled architectural decisions and their trade-offs are recorded in [docs/adr/](adr/README.md). Design spikes and proposals (open or historical) live in `docs/proposals/`.
