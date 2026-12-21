---
description: Count and export US parcels matching an owner name within a required geographic scope
argument-hint: <owner name> in </us/st/county or GeoJSON scope>
---

Count and export US parcels matching: $ARGUMENTS

In Claude Code, `<skill>` is `${CLAUDE_PLUGIN_ROOT}/skills/property-research` (quote the full script path when you run it); elsewhere it is the property-research skill folder (the folder that holds `SKILL.md`).
Use the property-research skill and its Regrid MCP tools (`<skill>/references/mcp-tools.md`). Scope is US parcels only; reject any non-US request and stop.

Require BOTH an owner search string AND a US geographic scope (`path`, e.g. `/us/nj/camden`, or `geojson`); stop and ask if either is missing. Never issue an unscoped `/parcels/query` and never use `/parcels/owner` (which lacks `return_count` and `offset_id` paging).

1. **Count check (1 request, 0 records):** Reserve 1 `kind="diagnostic"` (`record_limit=0`) attempt in a `1.1` `<skill>/references/batch.md` ledger (upgrade any `1.0` ledger via `upgrade_workflow`).
   - **Over MCP (`<skill>/references/mcp-tools.md`):** Query `/parcels/query` with `fields[owner][ilike]`, the US scope (`path` or `geojson`), `return_count=true`, `return_parcels=false` (omit `limit`), `return_geometry=false`, `return_stacked=false`, and all four premium flags (`return_zoning`, `return_matched_buildings`, `return_matched_addresses`, `return_enhanced_ownership`) set to `false`.
   - **CLI fallback in Claude Code (`<skill>/references/cli.md`):** Run without `--max-records`:
     `regrid query --fields '{"owner":{"ilike":"OWNER"}}' --options '{"path":"/us/...","return_count":true,"return_parcels":false,"return_geometry":false,"return_stacked":false,"return_zoning":false,"return_matched_buildings":false,"return_matched_addresses":false,"return_enhanced_ownership":false}' --validate-fields`
     (substitute `"geojson":...` for `"path"` when using a GeoJSON scope).
2. **Budget gate and caveats:** Report the matched parcel count. If the count is `0`, report zero matches and stop. Otherwise state these limitations clearly and wait for explicit user approval of a finite record budget `N` (enforcing `K = ceil(N / limit)` requests) before fetching parcel rows:
   - `ilike` is a case-insensitive substring match (false positives such as `"SMITH"` matching `"BLACKSMITH"`).
   - `owner` is only partially standardized across counties (variants like `"LAST, FIRST"`, `"FIRST LAST"`, `"LLC"`/`"L.L.C."`, and trusts).
   - A recorded owner is not the beneficial owner; never infer LLC membership or controlling people.
3. **Bounded retrieval:**
   - **Over MCP (`<skill>/references/mcp-tools.md`):** Page `/parcels/query` with `fields[owner][ilike]`, the US scope (`path` or `geojson`), `limit` capped to the remaining record budget (`min(limit, remaining)`), `return_parcels=true`, `offset_id=0` on page 1 (advancing `offset_id` to the last feature's `id` on later pages), `return_geometry=false`, `return_stacked=false`, and all four premium flags (`return_zoning`, `return_matched_buildings`, `return_matched_addresses`, `return_enhanced_ownership`) set to `false`. Reserve page 1 normally and pages `2..K` with `authorized_retry=True` per `<skill>/references/batch.md`. Stop cleanly on a short page, budget exhaustion, or cursor stop conditions. Note that paging cursors are not saved in checkpoints (resuming requires fresh authorization).
   - **CLI fallback in Claude Code (`<skill>/references/cli.md`):** When MCP tools are missing and the `regrid` CLI is available, reserve attempts per `<skill>/references/batch.md` and run:
     `regrid query --fields '{"owner":{"ilike":"OWNER"}}' --options '{"path":"/us/...","limit":L,"return_geometry":false,"return_stacked":false,"return_zoning":false,"return_matched_buildings":false,"return_matched_addresses":false,"return_enhanced_ownership":false}' --max-records N --validate-fields`
     (substitute `"geojson":...` for `"path"` when using a GeoJSON scope).
4. **Offline CSV export (0 requests):** Save each decoded response JSON verbatim in the current working directory (never the plugin folder). For multi-page MCP runs (`K > 1`), merge the saved page files offline with `python3 "<skill>/scripts/map.py" merge PAGE1.json PAGE2.json ... --output MERGED.json` (which deduplicates `parcels.features` into one `FeatureCollection` file; the CLI `--max-records` output is already merged), then export CSV with `python3 "<skill>/scripts/map.py" export MERGED.json --csv PORTFOLIO.csv` (or `python3 "<skill>/scripts/map.py" export RESPONSE.json --csv PORTFOLIO.csv` for a single file, or `regrid export`) per `<skill>/references/map.md#export`, preserving CSV formula neutralization. Summarize the matched count, exported row count, whether paging was complete, and the exported file path.

Never put the Regrid token in chat, command arguments, saved responses, or exported CSV files.
