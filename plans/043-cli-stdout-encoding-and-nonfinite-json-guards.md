# Plan 043: Guard CLI stdout JSON encoding and reject non-finite JSON in `_object()`

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat d1933d7..HEAD -- src/regrid/cli.py tests/test_cli_edge_cases.py tests/test_cli.py tests/test_cli_paging.py`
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

`src/regrid/cli.py` has two concrete JSON/encoding correctness bugs on user-facing CLI paths:

1. **Uncaught / mishandled `UnicodeEncodeError` on CLI JSON stdout**:
   - `_dumps_indented()` (`src/regrid/cli.py:61-73`) serializes with `ensure_ascii=False` without verifying UTF-8 encodability (unlike `src/regrid/offline/freshness.py:40-42`). If page 1 of a `--max-records` search contains a lone UTF-16 surrogate (`\ud800`, accepted by `json.loads`) and a later page fails with `RegridError`/`PagingError`, `print(text)` at `cli.py:860` runs outside both `try:` blocks — crashing `cli.main()` with an uncaught `UnicodeEncodeError` whose `.object` embeds the full serialized response body and skipping both `regrid: <message>` (`cli.py:861`) and `regrid: requests made: N` (`cli.py:862`).
   - On Windows with default `cp1252` stdout (redirected pipes/consoles without `PYTHONUTF8=1`), valid US parcel Unicode outside `cp1252` (such as Hawaiian `ʻokina` `U+02BB` in `Hawaiʻi`/`Kauaʻi` or macron `ā` `U+0101`) causes `print(_dumps_indented(...))` at `cli.py:843` to throw `UnicodeEncodeError` (a `ValueError` subclass!), discarding a completed billed API response as `"regrid: Invalid input or output file"` (exit 1), crashing `cli.py:860` outright, and failing offline/workflow commands (`cli.py:93,110,119,140,174,315,453`) even after writing output files.
2. **Non-finite JSON numbers accepted in CLI `_object()`**:
   - `_object()` (`src/regrid/cli.py:41-55`) calls bare `json.loads(raw)` without `parse_float` or `parse_constant` hooks (unlike `src/regrid/client.py:153` and `src/regrid/offline/map.py:54`). Nonstandard JSON containing `NaN`, `Infinity`, `-Infinity`, or overflowing `1e400` in `regrid grid --metadata` is accepted locally and triggers an authenticated HTTP request instead of failing pre-transport.

## Current state

- Relevant files:
  - `src/regrid/cli.py` — CLI parser, `_object()` (lines 41–55), `_dumps_indented()` (lines 61–73), stdout `print(_dumps_indented(...))` sites (lines 93, 110, 119, 140, 174, 315, 453, 843), and partial-recovery `print(text)` (lines 853–863).
  - `src/regrid/client.py` (read-only exemplar) — `_finite_float` and `_reject_json_constant` at lines 35–44.
  - `src/regrid/offline/freshness.py` (read-only exemplar) — `_dumps_indented` UTF-8 validation (`text.encode("utf-8")`) at lines 40–42.
  - `tests/test_cli_edge_cases.py` — CLI edge-case regression suite (deep JSON, clean stderr accounting, `_assert_clean_failure` helper at lines 54–63).

Excerpts from `d1933d7`:

```python
# src/regrid/cli.py:41-74
def _object(value: str) -> dict[str, Any]:
    """Load an object without including possibly sensitive input in errors."""
    valid = True
    result: Any = None
    try:
        raw = Path(value[1:]).read_text(encoding="utf-8") if value.startswith("@") else value
        result = json.loads(raw)
    except (OSError, ValueError, UnicodeError, RecursionError):
        valid = False
    # Raise outside the except block: __context__ would retain the raw input.
    if not valid:
        raise ValueError("Expected valid JSON or @file containing JSON")
    if not isinstance(result, dict):
        raise ValueError("JSON input must be an object")
    return result


_MAX_JSON_DEPTH = 1_000


def _dumps_indented(value: Any) -> str:
    """Serialize indented JSON while capping container depth against O(depth^2) expansion."""
    stack: list[tuple[Any, int]] = [(value, 0)] if isinstance(value, (dict, list, tuple)) else []
    while stack:
        current, depth = stack.pop()
        if depth >= _MAX_JSON_DEPTH:
            raise RecursionError("JSON nesting depth limit exceeded")
        children = current.values() if isinstance(current, dict) else current
        next_depth = depth + 1
        for item in children:
            if isinstance(item, (dict, list, tuple)):
                stack.append((item, next_depth))
    return json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False)
