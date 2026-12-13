"""Shared parcel-response builders and map output readers."""

import json
import math
from pathlib import Path


def embedded_data(path: Path, name: str = "parcel-data") -> list[dict]:
    """Read the JSON actually embedded in the saved map."""
    page = path.read_text(encoding="utf-8")
    marker = f'id="{name}">'
    assert page.count(marker) == 1, f"Expected exactly one {name} layer in {path.name}"
    return json.loads(page.split(marker, 1)[1].split("</script>", 1)[0])


def square(lon=-75.03, lat=39.9, size=0.001):
    ring = [[lon, lat], [lon + size, lat], [lon + size, lat + size], [lon, lat + size], [lon, lat]]
    return {"type": "Polygon", "coordinates": [ring]}


def expected_sqft(lon=-75.03, lat=39.9, size=0.001):
    r = 6378137.0
    m2 = (
        r
        * r
        * math.radians(size)
        * (math.sin(math.radians(lat + size)) - math.sin(math.radians(lat)))
    )
    return m2 * 10.763910416709722


def feature(geometry, **fields):
    return {
        "type": "Feature",
        "geometry": geometry,
        "properties": {
            "headline": "12 Example Ave",
            "path": "/us/nj/camden/haddonfield/1",
            "ll_uuid": "00000000-0000-4000-8000-000000000001",
            "fields": fields,
        },
    }


def write_response(path, *features):
    path.write_text(json.dumps({"parcels": {"features": list(features)}}), encoding="utf-8")
    return path


def good_feature(**fields):
    fields.setdefault("ll_gissqft", expected_sqft())
    return feature(square(), **fields)
