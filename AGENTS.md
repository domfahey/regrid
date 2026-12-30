# Repository Guidelines

## Scope

- US parcel data only. Keep existing Canadian routes working without extending them; do not add Regrid Global or Batch Processing API support unless explicitly asked.

## Where to Look

| Path | Covers |
| --- | --- |
| `docs/architecture.md` | Module roster & boundaries |
| `docs/cli.md` | CLI, paging, map, export, freshness |
| `docs/reference.md` | Condensed Regrid API spec |
| `docs/verification.md`, `docs/todos.md` | Release QA, live tests & backlog |
| `Makefile`, `pyproject.toml` | Targets, Ruff/mypy/pytest & sdist allowlist |
| `.github/workflows/ci.yml`, `plugins/regrid-research/evals/README.md` | CI matrix, evals & host checks |

## Commands

- `make install`: editable install + dev deps (`uv`).
- `make check`: lint, format, `mypy --strict`, coverage-gated mocked tests.
- `make e2e`: CLI subprocess + local HTTPS (OpenSSL + localhost sockets).
- `make browser-qa`: Playwright offline Leaflet QA (`uv sync --group dev --group browser && .venv/bin/playwright install --with-deps chromium`; live CDN: `.venv/bin/python -m pytest -m browser --live-cdn`).
- `make sync` / `scripts/sync_skill_helpers.py --check`: edit `src/regrid/offline/*.py` only, never `plugins/.../scripts/`.
- `make generate`: `scripts/generate_{parcel,skill}_fields.py [--check]` after editing `src/regrid/data/*_fields.json`.
- `make schema-check`: zero-token 5-catalog US `/schemas/*` drift check.
- `make plugin-build` / `make verify-dist`: plugin ZIPs; sdist, wheel, smoke install, ZIP checks.
- `make eval-validate`: fixtures & rubrics (normal; run `.venv/bin/python -O plugins/regrid-research/evals/run.py validate --suite all` separately); `claude plugin validate ./plugins/regrid-research --strict` if installed.

## Hard Invariants (SDK, CLI & Offline Helpers)

- Python 3.11+. Preserve raw dict responses & CLI JSON compatibility; separate strict request models from forward-compatible response models (retain unknown fields; omitted vs explicit `null`).
- `src/regrid/offline/*.py`: stdlib-only, never import `regrid` (tested via `python -I -S`).
- API CLI commands print `regrid: requests made: N` (`RegridClient.request_count`) as last stderr line, except `address-map` (notes/paths/errors) & `freshness` (errors). Offline commands (`map`, `export`, `fields`, `merge`, `validate-query`) never instantiate a client.
- Pre-check output paths first; never overwrite input/response files; refuse existing outputs without `--replace` (`map`, `export`, `merge`, `address-map`, `tile`) via atomic non-symlink writes.
- Keep bounded requests, disabled redirects, explicit opt-in pagination/retries.

## Testing & Automated Doc/Contract Locks

- Use `httpx.MockTransport` (no Regrid calls); mark POSIX-only checks `skipif(os.name == "nt")` & HTTPS tests `e2e`.
- `make test`: >=95% combined line+branch coverage overall & per `src/regrid/` module (includes `offline/`; skill-only `workflow.py` sits outside `src/regrid/`).
- **Environment gotchas (`tests/conftest.py`, `.gitignore`)**: bare `pytest` runs `e2e` (only `browser` auto-skips) — use `make test` or `-m "not e2e and not browser"`; `$HOME`/`XDG_CACHE_HOME` autouse-isolated; `uv.lock` gitignored.
- **Enforced locks in `make check`** (update matching tests/docs on change):
  - `tests/test_ci_config.py`: YAML/step/guard/timeout/40-char SHA-pin locks on `.github/workflows/ci.yml`.
  - `tests/test_e2e_inventory.py`: runs in `make check`; every CLI subcommand must appear in `tests/test_e2e*.py`.
  - `tests/test_cli_docs.py`: locks `README.md` `## Methods` exact signatures to `RegridClient`; checks `references/cli.md` `## Command map` vs `endpoints.json`; requires CLI subcommands + long flags on one line in `references/cli.md`.
  - `tests/test_claude_plugins.py` & `tests/test_verify_dist.py`: `SKILL.md < 950` words linking every `references/` file; helpers called via `python3 "<skill>/scripts/<name>.py"`; British `neighbour` (no `"paid dataset"`); `references/mcp-tools.md` non-table lines `<= 100` chars; SDK (`pyproject.toml` == `regrid.__version__`) & plugin (`plugin.json`, `plugins/regrid-research/README.md`, `evals/README.md`, `plugins/regrid-research/evals/results/map-hosts-<version>.json`) versions in lockstep; sdist `only-include` & ZIP layout verified.

## Plugin & Release Gates

- Keep `SKILL.md` concise; load references conditionally; preserve legacy handoff compatibility & shared request accounting; `commands/` ship only in Claude Code/Cowork ZIPs (not standalone skill).
- SDK & plugin versions are independent. Record map host checks in `plugins/regrid-research/evals/results/map-hosts-<version>.json` (`verified`/`failed`/`not_run`), pruning superseded intermediate all-`not_run` records on release (keep last verified + current).
- Report fixture validation, structural checks, offline model evals & host acceptance separately; never label skipped/blocked gates passed. No live/credentialed or model-billed evals without authorization.

## Security & Git

- Never inspect, display, log, or commit `REGRID_TOKEN`, `.env`, `.gstack/`, `.superpowers/`, or `dist/` ZIPs. SDK/CLI never auto-load `.env` — run via `uv run --env-file .env --no-sync regrid ...` (`python ...`).
- Parcel API v2 uses `x-regrid-token` header; Tileserver v1 uses `?token=` query param — never log token-bearing headers/URLs.
- Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `chore:`); update docs & `changelog.md` for user-visible changes; preserve unrelated changes; commit authorized work only.
