# 0007: Independent SDK/Plugin Versioning and Native HTTP MCP Transport

- **Status:** Accepted
- **Date:** 2026-11-19 (`4242fa2`, `4d9e3b1`, `df77416`)

## Context

The repository maintains both a Python SDK/CLI (`regrid-sdk`) and a Claude plugin/skill suite (`regrid-research`) shipped as three archive variants (Cowork, Claude Code, standalone skill). Early Claude Code configurations invoked an unpinned `npx -y mcp-remote` Node.js bridge, exposing tokens via wrapper processes and introducing an external runtime dependency.

## Decision

Decouple SDK and plugin release lifecycles, build all plugin archives from one canonical source, and use native HTTP MCP transport in Claude Code:

- **Independent versioning:** SDK/CLI releases use `sdk-vX.Y.Z` (`pyproject.toml` + `src/regrid/__init__.py`) and plugin releases use `regrid-research-vX.Y.Z` (`plugins/regrid-research/.claude-plugin/plugin.json`). Either component can ship independently (for example, plugin-only `0.9.5`).
- **Single canonical skill tree & deterministic packaging:** `plugins/regrid-research/` is the canonical source; `scripts/build_claude_plugins.py` builds deterministic ZIPs for Cowork, Claude Code, and the standalone skill (plugin commands in `commands/` ship only in Cowork and Claude Code, not the standalone skill), filtering dotfiles, symlinks, and secrets.
- **Native HTTP MCP transport:** Claude Code uses `"type": "http"` against `https://support.regrid.com/mcp` with `x-regrid-token: ${REGRID_TOKEN}` expanded from the host environment, eliminating Node.js and `npx mcp-remote`.
- **Read-only skill boundary:** `/report` (creates external Regrid data issues) and `/client_token/typeahead` (mints temporary tokens) remain available in the SDK/CLI but are intentionally excluded from the property-research skill.
- **Separate verification gates:** Structural validation (`claude plugin validate --strict`), offline fixture validation (`evals/run.py`), real-model offline evaluations, and host UI/browser checks (`evals/results/map-hosts-<version>.json`) are tracked separately; blocked or unrun gates are never reported as passed.

## Consequences

- **Positive:** Clean release cadence per component, reproducible archives, zero Node.js dependency or process-argument token exposure in Claude Code, and honest host/model verification tracking.
- **Negative:** Maintainers must track two version streams in `changelog.md` and keep `SKILL.md` concise (under its 950-word cap) with conditional reference loading.

## References

- [plugins/regrid-research/README.md](../../plugins/regrid-research/README.md)
- [plugins/regrid-research/evals/README.md](../../plugins/regrid-research/evals/README.md)
- [changelog.md](../../changelog.md#release-maintenance)
- `scripts/build_claude_plugins.py`
