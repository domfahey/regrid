# 0005: Standard-Library Offline Helpers as Canonical Source for Bundled Skill Scripts

- **Status:** Accepted
- **Date:** 2026-11-19 (`6d7b764`, `80ef207`, `623c5e8`)

## Context

Both the CLI (`regrid map`, `regrid export`, `regrid merge`, `regrid fields`, `regrid freshness`) and the Regrid Research Claude plugin/standalone skill need identical offline functionality (satellite map rendering, CSV/GeoJSON export, multi-page response merging, US field catalog lookup, and `/verse` county date extraction). Standalone skill users in Claude apps or Cowork do not have the Python SDK or third-party dependencies (`httpx`, `pydantic`) installed.

## Decision

Keep offline helpers in `src/regrid/offline/` (`map.py`, `fields.py`, `freshness.py`) as the single canonical source and mirror them verbatim into the plugin skill:

- Modules in `src/regrid/offline/` use only the Python 3.11+ standard library, never import `regrid`, make zero network requests, and never read credentials.
- `src/regrid/offline/fields.py` owns both offline field-catalog lookup (`explain`, `search`) and canonical US `/parcels/query` filter/catalog validation (`validate-query`, `validate_filter_structure()`, `validate_catalog_filters()`, `validate_query_filters()`); `src/regrid/query_catalog.py` delegates to `regrid.offline.fields.validate_catalog_filters()` using a precomputed read-only index from `PARCEL_FIELDS` so SDK, CLI, Cowork, and standalone skill installs share one rule table.
- Offline CLI commands (`regrid map`, `regrid export`, `regrid merge`, `regrid fields`) invoke `src/regrid/offline/` directly without constructing a `RegridClient` (and `regrid validate-query` validates full query filters, options, GeoJSON, and country routing offline via stateless `endpoints.validate_query_offline()` without constructing a `RegridClient`).
- `scripts/sync_skill_helpers.py` (`make sync`) copies `src/regrid/offline/*.py` byte-identically into `plugins/regrid-research/skills/property-research/scripts/`.
- `tests/test_skill_helper_sync.py` fails CI on any drift between `src/regrid/offline/` and the bundled copies, and `src/regrid/offline/` counts toward the 95% per-module coverage gate.
- `workflow.py` remains skill-only (also stdlib-only) because it serves agent checkpoint/handoff ledgers rather than SDK/CLI workflows.

## Consequences

- **Positive:** One source of truth for offline logic, zero third-party dependency requirements for skill archives, and full SDK coverage/mypy enforcement on the shared helpers.
- **Negative:** Helpers cannot use Pydantic or third-party geo/CSV libraries, and contributors must run `make sync` whenever editing `src/regrid/offline/`.

## References

- [docs/architecture.md](../architecture.md#components)
- `src/regrid/offline/`, `scripts/sync_skill_helpers.py`, `tests/test_skill_helper_sync.py`
