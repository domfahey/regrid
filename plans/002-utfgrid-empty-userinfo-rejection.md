# Plan 002: Reject empty userinfo delimiters (`@` / `:@`) in UTFGrid TileJSON URL validation

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat d891122..HEAD -- src/regrid/grids.py tests/test_grids.py`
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

`src/regrid/config.py:38-49` explicitly checks `"@" in urlsplit(value).netloc` because HTTPX reports empty `username` and `password` for bare `@` and `:@` authority delimiters. `src/regrid/grids.py:69-76` checks only `not url.username and not url.password`, allowing malformed or untrusted TileJSON URLs containing bare `@` or `:@` authorities (e.g. `https://:@tiles.regrid.com/api/v1/parcels/{z}/{x}/{y}.json`) to pass origin/credential validation and retain `:@` in the authenticated request URL sent with the client's API token.

## Current state

- Relevant files:
  - `src/regrid/grids.py` — `_grid_request()` (lines 47–89) validates TileJSON UTFGrid templates before `fetch_grid()` calls `client._send()`.
  - `src/regrid/config.py` — exemplar HTTPS authority check (lines 38–51).
  - `tests/test_grids.py` — existing unit tests for `_grid_request` and `fetch_grid`.

Excerpts from `d891122`:

```python
# src/regrid/grids.py:63-89
    try:
        base = httpx.URL(base_url)
        url = httpx.URL(urljoin(base_url.rstrip("/") + "/", template))
    except (ValueError, httpx.InvalidURL):
        pass
    else:
        if (
            url.scheme == base.scheme == "https"
            and url.host == base.host
            and url.port == base.port
            and not url.username
            and not url.password
            and not url.fragment
        ):
            params: dict[str, Any] = {}
            for key, value in url.params.multi_items():
                if key.lower() == "token":
                    continue
                if key in params:
                    if not isinstance(params[key], list):
                        params[key] = [params[key]]
                    params[key].append(value)
                else:
                    params[key] = value
            return str(url.copy_with(query=None)), params
    # Do not retain the parser exception or echo a token-bearing URL.
    raise ValueError("Unsafe UTFGrid endpoint in TileJSON")
```

```python
# src/regrid/config.py:38-50 (exemplar)
        # httpx reports bare "?", "#" and "user:@" delimiters as empty, so also check the raw text
        # and authority to keep endpoint paths from landing in the query or fragment.
        if (
            url.scheme != "https"
            or not url.host
            or url.query
            or url.fragment
            or url.username
            or url.password
            or any(character in value for character in "?#")
            or any(character.isspace() for character in value)
            or "@" in urlsplit(value).netloc
        ):
```

- Repo conventions:
  - Never retain parser exceptions or echo token-bearing URLs in error messages (`src/regrid/grids.py:88-89`).
  - Maintain >= 95% combined line and branch coverage on `src/regrid/grids.py`.

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Focused tests | `.venv/bin/python -m pytest tests/test_grids.py tests/test_grid_integration.py` | exit 0, all pass |
| Format | `make format` | exit 0 |
| Full check | `make check` | exit 0, lint + format + mypy + pytest + per-module >= 95% pass |

## Scope

**In scope** (the only files you should modify):
- `src/regrid/grids.py`
- `tests/test_grids.py`

**Out of scope** (do NOT touch):
- `src/regrid/config.py` — already enforces `"@" in urlsplit(value).netloc`.
- `src/regrid/client.py` — delegates grid validation to `grids.py`.

## Git workflow

- Branch: `advisor/002-utfgrid-empty-userinfo-rejection`
- Commit message style: Conventional Commits, e.g. `fix: reject empty userinfo delimiters in UTFGrid TileJSON URLs`
- Do NOT push or open a PR unless the operator instructed it.

## Steps

### Step 1: Reject `@` in the resolved URL authority in `src/regrid/grids.py`

Import `urlsplit` alongside `unquote, urljoin` from `urllib.parse` at `src/regrid/grids.py:7`. In `_grid_request`, capture `resolved = urljoin(base_url.rstrip("/") + "/", template)` inside the `try:` block, pass `resolved` to `httpx.URL(resolved)`, and add `and "@" not in urlsplit(resolved).netloc` and `and "@" not in urlsplit(str(url)).netloc` to the safety condition at lines 69–76. Ensure any `ValueError` from `urlsplit` stays caught by the existing `except (ValueError, httpx.InvalidURL): pass` so the sanitized `ValueError("Unsafe UTFGrid endpoint in TileJSON")` is always raised outside the `except` block.

**Verify**: `.venv/bin/python -m pytest tests/test_grids.py tests/test_grid_integration.py` → exit 0, all pass.

### Step 2: Add regression tests in `tests/test_grids.py`

Add parametrized tests covering bare `@` (`https://@tiles.regrid.com/api/v1/parcels/{z}/{x}/{y}.json`), `:@` (`https://:@tiles.regrid.com/api/v1/parcels/{z}/{x}/{y}.json`), and scheme-relative `//:@tiles.regrid.com/...` templates, verifying `ValueError("Unsafe UTFGrid endpoint in TileJSON")` is raised with `exc.__context__ is None` and zero HTTP requests are sent. Also verify a legitimate path containing `@` (e.g. `https://tiles.regrid.com/api/v1/parcels/{z}/{x}/{y}@2x.json` if ever advertised) is NOT falsely rejected because `@` is checked only in `.netloc`.

**Verify**: `make format && make check` → exit 0, all tests pass, `src/regrid/grids.py` coverage >= 95%.

## Test plan

- File: `tests/test_grids.py`, modeled after existing unsafe-template tests in `tests/test_grids.py` and `tests/test_config.py:69-70`.
- Cases: `https://@tiles.regrid.com/...`, `https://:@tiles.regrid.com/...`, `//:@tiles.regrid.com/...` (rejected before transport), plus path-only `@` (`.../parcels/{z}/{x}/{y}@2x.json`, allowed when origin matches).
- Verification: `.venv/bin/python -m pytest tests/test_grids.py` → all pass, including >= 4 new parametrized cases.

## Done criteria

- [ ] `make check` exits 0
- [ ] `tests/test_grids.py` tests bare `@` and `:@` authorities and passes
- [ ] No files outside `src/regrid/grids.py` and `tests/test_grids.py` are modified (`git status`)
- [ ] `plans/README.md` status row for Plan 002 updated

## STOP conditions

Stop and report back (do not improvise) if:
- `src/regrid/grids.py:63-89` does not match the "Current state" excerpt.
- `tests/test_grids.py` fails on any valid existing TileJSON template after adding the `.netloc` check.
- A step's verification fails twice after a reasonable fix attempt.

## Maintenance notes

- Keep `src/regrid/grids.py` and `src/regrid/config.py` URL authority checks aligned whenever HTTPX URL-parsing rules change.
- Verify in PR review that `urlsplit` checks `.netloc` only (not the full URL string), so `@` in path segments or query values is never accidentally blocked.
