# Plan 011: Drop EOL Python 3.10 support, add active Python 3.14 to CI, and remove unused `build` dev dependency

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat d891122..HEAD -- pyproject.toml .github/workflows/ci.yml tests/test_ci_config.py tests/test_claude_plugins.py README.md AGENTS.md CONTRIBUTING.md`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P2
- **Effort**: S
- **Risk**: LOW
- **Depends on**: none
- **Category**: migration
- **Planned at**: commit `d891122`, 2026-11-29

## Why this matters

CPython 3.10 reached end-of-life on October 1, 2026 and no longer receives security fixes, while current active bugfix release Python 3.14 is untested in CI. Keeping Python 3.10 also forces `tests/test_claude_plugins.py:200-205` to rely on an undeclared transitive `tomli` import, and `pyproject.toml:28` still declares `"build>=1"` (`pypa/build`) in `[dependency-groups] dev` even though all packaging uses `uv build`.

## Current state

- Relevant files:
  - `pyproject.toml:9,28,52` — `requires-python = ">=3.10"`, `"build>=1"` in dev group, `[tool.mypy] python_version = "3.10"`.
  - `.github/workflows/ci.yml:17` — Ubuntu matrix `python: ['3.10', '3.12', '3.13']`.
  - `tests/test_ci_config.py:71-76` — asserts `versions == ["3.10", "3.12", "3.13"]`.
  - `tests/test_claude_plugins.py:200-205` — `_load_pyproject()` imports `tomli` when `tomllib` is missing.
  - Minimum-version mentions in `README.md:28,336`, `AGENTS.md:30,38`, `CONTRIBUTING.md:10`, `plugins/regrid-research/README.md:114`, and plugin references (`SKILL.md`, `batch.md`, `cli.md`, `map.md` — grep `"3.10"` before editing!).

Excerpts from `d891122`:

```toml
# pyproject.toml:9,23-30,51-53
requires-python = ">=3.10"
...
[dependency-groups]
dev = [
    "pytest>=8", "pytest-cov>=7",
    "ruff>=0.9",
    "mypy>=1.10",
    "build>=1",
    "jsonschema>=4,<5",
]
...
[tool.mypy]
python_version = "3.10"
check_untyped_defs = true
```

```python
# tests/test_claude_plugins.py:200-205
def _load_pyproject() -> dict:
    try:
        import tomllib
    except ModuleNotFoundError:
        import tomli as tomllib
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
```

- Repo conventions:
  - `SKILL.md` must stay under its 950-word cap (`tests/test_claude_plugins.py`; currently 803 words).
  - Do NOT bump SDK or plugin release versions here — record the minimum-Python bump under `## Unreleased` in `changelog.md` (note: dropping a Python minor version is a breaking/minor change for the next SDK release).
  - Confirm `build` is still unused across the entire repo (`git grep -n "pypa\|python -m build\|import build"`) before removing it.

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Find 3.10 mentions | `git grep -n "3\.10"` | inspect every match before editing |
| Focused tests | `.venv/bin/python -m pytest tests/test_ci_config.py tests/test_claude_plugins.py` | exit 0, all pass |
| Build check | `uv build` | exit 0 (produces wheel + allowlisted sdist without `pypa/build`) |
| Full check | `make format && make check` | exit 0 |

## Scope

**In scope** (the only files you should modify):
- `pyproject.toml`
- `.github/workflows/ci.yml`
- `tests/test_ci_config.py`
- `tests/test_claude_plugins.py`
- `README.md`, `AGENTS.md`, `CONTRIBUTING.md`, `changelog.md` (`## Unreleased`)
- Plugin docs mentioning `"3.10"` (`plugins/regrid-research/README.md`, `plugins/regrid-research/skills/property-research/SKILL.md`, `references/*.md` — only minimum-Python lines)

**Out of scope** (do NOT touch):
- Windows CI test list and CI caching — handled in Plan 012 (depends on this plan).
- `src/regrid/*.py` runtime syntax rewrites (no need to churn working code just to use 3.11+ syntax).

