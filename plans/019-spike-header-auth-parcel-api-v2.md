# Plan 019: [Design/Spike] Evaluate `x-regrid-token` header auth for Parcel API v2 to eliminate token-in-URL log exposure

> **Executor instructions**: This is a **design/spike plan** with a strict
> **live-probe authorization gate**. Do NOT send any live HTTP request to
> Regrid or inspect `.env` unless the maintainer explicitly authorizes the
> bounded probe in the same turn. In Phase A (offline), analyze the codebase,
> OpenAPI evidence, and contract tests, and write the spike proposal + exact
> probe command. When done, update the status row for this plan in
> `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat d891122..HEAD -- src/regrid/client.py src/regrid/grids.py plugins/regrid-research/skills/property-research/references/endpoints.json tests/test_api_contract.py tests/test_client.py`
> Note: Plan `001` modifies `src/regrid/client.py` (`_send` `UnicodeError` sanitization). Re-read `src/regrid/client.py:113-145` after Plan 001 lands.

## Status

- **Priority**: P3
- **Effort**: S
- **Risk**: MED
- **Depends on**: `plans/001-sdk-surrogates-and-send-sanitization.md`
- **Category**: direction
- **Planned at**: commit `d891122`, 2026-11-29

## Why this matters

`src/regrid/client.py:128` authenticates every non-public API request by placing the API token in the URL query string (`params["token"] = self._token.get_secret_value()`). Token-in-URL auth forces defensive workarounds across the entire repo:
- `README.md:256` and `architecture.md:60,64` warn users not to enable HTTPX/urllib debug logging because query strings expose credentials.
- `src/regrid/live.py` and `src/regrid/live_full.py` suppress logging with `logging.disable` to avoid leaking token-bearing URLs.
- `src/regrid/client.py:130-136` must strip `__context__` outside `except` blocks because `httpx.Request` error messages include the full query URL.

However, the observed OpenAPI spec in `plugins/regrid-research/skills/property-research/references/endpoints.json:4-14` (2026-11-18) declares `APIKeyHeader` (`x-regrid-token` in `header`) alongside `APIKeyQueryParam` (`token` in `query`) for Parcel API v2 (`https://app.regrid.com/api/v2`), noting `"Every endpoint below accepts either scheme."` Moving Parcel API v2 requests to header auth would remove credentials from request URLs, proxy/server access logs, and HTTPX INFO log lines — **if** live Parcel API v2 endpoints (and optionally Tileserver v1) actually honor `x-regrid-token` in production.

## Current state

- Relevant files:
  - `src/regrid/client.py:113-138` — `_send()` injects `params["token"]` for all non-public requests (both `app.regrid.com/api/v2` and `tiles.regrid.com`).
  - `src/regrid/grids.py` — Tileserver TileJSON and UTFGrid requests go through `client._send` / tile endpoints.
  - `plugins/regrid-research/skills/property-research/references/endpoints.json:1-15` — declares `APIKeyHeader` (`x-regrid-token`) and `APIKeyQueryParam` (`token`).
  - `tests/test_api_contract.py` — 576 lines of contract tests asserting exact wire URLs, query parameters (including `token=...`), and headers across every endpoint.
  - `tests/test_client.py` and `tests/test_e2e_https.py` — transport, redaction, and local HTTPS tests.
  - `README.md`, `architecture.md`, `SECURITY.md` — document current query-param token behavior and logging caveats.

Excerpts from `d891122`:

```json
// plugins/regrid-research/skills/property-research/references/endpoints.json:4-14
  "security_schemes": {
    "APIKeyHeader": {
      "name": "x-regrid-token",
      "in": "header"
    },
    "APIKeyQueryParam": {
      "name": "token",
      "in": "query"
    }
  },
  "security_note": "Every endpoint below accepts either scheme. Credentials come from the outer MCP connection's header; never place a token in harRequest headers or queryString.",
```

