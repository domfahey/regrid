import datetime
import itertools
import json
import logging
import math
import runpy
import sys
from types import SimpleNamespace

import httpx
import pytest
from http_fixtures import INCOMPARABLE_USAGE, response_transport, usage

from regrid import RegridClient, live_full

TOKEN = "private-token"
UUID = "123e4567-e89b-42d3-a456-426614174000"
PATH = "/us/nj/private-county/private-city/private-parcel"
COUNTY = "/us/nj/private-county"
LAT, LON = "39.123456", "-75.654321"
PRIVATE = (
    TOKEN,
    "private-address",
    UUID,
    "private-parcel",
    "private-city",
    "private-county",
    "private-apn",
    "private-owner",
    "123456",
    "654321",
    "34007",
)

SUBJECT = {
    "id": 100,
    "type": "Feature",
    "geometry": {"type": "Polygon", "coordinates": [[[-75.65, 39.12]]]},
    "properties": {
        "ll_uuid": UUID,
        "path": PATH,
        "fields": {
            "parcelnumb": "private-apn",
            "owner": "private-owner",
            "lat": LAT,
            "lon": LON,
            "geoid": "34007",
        },
    },
}


DETAILED_USAGE = {
    "usage": {
        "cycle_dates": {"begin": 1, "end": 2},
        "cycle_usage": [
            {"country": "us", "service": "parcels", "requests": 3, "parcels": 7, "area": 12}
        ],
        "date_range": {"begin_ts": 1, "begin": "a", "end": "b", "total": []},
    }
}


def collection(*ids, geometry=True):
    features = []
    for feature_id in ids:
        feature = {"id": feature_id, "type": "Feature", "properties": {"ll_uuid": UUID}}
        if geometry:
            feature["geometry"] = {"type": "Point", "coordinates": [0, 0]}
        features.append(feature)
    return {"parcels": {"type": "FeatureCollection", "features": features}}


class Server:
    def __init__(self, overrides=None):
        self.requests = []
        self.overrides = overrides or {}
        self.usage_calls = 0

    def __call__(self, request):
        self.requests.append(request)
        route = (request.method, request.url.path.removeprefix("/api/v2"))
        if route in self.overrides:
            override = self.overrides[route]
            return override(request) if callable(override) else override
        return self.respond(request, route)

    def respond(self, request, route):
        params = request.url.params
        _method, path = route
        if request.url.host in ("tiles.regrid.com", "tiles.staging.example"):
            if path == "/api/v1/parcels":
                if params.get("format") == "mvt":
                    return httpx.Response(200, json={"tiles": ["https://tiles.regrid.com/{z}.mvt"]})
                template = "https://" + request.url.host + "/api/v1/parcels/{z}/{x}/{y}.json"
                return httpx.Response(200, json={"tiles": ["x"], "grid": template})
            if path.endswith(".mvt"):
                return httpx.Response(200, content=b"tile-bytes")
            return httpx.Response(200, json={"grid": [" "], "keys": [""], "data": {}})
        if request.headers.get("x-regrid-token") == live_full.BAD_TOKEN:
            return httpx.Response(401, text="bad")
        if path.startswith("/schemas/"):
            if path.endswith("/parcel"):
                return httpx.Response(200, json={"schema": {"parcelnumb": {"type": "text"}}})
            return httpx.Response(200, json={"schema": {"a": {"type": "text"}, "b": {}}})
        if path == "/usage":
            self.usage_calls += 1
            return httpx.Response(200, json=usage(10 * self.usage_calls))
        if path == "/usage/detailed":
            return httpx.Response(200, json=DETAILED_USAGE)
        if path == "/verse":
            # Live shape (verified 2026-11-19): {"verse": FeatureCollection}.
            features = [
                {"type": "Feature", "properties": {"path": "/us/pa/elsewhere"}},
                {"type": "Feature", "properties": {"path": COUNTY + "/"}},
            ]
            body = {"verse": {"type": "FeatureCollection", "features": features}}
            return httpx.Response(200, json=body)
        if path == "/parcels/address":
            return httpx.Response(
                200, json={"parcels": {"type": "FeatureCollection", "features": [SUBJECT]}}
            )
        if path == "/parcels/point" and params.get("radius") == "50":
            if params.get("offset_id") == "0":
                return httpx.Response(200, json=collection(5, 7))
            return httpx.Response(200, json=collection(9, 11))
        if path == "/parcels/typeahead":
            return httpx.Response(
                200, json={"parcel_centroids": {"type": "FeatureCollection", "features": [{}, {}]}}
            )
        return httpx.Response(200, json=collection(100))


def run_full(server, **kwargs):
    transport = httpx.MockTransport(server)
    bad = RegridClient(live_full.BAD_TOKEN, transport=transport, max_limit=2, default_limit=1)
    with RegridClient(TOKEN, transport=transport, max_limit=2, default_limit=1) as client:
        status = live_full.run(client, "private-address", bad_client=bad, **kwargs)
    bad.close()
    return status


