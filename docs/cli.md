# CLI and SDK Usage Guide

Detailed reference for the `regrid` CLI, bounded cursor pagination, offline map/export/merge/freshness workflows, `TypedRegridClient`, and the packaged US parcel field catalog. For quick setup and overview, see [README.md](../README.md).

Related references:

- [API contract coverage](api-coverage.md) and [API reference](reference.md)
- [Response models](model-coverage.md) and [parcel schema guidance](parcel-schema-guidance.md)
- [UTFGrid retrieval](utfgrid.md) and [architecture](architecture.md)
- [Plugin CLI guide](../plugins/regrid-research/skills/property-research/references/cli.md)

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

### Commands, flags, and exit codes

Every API endpoint method has a CLI command: `point`, `area`, `address`, `apn`, `owner`, `query`, `parcel`, `parcel-path`, `typeahead`, `client-token-typeahead`, `schema`, `verse`, `usage`, `report`, `tilejson`, `tile`, and `grid`. Workflow commands build on them: `address-map` and `freshness` make API requests, while `map`, `export`, `fields`, `merge`, and `validate-query` run offline with no token or client. The offline helpers live in the standard-library-only `regrid.offline` package (`map`, `fields`, `freshness`), which is also the source of the plugin's bundled scripts (including `fields.py validate-query` for standalone US parcel filter validation shared with `regrid.query_catalog`). Use `<command> --help` for arguments. `python -m regrid` is equivalent to the installed command.

- **Request counting:** Every API command prints `regrid: requests made: N` on stderr. It is the last line except for `address-map` and `freshness`, which can print final notes or errors afterward. SDK callers can read `RegridClient.request_count`.
- **Streams and exit codes:** JSON goes to stdout, errors to stderr; exit codes are `0` for success, `1` for SDK/input/output failures, and `2` for argument parsing errors.
- **Global flags:** `--timeout`, `--base-url`, and `--tiles-base-url` go before the command. Override service URLs only for trusted services; authenticated requests send your token to that destination.
- **Country selection:** Use `--country ca` where Canadian endpoints are supported.
- **JSON inputs (`--options`, `--fields`, `--geojson`):** `--options` accepts an object or `@file` containing JSON for supported SDK keyword parameters. `--fields` and `--geojson` also accept JSON or `@file`. CLI JSON arguments require unique keys in each object, including nested filters.
- **Data issue reports (`report`):** Report details accept structured `--details` or plain `--details-text`; `report` submits an external data issue.
- **Temporary typeahead tokens (`client-token-typeahead`):** `client-token-typeahead` intentionally prints the newly generated temporary token in its JSON response, so handle that output as a credential.
- **Tile downloads (`tile`):** `regrid tile ... --output FILE [--replace]` checks `--output` before requesting, writes raw bytes to that file, and refuses to overwrite existing files unless `--replace` is given.

## Bounded searches (`--max-records` and `regrid.paging`)

Use `--max-records N` on `point` (GET), `area` or `query` with a positive integer `limit` in `--options`. The CLI manages the exclusive `offset_id` cursor, starting at 0 for ascending ID order. Without an initial cursor, `point` and `area` can return the first page in spatial order. The CLI rejects a supplied cursor, `return_count=true` or `return_parcels=false` when paging.

