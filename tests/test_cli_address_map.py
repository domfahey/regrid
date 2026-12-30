import json
import os
import re

import httpx
import pytest
from http_fixtures import install_bodies
from map_fixtures import embedded_data, good_feature, square, write_response

import regrid.offline.map
from regrid import cli
from regrid.client import RegridClient


def _install(monkeypatch, handler):
    seen = []

    def handle(request):
        seen.append(request)
        return handler(request)

    monkeypatch.setenv("REGRID_TOKEN", "secret")
    monkeypatch.setattr(
        cli, "RegridClient", lambda **kw: RegridClient(**kw, transport=httpx.MockTransport(handle))
    )
    return seen


@pytest.fixture
def seen(monkeypatch):
    body = {"parcels": {"features": [good_feature()]}}
    return _install(monkeypatch, lambda request: httpx.Response(200, json=body))


@pytest.fixture
def failing_401(monkeypatch):
    return _install(monkeypatch, lambda request: httpx.Response(401, text="secret private-address"))


@pytest.fixture
def empty_response(monkeypatch):
    body = {"parcels": {"features": []}}
    return _install(monkeypatch, lambda request: httpx.Response(200, json=body))


def test_address_map_one_request_exact_params(tmp_path, seen, capsys):
    out = tmp_path / "m.html"
    assert cli.main(["address-map", "12 Example Ave", str(out), "--path", "/us/nj/camden"]) == 0
    assert len(seen) == 1 and seen[0].url.path == "/api/v2/parcels/address"
    assert seen[0].headers["x-regrid-token"] == "secret"
    params = dict(seen[0].url.params)
    assert params == {
        "query": "12 Example Ave",
        "limit": "1",
        "path": "/us/nj/camden",
        "return_parcels": "true",
        "return_stacked": "false",
        "return_zoning": "false",
        "return_matched_buildings": "false",
        "return_matched_addresses": "false",
        "return_enhanced_ownership": "false",
    }
    captured = capsys.readouterr()
    assert "regrid: requests made: 1" in captured.err
    summary = json.loads(captured.out)
    assert summary["response"] == str(tmp_path / "m.json") and summary["output"] == str(out)
    (parcel,) = embedded_data(out)
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", dict(parcel["facts"])["Retrieved"])
    assert "secret" not in out.read_text(encoding="utf-8") + (tmp_path / "m.json").read_text(
        encoding="utf-8"
    )


@pytest.mark.parametrize("name", ["m.json", "m.html", "m.neighbours.json"])
def test_existing_target_refuses_before_request(tmp_path, seen, capsys, name):
    target = tmp_path / name
    target.write_text("keep", encoding="utf-8")
    args = ["address-map", "x", str(tmp_path / "m.html")]
    if name == "m.neighbours.json":
        args.append("--neighbours")
    assert cli.main(args) == 1
    captured = capsys.readouterr()
    assert seen == [] and captured.out == ""
    assert captured.err.splitlines() == [
        "regrid: requests made: 0",
        f"regrid: {target} exists; pass --replace to overwrite it",
    ]
    assert list(tmp_path.iterdir()) == [target] and target.read_text(encoding="utf-8") == "keep"


def test_same_response_and_output_refused(tmp_path, seen, capsys):
    assert cli.main(["address-map", "x", str(tmp_path / "m.json")]) == 1
    assert seen == [] and "different files" in capsys.readouterr().err


def test_replace_saves_full_custom_response_and_reproduces_map(tmp_path, monkeypatch, capsys):
    page = tmp_path / "m.html"
    saved = tmp_path / "r.json"
    page.write_text("old", encoding="utf-8")
    saved.write_text("old", encoding="utf-8")
    body = {
        "parcels": {"features": [good_feature(owner="Müller LLC")]},
        "county_extra": {"apn": "000123", "optional": None},
    }
    seen = install_bodies(monkeypatch, [body])
    stamp = "2026-01-02T03:04:05Z"
    argv = ["address-map", "x", str(page), "--save-response", str(saved)]
    assert cli.main([*argv, "--replace", "--retrieved-at", stamp]) == 0
    captured = capsys.readouterr()
    assert len(seen) == 1 and captured.err == "regrid: requests made: 1\n"
    summary = json.loads(captured.out)
    assert summary["response"] == str(saved) and summary["output"] == str(page)
    assert json.loads(saved.read_bytes()) == body and not (tmp_path / "m.json").exists()
    (parcel,) = embedded_data(page)
    facts = dict(parcel["facts"])
    assert facts["Retrieved"] == stamp and facts["Owner"] == "Müller LLC"

    replay = tmp_path / "offline.html"
    result = regrid.offline.map.render(saved, replay, retrieved_at=stamp)
    assert result["features"] == 1 and result["warnings"] == []
    assert embedded_data(replay) == [parcel]


