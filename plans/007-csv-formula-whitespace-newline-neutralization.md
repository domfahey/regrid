# Plan 007: Neutralize leading `\n` and whitespace-prefixed CSV formula cells in `src/regrid/offline/map.py`

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat d891122..HEAD -- src/regrid/offline/map.py plugins/regrid-research/skills/property-research/scripts/map.py tests/test_regrid_map.py`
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

`src/regrid/offline/map.py:_csv_cell()` neutralizes spreadsheet formula prefixes when exporting parcel responses (and `--all-fields` column headers) to CSV, but only checks `text[:1] in {"=", "+", "-", "@", "\t", "\r"}`. It misses leading `"\n"` (0x0A) and leading spaces followed by formula-trigger characters (e.g. `" =1+1"` or `"\n=1+1"`), which spreadsheet importers such as LibreOffice Calc strip during import before evaluating formulas.

## Current state

- Relevant files:
  - `src/regrid/offline/map.py` — `_PLAIN_NUMBER` (line 731), `_csv_cell()` (lines 738–757), CSV header/row export (lines 830–833).
  - `plugins/regrid-research/skills/property-research/scripts/map.py` — synced copy regenerated ONLY by `scripts/sync_skill_helpers.py`.
  - `tests/test_regrid_map.py` — existing CSV formula-neutralization and numeric-preservation tests.

Excerpt from `d891122`:

```python
# src/regrid/offline/map.py:731-757
_PLAIN_NUMBER = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?", re.ASCII)


_CSV_NON_JSON_ERROR = "A CSV cell contains a value that is not JSON (NaN or Infinity)"
_TOO_DEEP_ERROR = "Response or input is nested too deeply"


def _csv_cell(value: object) -> str:
    """A CSV cell: missing is empty, and spreadsheet formula prefixes are neutralised."""
    if value is None:
        return ""
    if isinstance(value, float) and not math.isfinite(value):
        raise MapError(_CSV_NON_JSON_ERROR)
    if isinstance(value, (dict, list)):
        try:
            text = json.dumps(value, ensure_ascii=False, allow_nan=False)
        except ValueError as error:
            raise MapError(_CSV_NON_JSON_ERROR) from error
        except RecursionError as error:
            raise MapError(_TOO_DEEP_ERROR) from error
    else:
        text = str(value)
    if text[:1] not in {"=", "+", "-", "@", "\t", "\r"}:
        return text
    if _PLAIN_NUMBER.fullmatch(text) and math.isfinite(float(text)):
        return text
    return "'" + text
```

- Repo conventions:
  - **Edit only `src/regrid/offline/map.py`**, NEVER the skill copy directly; run `.venv/bin/python scripts/sync_skill_helpers.py` after editing (`test_skill_helper_sync.py` fails on drift).
  - Plain finite signed numbers such as `"-75.0321"` or `"+1.5"` MUST remain unprefixed so coordinates and numeric columns stay numeric in CSV exports.
  - `src/regrid/offline/map.py` is stdlib-only and counts toward the 95% per-module coverage gate.

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Sync offline helper | `.venv/bin/python scripts/sync_skill_helpers.py` | exit 0 |
| Focused tests | `.venv/bin/python -m pytest tests/test_regrid_map.py tests/test_cli_offline.py tests/test_skill_helper_sync.py` | exit 0, all pass |
| Format | `make format` | exit 0 |
| Full check | `make check` | exit 0 |

## Scope

**In scope** (the only files you should modify):
- `src/regrid/offline/map.py`
- `plugins/regrid-research/skills/property-research/scripts/map.py` (via `scripts/sync_skill_helpers.py` ONLY)
- `tests/test_regrid_map.py`

**Out of scope** (do NOT touch):
- `src/regrid/offline/map.py` HTML rendering (`render_html`, `_json_for_script`) — already safe against XSS.
- `src/regrid/cli.py` — delegates CSV export to `regrid.offline.map.export`.

## Git workflow

- Branch: `advisor/007-csv-formula-whitespace-newline-neutralization`
- Commit message style: Conventional Commits, e.g. `fix: neutralize leading newline and whitespace-prefixed CSV formula cells`
- Do NOT push or open a PR unless the operator instructed it.

## Steps

### Step 1: Update `_csv_cell()` in `src/regrid/offline/map.py`

Define `_CSV_FORMULA_PREFIXES = frozenset({"=", "+", "-", "@", "\t", "\r", "\n"})` near line 731, and update lines 753–757:

```python
    stripped = text.lstrip()
    if text[:1] not in _CSV_FORMULA_PREFIXES and stripped[:1] not in _CSV_FORMULA_PREFIXES:
        return text
    if _PLAIN_NUMBER.fullmatch(text) and math.isfinite(float(text)):
        return text
    return "'" + text
