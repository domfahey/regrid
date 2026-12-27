"""E2E: file-producing, offline, and public-endpoint CLI commands over local verified TLS."""

import csv
import json
import subprocess
import sys
import time

import pytest
from e2e_support import e2e_env, run_cli, run_cli_offline
from map_fixtures import feature, good_feature, square, write_response

from regrid import schema_check

pytestmark = pytest.mark.e2e

TOKEN = "secret-token"
ADDRESS = "/api/v2/parcels/address"
POINT = "/api/v2/parcels/point"
COLLECTION = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "properties": {
                "path": "/us/nj/camden",
                "county": "Camden",
                "state": "NJ",
                "last_refresh": "2026-09-01",
                "assessor_data_date": "2026-08-15",
                "usps_data_date": None,
            },
        }
    ],
}
# The real /verse body wraps the collection under a top-level "verse" key.
VERSE = {"verse": COLLECTION}


def good_response(uuid="00000000-0000-4000-8000-000000000001", **fields):
    item = good_feature(lat="39.9005", lon="-75.0295", **fields)
    item["properties"]["ll_uuid"] = uuid
    return {"parcels": {"type": "FeatureCollection", "features": [item]}}


def no_token(result):
    assert TOKEN.encode() not in result.stdout + result.stderr


def requests_made(result):
    line = [ln for ln in result.stderr.decode().splitlines() if "requests made" in ln]
    assert len(line) == 1, result.stderr
    return int(line[0].rsplit(" ", 1)[1])


@pytest.fixture
def server(regrid_server):
    regrid_server.route(ADDRESS, json=good_response())
    return regrid_server


