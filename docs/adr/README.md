# Architecture Decision Records

Concise records of settled architectural decisions for the Regrid Python SDK/CLI and Regrid Research Claude plugin.

## Index

| ID | Title | Status | Date |
| --- | --- | --- | --- |
| [0001](0001-us-parcel-scope.md) | US Parcel Scope Only | Accepted | 2026-11-18 |
| [0002](0002-raw-dict-client-and-opt-in-typed-facade.md) | Synchronous Raw Dictionary Client with Opt-In Typed Facade | Accepted | 2026-10-27 |
| [0003](0003-explicit-bounded-pagination.md) | Explicit Bounded Cursor Pagination Separate from Single-Request Methods | Accepted | 2026-11-29 |
| [0004](0004-transport-auth-and-credential-redaction.md) | Header Auth for Parcel API v2, Query Auth for Tileserver v1, and Credential Redaction | Accepted | 2026-12-13 |
| [0005](0005-stdlib-offline-helpers-single-source.md) | Standard-Library Offline Helpers as Canonical Source for Bundled Skill Scripts | Accepted | 2026-11-19 |
| [0006](0006-self-contained-map-and-offline-export-boundaries.md) | Self-Contained Satellite Map Rendering and Offline GIS Export Security Boundaries | Accepted | 2026-11-19 |
| [0007](0007-independent-plugin-versioning-and-native-http-mcp.md) | Independent SDK/Plugin Versioning and Native HTTP MCP Transport | Accepted | 2026-11-19 |
| [0008](0008-verse-freshness-explicit-cache-safety.md) | Explicit-Cache Safety and Atomic Publication for `/verse` Freshness | Accepted | 2026-12-13 |

## Conventions

- Open design spikes and unapproved options live in [docs/proposals/](../proposals/), not here. Promote a proposal to an ADR once the decision is accepted and implemented.
- Keep each ADR brief: **Status**, **Date**, **Context**, **Decision**, **Consequences**, and **References**.
- Never rewrite history to hide a reversal; mark superseded records `Superseded by NNNN` and link both ways.
