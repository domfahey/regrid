# Regrid SDK

A synchronous Python SDK and command-line client for the [Regrid](https://regrid.com/) Parcel and Tileserver APIs, built on HTTPX and Pydantic v2. `RegridClient` keeps dictionary responses for compatibility; `TypedRegridClient` validates responses into models. Both validate request parameters strictly. Tile requests return bytes.

## Scope

This project targets **United States** parcel data. US endpoints are the only ones
prioritized for development, verification, and the Claude plugin. Canadian
(`country="ca"`) routes from the supplied contract remain implemented and tested
but receive no further feature work. Regrid's Global (international) and Batch
Processing APIs are out of scope and not implemented.

## Documentation

- [Repository guidelines](AGENTS.md): module layout, coding conventions, test gates, and plugin workflow.
- [Architecture](architecture.md): components, request flow, validation boundaries, and extension points.
- [Contributing](CONTRIBUTING.md): setup, tests, and pull request workflow.
- [Security policy](SECURITY.md) and [code of conduct](CODE_OF_CONDUCT.md).
- [Changelog](changelog.md): user-visible changes and release status.
- [API reference](REFERENCE.md): the supplied Regrid API documentation summary.
- [Operation coverage](docs/api-coverage.md): all 33 supplied OpenAPI operations and parameter profiles.
- [Parcel schema guidance](docs/parcel-schema-guidance.md): field meanings, standardized alternatives, and coverage limitations.
- [Response models](docs/model-coverage.md) and [UTFGrid](docs/utfgrid.md): typed fields and tileserver discovery.
- [Todos](todos.md): remaining open items and out-of-scope decisions.

## Installation

Requires Python 3.11 or later, Git, Make, and [uv](https://docs.astral.sh/uv/).
Clone the source and try the CLI without credentials or API calls:

```sh
git clone https://github.com/domfahey/regrid.git
cd regrid
make install
.venv/bin/regrid --help
```

The editable installation provides `.venv/bin/regrid`. Activate `.venv` to use
`regrid` directly, or run `uv run regrid`. Public schema commands do not require
a token. Development dependencies resolve locally; `uv.lock` is not tracked.
The SDK is not published to PyPI; prebuilt wheels are attached to
[GitHub Releases](https://github.com/domfahey/regrid/releases) (for example,
`pip install regrid_sdk-0.10.0-py3-none-any.whl`).

### Optional authenticated setup

Only configure a token when calling authenticated Regrid endpoints. Create `.env`
from `.env.sample` if it does not already exist, then edit it privately:

```sh
# First-time setup only; do not overwrite an existing .env.
cp -n .env.sample .env
# Edit .env locally, then check configuration without contacting Regrid.
make doctor
# Explicit authenticated usage request; does not retrieve parcels.
uv run --env-file .env --no-sync regrid usage
```

The SDK and CLI do not automatically load `.env`. Use `uv run --env-file .env`
for authenticated commands or SDK scripts; it loads credentials into the child
process. Keep tokens in local configuration or a secret manager. `.env` and
`.env.*` are ignored; `.env.sample` is placeholder-only. Never commit credentials,
private keys, or populated environment files. Later direct CLI/Python examples
assume `REGRID_TOKEN` is already available in their process environment.

To add a source checkout to another uv project:

```sh
uv add /absolute/path/to/regrid
```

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

## Command line

```sh
.venv/bin/regrid --help
.venv/bin/regrid schema parcel
.venv/bin/regrid address "123 Main St, Dallas, TX" --options '{"limit":1,"path":"/us/tx/dallas"}'
.venv/bin/regrid apn "0012340000" --options '{"path":"/us/tx/dallas"}'
.venv/bin/regrid point --lat 32.7767 --lon -96.7970 --options '{"radius":10,"limit":5}'
.venv/bin/regrid query --validate-fields --fields '{"geoid":{"eq":"48113"}}' --options '{"limit":5}'
.venv/bin/regrid validate-query --validate-fields --paging --fields '{"geoid":{"eq":"48113"}}' --options '{"limit":5}'   # offline query/paging validation, no request
.venv/bin/regrid area --method POST --geojson @area.geojson --options '{"limit":5}'
.venv/bin/regrid parcel-path /us/nj/camden/haddonfield/123 --options '{"return_parcels":true}'   # refresh a saved result by path
.venv/bin/regrid usage --detailed
.venv/bin/regrid tilejson --format mvt
.venv/bin/regrid grid 15 8828 12121
.venv/bin/regrid tile 15 8828 12121 --format png --retina --output parcel.png [--replace]
.venv/bin/regrid map response.json parcel.html          # offline satellite map of a saved response
.venv/bin/regrid address-map "123 Main St, Dallas, TX" parcel.html   # one request, saves parcel.json
.venv/bin/regrid address-map "123 Main St, Dallas, TX" parcel.html --neighbours   # opt-in: one extra request, up to 25 records
.venv/bin/regrid point --lat 32.7767 --lon -96.7970 --options '{"limit":100}' --max-records 300   # bounded paging
.venv/bin/regrid point --lat 32.7767 --lon -96.7970 --options '{"return_count":true}'   # count matches before pulling
.venv/bin/regrid fields search owner          # offline field catalog (matches names, descriptions, categories, aliases; shows grounded units)
.venv/bin/regrid fields explain usedesc
.venv/bin/regrid fields --schema zoning explain max_far   # offline addon schema catalog (zoning, building, address, enhanced_ownership, all)
.venv/bin/regrid freshness --path /us/nj/camden   # county data dates from a cached /verse response (refetched after 30 days; --max-age-days N)
.venv/bin/regrid export parcel.json --csv parcel.csv --geojson parcel.geojson   # offline export
.venv/bin/regrid merge page1.json page2.json --output merged.json [--replace]   # offline multi-page response merge
```

Every API command prints `regrid: requests made: N` on stderr. It is the last line except for `address-map` and `freshness`, which can print final notes or errors afterward. SDK callers can read `RegridClient.request_count`.

**Bounded searches.** Use `--max-records N` on `point` (GET), `area` or `query` with a positive integer `limit` in `--options`. The CLI manages the exclusive `offset_id` cursor, starting at 0 for ascending ID order. Without an initial cursor, point and area can return the first page in spatial order. The CLI rejects a supplied cursor, `return_count=true` or `return_parcels=false` when paging.

- The cap is `ceil(N / limit)` requests. Every returned parcel row counts toward N, including duplicates. With N = 5 and a limit of 2, three full pages request 2, 2 and 1 rows.
- The result adds `pages` and `complete` to the merged response. Numeric parcel IDs such as `42`, `"42"` and `"0042"` count as the same ID, and the first representation survives. The CLI merges sibling lists and FeatureCollections, retains keys first seen on later pages (including metadata and nulls), and emits a paging note for incompatible collection shapes. For both lists and FeatureCollections, it removes siblings associated only with parcels trimmed beyond N when their UUIDs identify them.
- Check `complete` even on exit 0. A valid short page, including an empty features array, ends the search. Reaching N unique parcels also completes an ordered search within its limits. If repeated rows consume the budget first, paging stops with `paging stopped: record budget reached` and `"complete": false`.
- If `parcels` or `features` is missing or null on the first page, the CLI returns an empty parcel collection with `"complete": true` and keeps any sibling datasets. On a later page, the same response stops the search with `paging stopped: page has no parcels`. The CLI keeps the previous data and counts that request. A provider overrun stops with `paging stopped: page exceeded requested limit`. Both stop conditions return `"complete": false`.
- Cursor IDs must be non-negative integers or matching ASCII digit strings; advancing the next `offset_id` cursor requires the ID to be at most signed 64-bit `9,223,372,036,854,775,807` (`2^63 - 1`). The order check skips nonnumeric IDs. A repeated or decreasing numeric ID, an unusable or oversized next cursor, or a page containing only repeats also stops paging as incomplete. If a later request fails or returns a malformed value such as a non-object entry in `parcels.features`, the CLI prints the partial result and exits 1.

**Maps and exports.** `regrid map RESPONSE OUTPUT [--feature N] [--all-candidates] [--retrieved-at ISO] [--neighbours FILE] [--replace]` renders offline. The output must differ from both input files. `regrid address-map ADDRESS OUTPUT [--path SCOPE] [--save-response FILE] [--retrieved-at ISO] [--neighbours] [--replace]` makes one address request and saves the response next to the page by default. With `--neighbours`, a mappable subject with usable coordinates permits one extra request for up to 25 parcels within 100 m.

The neighbour layer excludes selected parcels by comparing `ll_uuid` when both records have a non-blank one. Distinct UUIDs keep stacked parcels separate even when their outlines coincide. If either UUID is missing, the renderer compares [full US parcel paths](https://support.regrid.com/docs/additional-endpoints) such as `/us/nj/camden/haddonfield/123`. It ignores the [feature `id`](https://support.regrid.com/docs/input-and-output-formats), conflicting `path` values, malformed place segments, and place paths that stop at a county or city. If neither UUIDs nor full paths can be compared, the map keeps the outline and warns of a possible duplicate.

Saved parcel responses for map, export and merge must have unique JSON object keys. Maps and exports use `properties.fields.path` when `properties.path` lacks a usable string. A nonempty path outside `/us/` in either location disqualifies a parcel. Area checks accept a difference of up to and including 5% of recorded square footage. Each polygon must have positive area after subtracting holes, including each member of a MultiPolygon. Extra vertices along a straight edge do not change its measured area. The page embeds only checked geometry types and coordinates and loads Leaflet and Esri imagery in the browser. `regrid export RESPONSE` preserves original GeoJSON geometry and exports Regrid IDs (`ll_uuid`) as given, writes core columns to CSV and GeoJSON properties, and adds remaining fields with `--all-fields`. `regrid merge INPUT [INPUT ...] --output OUTPUT [--replace]` merges saved multi-page parcel responses offline into one deduplicated JSON file. Existing output files require `--replace`. When hard links are unavailable, failed exclusive writes check that the path still identifies the partial file before cleanup.

**County dates.** `regrid freshness` reuses its `/verse` cache for 30 days by default (`--max-age-days N`) and only for the same `--base-url`. A stale cache or `--refresh` triggers one request. The cache accepts wrapped responses and bare GeoJSON features or collections with null optional fields. County lookups skip entries with an explicit type other than `Feature`. A response without usable US county data fails without replacing a good cache. A valid listing can be cached even if it lacks the requested county.

An explicit `--cache FILE` works on filesystems without hard links. If the CLI finds a symlink, an unrelated file, duplicate JSON keys or a change during its final cache validation, it skips replacement, warns on stderr and still reports the fetched dates. Use a dedicated cache path to avoid concurrent edits.

Every API endpoint method has a CLI command: `point`, `area`, `address`, `apn`, `owner`, `query`, `parcel`, `parcel-path`, `typeahead`, `client-token-typeahead`, `schema`, `verse`, `usage`, `report`, `tilejson`, `tile`, and `grid`. Workflow commands build on them: `address-map` and `freshness` make API requests, while `map`, `export`, `fields`, `merge`, and `validate-query` run offline with no token or client. The offline helpers live in the standard-library-only `regrid.offline` package (`map`, `fields`, `freshness`), which is also the source of the plugin's bundled scripts (including `fields.py validate-query` for standalone US parcel filter validation shared with `regrid.query_catalog`). Use `<command> --help` for arguments. `python -m regrid` is equivalent to the installed command.

Use `--country ca` where Canadian endpoints are supported. `--options` accepts an object or `@file` containing JSON for supported SDK keyword parameters. `--fields` and `--geojson` also accept JSON or `@file`. CLI JSON arguments require unique keys in each object, including nested filters. Report details accept structured `--details` or plain `--details-text`; `report` submits an external data issue. The `client-token-typeahead` command intentionally prints the newly generated temporary token in its JSON response, so handle that output as a credential.

Global `--timeout`, `--base-url`, and `--tiles-base-url` options go before the command. Override service URLs only for trusted services; authenticated requests send your token to that destination. JSON goes to stdout, errors to stderr; exit codes are 0 for success, 1 for SDK/input/output failures, and 2 for argument parsing errors. Tile downloads (`regrid tile ... --output FILE [--replace]`) check `--output` before requesting, write raw bytes to that file, and refuse to overwrite existing files unless `--replace` is given.

## Usage

Set `REGRID_TOKEN` in your environment, then:

```python
import os
from regrid import RegridClient

with RegridClient(os.environ["REGRID_TOKEN"]) as client:
    result = client.address("123 Main St, Dallas, TX", limit=1)
    for feature in result.get("parcels", {}).get("features", []):
        print(feature["properties"])
```

The constructor accepts `timeout=30`, an HTTPX `transport` for testing or custom transport behavior, `default_limit=5`, and `max_limit=1000`. Instances expose read-only `base_url`, `tiles_base_url`, and `timeout` properties alongside `request_count`.

Address searches default to one result; other supported parcel searches default to five. The client bounds requested limits by `max_limit`. A small limit controls returned records; it does **not** prove a unique or correct match. Resolve ambiguous addresses, boundary points, and stacked parcels in your application.

```python
with RegridClient(os.environ["REGRID_TOKEN"]) as client:
    nearby = client.point(lat=32.7767, lon=-96.7970, radius=10, limit=5)
    parcels = client.apn("0012340000", path="/us/tx/dallas", limit=5)
    filtered = client.query(
        {"geoid": {"eq": "48113"}},
        path="/us/tx/dallas",
        limit=5,
    )
    schema = client.schema()
```

Keep APNs as strings to preserve leading zeros and alphanumeric identifiers. Check the public schema for field names and the API documentation for supported operators.

### Opt-in bounded pagination

Single-request methods (`point()`, `area()`, `query()`) never auto-paginate. When you explicitly want cursor-bounded pagination across multiple pages, use `paged_search` or `paged_search_typed`:

```python
import os
from regrid import (
    PagingError,
    RegridClient,
    TypedRegridClient,
    paged_search,
    paged_search_typed,
    partial_paged_result,
)

with RegridClient(os.environ["REGRID_TOKEN"]) as client:
    progress: dict[str, object] = {}
    result = paged_search(
        client,
        "point",
        max_records=10,
        limit=5,
        args={"lat": 32.7767, "lon": -96.7970},
        options={"radius": 10},
        progress=progress,
    )
    print(result["pages"], result["complete"], len(result["parcels"]["features"]))

with TypedRegridClient(os.environ["REGRID_TOKEN"]) as typed_client:
    typed_result = paged_search_typed(
        typed_client,
        "query",
        max_records=10,
        limit=5,
        args={"fields": {"geoid": {"eq": "48113"}}},
    )
    print(typed_client.request_count, typed_result.parcels)
```

`paged_search` requires positive keyword-only integers `max_records` and `limit`. It applies the [CLI paging rules](#command-line) and raises `PagingError` (a `ValueError` with an optional `.code`) before transport for conflicting options, including incompatible `order` query filters. Supply `on_note` for paging and merge diagnostics.

Both pagers require a mutable mapping for `progress` separate from `args` and `options`. They clear the dictionary, then update `merged`, `features` and `pages` for recovery with `partial_paged_result(progress, on_note=...)`. `paged_search_typed` validates each original page before merging it, then validates the combined response. A schema failure raises `RegridDecodeError` immediately. Progress retains only previously accepted pages, and `request_count` includes the failed request.

## Typed responses with Pydantic v2

Use `TypedRegridClient` for typed response attributes and validation at the API boundary:

```python
import os
from regrid import TypedRegridClient
from regrid.models import CountResponse

with TypedRegridClient(os.environ["REGRID_TOKEN"]) as client:
    result = client.address("123 Main St, Dallas, TX", limit=1)
    if result.parcels is not None:
        for parcel in result.parcels.features:
            if parcel.properties is not None:
                print(parcel.properties.headline, parcel.properties.fields)

    data = result.to_dict()  # JSON-compatible dictionary; no second API request

    count = client.point(32.7767, -96.7970, return_count=True)
    if isinstance(count, CountResponse):
        print(count.count)

    # Explicit raw retrieval shares the same transport and lifetime:
    raw_usage = client.raw.usage()
```

Both clients have the same endpoint arguments, including `validate_query()` for offline query and paging checks without sending a request, and expose the same read-only `base_url`, `tiles_base_url`, `timeout`, and `request_count` properties. `TypedRegridClient` returns parcel/count, usage, metadata, schema, typeahead, report, temporary-token, TileJSON, and UTFGrid models. Import model types from `regrid.models`. The original `RegridClient` and the CLI continue returning unchanged JSON dictionaries; adopting typed responses is opt-in.

Request validation uses strict types and endpoint-specific models with forbidden extra options. Values such as `limit="5"`, `limit=True`, and `return_count="true"` are rejected. APNs remain strings. For GET and POST `point` searches, GeoJSON must contain a Point or nonempty MultiPoint, optionally wrapped in a Feature. Each position is `[longitude, latitude]` with an optional third elevation value. All components must be finite numbers, with longitude in −180…180 and latitude in −90…90. Invalid inputs fail before transport with a sanitized `ValueError` (some argument checks use `TypeError`).

Response models validate known fields strictly, accept unknown fields with `extra="allow"`, and retain arbitrary county attributes in `properties.fields`. `.to_dict()` preserves unknown fields, original aliases, and the distinction between omitted and explicitly null fields. Geometry types use a discriminated union; topology and polygon area remain server-validated. Matched addresses, enhanced ownership, buildings, zoning, typeahead properties, and county metadata have typed fields. Access their attributes directly or use `.to_dict()` for dictionaries. Direct schema maps remain lossless (including a field named `schema_`) and expose validated field definitions through `.field_definitions`; enveloped responses retain `.schema_`.

Malformed known fields in typed responses raise `RegridDecodeError`. SDK request and typed-response validation errors omit input values and do not retain the underlying Pydantic validation exception. Non-finite upstream JSON numbers are rejected before model serialization can change them.

Account tokens are held as `SecretStr` internally. Temporary-token response models mask their token in representations and ordinary `model_dump()` output. Calling `ClientTokenResponse.to_dict()` or `token.get_secret_value()` explicitly reveals that temporary token; handle the result as a credential.

## Parcel field catalog

The versioned US catalog contains **169 fields** from the supplied July 9, 2026 schema, accompanied by four offline US addon schema snapshots (`zoning`: 26 fields, `building`: 19 fields, `address`: 37 fields, `enhanced_ownership`: 60 fields; observed `2026-12-14` from `/schemas/*`). The parcel catalog records SQL datatypes, Standard/Premium tiers, category-specific documentation links, sources, standardization, preferred alternatives, verified queryability, grounded `units` (26 fields; `None` where unspecified), and human-readable `aliases` (48 fields, matched only during local `regrid fields search` / `fields.py search` lookup and never rewritten into API field names). Field definitions are versioned `2026-07-09`; field metadata was verified across all 15 Regrid category pages and the query guide on `2026-12-14` (leaving `queryable` as `None` on the three `census_*_school_district` fields due to an upstream doc discrepancy). Standardization distinguishes `yes`, `no`, `some`, and `not-applicable`. Unknown metadata is `None`, not a claim that a field is unavailable. Standard fields are also included in Premium. No coverage percentages or entitlements are inferred.

```python
from regrid.catalog import CATALOG_VERSION, PARCEL_FIELDS, load_addon_catalog
from regrid.models import ParcelProperties

properties = ParcelProperties(fields={"parcelnumb": "00123", "ll_gisacre": 2.5})
assert properties.fields["parcelnumb"] == "00123"  # existing dictionary access
fields = properties.typed_fields  # explicit validation, no API call
if fields is not None:
    print(fields.parcelnumb, fields.ll_gisacre)
print(PARCEL_FIELDS["ll_gisacre"].coverage_column)  # ll_gisacre_pct
zoning = load_addon_catalog("zoning")
print(zoning.observed_date, len(zoning.fields))
```

`ParcelFields` is also importable from `regrid.parcel_fields`. Accessing `.typed_fields` validates known US fields strictly and raises sanitized `RegridDecodeError` if they are malformed. Dates use ISO `YYYY-MM-DD`; timestamps require a time zone. Date, timestamp, and UUID strings retain their original spelling; identifiers retain leading zeros. Unknown attributes and missing/null distinctions survive `.to_dict()`. Ordinary typed responses and raw dictionaries remain usable without this additional validation. The US catalog is not a Canadian field schema.

Use `client.query(filters, validate_fields=True)` or `regrid query --validate-fields` to check the US catalog before sending a request. Offline, `regrid validate-query` and `regrid.endpoints.validate_query_offline()` check filter structure and options without a token or client. For the same catalog checks as the bundled skill's `scripts/fields.py validate-query` helper (`plugins/regrid-research/skills/property-research/scripts/fields.py`), use `regrid validate-query --validate-fields` or pass `validate_fields=True` to `validate_query_offline()` or `client.validate_query()`.

Catalog checks cover queryability, documented operators and operand shapes and types. With catalog checks enabled, `allow_unknown_fields=True` (CLI `--allow-unknown-fields`) permits fields absent from the catalog or with unknown queryability, including future additions. Explicitly nonqueryable fields still fail. Even without catalog checks, `order` filters conflict with `offset_id` paging or `--max-records`, and Python object keys that would become duplicates in JSON (such as `1` and `'1'`) are rejected. Queries accept up to four fields. Catalog flags are local and never sent to Regrid.

The catalogs are packaged with the library, so imports and validation never fetch metadata. After editing `src/regrid/data/*_fields.json`, run `make generate` (`.venv/bin/python scripts/generate_parcel_fields.py` and `.venv/bin/python scripts/generate_skill_fields.py`); `--check` verifies reproducibility and is exercised by the test suite. See [field interpretation and follow-ups](docs/parcel-schema-guidance.md) for standardized alternatives, area/value distinctions, and coverage-report guidance.

## Methods

| Method | API resource |
| --- | --- |
| `point(lat=None, lon=None, *, geojson=None, country='us', method='GET', **options)` | `/parcels/point`; GeoJSON takes precedence over coordinates |
| `area(geojson, *, country='us', method='GET', **options)` | `/parcels/area` |
| `address(query, *, country='us', **options)` | `/parcels/address` |
| `apn(parcelnumb, *, country='us', **options)` | `/parcels/apn` |
| `owner(owner, *, country='us', **options)` | `/parcels/owner` |
| `query(fields, *, country='us', validate_fields=False, allow_unknown_fields=False, **options)` | `/parcels/query`; nested field → operator → value mapping |
| `validate_query(fields, *, country='us', paging=False, validate_fields=False, allow_unknown_fields=False, **options)` | Validates a query exactly as `query()` would, without sending a request; with `paging=True`, raises `QueryPagingError` (a `ValueError`) for filters that can't be used with `offset_id` paging, or for `offset_id`, `return_count=True`, or `return_parcels=False` options the bounded pager rejects |
| `parcel(ll_uuid, *, country='us', **options)` | `/parcels/{ll_uuid}` |
| `parcel_path(path, *, country='us', **options)` | `/parcels/path` |
| `typeahead(query, *, country='us')` | `/parcels/typeahead` |
| `client_token_typeahead(exp=None)` | `/client_token/typeahead`; expiration duration in seconds |
| `schema(name='parcel', **options)` | `/schemas/{name}`; public request without a token |
| `verse(*, country='us', **options)` | `/verse` |
| `usage(*, country='us', detailed=False, **options)` | `/usage` or `/usage/detailed` |
| `report(comment=None, *, path=None, ll_uuid=None, details=None)` | POST `/report`; creates an external data issue report. Mapping details require string keys at every level. |
| `tilejson(*, format='mvt')` | Tileserver metadata; `mvt` or `png` |
| `tile(z, x, y, *, format='mvt', retina=False)` | Tile bytes; retina applies to PNG |
| `grid(z, x, y, *, metadata=None)` | UTFGrid JSON from the raster TileJSON-advertised endpoint |

Use `country="ca"` on applicable parcel searches, metadata, and usage methods to select Canadian endpoints. Owner search and typeahead are US-only; detailed usage uses the global US-base route. Endpoint availability and options differ by country. Point and area support `method="POST"` for larger GeoJSON payloads; POST point requires GeoJSON. Additional keyword options become API request parameters; unsupported options raise `ValueError`.

The public schemas include `parcel`, `building`, `address`, `enhanced_ownership`, `zoning`, and `ca`. Parcel results usually appear in `result["parcels"]["features"]`; matched datasets can be separate top-level collections.

UTFGrid discovery makes one metadata request and one grid request. Pass previously retrieved raster TileJSON as `metadata` to reuse it. Grid URLs must remain on the configured HTTPS tileserver origin; metadata tokens are replaced with the client token.

## Cost and credentials

The SDK client's single-request methods perform no automatic retries or pagination; explicit bounded pagination is available opt-in via `paged_search` / `paged_search_typed` (`regrid.paging`) and CLI `--max-records`, which page only up to a precomputed request cap. Parcel retrieval can incur charges per returned record. Applications should enforce call and record budgets, use geographic restrictions for broad searches, and handle cursors explicitly where supported. Usage responses describe consumption, not a documented remaining account balance.

Premium dataset defaults depend on API behavior and account access. Set supported flags such as `return_zoning`, `return_matched_buildings`, `return_matched_addresses`, and `return_enhanced_ownership` explicitly when controlling returned datasets. The SDK sends `return_parcels=True` by default on endpoints supporting that option because the supplied specification has conflicting defaults; pass `return_parcels=False` explicitly when needed. These controls do not guarantee billing outcomes. Count-request billing and retrieval behavior require verification before relying on them as cost controls.

Parcel API v2 requests send credentials in the `x-regrid-token` HTTP header rather than query parameters; Tileserver v1 requests (`tilejson`, `tile`, `grid`) continue using the `token` query parameter. Keep tokens server-side and do not enable unredacted HTTPX info/debug logging (which can still expose Tileserver query URLs or request headers). Regrid recommends separate Parcel API and Tileserver tokens; use a separate client instance with the appropriate token. Typeahead client tokens are intended for temporary, restricted browser access.

## Reference status

All 33 normalized operations and their parameters from the supplied US/Canada OpenAPI specification are implemented, along with TileJSON, raster/vector/retina tiles, and UTFGrid discovery. This is coverage of the supplied contract, not a claim to implement every subsequent addition to Regrid’s live API. Account entitlements, prices, billing semantics, write endpoints, and Enterprise typeahead have not been verified; see Verification status below for the bounded live read-only checks performed. The source specification contains inconsistencies around defaults, geometry descriptions, examples, types, and nullability; raw responses remain available when upstream behavior differs from the opt-in response models.

See [REFERENCE.md](REFERENCE.md) for the supplied condensed reference, [Regrid API documentation](https://support.regrid.com/api), and the [documentation index](https://support.regrid.com/llms.txt) for upstream guidance.

## Errors and validation

Catch `RegridError` for SDK failures, `RegridHTTPError` for non-success HTTP status codes, `AuthenticationError` for missing credentials or HTTP 401/403, and `RegridDecodeError` for invalid JSON, duplicate response keys or failed typed-response validation. HTTP errors expose `status_code`; exception messages omit upstream bodies and request URLs. Transport failures are not retried. Redirects are not followed.

Invalid local arguments raise `ValueError` or `TypeError`. The client checks limits, coordinate ranges, supported options, and tile indices. Geometry topology, polygon area, and account permissions remain server-validated. Field/operator checks are available locally through opt-in US catalog validation; the server remains authoritative for current query support. Response dictionaries preserve unexpected and county-specific fields.

## Verification status

CI runs on pull requests and pushes to `main` using Ubuntu with Python 3.12, including the offline `browser-qa` job. A manual run (`workflow_dispatch`) also tests Python 3.11, 3.13 and 3.14 on Ubuntu and Python 3.12 on Windows.

For Regrid Research 0.9.14 and SDK 0.10.0:
- **Tests:** `make check` passed **2785 tests** with **99.43%** combined SDK/CLI line/branch coverage (`>= 95.00%` per module across all 22 `src/regrid` modules, `mypy --strict` on 36 files, expanded Ruff lint on 163 files), `make e2e` passed **64**, `make browser-qa` passed **5/5** offline (SRI-verified vendored Leaflet `1.9.4`) and **5/5** with `--live-cdn` (live `unpkg.com` and Esri World_Imagery), `claude plugin validate --strict` passed with **0 warnings**, and the 27 eval fixtures/rubrics validated (normal and `python -O`).
- **Packaging:** `uv build` and `scripts/verify_dist.py --smoke-install` verify a 34-file allowlisted sdist (`[tool.hatch.build.targets.sdist]` `only-include`, including all 5 bundled US field catalog JSON files), a 33-file wheel, and an isolated wheel CLI smoke install with 0 leaked local files; all 3 plugin archives rebuild deterministically.
- **Live (zero-token & authorized, `2026-12-26`, SDK `0.10.0`):** zero-token `make schema-check` (0 parcel charges) passed all 5 public US `/schemas/*` endpoints with `0` missing, `0` extra, and `0` type differences (`parcel` 169, `zoning` 26, `building` 19, `address` 37, `enhanced_ownership` 60). Authorized `make doctor` and `make live` passed end-to-end using `x-regrid-token` header authentication (`169` schema definitions, `0` type differences, geometry present, observed record delta `1`). Earlier `2026-12-15` 4-request read-only Tileserver probe (0 parcel charges, SDK `0.8.0`) re-confirmed `tilejson` (`mvt`) HTTP 200 (`1` template) while `tile` (`.mvt`, zoom 16) and `grid` (UTFGrid, zoom 16) returned `HTTP 403` on `tiles.regrid.com` (unchanged since the `2026-12-13` `make live-full` run on SDK `0.6.1`, which passed 22/24 active checks across `26` requests; prior `2026-11-29` `0.6.0` run passed all 24 active checks including `tile`/`grid` and live `paged_search_typed`).
- **Prior offline model evaluations (authorized, 2026-11-24, `live_calls: 0`, on `0.9.7`/`0.9.8`):** real Claude CLI (`2.1.331`) evaluations and targeted post-fix retests across Haiku, Sonnet, and Opus are recorded with unedited transcripts and independent rubric grades in [model-eval-0.9.7-report.json](plugins/regrid-research/evals/results/model-eval-0.9.7-report.json) and [model-eval-0.9.7-retest-report.json](plugins/regrid-research/evals/results/model-eval-0.9.7-retest-report.json). Post-fix retests passed `17/17` triggers (Haiku & Sonnet), `8/8` feature cases (`36/36` criteria, Sonnet), Opus `structured-handoff` discovery (`PASS`, `$0.2726`), and Sonnet/Opus `checkpoint-correction` discovery (`PASS`; Haiku still skips `SKILL.md` when `support/workflow.py` is staged).
- **Map render & prior Claude Code host check (`2026-12-26` browser QA on `0.9.14`; `2026-12-13` Claude Code on `0.9.10`):** automated headless Chromium/Chrome QA (`make browser-qa`, offline + `--live-cdn`) verified Leaflet init, subject + neighbours outlines, `--all-candidates`, null-geometry markers, area-mismatch banners, adversarial XSS neutralization, SRI enforcement, and 0 console/pageerror logs on `2026-12-26`. Earlier Claude Code (`2.1.346`, `--plugin-dir ./plugins/regrid-research`) check on `0.9.10` verified native HTTP MCP `GET /usage` (1 request, 0 parcels) and `/regrid-research:address-map` end-to-end (1 lookup, 18 Esri tiles, 2 `unpkg.com` assets, 1 parcel outline, 7 info-panel fields, 0 console/page/network errors, 0 token leaks). HTML template and Leaflet rendering are unchanged since `0.9.10`; see `plugins/regrid-research/evals/results/map-hosts-0.9.10.json` and `map-hosts-0.9.14.json`.
- **Not run for `0.10.0` / `0.9.14`:** fresh `make live-full` against `0.10.0` (`tile`/`grid` returned `HTTP 403` on `2026-12-13` and `2026-12-15`), fresh `0.9.14` Claude Code / Claude apps / Cowork host UI/map checks, fresh offline model evaluations against `0.9.14`, Enterprise typeahead, and Cowork acceptance.

For earlier release verification history and retained reports (`composability-0.5.0-report.json`, `authoring-0.4.0-report.json`, `final-report.json`, `forward-report.json`), see [changelog.md](changelog.md) and [plugins/regrid-research/evals/README.md](plugins/regrid-research/evals/README.md#historical-verification).

## Live smoke test

Set `REGRID_TOKEN` locally, then run `make live`. The default test address is `24 pennbrook dr haddonfield nj 08033`; optionally set `REGRID_LIVE_ADDRESS` to override it. An unset or blank override uses the default. `make live`, `make live-full`, and `make doctor` load your ignored `.env` through uv; exported environment values take precedence. For authenticated CLI calls use `uv run --env-file .env --no-sync regrid usage`; for SDK scripts use `uv run --env-file .env --no-sync python your_script.py`. Doctor checks configuration presence only, not token validity with Regrid. Loader errors are suppressed to avoid exposing credentials; failures return a generic diagnostic. Never paste tokens into reports or commit populated environment files.

Check local configuration, then run the explicitly authenticated smoke test:

```sh
make doctor
make live
# Optional: use another known complete US address
REGRID_LIVE_ADDRESS="your complete US property address" make live
```

The runner fetches the public parcel schema, records usage, looks up one address with `limit=1` and premium datasets disabled, validates the same response using Pydantic and opt-in parcel fields, then checks usage again. It makes at most four requests with no retries, pagination, or expanded searches. A parcel lookup may incur a charge. A single result is not proof of an exact address match, and usage can lag or include concurrent clients. Schema type drift is reported as a count. After the lookup it prints whether the parcel's geometry is present, null (no boundary on file) or absent (the satellite map would fail), without printing coordinates.

Both `make live` and `make live-full` report a record delta only when both usage responses include result counts and the same billing-cycle start and end dates. If either summary lacks a count or date, or the cycle changes, the runner reports `comparable record counters unavailable` and can still succeed.

Output contains only status and aggregate counts, not credentials, addresses, owners, response bodies, or exception details. HTTP logging is disabled in the runner process. The underlying `regrid.live` module exits 2 for a missing or placeholder token before any network request, 1 for request/validation failures, and 0 on success. The Makefile recipe wraps any nonzero module or environment-loader result in a generic failure; do not rely on the module's exit code propagating through `make live`. If lookup or validation fails, final usage is still attempted. Tiles and premium datasets are not tested. This target runs separately from ordinary checks and local HTTPS E2E tests. `make live-full` (`regrid.live_full`) exercises every read-only endpoint, including POST search, paging, tiles and a deliberately invalid token, in about 26 requests with a hard cap of 30; it can incur a few parcel and tile charges, every search returns one or two records without premium datasets, and Enterprise typeahead runs only with `REGRID_LIVE_ENTERPRISE=1`. Its output has the same privacy rules as `make live` and adds PASS/FAIL/SKIP/NOTE lines with counts and status codes only, never addresses, coordinates, identifiers, owners or response bodies.

## Claude plugin

The [Regrid Research guide](plugins/regrid-research/README.md) covers separate
Cowork and Claude Code packages built from one canonical research skill:

- `dist/regrid-research-cowork-0.9.14.zip`: remote connector declaration and skills.
- `dist/regrid-research-claude-code-0.9.14.zip`: native HTTP MCP connection and skills.
- `dist/regrid-property-research-skill-0.9.14.zip`: standalone skill with references.

Build with `.venv/bin/python scripts/build_claude_plugins.py`. For Cowork,
configure `x-regrid-token` privately in the custom web connector's Request headers
settings. This is a limited beta and custom header names require approval.
Desktop Developer JSON and the local `.env` do not configure Cowork.

The skill verifies address/unit matches, honors finite-list budgets, distinguishes
missing facts from failed matches, and reuses retrieved responses. Its
[live tool reference](plugins/regrid-research/skills/property-research/references/mcp-tools.md)
records observed MCP schemas and a successful authenticated usage-only call.
[Offline evaluations](plugins/regrid-research/evals/README.md) test research decisions
using synthetic saved responses. Neither proves Cowork import or account-specific
header availability; those remain unverified. No credentials enter the packages.

Regrid Research 0.6.0 to 0.9.14 add:
- **Maps:** an interactive satellite parcel map (`scripts/map.py`, also `regrid map`) and the `/regrid-research:address-map` command for the address → data → map flow. Neighbouring outlines are opt-in.
- **Owner portfolios:** `/regrid-research:owner-portfolio` command (scoped `/parcels/query` `fields[owner][ilike]` count → budget approval → bounded paging → offline `map.py merge` & CSV export) and `.claude-plugin/icon.png` in plugin archives.
- **Export & merge:** CSV and GeoJSON (`map.py export`, also `regrid export`) plus offline multi-page response merging (`map.py merge`, also `regrid merge`).
- **Field catalogs & query validation:** `scripts/fields.py --schema ...` (with grounded `units` and local search `aliases`), backed by `references/fields.json` and addon catalogs `references/{zoning,building,address,enhanced_ownership}_fields.json`, plus stdlib offline US `/parcels/query` filter validation via `scripts/fields.py validate-query` shared with `regrid.query_catalog`.
- **County freshness:** pull dates via the CLI (`regrid freshness`).
- **Guidance:** premium datasets, address suggestions, refresh by Regrid path, count before pulling, and paging.
- **CLI path:** `references/cli.md` lets Claude Code run lookups through the `regrid` CLI under the same request budget.

Regrid Research 0.5.0 includes versioned handoffs, separate lookup/match statuses,
shared budgets, evidence reuse, and explicitly requested checkpoints. It adds
metadata-first discovery/baseline evaluations, direct resource links, qualified
MCP tool names, and actionable validation. See the
[composition guide](plugins/regrid-research/skills/property-research/references/composition.md)
and [checkpoint commands](plugins/regrid-research/skills/property-research/references/batch.md#optional-offline-helper).
The helper needs Python 3.11+ and no third-party packages.

Offline real-model evaluations for `0.9.7` (trigger routing, blinded research/composition/feature packets, and the 24-trial Haiku/Sonnet/Opus discovery suite, `live_calls: 0`) are recorded with unedited transcripts and independent rubric grades in [model-eval-0.9.7-report.json](plugins/regrid-research/evals/results/model-eval-0.9.7-report.json), with targeted post-fix retests in [model-eval-0.9.7-retest-report.json](plugins/regrid-research/evals/results/model-eval-0.9.7-retest-report.json). To run the 24-trial discovery suite locally with an authenticated Claude CLI:

```sh
python3 plugins/regrid-research/evals/run_discovery_claude.py --output /tmp/regrid-discovery-results
```

Use a new output directory for each run. The runner attempts 24 trials across
Haiku, Sonnet, and Opus, with a default USD 0.50 CLI budget per trial (plus
optional `--model` and `--case` filters for targeted retests). It never loads
`.env` or enables Regrid tools. Completed trials still require independent
[rubric grading](plugins/regrid-research/evals/README.md#reproducible-claude-cli-runner);
they do not establish Cowork acceptance.

## License and project status

This community-maintained project is not an official Regrid SDK and is not
affiliated with or endorsed by Regrid. Project code is available under the
[MIT license](LICENSE). Regrid trademarks, service access, and parcel data remain
subject to their respective owners' terms; this license does not grant API or
data access. See [CONTRIBUTING.md](CONTRIBUTING.md) to participate.