def test_address_map_one_request(server, tmp_path):
    out = tmp_path / "map.html"
    result = run_cli(server, "address-map", "12 Example Ave", str(out), cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    no_token(result)
    assert requests_made(result) == 1
    page = out.read_text()
    assert "leaflet" in page.lower() and "12 Example Ave" in page
    assert TOKEN not in page
    saved = json.loads((tmp_path / "map.json").read_text())
    assert saved["parcels"]["features"][0]["properties"]["ll_uuid"].endswith("01")
    assert json.loads(result.stdout)["response"].endswith("map.json")
    (req,) = server.requests
    assert (req.method, req.path) == ("GET", ADDRESS)
    assert req.params["query"] == ["12 Example Ave"]
    assert req.params["limit"] == ["1"] and "token" not in req.params
    assert req.headers["x-regrid-token"] == TOKEN
    assert "path" not in req.params
    assert not (tmp_path / "map.neighbours.json").exists()


def test_address_map_options_and_replace(server, tmp_path):
    out, saved = tmp_path / "m.html", tmp_path / "resp.json"
    args = ["address-map", "12 Example Ave", str(out), "--save-response", str(saved)]
    result = run_cli(
        server, *args, "--path", "/us/nj/camden", "--retrieved-at", "2026-01-02T03:04:05Z"
    )
    assert result.returncode == 0, result.stderr
    assert "2026-01-02T03:04:05Z" in out.read_text()
    assert saved.exists() and not (tmp_path / "m.json").exists()
    assert server.requests[0].params["path"] == ["/us/nj/camden"]
    before = out.read_bytes()
    refused = run_cli(server, *args)
    assert refused.returncode != 0 and requests_made(refused) == 0
    assert b"--replace" in refused.stderr and len(server.requests) == 1
    assert out.read_bytes() == before
    again = run_cli(server, *args, "--replace")
    assert again.returncode == 0 and requests_made(again) == 1
    assert len(server.requests) == 2


def test_address_map_neighbours(server, tmp_path):
    other = good_response("00000000-0000-4000-8000-000000000002")
    server.route(POINT, json=other)
    out = tmp_path / "n.html"
    result = run_cli(server, "address-map", "12 Example Ave", str(out), "--neighbours")
    assert result.returncode == 0, result.stderr
    no_token(result)
    assert requests_made(result) == 2
    assert [r.path for r in server.requests] == [ADDRESS, POINT]
    near = server.requests[1]
    assert near.params["radius"] == ["100"] and near.params["limit"] == ["25"]
    assert near.params["lat"] == ["39.9005"] and near.params["lon"] == ["-75.0295"]
    assert "token" not in near.params and near.headers["x-regrid-token"] == TOKEN
    neighbours = tmp_path / "n.neighbours.json"
    assert neighbours.exists()
    assert json.loads(result.stdout)["neighbours_response"].endswith("n.neighbours.json")
    assert TOKEN not in out.read_text()


def test_map_offline_zero_requests(tmp_path):
    response = write_response(tmp_path / "r.json", good_feature())
    out = tmp_path / "o.html"
    result = run_cli_offline("map", str(response), str(out), "--retrieved-at", "2026-01-02")
    assert result.returncode == 0, result.stderr
    assert "requests made" not in result.stderr.decode()
    assert "leaflet" in out.read_text().lower()
    assert json.loads(result.stdout)["output"].endswith("o.html")
    assert "area mismatch" not in result.stdout.decode() + result.stderr.decode()
    refused = run_cli_offline("map", str(response), str(out))
    assert refused.returncode != 0 and b"--replace" in refused.stderr


def test_map_area_mismatch_warning(tmp_path):
    response = write_response(tmp_path / "r.json", feature(square(), ll_gissqft=999999))
    out = tmp_path / "o.html"
    result = run_cli_offline("map", str(response), str(out))
    assert result.returncode == 0, result.stderr
    assert "area mismatch" in result.stdout.decode() + result.stderr.decode()
    assert "area mismatch" in out.read_text()


def test_export_csv_geojson_all_fields_and_formula(tmp_path):
    item = good_feature(owner="=HYPERLINK(1)", parcelnumb="09-1", extra_field="zzz")
    response = write_response(tmp_path / "r.json", item)
    csv_path, geo = tmp_path / "o.csv", tmp_path / "o.geojson"
    cmd = [str(response)]
    result = run_cli_offline(
        "export", *cmd, "--csv", str(csv_path), "--geojson", str(geo), "--all-fields"
    )
    assert result.returncode == 0, result.stderr
    assert b"requests made" not in result.stderr
    rows = list(csv.DictReader(csv_path.open(newline="")))
    assert len(rows) == 1
    assert rows[0]["owner"] == "'=HYPERLINK(1)"
    assert rows[0]["extra_field"] == "zzz"
    collection = json.loads(geo.read_text())
    assert collection["type"] == "FeatureCollection"
    assert collection["features"][0]["geometry"]["type"] == "Polygon"
    plain = tmp_path / "p.csv"
    assert run_cli_offline("export", *cmd, "--csv", str(plain)).returncode == 0
    assert "extra_field" not in plain.read_text().splitlines()[0]
    again = run_cli_offline("export", *cmd, "--csv", str(plain))
    assert again.returncode != 0 and b"--replace" in again.stderr
    assert run_cli_offline("export", *cmd, "--csv", str(plain), "--replace").returncode == 0


def test_fields_explain_and_search_offline():
    explain = run_cli_offline("fields", "explain", "owner", "parcelnumb")
    assert explain.returncode == 0, explain.stderr
    assert "requests made" not in explain.stderr.decode()
    data = json.loads(explain.stdout)
    assert [f["name"] for f in data["found"]] == ["owner", "parcelnumb"]
    assert data["found"][0]["queryable"] is True
    assert data["found"][0]["standardized"] == "some"
    assert data["found"][1]["preferred_alternatives"] == ["ll_uuid"]
    search = run_cli_offline("fields", "search", "owner")
    assert search.returncode == 0, search.stderr
    assert "owner" in search.stdout.decode()
    assert "requests made" not in search.stderr.decode()
    zoning = run_cli_offline("fields", "--schema", "zoning", "explain", "max_far")
    assert zoning.returncode == 0, zoning.stderr
    assert "requests made" not in zoning.stderr.decode()
    assert [f["name"] for f in json.loads(zoning.stdout)["found"]] == ["max_far"]
    building = run_cli_offline("fields", "explain", "ed_max_height", "--schema", "building")
    assert building.returncode == 0, building.stderr
    assert [f["name"] for f in json.loads(building.stdout)["found"]] == ["ed_max_height"]
    combined = run_cli_offline("fields", "--schema", "all", "explain", "ll_uuid")
    assert combined.returncode == 0, combined.stderr
    assert "requests made" not in combined.stderr.decode()
    assert [f["schema"] for f in json.loads(combined.stdout)["found"]] == [
        "address",
        "enhanced_ownership",
        "parcel",
    ]


@pytest.mark.parametrize(
    "response",
    [VERSE, {**COLLECTION, "verse": None}, {**COLLECTION["features"][0], "features": None}],
    ids=["wrapped", "null-wrapper", "null-sibling"],
)
def test_freshness_cache_lifecycle(regrid_server, tmp_path, response):
    regrid_server.route("/api/v2/verse", json=response)
    cache = tmp_path / "sub" / "verse.json"
    cache.parent.mkdir()
    args = ["--path", "/us/nj/camden", "--cache", str(cache)]
    first = run_cli(regrid_server, "freshness", *args)
    assert first.returncode == 0, first.stderr
    no_token(first)
    assert requests_made(first) == 1
    data = json.loads(first.stdout)
    assert data["cache"] == "miss" and data["last_refresh"] == "2026-09-01"
    req = regrid_server.requests[0]
    assert (req.method, req.path) == ("GET", "/api/v2/verse")
    assert req.params == {"return_geometry": ["false"]} and req.headers["x-regrid-token"] == TOKEN
    second = run_cli(regrid_server, "freshness", *args)
    assert requests_made(second) == 0 and json.loads(second.stdout)["cache"] == "hit"
    assert len(regrid_server.requests) == 1
    third = run_cli(regrid_server, "freshness", *args, "--refresh")
    assert requests_made(third) == 1 and json.loads(third.stdout)["cache"] == "miss"
    assert len(regrid_server.requests) == 2
    no_token(second)
    no_token(third)


@pytest.mark.parametrize("refresh", [False, True])
def test_freshness_explicit_cache_preserves_saved_parcel_response(regrid_server, tmp_path, refresh):
    regrid_server.route("/api/v2/verse", json=VERSE)
    cache = tmp_path / "saved-parcels.json"
    original = json.dumps(good_response(owner="private-saved-owner")).encode()
    cache.write_bytes(original)
    args = ["freshness", "--path", "/us/nj/camden", "--cache", str(cache)]
    result = run_cli(regrid_server, *args, *(["--refresh"] if refresh else []))
    assert result.returncode == 0, result.stderr
    assert requests_made(result) == len(regrid_server.requests) == 1
    assert cache.read_bytes() == original and list(tmp_path.iterdir()) == [cache]
    assert json.loads(result.stdout)["cache"] == "miss"
    assert result.stderr.decode().splitlines() == [
        "regrid: warning: --cache file is not a verse cache; not overwritten",
        "regrid: requests made: 1",
    ]
    assert b"private-saved-owner" not in result.stdout + result.stderr
    no_token(result)


@pytest.mark.parametrize(
    "malformed",
    [{"message": "private-verse-detail"}, {"verse": {"features": "private-verse-detail"}}],
)
def test_freshness_malformed_refresh_preserves_cache_and_next_hit(
    regrid_server, tmp_path, malformed
):
    regrid_server.route("/api/v2/verse", json=VERSE)
    cache = tmp_path / "verse.json"
    args = ["freshness", "--path", "/us/nj/camden", "--cache", str(cache)]
    first = run_cli(regrid_server, *args)
    assert first.returncode == 0, first.stderr
    assert requests_made(first) == 1
    original = cache.read_bytes()

    regrid_server.route("/api/v2/verse", status=200, json=malformed)
    failed = run_cli(regrid_server, *args, "--refresh")
    assert failed.returncode == 1 and failed.stdout == b""
    assert requests_made(failed) == 1 and len(regrid_server.requests) == 2
    assert cache.read_bytes() == original and list(tmp_path.iterdir()) == [cache]
    assert failed.stderr.decode().splitlines() == [
        "regrid: requests made: 1",
        "regrid: Invalid verse response",
    ]

    hit = run_cli(regrid_server, *args)
    assert hit.returncode == 0, hit.stderr
    assert requests_made(hit) == 0 and len(regrid_server.requests) == 2
    assert json.loads(hit.stdout)["cache"] == "hit"
    assert json.loads(hit.stdout)["last_refresh"] == "2026-09-01"
    assert cache.read_bytes() == original
    for result in (first, failed, hit):
        no_token(result)
        assert b"private-verse-detail" not in result.stdout + result.stderr


@pytest.mark.parametrize("name", ["parcel", "building", "address", "enhanced_ownership", "zoning"])
def test_schema_every_name_is_public(regrid_server, name):
    regrid_server.route(f"/api/v2/schemas/{name}", json={"schema": name})
    result = run_cli(regrid_server, "schema", name, token=None)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"schema": name}
    assert requests_made(result) == 1
    (req,) = regrid_server.requests
    assert (req.method, req.path) == ("GET", f"/api/v2/schemas/{name}")
    assert (
        "token" not in req.params
        and "x-regrid-token" not in req.headers
        and "authorization" not in req.headers
    )
    with_token = run_cli(regrid_server, "schema", name)
    assert with_token.returncode == 0
    for sent in regrid_server.requests:
        assert "token" not in sent.params and TOKEN not in str(sent.headers)
    no_token(with_token)


