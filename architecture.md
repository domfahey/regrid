# Architecture

The SDK separates API transport, endpoint behavior, request validation, and optional response modeling. It is synchronous and uses HTTPX plus Pydantic v2. The CLI deliberately uses the dictionary client so introducing typed models does not change command output.

Scope is US parcel data; see [README](README.md#scope). Canadian routes are maintained
but not extended, and the Global and Batch APIs are intentionally absent.

## Components

| Module | Responsibility |
| --- | --- |
| `client.py` | HTTP client lifecycle, token injection, HTTP errors, JSON decoding, search limits, and tiles |
| `grids.py` | TileJSON-driven UTFGrid discovery, URL validation, and token replacement |
| `endpoints.py` | US/Canada routes, supported options, query serialization, and GET/POST bodies |
| `requests.py` | Strict request models, cached endpoint-option models, and sanitized validation failures |
| `config.py` | Client settings, HTTPS base URLs, limits, tile coordinates, and token storage |
| `catalog.py`, `data/parcel_fields.json` | Versioned, immutable US field definitions and evidence-backed metadata |
| `parcel_fields.py` | Generated opt-in strict parcel attributes, preserving JSON representations |
| `query_catalog.py` | Optional US query field/operator validation before transport |
| `models.py` | Response envelopes, discriminated GeoJSON models, usage, metadata, and serialization |
| `typed.py` | `TypedRegridClient`, which validates raw responses into endpoint-specific models and mirrors read-only client config/count properties |
| `paging.py` | Explicit opt-in bounded cursor pagination (`paged_search`, `paged_search_typed`, `partial_paged_result`, `PagingError`) |
| `cli.py` | Argument parsing, JSON or `@file` input, command dispatch, and output formatting |
| `offline/` (`map.py`, `fields.py`, `freshness.py`) | Standard-library-only offline helpers for satellite map rendering/export, field catalog lookup, and cached `/verse` freshness; source of the skill's bundled scripts |
| `doctor.py` | Local `.env` and `REGRID_TOKEN` configuration check without contacting the API |
| `live.py`, `live_full.py` | Opt-in, bounded live-service smoke tests (`make live`, `make live-full`) reporting status and aggregate counts only |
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
    Dict --> Models[Optional typed response validation]
    Models --> App
    Dict --> CLI
```

`RegridClient` inherits endpoint helpers from `EndpointsMixin` and exposes read-only `base_url`, `tiles_base_url`, and `timeout` properties alongside `request_count`. Helpers validate options against the selected endpoint and country, serialize GeoJSON and field filters, and call `_request`. The transport applies a default search limit, injects the token for authenticated requests, and decodes JSON. Binary tile responses bypass JSON decoding.

`TypedRegridClient` owns a `RegridClient` exposed as `.raw`; both share one transport and lifetime, and `TypedRegridClient` exposes read-only `base_url`, `tiles_base_url`, `timeout`, and `request_count` properties delegating to `.raw`. Its methods delegate to the raw client, then validate the response (`validate_query()` delegates offline query and paging validation without making a request). UTFGrid can first discover its URL through TileJSON. `.to_dict()` serializes an existing model without another API call. Closing the typed client also closes `.raw`.

`regrid.paging` (`paged_search`, `paged_search_typed`, `partial_paged_result`) sits outside `RegridClient` and `TypedRegridClient` so single-request methods (`point()`, `area()`, `query()`) remain strictly unpaginated. `paged_search` enforces pre-billing guards, caps requests via mandatory `max_records` and `limit`, merges sibling collections, and clears then updates an optional `progress` dict (`merged`, `features`, `pages`) per page for mid-stream recovery via `partial_paged_result()`; the CLI's `--max-records` delegates directly to it.

## Validation and Compatibility

Request models use strict types and reject extra parameters. Model schemas for endpoint-specific options are cached. APNs remain strings; booleans cannot substitute for integer limits. Coordinate ranges, finite numbers, radius bounds, and tile indices are checked locally.

Response models validate known fields while allowing unknown fields. County attributes remain extensible dictionaries. Serialization uses aliases and excludes unset defaults, preserving omitted versus explicitly null fields. Count-only responses are selected explicitly rather than being interpreted as empty parcel responses.

Address, ownership, building, zoning, typeahead, and county properties are typed while retaining unknown fields. Direct schema maps expose validated `.field_definitions` without changing their serialized shape; enveloped schema fields remain accessible through `.schema_`. GeoJSON coordinate structures are modeled, but topology and polygon area are not calculated locally. These boundaries reflect inconsistencies in the supplied API specification.

## Credentials and Errors

Authentication uses the API's `token` query parameter. The client stores credentials as `SecretStr` and unwraps them only when constructing authenticated requests. Public schema requests omit authentication. Base URLs must use HTTPS and contain no credentials, query, or fragment; overrides must point to trusted destinations.

HTTP errors expose status codes without upstream bodies or request URLs. Request and typed-response validation failures discard the input-bearing Pydantic exception. Invalid JSON and non-finite upstream numbers are rejected. Temporary-token models mask credentials in normal representations; explicit `.to_dict()` exports reveal their temporary token.

HTTPX request logging can include tokens in URLs, so applications must redact logs. The SDK client implements no automatic retries, redirects, pagination, result caching, or task-level budgets; explicit opt-in bounded pagination lives in `regrid.paging` (used directly or via CLI `--max-records`), and `/verse` caching lives in `freshness`. Applications must manage broader usage limits and licensing obligations.

## Testing and Extension

The [contract inventory](docs/api-coverage.md) maps all 33 supplied operations to exact SDK and CLI wire assertions. Mocked tests exercise endpoint serialization, country differences, model validation, CLI output, and errors. `make check` enforces lint, formatting, typing, and 95% combined line/branch coverage overall and per module. Separate `make e2e` tests use a local HTTPS server, temporary trusted certificates, and subprocess CLI calls; they require socket access and never contact Regrid.

For a new endpoint, add its route and exact options, extend request validation, provide an appropriate typed response and facade method, then expose the CLI command. Add mocked request/response tests and update the README and changelog. Preserve raw access for upstream responses that are not yet modeled.

## Field Catalog Maintenance

The catalog is bundled package data. `scripts/generate_parcel_fields.py` produces static attributes for IDE/type-checker discovery; tests reject stale generated code. `ParcelProperties.typed_fields` validates on each explicit access, so raw mutable dictionaries remain authoritative. Query catalog checks are opt-in and US-only; the normal structural checks always apply. Unknown metadata remains unknown, and live coverage retrieval is separate.