def test_api_error_writes_no_page_and_hides_secrets(tmp_path, failing_401, capsys):
    assert cli.main(["address-map", "private-address", str(tmp_path / "m.html")]) == 1
    err = capsys.readouterr().err
    assert "requests made: 1" in err and "secret" not in err and "private-address" not in err
    assert err.index("requests made") < err.index("regrid:", err.index("requests made") + 1)
    assert not (tmp_path / "m.html").exists()


@pytest.mark.parametrize("options", [[], ["--neighbours"]])
def test_empty_result_keeps_response_and_reports_saved_path(
    tmp_path, empty_response, capsys, options
):
    saved = tmp_path / "m.json"
    assert cli.main(["address-map", "x", str(tmp_path / "m.html"), *options]) == 1
    captured = capsys.readouterr()
    assert len(empty_response) == 1 and captured.out == ""
    assert list(tmp_path.iterdir()) == [saved]
    assert json.loads(saved.read_bytes()) == {"parcels": {"features": []}}
    assert captured.err.splitlines() == [
        "regrid: requests made: 1",
        f"regrid: response saved to {saved}",
        "regrid: Response contains no parcels",
    ]


def test_missing_token_makes_no_request(tmp_path, seen, monkeypatch, capsys):
    monkeypatch.delenv("REGRID_TOKEN")
    assert cli.main(["address-map", "x", str(tmp_path / "m.html")]) == 1
    assert seen == [] and "requests made: 0" in capsys.readouterr().err


def test_missing_output_directory_refuses_before_request(tmp_path, seen, capsys):
    assert cli.main(["address-map", "x", str(tmp_path / "no" / "dir" / "m.html")]) == 1
    err = capsys.readouterr().err
    assert seen == [] and "requests made: 0" in err and "directory does not exist" in err


def test_missing_response_directory_refuses_before_request(tmp_path, seen, capsys):
    argv = [
        "address-map",
        "x",
        str(tmp_path / "m.html"),
        "--save-response",
        str(tmp_path / "n/r.json"),
    ]
    assert cli.main(argv) == 1
    err = capsys.readouterr().err
    assert seen == [] and "requests made: 0" in err and "directory does not exist" in err
    assert not (tmp_path / "m.html").exists()


def test_same_file_via_relative_spelling_refused(tmp_path, seen, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "m.json").write_text("keep", encoding="utf-8")
    argv = ["address-map", "x", "m.json", "--save-response", str(tmp_path / "m.json"), "--replace"]
    assert cli.main(argv) == 1
    assert seen == [] and "different files" in capsys.readouterr().err
    assert (tmp_path / "m.json").read_text(encoding="utf-8") == "keep"


def test_type_error_is_sanitized(tmp_path, seen, monkeypatch, capsys):
    def boom(*a, **k):
        raise TypeError("secret private-address")

    monkeypatch.setattr(cli.parcel_map, "render", boom)
    assert cli.main(["address-map", "x", str(tmp_path / "m.html")]) == 1
    err = capsys.readouterr().err
    assert "Invalid input or output file" in err and "private-address" not in err


def test_transport_failure_counts_one(tmp_path, monkeypatch, capsys):
    def boom(request):
        raise httpx.ConnectError("secret private-address")

    seen = _install(monkeypatch, boom)
    assert cli.main(["address-map", "x", str(tmp_path / "m.html")]) == 1
    err = capsys.readouterr().err
    assert len(seen) == 1 and "requests made: 1" in err and "secret" not in err
    assert "private-address" not in err and not (tmp_path / "m.html").exists()


