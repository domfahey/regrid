"""Parcel geometry is validated offline and cross-checked against the recorded area."""

import collections
import csv
import importlib.util
import io
import json
import math
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from json_depth import DEEP_DUMPS_DEPTH, DEEP_LOADS_DEPTH
from map_fixtures import embedded_data, expected_sqft, feature, good_feature, square, write_response

from regrid.offline import map as parcel_map

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "plugins/regrid-research/skills/property-research/scripts/map.py"
)

MapError = parcel_map.MapError


@pytest.mark.parametrize("top_path", [None, "", 17])
@pytest.mark.parametrize("all_fields", [False, True])
def test_field_path_survives_map_and_exports(tmp_path, top_path, all_fields):
    parcel_path = "/us/nj/camden/haddonfield/field-only"
    item = good_feature(path=parcel_path)
    if top_path is None:
        del item["properties"]["path"]
    else:
        item["properties"]["path"] = top_path
    response = write_response(tmp_path / "r.json", item)
    output = tmp_path / "m.html"
    parcel_map.render(response, output)
    assert ["Path", parcel_path] in embedded_data(output)[0]["facts"]
    csv_path, geo_path = tmp_path / "o.csv", tmp_path / "o.geojson"
    parcel_map.export(response, csv_path=csv_path, geojson_path=geo_path, all_fields=all_fields)
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        assert next(csv.DictReader(stream))["path"] == parcel_path
    assert json.loads(geo_path.read_text())["features"][0]["properties"]["path"] == parcel_path


@pytest.mark.parametrize(
    ("top_path", "field_path"),
    [
        (None, "/ca/on/example"),
        ("", "/ca/on/example"),
        ("/us/nj/example", "/ca/on/example"),
        ("/ca/on/example", "/us/nj/example"),
    ],
)
@pytest.mark.parametrize("operation", ["render", "export", "mappable", "neighbour"])
def test_either_non_us_path_blocks_parcel(tmp_path, top_path, field_path, operation):
    item = good_feature(path=field_path)
    if top_path is None:
        del item["properties"]["path"]
    else:
        item["properties"]["path"] = top_path
    response = write_response(tmp_path / "r.json", item)
    if operation == "neighbour":
        subject = good_feature()
        subject["properties"]["ll_uuid"] = "subject"
        source = write_response(tmp_path / "subject.json", subject)
        result = parcel_map.render(source, tmp_path / "m.html", neighbours_path=response)
        assert result["neighbours"] == 0
        assert any("outside the United States" in warning for warning in result["warnings"])
    else:
        with pytest.raises(MapError, match="outside the United States"):
            if operation == "render":
                parcel_map.render(response, tmp_path / "m.html")
            elif operation == "export":
                parcel_map.export(response, csv_path=tmp_path / "o.csv")
            else:
                parcel_map.check_mappable(item)
        assert not (tmp_path / "m.html").exists() and not (tmp_path / "o.csv").exists()


@pytest.mark.parametrize("neighbour", [False, True])
@pytest.mark.parametrize("antimeridian", [False, True])
@pytest.mark.parametrize("pruned", [False, True])
def test_display_geometry_excludes_unchecked_members(tmp_path, neighbour, antimeridian, pruned):
    geometry = (
        _ring([[179.95, 52.0], [-179.95, 52.0], [-179.95, 52.1], [179.95, 52.1]])
        if antimeridian
        else square()
    )
    geometry.update(features=[{"type": "Feature", "geometry": square(-80.0)}], bbox=[0, 0, 1, 1])
    if pruned:
        geometry["coordinates"].append(_sliver(*geometry["coordinates"][0][0]))
    item = feature(geometry)
    source = write_response(tmp_path / "r.json", item)
    output = tmp_path / "m.html"
    if neighbour:
        subject = good_feature()
        subject["properties"]["ll_uuid"] = "subject"
        source = write_response(tmp_path / "s.json", subject)
        parcel_map.render(source, output, neighbours_path=tmp_path / "r.json")
    else:
        parcel_map.render(source, output)
    embedded = embedded_data(output, "neighbour-data" if neighbour else "parcel-data")
    displayed = embedded[0]["geometry"]
    expected = (
        _ring([[179.95, 52.0], [180.05, 52.0], [180.05, 52.1], [179.95, 52.1]])
        if antimeridian
        else square()
    )
    assert displayed == expected
    parcel_map.export(tmp_path / "r.json", geojson_path=tmp_path / "o.geojson")
    exported = json.loads((tmp_path / "o.geojson").read_text())["features"][0]["geometry"]
    assert exported == geometry


@pytest.mark.parametrize("multi", [False, True])
@pytest.mark.parametrize("larger_hole", [False, True])
def test_nonpositive_polygon_net_area_never_compares(tmp_path, multi, larger_hole):
    geometry = square()
    hole = square(size=0.002)["coordinates"][0] if larger_hole else geometry["coordinates"][0]
    geometry["coordinates"].append(hole)
    if multi:
        geometry = {
            "type": "MultiPolygon",
            "coordinates": [geometry["coordinates"], square(size=0.003)["coordinates"]],
        }
    item = feature(geometry, ll_gissqft=500)
    check = parcel_map.area_check(item)
    assert check["status"] == "unavailable" and check["ratio"] is None
    source = write_response(tmp_path / "r.json", item)
    with pytest.raises(MapError, match="nonpositive net area"):
        parcel_map.render(source, tmp_path / "m.html")


@pytest.mark.parametrize(
    ("points", "reverse", "rotation"),
    [
        ([[-74.99874991, 40], [-75.0009173, 40.00158881], [-75.00055422, 39.99904007]], False, 2),
        ([[-74.99874991, 40], [-75.0009173, 40.00158881], [-75.00055422, 39.99904007]], True, 1),
        ([[-179.99848916, 52], [179.99952702, 52.00064602], [179.99937106, 51.99908385]], True, 0),
    ],
    ids=["rotated", "reversed-and-rotated", "reversed-at-antimeridian"],
)
def test_identical_exterior_and_hole_have_zero_net_area(tmp_path, points, reverse, rotation):
    hole = points[::-1] if reverse else points
    hole = hole[rotation:] + hole[:rotation]
    geometry = {"type": "Polygon", "coordinates": [points + points[:1], hole + hole[:1]]}
    item = feature(geometry, ll_gissqft=500)
    assert parcel_map.area_check(item)["status"] == "unavailable"
    source = write_response(tmp_path / "r.json", item)
    with pytest.raises(MapError, match="nonpositive net area"):
        parcel_map.render(source, tmp_path / "m.html")


def test_render_accepts_small_positive_net_area(tmp_path):
    size = 0.001
    inset = 1e-10
    geometry = square(size=size)
    lon, lat = geometry["coordinates"][0][0]
    hole = square(lon=lon + inset, lat=lat + inset, size=size - 2 * inset)
    geometry["coordinates"].append(hole["coordinates"][0])
    source = write_response(tmp_path / "r.json", feature(geometry, ll_gissqft=500))
    result = parcel_map.render(source, tmp_path / "m.html")
    check = result["area_checks"][0]
    assert check["status"] == "mismatch"
    assert 0 < check["computed_sqft"] < parcel_map.MIN_RING_AREA_M2 * parcel_map.SQFT_PER_SQM


@pytest.mark.parametrize("multi", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    ("points", "split"),
    [
        (
            [[-75, 40], [-74.9999, 40], [-74.9999, 40.0001], [-75, 40.0001]],
            [-74.99997, 40],
        ),
        (
            [[179.75, 52], [-179.75, 52], [-179.75, 52.25], [179.75, 52.25]],
            [179.875, 52],
        ),
        (
            [[-75, 40], [-74.75, 40.25], [-75, 40.5]],
            [-74.875, 40.125],
        ),
        (
            [[179.75, 52], [-179.75, 52.25], [179.75, 52.5]],
            [179.875, 52.0625],
        ),
        (
            [[-75, 40], [-74.9999, 40.0001], [-75, 40.0002]],
            [-74.99997, 40.00003],
        ),
        (
            [[179.9999, 52], [-179.9999, 52.0002], [179.9999, 52.0004]],
            [179.99997, 52.00007],
        ),
    ],
    ids=[
        "horizontal",
        "antimeridian",
        "diagonal",
        "antimeridian-diagonal",
        "decimal-diagonal",
        "decimal-antimeridian-diagonal",
    ],
)
def test_split_edge_hole_equal_to_shell_is_unavailable(tmp_path, multi, reverse, points, split):
    outer = points + points[:1]
    hole = [points[0], split, *points[1:], points[0]]
    hole = hole[::-1] if reverse else hole
    # Start inside the split edge so cyclic simplification must check the closure too.
    hole = hole[1:-1] + hole[:2]
    geometry = {"type": "Polygon", "coordinates": [outer, hole]}
    if multi:
        geometry = {
            "type": "MultiPolygon",
            "coordinates": [square()["coordinates"], geometry["coordinates"]],
        }
    item = feature(geometry, ll_gissqft=500)
    check = parcel_map.area_check(item)
    assert check["status"] == "unavailable" and check["computed_sqft"] is None
    with pytest.raises(MapError, match="nonpositive net area"):
        parcel_map.prune_geometry(geometry)
    with pytest.raises(MapError, match="nonpositive net area"):
        parcel_map.render(write_response(tmp_path / "r.json", item), tmp_path / "m.html")


def test_split_edges_preserve_small_positive_net_area_and_original_export(tmp_path):
    geometry = square()
    lon, lat = geometry["coordinates"][0][0]
    inset = 1e-11
    hole = square(lon=lon + inset, lat=lat + inset, size=0.001 - 2 * inset)["coordinates"][0]
    hole.insert(1, [lon + 0.0003, lat + inset])
    geometry["coordinates"].append(hole)
    item = feature(geometry, ll_gissqft=500)
    check = parcel_map.area_check(item)
    assert 0 < check["computed_sqft"] < parcel_map.MIN_RING_AREA_M2 * parcel_map.SQFT_PER_SQM
    source = write_response(tmp_path / "r.json", item)
    rendered = parcel_map.render(source, tmp_path / "m.html")
    assert rendered["area_checks"][0] == check
    parcel_map.export(source, geojson_path=tmp_path / "o.geojson")
    assert json.loads((tmp_path / "o.geojson").read_text())["features"][0]["geometry"] == geometry


@pytest.mark.parametrize(
    "west,split,east,south,north",
    [
        (-75, -74.99997, -74.9999, 40, 40.0001),
        (179.9999, 179.99997, -179.9999, 52, 52.0002),
    ],
    ids=["ordinary", "antimeridian"],
)
@pytest.mark.parametrize("inset", [0, 1e-11], ids=["tiled", "thin-gap"])
def test_holes_together_can_exhaust_a_polygon(west, split, east, south, north, inset):
    def rectangle(left, right, bottom, top):
        return [[left, bottom], [right, bottom], [right, top], [left, top], [left, bottom]]

    rings = [
        rectangle(west, east, south, north),
        rectangle(west + inset, split - inset, south + inset, north - inset)[::-1],
        rectangle(split + inset, east - inset, south + inset, north - inset)[::-1],
    ]
    geometry = {"type": "Polygon", "coordinates": rings}
    check = parcel_map.area_check(feature(geometry, ll_gissqft=500))
    if inset:
        parcel_map.validate_geometry(geometry)
        assert 0 < check["computed_sqft"] < parcel_map.MIN_RING_AREA_M2 * parcel_map.SQFT_PER_SQM
    else:
        assert check["status"] == "unavailable" and check["computed_sqft"] is None
        with pytest.raises(MapError, match="nonpositive net area"):
            parcel_map.validate_geometry(geometry)


@pytest.mark.parametrize(
    "degenerate_member",
    [
        [[[-75.03, 39.9], [-75.03, 39.9], [-75.03, 39.9], [-75.03, 39.9]]],
        [
            square(lon=-75.03, lat=39.9, size=1e-7)["coordinates"][0],
            square(lon=-75.03, lat=39.9, size=2e-7)["coordinates"][0],
        ],
    ],
    ids=["zero-area-member", "tiny-outer-with-larger-hole"],
)
def test_area_check_matches_render_for_valid_multipolygon_with_degenerate_member(
    tmp_path, degenerate_member
):
    geometry = {
        "type": "MultiPolygon",
        "coordinates": [square()["coordinates"], degenerate_member],
    }
    parcel_map.validate_geometry(geometry)
    item = feature(geometry, ll_gissqft=expected_sqft())
    direct = parcel_map.area_check(item)
    assert direct["status"] == "ok"
    assert direct["computed_sqft"] == pytest.approx(expected_sqft())
    rendered = parcel_map.render(write_response(tmp_path / "r.json", item), tmp_path / "m.html")
    assert rendered["area_checks"][0] == direct
    assert parcel_map.area_check(item, computed_sqft=0.0)["status"] == "unavailable"
    assert parcel_map.area_check(item, computed_sqft=math.nan)["status"] == "unavailable"


@pytest.mark.parametrize(
    "points",
    [
        [[-75, 40], [-74.875, 40.125], [-74.75, 40.25], [-75, 40.5]],
        [[179.75, 52], [179.875, 52.0625], [-179.75, 52.25], [179.75, 52.5]],
        [[-75, 40], [-74.99997, 40.00003], [-74.9999, 40.0001], [-75, 40.0002]],
        [[179.9999, 52], [179.99997, 52.00007], [-179.9999, 52.0002], [179.9999, 52.0004]],
    ],
    ids=["binary", "binary-antimeridian", "decimal", "decimal-antimeridian"],
)
def test_area_does_not_collapse_near_collinear_vertices(points):
    unsplit = _ring([points[0], *points[2:]])
    split = _ring(points)
    assert parcel_map.geometry_area_sqft(split) == parcel_map.geometry_area_sqft(unsplit)
    # One representable latitude step makes this an actual corner, not a subdivision.
    points[1][1] = math.nextafter(points[1][1], math.inf)
    assert parcel_map.geometry_area_sqft(split) != parcel_map.geometry_area_sqft(unsplit)


@pytest.mark.parametrize("document", [{}, [], {"parcels": {}}])
def test_load_features_rejects_non_response(document):
    with pytest.raises(MapError, match="Expected a Regrid parcel response"):
        parcel_map.load_features(document)


def test_load_features_rejects_empty_response():
    with pytest.raises(MapError, match="no parcels"):
        parcel_map.load_features({"parcels": {"features": []}})


def test_square_area_matches_spherical_formula():
    actual = parcel_map.geometry_area_sqft(square())
    assert abs(actual - expected_sqft()) / expected_sqft() < 1e-6


def test_hole_and_multipolygon_area():
    outer = square()
    hole = square(lon=-75.03 + 0.00025, lat=39.9 + 0.00025, size=0.0005)["coordinates"][0]
    with_hole = {"type": "Polygon", "coordinates": [outer["coordinates"][0], hole]}
    hole_area = expected_sqft(lat=39.90025, size=0.0005)
    reduced = parcel_map.geometry_area_sqft(with_hole)
    assert abs((expected_sqft() - hole_area) - reduced) / reduced < 1e-6

    second = square(lon=-75.0, lat=39.95)
    multi = {"type": "MultiPolygon", "coordinates": [outer["coordinates"], second["coordinates"]]}
    total = parcel_map.geometry_area_sqft(multi)
    expected_total = expected_sqft() + expected_sqft(lon=-75.0, lat=39.95)
    assert abs(total - expected_total) / total < 1e-6


@pytest.mark.parametrize(
    ("geometry", "reason"),
    [
        ({"type": "Point", "coordinates": [-75.03, 39.9]}, "^Unsupported geometry type$"),
        (
            {
                "type": "Polygon",
                "coordinates": [
                    [[-75.03, 39.9], [-75.029, 39.9], [-75.029, 39.901], [-75.03, 39.901]]
                ],
            },
            "^Polygon rings must be closed$",
        ),
        (
            {"type": "Polygon", "coordinates": [[[-75.03, 39.9], [-75.029, 39.9], [-75.03, 39.9]]]},
            "^Polygon rings need at least four positions$",
        ),
        (
            {
                "type": "Polygon",
                "coordinates": [[[-75.03, 39.9], ["nan", 39.9], [-75.029, 39.901], [-75.03, 39.9]]],
            },
            "^Geometry coordinates must be finite numbers$",
        ),
        (
            {
                "type": "Polygon",
                "coordinates": [
                    [[-75.03, 39.9], [float("inf"), 39.9], [-75.029, 39.901], [-75.03, 39.9]]
                ],
            },
            "^Geometry coordinates must be finite numbers$",
        ),
        (
            {
                "type": "Polygon",
                "coordinates": [
                    [[-75.03, 39.9], ["-75.029", 39.9], [-75.029, 39.901], [-75.03, 39.9]]
                ],
            },
            "^Geometry coordinates must be finite numbers$",
        ),
        ({"type": "Polygon", "coordinates": None}, "^Invalid geometry coordinates$"),
    ],
)
def test_validate_geometry_rejects_malformed(geometry, reason):
    with pytest.raises(MapError, match=reason):
        parcel_map.validate_geometry(geometry)


def test_validate_geometry_rejects_non_us():
    with pytest.raises(MapError, match="outside the United States"):
        parcel_map.validate_geometry(square(lon=2.35, lat=48.85))


@pytest.mark.parametrize(
    ("lon", "lat"),
    [
        (-66.1, 18.4),  # Puerto Rico
        (-157.9, 21.3),  # Hawaii
        (-149.9, 61.2),  # Alaska
        (173.2, 52.8),  # Aleutians
        (144.75, 13.45),  # Guam
        (-170.7, -14.3),  # American Samoa
    ],
)
def test_us_bounds_preserve_territory_and_aleutian_geometry(tmp_path, lon, lat):
    geometry = square(lon=lon, lat=lat)
    area = expected_sqft(lon=lon, lat=lat)
    source = write_response(tmp_path / "r.json", feature(geometry, ll_gissqft=area))
    output = tmp_path / "m.html"
    summary = parcel_map.render(source, output)
    assert embedded_data(output)[0]["geometry"] == geometry
    assert summary["area_checks"][0]["computed_sqft"] == pytest.approx(area)
    assert summary["warnings"] == []


