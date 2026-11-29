# Plan 013: Fix stale `ll_last_refresh` guidance, misleading `README.md` SDK signatures, and live-verification contradiction

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat d891122..HEAD -- docs/parcel-schema-guidance.md README.md plugins/regrid-research/README.md tests/test_cli_docs.py`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P2
- **Effort**: S
- **Risk**: LOW
- **Depends on**: none
- **Category**: docs
- **Planned at**: commit `d891122`, 2026-11-29

## Why this matters

Three documentation inaccuracies actively mislead SDK users and reviewers:
1. `docs/parcel-schema-guidance.md:52` still says `` `ll_last_refresh` describes the county refresh ``, directly contradicting the `0.5.1` / `0.9.8` fix (`parcel_fields.json:1321`, `cli.md:129-130`, `mcp-tools.md:78`) clarifying `ll_last_refresh` as per-parcel (county pull dates come from `/verse` / `regrid freshness`).
2. `README.md:223-243` (`## Methods`) omits the keyword-only `*` separator on 10+ methods (`point`, `area`, `address`, `apn`, `owner`, `query`, `parcel`, `parcel_path`, `typeahead`, `client_token_typeahead`, `schema`, `verse`, `usage`, `report`, `tilejson`, `tile`, `grid`) while showing `*` on `validate_query`, so copying calls positionally raises `TypeError` at runtime; it also omits `country="us"`, `validate_fields=False`, and `allow_unknown_fields=False` on `query()`/`validate_query()`.
3. `README.md:260` states `"Live service behavior, account entitlements, prices, and billing have not been verified."` just 16 lines above `README.md:276`'s `## Verification status` listing live-verified `make live` and `/mcp` checks.

## Current state

- Relevant files:
  - `docs/parcel-schema-guidance.md:52`
  - `README.md:221-245` (`## Methods` table) and `README.md:258-281` (`## Reference status` & `## Verification status`)
  - `plugins/regrid-research/README.md:179-180` (minor clarity: says `"reports each parcel's ll_last_refresh instead"`, already accurate but good to keep aligned)
  - Authoritative SDK signatures in `src/regrid/endpoints.py` and `src/regrid/client.py` (read all method definitions directly before editing `README.md`!).

Excerpts from `d891122`:

```markdown
# docs/parcel-schema-guidance.md:52
| Check freshness | `ll_last_refresh` describes the county refresh; `ll_updated_at` changes for any row edit. Neither proves every attribute was newly observed. [Source & Lineage](https://support.regrid.com/docs/source-lineage) |
```

```markdown
# README.md:225-242
| `point(lat=None, lon=None, geojson=None, country="us", method="GET", **options)` | `/parcels/point`; GeoJSON takes precedence over coordinates |
| `area(geojson, country="us", method="GET", **options)` | `/parcels/area` |
| `address(query, **options)` | `/parcels/address` |
...
| `tilejson(format="mvt")` | Tileserver metadata; `mvt` or `png` |
| `tile(z, x, y, format="mvt", retina=False)` | Tile bytes; retina applies to PNG |
| `grid(z, x, y, metadata=None)` | UTFGrid JSON from the raster TileJSON-advertised endpoint |
```

```markdown
# README.md:260
All 33 normalized operations and their parameters from the supplied US/Canada OpenAPI specification are implemented, along with TileJSON, raster/vector/retina tiles, and UTFGrid discovery. This is coverage of the supplied contract, not a claim to implement every subsequent addition to Regrid’s live API. Live service behavior, account entitlements, prices, and billing have not been verified.
```

- Repo conventions:
  - Never overclaim live verification: entitlements, pricing, billing semantics, write endpoints (`/report`, `/client_token/typeahead`), and Enterprise `/parcels/typeahead` remain unverified.
  - Keep `tests/test_cli_docs.py` and `tests/test_claude_plugins.py` passing (`plugins/regrid-research/README.md` has assertions checked by `test_claude_plugins.py`!).

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Inspect actual SDK signatures | `.venv/bin/python -c "import inspect; from regrid import RegridClient; [print(f'{n}{inspect.signature(getattr(RegridClient, n))}') for n in ('point','area','address','apn','owner','query','validate_query','parcel','parcel_path','typeahead','client_token_typeahead','schema','verse','usage','report','tilejson','tile','grid')]"` | prints exact live signatures |
| Focused doc tests | `.venv/bin/python -m pytest tests/test_cli_docs.py tests/test_claude_plugins.py` | exit 0 |
| Full check | `make format && make check` | exit 0 |

