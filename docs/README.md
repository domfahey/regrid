# Documentation

Documentation index for the unofficial Regrid Python SDK, CLI, and Claude plugin (not affiliated with Regrid); start at [README.md](../README.md).

## User & API Guides

| Document | Covers |
| --- | --- |
| [cli.md](cli.md) | `regrid` CLI, bounded cursor paging, offline map/export/merge/freshness, `TypedRegridClient`, and field catalog |
| [api-coverage.md](api-coverage.md) | Mocked contract inventory of the 33 Regrid OpenAPI v2.0.0 US/CA operations |
| [model-coverage.md](model-coverage.md) | `TypedRegridClient` response model parity, addon fields, and unknown-field preservation |
| [parcel-schema-guidance.md](parcel-schema-guidance.md) | US parcel schema categories, SQL datatypes, and query-filter interpretation notes |
| [utfgrid.md](utfgrid.md) | TileJSON-driven UTFGrid discovery, URL validation, and `token` query-param handling |
| [reference.md](reference.md) | Unofficial condensed developer notes from the Regrid OpenAPI v2.0.0 and Tileserver docs |

## Project & Maintainer Guides

| Document | Covers |
| --- | --- |
| [architecture.md](architecture.md) | SDK, CLI, offline helper, and plugin module boundaries and data flow |
| [verification.md](verification.md) | Development commands, CI matrix, release snapshots, and bounded live smoke tests |
| [todos.md](todos.md) | Prioritized open verification gates, host checks, and deferred feature backlog |

## Architecture Decisions & Proposals

Settled architectural records live in [adr/README.md](adr/README.md) (ADRs `0001`–`0008`); open and implemented design spikes live in `proposals/`:

| Document | Status | Topic |
| --- | --- | --- |
| [adr/README.md](adr/README.md) | Accepted | Index of Architecture Decision Records `0001`–`0008` |
| [proposals/017-sdk-bounded-pager.md](proposals/017-sdk-bounded-pager.md) | Implemented | Opt-in `regrid.paging` bounded pager and `TypedRegridClient` property parity |
| [proposals/018-offline-field-catalog-and-addons.md](proposals/018-offline-field-catalog-and-addons.md) | Implemented | Complete offline US parcel catalog metadata and 4 addon schema snapshots |
| [proposals/019-header-auth-parcel-api-v2.md](proposals/019-header-auth-parcel-api-v2.md) | Implemented | `x-regrid-token` header authentication for Parcel API v2 |
| [proposals/020-headless-map-qa-and-p2-commands.md](proposals/020-headless-map-qa-and-p2-commands.md) | Implemented | Headless Playwright map QA, `owner-portfolio` command, and `county-freshness` deferral |
| [proposals/021-county-coverage-helper.md](proposals/021-county-coverage-helper.md) | Proposed | County-level parcel attribute fill-rate lookup (`DIR-04` Phase B; awaiting decision) |
| [proposals/022-stdlib-offline-query-validation.md](proposals/022-stdlib-offline-query-validation.md) | Implemented | Stdlib offline `/parcels/query` filter validation in `regrid.offline.fields` |

## Related Project Docs

- Root: [README.md](../README.md) · [CONTRIBUTING.md](../CONTRIBUTING.md) · [AGENTS.md](../AGENTS.md) · [SECURITY.md](../SECURITY.md) · [changelog.md](../changelog.md)
- Roadmap & Plugin: [plans/README.md](../plans/README.md) · [plugins/regrid-research/README.md](../plugins/regrid-research/README.md)