```

Check edge cases:
- `"-75.0321"` -> `text[:1] == "-"`, `_PLAIN_NUMBER.fullmatch(text)` matches -> returns `"-75.0321"` unchanged.
- `" -75.0321"` -> `stripped[:1] == "-"`, `_PLAIN_NUMBER.fullmatch(text)` is `None` (leading space) -> returns `"' -75.0321"`.
- `"\nhello"` -> `text[:1] == "\n"` -> returns `"'\nhello"`.
- `" =SUM(A1:A2)"`, `"\n=1+1"`, `"\u00a0+1+1"` -> `stripped[:1]` in `_CSV_FORMULA_PREFIXES` -> prefixed with `"'"`.
- `"  normal owner"` -> neither `text[:1]` nor `stripped[:1]` in `_CSV_FORMULA_PREFIXES` -> returns `"  normal owner"` unchanged.

Run `.venv/bin/python scripts/sync_skill_helpers.py`.

**Verify**: `.venv/bin/python scripts/sync_skill_helpers.py --check && .venv/bin/python -m pytest tests/test_regrid_map.py` → exit 0, all existing tests pass.

### Step 2: Add parametrized regression tests in `tests/test_regrid_map.py`

Add tests covering:
- Leading `"\n"` (`"\n=1+1"`, `"\nplain"`), leading spaces/non-breaking spaces before `=`, `+`, `-`, `@` (`" =1+1"`, `"  +2+2"`, `"\u00a0@SUM(A1)"`, `" -1+1"`), and `--all-fields` column headers starting with `" =evil"` or `"\n+bad"` -> all prefixed with `"'"`.
- Unchanged safe values: `"-75.0321"`, `"+1.5e2"`, `"  Normal LLC"`, `""`, `None`.

**Verify**: `make format && make check` → exit 0, all tests pass, `src/regrid/offline/map.py` coverage >= 95%.

## Test plan

- File: `tests/test_regrid_map.py`, modeled after existing `_csv_cell` / `export` formula-neutralization tests in that file.
- Verification: `.venv/bin/python -m pytest tests/test_regrid_map.py tests/test_skill_helper_sync.py` → all pass.

## Done criteria

- [ ] `make check` exits 0
- [ ] `.venv/bin/python scripts/sync_skill_helpers.py --check` exits 0
- [ ] New regression tests confirm leading `\n` and whitespace-prefixed formula strings/headers are neutralized while plain finite numbers remain unprefixed
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row for Plan 007 updated

## STOP conditions

Stop and report back (do not improvise) if:
- `src/regrid/offline/map.py:731-757` does not match the "Current state" excerpt.
- Any existing `tests/test_regrid_map.py` or `tests/test_cli_offline.py` fixture legitimately starts with leading whitespace before `-`/`+` expecting it unprefixed (report the exact test name instead of weakening the guard).
- A step's verification fails twice after a reasonable fix attempt.

## Maintenance notes

- Always edit `src/regrid/offline/map.py` and sync with `scripts/sync_skill_helpers.py`.
- Reviewers should check that `_PLAIN_NUMBER.fullmatch(text)` is checked on `text` (not `stripped`), so `" -1+1"` or `" +cmd"` cannot slip through and `" -75.0"` is still safely prefixed if padded with spaces.
