# Plan 042: Harden `scripts/verify_dist.py` secret scanning, archive integrity, and wheel smoke-install

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat d1933d7..HEAD -- scripts/verify_dist.py tests/test_verify_dist.py`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P1
- **Effort**: S
- **Risk**: LOW
- **Depends on**: none
- **Category**: security
- **Planned at**: commit `d1933d7`, 2026-12-26

## Why this matters

`scripts/verify_dist.py` is the CI release gate (`.github/workflows/ci.yml:39`) that guards built sdist and wheel archives before publication. Today it has three distinct hardening gaps:

1. **Secret-file and non-regular wheel member leaks**: `_is_forbidden_path()` only checks case-sensitive `{".env", ".git", "__pycache__"}` plus `.pyc`/`.pyo` and never scans archived bytes, so `.env.local`, `.ENV`, `*.pem`, `*.key`, `secrets*.json`, `credentials*.json`, `.DS_Store`, or embedded `rg_` tokens / PEM private keys placed under `src/regrid/` or `regrid/` pass silently; and `verify_wheel()` rejects only `S_ISLNK`, leaving other non-regular Unix file modes (`S_IFIFO`, `S_IFCHR`, `S_IFBLK`, `S_IFSOCK`, or `S_IFDIR` on entries lacking trailing `/`) unchecked.
2. **Unchecked sdist gzip tail integrity & raw decompression tracebacks**: `tarfile.open(..., "r:gz")` stops at the first 512-byte zero end-of-archive block without draining the gzip trailer, letting sdists with corrupted gzip CRC-32/ISIZE trailers or truncated tails pass; and truncated sdists (`EOFError`) or corrupt wheel deflate streams (`zlib.error`) escape `verify_sdist()`, `verify_wheel()`, and `main()` as raw tracebacks instead of clean `ValueError` diagnostics.
3. **Subprocess hazards in `smoke_install_wheel()`**: `subprocess.run()` passes an unresolved `str(wheel_path)` after `--with` (flag-injection risk if `--dist-dir` starts with `-`), omits `encoding="utf-8"` (Windows `cp1252` hazard), inherits `REGRID_TOKEN` from `os.environ` into the child `uv` process, and sets no `timeout`.

Closing all three makes `verify_dist.py` match the security rigor of `scripts/build_claude_plugins.py` and guarantees clean failure modes on corrupt or tainted release artifacts.

## Current state

- Relevant files:
  - `scripts/verify_dist.py` — sdist/wheel allowlist validator and isolated wheel smoke installer (388 lines).
  - `tests/test_verify_dist.py` — unit tests for `verify_dist.py` (606 lines; note `test_smoke_install_wheel_succeeds_with_expected_command` at lines 290–323 asserts exact `subprocess.run` `cmd` and `kwargs`).
  - `scripts/build_claude_plugins.py` (read-only exemplar) — defines `TOKEN_PATTERN` and `PRIVATE_KEY_PATTERN` byte scans at lines 26–27 and 75–77.
  - `.gitignore` (read-only reference) — classifies `.env`, `.env.*` (except `.env.sample`), `*.pem`, `*.key`, `credentials*.json`, `secrets*.json`, `.DS_Store`, `._*`, `*.swp`, `*.swo` as local secrets/metadata (lines 25–45).

Excerpts from `d1933d7`:

```python
# scripts/verify_dist.py:20-24
ADDON_SCHEMAS: frozenset[str] = frozenset({"zoning", "building", "address", "enhanced_ownership"})
STANDARD_SDIST_FILES: frozenset[str] = frozenset({".gitignore", "PKG-INFO"})
FORBIDDEN_TOP_LEVEL_DIRS: frozenset[str] = frozenset({"tests", "plans", "plugins", "dist", ".git"})
FORBIDDEN_ANYWHERE_PARTS: frozenset[str] = frozenset({".env", ".git", "__pycache__"})
```

```python
# scripts/verify_dist.py:119-125
def _is_forbidden_path(relative: str) -> bool:
    parts = relative.split("/")
    if parts[0] in FORBIDDEN_TOP_LEVEL_DIRS:
        return True
    if any(part in FORBIDDEN_ANYWHERE_PARTS for part in parts):
        return True
    return relative.endswith((".pyc", ".pyo"))