## Scope

**In scope** (the only files you should modify):
- `docs/parcel-schema-guidance.md`
- `README.md`
- `tests/test_cli_docs.py` (add an `inspect.signature` drift check against `README.md`'s `## Methods` table so signatures never drift again)

**Out of scope** (do NOT touch):
- `src/regrid/endpoints.py` or `src/regrid/client.py` — signatures stay untouched; `README.md` matches the code.
- `plugins/regrid-research/skills/property-research/SKILL.md` — already accurate.

## Git workflow

- Branch: `advisor/013-fix-stale-freshness-and-readme-docs`
- Commit message style: Conventional Commits, e.g. `docs: align ll_last_refresh guidance, README SDK signatures, and verification wording`
- Do NOT push or open a PR unless the operator instructed it.

## Steps

### Step 1: Fix `docs/parcel-schema-guidance.md:52`

Update line 52 of `docs/parcel-schema-guidance.md` to match `parcel_fields.json:1321`:

```markdown
| Check freshness | `ll_last_refresh` is the last date Regrid refreshed that parcel record (per-parcel; county-wide pull dates come from `/verse` / `regrid freshness`); `ll_updated_at` changes for any row edit. Neither proves every attribute was newly observed. [Source & Lineage](https://support.regrid.com/docs/source-lineage) |
```

**Verify**: `grep -n "ll_last_refresh" docs/parcel-schema-guidance.md` → shows updated per-parcel wording.

### Step 2: Sync `README.md` `## Methods` signatures against `RegridClient` and fix line 260

1. Run the `inspect.signature` command from "Commands you will need" and update every row of `README.md:225-242` so parameter names, defaults, and `*` keyword-only separators match `RegridClient` (and `TypedRegridClient`) verbatim (dropping type annotations for readability while preserving exact parameter order, `*`, and defaults).
2. Update `README.md:260` from `"Live service behavior, account entitlements, prices, and billing have not been verified."` to `"Account entitlements, prices, billing semantics, write endpoints, and Enterprise typeahead have not been verified; see Verification status below for the bounded live read-only checks performed."`.

**Verify**: `git diff README.md` → only `## Methods` and line 260 changed.

### Step 3: Add a `README.md` method-signature parity test in `tests/test_cli_docs.py`

Parse the `## Methods` table in `README.md` (matching `^\| \`([a-z_]+)\((.*)\)\` \|`), reconstruct the parameter list (ignoring `self`) via `inspect.signature(getattr(RegridClient, name))` (and verify `TypedRegridClient` has matching parameter names/kinds/defaults for every method!), and assert exact parity so `README.md` cannot drift again.

**Verify**: `make format && make check` → exit 0, new doc-parity test passes.

## Test plan

- File: `tests/test_cli_docs.py` (modeled after existing `README.md` / `references/cli.md` parity tests).
- Assertions: every method in `README.md`'s `## Methods` table exists on both `RegridClient` and `TypedRegridClient` with matching positional/keyword-only (`*`) boundaries, parameter names, and defaults.
- Verification: `.venv/bin/python -m pytest tests/test_cli_docs.py` → all pass.

## Done criteria

- [ ] `docs/parcel-schema-guidance.md:52` describes `ll_last_refresh` as per-parcel (not county-wide)
- [ ] Every signature in `README.md:225-242` matches `RegridClient` verbatim, enforced by a new test in `tests/test_cli_docs.py`
- [ ] `README.md:260` no longer contradicts `README.md:276`
- [ ] `make check` exits 0
- [ ] `plans/README.md` status row for Plan 013 updated

## STOP conditions

Stop and report back (do not improvise) if:
- `RegridClient` and `TypedRegridClient` disagree on any parameter name, default, or `*` separator (report the exact discrepancy instead of silently hiding it!).
- `docs/parcel-schema-guidance.md:52` or `README.md:225-260` do not match the excerpts.
- A step's verification fails twice after a reasonable fix attempt.

## Maintenance notes

- Any future SDK method signature change will now be caught immediately by `tests/test_cli_docs.py` if `README.md` is not updated alongside it.