def lines(capsys):
    output = capsys.readouterr()
    assert output.err == ""
    for secret in PRIVATE:
        assert secret not in output.out
    return output.out.splitlines()


# The default plan ends with an invalid-token probe and a real usage check.
EXPECTED_ROUTES = [
    ("GET", "/api/v2/schemas/parcel"),
    ("GET", "/api/v2/schemas/building"),
    ("GET", "/api/v2/schemas/address"),
    ("GET", "/api/v2/schemas/enhanced_ownership"),
    ("GET", "/api/v2/schemas/zoning"),
    ("GET", "/api/v2/usage"),
    ("GET", "/api/v2/parcels/address"),
    ("GET", f"/api/v2/parcels/{UUID}"),
    ("GET", "/api/v2/parcels/path"),
    ("GET", "/api/v2/parcels/apn"),
    ("GET", "/api/v2/parcels/owner"),
    ("GET", "/api/v2/parcels/point"),
    ("POST", "/api/v2/parcels/point"),
    ("GET", "/api/v2/parcels/area"),
    ("POST", "/api/v2/parcels/area"),
    ("GET", "/api/v2/parcels/query"),
    ("GET", "/api/v2/parcels/point"),
    ("GET", "/api/v2/parcels/point"),
    ("GET", "/api/v2/verse"),
    ("GET", "/api/v2/usage/detailed"),
    ("GET", "/api/v1/parcels"),
    ("GET", "/api/v1/parcels/16/18995/25017.mvt"),
    ("GET", "/api/v1/parcels"),
    ("GET", "/api/v1/parcels/16/18995/25017.json"),
    ("GET", "/api/v2/usage"),
    ("GET", "/api/v2/usage"),
]


def routes(server):
    return [(r.method, r.url.path) for r in server.requests]


def test_missing_configuration_makes_no_requests(monkeypatch, capsys):
    monkeypatch.delenv("REGRID_TOKEN", raising=False)
    monkeypatch.setattr(live_full, "RegridClient", lambda *a, **kw: pytest.fail("client"))
    assert live_full.main() == 2
    assert "NOT RUN" in capsys.readouterr().out