def test_schema_premium_only_option(regrid_server):
    result = run_cli(regrid_server, "schema", "parcel", "--options", '{"premium_only":true}')
    assert result.returncode == 0, result.stderr
    (req,) = regrid_server.requests
    assert req.path == "/api/v2/schemas/parcel"
    assert req.params == {"premium_only": ["true"]}


def test_usage_and_detailed(regrid_server):
    result = run_cli(regrid_server, "usage")
    assert result.returncode == 0, result.stderr
    no_token(result)
    assert requests_made(result) == 1
    assert json.loads(result.stdout) == {"usage": {"requests": 1, "quota": 1000}}
    req = regrid_server.requests[0]
    assert (req.method, req.path) == ("GET", "/api/v2/usage")
    assert req.params == {} and req.headers["x-regrid-token"] == TOKEN
    regrid_server.route("/api/v2/usage/detailed", json={"detail": [1]})
    detailed = run_cli(
        regrid_server,
        "usage",
        "--detailed",
        "--options",
        '{"begin_date":"2026-01-01","end_date":"2026-01-31"}',
    )
    assert detailed.returncode == 0, detailed.stderr
    no_token(detailed)
    assert json.loads(detailed.stdout) == {"detail": [1]}
    req = regrid_server.requests[1]
    assert req.path == "/api/v2/usage/detailed"
    assert req.params == {
        "begin_date": ["2026-01-01"],
        "end_date": ["2026-01-31"],
    }
    assert req.headers["x-regrid-token"] == TOKEN


