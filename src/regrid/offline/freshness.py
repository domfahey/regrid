"""County data-date lookup from a saved Regrid /verse response.

Uses only the standard library, makes no network requests, and never reads credentials.
It reports the dates Regrid publishes and never judges whether data is stale.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import stat
import sys
import tempfile
from collections.abc import Mapping, Sequence
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, TypeGuard

MAX_AGE_DAYS_LIMIT = 36500
FUTURE_SKEW = timedelta(minutes=5)
DATE_KEYS = ("last_refresh", "assessor_data_date", "usps_data_date")
_MAX_JSON_DEPTH = 1_000


def _dumps_indented(value: dict[str, Any]) -> str:
    """Serialize indented JSON while capping container depth against O(depth^2) expansion."""
    stack: list[tuple[Any, int]] = [(value, 0)]
    while stack:
        current, depth = stack.pop()
        if depth >= _MAX_JSON_DEPTH:
            raise RecursionError("JSON nesting depth limit exceeded")
        children = current.values() if isinstance(current, dict) else current
        next_depth = depth + 1
        for item in children:
            if isinstance(item, (dict, list, tuple)):
                stack.append((item, next_depth))
    text = json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False)
    text.encode("utf-8")
    return text


class FreshnessError(ValueError):
    """A diagnostic containing only fixed invariants or a county path."""


class CacheConflictError(FileExistsError):
    """The destination itself is occupied and cannot be replaced."""


def county_path(path: str) -> str:
    """Return the first three segments of a US path: /us/<state>/<county>."""
    segments = path.split("/") if isinstance(path, str) else []
    if (
        len(segments) < 4
        or segments[0] != ""
        or segments[1] != "us"
        or not all(segment.strip() for segment in segments[2:4])
    ):
        raise FreshnessError("Expected a US path with state and county, e.g. /us/nj/camden")
    return "/".join(segments[:4])


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _features(verse: object) -> list[object]:
    # The real /verse body wraps the collection under "verse"; a bare collection also works.
    if isinstance(verse, dict) and isinstance(wrapped := verse.get("verse"), dict):
        verse = wrapped
    if isinstance(verse, dict) and isinstance(features := verse.get("features"), list):
        return features
    return [verse]


def is_verse_response(verse: object) -> TypeGuard[dict[str, Any]]:
    """Require a usable county entry, independent of which county was requested."""
    if not isinstance(verse, dict):
        return False
    wrapped = verse.get("verse")
    if wrapped is not None and not isinstance(wrapped, dict):
        return False
    body = wrapped if isinstance(wrapped, dict) else verse
    if (
        wrapped is not None
        or body.get("type") == "FeatureCollection"
        or body.get("features") is not None
    ):
        if body.get("type", "FeatureCollection") != "FeatureCollection" or not isinstance(
            body.get("features"), list
        ):
            return False
    # Use the same single unwrap as county_dates, including explicit-null optional fields.
    for feature in _features(verse):
        if not isinstance(feature, dict) or feature.get("type", "Feature") != "Feature":
            continue
        props = feature.get("properties")
        if isinstance(props, dict) and isinstance(path := props.get("path"), str):
            with suppress(FreshnessError):
                if county_path(path) == path:
                    return True
    return False


def county_dates(verse: dict[str, Any], path: str) -> dict[str, Any]:
    """Return the county's published dates, matching ``properties.path`` exactly."""
    county = county_path(path)
    for feature in _features(verse):
        if not isinstance(feature, dict) or feature.get("type", "Feature") != "Feature":
            continue
        properties = feature.get("properties")
        if isinstance(properties, dict) and properties.get("path") == county:
            return {
                "path": county,
                "county": _text(properties.get("county")),
                "state": _text(properties.get("state")),
                **{key: _text(properties.get(key)) for key in DATE_KEYS},
            }
    raise FreshnessError(f"No verse entry found for {county}")


def default_cache_path(env: Mapping[str, str] | None = None, os_name: str | None = None) -> Path:
    """Default verse cache: %LOCALAPPDATA% on Windows, else XDG_CACHE_HOME or ~/.cache."""
    env = os.environ if env is None else env
    platform_name = os.name if os_name is None else os_name
    if platform_name == "nt":
        candidate = env.get("LOCALAPPDATA") or ""
        pure = PureWindowsPath(candidate)
        valid = (
            "\x00" not in candidate
            and pure.is_absolute()
            and len(pure.drive) == 2
            and pure.drive[0].isascii()
            and pure.drive[0].isalpha()
            and pure.drive[1] == ":"
        )
        base = candidate if valid else str(Path.home() / "AppData" / "Local")
    else:
        candidate = env.get("XDG_CACHE_HOME") or ""
        valid = "\x00" not in candidate and PurePosixPath(candidate).is_absolute()
        base = candidate if valid else str(Path.home() / ".cache")
    return Path(base) / "regrid" / "verse.json"


def check_max_age_days(value: object) -> float:
    """Return ``value`` as a float, or raise ValueError unless it is finite and in 0..36500."""
    if isinstance(value, bool):
        raise ValueError(f"max_age_days must be a finite number between 0 and {MAX_AGE_DAYS_LIMIT}")
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        number = math.nan
    if not math.isfinite(number) or not 0 <= number <= MAX_AGE_DAYS_LIMIT:
        raise ValueError(f"max_age_days must be a finite number between 0 and {MAX_AGE_DAYS_LIMIT}")
    return number


