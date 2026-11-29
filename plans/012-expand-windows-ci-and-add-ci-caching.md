# Plan 012: Expand Windows CI to all non-e2e tests and add CI dependency caching with SHA-pinned `setup-uv`

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat d891122..HEAD -- .github/workflows/ci.yml tests/test_ci_config.py tests/test_cli_address_map.py AGENTS.md`
> If any in-scope file changed since this plan was written (note Plan 011 edits `.github/workflows/ci.yml`, `tests/test_ci_config.py`, and `AGENTS.md`), compare the "Current state" excerpts against the live code before proceeding; on an unexpected mismatch, treat it as a STOP condition.

## Status

- **Priority**: P2
- **Effort**: S
- **Risk**: LOW
- **Depends on**: `plans/011-drop-eol-python-310-and-unused-build-dep.md`
- **Category**: dx
- **Planned at**: commit `d891122`, 2026-11-29

## Why this matters

Two CI gaps slow every PR and leave Windows regressions undetected:
1. `.github/workflows/ci.yml:44-57` runs only 12 hardcoded test files on `windows-latest`, skipping 28 of 40 mocked test files — including `test_cli.py`, `test_cli_address_map.py` (which already have Windows `skipif` markers!), `test_cli_paging.py`, `test_cli_edge_cases.py`, `test_module_coverage.py`, and the entire SDK suite — while duplicating that 12-file list across `ci.yml`, `tests/test_ci_config.py`, and `AGENTS.md`.
2. All four CI jobs run `python -m pip install uv==0.13.9` and `uv sync --group dev` from cold caches on every push/PR, and `.github/dependabot.yml` cannot update a `uv==...` version hardcoded inside a shell `run:` string.

## Current state

- Relevant files:
  - `.github/workflows/ci.yml` — `check` (lines 11–33) and `windows` (lines 34–57) jobs.
  - `.github/dependabot.yml` — tracks `github-actions` and `pip` monthly.
  - `tests/test_ci_config.py` — asserts pinned `pip install uv==X.Y.Z` (lines 64–68) and the 12-file Windows allowlist (lines 9–22, 95–109).
  - `tests/test_cli_address_map.py` — contains ~14 `.read_text()` / `.write_text()` calls without explicit `encoding="utf-8"` (default Windows locale is cp1252, which can fail on Unicode em dashes/symbols!).
  - `AGENTS.md:38` — documents the Windows CI test subset.

Excerpts from `d891122`:

```yaml
# .github/workflows/ci.yml:20-24,39-57
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0
        with:
          python-version: ${{ matrix.python }}
      - run: python -m pip install uv==0.13.9
      - run: make install
...
      - run: python -m pip install uv==0.13.9
      - run: uv sync --group dev
      - run: >-
          uv run pytest
          tests/test_regrid_map.py
          ...
```

- Repo conventions:
  - All GitHub Actions in `.github/workflows/ci.yml` MUST be pinned to full 40-char commit SHAs with a trailing `# vX.Y.Z` comment (matching `actions/checkout@3d3c42e...` and `actions/setup-python@6d4fd22...`).
  - Mark POSIX-only test assertions with `@pytest.mark.skipif(os.name == "nt", reason=...)`.
  - Keep `uv.lock` untracked (`README.md:40`); cache keys must hash `pyproject.toml`, NOT `uv.lock`.

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| CI config tests | `.venv/bin/python -m pytest tests/test_ci_config.py` | exit 0, all pass |
| CLI tests | `.venv/bin/python -m pytest tests/test_cli_address_map.py tests/test_cli.py tests/test_cli_edge_cases.py` | exit 0, all pass |
| Format & full check | `make format && make check` | exit 0 |

## Scope

**In scope** (the only files you should modify):
- `.github/workflows/ci.yml`
- `tests/test_ci_config.py`
- `tests/test_cli_address_map.py` (add explicit `encoding="utf-8"` on `.read_text()`/`.write_text()` calls and normalize `sys.platform == "win32"` -> `os.name == "nt"` if needed)
- `AGENTS.md` (update line 38 Windows CI description)

**Out of scope** (do NOT touch):
- `src/regrid/*.py` — unless a verified Windows CI run exposes a real Windows bug (in which case STOP and report!).
- `.github/dependabot.yml` — already tracks `github-actions` monthly, so a SHA-pinned `astral-sh/setup-uv` action gets automatic updates.

## Git workflow