def test_area_check_ok_mismatch_unavailable():
    ok = parcel_map.area_check(feature(square(), ll_gissqft=expected_sqft()))
    assert ok["status"] == "ok"
    assert ok["computed_sqft"] == pytest.approx(expected_sqft())
    assert ok["recorded_sqft"] == pytest.approx(expected_sqft())
    assert ok["ratio"] == pytest.approx(1.0)

    as_text = parcel_map.area_check(feature(square(), ll_gissqft=str(expected_sqft())))
    assert as_text["status"] == "ok"

    missing = parcel_map.area_check(feature(square()))
    assert missing["status"] == "unavailable"
    assert missing["recorded_sqft"] is None

    no_geometry = parcel_map.area_check(feature(None, ll_gissqft=expected_sqft()))
    assert no_geometry["status"] == "unavailable"
    assert no_geometry["computed_sqft"] is None


def test_area_check_flags_mismatch():
    corrupted = square()
    corrupted["coordinates"][0][2][1] = 39.911  # ring stays closed: only index 2 changes
    result = parcel_map.area_check(feature(corrupted, ll_gissqft=expected_sqft()))
    assert result["status"] == "mismatch"
    assert result["recorded_sqft"] == pytest.approx(expected_sqft())
    assert result["computed_sqft"] != pytest.approx(expected_sqft(), rel=0.01)
    assert result["ratio"] == pytest.approx(result["computed_sqft"] / expected_sqft())


def test_oversized_integer_coordinates_raise_map_error():
    huge = 10**400
    geometry = {
        "type": "Polygon",
        "coordinates": [[[-75.03, 39.9], [huge, 39.9], [-75.029, 39.901], [-75.03, 39.9]]],
    }
    with pytest.raises(MapError, match="finite numbers"):
        parcel_map.validate_geometry(geometry)


def test_oversized_integer_recorded_area_is_unavailable():
    result = parcel_map.area_check(feature(square(), ll_gissqft=10**400))
    assert result["status"] == "unavailable"
    assert result["recorded_sqft"] is None


def test_render_writes_page_and_summary(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature(owner="Example LLC"))
    output = tmp_path / "map.html"
    summary = parcel_map.render(response, output)
    assert summary["output"] == str(output)
    assert summary["features"] == 1 and summary["neighbours"] == 0
    assert [c["status"] for c in summary["area_checks"]] == ["ok"]
    assert summary["area_checks"][0]["ratio"] == pytest.approx(1.0)
    assert summary["warnings"] == []
    html = output.read_text(encoding="utf-8")
    for needle in ("leaflet@1.9.4", 'integrity="sha256-', "World_Imagery", "Esri", "Example LLC"):
        assert needle in html


def test_page_has_no_token_and_only_allowed_hosts(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature(owner="Example LLC"))
    output = tmp_path / "map.html"
    parcel_map.render(response, output)
    html = output.read_text(encoding="utf-8")
    hosts = set(re.findall(r"https?://([^/\"'\s]+)", html))
    assert hosts <= {"unpkg.com", "server.arcgisonline.com"}
    assert "token" not in html.lower()


def test_hostile_record_text_is_inert(tmp_path):
    hostile = "</script><img src=x onerror=alert(1)>\"'"
    response = write_response(tmp_path / "r.json", good_feature(owner=hostile))
    output = tmp_path / "map.html"
    parcel_map.render(response, output)
    html = output.read_text(encoding="utf-8")
    assert "</script><img" not in html
    assert "<img" not in html


def test_multiple_features_require_explicit_choice(tmp_path):
    second = feature(square(lon=-75.0, lat=39.95), ll_gissqft=expected_sqft(-75.0, 39.95))
    response = write_response(tmp_path / "r.json", good_feature(), second)
    with pytest.raises(MapError, match="--feature or --all-candidates"):
        parcel_map.render(response, tmp_path / "a.html")
    with pytest.raises(MapError, match="^Feature index must be between 0 and 1$"):
        parcel_map.render(response, tmp_path / "b.html", index=5)
    assert not (tmp_path / "a.html").exists() and not (tmp_path / "b.html").exists()
    single = parcel_map.render(response, tmp_path / "c.html", index=1)
    assert single["features"] == 1
    assert "Candidate 2" not in (tmp_path / "c.html").read_text(encoding="utf-8")
    both = parcel_map.render(response, tmp_path / "d.html", all_candidates=True)
    assert both["features"] == 2
    assert "Candidate 2" in (tmp_path / "d.html").read_text(encoding="utf-8")


def test_null_geometry_with_point_and_without(tmp_path):
    with_point = write_response(
        tmp_path / "p.json", feature(None, lat="39.9", lon="-75.03", owner="Example LLC")
    )
    output = tmp_path / "map.html"
    summary = parcel_map.render(with_point, output)
    assert summary["features"] == 1
    assert "No boundary on file for this parcel" in output.read_text(encoding="utf-8")

    without = write_response(tmp_path / "n.json", feature(None, owner="Example LLC"))
    with pytest.raises(MapError, match="no boundary"):
        parcel_map.render(without, tmp_path / "n.html")
    assert not (tmp_path / "n.html").exists()


def test_invalid_geometry_is_rejected_before_rendering(tmp_path):
    bad = _other({"type": "Point", "coordinates": [-75.03, 39.9]})
    with pytest.raises(MapError, match="Unsupported geometry"):
        parcel_map.render(write_response(tmp_path / "r.json", bad), tmp_path / "m.html")


def test_mismatch_adds_warning(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature(ll_gissqft=1.0))
    output = tmp_path / "map.html"
    summary = parcel_map.render(response, output)
    (warning,) = summary["warnings"]
    assert warning.startswith(
        "Parcel: area mismatch: boundary area differs from the recorded parcel area ("
    )
    assert warning.endswith(" vs 1 sq ft)")
    assert [c["status"] for c in summary["area_checks"]] == ["mismatch"]
    html = output.read_text(encoding="utf-8")
    assert summary["warnings"][0] in html


def test_render_refuses_overwrite(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature())
    output = tmp_path / "map.html"
    output.write_bytes(b"original")
    with pytest.raises(MapError, match="exists"):
        parcel_map.render(response, output)
    assert output.read_bytes() == b"original"
    parcel_map.render(response, output, replace=True)
    assert output.read_bytes() != b"original"
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".")] == []


def test_cli_render_and_errors(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature())
    output = tmp_path / "map.html"
    ok = subprocess.run(
        [sys.executable, str(SCRIPT), "render", str(response), str(output)],
        capture_output=True,
        text=True,
    )
    assert ok.returncode == 0 and ok.stderr == ""
    assert json.loads(ok.stdout)["features"] == 1
    assert output.exists()

    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    bad = subprocess.run(
        [sys.executable, str(SCRIPT), "render", str(broken), str(tmp_path / "x.html")],
        capture_output=True,
        text=True,
    )
    assert bad.returncode == 1
    assert bad.stdout == ""
    assert bad.stderr.startswith("error: ") and "not valid JSON" in bad.stderr
    assert bad.stderr.count("\n") == 1
    assert "Traceback" not in bad.stderr
    assert not (tmp_path / "x.html").exists()


def test_footer_does_not_overlap_map_attribution(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature())
    parcel_map.render(response, tmp_path / "m.html")
    html = (tmp_path / "m.html").read_text(encoding="utf-8")
    rule = re.search(r"footer\s*\{([^}]*)\}", html)
    assert rule
    assert "position" not in rule.group(1)
    assert "z-index" not in rule.group(1)
    assert html.index('<div id="map">') < html.index("<footer>")


def test_candidate_banner_names_the_candidate(tmp_path):
    null_point = feature(None, lat="39.9", lon="-75.03")
    response = write_response(tmp_path / "r.json", good_feature(), null_point)
    parcel_map.render(response, tmp_path / "m.html", all_candidates=True)
    html = (tmp_path / "m.html").read_text(encoding="utf-8")
    assert "Candidate 2: No boundary on file for this parcel" in html


def test_index_and_all_candidates_conflict(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature(), good_feature())
    with pytest.raises(MapError, match="not both"):
        parcel_map.render(response, tmp_path / "m.html", index=0, all_candidates=True)


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_output_respects_umask(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature())
    old = os.umask(0o022)
    try:
        parcel_map.render(response, tmp_path / "m.html")
    finally:
        os.umask(old)
    assert stat.S_IMODE((tmp_path / "m.html").stat().st_mode) == 0o644


def test_extracted_map_helper_renders(tmp_path):
    from zipfile import ZipFile

    build_path = SCRIPT.parents[5] / "scripts/build_claude_plugins.py"
    spec = importlib.util.spec_from_file_location("map_test_builder", build_path)
    assert spec and spec.loader
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    archives = builder.build(SCRIPT.parents[3], tmp_path / "archives")
    with ZipFile(archives[-1]) as archive:
        archive.extractall(tmp_path / "extracted")
    helper = tmp_path / "extracted/property-research/scripts/map.py"
    response = write_response(tmp_path / "r.json", good_feature(owner="Example LLC"))
    output = tmp_path / "map.html"
    result = subprocess.run(
        [sys.executable, "-I", str(helper), "render", str(response), str(output)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert dict(embedded_data(output)[0]["facts"])["Owner"] == "Example LLC"
    assert json.loads(result.stdout)["features"] == 1


def test_skill_links_map_reference():
    skill = (SCRIPT.parents[1] / "SKILL.md").read_text(encoding="utf-8")
    guide = (SCRIPT.parents[1] / "references/map.md").read_text(encoding="utf-8")
    assert "references/map.md" in skill
    assert "scripts/map.py" in guide
    assert "--all-candidates" in guide
    assert "verbatim" in guide


def test_render_does_not_touch_process_umask(tmp_path, monkeypatch):
    def forbidden(*args):
        raise AssertionError("os.umask must not be called")

    monkeypatch.setattr(parcel_map.os, "umask", forbidden)
    response = write_response(tmp_path / "r.json", good_feature())
    parcel_map.render(response, tmp_path / "m.html")
    assert (tmp_path / "m.html").exists()


def test_single_feature_all_candidates_is_labelled_candidate(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature())
    parcel_map.render(response, tmp_path / "m.html", all_candidates=True)
    assert "Candidate 1" in (tmp_path / "m.html").read_text(encoding="utf-8")
    parcel_map.render(response, tmp_path / "n.html")
    assert "Candidate" not in (tmp_path / "n.html").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "properties,headline",
    [
        ("x", "not in record"),
        ({"fields": [1], "headline": "12 Main St"}, "12 Main St"),
        ({"fields": "x"}, "not in record"),
        ([1], "not in record"),
    ],
)
def test_malformed_fields_keep_valid_headline_and_geometry(tmp_path, properties, headline):
    bad = {"type": "Feature", "geometry": square(), "properties": properties}
    assert parcel_map.area_check(bad)["status"] == "unavailable"
    response = write_response(tmp_path / "r.json", bad)
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "render", str(response), str(tmp_path / "m.html")],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0 and result.stderr == ""
    assert json.loads(result.stdout)["area_checks"][0]["status"] == "unavailable"
    (parcel,) = embedded_data(tmp_path / "m.html")
    assert parcel["geometry"] == square()
    facts = dict(parcel["facts"])
    assert facts["Owner"] == facts["Parcel number"] == "not in record"
    assert facts["Headline"] == headline


def test_missing_owner_is_distinct_from_present_parcel_number(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature(parcelnumb="0012-A"))
    output = tmp_path / "m.html"
    parcel_map.render(response, output)
    facts = dict(embedded_data(output)[0]["facts"])
    assert facts["Owner"] == "not in record"
    assert facts["Parcel number"] == "0012-A"


def test_mismatch_is_named_in_warning_and_guide(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature(ll_gissqft=1.0))
    summary = parcel_map.render(response, tmp_path / "m.html")
    assert "mismatch" in summary["warnings"][0].lower()
    guide = (SCRIPT.parents[1] / "references/map.md").read_text(encoding="utf-8")
    assert "area_checks" in guide


def test_missing_geometry_field_is_rejected(tmp_path):
    bare = feature(None, lat="39.9", lon="-75.03")
    del bare["geometry"]
    with pytest.raises(MapError, match="omits geometry"):
        parcel_map.render(write_response(tmp_path / "r.json", bare), tmp_path / "m.html")
    assert not (tmp_path / "m.html").exists()


def test_skill_keeps_geometry_when_mapping():
    skill = (SCRIPT.parents[1] / "SKILL.md").read_text(encoding="utf-8")
    guide = (SCRIPT.parents[1] / "references/map.md").read_text(encoding="utf-8")
    assert "return_geometry=true" in skill and "return_geometry=true" in guide
    assert "stop and report it as an open risk" not in guide


@pytest.mark.parametrize(("lon", "lat"), [(-114.07, 51.05), (-99.13, 19.43)])  # Calgary, CDMX
def test_bounds_reject_canada_and_mexico(lon, lat):
    with pytest.raises(MapError, match="outside the United States"):
        parcel_map.validate_geometry(square(lon=lon, lat=lat))


def test_non_us_path_is_rejected(tmp_path):
    toronto = feature(square(lon=-79.4, lat=43.7))
    toronto["properties"]["path"] = "/ca/on/toronto/1"
    with pytest.raises(MapError, match="outside the United States"):
        parcel_map.render(write_response(tmp_path / "r.json", toronto), tmp_path / "m.html")


def test_positions_with_altitude_are_accepted(tmp_path):
    geometry = square()
    geometry["coordinates"][0] = [[*p, 12.5] for p in geometry["coordinates"][0]]
    parcel_map.validate_geometry(geometry)
    assert parcel_map.geometry_area_sqft(geometry) == pytest.approx(expected_sqft(), rel=1e-6)
    response = write_response(tmp_path / "r.json", feature(geometry, ll_gissqft=expected_sqft()))
    assert parcel_map.render(response, tmp_path / "m.html")["warnings"] == []


def test_antimeridian_ring_area_and_display(tmp_path):
    ring = [[179.95, 52.0], [-179.95, 52.0], [-179.95, 52.1], [179.95, 52.1], [179.95, 52.0]]
    geometry = {"type": "Polygon", "coordinates": [ring]}
    parcel_map.validate_geometry(geometry)
    expected = expected_sqft(lon=179.95, lat=52.0, size=0.1)
    assert parcel_map.geometry_area_sqft(geometry) == pytest.approx(expected, rel=1e-3)
    response = write_response(tmp_path / "r.json", feature(geometry, ll_gissqft=expected))
    parcel_map.render(response, tmp_path / "m.html")
    page = (tmp_path / "m.html").read_text(encoding="utf-8")
    data = json.loads(re.search(r'id="parcel-data">(.*?)</script>', page, re.S).group(1))
    lons = [p[0] for p in data[0]["geometry"]["coordinates"][0]]
    assert max(lons) - min(lons) < 1


def test_no_replace_never_overwrites_a_file_created_after_the_check(tmp_path, monkeypatch):
    output = tmp_path / "m.html"
    output.write_text("keep", encoding="utf-8")
    monkeypatch.setattr(parcel_map.os.path, "lexists", lambda path: False)
    with pytest.raises(MapError, match="exists"):
        parcel_map.render(write_response(tmp_path / "r.json", good_feature()), output)
    assert output.read_text(encoding="utf-8") == "keep"
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".map-")] == []