def _two_stage(monkeypatch, subject_fields, neighbour_status=200):
    subject = good_feature(**subject_fields)
    other = good_feature()
    other["properties"]["ll_uuid"] = "00000000-0000-4000-8000-000000000002"

    def handler(request):
        if request.url.path.endswith("/parcels/point"):
            return httpx.Response(
                neighbour_status, json={"parcels": {"features": [subject, other]}}
            )
        return httpx.Response(200, json={"parcels": {"features": [subject]}})

    return _install(monkeypatch, handler)


@pytest.mark.parametrize("coords", [{"lat": 39.9, "lon": -75.03}, {"lat": "39.9", "lon": "-75.03"}])
def test_neighbours_preserves_both_responses_and_draws_only_other_parcels(
    tmp_path, monkeypatch, capsys, coords
):
    subject = good_feature(owner="Subject", **coords)
    other = good_feature(owner="Neighbour")
    other["properties"]["ll_uuid"] = "00000000-0000-4000-8000-000000000002"
    address = {"parcels": {"features": [subject]}}
    nearby = {"parcels": {"features": [subject, other]}, "county_extra": {"total": 2}}
    seen = install_bodies(monkeypatch, [address, nearby])
    out = tmp_path / "m.html"
    assert cli.main(["address-map", "x", str(out), "--neighbours"]) == 0
    assert [r.url.path for r in seen] == ["/api/v2/parcels/address", "/api/v2/parcels/point"]
    assert all(r.headers["x-regrid-token"] == "secret" for r in seen)
    params = dict(seen[1].url.params)
    assert params == {
        "lat": "39.9",
        "lon": "-75.03",
        "radius": "100",
        "limit": "25",
        "return_geometry": "true",
        "return_parcels": "true",
        "return_stacked": "false",
        "return_zoning": "false",
        "return_matched_buildings": "false",
        "return_matched_addresses": "false",
        "return_enhanced_ownership": "false",
    }
    captured = capsys.readouterr()
    assert captured.err == "regrid: requests made: 2\n"
    assert json.loads((tmp_path / "m.json").read_bytes()) == address
    assert json.loads((tmp_path / "m.neighbours.json").read_bytes()) == nearby
    (neighbour,) = embedded_data(out, "neighbour-data")
    assert dict(neighbour["facts"])["Owner"] == "Neighbour"
    summary = json.loads(captured.out)
    assert summary["neighbours"] == 1
    assert summary["neighbours_response"] == str(tmp_path / "m.neighbours.json")


def test_neighbours_without_uuids_use_full_parcel_paths_not_feature_ids(
    tmp_path, monkeypatch, capsys
):
    city = "/us/nj/camden/haddonfield"

    def parcel(feature_id, path, lon):
        item = good_feature(lat=39.9, lon=lon)
        item["id"] = feature_id
        item["properties"].pop("ll_uuid")
        item["properties"]["path"] = path
        item["geometry"] = square(lon=lon)
        return item

    subject = parcel(7, f"{city}/1", -75.03)
    other = parcel(7, f"{city}/2", -75.029)
    repeat = parcel(8, f"{city}/1", -75.03)
    uncertain = parcel(7, city, -75.031)
    address = {"parcels": {"features": [subject]}}
    nearby = {"parcels": {"features": [other, repeat, uncertain]}}
    seen = install_bodies(monkeypatch, [address, nearby])

    out = tmp_path / "m.html"
    assert cli.main(["address-map", "x", str(out), "--neighbours"]) == 0
    captured = capsys.readouterr()
    assert [r.url.path for r in seen] == ["/api/v2/parcels/address", "/api/v2/parcels/point"]
    assert captured.err == "regrid: requests made: 2\n"
    summary = json.loads(captured.out)
    assert [item["geometry"] for item in embedded_data(out, "neighbour-data")] == [
        other["geometry"],
        uncertain["geometry"],
    ]
    assert summary["neighbours"] == 2
    assert summary["warnings"] == [
        "Neighbour 2 may repeat a selected parcel because no UUID or full parcel path can be compared"
    ]


