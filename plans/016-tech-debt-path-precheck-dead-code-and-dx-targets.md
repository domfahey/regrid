# Plan 016: Consolidate output-path prechecks, remove dead code & lockstep allowlist drift, harden brittle plugin tests, and add DX `Makefile` targets

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat d891122..HEAD -- src/regrid/offline/map.py src/regrid/offline/fields.py src/regrid/cli.py src/regrid/endpoints.py scripts/generate_parcel_fields.py src/regrid/parcel_fields.py plugins/regrid-research/evals/discovery.py Makefile README.md CONTRIBUTING.md AGENTS.md tests/test_claude_plugins.py tests/test_cli_docs.py tests/test_offline_fields.py tests/test_regrid_map.py`
> Note: Plans `005`, `006`, `009`, and `011` touch overlapping files (`map.py`, `fields.py`, `cli.py`, `generate_parcel_fields.py`, `AGENTS.md`). Re-read those live sections after earlier plans land and compare against "Current state"; treat unexpected structural divergence as a STOP condition.

## Status

- **Priority**: P3
- **Effort**: M
- **Risk**: LOW
- **Depends on**: `plans/005-workflow-and-map-correctness-hardening.md`, `plans/006-eval-packet-and-plugin-builder-path-hardening.md`, `plans/009-offline-helpers-zipimport-and-lf-generators.md`, `plans/011-drop-eol-python-310-and-unused-build-dep.md`
- **Category**: tech-debt
- **Planned at**: commit `d891122`, 2026-11-29

## Why this matters

Small accumulations of duplication, dead code, brittle tests, and missing `Makefile` shortcuts slow down routine maintenance and create subtle drift:
1. **Four copies of output-path precheck logic** (`src/regrid/cli.py:151-177`, `src/regrid/cli.py:903-912`, `src/regrid/offline/map.py:652-659`, `src/regrid/offline/map.py:794-821`) independently check empty paths, parent directories, directory collisions, `same_file_key` overlaps, and `--replace` / `os.path.lexists`, with inconsistent behavior (`map.render()` defers the `lexists` check until `_write_atomic` after parsing/pruning/rendering the entire response; `_address_map` interpolates the raw target path into errors whereas `tile`/`map`/`export` use `parcel_map.EXISTS`).
2. **Dead code and unnecessary import-time I/O**:
   - `src/regrid/endpoints.py:107-108` (`_parcel_options(country)`) has zero callers in `src/` (only `tests/test_cli_docs.py:242,261`).
   - `src/regrid/offline/fields.py:27-30` calls `default_catalog()` (`Path.is_file()`) on module import to populate `DEFAULT_CATALOG`, which has zero callers in `src/` (only `tests/test_offline_fields.py:148,257`).
   - `src/regrid/offline/map.py:93` keeps a redundant private alias `_parse_finite = parse_finite`.
   - `scripts/generate_parcel_fields.py:46-47` / `src/regrid/parcel_fields.py:39-40` contains an unreachable `if parsed.tzinfo is None or parsed.utcoffset() is None:` branch because `offset` is always `"+00:00"` or `hours + ":" + (minutes or "00")`.
3. **Lockstep 17-item `ALLOWLIST` duplication**: `plugins/regrid-research/evals/discovery.py:17-35` hardcodes every file under `skills/property-research/` manually instead of mirroring `scripts/build_claude_plugins.py`'s dynamic `references/*.{md,json}` + helper-script discovery, so adding any reference file breaks discovery staging until edited in two places.
4. **Brittle test assertions in `tests/test_claude_plugins.py`**: `test_versions` (`:208-216`) hardcodes `"0.9.8"` and `"0.5.1"`, forcing test edits on every version bump; lines `:465` and `:562` assert exact `\n` markdown line-wrap positions; line `:615` slices `batch.split("An explicit refresh")[1][:600]` by character count.
5. **Missing `Makefile` DX targets**: Contributors must memorize four `.venv/bin/python scripts/...` / `plugins/...` incantations documented in `README.md:88-91` and `AGENTS.md` instead of running `make sync`, `make generate`, `make plugin-build`, and `make eval-validate`.

## Current state

- Relevant files:
  - `src/regrid/offline/map.py` — stdlib-only map/export helper (also synced to `plugins/regrid-research/skills/property-research/scripts/map.py`); imported by `src/regrid/cli.py` as `parcel_map`.
  - `src/regrid/cli.py` — `_address_map()` (`:148-178`) and `main()` output-path precheck (`:902-913`).
  - `src/regrid/endpoints.py` — `_parcel_options_for_prefix` (`:103-104`) and unused `_parcel_options` (`:107-108`).
  - `src/regrid/offline/fields.py` — import-time `DEFAULT_CATALOG` (`:27-30`).
  - `scripts/generate_parcel_fields.py` & generated `src/regrid/parcel_fields.py` — unreachable `tzinfo` guard in `_timestamp_string()`.
  - `plugins/regrid-research/evals/discovery.py` — hardcoded 17-entry `ALLOWLIST` (`:17-35`).
  - `tests/test_claude_plugins.py` — brittle version/wrap/slice assertions (`:208-216`, `:465`, `:562`, `:615`).
  - `tests/test_cli_docs.py` (`:242-265`), `tests/test_offline_fields.py` (`:147-150`, `:251-261`), `tests/test_regrid_map.py` (`:551`).
  - `Makefile` (`:1-45`), `README.md` (`:80-95`), `CONTRIBUTING.md` (`:34-41`), `AGENTS.md`.

Excerpts from `d891122`:

```python
# src/regrid/cli.py:151-177
    if not args["output"]:
        raise ValueError("Output path cannot be empty")
    output = Path(args["output"])
    if output.is_dir():
        raise ValueError(f"{output} is a directory")
    if args["save_response"] is not None:
        if not args["save_response"]:
            raise ValueError("Output path cannot be empty")
        response_path = Path(args["save_response"])
    else:
        response_path = output.with_suffix(".json")
    neighbours_path = (
        output.with_name(f"{output.stem}.neighbours.json") if args["neighbours"] else None
    )
    replace = args["replace"]
    targets = [response_path, output] + ([neighbours_path] if neighbours_path is not None else [])
    if len({parcel_map.same_file_key(target) for target in targets}) != len(targets):
        raise ValueError("Saved response and map output must be different files")
    for target in targets:
        if not target.parent.is_dir():
            raise ValueError("Output directory does not exist")
    for target in targets:
        if target.is_dir():
            raise ValueError(f"{target} is a directory")
    for target in targets:
        if not replace and os.path.lexists(target):
            raise ValueError(f"{target} exists; pass --replace to overwrite it")
```

```python
# src/regrid/cli.py:903-912
        if output is not None:
            if not output:
                raise parcel_map.MapError("Output path cannot be empty")
            output_path = Path(output)
            if not output_path.parent.is_dir():
                raise parcel_map.MapError("Output directory does not exist")
            if output_path.is_dir():
                raise parcel_map.MapError("Output path is a directory")
            if not replace and os.path.lexists(output_path):
                raise parcel_map.MapError(parcel_map.EXISTS)
```

```python
# src/regrid/offline/map.py:93, 652-660, 794-821
_parse_finite = parse_finite
...
    if same_file_key(output_path) == same_file_key(response_path):
        raise MapError("Output must not be the response file")
    if neighbours_path is not None and same_file_key(output_path) == same_file_key(neighbours_path):
        raise MapError("Output must not be the neighbours file")
    if not Path(output_path).parent.is_dir():
        raise MapError("Output directory does not exist")
    if Path(output_path).is_dir():
        raise MapError("Output path is a directory")
...
    targets = [Path(p) for p in (csv_path, geojson_path) if p is not None]
    if len({same_file_key(target) for target in targets}) != len(targets):
        raise MapError("CSV and GeoJSON outputs must be different files")
    for target in targets:
        if not target.parent.is_dir():
            raise MapError("Output directory does not exist")
        if target.is_dir():
            raise MapError("Output path is a directory")
        if same_file_key(target) == same_file_key(response_path):
            raise MapError("Output must not be the response file")
...
    if not replace:
        for target in targets:
            if os.path.lexists(target):
                raise MapError(EXISTS)
```

```python
# src/regrid/endpoints.py:103-109
def _parcel_options_for_prefix(prefix: str) -> set[str]:
    return _COMMON | (_PREMIUM if not prefix else set())


def _parcel_options(country: str) -> set[str]:
    return _parcel_options_for_prefix(_country(country))
```

```python
# src/regrid/offline/fields.py:27-30
try:
    DEFAULT_CATALOG = default_catalog()
except FileNotFoundError:
    DEFAULT_CATALOG = Path(__file__).resolve().parent.parent / "references" / "fields.json"
```

```python
# scripts/generate_parcel_fields.py:44-48
    offset = "+00:00" if zulu else hours + ":" + (minutes or "00")
    parsed = datetime.fromisoformat(base + offset)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Expected a timestamp with time zone")
    return value
```

```python
# tests/test_claude_plugins.py:208-216, 465, 562, 614-616
def test_versions():
    assert (
        json.loads((PLUGIN / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))["version"]
        == "0.9.8"
    )
    assert regrid.__version__ == "0.5.1"
    pyproject = _load_pyproject()
    assert pyproject["project"]["version"] == regrid.__version__
...
    assert "with the actual\n  outcome" in batch and "uncertain" in batch
...
    assert "elsewhere it is\nthe property-research skill folder" in text
...
    assert "refresh" in batch.split("## Resume")[1] and (
        "authorized_retry=True" in batch.split("An explicit refresh")[1][:600]
    )
```

- Repo conventions:
  - `src/regrid/offline/*.py` MUST remain standard-library-only and never import `regrid`.
  - Edit ONLY `src/regrid/offline/` (never `plugins/regrid-research/skills/property-research/scripts/` directly) and run `.venv/bin/python scripts/sync_skill_helpers.py`.
  - After editing `scripts/generate_parcel_fields.py`, run `.venv/bin/python scripts/generate_parcel_fields.py` to regenerate `src/regrid/parcel_fields.py`.
  - Every module in `src/regrid/` must retain >= 95% combined line and branch coverage (`make check`).
  - Keep CLI error messages backwards-compatible with existing tests (check `tests/test_cli_address_map.py`, `tests/test_cli.py`, `tests/test_regrid_map.py`, `tests/test_cli_offline.py` before altering any message string).

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Sync offline helpers | `.venv/bin/python scripts/sync_skill_helpers.py` | exit 0 |
| Regenerate parcel fields | `.venv/bin/python scripts/generate_parcel_fields.py` | exit 0 |
| Focused tests | `.venv/bin/python -m pytest tests/test_regrid_map.py tests/test_cli_offline.py tests/test_cli_address_map.py tests/test_cli.py tests/test_cli_docs.py tests/test_offline_fields.py tests/test_claude_plugins.py tests/test_regrid_discovery.py tests/test_skill_helper_sync.py` | exit 0, all pass |
| Format & full check | `make format && make check` | exit 0 |
| Validate evals & plugin build | `make eval-validate && make plugin-build` (after Step 6) | exit 0 |

## Scope

**In scope** (the only files you should modify):
- `src/regrid/offline/map.py`
- `src/regrid/offline/fields.py`
- `plugins/regrid-research/skills/property-research/scripts/map.py` (via `sync_skill_helpers.py` ONLY)
- `plugins/regrid-research/skills/property-research/scripts/fields.py` (via `sync_skill_helpers.py` ONLY)
- `src/regrid/cli.py`
- `src/regrid/endpoints.py`
- `scripts/generate_parcel_fields.py`
- `src/regrid/parcel_fields.py` (via `generate_parcel_fields.py` ONLY)
- `plugins/regrid-research/evals/discovery.py`
- `Makefile`
- `README.md`
- `CONTRIBUTING.md`
- `AGENTS.md`
- `tests/test_regrid_map.py`
- `tests/test_cli_docs.py`
- `tests/test_offline_fields.py`
- `tests/test_claude_plugins.py`
- `tests/test_regrid_discovery.py`

**Out of scope** (do NOT touch):
- `src/regrid/live.py` and `src/regrid/live_full.py` — do not refactor their option dictionaries in this plan (keeps diff focused and avoids churn in 100%-covered live smoke helpers).
- Splitting `src/regrid/offline/map.py` into multiple modules — it must remain a single self-contained stdlib file for standalone skill execution under `python -I`.
- Splitting `src/regrid/cli.py` paging — deferred to `plans/017-spike-sdk-bounded-pager-and-typed-parity.md`.
- Refactoring shared `importlib` test loaders across unrelated test files — keep test edits scoped to the files listed above.

## Git workflow

- Branch: `advisor/016-tech-debt-and-dx-polish`
- Commit per logical step using Conventional Commits (e.g., `refactor: centralize output-path precheck in offline map helper`, `chore: remove dead helpers and unreachable timestamp guard`, `test: remove brittle version and wrap assertions in plugin tests`, `chore: add sync, generate, plugin-build, and eval-validate make targets`).
- Do NOT push or open a PR unless instructed.

## Steps

### Step 1: Extract a shared output-path precheck helper in `src/regrid/offline/map.py`

1. First search `tests/test_regrid_map.py`, `tests/test_cli_offline.py`, `tests/test_cli_address_map.py`, and `tests/test_cli.py` for assertions on `"is a directory"`, `"Output directory does not exist"`, `"must not be"`, `"must be different files"`, and `"exists; pass --replace"`.
2. In `src/regrid/offline/map.py`, add a stdlib-only helper:
   ```python
   def check_output_path(
       target: Path | str,
       *,
       replace: bool = False,
       check_exists: bool = True,
       empty_error: str = "Output path cannot be empty",
       dir_error: str = "Output path is a directory",
       exists_error: str = EXISTS,
   ) -> Path:
       if isinstance(target, str) and not target:
           raise MapError(empty_error)
       path = Path(target)
       if not path.parent.is_dir():
           raise MapError("Output directory does not exist")
       if path.is_dir():
           raise MapError(dir_error)
       if check_exists and not replace and os.path.lexists(path):
           raise MapError(exists_error)
       return path
   ```
   (Verify whether `render()` and `export()` tests expect invalid JSON / outside-US validation errors to precede `EXISTS` when an output file already exists — inspect `tests/test_regrid_map.py`! Keep `check_exists=False` before input loading if any test expects input errors first, or `check_exists=True` in `render()`/`export()` if no test conflicts; document the order in a one-line comment.)
3. Update `render()` (`map.py:652-660`), `export()` (`map.py:794-821`), `cli.py:main()` (`:903-912`), and `cli.py:_address_map()` (`:151-177`) to call `parcel_map.check_output_path(...)`, preserving exact existing error types (`ValueError` in `_address_map` or catching/converting `MapError` if `_address_map` tests assert `ValueError`) and existing error messages (`f"{target} is a directory"` / `f"{target} exists; pass --replace to overwrite it"` if asserted by `test_cli_address_map.py`, or unified messages if tests only check substrings).
4. In `src/regrid/offline/map.py`, remove the redundant alias `_parse_finite = parse_finite` (`:93`), replace internal calls at `:229` and `:316` with `parse_finite(...)`, and update `tests/test_regrid_map.py:551` to call `parcel_map.parse_finite("abc")`.
5. Run `.venv/bin/python scripts/sync_skill_helpers.py`.

**Verify**: `.venv/bin/python -m pytest tests/test_regrid_map.py tests/test_cli_offline.py tests/test_cli_address_map.py tests/test_cli.py tests/test_skill_helper_sync.py` → exit 0, all pass.

### Step 2: Remove dead `_parcel_options`, lazy-load `DEFAULT_CATALOG`, and drop unreachable `tzinfo` guard

1. In `src/regrid/endpoints.py:107-108`, delete `_parcel_options(country: str)`.
2. In `tests/test_cli_docs.py:242,250,261,265`, import `_parcel_options_for_prefix` from `regrid.endpoints` and call `_parcel_options_for_prefix("")` instead of `_parcel_options("us")`.
3. In `src/regrid/offline/fields.py:27-30`, remove the top-level `DEFAULT_CATALOG` filesystem probe on import. Replace with a module-level `__getattr__(name: str) -> Path` that resolves `DEFAULT_CATALOG` lazily if accessed (preserving backwards compatibility for external callers and `tests/test_offline_fields.py:148,257`, while avoiding `Path.is_file()` during normal `import regrid.offline.fields`), OR remove `DEFAULT_CATALOG` only if no other file references it (verify with `grep -rn DEFAULT_CATALOG src/ tests/ plugins/ scripts/`). Prefer `__getattr__` lazy resolution so `fields.DEFAULT_CATALOG` keeps working without import-time I/O; add a test confirming `import` does not call `default_catalog()` until accessed. Sync with `.venv/bin/python scripts/sync_skill_helpers.py`.
4. In `scripts/generate_parcel_fields.py:45-48`, remove the unreachable `if parsed.tzinfo is None or parsed.utcoffset() is None:` check (just call `datetime.fromisoformat(base + offset)` to validate calendar/time/offset range and return `value`). Regenerate with `.venv/bin/python scripts/generate_parcel_fields.py`.

**Verify**: `.venv/bin/python -m pytest tests/test_cli_docs.py tests/test_offline_fields.py tests/test_parcel_fields.py tests/test_skill_helper_sync.py` → exit 0, all pass, and `.venv/bin/python scripts/generate_parcel_fields.py --check` → exit 0.

### Step 3: Derive `discovery.py` skill files dynamically instead of maintaining a hardcoded 17-item `ALLOWLIST`

1. Read `plugins/regrid-research/evals/discovery.py` in full and `tests/test_regrid_discovery.py` to see every reference to `ALLOWLIST`.
2. Replace the static 17-entry `ALLOWLIST` tuple with a function `skill_allowlist(skill_root: Path = SKILL) -> tuple[str, ...]` that derives the packaged files using the exact same rules as `scripts/build_claude_plugins.py` (including Plan 006's symlink and nested-secret exclusions):
   - `"SKILL.md"`
   - sorted `references/*.md` and `references/*.json` (recursively via `rglob`, skipping hidden/dotfile parts and `credentials*`/`secrets*` path segments, rejecting symlinks)
   - `("scripts/workflow.py", "scripts/map.py", "scripts/fields.py", "scripts/freshness.py")`
3. Keep `ALLOWLIST: tuple[str, ...] = skill_allowlist()` as a module attribute if `tests/test_regrid_discovery.py` or `tests/test_claude_plugins.py` imports `discovery.ALLOWLIST` directly — that way existing tests verifying `set(discovery.ALLOWLIST) == packaged_skill_files` keep passing automatically while new reference files no longer require manual lockstep edits.

**Verify**: `.venv/bin/python -m pytest tests/test_regrid_discovery.py tests/test_claude_plugins.py` → exit 0, all pass.

### Step 4: Replace brittle version, line-wrap, and character-slice assertions in `tests/test_claude_plugins.py`

1. Update `test_versions()` (`tests/test_claude_plugins.py:208-216`):
   - Assert `plugin.json["version"]` matches `r"^\d+\.\d+\.\d+$"` AND equals the version in the latest `evals/results/map-hosts-<version>.json` file (or matches `plugin.json` against the expected `map-hosts-{version}.json` existence check).
   - Assert `regrid.__version__` matches `r"^\d+\.\d+\.\d+$"` AND equals `pyproject["project"]["version"]`.
   - Remove the hardcoded `"0.9.8"` and `"0.5.1"` literals.
2. Update line `:465`: normalize whitespace (`" ".join(batch.split())`) before asserting `"with the actual outcome"`.
3. Update line `:562`: normalize whitespace (`" ".join(text.split())`) before asserting `"elsewhere it is the property-research skill folder"`.
4. Update line `:614-616`: instead of `batch.split("An explicit refresh")[1][:600]`, extract the `## Resume` section up to the next `## ` heading (or end of file) and assert `"An explicit refresh"` and `"authorized_retry=True"` appear in that section (and in the expected order: `"authorized_retry=True"` after `"An explicit refresh"`).

**Verify**: `.venv/bin/python -m pytest tests/test_claude_plugins.py` → exit 0, all pass.

### Step 5: Add `sync`, `generate`, `plugin-build`, and `eval-validate` targets to `Makefile` and document them

1. In `Makefile`, add four `.PHONY` targets (all using `$(PYTHON)` so `PYTHON=...` overrides work everywhere) and add matching lines to `help:`:
   ```makefile
   sync:
   	$(PYTHON) scripts/sync_skill_helpers.py

   generate:
   	$(PYTHON) scripts/generate_parcel_fields.py
   	$(PYTHON) scripts/generate_skill_fields.py

   plugin-build:
   	$(PYTHON) scripts/build_claude_plugins.py

   eval-validate:
   	$(PYTHON) plugins/regrid-research/evals/run.py validate --suite all
   ```
2. Update `README.md` (the commands table around lines `80-92`), `CONTRIBUTING.md` (`:34-41`), and `AGENTS.md` (Build/Plugin sections) to mention the new `make` shortcuts alongside the existing script descriptions (keep existing script paths visible because `--check` flags remain useful directly).

**Verify**: `make help && make sync && make generate && make eval-validate && make plugin-build` → exit 0 (note: clean up or confirm `dist/*.zip` stays untracked/ignored by `.gitignore` — check `git status`).

### Step 6: Full verification

**Verify**: `make format && make check && make eval-validate && .venv/bin/python scripts/sync_skill_helpers.py --check && .venv/bin/python scripts/generate_parcel_fields.py --check && .venv/bin/python scripts/generate_skill_fields.py --check` → exit 0, >= 95% coverage on every module in `src/regrid/`.

## Test plan

- `tests/test_regrid_map.py`: update `_parse_finite` reference to `parse_finite`; add direct unit tests for `check_output_path` covering empty string, missing parent dir, directory target, existing file with `replace=False` vs `replace=True`, and `check_exists=False`.
- `tests/test_offline_fields.py`: verify importing `fields` in a fresh load does not probe the filesystem until `DEFAULT_CATALOG` is accessed, and that `fields.DEFAULT_CATALOG` still returns the expected `Path` (and raises `AttributeError` for unknown attributes).
- `tests/test_cli_docs.py`: migrate from deleted `_parcel_options` to `_parcel_options_for_prefix("")`.
- `tests/test_regrid_discovery.py`: test that `skill_allowlist(tmp_skill)` dynamically picks up an added `references/extra.md` and ignores dotfiles / `secrets.md`.
- `tests/test_claude_plugins.py`: verify `test_versions` passes without hardcoded version pins and rewritten wrap/section assertions pass.
- Verification: `make check && make eval-validate` → all pass, >= 95% per-module coverage.

## Done criteria

- [ ] `src/regrid/offline/map.py` exports `check_output_path` and `render()`, `export()`, `cli.py:_address_map()`, and `cli.py:main()` reuse it
- [ ] `src/regrid/offline/map.py` and `src/regrid/offline/fields.py` are synced to `plugins/regrid-research/skills/property-research/scripts/` (`sync_skill_helpers.py --check` exits 0)
- [ ] `_parcel_options` and `_parse_finite` are removed; `DEFAULT_CATALOG` is lazy via `__getattr__`; unreachable `tzinfo` branch removed and `parcel_fields.py` regenerated
- [ ] `plugins/regrid-research/evals/discovery.py` computes `ALLOWLIST` dynamically from the skill directory
- [ ] `tests/test_claude_plugins.py` has no hardcoded `"0.9.8"` / `"0.5.1"` version assertions, no `\n` wrap assertions, and no `[:600]` slice
- [ ] `Makefile` defines `sync`, `generate`, `plugin-build`, and `eval-validate` using `$(PYTHON)`
- [ ] `make check` and `make eval-validate` exit 0
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report back (do not improvise) if:
- Any test in `tests/test_regrid_map.py`, `tests/test_cli_offline.py`, or `tests/test_cli_address_map.py` fails due to an error-precedence conflict when consolidating `check_output_path` and cannot be cleanly preserved with `check_exists=False` or message parameters.
- Removing `DEFAULT_CATALOG` eager initialization breaks `python -m mypy` or `tests/test_offline_fields.py` in a way `__getattr__` does not cleanly satisfy.
- `discovery.skill_allowlist()` disagrees with `scripts/build_claude_plugins.py` on any file in `plugins/regrid-research/skills/property-research/`.
- `make check` reports any module in `src/regrid/` below 95% combined coverage after refactoring.
- A step's verification fails twice after a reasonable fix attempt.

## Maintenance notes

- `src/regrid/offline/map.py:check_output_path` is now the single validation contract for CLI/offline output files; any future output-writing command (e.g., a new export format) should reuse it instead of re-implementing `lexists` / `is_dir` / parent checks.
- Note that `make plugin-build` writes ZIP files into ignored `dist/`; never commit `dist/`.
- Reviewers should check that `test_versions` still verifies both semver format and cross-file agreement (`pyproject.toml == regrid.__version__`, `plugin.json` matches `map-hosts-<version>.json`) even without hardcoded literals.