```python
# src/regrid/client.py:113-138
    def _send(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any],
        json: Any = None,
        public: bool = False,
    ) -> httpx.Response:
        params = {key: value for key, value in params.items() if value is not None}
        if "token" in params:
            raise ValueError("Pass credentials to RegridClient, not endpoint options")
        if not public:
            if self._token is None:
                raise AuthenticationError(401)
            params["token"] = self._token.get_secret_value()
        response = None
        try:
            response = self._http.request(method, url, params=params, json=json)
        except httpx.HTTPError:
            pass
        # Raise outside the except block: __context__ would retain the token-bearing URL.
        if response is None:
            raise RegridError("Regrid transport request failed")
```

- Documented security constraints (from `AGENTS.md` and `SECURITY.md`):
  - **Never display, print, or inspect the token**; any authorized live probe MUST load `.env` only via `uv run --env-file .env --no-sync python ...` and print only HTTP status codes and header-auth pass/fail booleans (never response headers, request headers, or URLs).
  - Never send live requests without explicit maintainer authorization.
  - Preserve disabled redirects (`follow_redirects=False`), sanitized exceptions (no raw `httpx` context), and `token`-in-options rejection.
  - Note: even with header auth, keep `RegridClient._send` exception sanitization intact (header auth removes URL leaks, not exception-chain hygiene).

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Count test assertions expecting query `token` | `grep -rn 'token' tests/test_api_contract.py tests/test_client.py tests/test_e2e_https.py \| wc -l` | exact scope count for migration planning |
| Baseline offline tests | `.venv/bin/python -m pytest tests/test_api_contract.py tests/test_client.py tests/test_grids.py` | exit 0, all pass |

## Scope

**In scope for the spike (Phase A — offline design deliverable)**:
- Create `docs/proposals/019-header-auth-parcel-api-v2.md` containing:
  1. **Endpoint split analysis**: map every request sent via `RegridClient._send()` into three buckets:
     - Public endpoints (`public=True`: `/schemas/*`, `/verse`, etc.) — no auth sent.
     - Parcel API v2 endpoints (`https://app.regrid.com/api/v2/*`) — OpenAPI declares `x-regrid-token` header support.
     - Tileserver v1 endpoints (`https://tiles.regrid.com/api/v1/*`: `tilejson`, `tile`, `grid` / UTFGrid) — OpenAPI `endpoints.json` does NOT cover Tileserver, so Tileserver header support is **unknown** until probed (may still require `?token=`).
  2. **Bounded live verification protocol** (for maintainer authorization — zero parcel charges):
     - Probe 1 (Parcel API v2): 1 `GET https://app.regrid.com/api/v2/usage` request with `headers={"x-regrid-token": token}` and NO `token` query param (free account-usage endpoint, zero parcel charges).
     - Probe 2 (Tileserver v1): 1 `GET https://tiles.regrid.com/api/v1/sources?format=mvt` (or `tilejson` equivalent) with `headers={"x-regrid-token": token}` and NO `token` query param, to determine whether Tileserver accepts header auth or requires query auth.
     - Probe 3 (Optional negative control): confirm whether `POST /parcels/area` or `GET /parcels/address` with `return_count=true` (free count check) accepts `x-regrid-token`, if Probe 1 succeeds.
     - Exact redacted one-liner invocation using `uv run --env-file .env --no-sync python ...` that prints ONLY `{probe: status_code}`.
  3. **Migration options**:
     - Option A: Default-on `x-regrid-token` header for Parcel API v2 (with query fallback only on Tileserver if Probe 2 fails, and optional `auth_mode="header"|"query"` escape hatch for one minor release).
     - Option B: Opt-in `auth_mode="header"` first, then flip default in next minor version (`0.6.0`).
     - Assess blast radius on `tests/test_api_contract.py`, `tests/test_client.py`, `tests/test_e2e_https.py`, `tests/test_grids.py`, `README.md`, `architecture.md`, and `SECURITY.md` (and note any downstream custom `httpx.MockTransport` users who check `request.url.params["token"]`).
  4. **Maintainer decision table**: authorization to run the 2–3 free live probes + choice of Option A vs Option B.

**Out of scope** (do NOT touch during Phase A):
- Executing ANY live network probe without explicit maintainer authorization.
- Modifying `src/regrid/client.py`, `src/regrid/grids.py`, `tests/`, or `README.md`.
- Changing MCP `.mcp.json` (which already uses `"headers": {"x-regrid-token": "${REGRID_TOKEN}"}`).

## Git workflow