def test_neighbours_skipped_without_coordinates(tmp_path, monkeypatch, capsys):
    seen = _two_stage(monkeypatch, {"lat": "n/a"})
    assert cli.main(["address-map", "x", str(tmp_path / "m.html"), "--neighbours"]) == 0
    err = capsys.readouterr().err
    assert len(seen) == 1 and "requests made: 1" in err
    assert "regrid: neighbours skipped: subject has no coordinates" in err
    assert not (tmp_path / "m.neighbours.json").exists()


@pytest.mark.parametrize("fields", [{"lat": 0, "lon": 0}, {"lat": 95, "lon": -75}])
def test_neighbours_skipped_for_out_of_us_coordinates(tmp_path, monkeypatch, capsys, fields):
    seen = _two_stage(monkeypatch, fields)
    assert cli.main(["address-map", "x", str(tmp_path / "m.html"), "--neighbours"]) == 0
    err = capsys.readouterr().err
    assert len(seen) == 1 and "regrid: neighbours skipped: subject has no coordinates" in err


def test_no_flag_makes_one_request(tmp_path, monkeypatch, capsys):
    seen = _two_stage(monkeypatch, {"lat": 39.9, "lon": -75.03})
    assert cli.main(["address-map", "x", str(tmp_path / "m.html")]) == 0
    assert len(seen) == 1 and "requests made: 1" in capsys.readouterr().err
    assert not (tmp_path / "m.neighbours.json").exists()


def test_neighbours_file_ignored_without_flag(tmp_path, monkeypatch):
    seen = _two_stage(monkeypatch, {"lat": 39.9, "lon": -75.03})
    (tmp_path / "m.neighbours.json").write_text("keep", encoding="utf-8")
    assert cli.main(["address-map", "x", str(tmp_path / "m.html")]) == 0
    assert len(seen) == 1 and seen[0].url.path == "/api/v2/parcels/address"
    assert (tmp_path / "m.neighbours.json").read_text(encoding="utf-8") == "keep"


def test_neighbours_path_colliding_with_response_refused(tmp_path, monkeypatch, capsys):
    seen = _two_stage(monkeypatch, {"lat": 39.9, "lon": -75.03})
    argv = ["address-map", "x", str(tmp_path / "m.html"), "--neighbours"]
    argv += ["--save-response", str(tmp_path / "m.neighbours.json")]
    assert cli.main(argv) == 1
    assert seen == [] and "different files" in capsys.readouterr().err


@pytest.mark.parametrize("replace", [False, True])
def test_neighbours_failure_still_renders_subject(tmp_path, monkeypatch, capsys, replace):
    subject = {"lat": 39.9, "lon": -75.03, "owner": "Subject LLC"}
    seen = _two_stage(monkeypatch, subject, neighbour_status=500)
    out = tmp_path / "m.html"
    nearby = tmp_path / "m.neighbours.json"
    args = ["address-map", "x", str(out), "--neighbours"]
    if replace:
        old = good_feature(owner="Unrelated LLC")
        old["properties"]["ll_uuid"] = "00000000-0000-4000-8000-000000000002"
        write_response(nearby, old)
        original = nearby.read_bytes()
        args.append("--replace")
    assert cli.main(args) == 0
    captured = capsys.readouterr()
    assert len(seen) == 2 and captured.err.splitlines() == [
        "regrid: requests made: 2",
        "regrid: neighbours skipped: request failed",
    ]
    summary = json.loads(captured.out)
    assert "neighbours_response" not in summary and summary["neighbours"] == 0
    (parcel,) = embedded_data(out)
    assert dict(parcel["facts"])["Owner"] == "Subject LLC"
    assert embedded_data(out, "neighbour-data") == []
    if replace:
        assert nearby.read_bytes() == original
    else:
        assert not nearby.exists()