## Git workflow

- Branch: `advisor/011-drop-eol-python-310-and-unused-build-dep`
- Commit message style: Conventional Commits, e.g. `chore: require Python 3.11+, test 3.14 in CI, and remove unused build dev dep`
- Do NOT push or open a PR unless the operator instructed it.

## Steps

### Step 1: Update `pyproject.toml`

1. Change `requires-python = ">=3.10"` (line 9) to `requires-python = ">=3.11"`.
2. Remove `"build>=1",` from `[dependency-groups] dev` (line 28).
3. Change `[tool.mypy] python_version = "3.10"` (line 52) to `python_version = "3.11"`.

**Verify**: `make typecheck && uv build` → both exit 0 (clean `dist/` artifacts only if needed; `dist/` is gitignored).

### Step 2: Update `.github/workflows/ci.yml` and `tests/test_ci_config.py`

1. In `.github/workflows/ci.yml:17`: change `python: ['3.10', '3.12', '3.13']` to `python: ['3.11', '3.12', '3.13', '3.14']` (keep `3.12` as the lint/typecheck/build leg so `test_check_job_gates_lint_typecheck_and_build_to_python_312` remains valid).
2. In `tests/test_ci_config.py:76`: update expected versions to `["3.11", "3.12", "3.13", "3.14"]`.

**Verify**: `.venv/bin/python -m pytest tests/test_ci_config.py` → exit 0.

### Step 3: Simplify `tests/test_claude_plugins.py:_load_pyproject()`

Replace the `try/except ModuleNotFoundError: import tomli` block at `tests/test_claude_plugins.py:200-205` with direct `import tomllib` (stdlib since Python 3.11).

**Verify**: `.venv/bin/python -m pytest tests/test_claude_plugins.py` → exit 0.

### Step 4: Update Python minimum-version docs and `changelog.md`

Run `git grep -n "3\.10"` and update active docs (`README.md`, `AGENTS.md`, `CONTRIBUTING.md`, `plugins/regrid-research/README.md`, and skill docs) from `3.10` to `3.11` (leave historical entries in `changelog.md` and `plugins/regrid-research/evals/results/*` untouched!). Add a bullet under `## Unreleased` in `changelog.md` noting the Python 3.11+ minimum and removal of `build`.

**Verify**: `make format && make check && .venv/bin/python -O plugins/regrid-research/evals/run.py validate --suite all` → all exit 0.

## Test plan

- Existing `tests/test_ci_config.py` asserts exact CI matrix `["3.11", "3.12", "3.13", "3.14"]`.
- Existing `tests/test_claude_plugins.py` exercises `tomllib` directly and validates `SKILL.md` word cap + allowlist.
- Note: actual Python `3.11` and `3.14` test execution is verified on GitHub Actions CI when the PR opens (local `.venv` runs Python 3.12).

## Done criteria

- [ ] `pyproject.toml` has `requires-python = ">=3.11"`, `mypy.python_version = "3.11"`, and no `"build>=1"`
- [ ] `.github/workflows/ci.yml` and `tests/test_ci_config.py` test `["3.11", "3.12", "3.13", "3.14"]`
- [ ] `git grep -n "tomli"` returns zero matches
- [ ] `make check` exits 0
- [ ] `plans/README.md` status row for Plan 011 updated

## STOP conditions

Stop and report back (do not improvise) if:
- `git grep -n "import build\|-m build"` finds an active caller of `pypa/build`.
- Any test or third-party dependency fails on Python 3.14 in CI (if executing with CI access, report exact failure rather than removing 3.14 silently).
- Any historical eval result file or past changelog release entry would need modification (never edit historical records).

## Maintenance notes

- Plan 012 builds directly on `.github/workflows/ci.yml` and `tests/test_ci_config.py`.
- When cutting the next SDK release after this lands, bump the minor version (`0.6.0`) per SemVer for dropping Python 3.10.