def test_verse_raw(regrid_server):
    regrid_server.route("/api/v2/verse", json=VERSE)
    result = run_cli(regrid_server, "verse", "--options", '{"return_geometry":false}')
    assert result.returncode == 0, result.stderr
    no_token(result)
    assert requests_made(result) == 1
    assert json.loads(result.stdout) == VERSE
    req = regrid_server.requests[0]
    assert (req.method, req.path) == ("GET", "/api/v2/verse")
    assert req.params == {"return_geometry": ["false"]} and req.headers["x-regrid-token"] == TOKEN


def _multi_response(tmp_path):
    first = good_feature()
    second = good_feature()
    second["properties"]["headline"] = "99 Second St"
    second["properties"]["ll_uuid"] = "00000000-0000-4000-8000-000000000002"
    return write_response(tmp_path / "multi.json", first, second)


def test_map_multi_feature_selection(tmp_path):
    response = _multi_response(tmp_path)
    bare = run_cli_offline("map", str(response), str(tmp_path / "bare.html"))
    assert bare.returncode == 1 and b"--feature or --all-candidates" in bare.stderr
    assert not (tmp_path / "bare.html").exists()

    one = tmp_path / "one.html"
    one_run = run_cli_offline("map", str(response), str(one), "--feature", "1")
    assert one_run.returncode == 0, one_run.stderr
    page = one.read_text()
    assert "99 Second St" in page and "12 Example Ave" not in page
    assert "Candidate 1" not in page

    many = tmp_path / "many.html"
    many_run = run_cli_offline("map", str(response), str(many), "--all-candidates")
    assert many_run.returncode == 0, many_run.stderr
    page = many.read_text()
    assert "Candidate 1" in page and "Candidate 2" in page
    assert "99 Second St" in page and "12 Example Ave" in page

    both = tmp_path / "both.html"
    both_run = run_cli_offline(
        "map", str(response), str(both), "--feature", "1", "--all-candidates"
    )
    assert both_run.returncode == 1 and b"not both" in both_run.stderr
    assert not both.exists()
    out_of_range = run_cli_offline("map", str(response), str(both), "--feature", "5")
    assert out_of_range.returncode == 1 and b"between 0 and 1" in out_of_range.stderr
    for run in (bare, one_run, many_run, both_run, out_of_range):
        assert b"requests made" not in run.stderr


