# Plan 009: Fix offline helper & codegen edge bugs (`fields.py` `RecursionError`, `freshness.py` relative cache env, `cli._run_fields` `as_file()`, and LF generators)

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat d891122..HEAD -- src/regrid/offline/fields.py src/regrid/offline/freshness.py src/regrid/cli.py scripts/generate_skill_fields.py scripts/generate_parcel_fields.py tests/test_offline_fields.py tests/test_offline_freshness.py tests/test_cli_offline.py tests/test_parcel_fields.py`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P2
- **Effort**: S
- **Risk**: LOW
- **Depends on**: none
- **Category**: bug
- **Planned at**: commit `d891122`, 2026-11-29

## Why this matters

Four small cross-platform and edge-case bugs sit in the offline helpers and catalog generators:
1. `src/regrid/offline/fields.py:89-97` runs `search(catalog, args.term)` outside both `try/except RecursionError` blocks, so searching a catalog containing a deeply nested `description`/`category` with a term that does not match `entry["name"]` crashes with an unhandled `RecursionError` traceback.
2. `src/regrid/offline/freshness.py:70-77` accepts relative or blank `XDG_CACHE_HOME` / `LOCALAPPDATA` values, violating the XDG Base Directory Specification and writing `regrid/verse.json` into the current working directory.
3. `src/regrid/cli.py:85-88` coerces `files("regrid").joinpath("data/parcel_fields.json")` via `Path(str(...))` instead of `importlib.resources.as_file(...)`, breaking `regrid fields` under zipimport/zipapp loaders (even though `regrid.catalog.load_catalog()` works).
4. `scripts/generate_skill_fields.py:41` and `scripts/generate_parcel_fields.py:108` omit `newline="\n"` when writing files and compare normalized text in `--check`, causing Windows runs to emit CRLF and silently break cross-platform ZIP byte-reproducibility (`scripts/build_claude_plugins.py` hashes raw bytes).

## Current state

- Relevant files:
  - `src/regrid/offline/fields.py` — `main()` (lines 82–99).
  - `src/regrid/offline/freshness.py` — `default_cache_path()` (lines 70–77).
  - `src/regrid/cli.py` — `_run_fields()` (lines 85–93).
  - `scripts/generate_skill_fields.py` (lines 28–43) & `scripts/generate_parcel_fields.py` (lines 97–109).
  - Synced skill copies `plugins/regrid-research/skills/property-research/scripts/{fields,freshness}.py` — regenerated ONLY via `scripts/sync_skill_helpers.py`.

Excerpts from `d891122`:

```python
# src/regrid/offline/fields.py:89-99
    if args.command == "explain":
        result: dict = explain(catalog, args.names)
    else:
        result = {"matches": search(catalog, args.term)}
    try:
        text = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False)
    except (ValueError, RecursionError) as exc:
        print(f"fields: {' '.join(str(exc).split()) or type(exc).__name__}", file=sys.stderr)
        return 1
    print(text)
    return 0
```

```python
# src/regrid/offline/freshness.py:70-77
def default_cache_path(env: Mapping[str, str] | None = None, os_name: str | None = None) -> Path:
    """Default verse cache: %LOCALAPPDATA% on Windows, else XDG_CACHE_HOME or ~/.cache."""
    env = os.environ if env is None else env
    if (os.name if os_name is None else os_name) == "nt":
        base = env.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    else:
        base = env.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "regrid" / "verse.json"
```

```python
# src/regrid/cli.py:85-93
def _run_fields(args: dict[str, Any]) -> None:
    catalog = parcel_fields.load_catalog(
        Path(str(files("regrid").joinpath("data/parcel_fields.json")))
    )
    if args["action"] == "explain":
        result: dict[str, Any] = parcel_fields.explain(catalog, args["names"])
    else:
        result = {"matches": parcel_fields.search(catalog, args["term"])}
    print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