```

```python
# scripts/verify_dist.py:155-196
    try:
        with tarfile.open(sdist_path, "r:gz") as archive:
            for member in archive.getmembers():
                ...
                seen.add(stripped)
                members.append(stripped)
    except tarfile.TarError as exc:
        raise ValueError(f"Invalid sdist archive {sdist_path.name}: {exc}") from exc
```

```python
# scripts/verify_dist.py:231-266
    try:
        with zipfile.ZipFile(wheel_path) as archive:
            bad_member = archive.testzip()
            if bad_member is not None:
                raise ValueError(f"Corrupt wheel member in {wheel_path.name}: {bad_member}")
            expected_dist_info = _expected_wheel_dist_info(
                wheel_path, dist_name=dist_name, version=version
            )
            allowed_roots = {"regrid", expected_dist_info}
            for info in archive.infolist():
                name = info.filename
                if stat.S_ISLNK(info.external_attr >> 16):
                    raise ValueError(f"Symlink entry not allowed in wheel: {name}")
                if info.is_dir():
                    ...
                    continue
                ...
                seen.add(name)
                members.append(name)
    except zipfile.BadZipFile as exc:
        raise ValueError(f"Invalid wheel archive {wheel_path.name}: {exc}") from exc
```

```python
# scripts/verify_dist.py:278-299
def smoke_install_wheel(wheel_path: Path, *, uv_executable: str = "uv") -> None:
    """Install the built wheel in an isolated uv environment and run an offline CLI check."""
    completed = subprocess.run(
        [
            uv_executable,
            "run",
            "--isolated",
            "--no-project",
            "--with",
            str(wheel_path),
            "regrid",
            "fields",
            "--schema",
            "all",
            "explain",
            "ll_uuid",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
```

```python
# scripts/build_claude_plugins.py:26-27 (exemplar regexes — match these exact patterns)
TOKEN_PATTERN = re.compile(rb"(?<![A-Za-z0-9_])rg_[A-Za-z0-9_-]{8,}")
PRIVATE_KEY_PATTERN = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----")
```

Repo conventions and constraints:
- Python 3.11+, 100-character lines, Ruff formatting/lint (`make lint`, `make format-check`), `mypy --strict` covers `scripts/` (`make typecheck`).
- Never retain raw stdout/stderr or secrets in raised exceptions or `__context__`/`__cause__` chains (`scripts/verify_dist.py:302-310` raises outside the `except` block so `__context__` cannot retain `completed.stdout`).
- `STANDARD_SDIST_FILES` intentionally allows top-level `.gitignore` and `PKG-INFO` in sdists — do NOT accidentally reject top-level `.gitignore` when blocking dotfiles!

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Focused tests | `.venv/bin/python -m pytest tests/test_verify_dist.py` | all pass |
| Typecheck | `make typecheck` | exit 0, `Success: no issues found in 36 source files` |
| Lint + format check | `make lint && make format-check` | exit 0, all checks passed |
| Full check suite | `make check` | exit 0, all tests pass, `>= 95.00%` per-module coverage |
| Real dist check | `rm -rf dist && uv build --offline && .venv/bin/python scripts/verify_dist.py` | `PASS sdist ...` and `PASS wheel ...` |

## Scope

**In scope** (the only files you should modify):
- `scripts/verify_dist.py`
- `tests/test_verify_dist.py`
- `plans/README.md` (status row update only)

**Out of scope** (do NOT touch):
- `scripts/build_claude_plugins.py` — already has byte scanning and symlink filtering; keep `verify_dist.py` self-contained without adding cross-script imports.
- `pyproject.toml`, `.github/workflows/ci.yml`, `Makefile` — CI/Makefile changes belong in separate DX plans.
- `src/regrid/` and `plugins/regrid-research/` — no runtime SDK or plugin changes.

## Git workflow

- Branch: `fix/verify-dist-hardening` (or `advisor/042-verify-dist-hardening`)
- Commit style: Conventional Commits (e.g., `fix: harden verify_dist secret scanning, gzip integrity, and wheel smoke install`)
- Do NOT push or open a PR unless instructed.

## Steps

### Step 1: Harden `_is_forbidden_path()` and add credential byte scanning in `scripts/verify_dist.py`

In `scripts/verify_dist.py`:
1. Add `TOKEN_PATTERN` and `PRIVATE_KEY_PATTERN` matching `scripts/build_claude_plugins.py:26-27`:
   ```python
   TOKEN_PATTERN = re.compile(rb"(?<![A-Za-z0-9_])rg_[A-Za-z0-9_-]{8,}")
   PRIVATE_KEY_PATTERN = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----")
   ```
2. Update `_is_forbidden_path(relative: str) -> bool` to normalize components to lowercase (`part.lower()`) while still allowing top-level `.gitignore` (which is in `STANDARD_SDIST_FILES` and checked before/separately, or explicitly permitted ONLY when `relative == ".gitignore"`):
   - Reject if `parts[0].lower() in FORBIDDEN_TOP_LEVEL_DIRS`.
   - For every `part` in `parts`: let `low = part.lower()`. Reject if:
     - `low in FORBIDDEN_ANYWHERE_PARTS` (`{".env", ".git", "__pycache__"}`)
     - `low.startswith(".env.") and low != ".env.sample"`
     - `low in {".ds_store", ".appledouble"}` or `low.startswith("._")`
     - `low.endswith((".pyc", ".pyo", ".pem", ".key", ".swp", ".swo"))`
     - `low.startswith(("credentials", "secrets")) and low.endswith(".json")`
     - Any hidden dotfile/dotdir (`low.startswith(".")`) EXCEPT exact top-level `relative == ".gitignore"` (note: `.dist-info` ends with `.dist-info`, does not start with `.`; `py.typed` does not start with `.`).
3. Add a helper `_check_member_bytes(data: bytes, *, archive_kind: str, member_name: str) -> None`:
   ```python
   def _check_member_bytes(data: bytes, *, archive_kind: str, member_name: str) -> None:
       if TOKEN_PATTERN.search(data) or PRIVATE_KEY_PATTERN.search(data):
           raise ValueError(f"Possible credential in {archive_kind} member: {member_name}")
   ```
4. Call `_check_member_bytes(...)` for every regular file member in `verify_sdist()` (via `extracted = archive.extractfile(member)` and reading bytes) and in `verify_wheel()` (via `archive.read(info)`). Never include matched secret bytes in the error message.

**Verify**: `.venv/bin/python -m pytest tests/test_verify_dist.py` → all existing tests pass.

### Step 2: Reject non-regular Unix modes in `verify_wheel()`

In `scripts/verify_dist.py`, inside `verify_wheel()` (`for info in archive.infolist():`):
1. Extract `unix_mode = info.external_attr >> 16` and `file_type = stat.S_IFMT(unix_mode)`.
2. Keep the explicit symlink rejection (`if file_type == stat.S_IFLNK: raise ValueError(f"Symlink entry not allowed in wheel: {name}")`) so existing test message expectations remain intact.
3. For directory entries (`info.is_dir()`): if `file_type not in (0, stat.S_IFDIR)`, raise `ValueError(f"Non-directory Unix mode not allowed for wheel directory: {name}")`.
4. For file entries (`not info.is_dir()`): if `file_type not in (0, stat.S_IFREG)`, raise `ValueError(f"Non-regular entry not allowed in wheel: {name}")` (note: `file_type == 0` occurs in cross-platform/Windows zips created without Unix mode bits, so `0` MUST remain allowed!).

**Verify**: `.venv/bin/python -m pytest tests/test_verify_dist.py` → all existing tests pass.

### Step 3: Drain sdist gzip stream to EOF and convert `EOFError` / `zlib.error` / `gzip.BadGzipFile` to `ValueError`

In `scripts/verify_dist.py`:
1. Import `gzip` and `zlib`.
2. Add a small helper `_verify_gzip_stream(sdist_path: Path) -> None`:
   ```python
   def _verify_gzip_stream(sdist_path: Path) -> None:
       with gzip.open(sdist_path, "rb") as stream:
           while stream.read(65536):
               pass
   ```
3. Call `_verify_gzip_stream(sdist_path)` inside `verify_sdist()`'s `try:` block (before or after reading tar members) so corrupted gzip CRC-32 trailers, ISIZE mismatches, trailing garbage, or truncated streams fail cleanly.
4. Expand the `except` clauses:
   - In `verify_sdist()`: `except (tarfile.TarError, gzip.BadGzipFile, EOFError, zlib.error) as exc: raise ValueError(f"Invalid sdist archive {sdist_path.name}: {exc}") from exc`
   - In `verify_wheel()`: `except (zipfile.BadZipFile, EOFError, zlib.error) as exc: raise ValueError(f"Invalid wheel archive {wheel_path.name}: {exc}") from exc`

**Verify**: `.venv/bin/python -m pytest tests/test_verify_dist.py` → all existing tests pass.

### Step 4: Harden `smoke_install_wheel()` subprocess invocation

In `scripts/verify_dist.py`:
1. Import `os` and define `SMOKE_INSTALL_TIMEOUT_SECONDS = 120`.
2. Update `smoke_install_wheel(wheel_path: Path, *, uv_executable: str = "uv", timeout: float = SMOKE_INSTALL_TIMEOUT_SECONDS) -> None`:
   - Resolve `resolved_wheel = str(wheel_path.resolve())` and pass `resolved_wheel` after `--with`.
   - Build a sanitized child environment `child_env = {k: v for k, v in os.environ.items() if k != "REGRID_TOKEN"}` (so `REGRID_TOKEN` is never exposed to the offline smoke-test child process).
   - Call `subprocess.run(..., capture_output=True, text=True, encoding="utf-8", check=False, env=child_env, timeout=timeout)` inside a `try/except subprocess.TimeoutExpired:` block that tracks `timed_out = True` and raises `ValueError("Isolated wheel smoke install timed out")` *outside* the `except` block (so `__context__` cannot retain any captured partial output from `TimeoutExpired.output`/`stderr`!).

**Verify**: `.venv/bin/python -m pytest tests/test_verify_dist.py` → expect only `test_smoke_install_wheel_succeeds_with_expected_command` to need updating for the new resolved path and kwargs; update it in Step 5.

### Step 5: Add comprehensive regression tests in `tests/test_verify_dist.py`

Update `tests/test_verify_dist.py`:
1. Update `test_smoke_install_wheel_succeeds_with_expected_command` to assert:
   - `recorded["cmd"][5] == str(wheel.resolve())`
   - `recorded["kwargs"]["encoding"] == "utf-8"`
   - `recorded["kwargs"]["timeout"] == verify_dist.SMOKE_INSTALL_TIMEOUT_SECONDS`
   - `"REGRID_TOKEN" not in recorded["kwargs"]["env"]` (explicitly set `monkeypatch.setenv("REGRID_TOKEN", "rg_fake_env_token_1234")` in the test to prove stripping!).
2. Add tests covering:
   - Forbidden filenames in sdist AND wheel: `src/regrid/.env.local`, `src/regrid/.ENV`, `src/regrid/dev.pem`, `src/regrid/dev.key`, `src/regrid/secrets_dev.json`, `src/regrid/credentials.json`, `src/regrid/.DS_Store`, `src/regrid/.hidden` (and matching `regrid/...` wheel paths); confirm top-level `.gitignore` in sdist still passes!
   - Credential byte scans in sdist AND wheel: an otherwise valid file under `src/regrid/` or `regrid/` containing a synthetic `rg_1234567890` token or `-----BEGIN PRIVATE KEY-----` header fails with `ValueError("Possible credential ...")` and does NOT echo the matched secret string in the exception message.
   - Non-regular Unix modes in wheel: FIFO (`stat.S_IFIFO | 0o644`), character device (`stat.S_IFCHR | 0o600`), socket (`stat.S_IFSOCK | 0o644`), and a non-trailing-slash entry with `stat.S_IFDIR | 0o755` all fail with `ValueError`, while `external_attr = 0` (Windows/DOS zip) and `stat.S_IFREG | 0o644` pass.
   - Corrupt sdist gzip trailer (flip a byte in the last 8 bytes of a valid `.tar.gz`), truncated sdist (raising `EOFError`), and corrupt wheel deflate stream (raising `zlib.error`) all raise `ValueError("Invalid ...")` cleanly (and `main()` returns exit code `1` with no traceback).
   - `smoke_install_wheel()` timeout: monkeypatch `subprocess.run` to raise `subprocess.TimeoutExpired(cmd, 1, output="rg_secret_timeout")`, assert `ValueError("Isolated wheel smoke install timed out")` with `"rg_secret_" not in str(exc)` and `exc.__context__ is None`.

**Verify**: `.venv/bin/python -m pytest tests/test_verify_dist.py` → all pass.

### Step 6: Run full local verification gates

Run:
1. `make check`
2. `rm -rf dist && uv build --offline && .venv/bin/python scripts/verify_dist.py`

**Verify**: `make check` exits 0 (all checks, `mypy --strict`, Ruff, tests, and >=95% per-module coverage pass); `verify_dist.py` prints `PASS sdist ...` and `PASS wheel ...`.

## Test plan

Model new tests after existing helpers `_make_sdist`, `_make_wheel`, `_valid_sdist_members`, `_valid_wheel_members`, and `_smoke_payload` in `tests/test_verify_dist.py`.
- Happy paths: valid sdist (including top-level `.gitignore`) and wheel (both `external_attr == 0` and `S_IFREG`) continue to pass; real `uv build --offline` output passes `verify_dist.py`.
- Security regressions: `.env.*`, case-variant `.ENV`, `*.pem`, `*.key`, `secrets*.json`, `credentials*.json`, `.DS_Store`, dotfiles, `rg_` token bytes, PEM private key bytes, non-regular Unix wheel modes (`S_IFIFO`/`S_IFCHR`/`S_IFSOCK`/`S_IFDIR` file), `REGRID_TOKEN` stripped from smoke-install child env.
- Integrity regressions: flipped gzip CRC-32/ISIZE trailer bytes, truncated `.tar.gz` (`EOFError`), corrupt zip deflate (`zlib.error`), subprocess `TimeoutExpired` without context leak.
- Verification command: `.venv/bin/python -m pytest tests/test_verify_dist.py` → all pass.

## Done criteria

ALL must hold:
- [ ] `make check` exits 0
- [ ] `.venv/bin/python -m pytest tests/test_verify_dist.py` exits 0 with all new security, integrity, and subprocess tests passing
- [ ] `rm -rf dist && uv build --offline && .venv/bin/python scripts/verify_dist.py` exits 0 with `PASS sdist` and `PASS wheel`
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report back (do not improvise) if:
- Any excerpt in "Current state" does not match `scripts/verify_dist.py` or `tests/test_verify_dist.py`.
- The real `uv build --offline` sdist or wheel contains a legitimate file or pattern that triggers the new dotfile or byte-scan checks (report the exact filename/match — do not weaken the check silently).
- Any step's verification fails twice after a reasonable fix attempt.
- Fixing a failure appears to require modifying `pyproject.toml`, `src/regrid/`, or `scripts/build_claude_plugins.py`.

## Maintenance notes

- If a legitimate dotfile is ever added to `[tool.hatch.build.targets.sdist].only-include` or `src/regrid/`, update `_is_forbidden_path()`'s explicit allowlist rather than loosening dotfile rejection globally.
- `TOKEN_PATTERN` and `PRIVATE_KEY_PATTERN` mirror `scripts/build_claude_plugins.py:26-27`; keep both in sync if Regrid changes token prefixes.
- Adding a `make verify-dist` target and CI plugin-ZIP verification is intentionally deferred to a separate DX plan (`#13`).