def test_default_plan_routes_authentication_and_usage(monkeypatch, capsys):
    class LeapDay(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz is datetime.UTC
            return cls(2024, 2, 29, 23, 59, 59, tzinfo=tz)

    monkeypatch.setattr(live_full, "datetime", SimpleNamespace(datetime=LeapDay, UTC=datetime.UTC))
    server = Server()
    assert run_full(server) == 0
    output = lines(capsys)
    assert [line for line in output if line.startswith(("FAIL", "SKIP"))] == [
        "SKIP typeahead: needs an Enterprise token"
    ]
    assert routes(server) == EXPECTED_ROUTES
    assert [r.headers.get("x-regrid-token") for r in server.requests] == (
        [None] * 5 + [TOKEN] * 15 + [None] * 4 + [live_full.BAD_TOKEN, TOKEN]
    )
    assert [r.url.params.get("token") for r in server.requests] == (
        [None] * 20 + [TOKEN] * 4 + [None, None]
    )
    for request in server.requests:
        tiles = request.url.path.startswith("/api/v1/")
        assert request.url.host == ("tiles.regrid.com" if tiles else "app.regrid.com")
    detailed = next(r.url.params for r in server.requests if r.url.path.endswith("/usage/detailed"))
    assert (detailed["begin_date"], detailed["end_date"]) == ("2024-02-01", "2024-02-29")
    assert "PASS verse: 2 entries" in output
    assert "NOTE verse: subject county present: true" in output
    assert "PASS bad token: rejected with HTTP 401" in output
    assert "PASS final usage: observed record delta 10" in output
    assert output[-1] == "NOTE requests made: 26"


def test_parcel_searches_use_subject_fields_and_bounded_pages(capsys):
    server = Server()
    assert run_full(server) == 0
    output = lines(capsys)
    searches = [r for r in server.requests if r.url.path.startswith("/api/v2/parcels/")]
    flags = {
        "return_stacked": "false",
        "return_zoning": "false",
        "return_matched_buildings": "false",
        "return_matched_addresses": "false",
        "return_enhanced_ownership": "false",
    }
    for request in searches:
        params = request.url.params
        assert {key: params[key] for key in flags} == flags
        if request.method == "GET" and request.url.path.endswith("/parcels/point"):
            continue  # Check the lookup and both paging requests together below.
        assert "offset_id" not in params
        if request.url.path.endswith((f"/{UUID}", "/path")):
            assert "limit" not in params
        else:
            assert params["limit"] == "1"

    calls = {r.url.path.rsplit("/", 1)[1]: r.url.params for r in searches if r.method == "GET"}
    assert calls["address"]["query"] == "private-address"
    assert calls["path"]["path"] == PATH
    assert calls["apn"]["path"] == calls["owner"]["path"] == calls["query"]["path"] == COUNTY
    assert calls["apn"]["parcelnumb"] == "private-apn"
    assert calls["owner"]["owner"] == "private-owner"
    assert calls["query"]["fields[geoid][eq]"] == "34007"
    points = [r.url.params for r in searches if r.method == "GET" and r.url.path.endswith("/point")]
    assert [(p["radius"], p["limit"], p.get("offset_id")) for p in points] == [
        ("1", "1", None),
        ("50", "2", "0"),
        ("50", "2", "7"),
    ]
    for point in points:
        assert (point["lat"], point["lon"], point["return_geometry"]) == (LAT, LON, "false")
    assert "NOTE paging: ordered: true" in output
    assert "NOTE apn: match: true" in output


def test_geojson_requests_use_subject_location_and_twenty_metre_square(capsys):
    server = Server()
    assert run_full(server) == 0
    output = lines(capsys)
    posts = {r.url.path: r for r in server.requests if r.method == "POST"}
    point = posts["/api/v2/parcels/point"]
    assert json.loads(point.content) == {
        "geojson": {"type": "Point", "coordinates": [float(LON), float(LAT)]}
    }
    assert point.url.params["radius"] == "1"
    assert "geojson" not in point.url.params
    get, post = [r for r in server.requests if r.url.path.endswith("/parcels/area")]
    assert get.url.params["return_geometry"] == post.url.params["return_geometry"] == "true"
    polygon = json.loads(get.url.params["geojson"])
    assert json.loads(post.content) == {"geojson": polygon}
    assert "geojson" not in post.url.params
    assert polygon["type"] == "Polygon"
    (ring,) = polygon["coordinates"]
    assert len(ring) == 5 and ring[0] == ring[-1]
    west, east = sorted({lon for lon, _ in ring})
    south, north = sorted({lat for _, lat in ring})
    assert (west + east) / 2 == pytest.approx(float(LON), abs=1e-7)
    assert (south + north) / 2 == pytest.approx(float(LAT), abs=1e-7)
    assert len({tuple(point) for point in ring}) == 4
    for (x, y), (next_x, next_y) in itertools.pairwise(ring):
        dx = (next_x - x) * math.cos(math.radians(float(LAT)))
        assert math.hypot(dx, next_y - y) * 111_320 == pytest.approx(20, abs=0.05)
    assert "NOTE point POST: same first id as GET: true" in output
    assert "NOTE area POST: same first id as GET: true" in output


def test_empty_address_skips_dependent_steps(capsys):
    server = Server({("GET", "/parcels/address"): httpx.Response(200, json=collection())})
    assert run_full(server) == 1
    output = lines(capsys)
    results = {line.partition(":")[0] for line in output}
    assert "FAIL address: expected exactly one result" in output
    for name in (
        "parcel",
        "parcel-path",
        "apn",
        "owner",
        "point GET",
        "point POST",
        "area GET",
        "area POST",
        "query",
        "paging",
        "tile",
        "grid",
    ):
        assert f"SKIP {name}" in results
    for name in (
        "PASS schema parcel",
        "PASS verse",
        "PASS tilejson",
        "PASS bad token",
        "PASS usage baseline",
        "PASS final usage",
    ):
        assert name in results
    assert all("subject county present" not in line for line in output)
    # Even if a dependent step printed SKIP, it must not have made a billable call.
    assert routes(server) == EXPECTED_ROUTES[:7] + EXPECTED_ROUTES[18:21] + EXPECTED_ROUTES[-2:]


def test_middle_failure_is_isolated(capsys):
    server = Server({("POST", "/parcels/area"): httpx.Response(500, text=TOKEN)})
    assert run_full(server) == 1
    output = lines(capsys)
    assert "FAIL area POST: HTTP 500" in output
    assert "PASS query: 1 feature(s)" in output
    assert any(line.startswith("PASS final usage") for line in output)
    assert any(line.startswith("PASS bad token") for line in output)


@pytest.mark.parametrize(
    ("cap", "completed", "first_skipped"),
    [
        (1, 0, "schema parcel"),
        (3, 2, "schema address"),
        (8, 7, "parcel"),
        (12, 11, "point GET"),
        # Paging and grid each require two slots in addition to the final usage request.
        (18, 16, "paging"),
        (19, 18, "verse"),
        (24, 22, "grid"),
        (25, 24, "bad token"),
    ],
)
def test_request_cap_reserves_final_usage_and_never_starts_partial_steps(
    cap, completed, first_skipped, capsys
):
    server = Server()
    assert run_full(server, max_requests=cap) == 0
    output = lines(capsys)
    assert routes(server) == EXPECTED_ROUTES[:completed] + [("GET", "/api/v2/usage")]
    assert server.requests[-1].headers["x-regrid-token"] == TOKEN
    assert "token" not in server.requests[-1].url.params
    skipped = [line for line in output if "request cap reached" in line]
    assert skipped[0] == f"SKIP {first_skipped}: request cap reached"
    assert output[-1] == f"NOTE requests made: {completed + 1}"
    if completed >= 6:
        assert "PASS final usage: observed record delta 10" in output
    else:
        assert "PASS final usage: comparable record counters unavailable" in output


@pytest.mark.parametrize("cap", [0, -1, True, 1.5])
def test_invalid_request_cap_never_sends_http(cap):
    server = Server()
    with pytest.raises(ValueError, match="max_requests"):
        run_full(server, max_requests=cap)
    assert server.requests == []


@pytest.mark.parametrize("check", ["apn", "owner"])
@pytest.mark.parametrize("subject_uuid,result_uuid", [(None, None), (None, UUID), (UUID, None)])
def test_missing_uuid_match_is_unknown(check, subject_uuid, result_uuid, capsys):
    def respond(request):
        feature = {"id": 1, "properties": {"ll_uuid": result_uuid}}
        return httpx.Response(200, json={"parcels": {"features": [feature]}})

    transport = httpx.MockTransport(respond)
    with (
        RegridClient(TOKEN, transport=transport) as client,
        RegridClient(live_full.BAD_TOKEN, transport=transport) as bad,
    ):
        runner = live_full.Runner(client, bad, "private-address", False, 30)
        runner.subject = live_full.Subject(
            ll_uuid=subject_uuid, parcelnumb="private-apn", county=COUNTY, owner="private-owner"
        )
        getattr(runner, check)()
        assert client.request_count == 1
    expected = "match: unknown" if check == "apn" else "first is subject: unknown"
    assert f"NOTE {check}: {expected}" in lines(capsys)


@pytest.mark.parametrize("repeat", [True, False])
def test_cursor_overlap(repeat, capsys):
    def page(request):
        if request.url.params.get("offset_id") == "0":
            return httpx.Response(200, json=collection(5, 7))
        return httpx.Response(200, json=collection(*((7, 9) if repeat else (6, 9))))

    server = Server()
    original = server.respond

    def respond(request, route):
        if route[1] == "/parcels/point" and request.url.params.get("radius") == "50":
            return page(request)
        return original(request, route)

    server.respond = respond
    status = run_full(server)
    output = lines(capsys)
    if repeat:
        assert status == 1
        assert "FAIL paging: cursor record repeated; pager assumptions broke" in output
    else:
        assert status == 1
        assert any(line.startswith("FAIL paging: pages not in ascending") for line in output)


def test_unordered_pages_fail(capsys):
    server = Server()
    original = server.respond

    def respond(request, route):
        if route[1] == "/parcels/point" and request.url.params.get("radius") == "50":
            ids = (7, 5) if request.url.params.get("offset_id") == "0" else (9, 11)
            return httpx.Response(200, json=collection(*ids))
        return original(request, route)

    server.respond = respond
    assert run_full(server) == 1
    assert "FAIL paging: pages not in ascending id order from offset_id=0" in lines(capsys)


def test_single_record_page_and_empty_second_page(capsys):
    server = Server()
    original = server.respond

    def respond(request, route):
        if route[1] == "/parcels/point" and request.url.params.get("radius") == "50":
            if request.url.params.get("offset_id") == "0":
                return httpx.Response(200, json=collection("7"))
            return httpx.Response(200, json=collection())
        return original(request, route)

    server.respond = respond
    assert run_full(server) == 0
    assert "PASS paging: page 1: 1, page 2: 0" in lines(capsys)


def test_typeahead_forbidden_is_a_failure(capsys):
    server = Server({("GET", "/parcels/typeahead"): httpx.Response(403, text="no")})
    assert run_full(server, enterprise=True) == 1
    assert "FAIL typeahead: token lacks typeahead" in lines(capsys)


def test_bad_token_accepted_fails(capsys):
    def accept(request):
        return httpx.Response(200, json=usage(1))

    server = Server()
    original = server.respond

    def respond(request, route):
        if request.headers.get("x-regrid-token") == live_full.BAD_TOKEN:
            return accept(request)
        return original(request, route)

    server.respond = respond
    assert run_full(server) == 1
    assert "FAIL bad token: invalid token was accepted" in lines(capsys)


def test_bad_token_unexpected_status_fails(capsys):
    server = Server()
    original = server.respond

    def respond(request, route):
        if request.headers.get("x-regrid-token") == live_full.BAD_TOKEN:
            return httpx.Response(500, text="x")
        return original(request, route)

    server.respond = respond
    assert run_full(server) == 1
    assert "FAIL bad token: HTTP 500" in lines(capsys)


def test_subject_with_missing_pieces_skips_dependents(capsys):
    bare = {"id": 1, "properties": {"fields": {"owner": "abc"}}}
    server = Server(
        {
            ("GET", "/parcels/address"): httpx.Response(
                200, json={"parcels": {"type": "FeatureCollection", "features": [bare]}}
            )
        }
    )
    assert run_full(server) == 0
    output = lines(capsys)
    assert "SKIP parcel: subject lacks ll_uuid" in output
    assert "SKIP parcel-path: subject lacks path, ll_uuid" in output
    assert "SKIP apn: subject lacks county, parcelnumb" in output
    assert "SKIP owner: subject lacks county" in output
    assert "SKIP point GET: subject lacks lat, lon" in output
    assert "SKIP tile: no subject coordinates" in output
    assert any(line == "NOTE address: geometry absent" for line in output)


def test_short_owner_and_mismatches_are_reported(capsys):
    subject = json.loads(json.dumps(SUBJECT))
    subject["properties"]["fields"]["owner"] = "abc"
    subject["geometry"] = None
    other = {
        "parcels": {
            "type": "FeatureCollection",
            "features": [{"id": 2, "properties": {"ll_uuid": "other"}}],
        }
    }
    server = Server(
        {
            ("GET", "/parcels/address"): httpx.Response(
                200, json={"parcels": {"type": "FeatureCollection", "features": [subject]}}
            ),
            ("GET", "/parcels/apn"): httpx.Response(200, json=other),
            ("GET", f"/parcels/{UUID}"): httpx.Response(200, json=other),
            ("GET", "/parcels/area"): httpx.Response(200, json=collection(1, geometry=False)),
        }
    )
    assert run_full(server) == 1
    output = lines(capsys)
    assert "SKIP owner: subject owner name too short" in output
    assert "NOTE address: geometry null" in output
    assert "NOTE apn: match: false" in output
    assert "FAIL parcel: returned a different parcel" in output
    assert "FAIL area GET: geometry missing" in output


@pytest.mark.parametrize(
    ("path", "response", "failure"),
    [
        (
            "/schemas/parcel",
            httpx.Response(200, json={"schema": {}}),
            "FAIL schema parcel: no field definitions",
        ),
        ("/schemas/zoning", httpx.Response(200, json={}), "FAIL schema zoning: empty schema"),
        (
            "/usage/detailed",
            httpx.Response(200, json={"nothing": 1}),
            "FAIL usage detailed: response did not validate as DetailedUsageResponse",
        ),
        ("/parcels/query", httpx.Response(200, json=collection()), "FAIL query: no features"),
        (
            "/verse",
            httpx.Response(200, json={"type": "Feature"}),
            "FAIL verse: request or response validation failed",
        ),
        (
            "/api/v1/parcels/16/18995/25017.mvt",
            httpx.Response(500, text=TOKEN),
            "FAIL tile: HTTP 500",
        ),
    ],
)
def test_invalid_response_fails_only_its_step_and_preserves_usage_check(
    path, response, failure, capsys
):
    server = Server({("GET", path): response})
    assert run_full(server) == 1
    output = lines(capsys)
    assert [line for line in output if line.startswith("FAIL")] == [failure]
    assert "PASS final usage: observed record delta 10" in output


def usage_server(baseline, final):
    # The invalid-token probe also calls /usage between these two requests.
    responses = response_transport([baseline, httpx.Response(401), final])
    return Server({("GET", "/usage"): responses.handle_request})


def test_failed_final_usage_marks_the_run_failed(capsys):
    server = usage_server(usage(10), httpx.Response(500, text=TOKEN))
    assert run_full(server) == 1
    assert [line for line in lines(capsys) if "final usage:" in line] == [
        "FAIL final usage: consumption could not be checked"
    ]


@pytest.mark.parametrize(("baseline", "final"), INCOMPARABLE_USAGE)
def test_final_usage_never_reports_an_unreliable_delta(baseline, final, capsys):
    assert run_full(usage_server(baseline, final)) == 0
    assert [line for line in lines(capsys) if "final usage:" in line] == [
        "PASS final usage: comparable record counters unavailable"
    ]


@pytest.mark.parametrize(("flag", "enabled"), [(" 1 ", True), ("0", False)])
def test_main_suppresses_logging_and_only_opts_in_to_typeahead_for_one(
    monkeypatch, capsys, prior_log_level, flag, enabled
):
    server = Server()
    levels = []

    def handle(request):
        levels.append(logging.root.manager.disable)
        return server(request)

    transport = httpx.MockTransport(handle)
    monkeypatch.setenv("REGRID_TOKEN", TOKEN)
    monkeypatch.setenv("REGRID_LIVE_ADDRESS", " private-address ")
    monkeypatch.setenv("REGRID_LIVE_ENTERPRISE", flag)
    monkeypatch.setattr(
        live_full, "RegridClient", lambda *a, **kw: RegridClient(*a, transport=transport, **kw)
    )
    assert live_full.main() == 0
    assert logging.root.manager.disable == prior_log_level
    assert levels and all(level >= logging.CRITICAL for level in levels)
    output = lines(capsys)
    assert server.requests[0].url.path.endswith("/schemas/parcel")
    assert [
        r.url.params["query"] for r in server.requests if r.url.path.endswith("/parcels/address")
    ] == ["private-address"]
    typeahead = [
        r.url.params["query"] for r in server.requests if r.url.path.endswith("/typeahead")
    ]
    assert typeahead == (["private-address"] if enabled else [])
    assert ("PASS typeahead: 2 suggestions" in output) is enabled
    assert ("SKIP typeahead: needs an Enterprise token" in output) is not enabled
    assert output[-1] == f"NOTE requests made: {27 if enabled else 26}"


def test_main_initialization_failure_is_generic(monkeypatch, capsys, prior_log_level):
    monkeypatch.setenv("REGRID_TOKEN", TOKEN)

    def boom(*args, **kwargs):
        raise RuntimeError(TOKEN)

    monkeypatch.setattr(live_full, "RegridClient", boom)
    assert live_full.main() == 1
    assert logging.root.manager.disable == prior_log_level
    assert lines(capsys) == ["FAIL live full check initialization"]


def test_run_leaves_caller_supplied_clients_usable(capsys):
    transport = httpx.MockTransport(Server())
    with (
        RegridClient(TOKEN, transport=transport, max_limit=2, default_limit=1) as client,
        RegridClient(live_full.BAD_TOKEN, transport=transport) as bad,
    ):
        assert live_full.run(client, "private-address", bad_client=bad) == 0
        assert "PASS bad token: rejected with HTTP 401" in lines(capsys)
        # Both clients should still be able to fetch a public schema.
        assert (
            client.schema("parcel")
            == bad.schema("parcel")
            == {"schema": {"parcelnumb": {"type": "text"}}}
        )


def test_run_closes_its_own_bad_client_and_uses_public_settings(monkeypatch, capsys):
    server = Server()
    transport = httpx.MockTransport(server)
    created = []
    closed = []

    class ProbeClient(RegridClient):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, transport=transport, **kwargs)
            created.append(self)

        def close(self):
            closed.append(self)
            super().close()

    class PublicSettingsView:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            if name in {"_base_url", "_tiles_base_url", "_timeout"}:
                raise AssertionError(f"accessed private attribute {name}")
            return getattr(self._inner, name)

    monkeypatch.setattr(live_full, "RegridClient", ProbeClient)
    with RegridClient(
        TOKEN,
        base_url="https://staging.example/api/v2",
        tiles_base_url="https://tiles.staging.example",
        timeout=12.5,
        transport=transport,
        max_limit=2,
        default_limit=1,
    ) as client:
        assert live_full.run(PublicSettingsView(client), "private-address") == 0
    (bad,) = created
    assert bad.base_url == "https://staging.example/api/v2"
    assert bad.tiles_base_url == "https://tiles.staging.example"
    assert bad.timeout == 12.5
    assert closed == [bad]
    assert bad._http.is_closed
    assert {r.url.host for r in server.requests} == {"staging.example", "tiles.staging.example"}
    probes = [r for r in server.requests if r.headers.get("x-regrid-token") == live_full.BAD_TOKEN]
    assert [(r.url.host, r.url.path) for r in probes] == [("staging.example", "/api/v2/usage")]
    assert "PASS bad token: rejected with HTTP 401" in lines(capsys)


