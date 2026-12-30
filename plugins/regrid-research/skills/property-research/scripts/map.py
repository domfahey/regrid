"""Offline parcel map renderer: validates a saved Regrid response and writes an HTML page.

Uses only the standard library, makes no network requests, and never reads credentials.
The generated page loads Leaflet and Esri imagery in the viewer's browser.
"""

from __future__ import annotations

import argparse
import csv
import errno
import html
import io
import itertools
import json
import math
import os
import re
import secrets
import sys
import unicodedata
from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from fractions import Fraction
from pathlib import Path
from typing import Any, NoReturn

R = 6378137.0
SQFT_PER_SQM = 10.763910416709722
# Coarse (west, south, east, north) boxes that catch corrupted coordinates. They cannot
# separate border regions from Canada or Mexico; the parcel path enforces US scope.
US_BOUNDS: tuple[tuple[float, float, float, float], ...] = (
    (-125.0, 24.3, -66.5, 49.5),  # contiguous states
    (-180.0, 51.0, -129.9, 71.6),  # Alaska
    (172.0, 51.0, 180.0, 53.5),  # western Aleutians
    (-178.5, 18.8, -154.7, 28.5),  # Hawaii
    (-68.0, 17.6, -64.5, 18.6),  # Puerto Rico and US Virgin Islands
    (144.5, 13.0, 146.5, 21.0),  # Guam and Northern Mariana Islands
    (-171.2, -14.7, -168.0, -11.0),  # American Samoa
)
OUTSIDE_US = "Geometry lies outside the United States"


class MapError(ValueError):
    """A diagnostic containing only fixed invariants."""


def _reject_non_finite(_token: str) -> NoReturn:
    raise MapError("Response contains a value that is not JSON (NaN or Infinity)")


