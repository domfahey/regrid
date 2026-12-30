# 0008: Explicit-Cache Safety and Atomic Publication for `/verse` Freshness

- **Status:** Accepted
- **Date:** 2026-12-13 (introduced in `623c5e8`, `2026-11-19`; cache-safety hardening in `931f1d8`, `1e245c2`, `ee5e922`, `2026-12-13`)

## Context

Regrid's `/verse` endpoint returns county-level refresh dates (`last_refresh`, `assessor_data_date`, `usps_data_date`) for all US counties in a single response. Caching `/verse` locally avoids repeated fetches, but users may supply an explicit `--cache FILE` path that could point to an unrelated file (such as a saved parcel response), a symlink, or a path modified concurrently during a slow network request. Additionally, freshness reporting must not opine on whether county data is "stale" for a user's legal or underwriting purpose.

## Decision

Report published dates strictly without staleness judgements, and enforce defensive cache ownership and atomic publication in `src/regrid/offline/freshness.py` and `src/regrid/cli.py`:

- **Dates only:** Both `regrid freshness` and standalone `freshness.py` report Regrid's published county dates without staleness verdicts; `regrid freshness` additionally reports `verse_retrieved_at` (with `cache: hit|miss`) and uses `--max-age-days` solely to control cache refetching (default 30 days, scoped per `--base-url`).
- **Usability gate before write:** Responses must pass `is_verse_response()` (matching the exact single unwrap used by `county_dates()`, tolerating explicit-null optional fields) before being cached; malformed `/verse` responses fail without replacing an existing cache.
- **Explicit vs managed cache policy:** Only the managed default cache (`~/.cache/regrid/verse.json` or `%LOCALAPPDATA%\regrid\verse.json`) may replace a corrupt file. An explicit `--cache` path is checked before dispatch (`is_replaceable_cache()`) and rechecked after staging (`read_cache()` verifies regular file via `O_NOFOLLOW | O_NONBLOCK`, `samestat`, and unchanged inode/size/mtime/ctime after decoding).
- **No-clobber publication:** New explicit caches publish via `os.link(staged, path)` (falling back to Windows `os.rename`, which refuses existing destinations, or POSIX exclusive creation `open(path, "x", 0o600)` with verified partial-write cleanup). Unrelated files, symlinks, or newly-appeared entries trigger a warning without overwriting while still returning the fetched county dates.

## Consequences

- **Positive:** Protects user files and symlinks from accidental overwrite even under `--refresh` or concurrent changes, distinguishes blocked parent directories from destination conflicts, and works across filesystems without hard links.
- **Negative:** On POSIX, the final post-staging check and `os.replace()` remain two separate filesystem operations, so callers should avoid concurrent writes to the same explicit cache path; fallback exclusive creation on linkless POSIX filesystems can briefly expose incomplete JSON to concurrent readers (treated as a cache miss).

## References

- [docs/architecture.md](../architecture.md#validation-and-compatibility)
- `src/regrid/offline/freshness.py`, `src/regrid/cli.py`