def test_render_failure_reports_neighbours_file(tmp_path, monkeypatch, capsys):
    _two_stage(monkeypatch, {"lat": 39.9, "lon": -75.03})

    def boom(*a, **k):
        raise regrid.offline.map.MapError("render exploded")

    monkeypatch.setattr(cli.parcel_map, "render", boom)
    assert cli.main(["address-map", "x", str(tmp_path / "m.html"), "--neighbours"]) == 1
    err = capsys.readouterr().err
    assert f"response saved to {tmp_path / 'm.json'}" in err
    assert f"neighbours saved to {tmp_path / 'm.neighbours.json'}" in err


def _subject_server(monkeypatch, feature):
    def handler(request):
        return httpx.Response(200, json={"parcels": {"features": [feature]}})

    return _install(monkeypatch, handler)


def test_neighbours_skipped_for_non_us_subject(tmp_path, monkeypatch, capsys):
    subject = good_feature(lat=43.7, lon=-79.4)
    subject["properties"]["path"] = "/ca/on/toronto/1"
    seen = _subject_server(monkeypatch, subject)
    assert cli.main(["address-map", "x", str(tmp_path / "m.html"), "--neighbours"]) == 1
    err = capsys.readouterr().err
    assert len(seen) == 1 and err.count("requests made:") == 1 and "requests made: 1" in err
    assert "regrid: neighbours skipped: subject is not mappable" in err


@pytest.mark.parametrize("top_path", [None, "", "/us/nj/example"])
def test_neighbours_skipped_for_non_us_field_path(tmp_path, monkeypatch, capsys, top_path):
    subject = good_feature(lat=39.9, lon=-75.03, path="/ca/on/example")
    if top_path is None:
        del subject["properties"]["path"]
    else:
        subject["properties"]["path"] = top_path
    seen = _subject_server(monkeypatch, subject)
    out = tmp_path / "m.html"
    assert cli.main(["address-map", "x", str(out), "--neighbours"]) == 1
    err = capsys.readouterr().err
    assert len(seen) == 1 and "requests made: 1" in err
    assert "neighbours skipped: subject is not mappable" in err
    assert not out.exists() and not (tmp_path / "m.neighbours.json").exists()


def test_neighbours_skipped_for_subject_without_geometry(tmp_path, monkeypatch, capsys):
    subject = good_feature(lat=39.9, lon=-75.03)
    del subject["geometry"]
    seen = _subject_server(monkeypatch, subject)
    assert cli.main(["address-map", "x", str(tmp_path / "m.html"), "--neighbours"]) == 1
    err = capsys.readouterr().err
    assert len(seen) == 1 and "neighbours skipped: subject is not mappable" in err


@pytest.mark.parametrize("which", ["output", "response", "neighbours"])
def test_directory_targets_rejected_before_request(tmp_path, monkeypatch, capsys, which):
    seen = _two_stage(monkeypatch, {"lat": 39.9, "lon": -75.03})
    out, extra = tmp_path / "m.html", []
    {"output": out, "response": tmp_path / "r.json", "neighbours": tmp_path / "m.neighbours.json"}[
        which
    ].mkdir()
    if which == "response":
        extra = ["--save-response", str(tmp_path / "r.json")]
    assert cli.main(["address-map", "x", str(out), "--neighbours", "--replace", *extra]) == 1
    err = capsys.readouterr().err
    assert seen == [] and "requests made: 0" in err and err.count("requests made:") == 1


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privilege on Windows")
def test_replace_does_not_write_through_symlink(tmp_path, monkeypatch, capsys):
    _two_stage(monkeypatch, {"lat": 39.9, "lon": -75.03})
    victim = tmp_path / "victim.txt"
    victim.write_text("keep", encoding="utf-8")
    resp, neigh = tmp_path / "m.json", tmp_path / "m.neighbours.json"
    victim2 = tmp_path / "victim2.txt"
    victim2.write_text("keep", encoding="utf-8")
    resp.symlink_to(victim)
    neigh.symlink_to(victim2)
    args = ["address-map", "x", str(tmp_path / "m.html"), "--neighbours", "--replace"]
    assert cli.main(args) == 0
    assert victim.read_text(encoding="utf-8") == victim2.read_text(encoding="utf-8") == "keep"
    assert not resp.is_symlink() and not neigh.is_symlink()
    assert "parcels" in json.loads(resp.read_text(encoding="utf-8"))
    assert "parcels" in json.loads(neigh.read_text(encoding="utf-8"))
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".")] == []