- Branch: `advisor/012-expand-windows-ci-and-add-ci-caching`
- Commit message style: Conventional Commits, e.g. `ci: run full non-e2e suite on Windows and enable uv dependency caching`
- Do NOT push or open a PR unless the operator instructed it.

## Steps

### Step 1: Add explicit `encoding="utf-8"` in `tests/test_cli_address_map.py`

Inspect every `.read_text(` and `.write_text(` call in `tests/test_cli_address_map.py` (and grep `tests/test_cli*.py` for any `.read_text()`/`.write_text()` lacking `encoding=` when handling non-ASCII text) and pass `encoding="utf-8"` so Windows cp1252 defaults cannot corrupt UTF-8 fixtures or HTML output.

**Verify**: `.venv/bin/python -m pytest tests/test_cli_address_map.py` → exit 0.

### Step 2: Update `.github/workflows/ci.yml` for SHA-pinned `astral-sh/setup-uv` caching and full non-e2e Windows testing

1. Resolve the exact release tag and 40-char commit SHA for `astral-sh/setup-uv` (e.g. via `gh api repos/astral-sh/setup-uv/releases/latest` + `git/ref/tags/<tag>` if network/gh is available; if unavailable, STOP and ask the operator for the SHA rather than guessing!).
2. In both `check` and `windows` jobs, replace `run: python -m pip install uv==0.13.9` with:

```yaml
      - uses: astral-sh/setup-uv@<40-char-sha> # v<X.Y.Z>
        with:
          version: "0.13.9"
          enable-cache: true
          cache-dependency-glob: pyproject.toml
```

3. In the `windows` job, replace the 12-file `uv run pytest ...` command with:

```yaml
      - run: uv run pytest -m "not e2e"
```

**Verify**: Inspect `.github/workflows/ci.yml` — every `uses:` is pinned to a 40-char SHA, `version: "0.13.9"` is explicitly set, and `windows` runs `uv run pytest -m "not e2e"`.

### Step 3: Update `tests/test_ci_config.py` and `AGENTS.md`

1. Update `tests/test_ci_config.py`:
   - Replace `test_pip_install_uv_pins_exact_version` with a test asserting both `check` and `windows` jobs use SHA-pinned `astral-sh/setup-uv@<40-hex>` with exact `version: "X.Y.Z"` and `enable-cache: true`.
   - Replace `WINDOWS_TESTS` allowlist tests with a test asserting the `windows` job runs `uv run pytest -m "not e2e"`.
2. Update `AGENTS.md:38` to state that Windows Python 3.12 runs the full mocked non-e2e suite (`pytest -m "not e2e"`).

**Verify**: `make format && make check` → exit 0, all tests pass.

## Test plan

- `tests/test_ci_config.py`: asserts SHA-pinned `astral-sh/setup-uv` with exact `version`, `enable-cache: true`, `cache-dependency-glob: pyproject.toml`, and `windows` job running `uv run pytest -m "not e2e"`.
- Full Windows runtime validation happens on the PR's `windows-latest` GitHub Actions runner; note explicitly in PR description that Windows execution was verified by CI (not locally on macOS/Linux).

## Done criteria

- [ ] `.github/workflows/ci.yml` uses SHA-pinned `astral-sh/setup-uv` with `enable-cache: true` and `cache-dependency-glob: pyproject.toml`
- [ ] `windows` job runs `uv run pytest -m "not e2e"`
- [ ] `tests/test_ci_config.py` updated and passes
- [ ] `make check` exits 0
- [ ] `plans/README.md` status row for Plan 012 updated

## STOP conditions

Stop and report back (do not improvise) if:
- You cannot verify the exact 40-char commit SHA of `astral-sh/setup-uv` from an authoritative source (never fabricate a commit SHA!).
- Running the expanded suite on `windows-latest` CI fails inside `src/regrid/` (report the exact failing test and traceback; do not skip or weaken assertions to force green).
- A step's verification fails twice after a reasonable fix attempt.

## Maintenance notes

- Dependabot (`package-ecosystem: github-actions`) will now automatically propose updates to `astral-sh/setup-uv`! Note that `version: "0.13.9"` inside `with:` stays explicitly pinned until updated intentionally.
- Watch `tests/test_cli_edge_cases.py:36` (deep-nesting JSON test) on the first `windows-latest` CI run in case Windows' default C-stack depth needs a documented bound adjustment (without weakening coverage).