```

```python
# scripts/generate_skill_fields.py:34-42
    current = target.read_text(encoding="utf-8") if target.exists() else None
    if current == text:
        return 0
    if args.check:
        print("fields.json is stale; run python scripts/generate_skill_fields.py")
        return 1
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
```

- Repo conventions:
  - Edit ONLY `src/regrid/offline/{fields,freshness}.py`, NEVER the skill copies; run `.venv/bin/python scripts/sync_skill_helpers.py` after editing.
  - Preserve `test_main_does_not_catch_oserror_from_json_dumps` in `tests/test_offline_fields.py:225`: `main()` must still let `OSError` from `json.dumps` propagate (only catch `(ValueError, RecursionError)`).
  - Note: in `default_cache_path(..., os_name="nt")` tested on POSIX, `Path("C:\\Users\\me\\AppData").is_absolute()` returns `False` on POSIX! Use `PureWindowsPath(candidate).is_absolute()` when `platform_name == "nt"` and `PurePosixPath(candidate).is_absolute()` otherwise so cross-platform unit tests work identically on macOS, Linux, and Windows!

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Sync offline helpers | `.venv/bin/python scripts/sync_skill_helpers.py` | exit 0 |
| Check generators | `.venv/bin/python scripts/generate_parcel_fields.py --check && .venv/bin/python scripts/generate_skill_fields.py --check` | exit 0 |
| Focused tests | `.venv/bin/python -m pytest tests/test_offline_fields.py tests/test_offline_freshness.py tests/test_cli_offline.py tests/test_parcel_fields.py tests/test_skill_helper_sync.py` | exit 0, all pass |
| Format & full check | `make format && make check` | exit 0 |

## Scope

**In scope** (the only files you should modify):
- `src/regrid/offline/fields.py`
- `src/regrid/offline/freshness.py`
- `plugins/regrid-research/skills/property-research/scripts/fields.py` (via `sync_skill_helpers.py` ONLY)
- `plugins/regrid-research/skills/property-research/scripts/freshness.py` (via `sync_skill_helpers.py` ONLY)
- `src/regrid/cli.py` (`_run_fields` + `as_file` import only)
- `scripts/generate_skill_fields.py`
- `scripts/generate_parcel_fields.py`
- `tests/test_offline_fields.py`
- `tests/test_offline_freshness.py`
- `tests/test_cli_offline.py`
- `tests/test_parcel_fields.py`

**Out of scope** (do NOT touch):
- `src/regrid/data/parcel_fields.json` and `src/regrid/parcel_fields.py` content — generated output must remain byte-identical on LF checkouts.

## Git workflow

- Branch: `advisor/009-offline-helpers-zipimport-and-lf-generators`
- Commit message style: Conventional Commits, e.g. `fix: harden offline search recursion, cache paths, zipimport resource loading, and LF codegen`
- Do NOT push or open a PR unless the operator instructed it.

## Steps

### Step 1: Move `explain()`/`search()` inside the `try/except (ValueError, RecursionError)` block in `src/regrid/offline/fields.py`

Edit `src/regrid/offline/fields.py:89-98`:

```python
    try:
        if args.command == "explain":
            result: dict = explain(catalog, args.names)
        else:
            result = {"matches": search(catalog, args.term)}
        text = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False)
    except (ValueError, RecursionError) as exc:
        print(f"fields: {' '.join(str(exc).split()) or type(exc).__name__}", file=sys.stderr)
        return 1
```

**Verify**: `.venv/bin/python -m pytest tests/test_offline_fields.py` → exit 0.

### Step 2: Ignore relative or blank `XDG_CACHE_HOME`/`LOCALAPPDATA` in `src/regrid/offline/freshness.py`

Import `PurePosixPath, PureWindowsPath` from `pathlib` at line 17. Update `default_cache_path()` (lines 70–77):

```python
def default_cache_path(env: Mapping[str, str] | None = None, os_name: str | None = None) -> Path:
    """Default verse cache: %LOCALAPPDATA% on Windows, else XDG_CACHE_HOME or ~/.cache."""
    env = os.environ if env is None else env
    platform_name = os.name if os_name is None else os_name
    if platform_name == "nt":
        candidate = (env.get("LOCALAPPDATA") or "").strip()
        valid = bool(candidate) and PureWindowsPath(candidate).is_absolute()
        base = candidate if valid else str(Path.home() / "AppData" / "Local")
    else:
        candidate = (env.get("XDG_CACHE_HOME") or "").strip()
        valid = bool(candidate) and PurePosixPath(candidate).is_absolute()
        base = candidate if valid else str(Path.home() / ".cache")
    return Path(base) / "regrid" / "verse.json"