def test_main_prints_summary_json(tmp_path, capsys):
    response = write_response(tmp_path / "r.json", good_feature())
    assert parcel_map.main(["render", str(response), str(tmp_path / "m.html")]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["output"] == str(tmp_path / "m.html")
    assert captured.err == "" and (tmp_path / "m.html").exists()


def test_main_reports_map_error_on_one_line(tmp_path, capsys):
    response = write_response(tmp_path / "r.json", good_feature(), good_feature())
    assert parcel_map.main(["render", str(response), str(tmp_path / "m.html")]) == 1
    err = capsys.readouterr().err
    assert err.startswith("error: Response has several parcels") and err.count("\n") == 1
    assert not (tmp_path / "m.html").exists()


def test_main_reports_os_error(tmp_path, capsys):
    missing = tmp_path / "missing.json"
    assert parcel_map.main(["render", str(missing), str(tmp_path / "m.html")]) == 1
    captured = capsys.readouterr()
    assert captured.err == f"error: [Errno 2] No such file or directory: {str(missing)!r}\n"
    assert captured.out == "" and not (tmp_path / "m.html").exists()


def _render_doc(tmp_path, document):
    response = tmp_path / "r.json"
    response.write_text(
        document if isinstance(document, str) else json.dumps(document), encoding="utf-8"
    )
    return parcel_map.render(response, tmp_path / "m.html")


def test_render_rejects_invalid_json_and_non_object_features(tmp_path):
    with pytest.raises(MapError, match="not valid JSON"):
        _render_doc(tmp_path, "{nope")
    with pytest.raises(MapError, match="Expected a Regrid parcel response"):
        _render_doc(tmp_path, {"parcels": {"features": [1]}})


@pytest.mark.parametrize(
    "geometry",
    [
        "x",
        {"type": "MultiPolygon", "coordinates": []},
        {"type": "Polygon", "coordinates": [[[1], [2, 3], [4, 5], [1]]]},
        {
            "type": "Polygon",
            "coordinates": [
                [
                    [-75.03, 39.9],
                    [-75.02, 39.9],
                    [-75.02, 39.91],
                    ["nan", 39.9],
                    [-75.03, 39.9],
                ]
            ],
        },
    ],
)
def test_render_rejects_bad_geometry(tmp_path, geometry):
    with pytest.raises(
        MapError,
        match="^(Unsupported geometry type|Invalid geometry coordinates"
        "|Geometry positions must start with longitude and latitude"
        "|Geometry coordinates must be finite numbers"
        "|Geometry lies outside the United States)$",
    ):
        _render_doc(tmp_path, {"parcels": {"features": [feature(geometry)]}})
    assert not (tmp_path / "m.html").exists()


def test_render_accepts_numeric_string_area(tmp_path):
    doc = {"parcels": {"features": [good_feature(ll_gissqft=str(expected_sqft()))]}}
    assert _render_doc(tmp_path, doc)["area_checks"][0]["status"] == "ok"
    assert parcel_map.parse_finite("abc") is None


def test_write_falls_back_without_hard_links(tmp_path, monkeypatch):
    def no_link(*args, **kwargs):
        raise OSError("links unsupported")

    monkeypatch.setattr(os, "link", no_link)
    response = write_response(tmp_path / "r.json", good_feature())
    target = tmp_path / "m.html"
    parcel_map.render(response, target)
    assert target.exists()
    with pytest.raises(MapError, match="exists"):
        parcel_map.render(response, target)

    target.write_bytes(b"keep")
    monkeypatch.setattr(parcel_map.os.path, "lexists", lambda _p: False)
    with pytest.raises(MapError, match="exists"):
        parcel_map.render(response, target)
    assert target.read_bytes() == b"keep"


def test_temp_name_collision_is_retried(tmp_path, monkeypatch):
    names = iter(["aa", "aa", "bb"])
    monkeypatch.setattr(parcel_map.secrets, "token_hex", lambda n: next(names))
    (tmp_path / ".map-aa.tmp").write_bytes(b"")
    response = write_response(tmp_path / "r.json", good_feature())
    parcel_map.render(response, tmp_path / "m.html")
    assert (tmp_path / "m.html").exists()
    # The colliding temp file is left alone and no new temp file is left behind.
    assert sorted(p.name for p in tmp_path.iterdir()) == [".map-aa.tmp", "m.html", "r.json"]


def test_module_runs_as_script(tmp_path):
    import subprocess

    response = write_response(tmp_path / "r.json", good_feature())
    proc = subprocess.run(
        [sys.executable, "-W", "error", "-m", "regrid.offline.map", "render", str(response)]
        + [str(tmp_path / "m.html")],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert (tmp_path / "m.html").exists()


def _other(geometry, n=2, **fields):
    """A neighbour: the fixture feature with a different ll_uuid than the subject."""
    item = feature(geometry, **fields)
    item["properties"]["ll_uuid"] = f"00000000-0000-4000-8000-00000000000{n}"
    return item


def _page_blocks(page_path):
    page = page_path.read_text(encoding="utf-8")
    blocks = {}
    for name in ("parcel-data", "neighbour-data"):
        match = re.search(rf'<script type="application/json" id="{name}">(.*?)</script>', page)
        blocks[name] = None if match is None else match.group(1)
    return page, blocks


def test_neighbours_drawn_and_subject_excluded(tmp_path):
    subject = good_feature()
    others = [_other(square(lon=-75.0289, lat=39.9)), subject]
    response = write_response(tmp_path / "r.json", subject)
    near = write_response(tmp_path / "n.json", *others)
    summary = parcel_map.render(response, tmp_path / "m.html", neighbours_path=near)
    assert summary["neighbours"] == 1 and summary["features"] == 1
    assert len(summary["area_checks"]) == 1
    _, blocks = _page_blocks(tmp_path / "m.html")
    assert len(json.loads(blocks["neighbour-data"])) == 1


@pytest.mark.parametrize("missing", ["subject", "neighbour", "both"])
def test_neighbours_match_full_parcel_path_when_uuid_missing(tmp_path, missing):
    subject = good_feature()
    subject["id"] = 7
    # The same parcel can have different feature IDs in two API responses.
    duplicate = good_feature(path=subject["properties"]["path"])
    del duplicate["properties"]["path"]
    duplicate["id"] = 8
    other = _other(square(lon=-75.0289))
    other["id"] = 7
    other["properties"]["path"] = "/us/nj/camden/haddonfield/2"
    if missing in ("subject", "both"):
        del subject["properties"]["ll_uuid"]
    if missing in ("neighbour", "both"):
        del duplicate["properties"]["ll_uuid"]
    response = write_response(tmp_path / "r.json", subject)
    near = write_response(tmp_path / "n.json", duplicate, other)
    output = tmp_path / "m.html"
    summary = parcel_map.render(response, output, neighbours_path=near)
    assert summary["neighbours"] == 1
    assert summary["warnings"] == []
    assert [item["geometry"] for item in embedded_data(output, "neighbour-data")] == [
        other["geometry"]
    ]


def test_neighbours_prefer_shared_uuids_over_parcel_paths(tmp_path):
    subject = good_feature()
    duplicate = good_feature()
    duplicate["properties"]["path"] = "/us/nj/camden/haddonfield/2"
    stacked = _other(square(), owner="Stacked")
    response = write_response(tmp_path / "r.json", subject)
    near = write_response(tmp_path / "n.json", duplicate, stacked)
    output = tmp_path / "m.html"
    summary = parcel_map.render(response, output, neighbours_path=near)
    assert summary["neighbours"] == 1
    assert summary["warnings"] == []
    (neighbour,) = embedded_data(output, "neighbour-data")
    assert dict(neighbour["facts"])["Owner"] == "Stacked"


def test_neighbours_fall_back_to_nested_parcel_path_for_place_scope(tmp_path):
    subject = good_feature()
    duplicate = good_feature(path=subject["properties"]["path"])
    del duplicate["properties"]["ll_uuid"]
    duplicate["properties"]["path"] = "/us/nj/camden/haddonfield"
    near = write_response(tmp_path / "n.json", duplicate)
    assert parcel_map.load_neighbours(near, [subject]) == ([], [])


@pytest.mark.parametrize("outside", ["properties", "fields"])
def test_neighbour_path_match_cannot_hide_out_of_scope_path(tmp_path, outside):
    subject = good_feature()
    other = good_feature(path=subject["properties"]["path"])
    properties = other["properties"]
    del properties["ll_uuid"]
    source = properties if outside == "properties" else properties["fields"]
    source["path"] = "/ca/on/example"
    near = write_response(tmp_path / "n.json", other)
    drawn, warnings = parcel_map.load_neighbours(near, [subject])
    assert drawn == []
    assert warnings == ["Neighbour 0 skipped: Geometry lies outside the United States"]


@pytest.mark.parametrize("outside", ["properties", "fields"])
def test_neighbour_uuid_match_cannot_hide_out_of_scope_path(tmp_path, outside):
    subject = good_feature()
    other = good_feature(path=subject["properties"]["path"])
    properties = other["properties"]
    source = properties if outside == "properties" else properties["fields"]
    source["path"] = "/ca/on/example"
    near = write_response(tmp_path / "n.json", other)
    drawn, warnings = parcel_map.load_neighbours(near, [subject])
    assert drawn == []
    assert warnings == [f"Neighbour 0 skipped: {parcel_map.OUTSIDE_US}"]


@pytest.mark.parametrize("all_candidates", [False, True])
def test_neighbours_match_only_selected_subjects(tmp_path, all_candidates):
    first = good_feature(owner="First")
    del first["properties"]["path"]
    second = _other(square(), owner="Second")
    del second["properties"]["ll_uuid"]
    second["properties"]["path"] = "/us/nj/camden/haddonfield/2"
    response = write_response(tmp_path / "r.json", first, second)
    near = write_response(tmp_path / "n.json", first, second)
    output = tmp_path / "m.html"
    summary = parcel_map.render(
        response,
        output,
        neighbours_path=near,
        all_candidates=all_candidates,
        index=None if all_candidates else 0,
    )
    assert summary["neighbours"] == (0 if all_candidates else 1)
    assert len(summary["warnings"]) == (0 if all_candidates else 1)
    assert [dict(item["facts"])["Owner"] for item in embedded_data(output, "neighbour-data")] == (
        [] if all_candidates else ["Second"]
    )


@pytest.mark.parametrize(
    "path",
    [
        "/us/nj/camden",
        "/us/nj/camden/haddonfield",
        "/us/nj/camden/123",
        "/us/nj/camden/haddonfield/zone",
        "/us/nj/camden/haddonfield/١",
        "/us/nj/camden/haddonfield/extra/1",
        "/us/nj/camden/haddonfield/1/",
        "/us/nj/camden/ /1",
        "/us/./camden/haddonfield/1",
        "/us/nj/../haddonfield/1",
        "/us/nj/camden/haddonfield?a=1/1",
        "/us/nj/camden/haddonfield#x/1",
        "/us/\x00/camden/haddonfield/1",
        "/us/nj/\u200b/haddonfield/1",
    ],
)
def test_neighbours_keep_unidentifiable_parcels(tmp_path, path):
    item = good_feature()
    del item["properties"]["ll_uuid"]
    item["properties"]["path"] = path
    response = write_response(tmp_path / "r.json", item)
    near = write_response(tmp_path / "n.json", item)
    output = tmp_path / "m.html"
    summary = parcel_map.render(response, output, neighbours_path=near)
    assert summary["neighbours"] == 1
    assert summary["warnings"] == [
        "Neighbour 0 may repeat a selected parcel because no UUID or full parcel path can be compared"
    ]
    assert [n["geometry"] for n in embedded_data(output, "neighbour-data")] == [item["geometry"]]


@pytest.mark.parametrize("neighbour_id", [7, 8, "007"])
def test_feature_ids_alone_cannot_identify_neighbours(tmp_path, neighbour_id):
    subject = good_feature()
    other = _other(square(lon=-75.0289))
    for record in (subject, other):
        del record["properties"]["ll_uuid"]
        del record["properties"]["path"]
    subject["id"] = 7
    other["id"] = neighbour_id
    response = write_response(tmp_path / "r.json", subject)
    near = write_response(tmp_path / "n.json", other)
    output = tmp_path / "m.html"
    summary = parcel_map.render(response, output, neighbours_path=near)
    assert summary["neighbours"] == 1
    assert len(summary["warnings"]) == 1
    assert "may repeat a selected parcel" in summary["warnings"][0]
    assert summary["warnings"][0] in output.read_text(encoding="utf-8")


def test_bad_neighbour_is_skipped_with_warning(tmp_path):
    bad = _other({"type": "Point", "coordinates": [-75.03, 39.9]})
    response = write_response(tmp_path / "r.json", good_feature())
    near = write_response(tmp_path / "n.json", bad)
    summary = parcel_map.render(response, tmp_path / "m.html", neighbours_path=near)
    assert summary["neighbours"] == 0 and summary["warnings"][0].startswith("Neighbour 0 skipped")


def test_neighbour_degenerate_rings_are_dropped_with_warning(tmp_path):
    multi = {
        "type": "MultiPolygon",
        "coordinates": [square(lon=-75.0289)["coordinates"], [_sliver(-75.02, 39.91)]],
    }
    response = write_response(tmp_path / "r.json", good_feature())
    near = write_response(tmp_path / "n.json", _other(multi))
    summary = parcel_map.render(response, tmp_path / "m.html", neighbours_path=near)
    assert summary["neighbours"] == 1
    assert "Neighbour 0: Degenerate ring skipped" in summary["warnings"]


def test_neighbour_data_is_escaped_and_styled(tmp_path):
    hostile = _other(square(lon=-75.0289), owner="</script><b>&x")
    response = write_response(tmp_path / "r.json", good_feature())
    near = write_response(tmp_path / "n.json", hostile)
    parcel_map.render(response, tmp_path / "m.html", neighbours_path=near)
    page, blocks = _page_blocks(tmp_path / "m.html")
    raw = blocks["neighbour-data"]
    assert "<" not in raw and ">" not in raw and "&" not in raw
    assert '"#ffffff"' in page and "fillOpacity: 0.05" in page


def test_no_neighbours_keeps_summary_and_page_compatible(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature())
    summary = parcel_map.render(response, tmp_path / "m.html")
    assert summary["neighbours"] == 0
    _, blocks = _page_blocks(tmp_path / "m.html")
    assert json.loads(blocks["neighbour-data"]) == []


def test_non_feature_neighbour_entries_and_bad_file(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature())
    near = tmp_path / "n.json"
    near.write_text(json.dumps({"parcels": {"features": ["x", None]}}), encoding="utf-8")
    summary = parcel_map.render(response, tmp_path / "m.html", neighbours_path=near)
    assert summary["neighbours"] == 0
    assert summary["warnings"] == [
        "Neighbour 0 skipped: Neighbour is not a parcel feature",
        "Neighbour 1 skipped: Neighbour is not a parcel feature",
    ]
    near.write_text("not json", encoding="utf-8")
    summary = parcel_map.render(response, tmp_path / "m2.html", neighbours_path=near)
    assert summary["features"] == 1 and summary["neighbours"] == 0
    assert summary["warnings"] == ["Neighbours skipped: Neighbours file is not valid JSON"]
    assert (tmp_path / "m2.html").exists()
    near.write_text("{}", encoding="utf-8")
    summary = parcel_map.render(response, tmp_path / "m3.html", neighbours_path=near)
    assert summary["warnings"][0].startswith("Neighbours skipped: Expected a Regrid")


def test_missing_neighbours_file_keeps_subject_map(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature())
    summary = parcel_map.render(
        response, tmp_path / "m.html", neighbours_path=tmp_path / "absent.json"
    )
    assert summary["features"] == 1 and summary["neighbours"] == 0
    assert len(summary["warnings"]) == 1
    assert summary["warnings"][0].startswith("Neighbours skipped: ")
    assert "\n" not in summary["warnings"][0]


def test_neighbours_cli_flag_from_extracted_skill(tmp_path):
    from zipfile import ZipFile

    build_path = SCRIPT.parents[5] / "scripts/build_claude_plugins.py"
    spec = importlib.util.spec_from_file_location("map_test_builder_nb", build_path)
    assert spec and spec.loader
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    archives = builder.build(SCRIPT.parents[3], tmp_path / "archives")
    with ZipFile(archives[-1]) as archive:
        archive.extractall(tmp_path / "extracted")
    helper = tmp_path / "extracted/property-research/scripts/map.py"
    subject = good_feature()
    subject["id"] = 7
    del subject["properties"]["ll_uuid"]
    duplicate = good_feature()
    duplicate["id"] = 8
    other = _other(square(lon=-75.0289))
    other["id"] = 7
    other["properties"]["path"] = "/us/nj/camden/haddonfield/2"
    response = write_response(tmp_path / "r.json", subject)
    near = write_response(tmp_path / "n.json", duplicate, other)
    output = tmp_path / "map.html"
    result = subprocess.run(
        [sys.executable, "-I", str(helper), "render", str(response), str(output)]
        + ["--neighbours", str(near)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["neighbours"] == 1
    assert embedded_data(output, "neighbour-data")[0]["geometry"] == other["geometry"]


CORE_COLUMNS = [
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
]


def _rows(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.reader(handle))


def test_csv_core_columns_and_formula_guard(tmp_path):
    f = good_feature(owner='=HYPERLINK("x")', parcelnumb='1,2 "q"\nz', lat="39.9", lon="-75.03")
    summary = parcel_map.export(write_response(tmp_path / "r.json", f), csv_path=tmp_path / "o.csv")
    raw = (tmp_path / "o.csv").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf") and b"\r\n" in raw
    rows = _rows(tmp_path / "o.csv")
    assert rows[0] == CORE_COLUMNS
    assert rows[1][3] == '\'=HYPERLINK("x")' and rows[1][4] == '1,2 "q"\nz'
    assert rows[1][5] == "" and rows[1][9] == "-75.03"
    assert summary == {
        "features": 1,
        "csv": str(tmp_path / "o.csv"),
        "geojson": None,
        "columns": CORE_COLUMNS,
    }


def test_all_fields_appends_sorted(tmp_path):
    f = good_feature(zeta="z", alpha={"a": 1}, owner="O", flag=True, nothing=None)
    summary = parcel_map.export(
        write_response(tmp_path / "r.json", f), csv_path=tmp_path / "o.csv", all_fields=True
    )
    rows = _rows(tmp_path / "o.csv")
    extras = ["alpha", "flag", "ll_gissqft", "nothing", "zeta"]
    extras = [name for name in extras if name not in CORE_COLUMNS]
    assert summary["columns"] == CORE_COLUMNS + extras
    assert rows[0] == CORE_COLUMNS + extras
    record = dict(zip(summary["columns"], rows[1], strict=True))
    assert record["alpha"] == '{"a": 1}' and record["flag"] == "True" and record["nothing"] == ""


def test_geojson_keeps_geometry_verbatim(tmp_path):
    f = good_feature(owner="=X")
    parcel_map.export(write_response(tmp_path / "r.json", f), geojson_path=tmp_path / "o.geojson")
    out = json.loads((tmp_path / "o.geojson").read_text(encoding="utf-8"))
    assert out["type"] == "FeatureCollection" and out["features"][0]["geometry"] == f["geometry"]
    props = out["features"][0]["properties"]
    assert (
        list(props) == CORE_COLUMNS and props["owner"] == "=X" and props["ll_last_refresh"] is None
    )


def test_export_requires_an_output(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature())
    with pytest.raises(MapError, match="Choose --csv and/or --geojson"):
        parcel_map.export(response)


def test_export_refuses_overwrite_and_invalid_before_writing(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature())
    existing = tmp_path / "o.csv"
    existing.write_text("keep", encoding="utf-8")
    with pytest.raises(MapError, match="--replace"):
        parcel_map.export(response, csv_path=existing, geojson_path=tmp_path / "o.geojson")
    assert existing.read_text(encoding="utf-8") == "keep" and not (tmp_path / "o.geojson").exists()
    parcel_map.export(response, csv_path=existing, replace=True)
    assert existing.read_bytes().startswith(b"\xef\xbb\xbf")

    same = tmp_path / "same"
    with pytest.raises(MapError, match="different files"):
        parcel_map.export(response, csv_path=same, geojson_path=same)

    bad = good_feature()
    bad["properties"]["path"] = "/ca/on/x"
    outside = good_feature()
    outside["geometry"] = square(lon=-100.0, lat=60.0)  # not in any US box
    broken = good_feature()
    broken["geometry"] = {"type": "Point", "coordinates": [-75, 39.9]}
    for number, invalid in enumerate((bad, outside, broken)):
        r = write_response(tmp_path / f"bad{number}.json", good_feature(), invalid)
        with pytest.raises(MapError):
            parcel_map.export(
                r, csv_path=tmp_path / f"b{number}.csv", geojson_path=tmp_path / f"b{number}.gj"
            )
        assert not (tmp_path / f"b{number}.csv").exists()
        assert not (tmp_path / f"b{number}.gj").exists()


def test_export_geometry_requirements(tmp_path):
    null_geo = good_feature()
    null_geo["geometry"] = None
    r = write_response(tmp_path / "n.json", null_geo)
    parcel_map.export(r, csv_path=tmp_path / "n.csv")  # CSV needs no boundary
    parcel_map.export(r, geojson_path=tmp_path / "n.geojson")
    assert (
        json.loads((tmp_path / "n.geojson").read_text(encoding="utf-8"))["features"][0]["geometry"]
        is None
    )
    omitted = good_feature()
    del omitted["geometry"]
    r = write_response(tmp_path / "o.json", omitted)
    parcel_map.export(r, csv_path=tmp_path / "o.csv")
    with pytest.raises(MapError, match="omits geometry"):
        parcel_map.export(r, geojson_path=tmp_path / "o.geojson")
    r = write_response(tmp_path / "x.json", "not a feature")
    with pytest.raises(MapError, match="Expected a Regrid parcel response"):
        parcel_map.export(r, csv_path=tmp_path / "x.csv")
    (tmp_path / "junk.json").write_text("{", encoding="utf-8")
    with pytest.raises(MapError, match="not valid JSON"):
        parcel_map.export(tmp_path / "junk.json", csv_path=tmp_path / "j.csv")


def test_export_main_subcommand(tmp_path, capsys):
    response = write_response(tmp_path / "r.json", good_feature())
    args = ["export", str(response), "--csv", str(tmp_path / "o.csv"), "--all-fields"]
    assert parcel_map.main(args) == 0
    assert json.loads(capsys.readouterr().out)["features"] == 1
    assert parcel_map.main(["export", str(response)]) == 1
    captured = capsys.readouterr()
    assert captured.err == "error: Choose --csv and/or --geojson\n" and captured.out == ""


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("-75.03", "-75.03"),
        ("-1e3", "-1e3"),
        (-75.03, "-75.03"),
        ("+.5", "+.5"),
        (" -42.5", "' -42.5"),
        ("\t-42", "'\t-42"),
        ("\n-42", "'\n-42"),
        ("\nplain", "'\nplain"),
        ("  Normal LLC", "  Normal LLC"),
        ("", ""),
        (None, ""),
        ("-SUM(A1)", "'-SUM(A1)"),
        ("+1-2", "'+1-2"),
        ("\t=x", "'\t=x"),
        ("\r=x", "'\r=x"),
        ("\n=1+1", "'\n=1+1"),
        (" =1+1", "' =1+1"),
        ("\u00a0=1+1", "'\u00a0=1+1"),
        (" +1+1", "' +1+1"),
        ("\r\n@SUM(A1)", "'\r\n@SUM(A1)"),
        ("=1", "'=1"),
        ("@a", "'@a"),
        ("-nan", "'-nan"),
        ("-1e999", "'-1e999"),
    ],
)
def test_csv_cell_numbers_unprefixed(value, expected):
    assert parcel_map._csv_cell(value) == expected


def test_export_precheck_leaves_no_partial_csv(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature())
    csv_target = tmp_path / "o.csv"
    with pytest.raises(MapError, match="directory"):
        parcel_map.export(
            response, csv_path=csv_target, geojson_path=tmp_path / "missing" / "o.geojson"
        )
    assert not csv_target.exists()
    with pytest.raises(MapError, match="different files"):
        parcel_map.export(
            response, csv_path=tmp_path / "x.csv", geojson_path=tmp_path / "sub" / ".." / "x.csv"
        )
    assert not (tmp_path / "x.csv").exists()


def test_export_all_fields_header_is_formula_guarded(tmp_path):
    response = write_response(
        tmp_path / "r.json",
        good_feature(**{"=cmd": "x", " =evil": "z", "\n+bad": "w", "plain": "y"}),
    )
    out = tmp_path / "o.csv"
    parcel_map.export(response, csv_path=out, all_fields=True)
    with out.open(encoding="utf-8-sig", newline="") as handle:
        header = next(csv.reader(handle))
    assert "'=cmd" in header and "=cmd" not in header
    assert "' =evil" in header and " =evil" not in header
    assert "'\n+bad" in header and "\n+bad" not in header
    assert "plain" in header


def test_export_non_finite_reports_one_line_and_writes_nothing(tmp_path, capsys):
    response = tmp_path / "r.json"
    response.write_text(
        '{"parcels":{"features":[{"type":"Feature","geometry":null,'
        '"properties":{"path":"/us/nj/x","headline":NaN,"fields":{}}}]}}',
        encoding="utf-8",
    )
    gj = tmp_path / "o.geojson"
    csv_out = tmp_path / "o.csv"
    assert (
        parcel_map.main(["export", str(response), "--csv", str(csv_out), "--geojson", str(gj)]) == 1
    )
    err = capsys.readouterr().err
    assert err.startswith("error: ") and err.count("\n") == 1 and "Traceback" not in err
    assert not gj.exists() and not csv_out.exists()


def _with_gisacre_literal(tmp_path, literal):
    placeholder = 987654.321
    parcels = {"type": "FeatureCollection", "features": [good_feature(ll_gisacre=placeholder)]}
    text = json.dumps({"parcels": parcels})
    assert text.count(str(placeholder)) == 1
    response = tmp_path / "r.json"
    response.write_text(text.replace(str(placeholder), literal), encoding="utf-8")
    return response


@pytest.mark.parametrize("literal", ["1e999", "-1e999"])
@pytest.mark.parametrize("operation", ["render", "export", "merge"])
def test_overflowing_json_number_is_rejected(tmp_path, literal, operation):
    response = _with_gisacre_literal(tmp_path, literal)
    out = tmp_path / "out"
    with pytest.raises(MapError, match="not JSON"):
        if operation == "render":
            parcel_map.render(response, out)
        elif operation == "export":
            parcel_map.export(response, csv_path=out)
        else:
            parcel_map.merge_responses([response], out)
    assert not out.exists()


def test_finite_exponent_json_number_is_accepted(tmp_path):
    response = _with_gisacre_literal(tmp_path, "1.5e2")
    parcel_map.render(response, tmp_path / "m.html")
    assert ["GIS acres", "150.0"] in embedded_data(tmp_path / "m.html")[0]["facts"]


@pytest.mark.parametrize("replace", [False, True])
def test_export_refuses_output_equal_to_response(tmp_path, replace):
    response = write_response(tmp_path / "r.json", good_feature())
    before = response.read_text(encoding="utf-8")
    alias = tmp_path / "sub" / ".." / "r.json"
    (tmp_path / "sub").mkdir()
    with pytest.raises(MapError, match="response"):
        parcel_map.export(response, csv_path=alias, replace=replace)
    with pytest.raises(MapError, match="response"):
        parcel_map.export(response, geojson_path=response, replace=replace)
    assert response.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("replace", [False, True])
def test_render_refuses_output_equal_to_response_or_neighbours(tmp_path, replace):
    response = write_response(tmp_path / "r.json", good_feature())
    neighbours = write_response(tmp_path / "n.json", good_feature())
    before = (response.read_text(encoding="utf-8"), neighbours.read_text(encoding="utf-8"))
    alias = tmp_path / "sub" / ".." / "r.json"
    (tmp_path / "sub").mkdir()
    with pytest.raises(MapError, match="response"):
        parcel_map.render(response, alias, replace=replace)
    with pytest.raises(MapError, match="neighbours"):
        parcel_map.render(response, neighbours, replace=replace, neighbours_path=neighbours)
    assert (response.read_text(encoding="utf-8"), neighbours.read_text(encoding="utf-8")) == before


def test_public_point_helpers():
    assert parcel_map.parse_finite(" 1.5 ") == 1.5 and parcel_map.parse_finite("x") is None
    inside = good_feature(lat=39.9, lon=-75.03)
    assert parcel_map.fallback_point(inside) == [39.9, -75.03]
    assert parcel_map.fallback_point(good_feature(lat=0, lon=0)) is None


def test_render_html_replaces_markers_in_one_pass():
    subject = good_feature()
    subject["properties"]["headline"] = "x __NEIGHBOURS__ y"
    page = parcel_map.render_html(
        [subject],
        candidates=False,
        retrieved_at=None,
        warnings=["warn __DATA__"],
        neighbours=[{"owner": "ACME __DATA__ LLC", "coords": []}],
    )
    for name in ("parcel-data", "neighbour-data"):
        match = re.search(rf'<script type="application/json" id="{name}">(.*?)</script>', page)
        json.loads(match.group(1))
    assert "ACME __DATA__ LLC" in page
    assert "x __NEIGHBOURS__ y" in page


def test_area_check_non_finite_ratio_is_unavailable():
    result = parcel_map.area_check(good_feature(ll_gissqft=1e-320))
    assert result["status"] == "unavailable" and result["ratio"] is None


def test_csv_cell_non_ascii_digits_prefixed():
    assert parcel_map._csv_cell("-١٢") == "'-١٢"


def test_csv_cell_nan_in_container_is_error():
    with pytest.raises(MapError, match="not JSON"):
        parcel_map._csv_cell({"a": float("nan")})


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_csv_cell_non_finite_scalar_is_error(value):
    with pytest.raises(MapError, match="not JSON"):
        parcel_map._csv_cell(value)


def test_check_mappable_matches_render_messages():
    parcel_map.check_mappable(good_feature())
    with pytest.raises(MapError, match="outside the United States"):
        parcel_map.check_mappable({**good_feature(), "properties": {"path": "/ca/on/x"}})
    no_geometry = {k: v for k, v in good_feature().items() if k != "geometry"}
    with pytest.raises(MapError, match="omits geometry"):
        parcel_map.check_mappable(no_geometry)
    with pytest.raises(MapError, match="Unsupported geometry type"):
        parcel_map.check_mappable({**good_feature(), "geometry": {"type": "Nope"}})
    with pytest.raises(MapError, match="no boundary and no usable coordinates"):
        parcel_map.check_mappable({**good_feature(), "geometry": None})
    parcel_map.check_mappable(
        {
            **good_feature(),
            "geometry": None,
            "properties": {"fields": {"lat": "30", "lon": "-90"}},
        }
    )
    with pytest.raises(MapError, match="Candidate 2: .*outside"):
        parcel_map.check_mappable(
            {"properties": {"path": "/ca/x"}, "geometry": None}, label="Candidate 2"
        )


def test_render_missing_output_directory_is_clean_error(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature())
    with pytest.raises(MapError, match="Output directory does not exist"):
        parcel_map.render(response, tmp_path / "nodir" / "o.html")


def test_zero_area_ring_is_rejected(tmp_path):
    point = [-75.03, 39.9]
    degenerate = _other({"type": "Polygon", "coordinates": [[point] * 4]})
    with pytest.raises(MapError, match="zero area"):
        parcel_map.render(write_response(tmp_path / "r.json", degenerate), tmp_path / "m.html")
    collinear = [[-75.03, 39.9], [-75.02, 39.9], [-75.01, 39.9], [-75.03, 39.9]]
    with pytest.raises(MapError, match="zero area"):
        parcel_map.validate_geometry({"type": "Polygon", "coordinates": [collinear]})


def _ring(points):
    return {"type": "Polygon", "coordinates": [[*points, points[0]]]}


def test_zero_area_check_is_precise_at_real_coordinates():
    lon, lat, d = -122.4194, 37.7749, 2.7e-6  # about 0.3 m
    small = _ring([[lon, lat], [lon + d, lat], [lon + d, lat + d], [lon, lat + d]])
    parcel_map.validate_geometry(small)
    parcel_map.validate_geometry(
        _ring([[179.95, 52.0], [-179.95, 52.0], [-179.95, 52.1], [179.95, 52.1]])
    )
    for bad in (
        _ring([[lon, lat], [lon + d, lat + d], [lon + 2 * d, lat + 2 * d]]),
        _ring([[lon, lat], [lon + d, lat], [lon, lat]]),
        _ring([[lon, lat], [lon + 0.01, lat], [lon + 0.02, lat], [lon + 0.01, lat]]),
    ):
        with pytest.raises(MapError, match="zero area"):
            parcel_map.validate_geometry(bad)


def _sliver(lon, lat):
    d = 1e-9  # about 1e-4 m, area far below 0.01 m2
    return [[lon, lat], [lon + d, lat], [lon + d, lat + d], [lon, lat + d], [lon, lat]]


def test_sliver_hole_is_dropped_with_a_warning(tmp_path):
    geometry = square()
    geometry["coordinates"].append(_sliver(-75.0295, 39.9005))
    item = _other(geometry, ll_gissqft=expected_sqft())
    summary = parcel_map.render(write_response(tmp_path / "r.json", item), tmp_path / "m.html")
    assert summary["warnings"] == ["Parcel: Degenerate ring skipped"]
    assert summary["area_checks"][0]["status"] == "ok"


def test_sliver_member_polygon_is_dropped_but_others_remain(tmp_path):
    multi = {
        "type": "MultiPolygon",
        "coordinates": [square()["coordinates"], [_sliver(-75.02, 39.91)]],
    }
    item = _other(multi, ll_gissqft=expected_sqft())
    summary = parcel_map.render(write_response(tmp_path / "r.json", item), tmp_path / "m.html")
    assert summary["warnings"] == ["Parcel: Degenerate ring skipped"]
    assert summary["area_checks"][0]["status"] == "ok"
    pruned, dropped = parcel_map.prune_geometry(multi)
    assert len(pruned["coordinates"]) == 1 and len(dropped) == 1


def test_only_degenerate_polygons_still_fail():
    multi = {"type": "MultiPolygon", "coordinates": [[_sliver(-75.02, 39.91)]]}
    with pytest.raises(MapError, match="Polygon ring has zero area"):
        parcel_map.validate_geometry(multi)


def test_same_file_key_folds_case_and_unicode(tmp_path):
    assert parcel_map.same_file_key(tmp_path / "RESP.json") == parcel_map.same_file_key(
        tmp_path / "resp.json"
    )
    nfc, nfd = "café.json", "café.json"
    assert parcel_map.same_file_key(tmp_path / nfc) == parcel_map.same_file_key(tmp_path / nfd)
    assert parcel_map.same_file_key(tmp_path / "a.json") != parcel_map.same_file_key(
        tmp_path / "b.json"
    )


def test_render_refuses_case_variant_of_response(tmp_path):
    response = write_response(tmp_path / "RESP.json", good_feature())
    with pytest.raises(MapError, match="Output must not be the response file"):
        parcel_map.render(response, tmp_path / "resp.json", replace=True)


def test_export_refuses_unicode_variant_targets(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature())
    with pytest.raises(MapError, match="must be different files"):
        parcel_map.export(
            response, csv_path=tmp_path / "café.out", geojson_path=tmp_path / "café.out"
        )
    with pytest.raises(MapError, match="Output must not be the response file"):
        parcel_map.export(response, csv_path=tmp_path / "R.JSON", replace=True)


def _fields_only(**extra):
    item = good_feature(ll_uuid="00000000-0000-4000-8000-0000000000aa", **extra)
    del item["properties"]["ll_uuid"]
    return item


def test_feature_uuid_prefers_top_level_then_fields():
    uuid = parcel_map.feature_uuid
    assert uuid({"properties": {"ll_uuid": "a", "fields": {"ll_uuid": "b"}}}) == "a"
    assert uuid({"properties": {"ll_uuid": "", "fields": {"ll_uuid": "b"}}}) == "b"
    assert uuid({"properties": {"ll_uuid": 5, "fields": {"ll_uuid": "b"}}}) == "b"
    assert uuid({"properties": {"fields": {"ll_uuid": ""}}}) is None
    assert uuid({"properties": []}) is None
    assert uuid({}) is None


def test_feature_uuid_ignores_whitespace_only_values():
    uuid = parcel_map.feature_uuid
    assert uuid({"properties": {"ll_uuid": " ", "fields": {"ll_uuid": "b"}}}) == "b"
    assert (
        uuid({"ll_uuid": "root", "properties": {"ll_uuid": "\t", "fields": {"ll_uuid": " "}}})
        == "root"
    )
    assert (
        uuid({"ll_uuid": " \t\n", "properties": {"ll_uuid": " ", "fields": {"ll_uuid": "\t"}}})
        is None
    )
    assert uuid({"properties": {"ll_uuid": "   "}}) is None


def test_export_reads_fields_only_ll_uuid(tmp_path):
    response = write_response(tmp_path / "r.json", _fields_only(zoning="R1"))
    parcel_map.export(
        response, csv_path=tmp_path / "o.csv", geojson_path=tmp_path / "o.geojson", all_fields=True
    )
    rows = list(csv.DictReader((tmp_path / "o.csv").read_text(encoding="utf-8-sig").splitlines()))
    assert rows[0]["ll_uuid"] == "00000000-0000-4000-8000-0000000000aa"
    header = (tmp_path / "o.csv").read_text(encoding="utf-8-sig").splitlines()[0].split(",")
    assert header.count("ll_uuid") == 1 and "zoning" in header
    props = json.loads((tmp_path / "o.geojson").read_text(encoding="utf-8"))["features"][0][
        "properties"
    ]
    assert props["ll_uuid"] == "00000000-0000-4000-8000-0000000000aa"


def _root_only(uuid="abc"):
    item = good_feature()
    del item["properties"]["ll_uuid"]
    item["properties"]["fields"].pop("ll_uuid", None)
    item["ll_uuid"] = uuid
    return item


def test_feature_uuid_falls_back_to_feature_root():
    uuid = parcel_map.feature_uuid
    assert uuid({"ll_uuid": "root", "properties": {}}) == "root"
    assert uuid({"ll_uuid": "root", "properties": {"fields": {"ll_uuid": "b"}}}) == "b"
    assert uuid({"ll_uuid": "root", "properties": {"ll_uuid": "a"}}) == "a"
    assert uuid({"ll_uuid": "root"}) == "root"
    assert uuid({"ll_uuid": ""}) is None


def test_export_reads_root_only_ll_uuid(tmp_path):
    response = write_response(tmp_path / "r.json", _root_only())
    parcel_map.export(response, csv_path=tmp_path / "o.csv", geojson_path=tmp_path / "o.geojson")
    assert _rows(tmp_path / "o.csv")[1][CORE_COLUMNS.index("ll_uuid")] == "abc"
    props = json.loads((tmp_path / "o.geojson").read_text(encoding="utf-8"))["features"][0][
        "properties"
    ]
    assert props["ll_uuid"] == "abc"


def test_export_prefers_nested_ll_uuid_over_root(tmp_path):
    item = _root_only("root")
    item["properties"]["fields"]["ll_uuid"] = "nested"
    response = write_response(tmp_path / "r.json", item)
    parcel_map.export(response, csv_path=tmp_path / "o.csv")
    assert _rows(tmp_path / "o.csv")[1][CORE_COLUMNS.index("ll_uuid")] == "nested"


def test_root_only_ll_uuid_subject_excluded_from_neighbours(tmp_path):
    subject = _root_only()
    response = write_response(tmp_path / "r.json", subject)
    near = write_response(tmp_path / "n.json", subject)
    summary = parcel_map.render(response, tmp_path / "m.html", neighbours_path=near)
    assert summary["neighbours"] == 0


def test_export_keeps_numeric_properties_ll_uuid_as_given(tmp_path):
    item = good_feature()
    item["properties"]["ll_uuid"] = 12345
    response = write_response(tmp_path / "r.json", item)
    parcel_map.export(response, csv_path=tmp_path / "o.csv", geojson_path=tmp_path / "o.geojson")
    assert _rows(tmp_path / "o.csv")[1][CORE_COLUMNS.index("ll_uuid")] == "12345"
    props = json.loads((tmp_path / "o.geojson").read_text(encoding="utf-8"))["features"][0][
        "properties"
    ]
    assert props["ll_uuid"] == 12345


def test_geojson_honours_all_fields(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature(zoning="R1", alpha=2))
    summary = parcel_map.export(response, geojson_path=tmp_path / "o.geojson", all_fields=True)
    props = json.loads((tmp_path / "o.geojson").read_text(encoding="utf-8"))["features"][0][
        "properties"
    ]
    assert list(props)[: len(CORE_COLUMNS)] == CORE_COLUMNS
    assert list(props)[len(CORE_COLUMNS) :] == ["alpha", "zoning"]
    assert props["zoning"] == "R1" and summary["columns"] == list(props)
    plain = parcel_map.export(response, geojson_path=tmp_path / "p.geojson")
    assert plain["columns"] == CORE_COLUMNS
    plain_props = json.loads((tmp_path / "p.geojson").read_text(encoding="utf-8"))["features"][0][
        "properties"
    ]
    assert "zoning" not in plain_props


def test_render_excludes_fields_only_subject_from_neighbours(tmp_path):
    subject = _fields_only()
    response = write_response(tmp_path / "r.json", subject)
    near = write_response(tmp_path / "n.json", subject)
    summary = parcel_map.render(response, tmp_path / "m.html", neighbours_path=near)
    assert summary["neighbours"] == 0


def test_export_rejects_directory_target_even_with_replace(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature())
    (tmp_path / "d").mkdir()
    with pytest.raises(MapError, match="Output path is a directory"):
        parcel_map.export(
            response, csv_path=tmp_path / "o.csv", geojson_path=tmp_path / "d", replace=True
        )
    assert not (tmp_path / "o.csv").exists()


def test_export_nan_geojson_is_a_map_error(tmp_path):
    item = good_feature()
    item["properties"]["headline"] = float("nan")
    response = write_response(tmp_path / "r.json", item)
    with pytest.raises(MapError, match="NaN or Infinity"):
        parcel_map.export(response, geojson_path=tmp_path / "o.geojson")
    assert not (tmp_path / "o.geojson").exists()


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_export_non_finite_csv_only_is_a_map_error(tmp_path, value):
    item = good_feature()
    item["properties"]["headline"] = value
    response = write_response(tmp_path / "r.json", item)
    csv_out = tmp_path / "o.csv"
    with pytest.raises(MapError, match="not JSON"):
        parcel_map.export(response, csv_path=csv_out)
    assert not csv_out.exists()


def test_export_empty_top_level_ll_uuid_falls_back_to_fields(tmp_path):
    item = good_feature()
    item["properties"]["ll_uuid"] = ""
    item["properties"].setdefault("fields", {})["ll_uuid"] = "abc"
    response = write_response(tmp_path / "r.json", item)
    parcel_map.export(response, csv_path=tmp_path / "o.csv", geojson_path=tmp_path / "o.geojson")
    assert _rows(tmp_path / "o.csv")[1][CORE_COLUMNS.index("ll_uuid")] == "abc"
    assert (
        json.loads((tmp_path / "o.geojson").read_text(encoding="utf-8"))["features"][0][
            "properties"
        ]["ll_uuid"]
        == "abc"
    )


def test_render_refuses_existing_directory(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature())
    target = tmp_path / "out"
    target.mkdir()
    with pytest.raises(MapError, match="Output path is a directory"):
        parcel_map.render(response, target, replace=True)


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privilege on Windows")
def test_same_file_key_symlink_loop(tmp_path):
    (tmp_path / "a").symlink_to(tmp_path / "b")
    (tmp_path / "b").symlink_to(tmp_path / "a")
    with pytest.raises(MapError, match="symlink loop"):
        parcel_map.same_file_key(tmp_path / "a")


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privilege on Windows")
def test_same_file_key_dangling_output_through_loop(tmp_path):
    (tmp_path / "a").symlink_to(tmp_path / "b")
    (tmp_path / "b").symlink_to(tmp_path / "a")
    with pytest.raises(MapError, match="symlink loop"):
        parcel_map.same_file_key(tmp_path / "a" / "out.html")


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privilege on Windows")
def test_same_file_key_detects_loop_when_resolve_is_silent(tmp_path, monkeypatch):
    # Python 3.13+ non-strict resolve no longer raises on a loop.
    (tmp_path / "a").symlink_to(tmp_path / "b")
    (tmp_path / "b").symlink_to(tmp_path / "a")
    monkeypatch.setattr(Path, "resolve", lambda self, strict=False: self)
    with pytest.raises(MapError, match="symlink loop"):
        parcel_map.same_file_key(tmp_path / "a")


def test_missing_output_identity_resolves_aliases_without_creating_files(tmp_path):
    output = tmp_path / "new" / "out.html"
    alias = tmp_path / "other" / ".." / "new" / "OUT.html"
    assert parcel_map.same_file_key(output) == parcel_map.same_file_key(alias)
    assert parcel_map.same_file_key(output) != parcel_map.same_file_key(tmp_path / "out.html")
    assert not output.parent.exists()


def test_same_file_key_other_oserror_is_not_labelled_a_loop(tmp_path, monkeypatch):
    def boom(self, strict=False):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "resolve", boom)
    with pytest.raises(MapError, match="Cannot resolve path: Permission denied") as info:
        parcel_map.same_file_key(tmp_path / "x")
    assert "loop" not in str(info.value)


@pytest.mark.parametrize(
    "exc",
    [
        FileNotFoundError(2, "No such file or directory"),
        NotADirectoryError(20, "Not a directory"),
    ],
)
def test_same_file_key_resolve_missing_or_not_dir_raises_map_error(tmp_path, monkeypatch, exc):
    def boom(self, strict=False):
        raise exc

    monkeypatch.setattr(Path, "resolve", boom)
    with pytest.raises(MapError, match="Cannot resolve path:"):
        parcel_map.same_file_key(tmp_path / "x")


def test_core_value_keeps_empty_ll_uuid_as_given():
    core = parcel_map._core_value
    assert core({"properties": {"ll_uuid": "", "fields": {"ll_uuid": ""}}}, "ll_uuid") == ""
    assert core({"properties": {"ll_uuid": "", "fields": {}}}, "ll_uuid") == ""
    assert core({"properties": {"fields": {}}}, "ll_uuid") is None
    assert core({"properties": {"ll_uuid": "", "fields": {"ll_uuid": "b"}}}, "ll_uuid") == "b"


def test_render_output_under_a_regular_file_reports_missing_directory(tmp_path):
    response = write_response(tmp_path / "response.json", good_feature())
    parent = tmp_path / "file"
    parent.write_text("x", encoding="utf-8")
    with pytest.raises(MapError, match="^Output directory does not exist$"):
        parcel_map.render(response, parent / "out.html")


def test_render_prunes_geometry_once_per_feature(tmp_path, monkeypatch):
    calls = 0
    real_prune = parcel_map._prune_geometry_with_area

    def spy_prune(geometry):
        nonlocal calls
        calls += 1
        return real_prune(geometry)

    monkeypatch.setattr(parcel_map, "_prune_geometry_with_area", spy_prune)
    first = square()
    first["coordinates"].append(_sliver(-75.0295, 39.9005))
    second = square(lon=-75.0, size=0.002)
    response = write_response(tmp_path / "r.json", feature(first), feature(second))
    output = tmp_path / "m.html"
    summary = parcel_map.render(response, output, all_candidates=True)
    assert calls == 2
    assert [item["geometry"] for item in embedded_data(output)] == [square(), second]
    assert summary["warnings"] == ["Candidate 1: Degenerate ring skipped"]


@pytest.mark.parametrize("format_name", ["csv", "geojson"])
def test_export_uses_each_parcels_own_fields_once(tmp_path, monkeypatch, format_name):
    calls = 0
    real_fields = parcel_map._fields

    def spy_fields(feat):
        nonlocal calls
        calls += 1
        return real_fields(feat)

    monkeypatch.setattr(parcel_map, "_fields", spy_fields)
    first = good_feature(parcelnumb="001", owner="First Owner")
    second = good_feature(parcelnumb="002", owner="=Second", ll_last_refresh="2026-11-03")
    second["properties"]["ll_uuid"] = "parcel-2"
    response = write_response(tmp_path / "r.json", first, second)
    target = tmp_path / f"out.{format_name}"
    if format_name == "csv":
        parcel_map.export(response, csv_path=target)
        with target.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        assert rows[0]["ll_last_refresh"] == ""
        assert rows[1]["owner"] == "'=Second"
    else:
        parcel_map.export(response, geojson_path=target)
        rows = [f["properties"] for f in json.loads(target.read_text(encoding="utf-8"))["features"]]
        assert rows[0]["ll_last_refresh"] is None
        assert rows[1]["owner"] == "=Second"
    assert calls == 2
    assert [row["parcelnumb"] for row in rows] == ["001", "002"]
    assert rows[0]["owner"] == "First Owner"
    assert rows[1]["ll_uuid"] == "parcel-2"
    assert rows[1]["ll_last_refresh"] == "2026-11-03"


def _deep_list(depth: int = DEEP_DUMPS_DEPTH) -> list:
    value: list = []
    for _ in range(depth):
        value = [value]
    return value


def test_csv_cell_recursion_error_is_map_error():
    with pytest.raises(MapError, match="^Response or input is nested too deeply$"):
        parcel_map._csv_cell(_deep_list())


def test_export_geojson_recursion_error_is_map_error(tmp_path, monkeypatch):
    deep = _deep_list()
    response = write_response(tmp_path / "r.json", good_feature())
    doc = json.loads(response.read_text(encoding="utf-8"))
    monkeypatch.setattr(parcel_map.json, "loads", lambda _s, **_kwargs: doc)
    doc["parcels"]["features"][0]["properties"]["headline"] = deep
    gj = tmp_path / "o.geojson"
    with pytest.raises(MapError, match="^Response or input is nested too deeply$"):
        parcel_map.export(response, geojson_path=gj)
    assert not gj.exists()


def _write_surrogate_response(path: Path) -> Path:
    path.write_text(
        '{"parcels": {"type": "FeatureCollection", "features": '
        '[{"type": "Feature", "geometry": null, '
        '"properties": {"path": "/us/nj/camden/haddonfield/1", '
        '"headline": "\\ud800", "fields": {"owner": "Owner \\ud800"}}}]}}',
        encoding="utf-8",
    )
    return path


def test_export_csv_lone_surrogate_is_map_error(tmp_path):
    surrogate_path = _write_surrogate_response(tmp_path / "surrogate.json")
    csv_out = tmp_path / "out.csv"
    with pytest.raises(
        MapError, match="^CSV output contains characters that cannot be encoded as UTF-8$"
    ) as exc_info:
        parcel_map.export(surrogate_path, csv_path=csv_out)
    assert exc_info.value.__context__ is None
    assert exc_info.value.__cause__ is None
    assert not csv_out.exists()


def test_export_geojson_lone_surrogate_is_map_error(tmp_path):
    surrogate_path = _write_surrogate_response(tmp_path / "surrogate.json")
    gj_out = tmp_path / "out.geojson"
    with pytest.raises(
        MapError, match="^GeoJSON output contains characters that cannot be encoded as UTF-8$"
    ) as exc_info:
        parcel_map.export(surrogate_path, geojson_path=gj_out)
    assert exc_info.value.__context__ is None
    assert exc_info.value.__cause__ is None
    assert not gj_out.exists()


def test_export_combined_lone_surrogate_writes_neither_file(tmp_path):
    surrogate_path = _write_surrogate_response(tmp_path / "surrogate.json")
    csv_out = tmp_path / "out.csv"
    gj_out = tmp_path / "out.geojson"
    with pytest.raises(MapError) as exc_info:
        parcel_map.export(surrogate_path, csv_path=csv_out, geojson_path=gj_out)
    assert exc_info.value.__context__ is None
    assert not csv_out.exists()
    assert not gj_out.exists()


def test_export_main_lone_surrogate_writes_clean_stderr(tmp_path, capsys):
    surrogate_path = _write_surrogate_response(tmp_path / "surrogate.json")
    csv_out = tmp_path / "out.csv"
    assert parcel_map.main(["export", str(surrogate_path), "--csv", str(csv_out)]) == 1
    captured = capsys.readouterr()
    assert captured.err == "error: CSV output contains characters that cannot be encoded as UTF-8\n"
    assert captured.out == ""
    assert not csv_out.exists()


def test_write_atomic_lone_surrogate_is_map_error(tmp_path):
    out = tmp_path / "map.html"
    with pytest.raises(
        MapError, match="^Map output contains characters that cannot be encoded as UTF-8$"
    ) as exc_info:
        parcel_map._write_atomic(out, "bad\ud800", replace=False)
    assert exc_info.value.__context__ is None
    assert exc_info.value.__cause__ is None
    assert not out.exists()


def test_main_catches_recursion_error_and_writes_utf8_non_nan_summary(
    tmp_path, monkeypatch, capsys
):
    response = write_response(tmp_path / "r.json", good_feature())
    out = tmp_path / "café.html"
    assert parcel_map.main(["render", str(response), str(out)]) == 0
    stdout = capsys.readouterr().out
    assert "café.html" in stdout

    def boom(*_args, **_kwargs):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(parcel_map, "render", boom)
    assert parcel_map.main(["render", str(response), str(tmp_path / "x.html")]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("error: ") and captured.err.count("\n") == 1

    monkeypatch.setattr(parcel_map, "render", lambda *_a, **_kw: {"bad": float("nan")})
    assert parcel_map.main(["render", str(response), str(tmp_path / "y.html")]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("error: ") and captured.err.count("\n") == 1


def test_main_rejects_empty_neighbours_path(tmp_path, capsys):
    response = write_response(tmp_path / "r.json", good_feature())
    out = tmp_path / "out.html"
    assert parcel_map.main(["render", str(response), str(out), "--neighbours", ""]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "error: Neighbours path cannot be empty\n"
    assert not out.exists()


@pytest.mark.parametrize(
    ("subcommand", "expected_err"),
    [
        ("render_empty_response", "error: Response path cannot be empty\n"),
        ("render_empty_output", "error: Output path cannot be empty\n"),
        ("export_empty_response", "error: Response path cannot be empty\n"),
        ("export_empty_csv", "error: CSV path cannot be empty\n"),
        ("export_empty_geojson", "error: GeoJSON path cannot be empty\n"),
    ],
)
def test_main_rejects_empty_cli_paths(tmp_path, capsys, subcommand, expected_err):
    response = write_response(tmp_path / "r.json", good_feature())
    out = tmp_path / "out.html"
    csv_out = tmp_path / "out.csv"
    gj_out = tmp_path / "out.geojson"
    argv_map = {
        "render_empty_response": ["render", "", str(out)],
        "render_empty_output": ["render", str(response), ""],
        "export_empty_response": ["export", "", "--csv", str(csv_out)],
        "export_empty_csv": ["export", str(response), "--csv", ""],
        "export_empty_geojson": ["export", str(response), "--geojson", ""],
    }
    assert parcel_map.main(argv_map[subcommand]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == expected_err
    assert not out.exists() and not csv_out.exists() and not gj_out.exists()


@pytest.mark.parametrize("field_location", ["headline", "owner"])
def test_render_rejects_nan_in_text_fields(tmp_path, field_location):
    item = good_feature()
    if field_location == "headline":
        item["properties"]["headline"] = float("nan")
    else:
        item["properties"]["fields"]["owner"] = float("nan")
    response = write_response(tmp_path / "r.json", item)
    out = tmp_path / "m.html"
    with pytest.raises(MapError, match="NaN or Infinity"):
        parcel_map.render(response, out)
    assert not out.exists()


def test_render_skips_neighbours_with_nan_instead_of_rendering_nan(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature())
    near = write_response(tmp_path / "n.json", _other(square(lon=-75.0289), owner=float("nan")))
    out = tmp_path / "m.html"
    summary = parcel_map.render(response, out, neighbours_path=near)
    assert summary["neighbours"] == 0
    assert any("NaN or Infinity" in warning for warning in summary["warnings"])


def test_json_for_script_rejects_nan_and_deep_nesting():
    with pytest.raises(MapError, match="NaN or Infinity"):
        parcel_map._json_for_script({"bad": float("nan")})
    with pytest.raises(MapError, match="^Response or input is nested too deeply$"):
        parcel_map._json_for_script(_deep_list())


def test_write_atomic_fallback_cleans_up_partial_target_and_temp_before_open(tmp_path, monkeypatch):
    import builtins
    import errno

    def exdev_link(_src, _dst):
        raise OSError(errno.EXDEV, "cross-device link")

    monkeypatch.setattr(parcel_map.os, "link", exdev_link)
    real_open = builtins.open

    # 1. Temp file must be unlinked before open(path, "xb"), and write failure must unlink target.
    target = tmp_path / "out.html"
    temp_files_at_open: list[str] = []

    class FailingHandle:
        def __init__(self, inner):
            self._inner = inner

        def fileno(self):
            return self._inner.fileno()

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            self._inner.close()
            return False

        def write(self, _data):
            self._inner.write(b"truncated")
            raise OSError(errno.ENOSPC, "no space left on device")

    def open_failing(file, mode="r", *args, **kwargs):
        if Path(file) == target and mode == "xb":
            temp_files_at_open.extend(
                p.name for p in tmp_path.iterdir() if p.name.startswith(".map-")
            )
            return FailingHandle(real_open(file, mode, *args, **kwargs))
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(parcel_map, "open", open_failing, raising=False)
    with pytest.raises(OSError, match="no space"):
        parcel_map.write_atomic_bytes(target, b"hello", replace=False)
    assert temp_files_at_open == []
    assert not target.exists()
    assert list(tmp_path.iterdir()) == []

    # 2. FileExistsError during open(path, "xb") must raise MapError(EXISTS) and keep target.
    target.write_bytes(b"keep-existing")
    monkeypatch.setattr(parcel_map, "open", real_open, raising=False)
    monkeypatch.setattr(parcel_map.os.path, "lexists", lambda _p: False)
    with pytest.raises(MapError, match="exists"):
        parcel_map.write_atomic_bytes(target, b"overwrite", replace=False)
    assert target.read_bytes() == b"keep-existing"


def test_render_computes_ring_areas_once_and_matches_geometry_area_sqft(tmp_path, monkeypatch):
    outer = square()
    hole = square(lon=-75.03 + 0.00025, lat=39.9 + 0.00025, size=0.0005)["coordinates"][0]
    with_hole = {"type": "Polygon", "coordinates": [outer["coordinates"][0], hole]}
    expected = expected_sqft() - expected_sqft(lat=39.90025, size=0.0005)
    response = write_response(tmp_path / "r.json", feature(with_hole, ll_gissqft=expected))

    ring_calls = 0
    real_ring_area = parcel_map._ring_area_m2

    def spy_ring_area(ring):
        nonlocal ring_calls
        ring_calls += 1
        return real_ring_area(ring)

    monkeypatch.setattr(parcel_map, "_ring_area_m2", spy_ring_area)
    summary = parcel_map.render(response, tmp_path / "m.html")
    assert ring_calls == 2
    assert summary["area_checks"][0]["computed_sqft"] == pytest.approx(expected)
    assert summary["area_checks"][0]["status"] == "ok"


def test_check_output_path_validates_target(tmp_path):
    with pytest.raises(MapError, match="Output path cannot be empty"):
        parcel_map.check_output_path("")

    with pytest.raises(MapError, match="Output directory does not exist"):
        parcel_map.check_output_path(tmp_path / "missing" / "out.html")

    dir_target = tmp_path / "dir"
    dir_target.mkdir()
    with pytest.raises(MapError, match="Output path is a directory"):
        parcel_map.check_output_path(dir_target)

    existing = tmp_path / "existing.html"
    existing.write_text("keep", encoding="utf-8")
    with pytest.raises(MapError, match="exists; pass --replace"):
        parcel_map.check_output_path(existing)
    assert parcel_map.check_output_path(existing, replace=True) == existing
    assert parcel_map.check_output_path(existing, check_exists=False) == existing

    fresh = tmp_path / "fresh.html"
    assert parcel_map.check_output_path(fresh) == fresh


def test_check_output_path_rejects_nul_and_surrogates(tmp_path, monkeypatch):
    with pytest.raises(MapError, match="^Invalid output path$"):
        parcel_map.check_output_path(tmp_path / "tile\x00.mvt")
    with pytest.raises(MapError, match="^Invalid output path$"):
        parcel_map.check_output_path(tmp_path / "tile\ud800.mvt")

    def bad_fsencode(_path):
        raise UnicodeEncodeError("ascii", "x", 0, 1, "cannot encode")

    monkeypatch.setattr(parcel_map.os, "fsencode", bad_fsencode)
    with pytest.raises(MapError, match="^Invalid output path$"):
        parcel_map.check_output_path(tmp_path / "ok.mvt")


def test_render_export_and_same_file_key_reject_nul_and_surrogates(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature())
    with pytest.raises(MapError, match="^Invalid output path$"):
        parcel_map.render(response, tmp_path / "out\x00.html")
    with pytest.raises(MapError, match="^Invalid output path$"):
        parcel_map.render(response, tmp_path / "out\ud800.html")
    with pytest.raises(MapError, match="^Invalid output path$"):
        parcel_map.export(response, csv_path=tmp_path / "out\x00.csv")
    with pytest.raises(MapError, match="^Invalid path$"):
        parcel_map.same_file_key("bad\x00path")
    with pytest.raises(MapError, match="^Invalid path$"):
        parcel_map.same_file_key(tmp_path / "bad\ud800.json")
    with pytest.raises(MapError, match="^Invalid path$"):
        parcel_map.render(tmp_path / "r\x00.json", tmp_path / "out.html")
    with pytest.raises(MapError, match="^Invalid path$"):
        parcel_map.render(response, tmp_path / "out.html", neighbours_path=tmp_path / "n\x00.json")
    with pytest.raises(MapError, match="^Invalid path$"):
        parcel_map.export(tmp_path / "r\x00.json", csv_path=tmp_path / "out.csv")


def test_csv_cell_long_number_prefix_with_trailing_char_is_linear():
    assert r"\d+\.?\d*" not in parcel_map._PLAIN_NUMBER.pattern
    text = "-" + "1" * 20_000 + "x"
    assert parcel_map._csv_cell(text) == "'" + text


def test_write_atomic_fallback_suppresses_secondary_unlink_oserror(tmp_path, monkeypatch):
    import builtins
    import errno

    def exdev_link(_src, _dst):
        raise OSError(errno.EXDEV, "cross-device link")

    monkeypatch.setattr(parcel_map.os, "link", exdev_link)
    real_open = builtins.open
    target = tmp_path / "out.html"

    class FailingHandle:
        def __init__(self, inner):
            self._inner = inner

        def fileno(self):
            return self._inner.fileno()

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            self._inner.close()
            return False

        def write(self, _data):
            raise OSError(errno.ENOSPC, "no space left on device")

    def open_failing(file, mode="r", *args, **kwargs):
        if Path(file) == target and mode == "xb":
            return FailingHandle(real_open(file, mode, *args, **kwargs))
        return real_open(file, mode, *args, **kwargs)

    real_unlink = Path.unlink

    def unlink_failing_on_target(self, *args, **kwargs):
        if self == target:
            raise OSError(errno.EIO, "unlink failed")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(parcel_map, "open", open_failing, raising=False)
    monkeypatch.setattr(Path, "unlink", unlink_failing_on_target)
    with pytest.raises(OSError, match="no space left on device"):
        parcel_map.write_atomic_bytes(target, b"hello", replace=False)


def test_degenerate_outer_ring_with_real_hole_raises_nonpositive_net_area(tmp_path):
    zero_outer = [[-75.03, 39.9], [-75.03, 39.9], [-75.03, 39.9], [-75.03, 39.9]]
    tiny_hole = _sliver(-75.03, 39.9)
    real_hole = square(lon=-75.03, lat=39.9, size=0.0005)["coordinates"][0]
    multi = {
        "type": "MultiPolygon",
        "coordinates": [square()["coordinates"], [zero_outer, tiny_hole, real_hole]],
    }
    with pytest.raises(MapError, match="Polygon has nonpositive net area"):
        parcel_map.validate_geometry(multi)
    with pytest.raises(MapError, match="Polygon has nonpositive net area"):
        parcel_map.prune_geometry(multi)
    with pytest.raises(MapError, match="Polygon has nonpositive net area"):
        parcel_map.geometry_area_sqft(multi)

    item = feature(multi, ll_gissqft=expected_sqft())
    assert parcel_map.area_check(item)["status"] == "unavailable"
    response = write_response(tmp_path / "r.json", item)
    with pytest.raises(MapError, match="Polygon has nonpositive net area"):
        parcel_map.export(response, csv_path=tmp_path / "o.csv")
    with pytest.raises(MapError, match="Polygon has nonpositive net area"):
        parcel_map.render(response, tmp_path / "m.html")
    assert not (tmp_path / "o.csv").exists() and not (tmp_path / "m.html").exists()


@pytest.mark.parametrize(
    "degenerate_member",
    [
        [[[-75.03, 39.9], [-75.03, 39.9], [-75.03, 39.9], [-75.03, 39.9]]],
        [
            square(lon=-75.03, lat=39.9, size=1e-7)["coordinates"][0],
            square(lon=-75.03, lat=39.9, size=2e-7)["coordinates"][0],
        ],
    ],
    ids=["zero-area-member", "tiny-outer-with-tiny-hole"],
)
def test_geometry_area_sqft_matches_area_check_for_pruned_multipolygon(degenerate_member):
    multi = {
        "type": "MultiPolygon",
        "coordinates": [square()["coordinates"], degenerate_member],
    }
    item = feature(multi, ll_gissqft=expected_sqft())
    check = parcel_map.area_check(item)
    assert check["status"] == "ok"
    assert parcel_map.geometry_area_sqft(multi) == check["computed_sqft"]


def _write_json(path: Path, payload: object) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _merge_page(features: list[object], **extra: object) -> dict[str, object]:
    return {"parcels": {"type": "FeatureCollection", "features": features}, **extra}


def test_merge_responses_deduplicates_parcels_and_merges_siblings_and_metadata(tmp_path):
    huge_digit_id = "9" * 5000
    p1 = _write_json(
        tmp_path / "p1.json",
        _merge_page(
            [
                {"type": "Feature", "id": 42, "properties": {"headline": "first-42"}},
                {"type": "Feature", "id": 1, "properties": {"headline": "int-1"}},
                {"type": "Feature", "id": True, "properties": {"headline": "bool-true"}},
                {"type": "Feature", "id": None, "properties": {"headline": "null-id-1"}},
                {"type": "Feature", "properties": {"headline": "missing-id-1"}},
                {"type": "Feature", "id": huge_digit_id, "properties": {"headline": "huge-1"}},
                {"type": "Feature", "id": {"b": 2, "a": 1}, "properties": {"headline": "obj-1"}},
            ],
            buildings={
                "type": "FeatureCollection",
                "features": [
                    {"type": "Feature", "id": "b1", "properties": {"h": 10}},
                    {"type": "Feature", "properties": {"ll_uuid": "u-b1", "h": 1}},
                    {"type": "Feature", "properties": {"tag": "anon-1"}},
                ],
            },
            zoning=None,
            extras=[1, {"k": "v"}],
            area=None,
            flag=False,
            explicit_null=None,
            shape_list=[10],
            scalar_to_list="keep-scalar",
            scalar_to_coll="keep-scalar-coll",
        ),
    )
    p2 = _write_json(
        tmp_path / "p2.json",
        _merge_page(
            [
                {"type": "Feature", "id": "42", "properties": {"headline": "second-42"}},
                {"type": "Feature", "id": "0042", "properties": {"headline": "third-42"}},
                {"type": "Feature", "id": False, "properties": {"headline": "bool-false"}},
                {"type": "Feature", "id": 0, "properties": {"headline": "int-0"}},
                {"type": "Feature", "id": None, "properties": {"headline": "null-id-2"}},
                {"type": "Feature", "properties": {"headline": "missing-id-2"}},
                {"type": "Feature", "id": huge_digit_id, "properties": {"headline": "huge-dup"}},
                {"type": "Feature", "id": {"a": 1, "b": 2}, "properties": {"headline": "obj-dup"}},
            ],
            buildings={
                "type": "FeatureCollection",
                "features": [
                    {"type": "Feature", "id": "b1", "properties": {"h": 999}},
                    {"type": "Feature", "id": "b2", "properties": {"h": 20}},
                    {"type": "Feature", "properties": {"ll_uuid": "u-b1", "h": 1}},
                    {"type": "Feature", "properties": {"ll_uuid": "u-b1", "h": 999}},
                    {"type": "Feature", "properties": {"tag": "anon-1"}},
                    {"type": "Feature", "properties": {"tag": "anon-2"}},
                ],
            },
            zoning={
                "type": "FeatureCollection",
                "features": [{"type": "Feature", "id": "z1", "properties": {"code": "R1"}}],
            },
            extras=[{"k": "v"}, 1, {"k": "w"}],
            later_list=["a", "a"],
            area={"acres": 1.5},
            flag=True,
            explicit_null=None,
            shape_list={"changed": True},
            scalar_to_list=[1],
            scalar_to_coll={"type": "FeatureCollection", "features": [{"id": "x"}]},
        ),
    )
    p3 = _write_json(
        tmp_path / "p3.json",
        _merge_page(
            [],
            zoning={
                "type": "FeatureCollection",
                "features": [
                    {"type": "Feature", "id": "z1", "properties": {"code": "R1-dup"}},
                    {"type": "Feature", "id": "z2", "properties": {"code": "C1"}},
                ],
            },
            shape_list=[20],
            later_list=["b"],
        ),
    )

    out = tmp_path / "merged.json"
    summary = parcel_map.merge_responses([p1, p2, p3], out)
    assert summary == {
        "output": str(out),
        "inputs": 3,
        "features": 11,
        "duplicates_dropped": 4,
    }
    raw_text = out.read_text(encoding="utf-8")
    assert raw_text.endswith("\n")
    merged = json.loads(raw_text)

    parcels = merged["parcels"]["features"]
    assert [(f.get("id"), f["properties"]["headline"]) for f in parcels] == [
        (42, "first-42"),
        (1, "int-1"),
        (True, "bool-true"),
        (None, "null-id-1"),
        (None, "missing-id-1"),
        (huge_digit_id, "huge-1"),
        ({"b": 2, "a": 1}, "obj-1"),
        (False, "bool-false"),
        (0, "int-0"),
        (None, "null-id-2"),
        (None, "missing-id-2"),
    ]
    assert merged["buildings"]["features"] == [
        {"type": "Feature", "id": "b1", "properties": {"h": 10}},
        {"type": "Feature", "properties": {"ll_uuid": "u-b1", "h": 1}},
        {"type": "Feature", "properties": {"tag": "anon-1"}},
        {"type": "Feature", "id": "b2", "properties": {"h": 20}},
        {"type": "Feature", "properties": {"ll_uuid": "u-b1", "h": 999}},
        {"type": "Feature", "properties": {"tag": "anon-2"}},
    ]
    assert [f["id"] for f in merged["zoning"]["features"]] == ["z1", "z2"]
    assert merged["extras"] == [1, {"k": "v"}, 1, {"k": "w"}]
    assert merged["later_list"] == ["a", "a", "b"]
    assert merged["area"] == {"acres": 1.5}
    assert merged["flag"] is False
    assert "explicit_null" in merged and merged["explicit_null"] is None
    assert merged["shape_list"] == [10]
    assert merged["scalar_to_list"] == "keep-scalar"
    assert merged["scalar_to_coll"] == "keep-scalar-coll"


def test_merge_responses_keeps_string_id_when_seen_first(tmp_path):
    p1 = _write_json(
        tmp_path / "p1.json",
        _merge_page([{"type": "Feature", "id": "42", "properties": {"headline": "str-42"}}]),
    )
    p2 = _write_json(
        tmp_path / "p2.json",
        _merge_page([{"type": "Feature", "id": 42, "properties": {"headline": "int-42"}}]),
    )
    out = tmp_path / "merged.json"
    summary = parcel_map.merge_responses([p1, p2], out)
    assert summary["features"] == 1 and summary["duplicates_dropped"] == 1
    (feat,) = json.loads(out.read_text(encoding="utf-8"))["parcels"]["features"]
    assert feat["id"] == "42" and feat["properties"]["headline"] == "str-42"


def test_merge_responses_path_guards_and_errors(tmp_path, monkeypatch):
    valid = _write_json(tmp_path / "p1.json", _merge_page([good_feature()]))
    out = tmp_path / "out.json"

    with pytest.raises(MapError, match="At least one response file"):
        parcel_map.merge_responses([], out)
    with pytest.raises(MapError, match="At least one response file"):
        parcel_map.merge_responses("not-a-list", out)
    with pytest.raises(MapError, match="Input path cannot be empty"):
        parcel_map.merge_responses([""], out)

    # Refuses overwriting any input file (including with replace=True and case variants)
    for replace in (False, True):
        with pytest.raises(MapError, match="Output must not be an input file"):
            parcel_map.merge_responses([valid], valid, replace=replace)
        with pytest.raises(MapError, match="Output must not be an input file"):
            parcel_map.merge_responses([valid], tmp_path / "P1.JSON", replace=replace)

    # Refuses overwriting existing output without --replace
    out.write_text("keep", encoding="utf-8")
    with pytest.raises(MapError, match="--replace"):
        parcel_map.merge_responses([valid], out)
    assert out.read_text(encoding="utf-8") == "keep"
    parcel_map.merge_responses([valid], out, replace=True)
    assert len(json.loads(out.read_text(encoding="utf-8"))["parcels"]["features"]) == 1

    # Malformed pages leave no output file
    bad_out = tmp_path / "bad_out.json"
    for idx, bad_doc in enumerate(
        [
            [],
            {},
            {"parcels": "bad"},
            {"parcels": {"type": "Point", "features": []}},
            {"parcels": {"type": "FeatureCollection", "features": "bad"}},
            {"parcels": {"type": "FeatureCollection", "features": [1]}},
        ]
    ):
        bad_path = _write_json(tmp_path / f"bad{idx}.json", bad_doc)
        with pytest.raises(MapError, match="parcels FeatureCollection"):
            parcel_map.merge_responses([bad_path], bad_out)
        assert not bad_out.exists()

    # Non-finite JSON is rejected
    nan_path = tmp_path / "nan.json"
    nan_path.write_text(
        '{"parcels": {"type": "FeatureCollection", "features": [{"id": NaN}]}}', encoding="utf-8"
    )
    with pytest.raises(MapError, match="NaN or Infinity"):
        parcel_map.merge_responses([nan_path], bad_out)
    assert not bad_out.exists()

    # Lone surrogate in JSON string is rejected before writing
    surrogate_path = tmp_path / "surrogate.json"
    surrogate_path.write_text(
        '{"parcels": {"type": "FeatureCollection", "features": '
        '[{"type": "Feature", "id": 1, "properties": {"headline": "\\ud800"}}]}}',
        encoding="utf-8",
    )
    with pytest.raises(MapError, match="UTF-8"):
        parcel_map.merge_responses([surrogate_path], bad_out)
    assert not bad_out.exists()

    # Excessive nesting depth is rejected before writing
    deep: list = []
    for _ in range(1_050):
        deep = [deep]
    deep_doc = _merge_page([{"type": "Feature", "id": 1, "properties": {"deep": deep}}])
    monkeypatch.setattr(parcel_map, "_load_json", lambda _p, _msg: deep_doc)
    with pytest.raises(MapError, match="^Response or input is nested too deeply$"):
        parcel_map.merge_responses([valid], bad_out)
    assert not bad_out.exists()

    # Direct NaN guard in _encode_merged_json
    with pytest.raises(MapError, match="NaN or Infinity"):
        parcel_map._encode_merged_json({"bad": float("nan")})

    # Direct RecursionError guards in merge helpers
    deep_dumps = _deep_list()
    with pytest.raises(MapError, match="^Response or input is nested too deeply$"):
        parcel_map._parcel_identity({"id": deep_dumps})
    with pytest.raises(MapError, match="^Response or input is nested too deeply$"):
        parcel_map._sibling_identity({"id": deep_dumps})
    with pytest.raises(MapError, match="^Response or input is nested too deeply$"):
        parcel_map._sibling_identity({"deep": deep_dumps})
    with monkeypatch.context() as scoped:
        # Indented json.dumps allocates O(depth^2) spaces before hitting Python 3.14's C limit.
        def _boom_dumps(*_args, **_kwargs):
            raise RecursionError("maximum recursion depth exceeded")

        scoped.setattr(parcel_map.json, "dumps", _boom_dumps)
        with pytest.raises(MapError, match="^Response or input is nested too deeply$"):
            parcel_map._encode_merged_json({"deep": []})


def test_merge_responses_real_deep_json_file_raises_map_error(tmp_path):
    # Real JSON files at or above _MAX_JSON_DEPTH (1000) and DEEP_LOADS_DEPTH are rejected
    # across all supported Python versions without monkeypatching.
    for depth in (parcel_map._MAX_JSON_DEPTH, DEEP_LOADS_DEPTH):
        nested = "[" * depth + "]" * depth
        deep_file = tmp_path / f"deep_{depth}.json"
        deep_file.write_text(
            '{"parcels": {"type": "FeatureCollection", "features": '
            f'[{{"type": "Feature", "id": 1, "properties": {{"deep": {nested}}}}}]}}}}',
            encoding="utf-8",
        )
        out = tmp_path / f"out_{depth}.json"
        with pytest.raises(MapError, match="^Response or input is nested too deeply$"):
            parcel_map.merge_responses([deep_file], out)
        assert not out.exists()

    # Depth 993 (< _MAX_JSON_DEPTH) hits RecursionError during indented dumps on Python 3.11-3.12
    # and succeeds on Python 3.13+; either way, it must never leak a raw RecursionError.
    boundary_nested = "[" * 993 + "]" * 993
    boundary_file = tmp_path / "deep_993.json"
    boundary_file.write_text(
        '{"parcels": {"type": "FeatureCollection", "features": '
        f'[{{"type": "Feature", "id": 1, "properties": {{"deep": {boundary_nested}}}}}]}}}}',
        encoding="utf-8",
    )
    boundary_out = tmp_path / "out_993.json"
    try:
        summary = parcel_map.merge_responses([boundary_file], boundary_out)
    except MapError as exc:
        assert str(exc) == "Response or input is nested too deeply"
        assert not boundary_out.exists()
    else:
        assert summary["features"] == 1
        assert boundary_out.exists()


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privilege on Windows")
def test_merge_responses_symlink_safety(tmp_path):
    p1 = _write_json(tmp_path / "p1.json", _merge_page([good_feature()]))
    victim = tmp_path / "victim.json"
    victim.write_text("keep", encoding="utf-8")
    link = tmp_path / "link.json"
    link.symlink_to(victim)

    with pytest.raises(MapError, match="--replace"):
        parcel_map.merge_responses([p1], link)
    assert link.is_symlink() and victim.read_text(encoding="utf-8") == "keep"

    parcel_map.merge_responses([p1], link, replace=True)
    assert not link.is_symlink() and victim.read_text(encoding="utf-8") == "keep"

    link_to_input = tmp_path / "to_input.json"
    link_to_input.symlink_to(p1)
    with pytest.raises(MapError, match="Output must not be an input file"):
        parcel_map.merge_responses([p1], link_to_input, replace=True)


def test_merge_cli_subcommand_and_isolated_script(tmp_path, capsys):
    f1 = good_feature(owner="First Owner")
    f1["id"] = 10
    f2 = good_feature(owner="Second Owner")
    f2["id"] = 20
    p1 = _write_json(tmp_path / "p1.json", _merge_page([f1]))
    p2 = _write_json(tmp_path / "p2.json", _merge_page([f1, f2]))
    out = tmp_path / "combined.json"

    assert parcel_map.main(["merge", str(p1), str(p2), "--output", str(out)]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == {
        "output": str(out),
        "inputs": 2,
        "features": 2,
        "duplicates_dropped": 1,
    }
    # Merged file feeds directly into render and export
    assert parcel_map.export(out, csv_path=tmp_path / "out.csv")["features"] == 2
    assert parcel_map.render(out, tmp_path / "map.html", all_candidates=True)["features"] == 2

    # Refuses empty paths cleanly
    assert parcel_map.main(["merge", "", "--output", str(tmp_path / "x.json")]) == 1
    assert capsys.readouterr().err == "error: Input path cannot be empty\n"
    assert parcel_map.main(["merge", str(p1), "--output", ""]) == 1
    assert capsys.readouterr().err == "error: Output path cannot be empty\n"

    # Standalone stdlib-only invocation under python -I
    isolated_out = tmp_path / "isolated.json"
    proc = subprocess.run(
        [
            sys.executable,
            "-I",
            parcel_map.__file__,
            "merge",
            str(p1),
            str(p2),
            "--output",
            str(isolated_out),
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["features"] == 2
    assert json.loads(isolated_out.read_text(encoding="utf-8")) == json.loads(
        out.read_text(encoding="utf-8")
    )


def test_merge_responses_matches_paged_search_parity(tmp_path):
    from http_fixtures import response_transport

    from regrid import RegridClient, paged_search

    pages = [
        _merge_page(
            [
                {"type": "Feature", "id": "1", "properties": {"headline": "one"}},
                {"type": "Feature", "id": 2, "properties": {"headline": "two"}},
            ],
            buildings={
                "type": "FeatureCollection",
                "features": [
                    {"type": "Feature", "id": "b1", "properties": {}},
                    {"type": "Feature", "properties": {"ll_uuid": "parcel-uuid-1", "height": 12}},
                ],
            },
            zoning=None,
            extras=[1, {"a": 1}],
            area=None,
            flag=False,
            explicit_null=None,
            changed=[10],
            scalar_to_list="scalar",
            scalar_to_coll="scalar",
        ),
        _merge_page(
            [
                {"type": "Feature", "id": 3, "properties": {"headline": "three"}},
                {"type": "Feature", "id": 4, "properties": {"headline": "four"}},
            ],
            buildings={
                "type": "FeatureCollection",
                "features": [
                    {"type": "Feature", "id": "b1", "properties": {}},
                    {"type": "Feature", "id": "b2", "properties": {}},
                    {"type": "Feature", "properties": {"ll_uuid": "parcel-uuid-1", "height": 12}},
                    {"type": "Feature", "properties": {"ll_uuid": "parcel-uuid-1", "height": 24}},
                ],
            },
            zoning={
                "type": "FeatureCollection",
                "features": [{"type": "Feature", "id": "z1", "properties": {}}],
            },
            extras=[{"a": 1}, 2],
            later_list=["x", "x"],
            area={"acres": 2.5},
            flag=True,
            changed={"now": "dict"},
            scalar_to_list=[1],
            scalar_to_coll={"type": "FeatureCollection", "features": [{"id": "c1"}]},
        ),
        _merge_page(
            [{"type": "Feature", "id": 5, "properties": {"headline": "five"}}],
            zoning={
                "type": "FeatureCollection",
                "features": [
                    {"type": "Feature", "id": "z1", "properties": {}},
                    {"type": "Feature", "id": "z2", "properties": {}},
                ],
            },
            changed=[20],
            later_list=["y"],
        ),
    ]

    with RegridClient("test-token", transport=response_transport(pages)) as client:
        paged = paged_search(
            client,
            "point",
            max_records=6,
            limit=2,
            args={"lat": 30.0, "lon": -90.0},
        )

    page_paths = [_write_json(tmp_path / f"page_{i}.json", page) for i, page in enumerate(pages)]
    out = tmp_path / "merged.json"
    summary = parcel_map.merge_responses(page_paths, out)
    assert summary["features"] == 5 and summary["duplicates_dropped"] == 0
    merged = json.loads(out.read_text(encoding="utf-8"))
    expected = {key: value for key, value in paged.items() if key not in {"pages", "complete"}}
    assert merged == expected

    # Parity on numeric cursor overlap (2 vs "002") across pages for parcels vs siblings
    overlap_pages = [
        _merge_page(
            [
                {"type": "Feature", "id": 1, "properties": {}},
                {"type": "Feature", "id": 2, "properties": {}},
            ],
            linked={
                "type": "FeatureCollection",
                "features": [{"type": "Feature", "id": 2, "properties": {}}],
            },
        ),
        _merge_page(
            [
                {"type": "Feature", "id": "002", "properties": {}},
                {"type": "Feature", "id": 3, "properties": {}},
            ],
            linked={
                "type": "FeatureCollection",
                "features": [{"type": "Feature", "id": "002", "properties": {}}],
            },
        ),
    ]
    with RegridClient("test-token", transport=response_transport(overlap_pages)) as client:
        paged_overlap = paged_search(
            client,
            "point",
            max_records=4,
            limit=2,
            args={"lat": 30.0, "lon": -90.0},
        )
    overlap_paths = [
        _write_json(tmp_path / f"overlap_{i}.json", page) for i, page in enumerate(overlap_pages)
    ]
    overlap_out = tmp_path / "overlap_merged.json"
    overlap_summary = parcel_map.merge_responses(overlap_paths, overlap_out)
    assert overlap_summary["features"] == 3 and overlap_summary["duplicates_dropped"] == 1
    overlap_merged = json.loads(overlap_out.read_text(encoding="utf-8"))
    overlap_expected = {
        key: value for key, value in paged_overlap.items() if key not in {"pages", "complete"}
    }
    assert overlap_merged == overlap_expected


def test_antimeridian_all_candidates_shifts_both_sides_coherently(tmp_path):
    west_geom = square(lon=179.8, lat=52.0, size=0.1)
    east_geom = square(lon=-179.9, lat=52.0, size=0.1)
    west = feature(west_geom, ll_uuid="00000000-0000-4000-8000-000000000011")
    east = feature(east_geom, ll_uuid="00000000-0000-4000-8000-000000000012")
    source = write_response(tmp_path / "r.json", west, east)
    output = tmp_path / "m.html"

    parcel_map.render(source, output, all_candidates=True)
    embedded = embedded_data(output)
    west_lons = [p[0] for p in embedded[0]["geometry"]["coordinates"][0]]
    east_lons = [p[0] for p in embedded[1]["geometry"]["coordinates"][0]]
    assert min(west_lons) == pytest.approx(179.8) and max(west_lons) == pytest.approx(179.9)
    assert min(east_lons) == pytest.approx(180.1) and max(east_lons) == pytest.approx(180.2)

    geojson_out = tmp_path / "out.geojson"
    parcel_map.export(source, geojson_path=geojson_out)
    exported = json.loads(geojson_out.read_text(encoding="utf-8"))["features"]
    assert exported[0]["geometry"] == west_geom
    assert exported[1]["geometry"] == east_geom


def test_antimeridian_subject_and_neighbour_shift_coherently(tmp_path):
    crossing = _ring([[179.95, 52.0], [-179.95, 52.0], [-179.95, 52.1], [179.95, 52.1]])
    east_neighbour_geom = square(lon=-179.9, lat=52.0, size=0.1)
    subject = feature(crossing)
    subject["properties"]["ll_uuid"] = "00000000-0000-4000-8000-000000000021"
    neighbour = feature(east_neighbour_geom)
    neighbour["properties"]["ll_uuid"] = "00000000-0000-4000-8000-000000000022"
    subject_path = write_response(tmp_path / "s.json", subject)
    neighbours_path = write_response(tmp_path / "n.json", neighbour)
    output = tmp_path / "m.html"

    summary = parcel_map.render(subject_path, output, neighbours_path=neighbours_path)
    assert summary["neighbours"] == 1
    subject_lons = [p[0] for p in embedded_data(output)[0]["geometry"]["coordinates"][0]]
    neighbour_lons = [
        p[0] for p in embedded_data(output, "neighbour-data")[0]["geometry"]["coordinates"][0]
    ]
    assert min(subject_lons) == pytest.approx(179.95) and max(subject_lons) == pytest.approx(180.05)
    assert min(neighbour_lons) == pytest.approx(180.1) and max(neighbour_lons) == pytest.approx(
        180.2
    )


def test_antimeridian_shifts_fallback_point_and_preserves_caller_neighbours():
    west_poly = feature(square(lon=179.8, lat=52.0, size=0.1))
    east_point = feature(None, lat="52.05", lon="-179.85")
    west_point = feature(None, lat="52.05", lon="179.85")
    east_neighbour = {
        "title": "East neighbour",
        "facts": [["Address", "East neighbour"]],
        "geometry": square(lon=-179.9, lat=52.0, size=0.1),
    }
    synthetic_neighbour = {"owner": "No Geometry LLC", "coords": []}
    original_coords = json.loads(json.dumps(east_neighbour["geometry"]["coordinates"]))

    page = parcel_map.render_html(
        [west_poly, east_point, west_point],
        candidates=True,
        retrieved_at=None,
        neighbours=[east_neighbour, synthetic_neighbour],
    )

    parcel_match = re.search(
        r'<script type="application/json" id="parcel-data">(.*?)</script>', page
    )
    neighbour_match = re.search(
        r'<script type="application/json" id="neighbour-data">(.*?)</script>', page
    )
    assert parcel_match is not None and neighbour_match is not None
    items = json.loads(parcel_match.group(1))
    neighbours = json.loads(neighbour_match.group(1))

    assert items[1]["point"] == [52.05, pytest.approx(180.15)]
    assert items[2]["point"] == [52.05, pytest.approx(179.85)]
    neighbour_lons = [p[0] for p in neighbours[0]["geometry"]["coordinates"][0]]
    assert min(neighbour_lons) == pytest.approx(180.1) and max(neighbour_lons) == pytest.approx(
        180.2
    )
    assert neighbours[1] == synthetic_neighbour
    # Caller-provided neighbour dicts must not be mutated in place.
    assert east_neighbour["geometry"]["coordinates"] == original_coords


@pytest.mark.parametrize("boundary, direction", [(95.0, -math.inf), (105.0, math.inf)])
def test_area_tolerance_includes_exact_boundary_only(boundary, direction):
    parcel = feature(square(), ll_gissqft=100)
    assert parcel_map.area_check(parcel, computed_sqft=boundary)["status"] == "ok"
    outside = math.nextafter(boundary, direction)
    assert parcel_map.area_check(parcel, computed_sqft=outside)["status"] == "mismatch"


def test_merge_normalizes_zero_padding_beyond_integer_digit_limit(tmp_path):
    padded = "0" * 5000 + "42"
    source = tmp_path / "page.json"
    source.write_text(json.dumps(_merge_page([{"id": padded}, {"id": 42}])))
    out = tmp_path / "merged.json"
    summary = parcel_map.merge_responses([source], out)
    assert summary["duplicates_dropped"] == 1
    assert json.loads(out.read_text())["parcels"]["features"] == [{"id": padded}]


@pytest.mark.skipif(os.name == "nt", reason="POSIX permits replacing an open file")
def test_failed_exclusive_write_preserves_concurrent_replacement(tmp_path, monkeypatch):
    target = tmp_path / "parcel.json"
    replacement = tmp_path / "other"
    replacement.write_bytes(b"other writer")

    def no_link(*args):
        raise OSError("no hard links")

    class FailingWriter(io.BufferedWriter):
        def write(self, data):
            replacement.replace(target)
            raise OSError("disk full")

    monkeypatch.setattr(parcel_map.os, "link", no_link)
    monkeypatch.setattr(
        parcel_map, "open", lambda path, mode: FailingWriter(io.FileIO(path, mode)), raising=False
    )
    with pytest.raises(OSError, match="disk full"):
        parcel_map.write_atomic_bytes(target, b"partial", replace=False)
    assert target.read_bytes() == b"other writer"


def test_merge_rejects_duplicate_id_keys_before_deduplication(tmp_path):
    source = tmp_path / "input.json"
    source.write_text(
        r'{"parcels":{"type":"FeatureCollection","features":[{"id":1,"\u0069d":2},{"id":2}]}}',
        encoding="utf-8",
    )
    output = tmp_path / "merged.json"
    with pytest.raises(MapError, match="Duplicate JSON object key"):
        parcel_map.merge_responses([source], output)
    assert not output.exists()


def test_neighbours_exclude_equivalent_uuid_spellings(tmp_path):
    uuid = "123e4567-e89b-42d3-a456-426614174000"
    response = write_response(tmp_path / "r.json", _root_only(uuid))
    near = write_response(tmp_path / "n.json", _root_only(uuid.upper().replace("-", "")))
    summary = parcel_map.render(response, tmp_path / "m.html", neighbours_path=near)
    assert summary["neighbours"] == 0
    assert parcel_map.uuid_key("Opaque") != parcel_map.uuid_key("opaque")


def test_load_neighbours_accepts_raw_subject_ids(tmp_path):
    uuid = "123e4567-e89b-42d3-a456-426614174000"
    near = write_response(tmp_path / "n.json", _root_only(uuid))
    assert parcel_map.load_neighbours(near, {uuid}) == ([], [])


@pytest.mark.parametrize(
    ("bad_subjects", "expected_message"),
    [
        (good_feature(), "Subject identifiers must be a collection of parcel features or UUIDs"),
        ({}, "Subject identifiers must be a collection of parcel features or UUIDs"),
        (
            "00000000-0000-4000-8000-000000000001",
            "Subject identifiers must be a collection of parcel features or UUIDs",
        ),
        (
            b"00000000-0000-4000-8000-000000000001",
            "Subject identifiers must be a collection of parcel features or UUIDs",
        ),
        (
            bytearray(b"abc"),
            "Subject identifiers must be a collection of parcel features or UUIDs",
        ),
        (None, "Subject identifiers must be a collection of parcel features or UUIDs"),
        (123, "Subject identifiers must be a collection of parcel features or UUIDs"),
        ([""], "Subject UUID cannot be empty"),
        (["   "], "Subject UUID cannot be empty"),
        (["\t\n"], "Subject UUID cannot be empty"),
        ({""}, "Subject UUID cannot be empty"),
        ({"   "}, "Subject UUID cannot be empty"),
        (["00000000-0000-4000-8000-000000000001", ""], "Subject UUID cannot be empty"),
        ([123], "Subject identifier must be a parcel feature or UUID string"),
        ([None], "Subject identifier must be a parcel feature or UUID string"),
        ({123}, "Subject identifier must be a parcel feature or UUID string"),
        ({None}, "Subject identifier must be a parcel feature or UUID string"),
        ([good_feature(), 123], "Subject identifier must be a parcel feature or UUID string"),
    ],
)
def test_load_neighbours_rejects_invalid_subject_ids(tmp_path, bad_subjects, expected_message):
    near = write_response(tmp_path / "n.json", _other(square(lon=-75.0289)))
    with pytest.raises(MapError, match=expected_message):
        parcel_map.load_neighbours(near, bad_subjects)


def test_load_neighbours_accepts_valid_subject_collections(tmp_path):
    subject = good_feature()
    uuid = subject["properties"]["ll_uuid"]
    other_uuid = _other(square(lon=-75.0289), n=2, owner="OtherUuid")
    path_only = _other(square(lon=-75.0278), n=3, owner="PathOnly")
    del path_only["properties"]["ll_uuid"]
    path_only["properties"]["path"] = "/us/nj/camden/haddonfield/3"
    unidentifiable = _other(square(lon=-75.0267), n=4, owner="Unknown")
    del unidentifiable["properties"]["ll_uuid"]
    del unidentifiable["properties"]["path"]

    near_both = write_response(tmp_path / "near_both.json", subject, unidentifiable)
    for empty in ([], set()):
        drawn, warnings = parcel_map.load_neighbours(near_both, empty)
        assert [dict(n["facts"])["Owner"] for n in drawn] == [parcel_map.MISSING, "Unknown"]
        assert [n["geometry"] for n in drawn] == [
            subject["geometry"],
            unidentifiable["geometry"],
        ]
        assert warnings == []

    for collection in (
        frozenset({uuid}),
        collections.deque([uuid]),
        (item for item in [uuid]),
    ):
        drawn, warnings = parcel_map.load_neighbours(near_both, collection)
        assert len(drawn) == 1
        assert dict(drawn[0]["facts"])["Owner"] == "Unknown"
        assert drawn[0]["geometry"] == unidentifiable["geometry"]
        assert warnings == [
            "Neighbour 1 may repeat a selected parcel because no UUID or full parcel path can be compared"
        ]

    near_uuid = write_response(tmp_path / "near_uuid.json", subject, other_uuid)
    for collection in ([uuid], (uuid,), (item for item in [subject])):
        drawn, warnings = parcel_map.load_neighbours(near_uuid, collection)
        assert len(drawn) == 1
        assert dict(drawn[0]["facts"])["Owner"] == "OtherUuid"
        assert drawn[0]["geometry"] == other_uuid["geometry"]
        assert warnings == []

    distinct = _other(square(lon=-75.0256), n=5, owner="Distinct")
    distinct["properties"]["path"] = "/us/nj/camden/haddonfield/5"
    near_mixed = write_response(tmp_path / "near_mixed.json", subject, path_only, distinct)
    drawn, warnings = parcel_map.load_neighbours(near_mixed, [uuid, path_only])
    assert len(drawn) == 1
    assert dict(drawn[0]["facts"])["Owner"] == "Distinct"
    assert drawn[0]["geometry"] == distinct["geometry"]
    assert warnings == []


@pytest.mark.parametrize("outside", ["properties", "fields"])
def test_load_neighbours_rejects_non_us_subject_paths(tmp_path, outside):
    subject = good_feature(path="/us/nj/camden/haddonfield/1")
    target = subject["properties"] if outside == "properties" else subject["properties"]["fields"]
    target["path"] = "/ca/on/example"
    near = write_response(tmp_path / "n.json", _other(square(lon=-75.0289)))
    with pytest.raises(MapError, match="outside the United States"):
        parcel_map.load_neighbours(near, [subject])


def test_whitespace_only_uuids_do_not_collide_across_distinct_paths(tmp_path):
    subject = good_feature(path="/us/nj/camden/haddonfield/1")
    subject["properties"]["ll_uuid"] = "   "
    other = _other(square(lon=-75.0289), path="/us/nj/camden/haddonfield/2", owner="Other")
    other["properties"]["ll_uuid"] = "   "
    other["properties"]["path"] = "/us/nj/camden/haddonfield/2"
    near = write_response(tmp_path / "diff.json", other)
    drawn, warnings = parcel_map.load_neighbours(near, [subject])
    assert len(drawn) == 1
    assert drawn[0]["geometry"] == other["geometry"]
    assert dict(drawn[0]["facts"])["Owner"] == "Other"
    assert dict(drawn[0]["facts"])["Path"] == "/us/nj/camden/haddonfield/2"
    assert warnings == []


def test_whitespace_only_uuids_without_paths_warn_instead_of_colliding(tmp_path):
    subject = good_feature()
    subject["properties"]["ll_uuid"] = "   "
    del subject["properties"]["path"]
    other = _other(square(lon=-75.0289), owner="NoPath")
    other["properties"]["ll_uuid"] = "   "
    del other["properties"]["path"]
    near = write_response(tmp_path / "no_path.json", other)
    drawn, warnings = parcel_map.load_neighbours(near, [subject])
    assert len(drawn) == 1
    assert drawn[0]["geometry"] == other["geometry"]
    assert dict(drawn[0]["facts"])["Owner"] == "NoPath"
    assert dict(drawn[0]["facts"])["Path"] == parcel_map.MISSING
    assert warnings == [
        "Neighbour 0 may repeat a selected parcel because no UUID or full parcel path can be compared"
    ]


def test_whitespace_only_subject_uuid_still_matches_duplicate_by_full_path(tmp_path):
    subject = good_feature(path="/us/nj/camden/haddonfield/1")
    subject["properties"]["ll_uuid"] = "   "
    duplicate = good_feature(path="/us/nj/camden/haddonfield/1")
    near = write_response(tmp_path / "dup.json", duplicate)
    assert parcel_map.load_neighbours(near, [subject]) == ([], [])


def _no_uuid_feature(geom=None, *, prop_path, field_path, **fields):
    item = (
        good_feature(path=field_path, **fields)
        if geom is None
        else feature(geom, path=field_path, **fields)
    )
    del item["properties"]["ll_uuid"]
    item["properties"]["path"] = prop_path
    return item


@pytest.mark.parametrize(
    ("subject_paths", "neighbour_paths"),
    [
        (
            ("/us/nj/camden/haddonfield/1", "/us/nj/camden/haddonfield/1"),
            ("/us/nj/camden/haddonfield/1", "/us/nj/camden/haddonfield/2"),
        ),
        (
            ("/us/nj/camden/haddonfield/2", "/us/nj/camden/haddonfield/2"),
            ("/us/nj/camden/haddonfield/1", "/us/nj/camden/haddonfield/2"),
        ),
        (
            ("/us/nj/camden/haddonfield/1", "/us/nj/camden/haddonfield/2"),
            ("/us/nj/camden/haddonfield/1", "/us/nj/camden/haddonfield/1"),
        ),
    ],
)
def test_neighbours_treat_distinct_full_paths_as_unidentifiable(
    tmp_path, subject_paths, neighbour_paths
):
    subject = _no_uuid_feature(prop_path=subject_paths[0], field_path=subject_paths[1])
    neighbour = _no_uuid_feature(
        square(lon=-75.0289), prop_path=neighbour_paths[0], field_path=neighbour_paths[1]
    )
    near = write_response(tmp_path / "n.json", neighbour)
    drawn, warnings = parcel_map.load_neighbours(near, [subject])
    assert len(drawn) == 1
    assert drawn[0]["geometry"] == neighbour["geometry"]
    assert warnings == [
        "Neighbour 0 may repeat a selected parcel because no UUID or full parcel path can be compared"
    ]


@pytest.mark.parametrize(
    "other_path",
    [
        "/us/tx/dallas/dallas",
        "/us/nj/camden/haddonfield/zone",
        "/us/nj/camden/haddon",
        "/us/nj/camden/haddonfield/",
    ],
)
@pytest.mark.parametrize("other_in", ["properties", "fields"])
def test_neighbours_treat_contradictory_scope_paths_as_unidentifiable(
    tmp_path, other_path, other_in
):
    full_path = "/us/nj/camden/haddonfield/1"
    subject = _no_uuid_feature(prop_path=full_path, field_path=full_path)
    prop_path, field_path = (
        (other_path, full_path) if other_in == "properties" else (full_path, other_path)
    )
    neighbour = _no_uuid_feature(square(lon=-75.0289), prop_path=prop_path, field_path=field_path)
    near = write_response(tmp_path / "n.json", neighbour)
    drawn, warnings = parcel_map.load_neighbours(near, [subject])
    assert len(drawn) == 1
    assert drawn[0]["geometry"] == neighbour["geometry"]
    assert warnings == [
        "Neighbour 0 may repeat a selected parcel because no UUID or full parcel path can be compared"
    ]


@pytest.mark.parametrize(
    ("prop_path", "field_path"),
    [
        ("/us/nj/camden", "/us/nj/camden/haddonfield/1"),
        ("/us/nj/camden/haddonfield/1", "/us/nj/camden/haddonfield"),
    ],
)
def test_neighbours_match_consistent_parent_and_full_paths(tmp_path, prop_path, field_path):
    full_path = "/us/nj/camden/haddonfield/1"
    subject = _no_uuid_feature(prop_path=full_path, field_path=full_path)
    duplicate = _no_uuid_feature(prop_path=prop_path, field_path=field_path)
    near = write_response(tmp_path / "n.json", duplicate)
    assert parcel_map.load_neighbours(near, [subject]) == ([], [])


def test_all_candidates_mixed_groups_keep_distinct_and_warn_uncertain(tmp_path):
    cand_uuid = good_feature(owner="CandUUID")
    del cand_uuid["properties"]["path"]
    cand_path = _other(square(lon=-75.0289), n=2, owner="CandPath")
    del cand_path["properties"]["ll_uuid"]
    cand_path["properties"]["path"] = "/us/nj/camden/haddonfield/2"

    extra_distinct = _other(square(lon=-75.0278), n=3, owner="DistinctBoth")
    extra_distinct["properties"]["path"] = "/us/nj/camden/haddonfield/3"
    extra_uuid_only = _other(square(lon=-75.0267), n=4, owner="UuidOnly")
    del extra_uuid_only["properties"]["path"]
    extra_neither = _other(square(lon=-75.0256), n=5, owner="Neither")
    del extra_neither["properties"]["ll_uuid"]
    del extra_neither["properties"]["path"]

    response = write_response(tmp_path / "r.json", cand_uuid, cand_path)
    near = write_response(tmp_path / "n.json", extra_distinct, extra_uuid_only, extra_neither)
    output = tmp_path / "m.html"
    summary = parcel_map.render(response, output, neighbours_path=near, all_candidates=True)
    assert summary["neighbours"] == 3
    assert summary["warnings"] == [
        "Neighbour 1 may repeat a selected parcel because no UUID or full parcel path can be compared",
        "Neighbour 2 may repeat a selected parcel because no UUID or full parcel path can be compared",
    ]
    drawn = embedded_data(output, "neighbour-data")
    assert [dict(n["facts"])["Owner"] for n in drawn] == ["DistinctBoth", "UuidOnly", "Neither"]
    assert [n["geometry"] for n in drawn] == [
        extra_distinct["geometry"],
        extra_uuid_only["geometry"],
        extra_neither["geometry"],
    ]


def test_unidentifiable_subject_warns_unless_another_subject_matches(tmp_path):
    unidentifiable = good_feature()
    del unidentifiable["properties"]["ll_uuid"]
    del unidentifiable["properties"]["path"]
    identifiable = _other(square(lon=-75.0245), n=6, owner="Identifiable")
    near_ident = write_response(tmp_path / "n_ident.json", identifiable)
    drawn, warnings = parcel_map.load_neighbours(near_ident, [unidentifiable])
    assert len(drawn) == 1
    assert drawn[0]["geometry"] == identifiable["geometry"]
    assert dict(drawn[0]["facts"])["Owner"] == "Identifiable"
    assert warnings == [
        "Neighbour 0 may repeat a selected parcel because no UUID or full parcel path can be compared"
    ]

    matching = good_feature()
    near_match = write_response(tmp_path / "n_match.json", matching)
    assert parcel_map.load_neighbours(near_match, [unidentifiable, matching]) == ([], [])


def test_neighbour_missing_geometry_skips_without_repeat_warning(tmp_path):
    subject = good_feature()
    no_geom = _other(None, n=2)
    del no_geom["properties"]["ll_uuid"]
    del no_geom["properties"]["path"]
    near = write_response(tmp_path / "n.json", no_geom)
    drawn, warnings = parcel_map.load_neighbours(near, [subject])
    assert drawn == []
    assert warnings == ["Neighbour 0 skipped: Neighbour has no boundary"]


def test_neighbour_non_dict_properties_draws_with_repeat_warning(tmp_path):
    subject = good_feature()
    bad_props = {"type": "Feature", "geometry": square(lon=-75.0289), "properties": []}
    near = write_response(tmp_path / "n.json", bad_props)
    drawn, warnings = parcel_map.load_neighbours(near, [subject])
    assert len(drawn) == 1
    assert drawn[0]["geometry"] == bad_props["geometry"]
    assert drawn[0]["title"] == parcel_map.MISSING
    assert warnings == [
        "Neighbour 0 may repeat a selected parcel because no UUID or full parcel path can be compared"
    ]


def test_neighbour_unidentifiable_degenerate_ring_warning_order(tmp_path):
    subject = good_feature()
    multi = {
        "type": "MultiPolygon",
        "coordinates": [square(lon=-75.0289)["coordinates"], [_sliver(-75.02, 39.91)]],
    }
    unidentifiable = _other(multi, n=2)
    del unidentifiable["properties"]["ll_uuid"]
    del unidentifiable["properties"]["path"]
    near = write_response(tmp_path / "n.json", unidentifiable)
    drawn, warnings = parcel_map.load_neighbours(near, [subject])
    assert len(drawn) == 1
    assert drawn[0]["geometry"] == {
        "type": "MultiPolygon",
        "coordinates": [square(lon=-75.0289)["coordinates"]],
    }
    assert warnings == [
        "Neighbour 0 may repeat a selected parcel because no UUID or full parcel path can be compared",
        "Neighbour 0: Degenerate ring skipped",
    ]