def is_stale(retrieved_at: str, max_age_days: float, now: datetime | None = None) -> bool:
    """True when ``retrieved_at`` is older than ``max_age_days`` or cannot be parsed.

    ``max_age_days`` is checked first, before ``retrieved_at`` is parsed: it must be a finite
    number from 0 to 36500, otherwise ValueError is raised.
    """
    limit = timedelta(days=check_max_age_days(max_age_days))
    try:
        when = datetime.fromisoformat(retrieved_at.replace("Z", "+00:00"))
    except ValueError:
        return True
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    age = (now or datetime.now(UTC)) - when
    # A timestamp in the future beyond a small clock skew cannot be trusted.
    return age > limit or age < -FUTURE_SKEW


def _open_cache(path: str, flags: int) -> int:
    # The entry may have changed to a symlink or FIFO since lstat.
    return os.open(path, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))


def _cache_version(info: os.stat_result) -> tuple[int, ...]:
    # Reading may update atime. A rewrite can keep both the inode and the size.
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _read_regular(path: Path, expected: os.stat_result, limit: int) -> str | None:
    if not stat.S_ISREG(expected.st_mode):
        return None
    with open(path, encoding="utf-8", opener=_open_cache) as stream:
        if not os.path.samestat(expected, os.fstat(stream.fileno())):
            return None
        return stream.read(limit)


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise FreshnessError("Duplicate JSON object key")
    return result


def read_cache(path: Path, base_url: str | None = None) -> tuple[str, dict[str, Any]] | None:
    """Return ``(retrieved_at, response)`` or None if the cache is absent or unusable.

    When ``base_url`` is given (trailing slashes ignored), a cache stored for a different
    (or no) base URL is a miss.
    """
    try:
        path = Path(path)
        before = path.lstat()
        # Do not follow concurrent appends while reading this snapshot.
        raw = _read_regular(path, before, before.st_size)
        if raw is None:
            return None
        data = json.loads(raw, object_pairs_hook=_unique_object)
        if not isinstance(data, dict):
            return None
        retrieved_at, response = data.get("retrieved_at"), data.get("response")
        if not isinstance(retrieved_at, str) or not is_verse_response(response):
            return None
        if base_url is not None and data.get("base_url") != base_url.rstrip("/"):
            return None
        # The decoded document must still describe the file at this path.
        if _cache_version(before) != _cache_version(path.lstat()):
            return None
    except (OSError, ValueError, RecursionError):
        return None
    return retrieved_at, response


def is_replaceable_cache(path: Path) -> bool:
    """Allow an absent path or an existing verse cache, regardless of host or age."""
    return not os.path.lexists(path) or read_cache(path) is not None


def _discard_partial(path: Path, created: os.stat_result, body: str) -> None:
    """Clean up a failed exclusive write only if the file still holds our bytes."""
    with suppress(OSError, UnicodeError):
        current = path.lstat()
        if not os.path.samestat(created, current):
            return
        partial = _read_regular(path, current, len(body) + 1)
        if partial is not None and body.startswith(partial):
            if _cache_version(current) == _cache_version(path.lstat()):
                path.unlink()


def _publish_new(path: Path, staged: str, body: str) -> None:
    """Create a cache without replacing any entry that appeared during the request."""
    try:
        os.link(staged, path)
        return
    except FileExistsError:
        raise
    except OSError:
        if os.name == "nt":
            # Unlike POSIX rename, Windows rename refuses an existing destination.
            os.rename(staged, path)
            return

    # No hard links. Exclusive creation keeps no-clobber semantics, though another
    # reader can see incomplete JSON until close and treat it as a cache miss.
    created = None
    try:
        with open(path, "x", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as stream:
            created = os.fstat(stream.fileno())
            stream.write(body)
    except BaseException:
        if created is not None:
            _discard_partial(path, created, body)
        raise


def write_cache(
    path: Path,
    retrieved_at: str,
    response: dict[str, Any],
    base_url: str | None = None,
    *,
    replace: bool = True,
    managed: bool = False,
) -> None:
    """Publish a staged cache. Only the managed default may replace a corrupt cache.

    Pass replace=False for an explicit path that was absent before the request.
    """
    if not is_verse_response(response):
        raise FreshnessError("Invalid verse response")
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    base_url = base_url.rstrip("/") if base_url is not None else None
    document = {"retrieved_at": retrieved_at, "base_url": base_url, "response": response}
    body = json.dumps(document, allow_nan=False) + "\n"
    handle, temp_name = tempfile.mkstemp(dir=path.parent, prefix=".verse-", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as temp:
            temp.write(body)
        # Recheck ownership after staging, just before replacing an existing cache.
        if replace and (managed or read_cache(path) is not None):
            os.replace(temp_name, path)
        else:
            try:
                _publish_new(path, temp_name, body)
            except FileExistsError as exc:
                # Creating a parent directory can also raise FileExistsError.
                raise CacheConflictError from exc
    finally:
        with suppress(OSError):
            os.unlink(temp_name)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report county data dates from a verse response.")
    commands = parser.add_subparsers(dest="command", required=True)
    county = commands.add_parser("county", help="Show a county's published data dates")
    county.add_argument("verse", help="Saved /verse response JSON")
    county.add_argument("--path", required=True, help="Regrid path, e.g. /us/nj/camden")
    args = parser.parse_args(argv)
    try:
        if not args.verse:
            raise ValueError("Verse path cannot be empty")
        document = json.loads(
            Path(args.verse).read_text(encoding="utf-8"), object_pairs_hook=_unique_object
        )
        result = county_dates(document, args.path)
        text = _dumps_indented(result)
        print(text)
    except (OSError, ValueError, RecursionError) as exc:
        print(f"freshness: {' '.join(str(exc).split()) or type(exc).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