def test_fields_unknown_and_no_match_offline():
    unknown = run_cli_offline("fields", "explain", "owner", "no_such_field")
    assert unknown.returncode == 0, unknown.stderr
    data = json.loads(unknown.stdout)
    assert data["unknown"] == ["no_such_field"]
    assert [f["name"] for f in data["found"]] == ["owner"]
    empty = run_cli_offline("fields", "search", "zzzqqqxxx")
    assert empty.returncode == 0, empty.stderr
    assert json.loads(empty.stdout) == {"matches": []}
    for run in (unknown, empty):
        assert b"requests made" not in run.stderr


def test_freshness_max_age_days_refetches_old_cache(regrid_server, tmp_path):
    regrid_server.route("/api/v2/verse", json=VERSE)
    cache = tmp_path / "verse.json"
    args = ["--path", "/us/nj/camden", "--cache", str(cache)]
    assert run_cli(regrid_server, "freshness", *args).returncode == 0
    assert len(regrid_server.requests) == 1
    fresh = run_cli(regrid_server, "freshness", *args, "--max-age-days", "5")
    assert requests_made(fresh) == 0 and json.loads(fresh.stdout)["cache"] == "hit"
    document = json.loads(cache.read_text())
    document["retrieved_at"] = time.strftime(
        "%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 10 * 86400)
    )
    cache.write_text(json.dumps(document))
    stale = run_cli(regrid_server, "freshness", *args, "--max-age-days", "5")
    assert stale.returncode == 0, stale.stderr
    assert requests_made(stale) == 1
    assert json.loads(stale.stdout)["cache"] == "miss"
    assert "cached verse is older than 5 days; refetching" in stale.stderr.decode()
    assert len(regrid_server.requests) == 2
    kept = run_cli(regrid_server, "freshness", *args, "--max-age-days", "30")
    assert requests_made(kept) == 0 and len(regrid_server.requests) == 2
    no_token(stale)


def test_map_offline_neighbours_file(tmp_path):
    subject = write_response(tmp_path / "r.json", good_feature())
    other = good_feature()
    other["properties"]["headline"] = "77 Neighbour Rd"
    other["properties"]["ll_uuid"] = "00000000-0000-4000-8000-000000000009"
    neighbours = write_response(tmp_path / "n.json", other)
    plain = tmp_path / "plain.html"
    assert run_cli_offline("map", str(subject), str(plain)).returncode == 0
    assert "77 Neighbour Rd" not in plain.read_text()
    out = tmp_path / "o.html"
    result = run_cli_offline("map", str(subject), str(out), "--neighbours", str(neighbours))
    assert result.returncode == 0, result.stderr
    assert b"requests made" not in result.stderr
    assert json.loads(result.stdout)["neighbours"] == 1
    assert "77 Neighbour Rd" in out.read_text()


def test_validate_query_offline(tmp_path):
    valid = run_cli_offline(
        "validate-query",
        "--fields",
        '{"geoid":{"eq":"48113"}}',
        "--options",
        '{"limit":5}',
    )
    assert valid.returncode == 0, valid.stderr
    assert b"requests made" not in valid.stderr
    assert json.loads(valid.stdout) == {
        "valid": True,
        "country": "us",
        "paging": False,
        "validate_fields": False,
    }

    fields_file = tmp_path / "fields.json"
    fields_file.write_text('{"geoid":{"eq":"48113"}}', encoding="utf-8")
    checked = run_cli_offline(
        "validate-query",
        "--fields",
        f"@{fields_file}",
        "--validate-fields",
        "--paging",
    )
    assert checked.returncode == 0, checked.stderr
    assert json.loads(checked.stdout) == {
        "valid": True,
        "country": "us",
        "paging": True,
        "validate_fields": True,
    }

    bad_paging = run_cli_offline(
        "validate-query",
        "--fields",
        '{"yearbuilt":{"order":"ASC"}}',
        "--paging",
    )
    assert bad_paging.returncode == 1
    assert b"offset_id paging" in bad_paging.stderr
    assert b"requests made" not in bad_paging.stderr

    unknown = run_cli_offline(
        "validate-query",
        "--fields",
        '{"nope_field":{"eq":"x"}}',
        "--validate-fields",
    )
    assert unknown.returncode == 1 and b"requests made" not in unknown.stderr
    allowed = run_cli_offline(
        "validate-query",
        "--fields",
        '{"nope_field":{"eq":"x"}}',
        "--validate-fields",
        "--allow-unknown-fields",
    )
    assert allowed.returncode == 0, allowed.stderr


