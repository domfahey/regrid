# Proposal 019: Evaluate `x-regrid-token` Header Auth for Parcel API v2

| Field | Value |
|---|---|
| **Proposal ID** | 019 |
| **Status** | Draft (Phase A Spike Design) |
| **Maintainer Decision Required** | Live Probe Authorization (Yes/No) + Migration Option (A vs B) |
| **Scope** | Parcel API v2 header authentication (`x-regrid-token`), endpoint split analysis, bounded live probe protocol, and migration roadmap |

---

## 1. Maintainer Authorization & Decision Table

| Decision Gate | Options / Recommendation | Maintainer Choice |
|---|---|---|
| **1. Bounded Live Probes** | Authorize 2–3 zero-charge live probes (`GET /api/v2/usage` and `GET /api/v1/parcels?format=mvt` TileJSON with `x-regrid-token`)? | **[ ] Authorize / [ ] Deny** |
| **2. Migration Strategy** | **Option A**: Direct default-on for Parcel API v2 in next minor release with Tileserver query fallback.<br>**Option B**: Opt-in `auth_mode="header"` first, default flip in `0.6.0`. | **[ ] Option A / [ ] Option B** |

---

## 2. Endpoint Split Analysis & Token-Header Safety

### A. Endpoint Classification
`RegridClient._send()` (`src/regrid/client.py:113`) currently injects `params["token"] = self._token.get_secret_value()` into every non-public request. Based on `client.py:177`, OpenAPI specifications (`plugins/regrid-research/skills/property-research/references/endpoints.json:4-14`), and service architecture, requests split into three distinct buckets:

1. **Public Endpoints (`public=True`)**:
   - Paths: `/schemas/*` (`path.startswith("/schemas/")` at `src/regrid/client.py:177`).
   - Behavior: No credentials sent (query param or header). No change needed.
2. **Parcel API v2 Endpoints (`https://app.regrid.com/api/v2/*`)**:
   - Paths: `/parcels/*`, `/client_token/*`, `/verse`, `/usage`, `/report`, etc.
   - OpenAPI Evidence: Declares `APIKeyHeader` (`name: "x-regrid-token"`, `in: "header"`) alongside `APIKeyQueryParam` (`token` in `query`). The security note explicitly states: *"Every endpoint below accepts either scheme."*
   - Target Migration: Move from query parameter to HTTP header (`headers: {"x-regrid-token": token}`), eliminating token leakage in HTTPX INFO logs and server access logs.
3. **Tileserver v1 Endpoints (`https://tiles.regrid.com/api/v1/*`)**:
   - Paths: `/api/v1/parcels` (TileJSON), `{z}/{x}/{y}.mvt`, UTFGrid templates.
   - OpenAPI Evidence: Tileserver endpoints are outside the core Parcel API v2 OpenAPI spec (`endpoints.json`). Header support (`x-regrid-token`) is **unknown** until empirically probed.
   - Target Migration: If TileJSON/tiles/grids accept `x-regrid-token`, route Tileserver requests via header auth. If not, preserve query-param fallback for `tiles.regrid.com` while using header auth for `app.regrid.com`.

### B. Token-Header Character Safety Check (`src/regrid/config.py`)
- `ClientSettings.nonempty_token` (`src/regrid/config.py:24-35`) validates that tokens are non-empty and valid UTF-8.
- HTTPX header injection requires header values to be valid ASCII / ISO-8859-1 strings without control characters (`\r`, `\n`, null bytes) that would trigger `httpx.LocalProtocolError`.
- **Finding**: While `config.py` forbids empty strings and invalid UTF-8, Phase B implementation should add explicit control-character validation (rejecting `\r`, `\n`, control characters, and non-ASCII whitespace) to guarantee safe HTTP header serialization.

---

## 3. Bounded Zero-Charge Live Probe Protocol

To verify whether production endpoints accept `x-regrid-token` headers without query strings, run the following bounded, zero-parcel-charge probe using `uv run --env-file .env --no-sync` (never inspect or print the token):

```bash
uv run --env-file .env --no-sync python -c '
import os, httpx
token = os.environ["REGRID_TOKEN"]
with httpx.Client(follow_redirects=False, timeout=30) as client:
    # Probe 1: Parcel API v2 usage (free account-usage endpoint)
    r1 = client.get("https://app.regrid.com/api/v2/usage", headers={"x-regrid-token": token})
    # Probe 2: Tileserver v1 TileJSON (free tile metadata)
    r2 = client.get("https://tiles.regrid.com/api/v1/parcels", params={"format": "mvt"}, headers={"x-regrid-token": token})
    # Probe 3: Free parcel point count query (zero parcel credits charged)
    r3 = client.get("https://app.regrid.com/api/v2/parcels/point", params={"lat": 30.2672, "lon": -97.7431, "return_count": "true"}, headers={"x-regrid-token": token})
    print({"app_v2_usage": r1.status_code, "tileserver_tilejson": r2.status_code, "parcels_point_count": r3.status_code})
'
```

*Expected Results*:
- `app_v2_usage == 200`: Confirms Parcel API v2 fully supports `x-regrid-token` header auth.
- `tileserver_tilejson == 200`: Confirms Tileserver v1 supports header auth (otherwise fallback to query param for `tiles.regrid.com`).
- `parcels_point_count == 200`: Confirms authenticated parameterized queries accept header auth.

---

## 4. Migration Options Comparison

| Dimension | Option A: Direct Default-on (with Tileserver fallback) | Option B: Opt-in `auth_mode="header"` First |
|---|---|---|
| **Security Impact** | Immediate removal of query-string tokens from Parcel API v2 requests. | Deferred security benefit until users opt in. |
| **Backward Compatibility** | Transparent to SDK users; mock transports checking `request.url.params["token"]` need updates. | Fully backwards compatible; introduces new client parameter. |
| **Complexity** | Low SDK surface area change; conditional auth based on base URL (`app` vs `tiles`). | Higher API surface complexity (`auth_mode` parameter) to be deprecated later. |
| **Recommendation** | **Recommended (Option A)**, provided live probes confirm header acceptance on both hosts. | Only recommended if downstream mock test breakage is deemed high risk. |

---

## 5. Downstream Blast Radius & Phase B Checklist

### Blast Radius
1. **Contract Tests (`tests/test_api_contract.py`)**: ~35 test assertions expecting `token=` in query strings will need updating to assert `x-regrid-token` header presence and absence of query token.
2. **Mock Transports (`tests/test_client.py`, `tests/test_grids.py`)**: Test doubles asserting request parameters must inspect `request.headers.get("x-regrid-token")`.
3. **Documentation (`README.md`, `architecture.md`, `SECURITY.md`)**: Update warnings regarding query-string token logging for Parcel API v2 requests.

### Phase B Checklist (Post-Authorization)
- [ ] Implement header injection (`x-regrid-token`) in `RegridClient._send()` for non-public requests to `app.regrid.com`.
- [ ] Retain query-param fallback for `tiles.regrid.com` if Probe 2 requires it (or migrate both if supported).
- [ ] Add strict header-safety validation in `src/regrid/config.py` for tokens.
- [ ] Update `tests/test_api_contract.py`, `tests/test_client.py`, and `tests/test_grids.py`.
- [ ] Verify test suite passes with `make check`.