```

Run `.venv/bin/python scripts/sync_skill_helpers.py`.

**Verify**: `.venv/bin/python scripts/sync_skill_helpers.py --check && .venv/bin/python -m pytest tests/test_offline_freshness.py tests/test_skill_helper_sync.py` → exit 0.

### Step 3: Use `importlib.resources.as_file` in `src/regrid/cli.py:_run_fields()`

Import `as_file` alongside `files` from `importlib.resources` in `src/regrid/cli.py`, and update `_run_fields` (lines 85–88):

```python
def _run_fields(args: dict[str, Any]) -> None:
    resource = files("regrid").joinpath("data/parcel_fields.json")
    with as_file(resource) as catalog_path:
        catalog = parcel_fields.load_catalog(catalog_path)
```

**Verify**: `.venv/bin/python -m pytest tests/test_cli_offline.py` → exit 0.

### Step 4: Enforce LF (`newline="\n"`) writes and raw-byte `--check` in both catalog generators (plus optional `root` param in `generate_parcel_fields.py`)

1. In `scripts/generate_skill_fields.py:34-41`: compare `target.read_bytes() == text.encode("utf-8")` when `target.exists()` and write with `target.write_text(text, encoding="utf-8", newline="\n")`.
2. In `scripts/generate_parcel_fields.py:97-109`: add optional `argv: list[str] | None = None, *, root: Path | None = None` (defaulting `root` to `Path(__file__).resolve().parents[1]`, matching `generate_skill_fields.py:28`), compare `target.read_bytes() == generated.encode("utf-8")` in `--check`, and write with `target.write_text(generated, encoding="utf-8", newline="\n")`.

**Verify**: `.venv/bin/python scripts/generate_parcel_fields.py --check && .venv/bin/python scripts/generate_skill_fields.py --check` → exit 0.

### Step 5: Add regression tests and run full check

Add tests per Test Plan below and run `make format && make check`.

**Verify**: `make check` → exit 0, all 20 modules >= 95% coverage, 0 mypy errors.

## Test plan

- `tests/test_offline_fields.py`:
  - Add `"search", "no-match"` (a term that does NOT match `entry["name"]`) to `test_deep_description_fails_cleanly_in_json_dumps` so `str(entry["description"])` hits `RecursionError` inside `search()` and exits `1` cleanly.
  - Assert `generate_skill_fields.main([], root=tmp_path)` writes LF bytes (`b"\r\n" not in target.read_bytes()`) and that CRLF-corrupted `fields.json` fails `--check` with exit `1`.
- `tests/test_offline_freshness.py`:
  - Test `default_cache_path` with relative (`"relative/cache"`), blank (`"   "`), and absolute paths on both `os_name="posix"` and `os_name="nt"` (`"C:\\Users\\test\\AppData\\Local"` accepted; `"relative\\cache"` and `"   "` fall back to home).
- `tests/test_cli_offline.py`:
  - Build a real zip archive in `tmp_path` containing `data/parcel_fields.json`, monkeypatch `cli.files` to return `zipfile.Path(archive)`, run `cli.main(["fields", "explain", "owner"])`, and assert exit `0` and valid JSON output.
- `tests/test_parcel_fields.py`:
  - Test `generate_parcel_fields.main(["--check"], root=tmp_path)` returns `1` on missing/stale/CRLF files and `generate_parcel_fields.main([], root=tmp_path)` writes LF-only `parcel_fields.py` that passes `--check`.
- Verification: `.venv/bin/python -m pytest tests/test_offline_fields.py tests/test_offline_freshness.py tests/test_cli_offline.py tests/test_parcel_fields.py tests/test_skill_helper_sync.py` → all pass.

## Done criteria

- [ ] `make check` exits 0
- [ ] `.venv/bin/python scripts/sync_skill_helpers.py --check` exits 0
- [ ] `.venv/bin/python scripts/generate_parcel_fields.py --check && .venv/bin/python scripts/generate_skill_fields.py --check` exits 0
- [ ] All 4 regression test groups pass
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row for Plan 009 updated

## STOP conditions

Stop and report back (do not improvise) if:
- Any excerpt in "Current state" does not match the live file.
- `generate_parcel_fields.py --check` or `generate_skill_fields.py --check` fails on the unmodified repo after switching to raw-byte comparison (would indicate existing CRLF bytes in git — report before modifying generated files).
- A step's verification fails twice after a reasonable fix attempt.

## Maintenance notes

- Note that `PureWindowsPath("C:/a").is_absolute()` is `True` while `PureWindowsPath("\\a").is_absolute()` is `False` (missing drive letter), matching Windows semantics; `PureWindowsPath("\\\\server\\share").is_absolute()` is `True` for UNC roots.
- Any future edits to `src/regrid/offline/*.py` always require running `scripts/sync_skill_helpers.py`.