def test_by_path_skips_when_subject_lacks_ll_uuid(capsys):
    subject = json.loads(json.dumps(SUBJECT))
    del subject["properties"]["ll_uuid"]
    server = Server(
        {
            ("GET", "/parcels/address"): httpx.Response(
                200, json={"parcels": {"type": "FeatureCollection", "features": [subject]}}
            )
        }
    )
    assert run_full(server) == 0
    output = lines(capsys)
    assert "SKIP parcel-path: subject lacks ll_uuid" in output
    assert not any(r.url.path.endswith("/parcels/path") for r in server.requests)


def test_geometry_helpers():
    assert live_full.county_path(PATH) == COUNTY
    assert live_full.county_path("/us/nj") is None
    assert live_full.county_path(None) is None
    assert live_full.tile_xy(39.123456, -75.654321, 16) == (18995, 25017)
    assert live_full.tile_xy(89.0, 200.0, 2) == (3, 0)
    assert live_full._number(True) is None
    assert live_full._number("x") is None
    assert live_full._number("500") is None
    assert live_full._number("91", 90) is None
    assert live_full._number("89", 90) == 89.0
    assert live_full._cursor(True) is None
    assert live_full._cursor(-1) is None
    assert live_full._cursor("12") == 12
    assert live_full._cursor("1x") is None
    with pytest.raises(live_full.CheckFailed):
        live_full._features({"parcels": {"features": "x"}})


