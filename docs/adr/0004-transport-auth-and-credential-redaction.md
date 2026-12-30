# 0004: Header Auth for Parcel API v2, Query Auth for Tileserver v1, and Credential Redaction

- **Status:** Accepted
- **Date:** 2026-12-13 (`15bb652`, PR #45; Proposal 019 Option A)

## Context

Sending API tokens in URL query strings (`?token=...`) exposes credentials in HTTP server logs, proxy/access logs, and debug traces. A zero-parcel-charge live probe on `2026-12-13` confirmed that Regrid Parcel API v2 (`GET /api/v2/usage`, `GET /api/v2/parcels/point?return_count=true`) accepts `x-regrid-token` header authentication without `?token=`, whereas an unauthenticated control showed `GET https://tiles.regrid.com/api/v1/parcels?format=mvt` returns HTTP 200 without credentials (so TileJSON alone does not prove Tileserver v1 header auth).

## Decision

Split transport authentication explicitly by API surface and enforce strict credential hygiene:

- **Parcel API v2 (`RegridClient._request`)**: Send credentials exclusively in the `x-regrid-token` HTTP header (`auth_in="header"`, the default in `_send()`).
- **Tileserver v1 (`tilejson`, `tile`, `grids.fetch_grid`)**: Explicitly pass `auth_in="query"` to retain the `token` query parameter, avoiding fragile hostname matching (especially on localhost E2E servers or custom proxies).
- **Public schemas (`/schemas/*`)**: Omit both headers and query tokens (`public=True`).
- **Validation & redaction**: Store tokens as Pydantic `SecretStr` (`repr=False`); require printable ASCII without whitespace (`33 <= ord(c) <= 126`) in `ClientSettings` so control characters or CR/LF cannot enter HTTP headers; never auto-load `.env` in the SDK or CLI (`uv run --env-file .env --no-sync` or explicit env vars only); raise transport, decode, and validation errors outside `except` blocks so `__context__` never retains token-bearing URLs, headers, raw bodies, or rejected inputs.

## Consequences

- **Positive:** Eliminates credentials from Parcel API v2 URLs and server/proxy query logs while keeping Tileserver v1 compatible and preventing header injection.
- **Negative:** Direct SDK callers passing tokens with surrounding whitespace (`RegridClient(" tok ")`) now receive a validation error (CLI and live runners still `.strip()` `REGRID_TOKEN`); HTTPX debug logs can still contain headers or Tileserver query strings, so applications must redact debug logs.

## References

- [docs/proposals/019-header-auth-parcel-api-v2.md](../proposals/019-header-auth-parcel-api-v2.md)
- [SECURITY.md](../../SECURITY.md)
- [docs/architecture.md](../architecture.md#credentials-and-errors)
- `src/regrid/client.py`, `src/regrid/config.py`, `src/regrid/grids.py`