def test_merge_offline(tmp_path):
    p1 = tmp_path / "page1.json"
    p1.write_text(
        json.dumps(
            {
                "parcels": {
                    "type": "FeatureCollection",
                    "features": [
                        {**good_feature(parcelnumb="001"), "id": 1},
                        {**good_feature(parcelnumb="002"), "id": 2},
                    ],
                }
            }
        ),
        encoding="utf-8",
    )
    p2 = tmp_path / "page2.json"
    p2.write_text(
        json.dumps(
            {
                "parcels": {
                    "type": "FeatureCollection",
                    "features": [
                        {**good_feature(parcelnumb="002"), "id": 2},
                        {**good_feature(parcelnumb="003"), "id": 3},
                    ],
                }
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "merged.json"
    result = run_cli_offline("merge", str(p1), str(p2), "--output", str(out))
    assert result.returncode == 0, result.stderr
    assert b"requests made" not in result.stderr
    assert json.loads(result.stdout) == {
        "output": str(out),
        "inputs": 2,
        "features": 3,
        "duplicates_dropped": 1,
    }
    merged = json.loads(out.read_text(encoding="utf-8"))
    assert [f["id"] for f in merged["parcels"]["features"]] == [1, 2, 3]

    refused = run_cli_offline("merge", str(p1), "--output", str(out))
    assert refused.returncode == 1
    assert b"--replace" in refused.stderr and b"requests made" not in refused.stderr

    replaced = run_cli_offline("merge", str(p1), "--output", str(out), "--replace")
    assert replaced.returncode == 0, replaced.stderr
    assert json.loads(replaced.stdout)["features"] == 2


def test_schema_check_module_e2e_zero_token_pass_and_drift(regrid_server, tmp_path):
    for name in schema_check.SCHEMA_NAMES:
        defs = {
            field: {"type": datatype}
            for field, datatype in schema_check.expected_datatypes(name).items()
        }
        regrid_server.route(f"/api/v2/schemas/{name}", json={"schema": defs})

    env = e2e_env(regrid_server.cert, tmp_path, token=TOKEN)
    cmd = [sys.executable, "-m", "regrid.schema_check", "--base-url", regrid_server.api]
    passed = subprocess.run(cmd, env=env, capture_output=True, timeout=20)
    assert passed.returncode == 0, passed.stderr
    assert passed.stderr == b""
    no_token(passed)
    assert len(regrid_server.requests) == 5
    assert [req.path for req in regrid_server.requests] == [
        f"/api/v2/schemas/{name}" for name in schema_check.SCHEMA_NAMES
    ]
    for req in regrid_server.requests:
        assert req.method == "GET"
        assert "x-regrid-token" not in req.headers
        assert "authorization" not in req.headers
        assert "token" not in req.params
    assert passed.stdout.decode().splitlines() == [
        f"PASS {name}: {len(schema_check.expected_datatypes(name))} definitions; "
        "0 missing, 0 extra, 0 type differences"
        for name in schema_check.SCHEMA_NAMES
    ]

    zoning_defs = {
        field: {"type": datatype}
        for field, datatype in schema_check.expected_datatypes("zoning").items()
    }
    dropped = next(iter(zoning_defs))
    del zoning_defs[dropped]
    zoning_defs["secret_upstream_col"] = {"type": "text"}
    regrid_server.route("/api/v2/schemas/zoning", json={"schema": zoning_defs})

    drifted = subprocess.run(cmd, env=env, capture_output=True, timeout=20)
    assert drifted.returncode == 1
    assert drifted.stderr == b""
    no_token(drifted)
    drift_out = drifted.stdout.decode()
    assert dropped not in drift_out
    assert "secret_upstream_col" not in drift_out
    lines = drift_out.splitlines()
    assert (
        f"DRIFT zoning: {len(zoning_defs)} definitions; 1 missing, 1 extra, 0 type differences"
        in lines
    )
    assert sum(line.startswith("PASS ") for line in lines) == 4