def test_string_uuid_ids_have_no_usable_cursor(capsys):
    def uuids(request):
        return httpx.Response(200, json=collection("123e4567-e89b-42d3-a456-426614174000"))

    server = Server()
    original = server.respond

    def respond(request, route):
        if route[1] == "/parcels/point" and request.url.params.get("radius") == "50":
            return uuids(request)
        return original(request, route)

    server.respond = respond
    assert run_full(server) == 1
    assert "FAIL paging: page 1 has no usable cursor" in lines(capsys)


def test_step_returns_false_without_failing_when_outcome_is_none(capsys):
    transport = httpx.MockTransport(Server())
    with (
        RegridClient(TOKEN, transport=transport, max_limit=2, default_limit=1) as client,
        RegridClient(live_full.BAD_TOKEN, transport=transport, max_limit=2, default_limit=1) as bad,
    ):
        runner = live_full.Runner(client, bad, "private-address", False, live_full.MAX_REQUESTS)
        assert runner.step("noop", 0, lambda: None) is False
        assert runner.failed is False
    assert lines(capsys) == []


def test_missing_address_properties_fails_address_step(capsys):
    server = Server(
        {
            ("GET", "/parcels/address"): httpx.Response(
                200,
                json={"parcels": {"type": "FeatureCollection", "features": [{"properties": None}]}},
            )
        }
    )
    assert run_full(server) == 1
    assert "FAIL address: missing properties or fields" in lines(capsys)


