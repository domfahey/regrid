# Plan 006: Harden `evals/run.py:packet()` and `scripts/build_claude_plugins.py` against symlinks, dotfiles, and nested secret directories

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat d891122..HEAD -- plugins/regrid-research/evals/run.py scripts/build_claude_plugins.py tests/test_regrid_feature_evals.py tests/test_claude_plugins.py`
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

Two packaging/evaluation readers walk `plugins/regrid-research/skills/property-research/references/` with gaps in their safety guards:
1. `evals/run.py:packet()` reads every `.md` / `.json` entry in `references/` via `iterdir()` without rejecting symlinks, directories, dotfiles (`.env.json`), or `credentials*`/`secrets*` filenames — so a local scratch file or symlink gets silently embedded into packets sent to model evaluators, and a directory ending in `.json` crashes with `IsADirectoryError`.
2. `scripts/build_claude_plugins.py:45-50` walks `references.rglob("*")` and checks dotfiles across all path components (`path.relative_to(references).parts`), but checks `credentials`/`secrets` prefixes only on the leaf filename (`path.name`), so files placed inside a nested `references/secrets/` or `references/credentials/` subdirectory slip into all three release archives.

## Current state

- Relevant files:
  - `plugins/regrid-research/evals/run.py` — `packet()` (lines 322–334).
  - `scripts/build_claude_plugins.py` — `skill_files()` (lines 34–55).
  - `tests/test_regrid_feature_evals.py` & `tests/test_claude_plugins.py` — existing eval packet and plugin archive packaging tests.

Excerpts from `d891122`:

```python
# plugins/regrid-research/evals/run.py:322-334
    if include_skill:
        skill = ROOT.parent / "skills/property-research"
        result["skill"] = (skill / "SKILL.md").read_text(encoding="utf-8")
        result["references"] = {
            path.name: (
                FIELDS_NOTE
                if path.name == "fields.json" and not include_fields
                else path.read_text(encoding="utf-8")
            )
            for path in sorted((skill / "references").iterdir())
            if path.suffix in {".md", ".json"}
        }
    return result
```

```python
# scripts/build_claude_plugins.py:37-50
    references = root / prefix / "references"
    if references.is_symlink():
        raise ValueError(f"Symlink not allowed in package: {prefix}/references")
    if references.exists():
        for path in sorted(references.rglob("*")):
            relative = path.relative_to(root).as_posix()
            if path.is_symlink():
                raise ValueError(f"Symlink not allowed in package: {relative}")
            if path.is_file() and path.suffix in {".md", ".json"}:
                if any(part.startswith(".") for part in path.relative_to(references).parts):
                    continue
                if path.name.lower().startswith(("credentials", "secrets")):
                    continue
                result[relative] = read_public_file(root, relative)
