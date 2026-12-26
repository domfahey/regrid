# Plan 045: Bound `Offset` (`offset_id`) in `src/regrid/requests.py` so oversized integers fail in `safe_validate`

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat d1933d7..HEAD -- src/regrid/requests.py tests/test_requests.py tests/test_endpoints.py`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P1
- **Effort**: S
- **Risk**: LOW
- **Depends on**: none
- **Category**: bug
- **Planned at**: commit `d1933d7`, 2026-12-26

## Why this matters

Every other numeric request constraint in `src/regrid/requests.py` (`Latitude`, `Longitude`, `Limit`, `Radius`, `TileRequest`, `TokenRequest.exp`, `GeometryInput`, `QueryRequest`) rejects oversized integers such as `10**5000` inside `safe_validate()` with the sanitized message `"Invalid Regrid request parameters"` and `__context__ is None`. `Offset` (`src/regrid/requests.py:47`), however, only checks `ge=0` with no upper bound. As a result, `validate_query_offline({"owner": {"eq": "a"}}, offset_id=10**5000)` and `client.validate_query(...)` report the request as valid, while calling `client.query(...)`, `client.point(...)`, or `client.area(...)` crashes inside `httpx.QueryParams` (`src/regrid/client.py:137`) with an uncaught raw `ValueError` (`Exceeds the limit (4300 digits) for integer string conversion`), breaking both offline/online validation parity and the sanitized request-error contract (`src/regrid/requests.py:1-5`).

## Current state

- Relevant files:
  - `src/regrid/requests.py` — strict Pydantic request models and `safe_validate()` (lines 42–69).
  - `src/regrid/client.py` (read-only reference) — `_send()` passes validated `params` directly to `self._http.request(...)` (lines 136–139), catching only `(httpx.HTTPError, httpx.InvalidURL, UnicodeError)`.
  - `src/regrid/endpoints.py` (read-only reference) — `_validate_query()` / `validate_query_offline()` validates options using `validate_options()` in `requests.py` (lines 265–319).
  - `tests/test_requests.py` — strict request validation tests (`test_limits_are_strict_and_bounded` at lines 60–82).
  - `tests/test_endpoints.py` — endpoint and `validate_query_offline()` tests.

Excerpts from `d1933d7`:

```python
# src/regrid/requests.py:42-50
Number = Annotated[StrictInt | StrictFloat, Field(allow_inf_nan=False)]
Latitude = Annotated[Number, Field(ge=-90, le=90)]
Longitude = Annotated[Number, Field(ge=-180, le=180)]
Limit = Annotated[int, Field(strict=True, ge=1, le=1000)]
Radius = Annotated[int, Field(strict=True, ge=0, le=32000)]
Offset = Annotated[int, Field(strict=True, ge=0)]
FieldName = Annotated[str, StringConstraints(strict=True, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]
Operator = Annotated[str, StringConstraints(strict=True, pattern=r"^[a-z_]+$")]
```

```python
# src/regrid/requests.py:61-68
def safe_validate(model: type[RequestT], data: Any) -> RequestT:
    """Validate without exposing input values, error locations, or error context."""
    try:
        return model.model_validate(data)
    except (ValidationError, RecursionError, OverflowError):
        pass
    # Raise outside the except block: even __context__ must not retain raw input.
    raise ValueError("Invalid Regrid request parameters")
```

Repo conventions and constraints:
- Regrid cursor IDs (`ogc_fid` / `id`) are non-negative PostgreSQL `serial` / `bigint` integers (max signed 64-bit integer: `9_223_372_036_854_775_807`, i.e., `2**63 - 1`, 19 decimal digits).
- `safe_validate` MUST raise `ValueError("Invalid Regrid request parameters")` with `__context__ is None` and zero HTTP requests sent.
- `src/regrid/requests.py` is subject to `mypy --strict`, expanded Ruff, and `>= 95%` per-module coverage (`make check`).

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Focused tests | `.venv/bin/python -m pytest tests/test_requests.py tests/test_endpoints.py tests/test_paging.py` | all pass |
| Typecheck | `make typecheck` | exit 0 |
| Lint + format check | `make lint && make format-check` | exit 0 |
| Full check suite | `make check` | exit 0, `>= 95.00%` per-module coverage |

## Scope

**In scope** (the only files you should modify):
- `src/regrid/requests.py`
- `tests/test_requests.py`
- `tests/test_endpoints.py`
- `plans/README.md` (status row update only)

**Out of scope** (do NOT touch):
- `src/regrid/client.py` — do not broaden `_send()`'s `except` tuple; input bounds belong in `requests.py`.
- `src/regrid/paging.py` — paging cursor parsing handles response feature IDs separately; do not change response-side cursor parsing.

## Git workflow

- Branch: `fix/bound-request-offset-id` (or `advisor/045-bound-request-offset-id`)
- Commit style: Conventional Commits (e.g., `fix: bound offset_id request parameter to signed 64-bit integer max`)
- Do NOT push or open a PR unless instructed.

## Steps

### Step 1: Add upper bound to `Offset` in `src/regrid/requests.py`

In `src/regrid/requests.py:47`, define a clear named constant and bound `Offset`:

```python
MAX_OFFSET_ID = (1 << 63) - 1  # signed 64-bit PostgreSQL bigint max (9_223_372_036_854_775_807)
Offset = Annotated[int, Field(strict=True, ge=0, le=MAX_OFFSET_ID)]
```

Verify that Pydantic v2's `Field(strict=True, ge=0, le=MAX_OFFSET_ID)` handles arbitrary-precision Python ints like `10**5000` cleanly inside `safe_validate` (raising `ValidationError` or `OverflowError`, both already caught at line 65!).

**Verify**: `.venv/bin/python -c "from regrid.requests import validate_options; validate_options({'offset_id': 10**5000}, {'offset_id'})"` → exits non-zero with `ValueError: Invalid Regrid request parameters` (NOT `Exceeds the limit (4300 digits)`).

### Step 2: Add regression tests in `tests/test_requests.py` and `tests/test_endpoints.py`

1. In `tests/test_requests.py` (modeled after `test_limits_are_strict_and_bounded` at lines 60–82):
   - Add `test_offset_id_is_strict_and_bounded(client, value, accepted)` testing:
     - `0` (True), `(1 << 63) - 1` (True)
     - `-1` (False), `1 << 63` (False), `10**5000` (False), `True` (False), `"0"` (False), `1.0` (False)
   - For rejected values, assert `pytest.raises(ValueError, match="^Invalid Regrid request parameters$")` on `sdk.point(30, -90, offset_id=value)`, `exc_info.value.__context__ is None`, and `calls == []`.
   - For accepted values, assert `calls[0].url.params["offset_id"] == str(value)`.
2. In `tests/test_endpoints.py`:
   - Add a regression test verifying `validate_query_offline({"owner": {"eq": "a"}}, offset_id=10**5000)` and `validate_query_offline({"owner": {"eq": "a"}}, offset_id=1 << 63)` raise `ValueError("Invalid Regrid request parameters")` with `__context__ is None`, while `offset_id=(1 << 63) - 1` succeeds.

**Verify**: `.venv/bin/python -m pytest tests/test_requests.py tests/test_endpoints.py` → all pass.

### Step 3: Run full check suite

Run `make check`.

**Verify**: `make check` exits 0; `src/regrid/requests.py` stays `100.00%` coverage; Ruff and `mypy --strict` pass.

## Test plan

Model after `test_limits_are_strict_and_bounded` in `tests/test_requests.py:60-82`.
- Happy paths: `offset_id=0` and `offset_id=(1 << 63) - 1` serialize identically on `point`, `area`, `query`, and `validate_query_offline`.
- Regression cases: `offset_id=-1`, `offset_id=1 << 63`, `offset_id=10**5000`, booleans, strings, floats all fail in `safe_validate` with `"Invalid Regrid request parameters"`, `__context__ is None`, and 0 HTTP calls.
- Verification: `.venv/bin/python -m pytest tests/test_requests.py tests/test_endpoints.py` → all pass.

## Done criteria

ALL must hold:
- [ ] `make check` exits 0 with `src/regrid/requests.py` at `100.00%` coverage
- [ ] `.venv/bin/python -m pytest tests/test_requests.py tests/test_endpoints.py` exits 0 with new `offset_id` boundary tests passing
- [ ] `validate_query_offline` and `RegridClient.query()` / `point()` / `area()` agree on rejecting `offset_id=10**5000` with `ValueError("Invalid Regrid request parameters")` and `__context__ is None`
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report back (do not improvise) if:
- Any excerpt in "Current state" does not match `src/regrid/requests.py`.
- Any existing test in `tests/` passes an `offset_id` larger than `(1 << 63) - 1` expecting acceptance.
- Pydantic v2 raises an exception type outside `(ValidationError, RecursionError, OverflowError)` for `10**5000` (report the exact exception type rather than widening silently).

## Maintenance notes

- If Regrid ever switches `offset_id` from signed 64-bit PostgreSQL `bigint` to an opaque string or larger integer, update `MAX_OFFSET_ID` and ADR 0003 together.
- Verify in PR review that `exc_info.value.__context__ is None` holds for `10**5000` so huge integers are never retained in tracebacks.