def _finite_float(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        _reject_non_finite(token)
    return value


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise MapError("Duplicate JSON object key")
    return result


def _load_json(path: Path, invalid_message: str) -> Any:
    try:
        return json.loads(
            Path(path).read_text(encoding="utf-8"),
            parse_constant=_reject_non_finite,
            parse_float=_finite_float,
            object_pairs_hook=_unique_object,
        )
    except MapError:
        raise
    except RecursionError as exc:
        raise MapError(_TOO_DEEP_ERROR) from exc
    except ValueError as exc:
        raise MapError(invalid_message) from exc


def load_features(document: object) -> list[dict[str, Any]]:
    if not isinstance(document, dict):
        raise MapError("Expected a Regrid parcel response with parcels.features")
    parcels = document.get("parcels")
    features = parcels.get("features") if isinstance(parcels, dict) else None
    if not isinstance(features, list):
        raise MapError("Expected a Regrid parcel response with parcels.features")
    if not features:
        raise MapError("Response contains no parcels")
    return features


def _finite(value: object) -> float | None:
    if type(value) not in {int, float}:
        return None
    try:
        number = float(value)  # type: ignore[arg-type]
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def parse_finite(value: object) -> float | None:
    """A finite number from a JSON number or numeric string; anything else is None."""
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            return None
    return _finite(value)


def _in_us(lon: float, lat: float) -> bool:
    return any(
        west <= lon <= east and south <= lat <= north for west, south, east, north in US_BOUNDS
    )


def _validate_path_chars(target: Path | str, *, message: str) -> Path:
    path = Path(target)
    raw = str(path)
    if "\x00" in raw:
        raise MapError(message)
    try:
        raw.encode("utf-8")
        os.fsencode(path)
    except (UnicodeEncodeError, ValueError):
        raise MapError(message) from None
    return path


def same_file_key(path: Path | str) -> str:
    """A path's identity for collision checks: resolved, NFC-normalised and case-folded.

    Conservative on case-sensitive filesystems: names differing only by case collide.
    """
    checked = _validate_path_chars(path, message="Invalid path")
    try:
        resolved = unicodedata.normalize("NFC", str(checked.resolve()))
        try:
            # Python 3.13+ resolve() no longer raises on a loop, so probe explicitly.
            os.stat(checked)
        except (FileNotFoundError, NotADirectoryError):  # missing output; reported by the caller
            pass
    except RuntimeError as exc:  # Python <= 3.12 resolve() on a symlink loop
        raise MapError("Path contains a symlink loop") from exc
    except OSError as exc:
        if exc.errno == errno.ELOOP or getattr(exc, "winerror", None) == 1921:
            raise MapError("Path contains a symlink loop") from exc
        raise MapError(f"Cannot resolve path: {exc.strerror or type(exc).__name__}") from exc
    return os.path.normcase(resolved).casefold()


def _validate_position(position: object) -> None:
    # RFC 7946 positions may carry altitude after longitude and latitude; it is ignored.
    if not isinstance(position, list) or len(position) < 2:
        raise MapError("Geometry positions must start with longitude and latitude")
    if not all(_finite(value) is not None for value in position):
        raise MapError("Geometry coordinates must be finite numbers")
    if not _in_us(position[0], position[1]):
        raise MapError(OUTSIDE_US)


def _validate_ring(ring: object) -> None:
    if not isinstance(ring, list) or len(ring) < 4:
        raise MapError("Polygon rings need at least four positions")
    for position in ring:
        _validate_position(position)
    if ring[0] != ring[-1]:
        raise MapError("Polygon rings must be closed")


def _validate_polygon(polygon: object) -> None:
    if not isinstance(polygon, list) or not polygon:
        raise MapError("Invalid geometry coordinates")
    for ring in polygon:
        _validate_ring(ring)


def _polygons(geometry: dict[str, Any]) -> list[Any]:
    return (
        geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
    )


def _validate_structure(geometry: object) -> dict[str, Any]:
    if not isinstance(geometry, dict):
        raise MapError("Unsupported geometry type")
    kind = geometry.get("type")
    coordinates = geometry.get("coordinates")
    if kind == "Polygon":
        _validate_polygon(coordinates)
    elif kind == "MultiPolygon":
        if not isinstance(coordinates, list) or not coordinates:
            raise MapError("Invalid geometry coordinates")
        for polygon in coordinates:
            _validate_polygon(polygon)
    else:
        raise MapError("Unsupported geometry type")
    return geometry


def _prune_geometry_with_area(geometry: object) -> tuple[dict[str, Any], list[str], float]:
    """Validate a geometry, drop degenerate rings, and return (geometry, warnings, area_m2)."""
    valid = _validate_structure(geometry)
    warnings: list[str] = []
    kept: list[Any] = []
    polygon_areas: list[float] = []
    for polygon in _polygons(valid):
        outer, *holes = polygon
        outer_area = _ring_area_m2(outer)
        if outer_area < MIN_RING_AREA_M2:
            if any(_ring_area_m2(hole) >= MIN_RING_AREA_M2 for hole in holes):
                raise MapError("Polygon has nonpositive net area")
            warnings.append(DEGENERATE)
            continue
        rings = [outer]
        ring_areas = [outer_area]
        for hole in holes:
            hole_area = _ring_area_m2(hole)
            if hole_area >= MIN_RING_AREA_M2:
                rings.append(hole)
                ring_areas.append(hole_area)
            else:
                warnings.append(DEGENERATE)
        net_area = _polygon_area_m2(rings, ring_areas=ring_areas)
        if net_area <= 0:
            raise MapError("Polygon has nonpositive net area")
        kept.append(rings)
        polygon_areas.append(net_area)
    if not kept:
        raise MapError("Polygon ring has zero area")
    area_m2 = sum(polygon_areas)
    if not warnings:
        return valid, [], area_m2
    coordinates = kept if valid["type"] == "MultiPolygon" else kept[0]
    return {**valid, "coordinates": coordinates}, warnings, area_m2


def prune_geometry(geometry: object) -> tuple[dict[str, Any], list[str]]:
    """Validate a geometry and drop degenerate rings; returns (geometry, warnings).

    A ring is degenerate when it encloses under 0.01 square metres. Degenerate holes and
    degenerate member polygons are dropped, each with a warning. Raise MapError when a
    retained polygon has nonpositive net area or no non-degenerate polygon remains.
    """
    pruned, warnings, _ = _prune_geometry_with_area(geometry)
    return pruned, warnings


def validate_geometry(geometry: object) -> None:
    prune_geometry(geometry)


def _wrap(delta: float) -> float:
    """Shortest longitude step, so rings crossing 180 degrees are measured correctly."""
    return math.remainder(delta, 360.0)


def _collinear_middle(a: list[float], b: list[float], c: list[float]) -> bool:
    """Whether round-trip decimal coordinates put b exactly on the shortest edge a-c."""
    ax, cx = _wrap(a[0] - b[0]), _wrap(c[0] - b[0])
    ay, cy = a[1] - b[1], c[1] - b[1]
    crosses_seam = abs(a[0] - b[0]) > 180 or abs(c[0] - b[0]) > 180
    if not crosses_seam:
        if ax * cx > 0 or ay * cy > 0 or abs(ax - cx) >= 180:
            return False
        if (ay == 0 and cy == 0) or (ax == 0 and cx == 0):
            return True
        left, right = ax * cy, ay * cx
        # Bound coordinate conversion, subtraction and product roundoff only to skip
        # obvious corners. Exact decimal arithmetic below decides whether to collapse.
        error = 4 * max(math.ulp(value) for point in (a, b, c) for value in point[:2])
        bound = error * (abs(ax) + abs(ay) + abs(cx) + abs(cy) + 2 * error)
        bound += 8 * sys.float_info.epsilon * (abs(left) + abs(right))
        if abs(left - right) > bound:
            return False
    exact_ax = (Fraction(str(a[0])) - Fraction(str(b[0])) + 180) % 360 - 180
    exact_cx = (Fraction(str(c[0])) - Fraction(str(b[0])) + 180) % 360 - 180
    exact_ay = Fraction(str(a[1])) - Fraction(str(b[1]))
    exact_cy = Fraction(str(c[1])) - Fraction(str(b[1]))
    return (
        exact_ax * exact_cy == exact_ay * exact_cx
        and exact_ax * exact_cx <= 0
        and exact_ay * exact_cy <= 0
        and abs(exact_ax - exact_cx) < 180
    )


def _area_ring(ring: list[list[float]]) -> list[list[float]]:
    """Remove exact straight-edge subdivisions for measurement, leaving input untouched."""
    points: list[list[float]] = []
    for point in ring[:-1]:
        while len(points) >= 2 and _collinear_middle(points[-2], points[-1], point):
            points.pop()
        points.append(point)
    ends = deque(points)
    while len(ends) >= 3:
        if _collinear_middle(ends[-2], ends[-1], ends[0]):
            ends.pop()
        elif _collinear_middle(ends[-1], ends[0], ends[1]):
            ends.popleft()
        else:
            break
    return [*ends, ends[0]]


def _ring_area_m2(ring: list[list[float]]) -> float:
    # Give the same ring the same area when its starting vertex or winding changes.
    # Equivalent boundaries also need identical terms when edges have extra vertices.
    ring = _area_ring(ring)
    total = math.fsum(
        math.radians(_wrap(lon2 - lon1))
        * (2 + (math.sin(math.radians(lat1)) + math.sin(math.radians(lat2))))
        for (lon1, lat1, *_), (lon2, lat2, *_) in itertools.pairwise(ring)
    )
    return abs(total) * R * R / 2


def _twice_planar_area(ring: list[list[float]]) -> Fraction:
    """Exact shoelace area in decimal degrees, with shortest longitude steps."""
    points = ((Fraction(str(p[0])), Fraction(str(p[1]))) for p in ring)
    x, y = next(points)
    total = Fraction()
    for next_x, next_y in points:
        total += ((next_x - x + 180) % 360 - 180) * (next_y + y)
        x, y = next_x, next_y
    return abs(total)


def _polygon_area_m2(polygon: list[list[list[float]]], *, ring_areas: list[float]) -> float:
    area = ring_areas[0] - math.fsum(ring_areas[1:])
    # Adjacent holes can tile the shell even when their separately rounded spherical
    # areas leave a sliver. Check the sign exactly without rounding small gaps to zero.
    if area > 0 and len(polygon) > 2:
        outer, *holes = polygon
        if sum(_twice_planar_area(hole) for hole in holes) >= _twice_planar_area(outer):
            return 0.0
    return area


def geometry_area_sqft(geometry: dict[str, Any]) -> float:
    """Spherical area in square feet after validating and pruning degenerate rings."""
    return _prune_geometry_with_area(geometry)[2] * SQFT_PER_SQM


def _recorded_sqft(value: Any) -> float | None:
    number = parse_finite(value)
    return number if number is not None and number > 0 else None


def area_check(
    feature: dict[str, Any], tolerance: float = 0.05, *, computed_sqft: float | None = None
) -> dict[str, Any]:
    """Compare computed and recorded area; callers must run validate_geometry first."""
    geometry = feature.get("geometry")
    fields = _fields(feature)
    recorded = _recorded_sqft(fields.get("ll_gissqft"))
    if geometry is None:
        computed = None
    elif computed_sqft is not None:
        computed = computed_sqft
    else:
        try:
            _, _, area_m2 = _prune_geometry_with_area(geometry)
        except MapError:
            computed = None
        else:
            computed = area_m2 * SQFT_PER_SQM
    if computed is not None and (not math.isfinite(computed) or computed <= 0):
        computed = None
    if computed is None or recorded is None:
        return {
            "status": "unavailable",
            "computed_sqft": computed,
            "recorded_sqft": recorded,
            "ratio": None,
        }
    ratio = computed / recorded
    if not math.isfinite(ratio):
        return {
            "status": "unavailable",
            "computed_sqft": computed,
            "recorded_sqft": recorded,
            "ratio": None,
        }
    status = "ok" if abs(computed - recorded) / recorded <= tolerance else "mismatch"
    return {"status": status, "computed_sqft": computed, "recorded_sqft": recorded, "ratio": ratio}


LEAFLET_BASE = "https://unpkg.com/leaflet@1.9.4/dist/"
LEAFLET_CSS_SRI = "sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY="
LEAFLET_JS_SRI = "sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo="
MIN_RING_AREA_M2 = 0.01
DEGENERATE = "Degenerate ring skipped"
MISSING = "not in record"
NO_BOUNDARY = "No boundary on file for this parcel"
FOOTER = (
    "Imagery date may differ from the parcel record. "
    "Recorded owner is not necessarily the beneficial owner."
)
TILE_URL = (
    "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
)
ATTRIBUTION = (
    "Tiles &copy; Esri &mdash; Source: Esri, Maxar, Earthstar Geographics, "
    "and the GIS User Community"
)
COLORS = ("#ffeb3b", "#ff5722", "#00e5ff", "#76ff03", "#e040fb", "#ff4081")


def select_features(
    features: list[dict[str, Any]], *, index: int | None, all_candidates: bool
) -> list[dict[str, Any]]:
    if index is not None and all_candidates:
        raise MapError("Use --feature or --all-candidates, not both")
    if index is not None:
        if not 0 <= index < len(features):
            raise MapError(f"Feature index must be between 0 and {len(features) - 1}")
        return [features[index]]
    if all_candidates or len(features) == 1:
        return list(features)
    raise MapError("Response has several parcels; choose one with --feature or --all-candidates")


def _fields(feature: dict[str, Any]) -> dict[str, Any]:
    properties = feature.get("properties")
    fields = properties.get("fields") if isinstance(properties, dict) else None
    return fields if isinstance(fields, dict) else {}


def _parcel_path(feature: dict[str, Any], fields: dict[str, Any]) -> Any:
    """Use the property path when present, otherwise the cataloged field path."""
    properties = feature.get("properties")
    path = properties.get("path") if isinstance(properties, dict) else None
    return path if isinstance(path, str) and path else fields.get("path")


def _check_us_paths(feature: dict[str, Any], *, prefix: str = "") -> None:
    """Both explicit path locations must respect US scope, including conflicting records."""
    properties = feature.get("properties")
    fields = properties.get("fields") if isinstance(properties, dict) else None
    for source in (properties, fields):
        path = source.get("path") if isinstance(source, dict) else None
        if isinstance(path, str) and path and not path.startswith("/us/"):
            raise MapError(f"{prefix}{OUTSIDE_US}")


def uuid_key(value: str) -> str:
    """Compare standard and compact UUIDs by value, leaving opaque IDs untouched."""
    if re.fullmatch(r"[0-9a-fA-F]{32}|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", value):
        return value.replace("-", "").lower()
    return value


def feature_uuid(feature: Any) -> str | None:
    """The parcel's non-blank ll_uuid from ``properties``, ``properties.fields``, or the root."""
    if not isinstance(feature, dict):
        return None
    properties = feature.get("properties")
    fields = properties.get("fields") if isinstance(properties, dict) else None
    for source in (properties, fields, feature):
        value = source.get("ll_uuid") if isinstance(source, dict) else None
        if isinstance(value, str) and value.strip():
            return value
    return None


def _text(value: object) -> str:
    return MISSING if value is None or value == "" else str(value)


def fallback_point(feature: dict[str, Any]) -> list[float] | None:
    """The feature's numeric (lat, lon) fields when inside US bounds, else None."""
    fields = _fields(feature)
    lat, lon = parse_finite(fields.get("lat")), parse_finite(fields.get("lon"))
    if lat is None or lon is None or not _in_us(lon, lat):
        return None
    return [lat, lon]


def _geometry_lons(geometry: dict[str, Any]) -> list[float]:
    return [p[0] for polygon in _polygons(geometry) for ring in polygon for p in ring]


def _display_geometry(
    geometry: dict[str, Any], *, shift_antimeridian: bool = False
) -> dict[str, Any]:
    """Strip unchecked GeoJSON members and optionally shift western longitudes east by +360."""
    polygons = _polygons(geometry)
    if not shift_antimeridian:
        return {"type": geometry["type"], "coordinates": geometry["coordinates"]}

    def shift(position: list[float]) -> list[float]:
        return [position[0] + 360 if position[0] < 0 else position[0], *position[1:]]

    shifted = [[[shift(p) for p in ring] for ring in polygon] for polygon in polygons]
    coordinates = shifted if geometry["type"] == "MultiPolygon" else shifted[0]
    return {"type": geometry["type"], "coordinates": coordinates}


def _needs_antimeridian_shift(
    items: Sequence[dict[str, Any]], neighbours: Sequence[dict[str, Any]]
) -> bool:
    """Return True when displayed subject/neighbour longitudes span more than 180 degrees."""
    lons: list[float] = []
    for item in items:
        geom = item.get("geometry")
        if geom is not None:
            lons.extend(_geometry_lons(geom))
        point = item.get("point")
        if point is not None:
            lons.append(point[1])
    for neighbour in neighbours:
        geom = neighbour.get("geometry")
        if isinstance(geom, dict):
            lons.extend(_geometry_lons(geom))
    return bool(lons) and max(lons) - min(lons) > 180


def _feature_data(
    feature: dict[str, Any], label: str | None, retrieved_at: str | None
) -> dict[str, Any]:
    properties = feature.get("properties")
    properties = properties if isinstance(properties, dict) else {}
    fields = _fields(feature)
    facts = [
        ["Headline", _text(properties.get("headline"))],
        ["Owner", _text(fields.get("owner"))],
        ["Parcel number", _text(fields.get("parcelnumb"))],
        ["Path", _text(_parcel_path(feature, fields))],
        ["Last refreshed", _text(fields.get("ll_last_refresh"))],
        ["GIS acres", _text(fields.get("ll_gisacre"))],
        ["Retrieved", _text(retrieved_at)],
    ]
    geometry = feature.get("geometry")
    point = None
    if geometry is None:
        point = fallback_point(feature)
        if point is None:
            raise MapError(f"{label or 'Parcel'} has no boundary and no usable coordinates")
    return {
        "label": label,
        "title": _text(properties.get("headline")),
        "facts": facts,
        "geometry": None if geometry is None else _display_geometry(geometry),
        "point": point,
        "banner": (f"{label}: {NO_BOUNDARY}" if label else NO_BOUNDARY)
        if geometry is None
        else None,
    }


def _neighbour_data(feature: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    properties = feature.get("properties")
    properties = properties if isinstance(properties, dict) else {}
    geometry = feature.get("geometry")
    if geometry is None:
        raise MapError("Neighbour has no boundary")
    geometry, dropped = prune_geometry(geometry)
    fields = _fields(feature)
    data = {
        "title": _text(properties.get("headline")),
        "facts": [
            ["Address", _text(properties.get("headline"))],
            ["Owner", _text(fields.get("owner"))],
            ["Parcel number", _text(fields.get("parcelnumb"))],
            ["Path", _text(_parcel_path(feature, fields))],
        ],
        "geometry": _display_geometry(geometry),
    }
    return data, dropped


def _full_us_parcel_path(value: str) -> str | None:
    """Return a canonical US parcel path when its place segments and parcel ID are well-formed."""
    if not re.fullmatch(r"/us/(?:[^/\s]+/){3}[0-9]+", value):
        return None
    for segment in value.split("/")[2:5]:
        if (
            segment in {".", ".."}
            or "?" in segment
            or "#" in segment
            or any(unicodedata.category(ch)[0] == "C" for ch in segment)
        ):
            return None
    return value


def _map_identifiers(feature: dict[str, Any]) -> dict[str, str]:
    """Parcel identifiers in decreasing order of precedence."""
    keys: dict[str, str] = {}
    uuid = feature_uuid(feature)
    if uuid is not None:
        keys["ll_uuid"] = uuid_key(uuid)
    # Root feature IDs can change between responses. A parcel path needs the
    # numeric segment after the state, county and city to distinguish parcels.
    properties = feature.get("properties")
    raw_paths = [
        path
        for source in (properties, _fields(feature))
        if isinstance(source, dict) and isinstance(path := source.get("path"), str) and path
    ]
    full_paths = {p for path in raw_paths if (p := _full_us_parcel_path(path)) is not None}
    if len(full_paths) == 1:
        (candidate,) = full_paths
        if all(path == candidate or candidate.startswith(f"{path}/") for path in raw_paths):
            keys["path"] = candidate
    return keys


def load_neighbours(
    path: Path, subject_ids: Iterable[str | dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Exclude selected features or raw subject UUIDs from drawable neighbours."""
    if isinstance(subject_ids, (str, bytes, bytearray, Mapping)) or not isinstance(
        subject_ids, Iterable
    ):
        raise MapError("Subject identifiers must be a collection of parcel features or UUIDs")
    # Group by available identifiers so each comparison uses the strongest shared
    # key, even when only some of the selected candidates have a UUID.
    groups: dict[tuple[str, ...], dict[str, set[str]]] = {}
    for subject in subject_ids:
        if isinstance(subject, str):
            if not subject.strip():
                raise MapError("Subject UUID cannot be empty")
            keys = {"ll_uuid": uuid_key(subject)}
        elif isinstance(subject, dict):
            _check_us_paths(subject)
            keys = _map_identifiers(subject)
        else:
            raise MapError("Subject identifier must be a parcel feature or UUID string")
        group = groups.setdefault(tuple(keys), {})
        for name, value in keys.items():
            group.setdefault(name, set()).add(value)

    def is_subject(feature: dict[str, Any]) -> bool | None:
        """Return None if a selected parcel cannot be ruled out."""
        keys = _map_identifiers(feature)
        result: bool | None = False
        for group in groups.values():
            shared = next((name for name in keys if name in group), None)
            if shared is None:
                result = None
            elif keys[shared] in group[shared]:
                return True
        return result

    document = _load_json(path, "Neighbours file is not valid JSON")
    parcels = document.get("parcels") if isinstance(document, dict) else None
    features = parcels.get("features") if isinstance(parcels, dict) else None
    if not isinstance(features, list):
        raise MapError("Expected a Regrid parcel response with parcels.features")
    drawn: list[dict[str, Any]] = []
    warnings: list[str] = []
    for number, feature in enumerate(features):
        try:
            if not isinstance(feature, dict):
                raise MapError("Neighbour is not a parcel feature")
            _check_us_paths(feature)
            match = is_subject(feature)
            if match:
                continue
            data, dropped = _neighbour_data(feature)
        except MapError as exc:
            warnings.append(f"Neighbour {number} skipped: {exc}")
            continue
        drawn.append(data)
        if match is None:
            warnings.append(
                f"Neighbour {number} may repeat a selected parcel "
                "because no UUID or full parcel path can be compared"
            )
        warnings.extend(f"Neighbour {number}: {text}" for text in dropped)
    return drawn, warnings


_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Parcel map</title>
<link rel="stylesheet" href="__BASE__leaflet.css" integrity="__CSS_SRI__" crossorigin="">
<style>
html, body { height: 100%; margin: 0; font-family: system-ui, sans-serif; }
body { display: flex; flex-direction: column; }
#map { flex: 1 1 auto; min-height: 0; }
#overlay { position: absolute; top: 8px; left: 56px; right: 8px; z-index: 1000;
  max-width: 28rem; display: flex; flex-direction: column; gap: 6px; }
.banner { background: #fff3cd; color: #5c4400; border: 1px solid #e0b400;
  padding: 6px 10px; border-radius: 4px; font-size: 14px; }
#panel { background: rgba(255, 255, 255, 0.95); padding: 8px 10px; border-radius: 4px;
  font-size: 13px; max-height: 45vh; overflow: auto; }
#panel h2 { font-size: 14px; margin: 6px 0 2px; }
#panel dl { margin: 0; display: grid; grid-template-columns: max-content 1fr; gap: 2px 8px; }
#panel dt { font-weight: 600; }
#panel dd { margin: 0; overflow-wrap: anywhere; }
footer { flex: none; background: #222; color: #fff; font-size: 12px; padding: 4px 8px; }
</style>
</head>
<body>
<div id="map"></div>
<div id="overlay">
__WARNINGS__<div id="banners"></div>
<div id="panel"></div>
</div>
<footer>__FOOTER__</footer>
<script src="__BASE__leaflet.js" integrity="__JS_SRI__" crossorigin=""></script>
<script type="application/json" id="neighbour-data">__NEIGHBOURS__</script>
<script type="application/json" id="parcel-data">__DATA__</script>
<script>
(function () {
  var items = JSON.parse(document.getElementById("parcel-data").textContent);
  var colors = __COLORS__;
  var map = L.map("map");
  L.tileLayer("__TILES__", {
    maxZoom: 19,
    attribution: "__ATTRIBUTION__"
  }).addTo(map);
  var neighbours = JSON.parse(document.getElementById("neighbour-data").textContent);
  neighbours.forEach(function (item) {
    var layer = L.geoJSON(item.geometry, {
      style: { color: "#ffffff", weight: 1, fillOpacity: 0.05 }
    });
    var popup = document.createElement("div");
    popup.appendChild(el("strong", item.title));
    popup.appendChild(factList(item));
    layer.bindPopup(popup);
    layer.addTo(map);
  });
  var group = L.featureGroup().addTo(map);
  var panel = document.getElementById("panel");
  var banners = document.getElementById("banners");

  function el(tag, text) {
    var node = document.createElement(tag);
    node.textContent = text;
    return node;
  }

  function factList(item) {
    var dl = document.createElement("dl");
    item.facts.forEach(function (fact) {
      dl.appendChild(el("dt", fact[0]));
      dl.appendChild(el("dd", fact[1]));
    });
    return dl;
  }

  items.forEach(function (item, i) {
    var color = item.label ? colors[i % colors.length] : colors[0];
    var heading = item.label ? item.label + ": " + item.title : item.title;
    var layer = null;
    if (item.geometry) {
      layer = L.geoJSON(item.geometry, {
        style: { color: color, weight: 3, fillOpacity: 0.15 }
      });
    } else if (item.point) {
      layer = L.marker(item.point);
    }
    if (layer) {
      var popup = document.createElement("div");
      popup.appendChild(el("strong", heading));
      popup.appendChild(factList(item));
      layer.bindPopup(popup);
      layer.addTo(group);
    }
    if (item.banner) {
      banners.appendChild(el("div", item.banner)).className = "banner";
    }
    panel.appendChild(el("h2", heading));
    panel.appendChild(factList(item));
  });

  map.fitBounds(group.getBounds().pad(0.1), { maxZoom: 18 });
})();
</script>
</body>
</html>
"""


def _json_for_script(value: object) -> str:
    """JSON safe to embed in a script element: <, > and & never appear literally."""
    try:
        dumped = json.dumps(value, ensure_ascii=True, allow_nan=False)
    except ValueError as error:
        raise MapError("Map output contains a value that is not JSON (NaN or Infinity)") from error
    except RecursionError as error:
        raise MapError(_TOO_DEEP_ERROR) from error
    return dumped.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def render_html(
    features: list[dict[str, Any]],
    *,
    candidates: bool,
    retrieved_at: str | None,
    warnings: Sequence[str] = (),
    neighbours: Sequence[dict[str, Any]] = (),
) -> str:
    items = [
        _feature_data(feature, f"Candidate {number}" if candidates else None, retrieved_at)
        for number, feature in enumerate(features, 1)
    ]
    neighbour_items = list(neighbours)
    if _needs_antimeridian_shift(items, neighbour_items):
        for item in items:
            if item["geometry"] is not None:
                item["geometry"] = _display_geometry(item["geometry"], shift_antimeridian=True)
            if item["point"] is not None:
                lat, lon = item["point"]
                item["point"] = [lat, lon + 360 if lon < 0 else lon]
        neighbour_items = [
            {
                **neighbour,
                "geometry": _display_geometry(neighbour["geometry"], shift_antimeridian=True),
            }
            if isinstance(neighbour.get("geometry"), dict)
            else dict(neighbour)
            for neighbour in neighbour_items
        ]
    data = _json_for_script(items)
    neighbour_data = _json_for_script(neighbour_items)
    banners = "".join(
        f'<div class="banner" role="alert">{html.escape(text)}</div>\n' for text in warnings
    )
    replacements = {
        "__BASE__": LEAFLET_BASE,
        "__CSS_SRI__": LEAFLET_CSS_SRI,
        "__JS_SRI__": LEAFLET_JS_SRI,
        "__WARNINGS__": banners,
        "__FOOTER__": html.escape(FOOTER),
        "__COLORS__": json.dumps(list(COLORS)),
        "__TILES__": TILE_URL,
        "__ATTRIBUTION__": ATTRIBUTION,
        "__NEIGHBOURS__": neighbour_data,
        "__DATA__": data,
    }
    pattern = re.compile("|".join(re.escape(marker) for marker in replacements))
    return pattern.sub(lambda match: replacements[match.group(0)], _PAGE)


EXISTS = "Output file exists; pass --replace to overwrite it"


def _temp_file(directory: Path) -> tuple[int, Path]:
    # os.open applies the caller's umask to 0o666, matching a normally created file, without
    # changing the process-wide umask.
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    while True:
        name = directory / f".map-{secrets.token_hex(8)}.tmp"
        try:
            return os.open(name, flags, 0o666), name
        except FileExistsError:
            continue


def _encode_utf8(text: str, *, encoding: str, label: str) -> bytes:
    try:
        return text.encode(encoding)
    except UnicodeEncodeError:
        pass
    # Raise outside the except block so __context__ cannot retain the raw output text.
    raise MapError(f"{label} contains characters that cannot be encoded as UTF-8")


def _write_atomic(path: Path, content: str, *, replace: bool) -> None:
    _write_atomic_bytes(
        path,
        _encode_utf8(content, encoding="utf-8", label="Map output"),
        replace=replace,
    )


def write_atomic_bytes(path: Path, data: bytes, *, replace: bool) -> None:
    """Write ``data`` atomically; without ``replace`` never overwrite (raises MapError)."""
    _write_atomic_bytes(path, data, replace=replace)


def check_output_path(
    target: Path | str,
    *input_paths: Path | str,
    replace: bool = False,
    check_exists: bool = True,
    dir_error: str = "Output path is a directory",
    exists_error: str = EXISTS,
) -> Path:
    """Validate an output path before parsing inputs or making API requests."""
    if isinstance(target, str) and not target:
        raise MapError("Output path cannot be empty")
    path = _validate_path_chars(target, message="Invalid output path")
    if input_paths:
        target_key = same_file_key(path)
        for source in input_paths:
            if target_key == same_file_key(source):
                raise MapError("Output must not be an input file")
    if not path.parent.is_dir():
        raise MapError("Output directory does not exist")
    if path.is_dir():
        raise MapError(dir_error)
    if check_exists and not replace and os.path.lexists(path):
        raise MapError(exists_error)
    return path


def _write_atomic_bytes(path: Path, data: bytes, *, replace: bool) -> None:
    if not replace and os.path.lexists(path):
        raise MapError(EXISTS)
    fd, created = _temp_file(path.parent)
    temp: Path | None = created
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        if replace:
            os.replace(created, path)
            temp = None
            return
        try:
            os.link(created, path)  # atomic and never overwrites
        except FileExistsError:
            raise MapError(EXISTS) from None
        except OSError:  # hard links unsupported: exclusive create still never overwrites
            created.unlink(missing_ok=True)
            temp = None
            try:
                handle = open(path, "xb")
            except FileExistsError:
                raise MapError(EXISTS) from None
            opened = None
            try:
                with handle:
                    opened = os.fstat(handle.fileno())
                    handle.write(data)
            except BaseException:
                try:
                    # A different writer may have replaced our partial file.
                    if opened is not None and os.path.samestat(opened, path.lstat()):
                        path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _check_and_prune_with_area(
    feature: dict[str, Any], *, label: str | None = None
) -> tuple[dict[str, Any], list[str], float | None]:
    prefix = f"{label}: " if label else ""
    _check_us_paths(feature, prefix=prefix)
    if "geometry" not in feature:
        raise MapError(f"{prefix}response omits geometry; it was requested without boundaries")
    geometry = feature["geometry"]
    if geometry is not None:
        pruned, dropped, area_m2 = _prune_geometry_with_area(geometry)
        if dropped:
            return {**feature, "geometry": pruned}, dropped, area_m2
        return feature, [], area_m2
    if fallback_point(feature) is None:
        raise MapError(f"{label or 'Parcel'} has no boundary and no usable coordinates")
    return feature, [], None


def check_mappable(feature: dict[str, Any], *, label: str | None = None) -> None:
    """Raise MapError unless the feature can be drawn: US path, valid boundary or a US point.

    With ``label`` the path and omitted-geometry messages are prefixed ``label: `` as render does.
    """
    _check_and_prune_with_area(feature, label=label)


def render(
    response_path: Path,
    output_path: Path,
    *,
    index: int | None = None,
    all_candidates: bool = False,
    retrieved_at: str | None = None,
    replace: bool = False,
    neighbours_path: Path | None = None,
) -> dict[str, Any]:
    _validate_path_chars(output_path, message="Invalid output path")
    if same_file_key(output_path) == same_file_key(response_path):
        raise MapError("Output must not be the response file")
    if neighbours_path is not None and same_file_key(output_path) == same_file_key(neighbours_path):
        raise MapError("Output must not be the neighbours file")
    # Check existence upfront before parsing/pruning large responses.
    output = check_output_path(output_path, replace=replace)
    document = _load_json(response_path, "Response file is not valid JSON")
    features = load_features(document)
    if not all(isinstance(feature, dict) for feature in features):
        raise MapError("Expected a Regrid parcel response with parcels.features")
    chosen = select_features(features, index=index, all_candidates=all_candidates)
    checks: list[dict[str, Any]] = []
    warnings: list[str] = []
    for number, feature in enumerate(chosen, 1):
        name = f"Candidate {number}" if all_candidates else "Parcel"
        feature, dropped, area_m2 = _check_and_prune_with_area(feature, label=name)
        if dropped:
            chosen[number - 1] = feature
            warnings.extend(f"{name}: {text}" for text in dropped)
        computed_sqft = None if area_m2 is None else area_m2 * SQFT_PER_SQM
        check = area_check(feature, computed_sqft=computed_sqft)
        checks.append(check)
        if check["status"] == "mismatch":
            warnings.append(
                f"{name}: area mismatch: boundary area differs from the recorded parcel area "
                f"({check['computed_sqft']:,.0f} vs {check['recorded_sqft']:,.0f} sq ft)"
            )
    neighbours: list[dict[str, Any]] = []
    if neighbours_path is not None:
        try:
            neighbours, skipped = load_neighbours(neighbours_path, chosen)
            warnings.extend(skipped)
        except MapError as exc:
            warnings.append(f"Neighbours skipped: {' '.join(str(exc).split())}")
        except OSError as exc:
            reason = " ".join(str(exc.strerror or "unreadable").split())
            warnings.append(f"Neighbours skipped: Neighbours file could not be read ({reason})")
    # Raises before anything is written when a parcel has neither a boundary nor a point.
    page = render_html(
        chosen,
        candidates=all_candidates,
        retrieved_at=retrieved_at,
        warnings=warnings,
        neighbours=neighbours,
    )
    _write_atomic(output, page, replace=replace)
    return {
        "output": str(output),
        "features": len(chosen),
        "neighbours": len(neighbours),
        "area_checks": checks,
        "warnings": warnings,
    }


CORE_COLUMNS = (
    "headline",
    "path",
    "ll_uuid",
    "owner",
    "parcelnumb",
    "ll_last_refresh",
    "ll_gisacre",
    "ll_gissqft",
    "lat",
    "lon",
)
_CORE_COLUMNS_SET = frozenset(CORE_COLUMNS)
_PROPERTY_COLUMNS = frozenset({"headline", "path", "ll_uuid"})
NO_OUTPUT = "Choose --csv and/or --geojson"


_PLAIN_NUMBER = re.compile(r"[+-]?(\d+(?:\.\d*)?|\.\d+)([eE][+-]?\d+)?", re.ASCII)


_CSV_NON_JSON_ERROR = "A CSV cell contains a value that is not JSON (NaN or Infinity)"
_TOO_DEEP_ERROR = "Response or input is nested too deeply"


_CSV_FORMULA_PREFIXES = frozenset({"=", "+", "-", "@", "\t", "\r", "\n"})


def _csv_cell(value: object) -> str:
    """A CSV cell: missing is empty, and spreadsheet formula prefixes are neutralised."""
    if value is None:
        return ""
    if isinstance(value, float) and not math.isfinite(value):
        raise MapError(_CSV_NON_JSON_ERROR)
    if isinstance(value, (dict, list)):
        try:
            text = json.dumps(value, ensure_ascii=False, allow_nan=False)
        except ValueError as error:
            raise MapError(_CSV_NON_JSON_ERROR) from error
        except RecursionError as error:
            raise MapError(_TOO_DEEP_ERROR) from error
    else:
        text = str(value)
    stripped = text.lstrip()
    if text[:1] not in _CSV_FORMULA_PREFIXES and stripped[:1] not in _CSV_FORMULA_PREFIXES:
        return text
    if _PLAIN_NUMBER.fullmatch(text) and math.isfinite(float(text)):
        return text
    return "'" + text


def _core_value(feature: dict[str, Any], name: str, fields: dict[str, Any] | None = None) -> Any:
    resolved_fields = _fields(feature) if fields is None else fields
    if name == "path":
        return _parcel_path(feature, resolved_fields)
    if name == "ll_uuid":
        properties = feature.get("properties")
        empty = None
        for source in (properties, resolved_fields, feature):
            value = source.get("ll_uuid") if isinstance(source, dict) else None
            if value == "":
                empty = value
            elif value is not None:
                return value
        return empty
    properties = feature.get("properties")
    source = properties if name in _PROPERTY_COLUMNS and isinstance(properties, dict) else None
    return (source if source is not None else resolved_fields).get(name)


def _feature_column(feature: dict[str, Any], name: str, fields: dict[str, Any]) -> Any:
    if name in _CORE_COLUMNS_SET:
        return _core_value(feature, name, fields)
    return fields.get(name)


def export(
    response_path: Path,
    *,
    csv_path: Path | None = None,
    geojson_path: Path | None = None,
    all_fields: bool = False,
    replace: bool = False,
) -> dict[str, Any]:
    """Write a saved parcel response as CSV and/or GeoJSON; makes no requests."""
    if csv_path is None and geojson_path is None:
        raise MapError(NO_OUTPUT)
    targets = [
        _validate_path_chars(p, message="Invalid output path")
        for p in (csv_path, geojson_path)
        if p is not None
    ]
    if len({same_file_key(target) for target in targets}) != len(targets):
        raise MapError("CSV and GeoJSON outputs must be different files")
    for target in targets:
        if same_file_key(target) == same_file_key(response_path):
            raise MapError("Output must not be the response file")
        # Check existence upfront before loading/validating the response JSON.
        check_output_path(target, replace=replace)
    document = _load_json(response_path, "Response file is not valid JSON")
    features = load_features(document)
    for number, feature in enumerate(features):
        if not isinstance(feature, dict):
            raise MapError("Expected a Regrid parcel response with parcels.features")
        name = f"Feature {number}"
        _check_us_paths(feature, prefix=f"{name}: ")
        if geojson_path is not None and "geometry" not in feature:
            raise MapError(f"{name}: response omits geometry; it was requested without boundaries")
        if feature.get("geometry") is not None:
            validate_geometry(feature["geometry"])
    columns = list(CORE_COLUMNS)
    if all_fields:
        extras = {key for feature in features for key in _fields(feature)}
        columns += sorted(extras - _CORE_COLUMNS_SET)
    csv_data = geojson_data = None
    if csv_path is not None:
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer, lineterminator="\r\n")
        writer.writerow(_csv_cell(name) for name in columns)
        for feature in features:
            fields = _fields(feature)
            writer.writerow(_csv_cell(_feature_column(feature, name, fields)) for name in columns)
        csv_data = _encode_utf8(buffer.getvalue(), encoding="utf-8-sig", label="CSV output")
    if geojson_path is not None:
        geojson_features: list[dict[str, Any]] = []
        for feature in features:
            fields = _fields(feature)
            geojson_features.append(
                {
                    "type": "Feature",
                    "geometry": feature["geometry"],
                    "properties": {
                        name: _feature_column(feature, name, fields) for name in columns
                    },
                }
            )
        collection = {"type": "FeatureCollection", "features": geojson_features}
        try:
            text = json.dumps(collection, ensure_ascii=False, allow_nan=False)
        except ValueError as error:
            raise MapError(
                "GeoJSON output contains a value that is not JSON (NaN or Infinity)"
            ) from error
        except RecursionError as error:
            raise MapError(_TOO_DEEP_ERROR) from error
        geojson_data = _encode_utf8(text + "\n", encoding="utf-8", label="GeoJSON output")
    if csv_path is not None and csv_data is not None:
        _write_atomic_bytes(Path(csv_path), csv_data, replace=replace)
    if geojson_path is not None and geojson_data is not None:
        _write_atomic_bytes(Path(geojson_path), geojson_data, replace=replace)
    return {
        "features": len(features),
        "csv": None if csv_path is None else str(csv_path),
        "geojson": None if geojson_path is None else str(geojson_path),
        "columns": columns,
    }


_MAX_JSON_DEPTH = 1_000


def _check_json_depth(value: dict[str, Any]) -> None:
    """Reject deeply nested containers before serialization."""
    stack: list[tuple[Any, int]] = [(value, 0)]
    while stack:
        current, depth = stack.pop()
        if depth >= _MAX_JSON_DEPTH:
            raise MapError(_TOO_DEEP_ERROR)
        children = current.values() if isinstance(current, dict) else current
        next_depth = depth + 1
        for item in children:
            if isinstance(item, (dict, list, tuple)):
                stack.append((item, next_depth))


def _is_collection(value: Any) -> bool:
    return isinstance(value, dict) and isinstance(value.get("features"), list)


def _validate_merge_page(document: object) -> tuple[dict[str, Any], dict[str, Any]]:
    if not isinstance(document, dict):
        raise MapError("Expected a Regrid parcel response with a parcels FeatureCollection")
    parcels = document.get("parcels")
    if (
        not isinstance(parcels, dict)
        or parcels.get("type") != "FeatureCollection"
        or not isinstance(parcels.get("features"), list)
        or not all(isinstance(feature, dict) for feature in parcels["features"])
    ):
        raise MapError("Expected a Regrid parcel response with a parcels FeatureCollection")
    return document, parcels


def _parcel_identity(feature: dict[str, Any]) -> tuple[object, ...] | None:
    """Canonical parcel id: non-negative int/ASCII digit str -> int; None if missing/null."""
    value = feature.get("id")
    if value is None:
        return None
    if type(value) is int and value >= 0:
        return ("num", value)
    if isinstance(value, str) and value.isascii() and value.isdigit():
        try:
            return ("num", int(value.lstrip("0") or "0"))
        except ValueError:
            pass
    try:
        return ("raw", type(value), json.dumps(value, sort_keys=True, allow_nan=False))
    except RecursionError as error:
        raise MapError(_TOO_DEEP_ERROR) from error


def _sibling_identity(item: dict[str, Any]) -> tuple[object, ...]:
    """Canonical sibling item identity: id, else canonical JSON."""
    value = item.get("id")
    try:
        if value is not None:
            return ("id", type(value), json.dumps(value, sort_keys=True, allow_nan=False))
        return ("json", json.dumps(item, sort_keys=True, allow_nan=False))
    except RecursionError as error:
        raise MapError(_TOO_DEEP_ERROR) from error


def _extend_siblings(
    current: list[Any],
    incoming: list[Any],
    known: set[tuple[object, ...]],
) -> None:
    """Append sibling items not already merged; only dict items are deduplicated."""
    for item in incoming:
        if isinstance(item, dict):
            identity = _sibling_identity(item)
            if identity in known:
                continue
            known.add(identity)
        current.append(item)


def _merge_other_keys(
    merged: dict[str, Any],
    document: dict[str, Any],
    ignored: set[str],
    seen: dict[str, set[tuple[object, ...]]],
) -> None:
    """Merge non-parcel keys across pages, mirroring regrid.paging._merge_page."""
    for key, value in document.items():
        if key == "parcels" or key in ignored:
            continue
        if value is None:
            merged.setdefault(key, None)
            continue
        current = merged.get(key)
        if isinstance(value, list):
            if current is None:
                items: list[Any] = []
                _extend_siblings(items, value, seen.setdefault(key, set()))
                merged[key] = items
            elif isinstance(current, list):
                _extend_siblings(current, value, seen.setdefault(key, set()))
            else:
                ignored.add(key)
        elif _is_collection(value):
            if current is None:
                collection_features: list[Any] = []
                _extend_siblings(
                    collection_features, value["features"], seen.setdefault(key, set())
                )
                merged[key] = {**value, "features": collection_features}
            elif _is_collection(current):
                _extend_siblings(
                    current["features"], value["features"], seen.setdefault(key, set())
                )
            else:
                ignored.add(key)
        elif isinstance(current, list) or _is_collection(current):
            ignored.add(key)
        elif current is None:
            merged[key] = value


def _encode_merged_json(document: dict[str, Any]) -> bytes:
    try:
        text = json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False)
    except ValueError as error:
        raise MapError(
            "Merged response contains a value that is not JSON (NaN or Infinity)"
        ) from error
    except RecursionError as error:
        raise MapError(_TOO_DEEP_ERROR) from error
    return _encode_utf8(text + "\n", encoding="utf-8", label="Merged response")


def merge_responses(
    response_paths: Sequence[str | Path],
    output_path: str | Path,
    *,
    replace: bool = False,
) -> dict[str, Any]:
    """Merge saved multi-page Regrid parcel responses into one JSON file offline."""
    if isinstance(response_paths, str) or not response_paths:
        raise MapError("At least one response file is required")
    paths: list[Path] = []
    for item in response_paths:
        if isinstance(item, str) and not item:
            raise MapError("Input path cannot be empty")
        paths.append(Path(item))
    out = check_output_path(output_path, *paths, replace=replace)

    features: list[dict[str, Any]] = []
    seen_parcels: set[tuple[object, ...]] = set()
    duplicates_dropped = 0
    merged: dict[str, Any] = {}
    first_parcels: dict[str, Any] = {}
    seen_siblings: dict[str, set[tuple[object, ...]]] = {}
    ignored_keys: set[str] = set()

    for page_index, path in enumerate(paths):
        raw_document = _load_json(path, "Response file is not valid JSON")
        document, parcels = _validate_merge_page(raw_document)
        _check_json_depth(document)
        if page_index == 0:
            first_parcels = parcels
            merged["parcels"] = {}
        for feature in parcels["features"]:
            identity = _parcel_identity(feature)
            if identity is not None:
                if identity in seen_parcels:
                    duplicates_dropped += 1
                    continue
                seen_parcels.add(identity)
            features.append(feature)
        _merge_other_keys(merged, document, ignored_keys, seen_siblings)

    merged["parcels"] = {**first_parcels, "features": features}
    data = _encode_merged_json(merged)
    _write_atomic_bytes(out, data, replace=replace)
    return {
        "output": str(out),
        "inputs": len(paths),
        "features": len(features),
        "duplicates_dropped": duplicates_dropped,
    }


def _require_path(value: str, label: str) -> Path:
    if value == "":
        raise MapError(f"{label} path cannot be empty")
    return Path(value)


def _optional_path(value: str | None, label: str) -> Path | None:
    return None if value is None else _require_path(value, label)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    cmd = commands.add_parser("render", help="render a saved parcel response as a satellite map")
    cmd.add_argument("response")
    cmd.add_argument("output")
    cmd.add_argument("--feature", type=int, metavar="N", help="zero-based feature index")
    cmd.add_argument("--all-candidates", action="store_true")
    cmd.add_argument("--retrieved-at", metavar="ISO")
    cmd.add_argument("--replace", action="store_true")
    cmd.add_argument("--neighbours", metavar="FILE", help="neighbouring parcels")
    exp = commands.add_parser("export", help="export a saved parcel response to CSV and/or GeoJSON")
    exp.add_argument("response")
    exp.add_argument("--csv", metavar="FILE")
    exp.add_argument("--geojson", metavar="FILE")
    exp.add_argument("--all-fields", action="store_true")
    exp.add_argument("--replace", action="store_true")
    mrg = commands.add_parser("merge", help="merge saved parcel responses into one JSON file")
    mrg.add_argument("inputs", nargs="+", metavar="INPUT")
    mrg.add_argument("--output", required=True, metavar="OUTPUT")
    mrg.add_argument("--replace", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "merge":
            summary = merge_responses(
                [_require_path(item, "Input") for item in args.inputs],
                _require_path(args.output, "Output"),
                replace=args.replace,
            )
        elif args.command == "export":
            summary = export(
                _require_path(args.response, "Response"),
                csv_path=_optional_path(args.csv, "CSV"),
                geojson_path=_optional_path(args.geojson, "GeoJSON"),
                all_fields=args.all_fields,
                replace=args.replace,
            )
        else:
            summary = render(
                _require_path(args.response, "Response"),
                _require_path(args.output, "Output"),
                index=args.feature,
                all_candidates=args.all_candidates,
                retrieved_at=args.retrieved_at,
                replace=args.replace,
                neighbours_path=_optional_path(args.neighbours, "Neighbours"),
            )
    except (MapError, OSError, ValueError, RecursionError) as exc:
        message = " ".join(str(exc).split()) or type(exc).__name__
        print(f"error: {message}", file=sys.stderr)
        return 1
    try:
        text = json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False)
        text.encode("utf-8")
        print(text)
    except (ValueError, RecursionError) as exc:
        message = " ".join(str(exc).split()) or type(exc).__name__
        print(f"error: {message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
