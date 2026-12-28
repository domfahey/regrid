"""Offline CLI commands never need a token or an HTTP client."""

import csv
import json
import os
import zipfile

import pytest
from map_fixtures import embedded_data, good_feature, write_response
from test_offline_fields import ASSESSMENT_HITS, OWNER

from regrid import cli


@pytest.fixture(autouse=True)
def offline_only(monkeypatch):
    monkeypatch.delenv("REGRID_TOKEN", raising=False)
    monkeypatch.setattr(
        cli, "RegridClient", lambda **kw: pytest.fail("offline command used client")
    )


def test_map_renders_without_token_or_client(tmp_path, capsys):
    item = good_feature()
    response = write_response(tmp_path / "r.json", item)
    assert cli.main(["map", str(response), str(tmp_path / "m.html")]) == 0
    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    assert summary["features"] == 1 and summary["output"] == str(tmp_path / "m.html")
    (parcel,) = embedded_data(tmp_path / "m.html")
    assert parcel["geometry"] == item["geometry"] and captured.err == ""


def test_map_errors_are_one_line(tmp_path, capsys):
    response = write_response(tmp_path / "r.json", good_feature(), good_feature())
    assert cli.main(["map", str(response), str(tmp_path / "m.html")]) == 1
    err = capsys.readouterr().err
    assert err.startswith("regrid: Response has several parcels") and err.count("\n") == 1
    assert not (tmp_path / "m.html").exists()