```

```python
# src/regrid/cli.py:840-865
        if output_path is not None:
            parcel_map.write_atomic_bytes(output_path, result, replace=replace)
        else:
            print(_dumps_indented(result))
    except (RegridError, ValueError, TypeError, OSError, RecursionError) as exc:
        # SDK messages are sanitized; local messages may contain supplied option names/paths.
        generic = "Invalid input or output file"
        if isinstance(exc, (RegridError, PagingError, parcel_map.MapError, RecursionError)):
            message = _error_message(exc, os_error=generic, type_error=generic)
            if isinstance(exc, PagingError) and exc.code is not None:
                message = _CLI_PAGING_MESSAGES.get(exc.code, message)
        else:
            message = generic
        if isinstance(exc, (RegridError, PagingError)) and progress.get("pages"):
            partial = partial_paged_result(progress, on_note=_cli_paging_note)
            try:
                text = _dumps_indented(partial)
            except (ValueError, RecursionError):
                text = None
            if text is not None:
                print(text)
        print(f"regrid: {message}", file=sys.stderr)
        print(f"regrid: requests made: {count}", file=sys.stderr)
        return 1
    print(f"regrid: requests made: {count}", file=sys.stderr)
    return 0
```

```python
# src/regrid/client.py:35-44 (exemplar for finite JSON hooks)
def _finite_float(value: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Non-finite JSON number")
    return result


def _reject_json_constant(value: str) -> None:
    raise ValueError("Nonstandard JSON number")
```

Repo conventions and constraints:
- CLI commands that call the API MUST always print `regrid: requests made: N` on stderr (last stderr line except for `address-map` and `freshness`), and offline commands (`map`, `export`, `fields`, `merge`, `validate-query`) never construct a client (`AGENTS.md`).
- Never retain raw user inputs or response payloads in exception `__context__`/`__cause__` (`cli.py:50` raises outside the `except` block).
- `src/regrid/cli.py` is subject to `mypy --strict`, expanded Ruff rules, and the `>= 95%` combined line+branch per-module coverage gate (`make check`).
- Preserve byte-identical UTF-8 stdout for valid Unicode when `sys.stdout` can encode it (e.g., UTF-8 terminals/pipes); fall back to `ensure_ascii=True` ONLY when `sys.stdout` cannot encode valid UTF-8 text (e.g., `cp1252`).

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Focused CLI tests | `.venv/bin/python -m pytest tests/test_cli_edge_cases.py tests/test_cli.py tests/test_cli_paging.py tests/test_cli_offline.py` | all pass |
| Typecheck | `make typecheck` | exit 0 |
| Lint + format check | `make lint && make format-check` | exit 0 |
| Full check suite | `make check` | exit 0, `>= 95.00%` per-module coverage |

## Scope

**In scope** (the only files you should modify):
- `src/regrid/cli.py`
- `tests/test_cli_edge_cases.py`
- `plans/README.md` (status row update only)

**Out of scope** (do NOT touch):
- `src/regrid/client.py` — `_finite_float` and `_reject_json_constant` can be imported from `.client` or defined locally in `cli.py` without changing `client.py`.
- `src/regrid/offline/*.py` — offline map UTF-8 handling is covered separately in Plan 044; `offline/freshness.py` and `offline/fields.py` already validate `text.encode("utf-8")`.
- CLI flags, JSON output schema, or exit codes for valid UTF-8 inputs.

## Git workflow

- Branch: `fix/cli-stdout-encoding-and-finite-json` (or `advisor/043-cli-stdout-and-finite-json`)
- Commit style: Conventional Commits (e.g., `fix: guard CLI JSON stdout encoding and reject non-finite JSON input`)
- Do NOT push or open a PR unless instructed.

## Steps

### Step 1: Reject non-finite JSON numbers in `_object()`

In `src/regrid/cli.py`:
1. Import `_finite_float` and `_reject_json_constant` from `.client` (or define identical local helpers if avoiding private cross-module imports is cleaner — defining 6 lines locally with `import math` keeps `cli.py` decoupled from `client.py` private names).
2. In `_object()` (`src/regrid/cli.py:47`), change:
   ```python
   result = json.loads(raw)
   ```
   to:
   ```python
   result = json.loads(raw, parse_float=_finite_float, parse_constant=_reject_json_constant)
   ```
   Because `except (OSError, ValueError, UnicodeError, RecursionError):` already catches `ValueError` and raises sanitized `ValueError("Expected valid JSON or @file containing JSON")` outside the `except` block, no raw input leaks in `__context__`.

**Verify**: `.venv/bin/python -m pytest tests/test_cli.py tests/test_cli_edge_cases.py` → all pass.

### Step 2: Validate UTF-8 in `_dumps_indented()` and add a safe `_print_json()` helper

In `src/regrid/cli.py`:
1. In `_dumps_indented(value: Any, *, ensure_ascii: bool = False) -> str` (lines 61–73):
   - Keep the existing iterative `_MAX_JSON_DEPTH` check unchanged.
   - Serialize and validate UTF-8 encodability (matching `src/regrid/offline/freshness.py:40-42`):
     ```python
     text = json.dumps(value, indent=2, ensure_ascii=ensure_ascii, allow_nan=False)
     valid_utf8 = True
     try:
         text.encode("utf-8")
     except UnicodeEncodeError:
         valid_utf8 = False
     # Raise outside the except block so __context__ cannot retain the serialized payload.
     if not valid_utf8:
         raise ValueError("Output contains characters that cannot be encoded as UTF-8")
     return text
     ```
   - Note: `_save_json()` in `_address_map()` (`cli.py:272,301`) calls `_dumps_indented(...)` before writing UTF-8 files, so validating UTF-8 inside `_dumps_indented()` also protects saved JSON files without leaking payload bytes in `__context__`.
2. Add `_print_json(value: Any) -> None` right below `_dumps_indented()`:
   ```python
   def _print_json(value: Any) -> None:
       """Print indented JSON to stdout, falling back to ASCII escapes on narrow codepages."""
       text = _dumps_indented(value, ensure_ascii=False)
       encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
       try:
           text.encode(encoding)
       except (UnicodeEncodeError, LookupError):
           text = _dumps_indented(value, ensure_ascii=True)
       print(text)
   ```
   - Notice why this order is critical:
     - First, `_dumps_indented(value, ensure_ascii=False)` runs `text.encode("utf-8")`, so **invalid lone surrogates (`\ud800`) ALWAYS raise `ValueError`** cleanly on every platform instead of silently escaping as `\ud800`!
     - Second, for **valid Unicode** (like `Hawaiʻi` `U+02BB` or `café`), if `sys.stdout.encoding` is `utf-8`, `text.encode("utf-8")` succeeds and byte-identical UTF-8 is printed; if `sys.stdout.encoding` is `cp1252` (Windows redirected pipe/console), `text.encode("cp1252")` fails and `_print_json()` prints valid RFC 8259 ASCII-escaped JSON (`"Hawai\\u02bbi"`) without crashing or discarding a billed API response!
3. Replace EVERY stdout `print(_dumps_indented(...))` call site in `src/regrid/cli.py` with `_print_json(...)`:
   - `_run_map()` (`cli.py:93`)
   - `_run_export()` (`cli.py:110`)
   - `_run_merge()` (`cli.py:119`)
   - `_run_validate_query()` (`cli.py:140-149`)
   - `_run_fields()` (`cli.py:174`)
   - `_address_map()` (`cli.py:315-323`)
   - `_freshness()` (`cli.py:453`)
   - `main()` normal output (`cli.py:843`)
4. Update partial-result recovery in `main()` (`cli.py:853-861`) so `print` stays inside `try:` using `_print_json(partial)`:
   ```python
   if isinstance(exc, (RegridError, PagingError)) and progress.get("pages"):
       partial = partial_paged_result(progress, on_note=_cli_paging_note)
       try:
           _print_json(partial)
       except (ValueError, RecursionError):
           pass
   ```
   - This guarantees `print(f"regrid: {message}", file=sys.stderr)` and `print(f"regrid: requests made: {count}", file=sys.stderr)` ALWAYS execute even if `partial` contains a lone surrogate!

**Verify**: `.venv/bin/python -m pytest tests/test_cli_edge_cases.py tests/test_cli.py tests/test_cli_paging.py tests/test_cli_offline.py tests/test_cli_address_map.py tests/test_cli_freshness.py` → all pass.

### Step 3: Add regression tests in `tests/test_cli_edge_cases.py`

In `tests/test_cli_edge_cases.py`, add tests modeled on `_install` and `_assert_clean_failure`:
1. **Lone surrogate during `--max-records` partial recovery**: mock page 1 returning a parcel with `headline: "\ud800"` (via `monkeypatch.setattr(RegridClient, "_decode", ...)` or raw JSON `\\ud800` bytes) and page 2 returning HTTP 500; run `cli.main([*POINT, "--max-records", "3", "--options", '{"limit":2}'])`. Assert exit code `1`, `out == ""`, stderr contains `regrid: Regrid returned HTTP 500` and `regrid: requests made: 2`, and no `Traceback` or surrogate leaks.
2. **Lone surrogate on plain command stdout**: mock `point` returning `{"parcels": {"features": [{"properties": {"headline": "\ud800"}}]}}` (raw JSON `"\\ud800"`); assert exit code `1`, `out == ""`, stderr has `regrid: requests made: 1`, and no traceback.
3. **Narrow `cp1252` stdout fallback with valid Hawaiian Unicode**: use a custom `io.TextIOWrapper(io.BytesIO(), encoding="cp1252")` assigned via `monkeypatch.setattr(sys, "stdout", ...)` for:
   - an online command (`point`) returning `{"parcels": {"features": [{"properties": {"headline": "123 Hawai\u02bbi Kai Dr, K\u0101ne\u02bbohe"}}]}}` → assert exit `0`, decoded `cp1252` stdout parses via `json.loads` back to exact `"123 Hawai\u02bbi Kai Dr, K\u0101ne\u02bbohe"`, stderr has `regrid: requests made: 1`.
   - `--max-records` partial recovery with Hawaiian Unicode on page 1 + HTTP 500 on page 2 → assert exit `1`, partial JSON parses back to exact Hawaiian string, stderr has `regrid: requests made: 2`.
   - an offline command (`validate-query` or `fields explain`) under `cp1252` stdout → assert exit `0` and valid JSON output.
4. **Non-finite JSON rejected by CLI `_object()` before transport**: parametrize over `'{"grids":["https://tiles.regrid.com/g/{z}/{x}/{y}.json"],"bad":NaN}'`, `'{"bad":Infinity}'`, `'{"bad":-Infinity}'`, `'{"bad":1e400}'` passed to `regrid grid 10 1 2 --metadata <raw>` (and `@file` variant); assert exit `1`, `seen == []` (zero HTTP requests sent), and `_assert_clean_failure(capsys, 0, BAD_INPUT)`.

**Verify**: `.venv/bin/python -m pytest tests/test_cli_edge_cases.py` → all pass.

### Step 4: Run full verification

Run `make check`.

**Verify**: `make check` exits 0; `src/regrid/cli.py` stays `>= 95.00%` combined line+branch coverage; Ruff and `mypy --strict` pass with 0 issues.

## Test plan

Model new tests after `_install` and `_assert_clean_failure` in `tests/test_cli_edge_cases.py`.
- Happy paths: UTF-8 stdout retains unescaped Unicode (`ensure_ascii=False`); valid JSON objects in `--metadata`/`--options`/`--fields`/`--geojson` continue to parse identically.
- Regression cases: lone surrogate (`\ud800`) on plain and partial-paged recovery; `cp1252` `TextIOWrapper` stdout with Hawaiian `U+02BB` / `U+0101` on online, partial-paged, and offline commands; `NaN`/`Infinity`/`-Infinity`/`1e400` in `regrid grid --metadata` (inline and `@file`) rejected with 0 requests.
- Verification: `.venv/bin/python -m pytest tests/test_cli_edge_cases.py tests/test_cli.py tests/test_cli_paging.py tests/test_cli_offline.py` → all pass.

## Done criteria

ALL must hold:
- [ ] `make check` exits 0 with `src/regrid/cli.py` `>= 95.00%` line+branch coverage
- [ ] New regression tests in `tests/test_cli_edge_cases.py` pass for lone surrogates, `cp1252` stdout fallback, and non-finite `--metadata` JSON
- [ ] Every stdout JSON print in `src/regrid/cli.py` uses `_print_json()` (no bare `print(_dumps_indented(...))` left)
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report back (do not improvise) if:
- Any excerpt in "Current state" does not match `src/regrid/cli.py`.
- Any existing test in `tests/test_cli*.py` expects a specific error string for non-finite `--metadata` or UTF-8 failure that conflicts with Step 1–2.
- `src/regrid/cli.py` branch coverage drops below 95% and cannot be brought above 95% with clean unit tests.
- Any step's verification fails twice after a reasonable fix attempt.

## Maintenance notes

- Any new CLI subcommand printing JSON to stdout MUST call `_print_json(...)` rather than `print(json.dumps(...))` or `print(_dumps_indented(...))` so Windows `cp1252` and lone-surrogate safety hold everywhere.
- `src/regrid/cli.py` does NOT import `regrid.offline` for `_dumps_indented`; keeping `_dumps_indented` / `_print_json` in `cli.py` preserves clean separation from standalone `offline/` scripts (ADR 0005).
- Check in PR review that `_dumps_indented` raises outside the `except UnicodeEncodeError:` block so `__context__` never retains large/sensitive serialized JSON bodies.