```

- Repo conventions:
  - Mark POSIX symlink tests with `@pytest.mark.skipif(os.name == "nt", reason=...)` — both `tests/test_claude_plugins.py` and `tests/test_regrid_feature_evals.py` run on Windows CI.
  - Keep `tests/test_claude_plugins.py` Python 3.10-compatible (unless Plan 011 has already dropped 3.10).

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Focused tests | `.venv/bin/python -m pytest tests/test_claude_plugins.py tests/test_regrid_feature_evals.py` | exit 0, all pass |
| Eval validation | `.venv/bin/python -O plugins/regrid-research/evals/run.py validate --suite all` | exit 0 |
| Format | `make format` | exit 0 |
| Full check | `make check` | exit 0 |

## Scope

**In scope** (the only files you should modify):
- `plugins/regrid-research/evals/run.py`
- `scripts/build_claude_plugins.py`
- `tests/test_regrid_feature_evals.py`
- `tests/test_claude_plugins.py`

**Out of scope** (do NOT touch):
- `plugins/regrid-research/evals/discovery.py` — already rejects symlinks and uses an explicit allowlist; shared allowlist deduplication is handled separately in Plan 016.
- `plugins/regrid-research/skills/property-research/references/*` — do not modify shipped reference files.

## Git workflow

- Branch: `advisor/006-eval-packet-and-plugin-builder-path-hardening`
- Commit message style: Conventional Commits, e.g. `fix: reject symlinks and nested secret-named paths in eval packets and plugin builder`
- Do NOT push or open a PR unless the operator instructed it.

## Steps

### Step 1: Harden `scripts/build_claude_plugins.py:skill_files()` for nested `credentials*`/`secrets*` path components

Edit `scripts/build_claude_plugins.py:45-50` so `credentials`/`secrets` prefix checks inspect every part of `path.relative_to(references).parts` (matching line 46):

```python
            if path.is_file() and path.suffix in {".md", ".json"}:
                parts = path.relative_to(references).parts
                if any(
                    part.startswith(".") or part.lower().startswith(("credentials", "secrets"))
                    for part in parts
                ):
                    continue
                result[relative] = read_public_file(root, relative)
```

**Verify**: `.venv/bin/python -m pytest tests/test_claude_plugins.py` → exit 0, all existing tests pass.

### Step 2: Harden `plugins/regrid-research/evals/run.py:packet()`

Edit `plugins/regrid-research/evals/run.py:322-334`:
1. Check `skill` and `skill / "SKILL.md"` and `skill / "references"` for `is_symlink()` — raise `ValueError("Skill source symlinks are not permitted")` if any is a symlink.
2. When iterating `sorted(references.iterdir())`:
   - If `path.is_symlink()`: raise `ValueError(f"Symlink not allowed in references: {path.name}")`.
   - Skip entries unless `path.is_file()` and `path.suffix in {".md", ".json"}`.
   - Skip entries whose `path.name.startswith(".")` or `path.name.lower().startswith(("credentials", "secrets"))`.
3. Optionally accept `skill_dir: Path | None = None` (default `ROOT.parent / "skills/property-research"`) on `packet()` so tests can stage a temporary skill directory without mutating the real repo tree!

**Verify**: `.venv/bin/python -m pytest tests/test_regrid_feature_evals.py && .venv/bin/python -O plugins/regrid-research/evals/run.py validate --suite all` → exit 0.

### Step 3: Add regression tests in `tests/test_claude_plugins.py` and `tests/test_regrid_feature_evals.py`

1. In `tests/test_claude_plugins.py`: copy the plugin source into `tmp_path`, add `skills/property-research/references/secrets/notes.md` and `skills/property-research/references/credentials/data.json` (using harmless synthetic text), run `builder.build(...)`, and assert neither file appears in any of the 3 generated ZIPs.
2. In `tests/test_regrid_feature_evals.py`: stage a temp skill copy in `tmp_path` with `.env.json`, `credentials.json`, `secrets.md`, and a subdirectory `subdir.json/`, run `packet(..., skill_dir=...)`, and assert none of those entries are included and no `IsADirectoryError` occurs; add a POSIX-guarded (`skipif(os.name == "nt")`) test verifying a symlink in `references/` or `SKILL.md` raises `ValueError`.

**Verify**: `make format && make check` → exit 0.

## Test plan

- `tests/test_claude_plugins.py`: nested `references/secrets/notes.md` and `references/credentials/data.json` excluded from all 3 archives (modeled after existing exclusion tests in `tests/test_claude_plugins.py`).
- `tests/test_regrid_feature_evals.py`: dotfiles, `credentials*`/`secrets*`, `.json` directory ignored by `packet()`, and symlink rejected with `ValueError` (`skipif(os.name == "nt")`).
- Verification: `.venv/bin/python -m pytest tests/test_claude_plugins.py tests/test_regrid_feature_evals.py` → all pass.

## Done criteria

- [ ] `make check` exits 0
- [ ] `.venv/bin/python -O plugins/regrid-research/evals/run.py validate --suite all` exits 0
- [ ] New tests prove nested `references/secrets/*` & `references/credentials/*` are excluded from plugin archives and symlinks/dotfiles/dirs/secret-named files cannot enter `evals/run.py:packet()`
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row for Plan 006 updated

## STOP conditions

Stop and report back (do not improvise) if:
- `evals/run.py:322-334` or `scripts/build_claude_plugins.py:37-50` do not match the "Current state" excerpts.
- Any legitimate file under `plugins/regrid-research/skills/property-research/references/` starts with `.`, `credentials`, or `secrets`.
- A step's verification fails twice after a reasonable fix attempt.

## Maintenance notes

- Plan 016 can later unify reference discovery rules between `build_claude_plugins.py`, `discovery.py`, and `evals/run.py`.
- Note: `scripts/build_claude_plugins.py:48` also has a sibling check in `command_files()` (line 70) which uses non-recursive `glob("*.md")`, so nested subdirs are already impossible there.