def test_map_os_error_is_one_line(tmp_path, capsys):
    missing = tmp_path / "missing.json"
    assert cli.main(["map", str(missing), str(tmp_path / "m.html")]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    with pytest.raises(FileNotFoundError) as caught:
        missing.read_text(encoding="utf-8")
    expected = " ".join(str(caught.value).split())
    assert captured.err == f"regrid: {expected}\n"
    assert not (tmp_path / "m.html").exists()


@pytest.mark.parametrize(("index", "number"), [("0", "001"), ("1", "002")])
def test_map_replace_keeps_only_selected_candidate(tmp_path, capsys, index, number):
    response = write_response(
        tmp_path / "r.json", good_feature(parcelnumb="001"), good_feature(parcelnumb="002")
    )
    source = response.read_bytes()
    output = tmp_path / "m.html"
    argv = ["map", str(response), str(output)]
    stamp = "2026-11-19T00:00:00Z"
    assert cli.main([*argv, "--all-candidates", "--retrieved-at", stamp]) == 0
    assert json.loads(capsys.readouterr().out)["features"] == 2
    candidates = embedded_data(output)
    assert [item["label"] for item in candidates] == ["Candidate 1", "Candidate 2"]
    assert [dict(item["facts"])["Parcel number"] for item in candidates] == ["001", "002"]
    assert all(dict(item["facts"])["Retrieved"] == stamp for item in candidates)

    page = output.read_bytes()
    select = [*argv, "--feature", index]
    assert cli.main(select) == 1
    assert "exists" in capsys.readouterr().err
    assert output.read_bytes() == page
    assert cli.main([*select, "--replace"]) == 0
    assert json.loads(capsys.readouterr().out)["features"] == 1
    (selected,) = embedded_data(output)
    assert selected["label"] is None and dict(selected["facts"])["Parcel number"] == number
    assert response.read_bytes() == source


def test_regrid_fields_cli(capsys):
    assert cli.main(["fields", "explain", "owner", "zzz"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == {"found": [OWNER], "unknown": ["zzz"]}


def test_regrid_fields_search_cli(capsys):
    assert cli.main(["fields", "search", "ASSESSMENT"]) == 0
    matches = json.loads(capsys.readouterr().out)["matches"]
    assert [m["name"] for m in matches] == ASSESSMENT_HITS


@pytest.mark.parametrize(
    ("schema_name", "field_name", "search_term"),
    [
        ("parcel", "owner", "ownership"),
        ("zoning", "max_far", "setback"),
        ("building", "ed_max_height", "elevation"),
        ("address", "regrid_address_uuid", "usps"),
        ("enhanced_ownership", "eo_deedowner", "deed"),
    ],
)
def test_regrid_fields_cli_schemas(capsys, schema_name, field_name, search_term):
    assert cli.main(["fields", "--schema", schema_name, "explain", field_name]) == 0
    first = capsys.readouterr()
    assert first.err == ""
    payload = json.loads(first.out)
    assert [f["name"] for f in payload["found"]] == [field_name]
    assert payload["unknown"] == []

    assert cli.main(["fields", "explain", field_name, "--schema", schema_name]) == 0
    assert json.loads(capsys.readouterr().out) == payload

    assert cli.main(["fields", "--schema", schema_name, "search", search_term]) == 0
    hits = json.loads(capsys.readouterr().out)["matches"]
    assert hits and all("schema" not in h for h in hits)


def test_regrid_fields_cli_schema_all_and_invalid_schema(capsys):
    assert cli.main(["fields", "--schema", "all", "explain", "ll_uuid"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    found = json.loads(captured.out)["found"]
    assert [(f["name"], f["schema"]) for f in found] == [
        ("ll_uuid", "address"),
        ("ll_uuid", "enhanced_ownership"),
        ("ll_uuid", "parcel"),
    ]
    assert cli.main(["fields", "search", "zoning_code_link", "--schema", "all"]) == 0
    matches = json.loads(capsys.readouterr().out)["matches"]
    assert [(m["name"], m["schema"]) for m in matches] == [
        ("zoning_code_link", "parcel"),
        ("zoning_code_link", "zoning"),
    ]
    assert cli.main(["fields", "--schema", "unknown", "explain", "owner"]) == 2
    assert "invalid choice" in capsys.readouterr().err


def test_regrid_fields_cli_supports_zipimport_resource(tmp_path, monkeypatch, capsys):
    archive = tmp_path / "regrid.zip"
    archived = {**OWNER, "description": "Archived owner record"}
    zoning_entry = {
        "name": "max_far",
        "datatype": "double precision",
        "tier": None,
        "category": None,
        "description": "Archived FAR",
    }
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("data/parcel_fields.json", json.dumps({"fields": [archived]}))
        zf.writestr("data/zoning_fields.json", json.dumps({"fields": [zoning_entry]}))
        for name in ("building", "address", "enhanced_ownership"):
            zf.writestr(f"data/{name}_fields.json", json.dumps({"fields": []}))
    monkeypatch.setattr(cli, "files", lambda _pkg: zipfile.Path(archive))
    assert cli.main(["fields", "explain", "owner", "parcelnumb"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == {"found": [archived], "unknown": ["parcelnumb"]}
    assert cli.main(["fields", "search", "archived"]) == 0
    assert json.loads(capsys.readouterr().out) == {"matches": [archived]}
    assert cli.main(["fields", "--schema", "zoning", "explain", "max_far"]) == 0
    assert json.loads(capsys.readouterr().out) == {"found": [zoning_entry], "unknown": []}
    assert cli.main(["fields", "--schema", "all", "search", "archived"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "matches": [{"schema": "zoning", **zoning_entry}, {"schema": "parcel", **archived}]
    }

    incomplete = tmp_path / "incomplete.zip"
    with zipfile.ZipFile(incomplete, "w") as zf:
        zf.writestr("data/parcel_fields.json", json.dumps({"fields": [archived]}))
    monkeypatch.setattr(cli, "files", lambda _pkg: zipfile.Path(incomplete))
    assert cli.main(["fields", "--schema", "zoning", "explain", "max_far"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err.startswith("regrid: ")


def test_export_replace_changes_only_requested_output(tmp_path, capsys):
    item = good_feature(owner="First, LLC", zoning="R1")
    response = write_response(tmp_path / "r.json", item)
    table = tmp_path / "o.csv"
    geo = tmp_path / "o.geojson"
    argv = ["export", str(response), "--csv", str(table)]
    assert cli.main([*argv, "--geojson", str(geo), "--all-fields"]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["features"] == 1 and summary["geojson"] == str(geo)
    assert summary["csv"] == str(table) and "ll_gissqft" in summary["columns"]
    with table.open(encoding="utf-8-sig", newline="") as stream:
        (row,) = csv.DictReader(stream)
    assert list(row) == summary["columns"]
    assert row["owner"] == "First, LLC" and row["zoning"] == "R1"
    (feature,) = json.loads(geo.read_bytes())["features"]
    assert feature["geometry"] == item["geometry"] and feature["properties"]["zoning"] == "R1"

    original_csv, original_geo = table.read_bytes(), geo.read_bytes()
    write_response(response, good_feature(owner="Second, LLC", zoning="R2"))
    assert cli.main(argv) == 1
    assert "--replace" in capsys.readouterr().err
    assert table.read_bytes() == original_csv
    assert cli.main([*argv, "--replace"]) == 0
    replaced = json.loads(capsys.readouterr().out)
    assert replaced["geojson"] is None and geo.read_bytes() == original_geo
    with table.open(encoding="utf-8-sig", newline="") as stream:
        (row,) = csv.DictReader(stream)
    assert list(row) == replaced["columns"]
    assert row["owner"] == "Second, LLC" and "zoning" not in row


def test_export_requires_a_destination(tmp_path, capsys):
    response = write_response(tmp_path / "r.json", good_feature())
    assert cli.main(["export", str(response)]) == 1
    assert capsys.readouterr().err == "regrid: Choose --csv and/or --geojson\n"


@pytest.mark.parametrize("kind", ["csv", "geojson"])
@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity"])
def test_export_cli_non_finite_is_one_line(tmp_path, capsys, literal, kind):
    item = good_feature()
    item["properties"]["headline"] = float(literal)
    response = write_response(tmp_path / "r.json", item)
    out = tmp_path / f"o.{kind}"
    assert cli.main(["export", str(response), f"--{kind}", str(out)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "NaN or Infinity" in captured.err and captured.err.count("\n") == 1
    assert captured.err.startswith("regrid: ")
    assert not out.exists()


def test_map_excludes_subject_from_neighbour_layer(tmp_path, capsys):
    subject = good_feature(owner="Subject LLC")
    response = write_response(tmp_path / "r.json", subject)
    other = good_feature(owner="Nearby LLC")
    other["properties"]["ll_uuid"] = "00000000-0000-4000-8000-000000000002"
    neighbours = write_response(tmp_path / "n.json", subject, other)
    out = tmp_path / "m.html"
    assert cli.main(["map", str(response), str(out), "--neighbours", str(neighbours)]) == 0
    assert json.loads(capsys.readouterr().out)["neighbours"] == 1
    (parcel,) = embedded_data(out)
    (neighbour,) = embedded_data(out, "neighbour-data")
    assert dict(parcel["facts"])["Owner"] == "Subject LLC"
    assert dict(neighbour["facts"])["Owner"] == "Nearby LLC"


def _loop(tmp_path):
    (tmp_path / "a").symlink_to(tmp_path / "b")
    (tmp_path / "b").symlink_to(tmp_path / "a")
    return tmp_path / "a"


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privilege on Windows")
@pytest.mark.parametrize("command", ["map", "export"])
def test_symlink_loop_output_is_one_clean_line(tmp_path, capsys, command):
    response = write_response(tmp_path / "r.json", good_feature())
    loop = _loop(tmp_path)
    args = [command, str(response), str(loop)]
    if command == "export":
        args.insert(2, "--csv")
    assert cli.main(args) == 1
    err = capsys.readouterr().err
    assert err == "regrid: Path contains a symlink loop\n"


def test_map_onto_directory_is_one_clean_line(tmp_path, capsys):
    response = write_response(tmp_path / "r.json", good_feature())
    (tmp_path / "out").mkdir()
    assert cli.main(["map", str(response), str(tmp_path / "out"), "--replace"]) == 1
    assert capsys.readouterr().err == "regrid: Output path is a directory\n"


@pytest.mark.parametrize("flag", ["--csv", "--geojson"])
def test_export_rejects_empty_output_path(tmp_path, capsys, flag):
    response = write_response(tmp_path / "r.json", good_feature())
    assert cli.main(["export", str(response), flag, ""]) == 1
    assert capsys.readouterr().err == "regrid: Output path cannot be empty\n"


def test_export_rejects_empty_response_path(tmp_path, capsys):
    out = tmp_path / "o.csv"
    assert cli.main(["export", "", "--csv", str(out)]) == 1
    assert capsys.readouterr().err == "regrid: Response path cannot be empty\n"
    assert not out.exists()


def test_map_rejects_empty_path_options(tmp_path, capsys):
    response = write_response(tmp_path / "r.json", good_feature())
    out = tmp_path / "m.html"
    for argv in [
        ["map", "", str(out)],
        ["map", str(response), ""],
        ["map", str(response), str(out), "--neighbours", ""],
    ]:
        assert cli.main(argv) == 1
        err = capsys.readouterr().err
        assert "cannot be empty" in err and err.count("\n") == 1
        assert not out.exists()


def test_validate_query_offline_us_ca_and_files(tmp_path, capsys):
    assert cli.main(["validate-query", "--fields", '{"geoid":{"eq":"48113"}}']) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == {
        "valid": True,
        "country": "us",
        "paging": False,
        "validate_fields": False,
    }

    assert (
        cli.main(
            [
                "validate-query",
                "--fields",
                '{"geoid":{"eq":"4622"}}',
                "--country",
                "ca",
                "--options",
                '{"limit":5}',
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == {
        "valid": True,
        "country": "ca",
        "paging": False,
        "validate_fields": False,
    }

    fields_file = tmp_path / "fields.json"
    fields_file.write_text('{"geoid":{"eq":"48113"}}', encoding="utf-8")
    options_file = tmp_path / "options.json"
    options_file.write_text('{"limit":10,"return_geometry":true}', encoding="utf-8")
    assert (
        cli.main(
            [
                "validate-query",
                "--fields",
                f"@{fields_file}",
                "--options",
                f"@{options_file}",
                "--validate-fields",
                "--paging",
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == {
        "valid": True,
        "country": "us",
        "paging": True,
        "validate_fields": True,
    }


def test_validate_query_catalog_and_paging_rules(capsys):
    unknown = ["validate-query", "--fields", '{"nope_field":{"eq":"x"}}', "--validate-fields"]
    assert cli.main(unknown) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "regrid: Field is not queryable in the local catalog\n"

    assert cli.main([*unknown, "--allow-unknown-fields"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == {
        "valid": True,
        "country": "us",
        "paging": False,
        "validate_fields": True,
    }

    for extra in ([], ["--validate-fields"]):
        assert (
            cli.main(
                ["validate-query", "--fields", '{"yearbuilt":{"order":"ASC"}}', "--paging", *extra]
            )
            == 1
        )
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == "regrid: Query filters are incompatible with offset_id paging\n"


@pytest.mark.parametrize(
    ("fields", "options"),
    [
        ('{"geoid":{"eq":"48113"}}', '{"return_count":true}'),
        ('{"geoid":{"eq":"48113"}}', '{"return_parcels":false}'),
        ('{"geoid":{"eq":"48113"}}', '{"offset_id":0}'),
        ('{"yearbuilt":{"order":"ASC"}}', '{"offset_id":0}'),
    ],
)
def test_validate_query_paging_rejects_pager_option_conflicts(capsys, fields, options):
    argv = ["validate-query", "--fields", fields, "--options", options, "--paging"]
    assert cli.main(argv) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("regrid: ") and "paging" in captured.err
    assert "requests made" not in captured.err


@pytest.mark.parametrize(
    "argv",
    [
        ["validate-query", "--fields", "not-json"],
        ["validate-query", "--fields", "[]"],
        ["validate-query", "--fields", "@/does/not/exist.json"],
        ["validate-query", "--fields", "{}"],
        ["validate-query", "--fields", '{"geoid":{"eq":"48113"}}', "--options", "bad"],
        ["validate-query", "--fields", '{"geoid":{"eq":"48113"}}', "--options", '{"bad":1}'],
        ["validate-query", "--fields", '{"geoid":{"eq":"48113"}}', "--options", '{"limit":5000}'],
        ["validate-query", "--fields", '{"geoid":{"eq":"48113"}}', "--options", '{"country":"ca"}'],
        ["validate-query", "--fields", '{"geoid":{"eq":"48113"}}', "--options", '{"max_limit":5}'],
        ["validate-query", "--fields", '{"geoid":{"eq":"48113"}}', "--options", '{"paging":false}'],
        ["validate-query", "--fields", '{"geoid":{"eq":"48113"}}', "--options", '{"fields":{}}'],
    ],
)
def test_validate_query_rejects_invalid_inputs_cleanly(argv, capsys):
    assert cli.main(argv) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("regrid: ") and captured.err.count("\n") == 1
    assert "requests made" not in captured.err


def test_merge_deduplicates_and_respects_replace(tmp_path, capsys):
    f1 = {**good_feature(parcelnumb="001"), "id": 1}
    f2 = {**good_feature(parcelnumb="002"), "id": 2}
    f3 = {**good_feature(parcelnumb="003"), "id": 3}
    p1 = tmp_path / "page1.json"
    p2 = tmp_path / "page2.json"
    p1.write_text(
        json.dumps(
            {
                "parcels": {"type": "FeatureCollection", "features": [f1, f2]},
                "buildings": {"type": "FeatureCollection", "features": [{"id": "b1"}]},
            }
        ),
        encoding="utf-8",
    )
    p2.write_text(
        json.dumps(
            {
                "parcels": {"type": "FeatureCollection", "features": [f2, f3]},
                "buildings": {
                    "type": "FeatureCollection",
                    "features": [{"id": "b1"}, {"id": "b2"}],
                },
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "merged.json"
    assert cli.main(["merge", str(p1), str(p2), "--output", str(out)]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == {
        "output": str(out),
        "inputs": 2,
        "features": 3,
        "duplicates_dropped": 1,
    }
    merged = json.loads(out.read_text(encoding="utf-8"))
    assert [f["id"] for f in merged["parcels"]["features"]] == [1, 2, 3]
    assert [b["id"] for b in merged["buildings"]["features"]] == ["b1", "b2"]

    original = out.read_bytes()
    assert cli.main(["merge", str(p1), "--output", str(out)]) == 1
    err = capsys.readouterr().err
    assert "--replace" in err and err.count("\n") == 1 and "requests made" not in err
    assert out.read_bytes() == original

    assert cli.main(["merge", str(p1), "--output", str(out), "--replace"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out)["features"] == 2


def test_merge_errors_are_one_clean_line(tmp_path, capsys):
    p1 = write_response(tmp_path / "p1.json", {**good_feature(), "id": 1})
    bad = tmp_path / "bad.json"
    bad.write_text("not-json", encoding="utf-8")
    out_dir = tmp_path / "dir"
    out_dir.mkdir()
    missing = tmp_path / "missing.json"
    out = tmp_path / "out.json"

    for argv in [
        ["merge", str(p1), "--output", str(p1), "--replace"],
        ["merge", str(missing), "--output", str(out)],
        ["merge", str(bad), "--output", str(out)],
        ["merge", "", "--output", str(out)],
        ["merge", str(p1), "--output", ""],
        ["merge", str(p1), "--output", str(out_dir), "--replace"],
    ]:
        assert cli.main(argv) == 1
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err.startswith("regrid: ") and captured.err.count("\n") == 1
        assert "requests made" not in captured.err
        assert not out.exists()