@pytest.mark.parametrize(
    ("route", "expected"),
    [
        (("GET", f"/parcels/{UUID}"), "FAIL parcel: expected one feature, got 0"),
        (("GET", "/parcels/apn"), "FAIL apn: no features"),
        (("GET", "/parcels/owner"), "FAIL owner: no features"),
        (("POST", "/parcels/point"), "FAIL point POST: no features"),
        (("GET", "/parcels/area"), "FAIL area GET: no features"),
    ],
)
def test_empty_feature_responses_fail_individual_steps(route, expected, capsys):
    server = Server({route: httpx.Response(200, json=collection())})
    assert run_full(server) == 1
    assert expected in lines(capsys)


def test_empty_point_get_fails_point_get_step(capsys):
    server = Server()
    original = server.respond

    def respond(request, route):
        if route == ("GET", "/parcels/point") and request.url.params.get("radius") == "1":
            return httpx.Response(200, json=collection())
        return original(request, route)

    server.respond = respond
    assert run_full(server) == 1
    assert "FAIL point GET: no features" in lines(capsys)


def test_unusable_page_two_ids_fail_paging(capsys):
    server = Server()
    original = server.respond

    def respond(request, route):
        if route[1] == "/parcels/point" and request.url.params.get("radius") == "50":
            if request.url.params.get("offset_id") == "0":
                return httpx.Response(200, json=collection(5, 7))
            return httpx.Response(200, json=collection("bad-cursor"))
        return original(request, route)

    server.respond = respond
    assert run_full(server) == 1
    assert "FAIL paging: page 2 has unusable ids" in lines(capsys)