@pytest.mark.skipif(os.name == "nt", reason="POSIX umask")
def test_saved_response_follows_umask(tmp_path, seen):
    old = os.umask(0o022)
    try:
        assert cli.main(["address-map", "x", str(tmp_path / "m.html")]) == 0
    finally:
        os.umask(old)
    assert (tmp_path / "m.json").stat().st_mode & 0o777 == 0o644


def test_save_json_race_reports_exists(tmp_path, monkeypatch, capsys):
    _install(monkeypatch, lambda r: httpx.Response(200, json={"parcels": {"features": []}}))
    real = os.path.lexists
    target = str(tmp_path / "m.json")
    # Pre-check passes, then the file appears before the final link.
    monkeypatch.setattr(os.path, "lexists", lambda p: False if str(p) == target else real(p))
    (tmp_path / "m.json").write_text("other", encoding="utf-8")
    assert cli.main(["address-map", "x", str(tmp_path / "m.html")]) == 1
    err = capsys.readouterr().err
    assert "exists; pass --replace" in err and "Could not write" not in err
    assert (tmp_path / "m.json").read_text(encoding="utf-8") == "other"


def test_neighbours_loads_subject_once_before_point_request(tmp_path, monkeypatch):
    seen = _two_stage(monkeypatch, {"lat": 39.9, "lon": -75.03})
    calls = []
    real = cli.parcel_map.load_features

    def counting(document):
        calls.append((len(seen), document))
        return real(document)

    monkeypatch.setattr(cli.parcel_map, "load_features", counting)
    # Rendering independently reads the saved response from disk.
    monkeypatch.setattr(cli.parcel_map, "render", lambda *args, **kwargs: {})
    assert cli.main(["address-map", "x", str(tmp_path / "m.html"), "--neighbours"]) == 0
    assert [r.url.path for r in seen] == ["/api/v2/parcels/address", "/api/v2/parcels/point"]
    assert calls == [(1, json.loads((tmp_path / "m.json").read_bytes()))]


def _subject_variant(monkeypatch, mutate):
    subject = good_feature(lat=39.9, lon=-75.03)
    mutate(subject)
    return _install(
        monkeypatch, lambda request: httpx.Response(200, json={"parcels": {"features": [subject]}})
    )


@pytest.mark.parametrize(
    "geometry",
    [
        {"type": "Point", "coordinates": [-75.03, 39.9]},
        {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1]]]},
    ],
)
def test_invalid_subject_geometry_skips_neighbours(tmp_path, monkeypatch, capsys, geometry):
    seen = _subject_variant(monkeypatch, lambda f: f.update(geometry=geometry))
    assert cli.main(["address-map", "x", str(tmp_path / "m.html"), "--neighbours"]) == 1
    err = capsys.readouterr().err
    assert len(seen) == 1 and "neighbours skipped: subject is not mappable" in err
    assert not (tmp_path / "m.neighbours.json").exists() and not (tmp_path / "m.html").exists()


@pytest.mark.parametrize("multi", [False, True])
def test_split_edge_zero_net_area_skips_neighbours(tmp_path, monkeypatch, capsys, multi):
    ring = [[-75, 40], [-74.9999, 40], [-74.9999, 40.0001], [-75, 40.0001], [-75, 40]]
    hole = [ring[0], [-74.99997, 40], *ring[1:]]
    geometry = {"type": "Polygon", "coordinates": [ring, hole[::-1]]}
    if multi:
        geometry = {
            "type": "MultiPolygon",
            "coordinates": [good_feature()["geometry"]["coordinates"], geometry["coordinates"]],
        }
    seen = _subject_variant(monkeypatch, lambda item: item.update(geometry=geometry))
    out = tmp_path / "m.html"
    assert cli.main(["address-map", "x", str(out), "--neighbours"]) == 1
    err = capsys.readouterr().err
    assert len(seen) == 1 and "neighbours skipped: subject is not mappable" in err
    assert "requests made: 1" in err and "nonpositive net area" in err
    assert not out.exists() and not (tmp_path / "m.neighbours.json").exists()
    assert (
        json.loads((tmp_path / "m.json").read_text())["parcels"]["features"][0]["geometry"]
        == geometry
    )


