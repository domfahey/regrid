# 0001: US Parcel Scope Only

- **Status:** Accepted
- **Date:** 2026-11-18 (formalized in `b54e907`; maintained across SDK `0.3.0`–`0.10.0` and plugin `0.5.2`–`0.9.14`)

## Context

The supplied Regrid v2 OpenAPI specification includes 21 US/global operations and 12 Canadian operations (11 `/ca/...` routes plus `GET /schemas/ca`), while Regrid also publishes separate Global (international) and Batch Processing APIs. Expanding all surfaces would dilute field-catalog accuracy, map validation bounds, and Claude plugin routing while increasing maintenance and test costs.

## Decision

Prioritize US parcel data across the SDK, CLI, offline helpers, field catalog, and Claude plugin:

- Keep existing Canadian routes working in the SDK and CLI (`country="ca"`, `/ca/...`, `schema("ca")`) for backwards compatibility, but do not extend them.
- Keep Regrid Global and Batch Processing APIs out of scope unless explicitly requested by the maintainer.
- Enforce US-only scope in the offline map/export helpers (checking both `properties.path` and `properties.fields.path` for `/us/` prefixes plus coarse US coordinate bounding boxes), the `/verse` freshness helper (`county_path()`), the packaged 169-field US parcel catalog and four US addon catalogs, and the Regrid Research skill and evaluation suites (enforced by automated Canadian-route guards in `plugins/regrid-research/evals/run.py`).

## Consequences

- **Positive:** Tight, verifiable US-only contracts for parcel fields, coordinate/path validation, and plugin trigger routing (`trigger_13` rejects non-US prompts cleanly).
- **Negative:** Non-US parcel workflows cannot use the Claude plugin, offline map renderer, or field catalog without an explicit scope expansion.

## References

- [README.md](../../README.md#scope)
- [docs/architecture.md](../architecture.md)
- [docs/api-coverage.md](../api-coverage.md)
- [docs/todos.md](../todos.md#not-doing-left-out-on-purpose)
