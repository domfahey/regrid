# Satellite parcel maps

Use this guide only when the user asks for a map, boundary, or parcel outline for
a US property. Scope is US parcels only. The `/regrid-research:address-map` command is
Claude Code and Cowork only; other hosts follow the steps below directly.

## When to map

- Confirmed match: render the matched parcel. Pass `--feature N` (zero-based) when
  the response has several features; omit it for a single feature.
- Ambiguous match: render the candidates with `--all-candidates`, and present them
  as candidates, not as the requested property.
- Unmatched, error, or not assessed: do not render a map.

## Steps

1. Request the boundary with the lookup itself; never spend another request on it.
   On GET point, area, and query endpoints pass `return_geometry=true` (never `false`).
   Address, APN, owner, Regrid ID, `/parcels/path`, and POST point lookups have no such flag.
2. Save the decoded `execute-request` JSON verbatim to `RESPONSE.json`. Do not
   reformat, re-indent, or trim coordinates; the helper checks the boundary against
   the recorded area.
3. Render with the bundled helper. `<skill>` is the `property-research` skill folder,
   the one that contains `SKILL.md` and `scripts/` (not the plugin root):

   ```
   python3 "<skill>/scripts/map.py" render RESPONSE.json OUTPUT.html [--retrieved-at ISO]
   ```

   Add `--feature N` or `--all-candidates` as above; passing both is an error.
   Add `--replace` only to overwrite a file the user asked to replace.
4. Read the JSON summary on stdout. If any `area_checks[].status` is `mismatch` (each
   also appears in `warnings` as "area mismatch"), say so and do not present the
   boundary as verified. On exit 1, report the one-line stderr message; do not edit
   the saved response to make it pass.
5. Present the page:
   - Claude Code: give the absolute path to `OUTPUT.html` and offer to open it in a browser.
   - Claude apps: show the HTML as an interactive page.
   - State the match status with the page path, for example "Confirmed match: one
     parcel — page at /abs/path/OUTPUT.html". For ambiguous results say
     "candidates, not confirmed" and list the candidates.

Terminal users without MCP can use the CLI equivalents: `regrid address-map ADDRESS
OUTPUT.html` (one request) or `regrid map RESPONSE.json OUTPUT.html` (offline).

## Neighbouring parcels

Follow the confirmation rule in [batch](batch.md#neighbour-requests): state the cost
if the user already asked for neighbours ("one request, up to 25 records"), otherwise offer it and
wait. Then make one `/parcels/point` request with the subject's `lat` and `lon`,
`radius=100`, `limit=25`, `return_geometry=true`, `return_parcels=true`, and premium
datasets off. Save the response verbatim to `NEIGHBOURS.json` and run:

```
python3 "<skill>/scripts/map.py" render RESPONSE.json OUTPUT.html --neighbours NEIGHBOURS.json
```

The CLI equivalent, `regrid address-map ADDRESS OUTPUT.html --neighbours`, makes the
extra request (counted in its `requests made: N`) and saves `OUTPUT.neighbours.json`.
Before that request, it checks that the subject has usable coordinates and is
mappable, including both parcel path locations and boundary validation. An invalid
subject skips the neighbour request. The saved subject response remains available.

The renderer excludes selected parcels from the neighbour layer. It compares
`ll_uuid` when both records have one. Otherwise it compares full US parcel
paths (`/us/<st>/<county>/<city>/<digits>`, e.g. `/us/nj/camden/haddonfield/123`),
skipping path matching when `properties.path` and `properties.fields.path` conflict.
Feature IDs and city or county paths
alone cannot identify a parcel. Distinct parcels can share an outline.
If the renderer warns that a neighbour may repeat a selected parcel, flag the
possible duplicate when reporting the neighbour count.

Ledger and budget: follow [batch](batch.md#neighbour-requests); never call when it says
the budget is short.

## Export

To give the user a spreadsheet or GeoJSON, export from the saved response; it makes no
extra requests:

```
python3 "<skill>/scripts/map.py" export RESPONSE.json [--csv F] [--geojson F] [--all-fields] [--replace]
```

CSV has the core columns (headline, path, ll_uuid, owner, parcelnumb, ll_last_refresh,
ll_gisacre, ll_gissqft, lat, lon); `--all-fields` appends the rest, sorted. Cells that
start with `=`, `+`, `-`, `@`, tab, CR, or LF (or leading whitespace followed by one of
those characters) get a `'` prefix, except plain numbers (`-75.1` stays as is). GeoJSON keeps geometry verbatim with the same properties as the CSV (core
columns; `--all-fields` adds the rest, sorted). Regrid IDs are exported as given. Never paste geometry into chat.
Maps and both export formats use `properties.path`, falling back to
`properties.fields.path` when the first lacks a nonempty string.

## Merge

To combine saved multi-page parcel responses before exporting or mapping, merge them
offline (no extra requests):

```
python3 "<skill>/scripts/map.py" merge PAGE1.json PAGE2.json ... --output MERGED.json [--replace]
```

Parcels are deduplicated by feature `id` (preserving first-seen order), sibling
collections and lists are merged and deduplicated, and the CLI equivalent is
`regrid merge PAGE1.json PAGE2.json ... --output MERGED.json [--replace]`. Pass
`--replace` only to overwrite an existing output file; the output must not be one of
the input files.

## Limits

- The page loads Leaflet from unpkg.com and imagery from Esri (server.arcgisonline.com).
  Those services see the map area, not record data.
- No token goes in the page, the command, or the saved response. The helper reads no
  credentials and makes no network requests.
- `"geometry": null` means no boundary is on file: the page marks the record's point
  and says so. A feature with no `geometry` field at all means boundaries were not
  returned; the helper exits 1. Report that, and re-request with geometry only if the
  user authorizes another request.
- Any nonempty path in `properties.path` or `properties.fields.path` must start
  with `/us/`, even when the other location contains a US path. This applies to
  subjects, neighbours and exports. Coordinates are checked against coarse US
  boxes that catch corruption but include border areas of Canada and Mexico.
- A polygon whose holes leave zero or negative net area is refused, including an
  invalid member of an otherwise positive-area MultiPolygon. Extra vertices on a
  straight edge do not change the measured area. Invalid neighbours are skipped
  with a warning.
- The page embeds only the checked geometry type and coordinates. Display may drop
  degenerate rings and shift longitudes across the antimeridian. GeoJSON exports
  retain the original geometry, including its additional members and coordinates.
- Keep geometry out of chat; the page is the deliverable.
