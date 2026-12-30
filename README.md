# Regrid Python SDK (Unofficial)

> **Unofficial project:** This independent community project (SDK, CLI, and Claude plugin) is not affiliated with, maintained by, or endorsed by Regrid (Loveland Technologies, LLC).

Synchronous Python SDK and CLI for the [Regrid](https://regrid.com/) Parcel API v2 and Tileserver v1, built on HTTPX and Pydantic v2. Also includes a bundled Claude Code and Cowork plugin for US property research, offline satellite maps, and field catalog tooling.

## Scope

This project targets **United States** parcel data; US endpoints are prioritized for development, verification, and the Claude plugin. Existing Canadian (`country="ca"`) routes remain maintained and tested without new feature work. Regrid Global (international) and Batch Processing APIs are out of scope.

## Installation

Requires Python 3.11 or later. The SDK is not published to PyPI; install a prebuilt wheel from [GitHub Releases](https://github.com/domfahey/regrid/releases) or install from a source checkout:

```sh
# From a GitHub Releases wheel (uv or pip)
uv pip install regrid_sdk-0.10.1-py3-none-any.whl
# Or: pip install regrid_sdk-0.10.1-py3-none-any.whl

# Or from source checkout (provides .venv/bin/regrid)
git clone https://github.com/domfahey/regrid.git && cd regrid
make install   # or: uv sync / pip install -e .
.venv/bin/regrid --help

# Or add a local checkout to another uv project
uv add /absolute/path/to/regrid
```

Public `/schemas/*` endpoints and offline commands require no credentials. For authenticated endpoints, copy `.env.sample` to `.env` privately and set `REGRID_TOKEN`:

```sh
cp -n .env.sample .env
make doctor                                 # checks local config only; no API call
uv run --env-file .env --no-sync regrid usage
```

The SDK and CLI never auto-load `.env`. Pass `uv run --env-file .env --no-sync ...` for authenticated commands and scripts, or export `REGRID_TOKEN` in your shell. See [CONTRIBUTING.md](CONTRIBUTING.md) and [docs/verification.md](docs/verification.md) for development commands, coverage gates, and live smoke checks.

## Quickstart

```python
import os
from regrid import RegridClient, TypedRegridClient

with RegridClient(os.environ["REGRID_TOKEN"]) as client:
    match = client.address("123 Main St, Dallas, TX", limit=1)
    for feature in match.get("parcels", {}).get("features", []):
        print(feature["properties"])

    nearby = client.point(lat=32.7767, lon=-96.7970, radius=10, limit=5)
    filtered = client.query({"geoid": {"eq": "48113"}}, path="/us/tx/dallas", limit=5)
    schema = client.schema()  # public endpoint, no token charge

with TypedRegridClient(os.environ["REGRID_TOKEN"]) as typed_client:
    typed_match = typed_client.address("123 Main St, Dallas, TX", limit=1)
    if typed_match.parcels and typed_match.parcels.features:
        props = typed_match.parcels.features[0].properties
        print(props.headline if props else None)
```

```sh
.venv/bin/regrid schema parcel
uv run --env-file .env --no-sync regrid address "123 Main St, Dallas, TX" --options '{"limit":1}'
uv run --env-file .env --no-sync regrid query --validate-fields --fields '{"geoid":{"eq":"48113"}}' --options '{"limit":5}'
uv run --env-file .env --no-sync regrid address-map "123 Main St, Dallas, TX" parcel.html --neighbours
.venv/bin/regrid fields explain usedesc
```

Every API command prints `regrid: requests made: N` on stderr (tracked via `RegridClient.request_count`). See [docs/cli.md](docs/cli.md) for all CLI commands, JSON/`@file` inputs, bounded paging, offline map/export/merge workflows, and county freshness caching.

## Key Features

- **Typed responses & US field catalog**
  - Opt into `TypedRegridClient` (`regrid.models`) and strict `ParcelFields` (`regrid.parcel_fields`) via `properties.typed_fields`, while `RegridClient` and the CLI preserve raw JSON dictionaries.
  - Bundles a 169-field US parcel catalog (`regrid.catalog`), four addon snapshots (`zoning`, `building`, `address`, `enhanced_ownership`), and offline filter checking (`regrid validate-query` / `validate_query_offline()`). See [docs/cli.md](docs/cli.md), [docs/model-coverage.md](docs/model-coverage.md), and [docs/parcel-schema-guidance.md](docs/parcel-schema-guidance.md).
- **Explicit bounded pagination**
  - Single-request methods (`point()`, `area()`, `query()`) never auto-paginate.
  - Opt into `paged_search` / `paged_search_typed` (`regrid.paging`, with `partial_paged_result` recovery) or CLI `--max-records` to walk the exclusive `offset_id=0` cursor under a strict `ceil(N / limit)` request cap and deterministic deduplication. See [docs/cli.md](docs/cli.md).
- **Offline maps, exports, and freshness**
  - Standard-library-only `regrid.offline` helpers power `map`, `export`, `merge`, `fields`, and `freshness` with no API client required for offline commands.
  - Enforces US scope, checks polygon area against recorded square footage, caches `/verse` county dates locally, and writes outputs atomically with `--replace`. See [docs/cli.md](docs/cli.md) and [ADR 0006](docs/adr/0006-self-contained-map-and-offline-export-boundaries.md).

## Methods

| Method | API resource |
| --- | --- |
| `point(lat=None, lon=None, *, geojson=None, country='us', method='GET', **options)` | `/parcels/point`; GeoJSON takes precedence |
| `area(geojson, *, country='us', method='GET', **options)` | `/parcels/area` |
| `address(query, *, country='us', **options)` | `/parcels/address` |
| `apn(parcelnumb, *, country='us', **options)` | `/parcels/apn` |
| `owner(owner, *, country='us', **options)` | `/parcels/owner` (US only) |
| `query(fields, *, country='us', validate_fields=False, allow_unknown_fields=False, **options)` | `/parcels/query`; field/operator filter map |
| `validate_query(fields, *, country='us', paging=False, validate_fields=False, allow_unknown_fields=False, **options)` | Offline query and `offset_id` paging validator |
| `parcel(ll_uuid, *, country='us', **options)` | `/parcels/{ll_uuid}` |
| `parcel_path(path, *, country='us', **options)` | `/parcels/path` |
| `typeahead(query, *, country='us')` | `/parcels/typeahead` (US only) |
| `client_token_typeahead(exp=None)` | `/client_token/typeahead`; temporary token |
| `schema(name='parcel', **options)` | `/schemas/{name}`; public, no token |
| `verse(*, country='us', **options)` | `/verse`; county metadata |
| `usage(*, country='us', detailed=False, **options)` | `/usage` or `/usage/detailed` |
| `report(comment=None, *, path=None, ll_uuid=None, details=None)` | POST `/report`; external data issue |
| `tilejson(*, format='mvt')` | Tileserver TileJSON (`mvt` or `png`) |
| `tile(z, x, y, *, format='mvt', retina=False)` | Tile bytes (`retina` for PNG) |
| `grid(z, x, y, *, metadata=None)` | UTFGrid JSON via raster TileJSON |

`point` and `area` accept `method="POST"` for larger GeoJSON payloads, and `country="ca"` selects supported Canadian routes. See [docs/api-coverage.md](docs/api-coverage.md) for all 33 supplied OpenAPI operations and option profiles, [docs/utfgrid.md](docs/utfgrid.md) for Tileserver UTFGrid discovery, and [docs/reference.md](docs/reference.md) for the supplied API reference summary.

## Errors, Cost, and Credentials

- **Error hierarchy:** Catch `RegridError`, `RegridHTTPError` (exposes `.status_code`), `AuthenticationError`, and `RegridDecodeError`; exception messages redact upstream bodies, credentials, and request URLs.
- **Strict input validation:** Invalid types, coordinates, limits, or unsupported options raise `ValueError` or `TypeError` before transport; geometry topology, polygon area, and entitlements remain server-validated.
- **Credential transport:** Parcel API v2 sends `REGRID_TOKEN` in the `x-regrid-token` HTTP header; Tileserver v1 (`tilejson`, `tile`, `grid`) sends `?token=`. Keep tokens server-side and avoid unredacted HTTPX info/debug logging.
- **No implicit requests:** Single-request methods never auto-retry, follow redirects, or auto-paginate; applications enforce call and record budgets via `RegridClient.request_count` and explicit bounded paging.
- **Explicit dataset defaults:** The SDK defaults `return_parcels=True` where supported due to conflicting upstream defaults; pass `return_parcels=False` or addon flags (`return_zoning`, `return_matched_buildings`, `return_matched_addresses`, `return_enhanced_ownership`) explicitly.
- **Explicit env loading:** `REGRID_TOKEN` is never auto-loaded from `.env`; pass `uv run --env-file .env --no-sync ...` or process environment variables, and treat `client_token_typeahead` responses as temporary credentials.

## Claude Plugin

The `plugins/regrid-research/` package builds three ZIP archives (`make plugin-build`) from one canonical research skill and standard-library-only offline helpers:

- `dist/regrid-research-cowork-0.9.15.zip`: remote connector declaration and skills for Cowork.
- `dist/regrid-research-claude-code-0.9.15.zip`: native HTTP MCP connection and skills for Claude Code.
- `dist/regrid-property-research-skill-0.9.15.zip`: standalone skill bundle with references.

See [plugins/regrid-research/README.md](plugins/regrid-research/README.md) for installation, request accounting, and offline evaluation details.

## Documentation

See the [full documentation index](docs/README.md), or jump directly to:

**User Guides**
- [CLI & Offline Workflows](docs/cli.md): full command reference, bounded paging, maps, exports, merges, and county freshness.
- [API Coverage](docs/api-coverage.md): all 33 supplied OpenAPI operations and parameter profiles.
- [Model Coverage](docs/model-coverage.md): Pydantic v2 response models and `.to_dict()` behavior.
- [Parcel Schema Guidance](docs/parcel-schema-guidance.md): US field meanings, standardized alternatives, and coverage limitations.
- [UTFGrid Discovery](docs/utfgrid.md): TileJSON-driven grid endpoints and origin checks.
- [API Reference Summary](docs/reference.md): condensed upstream API contract notes.

**Project & Contributing**
- [Architecture](docs/architecture.md): module boundaries, validation flow, and ADRs (`docs/adr/`).
- [Verification & Live Checks](docs/verification.md): CI gates, coverage requirements, `make live` / `make live-full`, and browser QA.
- [Todos & Roadmap](docs/todos.md): remaining open items and scope decisions.
- [Contributing](CONTRIBUTING.md), [Code of Conduct](CODE_OF_CONDUCT.md), [Repository Guidelines](AGENTS.md), [Security Policy](SECURITY.md), and [Changelog](changelog.md).

## License

This community-maintained project is unofficial and is not affiliated with or endorsed by Regrid (Loveland Technologies, LLC). Code is licensed under the [MIT License](LICENSE); Regrid trademarks, service access, and parcel data remain subject to their respective owners' terms.
