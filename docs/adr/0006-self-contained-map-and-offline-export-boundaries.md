# 0006: Self-Contained Satellite Map Rendering and Offline GIS Export Security Boundaries

- **Status:** Accepted
- **Date:** 2026-11-19 (map renderer `1ee1f48`, `2026-11-18`; GIS export `1214592`, `2026-11-19`; hardening through `6c75f89`, `2026-12-30`)

## Context

Users reviewing parcels need visual boundary confirmation against satellite imagery and portable spreadsheet/GIS outputs from already-fetched responses without spending extra API requests or exposing account tokens in generated files. Untrusted upstream parcel fields can contain HTML/script payloads, spreadsheet formula prefixes, non-US paths, or invalid/self-canceling polygon holes.

## Decision

Render maps and export GIS files strictly offline from saved responses with explicit security and validation invariants:

- **No token in rendered HTML:** Generated map pages load only SRI-pinned Leaflet (`unpkg.com`) and Esri World Imagery (`server.arcgisonline.com`) in the viewer's browser. Regrid tile overlays are deliberately excluded because embedding Regrid tile URLs would expose account tokens in the page.
- **XSS and geometry safety:** Parcel and neighbour records are embedded in `<script type="application/json">` with `<`, `>`, and `&` Unicode-escaped (`_json_for_script`) and rendered via DOM `textContent`. HTML embeds only checked `type` and `coordinates` (dropping extraneous geometry keys), applying coherent `+360` antimeridian longitude shifting for HTML/Leaflet display while preserving original coordinates in measurement and GeoJSON export.
- **Neighbour identity & input validation:** `load_neighbours()` validates `subject_ids` and US scope on both subjects and neighbours (`_check_us_paths` before matching), compares non-blank `ll_uuid` first (preserving stacked parcels with distinct UUIDs) and otherwise consistent full 5-segment US parcel paths (`/us/<st>/<county>/<city>/<digits>`), and keeps unidentifiable outlines visible with a possible-duplicate warning rather than matching unstable feature `id`s or place-only paths.
- **US scope and positive net area:** Both `properties.path` and `properties.fields.path` must respect `/us/` scope when non-empty. Every retained polygon must have positive net area (dropping degenerate `< 0.01 m²` rings with warnings, rejecting a degenerate `< 0.01 m²` outer ring containing real `>= 0.01 m²` interior holes with `MapError("Polygon has nonpositive net area")`, removing exact straight-edge subdivisions for measurement, and running an exact planar check when multiple holes share a polygon). Both `area_check()` and `geometry_area_sqft()` share `_prune_geometry_with_area()` with `render()`.
- **Offline CSV/GeoJSON export (reversed initial non-goal):** By owner decision in `0.8.0` / `0.3.0`, `regrid export` and `map.py export` write CSV and GeoJSON from saved responses. CSV neutralizes cells starting with `=`, `+`, `-`, `@`, `\t`, `\r`, `\n`, or leading whitespace followed by those prefixes (leaving plain numbers like `-75.1` unprefixed). GeoJSON retains original geometry verbatim.
- **File safety:** Across `render`, `export`, and offline multi-page response merging (`regrid merge` / `map.py merge`), pre-check output paths before any API call or parse, refuse overwriting any input file or existing output without `--replace` (using NFC/case-folded `same_file_key`), and write atomically without following symlinks (`os.link` / `os.replace` / exclusive create).

## Consequences

- **Positive:** Safe to open generated HTML and CSV files from untrusted county attributes; zero token exposure in shared deliverables; deterministic offline outputs.
- **Negative:** Viewing rendered maps requires browser access to `unpkg.com` and `server.arcgisonline.com` (verified per host in `map-hosts-<version>.json`); Regrid parcel tile overlays are not shown on maps.

## References

- [docs/architecture.md](../architecture.md#validation-and-compatibility)
- [docs/todos.md](../todos.md#not-doing-left-out-on-purpose)
- `src/regrid/offline/map.py`, `plugins/regrid-research/skills/property-research/references/map.md`