@pytest.mark.parametrize(
    "payload",
    [
        {
            "type": "FeatureCollection",
            "features": [{"type": "Feature", "properties": {"path": COUNTY}}],
        },
        {"type": "Feature", "properties": {"canonical_path": COUNTY}},
    ],
    ids=["feature-collection", "single-feature"],
)
def test_verse_accepts_bare_feature_and_collection_shapes(payload, capsys):
    server = Server({("GET", "/verse"): httpx.Response(200, json=payload)})
    assert run_full(server) == 0
    output = lines(capsys)
    assert "PASS verse: 1 entries" in output
    assert "NOTE verse: subject county present: true" in output


def test_detailed_usage_missing_rows_tilejson_empty_and_typeahead_500(capsys):
    server = Server(
        {
            ("GET", "/usage/detailed"): httpx.Response(
                200, json={"usage": {"cycle_dates": {"begin": 1, "end": 2}}}
            ),
            ("GET", "/parcels/typeahead"): httpx.Response(500, text=TOKEN),
        }
    )
    original = server.respond

    def respond(request, route):
        if request.url.host == "tiles.regrid.com" and request.url.params.get("format") == "mvt":
            return httpx.Response(200, json={"tiles": []})
        return original(request, route)

    server.respond = respond
    assert run_full(server, enterprise=True) == 1
    output = lines(capsys)
    assert "FAIL usage detailed: response has no cycle_usage rows" in output
    assert "FAIL tilejson: no tile template" in output
    assert "FAIL typeahead: HTTP 500" in output


def test_schemas_compare_all_five_catalogs_and_report_addon_drift(capsys):
    from regrid.catalog import ADDON_SCHEMAS, load_addon_catalog, load_catalog

    def schema_body(fields):
        return {"schema": {field.name: {"type": field.datatype} for field in fields}}

    matching = {
        ("GET", "/schemas/parcel"): httpx.Response(200, json=schema_body(load_catalog().fields))
    }
    for addon in ADDON_SCHEMAS:
        matching[("GET", f"/schemas/{addon}")] = httpx.Response(
            200, json=schema_body(load_addon_catalog(addon).fields)
        )

    assert run_full(Server(matching)) == 0
    output = lines(capsys)
    parcel_count = len(load_catalog().fields)
    assert (
        f"PASS schema parcel: {parcel_count} definitions; 0 missing, 0 extra, 0 type differences"
        in output
    )
    for addon in ADDON_SCHEMAS:
        count = len(load_addon_catalog(addon).fields)
        assert (
            f"PASS schema {addon}: {count} definitions; 0 missing, 0 extra, 0 type differences"
            in output
        )
    assert not any(line.startswith("NOTE schema ") for line in output)

    # Now introduce 1 missing, 1 extra, and 1 datatype diff on zoning (additive/drift stays PASS).
    zoning_fields = list(load_addon_catalog("zoning").fields)
    drifted_zoning = {field.name: {"type": field.datatype} for field in zoning_fields[1:]}
    first_kept = zoning_fields[1]
    drifted_zoning[first_kept.name] = {
        "type": "integer" if first_kept.datatype != "integer" else "text"
    }
    drifted_zoning["private_extra_field"] = {"type": "text"}
    drifted = dict(matching)
    drifted[("GET", "/schemas/zoning")] = httpx.Response(200, json={"schema": drifted_zoning})

    assert run_full(Server(drifted)) == 0
    drift_output = lines(capsys)
    assert (
        f"PASS schema zoning: {len(drifted_zoning)} definitions; "
        "1 missing, 1 extra, 1 type differences"
    ) in drift_output
    assert "NOTE schema zoning: schema differs from local catalog" in drift_output
    assert all("private_extra_field" not in line for line in drift_output)