- Branch: `advisor/019-spike-header-auth`
- Phase A commit: `docs: add design proposal and live-probe protocol for x-regrid-token header auth`
- Do NOT execute live probes or modify `src/` without explicit maintainer authorization.
- Do NOT push or open a PR unless instructed.

## Steps

### Step 1: Audit all auth call sites and test assertions offline

Read `src/regrid/client.py`, `src/regrid/endpoints.py`, `src/regrid/grids.py`, `tests/test_api_contract.py`, `tests/test_client.py`, and `tests/test_e2e_https.py` to list every request path that sends credentials (Parcel API v2 vs Tileserver v1) and every test fixture asserting `request.url.params["token"]`. Also check `src/regrid/config.py` to confirm whether `token` validation already forbids CRLF/control chars (required for safe HTTP header values — note HTTPX rejects `\r`/`\n` in headers, and `config.py` already forbids whitespace/control chars, verify exact lines!).

**Verify**: `.venv/bin/python -m pytest tests/test_api_contract.py tests/test_client.py tests/test_grids.py tests/test_config.py` → exit 0, all pass.

### Step 2: Draft `docs/proposals/019-header-auth-parcel-api-v2.md`

Write a concise, evidence-backed proposal (~120–180 lines) covering:
1. Endpoint auth map (Public vs Parcel API v2 vs Tileserver v1) and token-header character-safety check from `src/regrid/config.py`.
2. Bounded zero-charge live probe protocol (exact redacted commands, expected outcomes, and decision tree depending on Probe 1 & Probe 2 status codes).
3. Option A vs Option B migration plan, downstream `httpx.MockTransport` compatibility note, and exact test/doc files to update in Phase B.
4. Maintainer authorization & design decision checklist.

**Verify**: `test -s docs/proposals/019-header-auth-parcel-api-v2.md && git status --short` → proposal exists and is non-empty; zero source or test files modified.

### Step 3: Present proposal and STOP for maintainer authorization

Present the proposal and explicitly ask the maintainer:
1. Do you authorize running the bounded 2-request live header-auth probe (`GET /api/v2/usage` + 1 Tileserver `tilejson` check, zero parcel charges)?
2. If verified, do you prefer Option A (default header auth in next minor release) or Option B (opt-in `auth_mode="header"` first)?

**Verify**: `make check` → exit 0.

## Test plan

- **Phase A (spike)**: offline baseline tests (`test_api_contract.py`, `test_client.py`, `test_grids.py`, `test_config.py`) verified passing; zero live calls.
- **Phase B (post-authorization & approval)**:
  - Unit tests verifying `x-regrid-token` header is sent and `token` is absent from `request.url.params` for Parcel API v2 (and for Tileserver if Probe 2 passes, else query-param preserved only for Tileserver).
  - Unit test verifying HTTPX/stdlib INFO logs contain zero token strings when header auth is active.
  - Updated `tests/test_api_contract.py` and `tests/test_e2e_https.py` (run `make e2e` as well as `make check`).

## Done criteria

- [ ] `docs/proposals/019-header-auth-parcel-api-v2.md` exists with complete endpoint map, token-header safety verification, bounded zero-charge live probe protocol, Option A/B comparison, and decision checklist
- [ ] Zero live network requests made and `.env` never read during Phase A
- [ ] `make check` exits 0
- [ ] No files outside Phase A in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report back (do not improvise) if:
- You are about to invoke `uv run --env-file .env ...` or contact `regrid.com` without explicit maintainer authorization in the current session.
- `src/regrid/config.py` allows any non-ASCII or control/newline characters in `token` that would raise `httpx.LocalProtocolError` when placed in an HTTP header (record this as a required pre-requisite in the proposal rather than working around it silently).
- `src/regrid/client.py` has already switched to header auth since `d891122`.

## Maintenance notes

- Even if Parcel API v2 moves to `x-regrid-token` header auth, **never** remove `RegridClient._send`'s `__context__`-clearing exception sanitization or `follow_redirects=False` — redirects could otherwise leak auth headers or expose downstream URLs.
- Keep `AGENTS.md` and `SECURITY.md` aligned with whichever auth transport applies to Parcel API v2 vs Tileserver v1 so users know whether Tileserver URLs still carry `?token=`.
