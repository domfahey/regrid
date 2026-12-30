# 0002: Synchronous Raw Dictionary Client with Opt-In Typed Facade

- **Status:** Accepted
- **Date:** 2026-10-27 (`843586a`, `297ea55`, `05fd61f`; refined through SDK `0.10.0`)

## Context

Regrid parcel responses vary by county, include optional addon datasets, and distinguish between omitted keys and explicit JSON `null` values. At the same time, callers benefit from strict pre-flight request validation (catching bad coordinates, limits, or unsupported options before billing an API request) and optional typed response access with IDE autocomplete.

## Decision

Split the client into two explicit layers on top of synchronous HTTPX and Pydantic v2:

- **`RegridClient` (`src/regrid/client.py`, `endpoints.py`)**: Always returns decoded raw `dict` responses (or raw `bytes` for tiles) without dropping unknown upstream or county-specific keys. The CLI (`src/regrid/cli.py`) calls `RegridClient` exclusively so model evolutions never alter CLI JSON output.
- **Strict request models (`src/regrid/requests.py`, `config.py`)**: Validate every endpoint's exact parameter allowlist, types (no string/bool coercion), coordinate ranges, finite numbers, and GeoJSON envelopes before dispatch, kept strictly separate from response models.
- **Opt-in `TypedRegridClient` (`src/regrid/typed.py`, `models.py`, `parcel_fields.py`)**: Owns a `RegridClient` exposed as `.raw` (sharing one HTTPX transport and read-only config/count properties). Response models use `extra="allow"` and serialize with `exclude_unset=True` (`to_dict()`) to preserve unknown fields and omitted-vs-null distinctions. Generated `ParcelFields` (`scripts/generate_parcel_fields.py`) validates lazily on explicit `properties.typed_fields` access.

## Consequences

- **Positive:** Zero breakage when Regrid adds new fields or county attributes; CLI JSON compatibility stays stable; callers opt into typed models only where desired.
- **Negative:** Synchronous transport only (no `AsyncClient`); maintaining both raw and typed facades requires keeping method signatures and read-only properties aligned (enforced by tests).

## References

- [docs/architecture.md](../architecture.md)
- [docs/model-coverage.md](../model-coverage.md)
- `src/regrid/client.py`, `src/regrid/typed.py`, `src/regrid/requests.py`, `src/regrid/models.py`