def test_module_entrypoint(monkeypatch, capsys):
    monkeypatch.delenv("REGRID_TOKEN", raising=False)
    monkeypatch.delitem(sys.modules, "regrid.live_full", raising=False)
    with pytest.raises(SystemExit) as exc:
        runpy.run_module("regrid.live_full", run_name="__main__")
    assert exc.value.code == 2
    assert "NOT RUN" in capsys.readouterr().out


@pytest.mark.parametrize("zero", [0, "0"])
def test_first_page_must_advance_past_initial_offset(zero, capsys):
    transport = response_transport([collection(zero, 7), collection(9)])
    with RegridClient(TOKEN, transport=transport) as client:
        runner = live_full.Runner(client, client, "private-address", False, 8)
        runner.subject = live_full.Subject(lat=39, lon=-75)
        runner.paging()
        assert runner.failed
        assert client.request_count == 1
    assert "FAIL paging: pages not in ascending id order from offset_id=0" in lines(capsys)


def test_paging_accepts_zero_padded_decimal_cursor(capsys):
    transport = response_transport([collection("0" * 5000 + "7"), collection(8)])
    with RegridClient(TOKEN, transport=transport) as client:
        runner = live_full.Runner(client, client, "private-address", False, 8)
        runner.subject = live_full.Subject(lat=39, lon=-75)
        runner.paging()
        assert not runner.failed
        assert client.request_count == 2
    assert "PASS paging: page 1: 1, page 2: 1" in lines(capsys)


@pytest.mark.parametrize("bad", [None, "bad", [], 1])
def test_query_rejects_non_object_features_after_valid_result(bad, capsys):
    payload = collection(7)
    payload["parcels"]["features"].append(bad)
    with RegridClient(TOKEN, transport=response_transport([payload])) as client:
        runner = live_full.Runner(client, client, "private-address", False, 8)
        runner.subject = live_full.Subject(county="/us/nj/camden", geoid="34007")
        runner.query()
        assert runner.failed
    assert "FAIL query: malformed feature list" in lines(capsys)


def test_full_run_counts_only_requests_since_start(capsys):
    transport = httpx.MockTransport(Server())
    with (
        RegridClient(TOKEN, transport=transport, max_limit=2, default_limit=1) as client,
        RegridClient(live_full.BAD_TOKEN, transport=transport) as bad,
    ):
        client.schema("parcel")
        bad.schema("parcel")
        assert live_full.run(client, "private-address", bad_client=bad, max_requests=2) == 0
        assert client.request_count == 3
        assert bad.request_count == 1
    assert "NOTE requests made: 2" in lines(capsys)


@pytest.mark.parametrize("spelling", [UUID.upper(), UUID.replace("-", "")])
def test_smoke_parcel_identity_uses_uuid_value(spelling):
    subject = live_full.Subject(ll_uuid=UUID)
    payload = collection(1)
    feature = payload["parcels"]["features"][0]
    feature["properties"]["ll_uuid"] = spelling
    assert live_full.Runner._match_note(feature, subject) == "true"
    assert live_full.Runner._same_parcel(payload, subject).detail == "1 feature; same parcel"


@pytest.mark.parametrize("operation", ["point", "area"])
@pytest.mark.parametrize(
    ("first", "second", "same"),
    [(7, "007", "true"), ("07", 7, "true"), (1, True, "false"), ("A", "a", "false")],
)
def test_search_method_comparison_uses_parcel_ids(operation, first, second, same, capsys):
    transport = response_transport([collection(first), collection(second)])
    with RegridClient(TOKEN, transport=transport) as client:
        runner = live_full.Runner(client, client, "private-address", False, 8)
        runner.subject = live_full.Subject(lat=39, lon=-75)
        if operation == "point":
            runner.point_get()
            runner.point_post()
        else:
            runner.area("GET")
            runner.area("POST")
    assert f"NOTE {operation} POST: same first id as GET: {same}" in lines(capsys)