- The cap is `ceil(N / limit)` requests. Every returned parcel row counts toward `N`, including duplicates. With `N = 5` and a limit of `2`, three full pages request `2`, `2` and `1` rows.
- The result adds `pages` and `complete` to the merged response. Numeric parcel IDs such as `42`, `"42"` and `"0042"` count as the same ID, and the first representation survives. The CLI merges sibling lists and FeatureCollections, retains keys first seen on later pages (including metadata and nulls), and emits a paging note for incompatible collection shapes. For both lists and FeatureCollections, it removes siblings associated only with parcels trimmed beyond `N` when their UUIDs identify them.
- Check `complete` even on exit `0`. A valid short page, including an empty features array, ends the search. Reaching `N` unique parcels also completes an ordered search within its limits. If repeated rows consume the budget first, paging stops with `paging stopped: record budget reached` and `"complete": false`.
- If `parcels` or `features` is missing or null on the first page, the CLI returns an empty parcel collection with `"complete": true` and keeps any sibling datasets. On a later page, the same response stops the search with `paging stopped: page has no parcels`. The CLI keeps the previous data and counts that request. A provider overrun stops with `paging stopped: page exceeded requested limit`. Both stop conditions return `"complete": false`.
- Cursor IDs must be non-negative integers or matching ASCII digit strings; advancing the next `offset_id` cursor requires the ID to be at most signed 64-bit `9,223,372,036,854,775,807` (`2^63 - 1`). The order check skips nonnumeric IDs. A repeated or decreasing numeric ID, an unusable or oversized next cursor, or a page containing only repeats also stops paging as incomplete. If a later request fails or returns a malformed value such as a non-object entry in `parcels.features`, the CLI prints the partial result and exits `1`.

### Opt-in bounded pagination in Python

Single-request methods (`point()`, `area()`, `query()`) never auto-paginate. When you explicitly want cursor-bounded pagination across multiple pages, use `paged_search` or `paged_search_typed` from `regrid` (`regrid.paging`):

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

`paged_search` requires positive keyword-only integers `max_records` and `limit`. It applies the CLI paging rules above and raises `PagingError` (a `ValueError` with an optional `.code`) before transport for conflicting options, including incompatible `order` query filters. Supply `on_note` for paging and merge diagnostics.

Both pagers require a mutable mapping for `progress` separate from `args` and `options`. They clear the dictionary, then update `merged`, `features` and `pages` for recovery with `partial_paged_result(progress, on_note=...)`. `paged_search_typed` validates each original page before merging it, then validates the combined response. A schema failure raises `RegridDecodeError` immediately. Progress retains only previously accepted pages, and `request_count` includes the failed request.

## Offline maps, exports, and merges

`regrid map RESPONSE OUTPUT [--feature N] [--all-candidates] [--retrieved-at ISO] [--neighbours FILE] [--replace]` renders offline. The output must differ from both input files. `regrid address-map ADDRESS OUTPUT [--path SCOPE] [--save-response FILE] [--retrieved-at ISO] [--neighbours] [--replace]` makes one address request and saves the response next to the page by default. With `--neighbours`, a mappable subject with usable coordinates permits one extra request for up to 25 parcels within 100 m.

