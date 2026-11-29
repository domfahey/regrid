# Plan 001: Reject lone Unicode surrogates in SDK validation and sanitize `UnicodeError` in `RegridClient._send`

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat d891122..HEAD -- src/regrid/config.py src/regrid/client.py src/regrid/requests.py tests/test_config.py tests/test_client.py tests/test_requests.py`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P1
- **Effort**: S
- **Risk**: LOW
- **Depends on**: none
- **Category**: security
- **Planned at**: commit `d891122`, 2026-11-29

## Why this matters

`RegridClient` promises that SDK exceptions never expose credentials or raw caller input (`src/regrid/client.py:17-18`, `src/regrid/requests.py:3-4`). Today, `ClientSettings.nonempty_token` accepts Python strings containing lone UTF-16 surrogates, and `GeometryInput` / `QueryRequest` validate with `json.dumps(..., allow_nan=False)` (whose default `ensure_ascii=True` escapes lone surrogates instead of failing). When HTTPX later UTF-8-encodes query parameters or JSON bodies inside `RegridClient._send`, `UnicodeEncodeError` escapes uncaught with `.object` holding the raw secret token or raw request payload.

## Current state

- Relevant files:
  - `src/regrid/config.py` — `ClientSettings.nonempty_token` (lines 24–29) validates tokens without checking UTF-8 encodability.
  - `src/regrid/client.py` — `RegridClient._send` (lines 113–140) catches only `httpx.HTTPError`, letting `UnicodeError` escape with raw `.object` / `__context__`.
  - `src/regrid/requests.py` — `GeometryInput.geometry_object` (lines 86–95) and `QueryRequest.valid_filters` (lines 133–143) call `json.dumps(value, allow_nan=False)` without `ensure_ascii=False` + UTF-8 check.
  - `tests/test_config.py`, `tests/test_client.py`, `tests/test_requests.py` — existing unit tests for client settings, transport error sanitization, and request validation.

Excerpts from `d891122`:

```python
# src/regrid/config.py:24-29
    @field_validator("token")
    @classmethod
    def nonempty_token(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().strip():
            raise ValueError("token must not be empty")
        return value
```

```python
# src/regrid/client.py:129-136
        response = None
        try:
            response = self._http.request(method, url, params=params, json=json)
        except httpx.HTTPError:
            pass
        # Raise outside the except block: __context__ would retain the token-bearing URL.
        if response is None:
            raise RegridError("Regrid transport request failed")
```

```python
# src/regrid/requests.py:86-95
    @field_validator("geojson")
    @classmethod
    def geometry_object(cls, value: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(value.get("type"), str) or not value["type"]:
            raise ValueError("GeoJSON requires a type")
        try:
            json.dumps(value, allow_nan=False)
        except (TypeError, ValueError, OverflowError, RecursionError):
            raise ValueError("GeoJSON must contain finite JSON values") from None
        return value
```

```python
# src/regrid/requests.py:133-143
    @field_validator("fields")
    @classmethod
    def valid_filters(cls, value: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        for operators in value.values():
            if not operators:
                raise ValueError("Each field requires an operator")
        try:
            json.dumps(value, allow_nan=False)
        except (TypeError, ValueError, OverflowError, RecursionError):
            raise ValueError("Filters require finite JSON values") from None
        return value
```

- Repo conventions:
  - Always raise sanitized errors outside `except` blocks (or `from None` inside Pydantic validators caught by `safe_validate`) so neither `str(exc)` nor `exc.__context__` retains credentials or input values — see `src/regrid/client.py:134-136` and `src/regrid/requests.py:59-66`.
  - Every module under `src/regrid/` must maintain >= 95% combined line and branch coverage (`make check`).
  - Never print or include real credentials in tests; use synthetic placeholders like `"secret-token"`.

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Focused tests | `.venv/bin/python -m pytest tests/test_config.py tests/test_client.py tests/test_requests.py` | exit 0, all pass |
| Format | `make format` | exit 0 |
| Full check | `make check` | exit 0, lint + format + mypy + pytest + per-module >= 95% pass |

## Scope

**In scope** (the only files you should modify):
- `src/regrid/config.py`
- `src/regrid/client.py`
- `src/regrid/requests.py`
- `tests/test_config.py`
- `tests/test_client.py`
- `tests/test_requests.py`

**Out of scope** (do NOT touch, even though they look related):
- `src/regrid/endpoints.py` — calls `safe_validate` on `GeometryInput` and `QueryRequest`; fixing `requests.py` protects all callers without touching `endpoints.py`.
- `src/regrid/models.py` — response decoding already catches `UnicodeError` at `src/regrid/client.py:148`.
- `src/regrid/cli.py` — CLI error handling already wraps `RegridError` and `ValueError`.

## Git workflow

- Branch: `advisor/001-sdk-surrogates-and-send-sanitization`
- Commit message style: Conventional Commits, e.g. `fix: reject lone surrogates in SDK inputs and sanitize UnicodeError in transport`
- Do NOT push or open a PR unless the operator instructed it.

## Steps

### Step 1: Reject non-UTF-8 tokens in `ClientSettings.nonempty_token`

Edit `src/regrid/config.py:24-29` so that when `value is not None`, after checking `.strip()`, you attempt `secret.encode("utf-8")` and raise `ValueError("token must be valid UTF-8")` from `None` on `UnicodeEncodeError`:

```python
    @field_validator("token")
    @classmethod
    def nonempty_token(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            secret = value.get_secret_value()
            if not secret.strip():
                raise ValueError("token must not be empty")
            try:
                secret.encode("utf-8")
            except UnicodeEncodeError:
                raise ValueError("token must be valid UTF-8") from None
        return value
```

**Verify**: `.venv/bin/python -m pytest tests/test_config.py` → exit 0, all existing tests pass.

### Step 2: Reject lone surrogates in `GeometryInput` and `QueryRequest`

Edit `src/regrid/requests.py:86-95` and `133-143`: change `json.dumps(value, allow_nan=False)` to `json.dumps(value, allow_nan=False, ensure_ascii=False).encode("utf-8")` and catch `(TypeError, ValueError, OverflowError, RecursionError, UnicodeEncodeError)` (note `UnicodeEncodeError` is a subclass of `ValueError`, so the existing `ValueError` catch already covers it, or list `UnicodeError` explicitly for clarity). Confirm both validators still raise `ValueError(...) from None` so `safe_validate` produces `"Invalid Regrid request parameters"` with `exc.__context__ is None`.

**Verify**: `.venv/bin/python -m pytest tests/test_requests.py tests/test_endpoints.py` → exit 0, all pass.

### Step 3: Catch `UnicodeError` in `RegridClient._send` as defense in depth

Edit `src/regrid/client.py:130-136` to catch `(httpx.HTTPError, UnicodeError)`:

```python
        response = None
        try:
            response = self._http.request(method, url, params=params, json=json)
        except (httpx.HTTPError, UnicodeError):
            pass
        # Raise outside the except block: __context__ would retain the token-bearing URL or input.
        if response is None:
            raise RegridError("Regrid transport request failed")
```

**Verify**: `.venv/bin/python -m pytest tests/test_client.py` → exit 0, all pass.

### Step 4: Add regression tests and run full verification

Add tests per the Test Plan below in `tests/test_config.py`, `tests/test_requests.py`, and `tests/test_client.py`. Run `make format` and `make check`.

**Verify**: `make check` → exit 0, Ruff lint/format clean, `mypy src` 0 issues, pytest passes, per-module coverage >= 95% across all 20 modules.

## Test plan

- `tests/test_config.py`: add test passing a synthetic token containing a lone surrogate (e.g. `"secret-\ud800-token"`) to `RegridClient(...)`; assert `ValueError` is raised, `"secret-"` does not appear in `str(exc)`, and `exc.__context__ is None`.
- `tests/test_requests.py`: add tests passing lone surrogates inside `GeometryInput` (`{"type": "Point", "coordinates": [0, 0], "note": "bad-\ud800"}`) and `QueryRequest` (`{"owner": {"eq": "bad-\ud800"}}`) through `safe_validate` (and via `client.query(...)` / `client.area(..., method="POST")` with a `MockTransport` failing if called); assert `ValueError` is raised before transport, raw input is absent from `str(exc)`, and `exc.__context__ is None`.
- `tests/test_client.py`: add a defense-in-depth test for `RegridClient._send` where a mock transport or parameter raises `UnicodeEncodeError("utf-8", "secret-token", 0, 1, "surrogates not allowed")` (or passes a lone surrogate via a non-validated path); assert `RegridError("Regrid transport request failed")` is raised with `exc.__context__ is None` and `"secret-token"` absent from `str(exc)`.
- Structural pattern: model after existing credential-redaction tests in `tests/test_client.py` and `tests/test_config.py`.
- Verification: `.venv/bin/python -m pytest tests/test_config.py tests/test_client.py tests/test_requests.py` → all pass, including >= 4 new tests.

## Done criteria

- [ ] `make check` exits 0 (including `mypy src` and `check_module_coverage.py --source-dir src/regrid`)
- [ ] New regression tests exist in `tests/test_config.py`, `tests/test_requests.py`, and `tests/test_client.py` and pass
- [ ] No uncaught `UnicodeEncodeError` escapes `RegridClient` construction, `query()`, `POST point()`/`area()`, or `_send()` on lone-surrogate inputs
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row for Plan 001 updated

## STOP conditions

Stop and report back (do not improvise) if:
- `src/regrid/config.py`, `src/regrid/client.py`, or `src/regrid/requests.py` do not match the "Current state" excerpts.
- Valid non-ASCII UTF-8 strings (e.g. accented characters in addresses/owners) fail validation after adding `ensure_ascii=False` + `.encode("utf-8")`.
- Any step's verification fails twice after a reasonable fix attempt.
- Fixing the issue appears to require modifying files outside the Scope list.

## Maintenance notes

- If any future validator accepts arbitrary string query parameters or custom headers (e.g. Plan 019 `x-regrid-token` header auth), remember that Python `str` can hold lone surrogates even when non-empty; keep UTF-8 validation on credential fields and defense-in-depth `UnicodeError` catching in `_send()`.
- Reviewers should confirm `exc.__context__ is None` on every new test assertion (not just `str(exc)`).