def test_non_string_path_does_not_block_neighbours(tmp_path, monkeypatch):
    def handler(request):
        feature = good_feature(lat=39.9, lon=-75.03)
        feature["properties"]["path"] = 5
        return httpx.Response(200, json={"parcels": {"features": [feature]}})

    seen = _install(monkeypatch, handler)
    code = cli.main(["address-map", "x", str(tmp_path / "m.html"), "--neighbours"])
    assert code == 0
    assert [r.url.path for r in seen] == ["/api/v2/parcels/address", "/api/v2/parcels/point"]


def test_address_map_refuses_nfc_nfd_and_case_collisions(tmp_path, seen, capsys):
    argv = ["address-map", "x", str(tmp_path / "café.html")]
    argv += ["--save-response", str(tmp_path / "café.html")]
    assert cli.main(argv) == 1
    assert seen == [] and "different files" in capsys.readouterr().err
    argv = [
        "address-map",
        "x",
        str(tmp_path / "M.JSON"),
        "--save-response",
        str(tmp_path / "m.json"),
    ]
    assert cli.main(argv) == 1
    assert seen == [] and "different files" in capsys.readouterr().err


def test_map_command_refuses_case_variant_of_response(tmp_path, capsys):
    write_response(tmp_path / "RESP.json", good_feature())
    argv = ["map", str(tmp_path / "RESP.json"), str(tmp_path / "resp.json"), "--replace"]
    assert cli.main(argv) == 1
    assert "Output must not be the response file" in capsys.readouterr().err


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privilege on Windows")
def test_symlink_loop_output_makes_no_request(tmp_path, seen, capsys):
    (tmp_path / "a").symlink_to(tmp_path / "b")
    (tmp_path / "b").symlink_to(tmp_path / "a")
    assert cli.main(["address-map", "x", str(tmp_path / "a")]) == 1
    err = capsys.readouterr().err
    assert seen == [] and "Path contains a symlink loop" in err
    assert "Traceback" not in err and err.count("requests made: 0") == 1


def test_neighbours_skips_second_request_when_multiple_parcels_returned(
    tmp_path, monkeypatch, capsys
):
    first = good_feature(lat=39.9, lon=-75.03)
    second = good_feature(lat=39.91, lon=-75.04)
    second["properties"]["ll_uuid"] = "00000000-0000-4000-8000-000000000002"
    seen = _install(
        monkeypatch,
        lambda request: httpx.Response(200, json={"parcels": {"features": [first, second]}}),
    )
    assert cli.main(["address-map", "x", str(tmp_path / "m.html"), "--neighbours"]) == 1
    err = capsys.readouterr().err
    assert len(seen) == 1
    assert "requests made: 1" in err
    assert not (tmp_path / "m.neighbours.json").exists()
    assert "Response has several parcels" in err
    assert "neighbours skipped" not in err


def test_directory_dot_and_root_outputs_rejected_before_request(
    tmp_path, seen, capsys, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    for argv in [
        ["address-map", "x", "."],
        ["address-map", "x", ".", "--save-response", str(tmp_path / "r.json")],
        ["address-map", "x", tmp_path.anchor],
    ]:
        assert cli.main(argv) == 1
        err = capsys.readouterr().err
        assert seen == []
        assert "requests made: 0" in err
        assert "is a directory" in err
        assert "empty name" not in err


def test_address_map_rejects_empty_paths_before_request(tmp_path, seen, capsys):
    for argv in [
        ["address-map", "x", ""],
        ["address-map", "x", str(tmp_path / "m.html"), "--save-response", ""],
    ]:
        assert cli.main(argv) == 1
        err = capsys.readouterr().err
        assert seen == []
        assert "requests made: 0" in err
        assert "Output path cannot be empty" in err
    assert not (tmp_path / "m.json").exists()
    assert not (tmp_path / "m.html").exists()