The neighbour layer excludes selected parcels by comparing `ll_uuid` when both records have a non-blank one. Distinct UUIDs keep stacked parcels separate even when their outlines coincide. If either UUID is missing, the renderer compares [full US parcel paths](https://support.regrid.com/docs/additional-endpoints) such as `/us/nj/camden/haddonfield/123`. It ignores the [feature `id`](https://support.regrid.com/docs/input-and-output-formats), conflicting `path` values, malformed place segments, and place paths that stop at a county or city. If neither UUIDs nor full paths can be compared, the map keeps the outline and warns of a possible duplicate.

Saved parcel responses for `map`, `export`, and `merge` must have unique JSON object keys. Maps and exports use `properties.fields.path` when `properties.path` lacks a usable string. A nonempty path outside `/us/` in either location disqualifies a parcel. Area checks accept a difference of up to and including 5% of recorded square footage. Each polygon must have positive area after subtracting holes, including each member of a MultiPolygon. Extra vertices along a straight edge do not change its measured area. The page embeds only checked geometry types and coordinates and loads Leaflet and Esri imagery in the browser.

`regrid export RESPONSE` preserves original GeoJSON geometry and exports Regrid IDs (`ll_uuid`) as given, writes core columns to CSV and GeoJSON properties, and adds remaining fields with `--all-fields`.

`regrid merge INPUT [INPUT ...] --output OUTPUT [--replace]` merges saved multi-page parcel responses offline into one deduplicated JSON file. Existing output files require `--replace`. Atomic non-symlink writes are used; when hard links are unavailable, failed exclusive writes check that the path still identifies the partial file before cleanup.

## County dates (`regrid freshness`)

`regrid freshness` reuses its `/verse` cache for 30 days by default (`--max-age-days N`) and only for the same `--base-url`. A stale cache or `--refresh` triggers one request. The cache accepts wrapped responses and bare GeoJSON features or collections with null optional fields. County lookups skip entries with an explicit type other than `Feature`. A response without usable US county data fails without replacing a good cache. A valid listing can be cached even if it lacks the requested county.

An explicit `--cache FILE` works on filesystems without hard links. If the CLI finds a symlink, an unrelated file, duplicate JSON keys or a change during its final cache validation, it skips replacement, warns on stderr and still reports the fetched dates. Use a dedicated cache path to avoid concurrent edits.

## SDK usage and client behavior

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

### Methods

See [README.md#methods](../README.md#methods) for the full `RegridClient` method and API resource table.

Use `country="ca"` on applicable parcel searches, metadata, and usage methods to select Canadian endpoints. Owner search and typeahead are US-only; detailed usage uses the global US-base route. Endpoint availability and options differ by country. Point and area support `method="POST"` for larger GeoJSON payloads; POST point requires GeoJSON. Additional keyword options become API request parameters; unsupported options raise `ValueError`.

The public schemas include `parcel`, `building`, `address`, `enhanced_ownership`, `zoning`, and `ca`. Parcel results usually appear in `result["parcels"]["features"]`; matched datasets can be separate top-level collections. See [utfgrid.md](utfgrid.md) for UTFGrid discovery details.

### Errors, cost, and credentials

Catch `RegridError` for SDK failures, `RegridHTTPError` for non-success HTTP status codes, `AuthenticationError` for missing credentials or HTTP 401/403, and `RegridDecodeError` for invalid JSON, duplicate response keys, or failed typed-response validation. HTTP errors expose `status_code`; exception messages omit upstream bodies and request URLs. Transport failures are not retried, and redirects are not followed. Invalid local arguments raise `ValueError` or `TypeError`.

Parcel retrieval can incur charges per returned record. Premium dataset defaults depend on API behavior and account access; set supported flags such as `return_zoning`, `return_matched_buildings`, `return_matched_addresses`, and `return_enhanced_ownership` explicitly when controlling returned datasets. The SDK sends `return_parcels=True` by default on endpoints supporting that option because the supplied specification has conflicting defaults; pass `return_parcels=False` explicitly when needed. Return flags do not guarantee billing outcomes, and count-request billing and retrieval behavior require verification before relying on them as cost controls. Usage responses describe consumption, not a documented remaining account balance.

Parcel API v2 requests send credentials in the `x-regrid-token` HTTP header rather than query parameters; Tileserver v1 requests (`tilejson`, `tile`, `grid`) continue using the `token` query parameter. Keep tokens server-side and do not enable unredacted HTTPX info/debug logging (which can still expose Tileserver query URLs or request headers). Regrid recommends separate Parcel API and Tileserver tokens; use a separate client instance with the appropriate token. Typeahead client tokens are intended for temporary, restricted browser access.

### Reference status

Coverage of the 33 normalized OpenAPI operations (along with TileJSON, raster/vector/retina tiles, and UTFGrid discovery) is not a claim to implement subsequent live API additions. Account entitlements, prices, billing semantics, write endpoints, and Enterprise typeahead are unverified. The source specification contains inconsistencies around defaults, geometry descriptions, examples, types, and nullability; raw responses remain available where upstream behavior diverges from spec inconsistencies and opt-in response models. See [reference.md](reference.md), [api-coverage.md](api-coverage.md), and [Regrid API documentation](https://support.regrid.com/api).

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

Both clients have the same endpoint arguments, including `validate_query()` for offline query and paging checks without sending a request, and expose the same read-only `base_url`, `tiles_base_url`, `timeout`, and `request_count` properties. `TypedRegridClient` returns parcel/count, usage, metadata, schema, typeahead, report, temporary-token, TileJSON, and UTFGrid models. Import model types from `regrid.models` (see [model-coverage.md](model-coverage.md)). The original `RegridClient` and the CLI continue returning unchanged JSON dictionaries; adopting typed responses is opt-in.

- **Request validation:** Uses strict types and endpoint-specific models with forbidden extra options. Values such as `limit="5"`, `limit=True`, and `return_count="true"` are rejected. APNs remain strings. For GET and POST `point` searches, GeoJSON must contain a `Point` or nonempty `MultiPoint`, optionally wrapped in a `Feature`. Each position is `[longitude, latitude]` with an optional third elevation value. All components must be finite numbers, with longitude in `−180…180` and latitude in `−90…90`. Invalid inputs fail before transport with a sanitized `ValueError` (some argument checks use `TypeError`).
- **Response models:** Validate known fields strictly, accept unknown fields with `extra="allow"`, and retain arbitrary county attributes in `properties.fields`. `.to_dict()` preserves unknown fields, original aliases, and the distinction between omitted and explicitly null fields. Geometry types use a discriminated union; topology and polygon area remain server-validated. Matched addresses, enhanced ownership, buildings, zoning, typeahead properties, and county metadata have typed fields. Access their attributes directly or use `.to_dict()` for dictionaries. Direct schema maps remain lossless (including a field named `schema_`) and expose validated field definitions through `.field_definitions`; enveloped responses retain `.schema_`.
- **Decode & validation errors:** Malformed known fields in typed responses raise `RegridDecodeError`. SDK request and typed-response validation errors omit input values and do not retain the underlying Pydantic validation exception. Non-finite upstream JSON numbers are rejected before model serialization can change them.
- **Credential masking:** Account tokens are held as `SecretStr` internally. Temporary-token response models mask their token in representations and ordinary `model_dump()` output. Calling `ClientTokenResponse.to_dict()` or `token.get_secret_value()` explicitly reveals that temporary token; handle the result as a credential.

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

### Query validation and catalog generation

Use `client.query(filters, validate_fields=True)` or `regrid query --validate-fields` to check the US catalog before sending a request. Offline, `regrid validate-query` and `regrid.endpoints.validate_query_offline()` check filter structure and options without a token or client. For the same catalog checks as the bundled skill's [`scripts/fields.py`](../plugins/regrid-research/skills/property-research/scripts/fields.py) `validate-query` helper, use `regrid validate-query --validate-fields` or pass `validate_fields=True` to `validate_query_offline()` or `client.validate_query()`.

Catalog checks cover queryability, documented operators, and operand shapes and types. With catalog checks enabled, `allow_unknown_fields=True` (CLI `--allow-unknown-fields`) permits fields absent from the catalog or with unknown queryability, including future additions. Explicitly nonqueryable fields still fail. Even without catalog checks, `order` filters conflict with `offset_id` paging or `--max-records`, and Python object keys that would become duplicates in JSON (such as `1` and `'1'`) are rejected. Queries accept up to four fields. Catalog flags are local and never sent to Regrid.

The catalogs are packaged with the library, so imports and validation never fetch metadata. After editing `src/regrid/data/*_fields.json`, run `make generate` (`.venv/bin/python scripts/generate_parcel_fields.py` and `.venv/bin/python scripts/generate_skill_fields.py`); `--check` verifies reproducibility and is exercised by the test suite. See [parcel-schema-guidance.md](parcel-schema-guidance.md) for standardized alternatives, area/value distinctions, and coverage-report guidance.
