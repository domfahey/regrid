"""Exercise endpoint contracts through the real client and a network-free transport."""

import json
from types import MappingProxyType

import httpx
import pytest
from json_depth import DEEP_DUMPS_DEPTH, DEEP_LOADS_DEPTH

from regrid import RegridClient
from regrid.endpoints import QueryPagingError, validate_query_offline

UUID = "12345678-1234-5678-1234-567812345678"
POINT = {"type": "Point", "coordinates": [-105.2, 40.5]}


@pytest.fixture
def recording_client():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"ok": True})

    with RegridClient(token="test-token", transport=httpx.MockTransport(handler)) as client:
        yield client, requests


@pytest.mark.parametrize(
    "method,args,options,path,params",
    [
        (
            "address",
            ("Main St",),
            {"country": "ca", "path": "/ca/mb"},
            "/ca/parcels/address",
            {"query": "Main St", "path": "/ca/mb", "limit": "1"},
        ),
        (
            "apn",
            ("0001-A",),
            {},
            "/parcels/apn",
            {"parcelnumb": "0001-A", "limit": "5", "return_parcels": "true"},
        ),
        (
            "apn",
            ("0001-A",),
            {"country": "ca"},
            "/ca/parcels/apn",
            {"parcelnumb": "0001-A", "limit": "5"},
        ),
        (
            "owner",
            ("Smith, John",),
            {"path": "/us/tx/dallas"},
            "/parcels/owner",
            {
                "owner": "Smith, John",
                "path": "/us/tx/dallas",
                "limit": "5",
                "return_parcels": "true",
            },
        ),
        ("parcel", (UUID,), {}, f"/parcels/{UUID}", {"return_parcels": "true"}),
        ("parcel", (UUID,), {"country": "ca"}, f"/ca/parcels/{UUID}", {}),
        (
            "parcel_path",
            ("/us/tx/dallas/example",),
            {},
            "/parcels/path",
            {"path": "/us/tx/dallas/example", "return_parcels": "true"},
        ),
        (
            "parcel_path",
            ("/ca/mb/example",),
            {"country": "ca"},
            "/ca/parcels/path",
            {"path": "/ca/mb/example"},
        ),
        ("typeahead", ("Main",), {}, "/parcels/typeahead", {"query": "Main"}),
        (
            "verse",
            (),
            {"country": "ca", "return_geometry": False},
            "/ca/verse",
            {"return_geometry": "false"},
        ),
        ("verse", (), {}, "/verse", {}),
        ("usage", (), {"country": "ca"}, "/ca/usage", {}),
        ("usage", (), {"detailed": True}, "/usage/detailed", {}),
    ],
)
def test_endpoint_routes(recording_client, method, args, options, path, params):
    client, requests = recording_client
    assert getattr(client, method)(*args, **options) == {"ok": True}
    assert len(requests) == 1
    request = requests[0]
    assert request.method == "GET"
    assert request.url.host == "app.regrid.com"
    assert request.url.path == "/api/v2" + path
    assert dict(request.url.params) == params
    assert len(request.url.params.multi_items()) == len(params)
    assert request.headers["x-regrid-token"] == "test-token"
    assert request.content == b""


@pytest.mark.parametrize("endpoint", ["point", "area"])
@pytest.mark.parametrize("method", ["GET", "POST"])
@pytest.mark.parametrize("country", ["us", "ca"])
def test_geometry_serialization(recording_client, endpoint, method, country):
    client, requests = recording_client
    getattr(client, endpoint)(geojson=POINT, method=method, country=country, limit=2)
    request = requests[0]
    prefix = "/ca" if country == "ca" else ""
    assert request.method == method
    assert request.url.path == f"/api/v2{prefix}/parcels/{endpoint}"
    assert request.url.params["limit"] == "2"
    if method == "POST":
        assert json.loads(request.content) == {"geojson": POINT}
        assert "geojson" not in request.url.params
    else:
        assert json.loads(request.url.params["geojson"]) == POINT
        assert request.content == b""


def test_query_encodes_operators_and_json_values(recording_client):
    client, requests = recording_client
    client.query(
        {"parcelnumb": {"in": ["0001-A", "0002"]}, "saleprice": {"gte": 100, "lt": 200}},
        country="ca",
        geojson=POINT,
    )
    params = requests[0].url.params
    assert requests[0].url.path == "/api/v2/ca/parcels/query"
    assert json.loads(params["fields[parcelnumb][in]"]) == ["0001-A", "0002"]
    assert params["fields[saleprice][gte]"] == "100"
    assert params["fields[saleprice][lt]"] == "200"
    assert json.loads(params["geojson"]) == POINT


@pytest.mark.parametrize(
    "name", ["parcel", "building", "address", "enhanced_ownership", "zoning", "ca"]
)
def test_schema_variants_are_public(recording_client, name):
    client, requests = recording_client
    client.schema(name)
    assert requests[0].url.path == "/api/v2/schemas/" + name
    assert "token" not in requests[0].url.params
    assert "x-regrid-token" not in requests[0].headers


def test_parcel_schema_premium_filter(recording_client):
    client, requests = recording_client
    client.schema(premium_only=False)
    assert requests[0].url.params["premium_only"] == "false"


def test_usage_preserves_filters(recording_client):
    client, requests = recording_client
    assert client.usage(
        begin_date="2026-10-01", end_date="2026-10-27", return_by_this_token=True
    ) == {"ok": True}
    params = requests[0].url.params
    assert params["begin_date"] == "2026-10-01"
    assert params["end_date"] == "2026-10-27"
    assert params["return_by_this_token"] == "true"


def test_temporary_client_token_duration(recording_client):
    client, requests = recording_client
    client.client_token_typeahead(exp=3600)
    assert requests[0].url.path == "/api/v2/client_token/typeahead"
    assert requests[0].url.params["exp"] == "3600"


def test_report_is_post_with_encoded_details(recording_client):
    client, requests = recording_client
    client.report("Incorrect address", ll_uuid=UUID, details={"address": "123 Main St"})
    request = requests[0]
    assert request.method == "POST"
    assert request.url.path == "/api/v2/report"
    assert request.url.params["comment"] == "Incorrect address"
    assert request.url.params["ll_uuid"] == UUID
    assert json.loads(request.url.params["details"]) == {"address": "123 Main St"}


@pytest.mark.parametrize(
    ("method", "args", "options"),
    [
        ("address", ("Main",), {"return_count": True}),
        ("address", ("Main",), {"token": "override"}),
        ("address", ("Main",), {"country": "ca", "return_zoning": True}),
        ("address", (" ",), {}),
        ("apn", (123,), {}),
        ("point", (40, -105), {"method": "POST"}),
        ("point", (91, -105), {}),
        ("point", (40, -181), {}),
        ("point", (), {"geojson": {"type": "Polygon", "coordinates": []}}),
        ("point", (), {"geojson": POINT, "method": "POST", "offset_id": 1}),
        ("area", (POINT,), {"radius": 32001}),
        ("area", (POINT,), {"return_count": "yes"}),
        ("query", ({},), {}),
        ("query", ({f"field{i}": {"eq": 1} for i in range(5)},), {}),
        ("query", ({"bad][field": {"eq": 1}},), {}),
        ("query", ({"field": {"eq]": 1}},), {}),
        ("schema", ("building",), {"premium_only": True}),
        ("schema", (), {"premium_only": 1}),
        ("usage", (), {"unexpected": True}),
        ("client_token_typeahead", (), {"exp": 0}),
    ],
)
def test_invalid_requests_fail_before_transport(recording_client, method, args, options):
    client, requests = recording_client
    with pytest.raises(ValueError) as caught:
        getattr(client, method)(*args, **options)
    # The sanitized message names no input value, only that the request was invalid.
    assert str(caught.value) == "Invalid Regrid request parameters"
    assert not requests


@pytest.mark.parametrize(
    ("method", "args", "options", "message"),
    [
        ("owner", ("abc",), {}, "owner must contain at least four characters"),
        ("owner", ("Smith",), {"country": "ca"}, "owner search is only documented for the US"),
        ("typeahead", ("Main",), {"country": "ca"}, "typeahead is only documented for the US"),
        ("parcel", ("../usage",), {}, "ll_uuid must be a valid UUID"),
        ("schema", ("missing",), {}, "Unknown schema name"),
        (
            "usage",
            (),
            {"country": "ca", "detailed": True},
            "/ca/usage/detailed is not documented; use usage(detailed=True)",
        ),
    ],
)
def test_specific_invalid_requests_name_the_problem_before_transport(
    recording_client, method, args, options, message
):
    client, requests = recording_client
    with pytest.raises(ValueError) as caught:
        getattr(client, method)(*args, **options)
    assert str(caught.value) == message
    assert not requests


@pytest.mark.parametrize("invalid", ["z" * 32, "１" * 32, "+" + "1" * 31, "0x" + "1" * 30])
def test_invalid_uuid_does_not_retain_input_context(recording_client, invalid):
    client, requests = recording_client
    with pytest.raises(ValueError, match="^ll_uuid must be a valid UUID$") as excinfo:
        client.parcel(invalid)
    assert excinfo.value.__context__ is None and excinfo.value.__cause__ is None
    assert not requests


def test_json_error_does_not_retain_input_context(recording_client):
    client, _ = recording_client
    with pytest.raises(ValueError, match="Invalid Regrid JSON request") as excinfo:
        client.report(details={"x": float("nan")})
    assert excinfo.value.__context__ is None
    assert excinfo.value.__cause__ is None


def test_geometry_error_does_not_retain_input_context(recording_client):
    client, _ = recording_client
    with pytest.raises(ValueError, match="Invalid Regrid GeoJSON request") as excinfo:
        client.query({"geoid": {"eq": "1"}}, geojson="{not json SECRET")
    assert excinfo.value.__context__ is None
    assert excinfo.value.__cause__ is None


def test_query_validate_fields_accepts_uppercase_us(recording_client):
    client, requests = recording_client
    client.query({"geoid": {"eq": "48113"}}, country="US", validate_fields=True)
    assert len(requests) == 1
    assert requests[0].url.path == "/api/v2/parcels/query"
    assert requests[0].url.params["fields[geoid][eq]"] == "48113"


def test_query_validate_fields_still_rejects_uppercase_ca(recording_client):
    client, requests = recording_client
    with pytest.raises(ValueError, match="^The field catalog currently covers US queries only$"):
        client.query({"postcode": {"eq": "R0B 0J0"}}, country="CA", validate_fields=True)
    assert requests == []


@pytest.mark.parametrize(
    "lat,lon",
    [(32.8, None), (None, -105.2)],
    ids=["lat-only", "lon-only"],
)
def test_point_rejects_unpaired_coordinates_with_geojson(recording_client, lat, lon):
    client, requests = recording_client
    with pytest.raises(ValueError, match="Invalid Regrid request parameters"):
        client.point(lat=lat, lon=lon, geojson={"type": "Point", "coordinates": [0, 0]})
    assert requests == []


def test_point_accepts_paired_coordinates_with_geojson(recording_client):
    client, requests = recording_client
    client.point(lat=40.5, lon=-105.2, geojson=POINT)
    assert len(requests) == 1
    assert requests[0].url.params["lat"] == "40.5"
    assert requests[0].url.params["lon"] == "-105.2"


@pytest.mark.parametrize(
    "method,args",
    [
        ("address", ("1 Main St",)),
        ("apn", ("0001-A",)),
        ("owner", ("Smith",)),
        ("query", ({"owner": {"eq": "Smith"}},)),
    ],
)
@pytest.mark.parametrize("path", ["   ", "\t", ""])
def test_blank_path_option_is_rejected_before_transport(recording_client, method, args, path):
    client, requests = recording_client
    with pytest.raises(ValueError, match="Invalid Regrid request parameters"):
        getattr(client, method)(*args, path=path)
    assert requests == []


@pytest.mark.parametrize(
    "method,args",
    [
        ("address", ("1 Main St",)),
        ("apn", ("0001-A",)),
        ("owner", ("Smith",)),
        ("query", ({"owner": {"eq": "Smith"}},)),
    ],
)
def test_normal_path_option_is_sent_unchanged(recording_client, method, args):
    client, requests = recording_client
    getattr(client, method)(*args, path="/us/tx/dallas")
    assert len(requests) == 1
    assert requests[0].url.params["path"] == "/us/tx/dallas"


def test_validate_query_sends_nothing_and_checks_like_query(recording_client):
    client, requests = recording_client
    client.validate_query({"geoid": {"eq": "48113"}}, validate_fields=True, limit=5)
    with pytest.raises(ValueError, match="Field is not queryable"):
        client.validate_query({"nope_field": {"eq": "x"}}, validate_fields=True)
    with pytest.raises(ValueError):
        client.validate_query({"geoid": {"eq": "1"}}, bogus_option=1)
    assert requests == []


def test_validate_query_paging_flags_only_paging_errors(recording_client):
    client, requests = recording_client
    order = {"yearbuilt": {"order": "ASC"}}
    client.validate_query(order, validate_fields=True)  # fine unpaged
    with pytest.raises(QueryPagingError):
        client.validate_query(order, paging=True, validate_fields=True)
    with pytest.raises(ValueError, match="Field is not queryable") as excinfo:
        client.validate_query({"nope_field": {"eq": "x"}}, paging=True, validate_fields=True)
    assert not isinstance(excinfo.value, QueryPagingError)
    assert requests == []


def test_query_paging_error_is_exported():
    import regrid

    assert regrid.QueryPagingError is QueryPagingError
    assert "QueryPagingError" in regrid.__all__
    assert issubclass(regrid.QueryPagingError, ValueError)


def test_validate_query_paging_error_has_no_context(recording_client):
    client, _ = recording_client
    with pytest.raises(QueryPagingError) as excinfo:
        client.validate_query({"yearbuilt": {"order": "ASC"}}, paging=True, validate_fields=True)
    assert excinfo.value.__context__ is None and excinfo.value.__cause__ is None


def test_deeply_nested_json_is_invalid_input_without_context(recording_client):
    client, requests = recording_client
    deep_list = "[" * DEEP_LOADS_DEPTH + "]" * DEEP_LOADS_DEPTH
    deep_map: dict = {}
    node = deep_map
    for _ in range(DEEP_DUMPS_DEPTH):
        node["a"] = {}
        node = node["a"]
    deep_geometry = {"type": "Point", "coordinates": deep_list, "x": deep_map}
    calls = [
        lambda: client.area(geojson=deep_list),
        lambda: client.area(geojson=deep_geometry),
        lambda: client.query({"yearbuilt": {"eq": deep_map}}),
    ]
    for call in calls:
        with pytest.raises(ValueError) as info:
            call()
        assert info.value.__context__ is None
    assert requests == []


def test_validate_query_checks_limit_and_paging_flag():
    transport = httpx.MockTransport(lambda r: pytest.fail("validate_query must not send requests"))
    with RegridClient(token="t", max_limit=10, transport=transport) as c:
        with pytest.raises(ValueError, match="exceeds configured maximum"):
            c.validate_query({"geoid": {"eq": "1"}}, limit=50)
        c.validate_query({"geoid": {"eq": "1"}}, limit=10)
        c.validate_query({"geoid": {"eq": "1"}}, limit=None)
        for bad in ("false", 0, "x", 1):
            with pytest.raises(ValueError, match="paging"):
                c.validate_query({"geoid": {"eq": "1"}}, paging=bad)


def test_query_accepts_mapping_proxy_geojson(recording_client):
    client, requests = recording_client
    client.query(
        {"geoid": {"eq": "48113"}},
        geojson=MappingProxyType({"type": "Point", "coordinates": [-75.0, 39.9]}),
    )
    assert len(requests) == 1
    assert json.loads(requests[0].url.params["geojson"]) == {
        "type": "Point",
        "coordinates": [-75.0, 39.9],
    }


def test_nested_mapping_proxy_geojson_accepted_by_query_point_and_area(recording_client):
    client, requests = recording_client
    feature = MappingProxyType(
        {
            "type": "Feature",
            "geometry": MappingProxyType({"type": "Point", "coordinates": (-75.0, 39.9)}),
            "properties": MappingProxyType({"nested": (MappingProxyType({"ok": True}),)}),
        }
    )
    expected = {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [-75.0, 39.9]},
        "properties": {"nested": [{"ok": True}]},
    }
    client.query({"geoid": {"eq": "48113"}}, geojson=feature)
    client.point(geojson=feature)
    client.area(geojson=feature)
    assert len(requests) == 3
    for req in requests:
        assert json.loads(req.url.params["geojson"]) == expected


@pytest.mark.parametrize(
    "method,args,route",
    [
        ("point", (40.5, -105.2), "point"),
        ("area", (POINT,), "area"),
        ("address", ("123 Main",), "address"),
        ("apn", ("001-A",), "apn"),
        ("owner", ("Smith",), "owner"),
        ("query", ({"geoid": {"eq": "48113"}},), "query"),
        ("parcel", (UUID,), UUID),
        ("parcel_path", ("/us/co/boulder/1",), "path"),
    ],
)
def test_country_rejected_before_transport_and_us_normalized(recording_client, method, args, route):
    client, requests = recording_client
    lookup = getattr(client, method)
    with pytest.raises(ValueError, match="^Invalid Regrid request parameters$"):
        lookup(*args, country="uk")
    assert client.request_count == 0 and requests == []

    lookup(*args, country="US")
    (request,) = requests
    assert request.url.path == f"/api/v2/parcels/{route}"
    assert request.url.params["return_parcels"] == "true"
    assert "country" not in request.url.params


def test_order_filter_rejected_when_paging_without_validate_fields(recording_client):
    client, requests = recording_client
    with pytest.raises(QueryPagingError) as excinfo:
        client.validate_query({"yearbuilt": {"order": "ASC"}}, paging=True)
    assert excinfo.value.__context__ is None
    assert excinfo.value.__cause__ is None
    assert requests == []

    with pytest.raises(QueryPagingError):
        client.validate_query(
            {"custom_unknown": {"order": "ASC"}},
            paging=True,
            validate_fields=True,
            allow_unknown_fields=True,
        )
    assert requests == []

    with pytest.raises(ValueError, match="order operator cannot be used with offset_id paging"):
        client.query({"yearbuilt": {"order": "ASC"}}, offset_id=0)
    assert requests == []

    client.query({"yearbuilt": {"order": "ASC"}})
    assert len(requests) == 1


def test_report_all_parameters_optional():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"message": "Report received", "id": 123})

    with RegridClient(token="test-token", transport=httpx.MockTransport(handler)) as client:
        assert client.report() == {"message": "Report received", "id": 123}
    (request,) = seen
    assert request.method == "POST"
    assert request.url.path == "/api/v2/report"
    # Omitted optionals are not sent as empty values, in the query or in a body.
    assert request.url.params.multi_items() == []
    assert request.headers["x-regrid-token"] == "test-token"
    assert request.content == b""


def test_geometry_string_skips_plain_json(monkeypatch):
    import regrid.endpoints as endpoints_mod

    calls = []
    real_plain = endpoints_mod._plain_json

    def spy_plain(value):
        calls.append(value)
        return real_plain(value)

    monkeypatch.setattr(endpoints_mod, "_plain_json", spy_plain)
    parsed = endpoints_mod._geometry('{"type":"Point","coordinates":[-105.2,40.5]}')
    assert parsed == POINT
    assert calls == []

    assert endpoints_mod._geometry(MappingProxyType(POINT)) == POINT
    assert len(calls) == 1

    for bad in ('{"type":"Point","coordinates":[NaN,0]}', '{"type":"Point","note":"\\ud800"}'):
        with pytest.raises(ValueError, match="^Invalid Regrid request parameters$") as excinfo:
            endpoints_mod._geometry(bad)
        assert excinfo.value.__context__ is None
        assert excinfo.value.__cause__ is None


def test_get_geometry_routes_serialize_geometry_once(recording_client, monkeypatch):
    client, requests = recording_client
    dumped_values = []
    real_dumps = json.dumps

    def spy_dumps(obj, *args, **kwargs):
        dumped_values.append(obj)
        return real_dumps(obj, *args, **kwargs)

    monkeypatch.setattr(json, "dumps", spy_dumps)

    for call in (
        lambda: client.point(geojson=POINT, method="GET"),
        lambda: client.area(geojson=POINT, method="GET"),
        lambda: client.query({"geoid": {"eq": "48113"}}, geojson=POINT),
    ):
        dumped_values.clear()
        call()
        assert sum(1 for item in dumped_values if item == POINT) == 1

    assert len(requests) == 3
    for req in requests:
        assert json.loads(req.url.params["geojson"]) == POINT

    # Non-ASCII UTF-8 succeeds on GET geometry routes while lone surrogates and bad values fail cleanly.
    note_point = {"type": "Point", "coordinates": [0, 0], "note": "Montréal"}
    client.area(geojson=note_point, method="GET")
    assert json.loads(requests[-1].url.params["geojson"]) == note_point

    before = len(requests)
    for bad_geo in (
        "[]",
        "{}",
        123,
        {"type": 1},
        {"type": ""},
        {"type": "Point", "coordinates": [float("nan"), 0]},
        {"type": "Point", "coordinates": [0, 0], "note": "bad-\ud800"},
        {"type": "Point", "coordinates": object()},
    ):
        with pytest.raises(ValueError, match="^Invalid Regrid request parameters$") as excinfo:
            client.area(geojson=bad_geo, method="GET")
        assert excinfo.value.__context__ is None
        assert excinfo.value.__cause__ is None
    assert len(requests) == before


@pytest.mark.parametrize(
    "bad_geo",
    [
        {1: "bad", "type": "Point", "coordinates": [0, 0]},
        {"type": "Point", "coordinates": [0, 0], "properties": {1: "bad"}},
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [0, 0]},
            "properties": {"nested": [{1: "bad"}]},
        },
    ],
)
def test_geojson_rejects_non_str_keys_top_level_and_nested(recording_client, bad_geo):
    client, requests = recording_client
    for call in (
        lambda: client.point(geojson=bad_geo, method="GET"),
        lambda: client.point(geojson=bad_geo, method="POST"),
        lambda: client.area(geojson=bad_geo, method="GET"),
        lambda: client.area(geojson=bad_geo, method="POST"),
        lambda: client.query({"geoid": {"eq": "48113"}}, geojson=bad_geo),
    ):
        with pytest.raises(ValueError, match="^Invalid Regrid request parameters$") as excinfo:
            call()
        assert excinfo.value.__context__ is None
        assert excinfo.value.__cause__ is None
    assert requests == []


def test_report_details_dict_rejects_lone_surrogate(recording_client):
    client, requests = recording_client
    bad_details = {"note": "bad-\ud800-value"}
    with pytest.raises(ValueError, match="^Invalid Regrid JSON request$") as excinfo:
        client.report(details=bad_details)
    assert excinfo.value.__context__ is None
    assert excinfo.value.__cause__ is None
    assert requests == []


def test_validate_query_offline_happy_path_and_paging_error():
    assert (
        validate_query_offline(
            {"geoid": {"eq": "48113"}},
            validate_fields=True,
            paging=True,
            limit=5,
            max_limit=10,
        )
        is None
    )
    assert (
        validate_query_offline(
            {"custom_unknown": {"eq": "1"}},
            validate_fields=True,
            allow_unknown_fields=True,
        )
        is None
    )
    assert validate_query_offline({"yearbuilt": {"order": "ASC"}}, validate_fields=True) is None
    assert validate_query_offline({"geoid": {"eq": "48113"}}, limit=None, max_limit=10) is None

    with pytest.raises(QueryPagingError) as excinfo:
        validate_query_offline(
            {"yearbuilt": {"order": "ASC"}},
            paging=True,
            validate_fields=True,
        )
    assert excinfo.value.__context__ is None
    assert excinfo.value.__cause__ is None


@pytest.mark.parametrize(
    ("fields", "options"),
    [
        ({"geoid": {"eq": "48113"}}, {"return_count": True}),
        ({"geoid": {"eq": "48113"}}, {"return_parcels": False}),
        ({"geoid": {"eq": "48113"}}, {"offset_id": 0}),
        ({"yearbuilt": {"order": "ASC"}}, {"offset_id": 0}),
    ],
)
def test_validate_query_offline_paging_rejects_pager_conflicts(fields, options):
    with pytest.raises(QueryPagingError) as excinfo:
        validate_query_offline(fields, paging=True, **options)
    assert excinfo.value.__context__ is None
    assert excinfo.value.__cause__ is None
    # Manual cursors and counts remain valid without bounded paging.
    if "yearbuilt" not in fields:
        assert validate_query_offline(fields, **options) is None


@pytest.mark.parametrize(
    "options",
    [{"return_count": "yes"}, {"return_parcels": "no"}, {"offset_id": "abc"}, {"offset_id": -1}],
)
def test_validate_query_offline_paging_keeps_option_type_errors(options):
    with pytest.raises(ValueError, match="^Invalid Regrid request parameters$") as excinfo:
        validate_query_offline({"geoid": {"eq": "48113"}}, paging=True, **options)
    assert not isinstance(excinfo.value, QueryPagingError)


@pytest.mark.parametrize(
    ("fields", "kwargs", "match"),
    [
        ({}, {}, "^Invalid Regrid request parameters$"),
        ({"nope_field": {"eq": "x"}}, {"validate_fields": True}, "Field is not queryable"),
        ({"geoid": {"eq": "48113"}}, {"bogus_option": 1}, "^Invalid Regrid request parameters$"),
        ({"geoid": {"eq": "48113"}}, {"country": "uk"}, "^Invalid Regrid request parameters$"),
        (
            {"postcode": {"eq": "R0B 0J0"}},
            {"country": "ca", "validate_fields": True},
            "^The field catalog currently covers US queries only$",
        ),
        ({"geoid": {"eq": "48113"}}, {"paging": "false"}, "paging must be a boolean"),
        ({"geoid": {"eq": "48113"}}, {"limit": 50, "max_limit": 10}, "exceeds configured maximum"),
        ({"geoid": {"eq": "48113"}}, {"max_limit": 0}, "^Invalid Regrid request parameters$"),
        ({"geoid": {"eq": "48113"}}, {"max_limit": 1001}, "^Invalid Regrid request parameters$"),
        ({"geoid": {"eq": "48113"}}, {"max_limit": True}, "^Invalid Regrid request parameters$"),
    ],
)
def test_validate_query_offline_rejects_invalid_inputs(fields, kwargs, match):
    with pytest.raises(ValueError, match=match) as excinfo:
        validate_query_offline(fields, **kwargs)
    assert not isinstance(excinfo.value, QueryPagingError)


def test_client_validate_query_rejects_max_limit_as_invalid_option(recording_client):
    client, requests = recording_client
    with pytest.raises(ValueError, match="^Invalid Regrid request parameters$"):
        client.validate_query({"geoid": {"eq": "48113"}}, max_limit=5)
    assert requests == []


def test_validate_query_offline_bounds_offset_id():
    assert validate_query_offline({"owner": {"eq": "a"}}, offset_id=(1 << 63) - 1) is None
    for bad_offset in (1 << 63, 10**5000):
        with pytest.raises(ValueError, match="^Invalid Regrid request parameters$") as excinfo:
            validate_query_offline({"owner": {"eq": "a"}}, offset_id=bad_offset)
        assert excinfo.value.__context__ is None
        assert excinfo.value.__cause__ is None


@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("query", ({"owner": {"eq": "a"}},)),
        ("point", (30, -90)),
        ("area", (POINT,)),
    ],
)
def test_endpoints_reject_oversized_offset_id_without_context(recording_client, method, args):
    client, requests = recording_client
    with pytest.raises(ValueError, match="^Invalid Regrid request parameters$") as excinfo:
        getattr(client, method)(*args, offset_id=10**5000)
    assert excinfo.value.__context__ is None
    assert excinfo.value.__cause__ is None
    assert requests == []


def test_query_wire_round_trip_preserves_nested_values_and_repeated_operands(recording_client):
    client, requests = recording_client
    terms = ["", "0007", "a&b=+%#[]", "é", "e\u0301", "東京", "0007"]
    nested = {"1": None, "true": False, "amounts": [0, 2**53 + 1, 1e-20]}
    filters = {"owner": {"in": terms}, "custom": {"eq": nested}}
    before = json.dumps(filters)
    for fields in (filters, dict(reversed(filters.items()))):
        client.validate_query(fields)
        client.query(fields)
    assert client.request_count == len(requests) == 2
    for request in requests:
        params = request.url.params
        assert json.loads(params["fields[owner][in]"]) == terms
        assert json.loads(params["fields[custom][eq]"]) == nested
    assert json.dumps(filters) == before


def test_geojson_string_rejects_duplicate_coordinates(recording_client):
    client, requests = recording_client
    raw = r'{"type":"Point","coordinates":[1,2],"coordin\u0061tes":[3,4]}'
    with pytest.raises(ValueError, match="Invalid Regrid GeoJSON request") as caught:
        client.point(geojson=raw)
    assert caught.value.__context__ is None
    assert not requests


def test_report_rejects_colliding_nested_detail_keys(recording_client):
    client, requests = recording_client
    with pytest.raises(ValueError) as caught:
        client.report(details={"changes": [{1: "first", "1": "second"}]})
    assert caught.value.__context__ is None
    assert requests == []
    assert client.request_count == 0


def test_scalar_filters_preserve_enum_values(recording_client):
    from enum import Enum

    class Owner(str, Enum):  # noqa: UP042 - StrEnum would hide the wire regression.
        NAME = "Peña"

    class Size(int, Enum):
        LARGE = 20

    client, requests = recording_client
    client.query({"owner": {"eq": Owner.NAME, "in": [Owner.NAME]}, "acres": {"gt": Size.LARGE}})
    params = requests[0].url.params
    assert params["fields[owner][eq]"] == json.loads(params["fields[owner][in]"])[0] == "Peña"
    assert params["fields[acres][gt]"] == "20"


def test_schema_uses_string_enum_value(recording_client):
    from enum import Enum

    class Schema(str, Enum):  # noqa: UP042 - StrEnum would hide the wire regression.
        PARCEL = "parcel"

    client, requests = recording_client
    client.schema(Schema.PARCEL, premium_only=True)
    assert requests[0].url.path == "/api/v2/schemas/parcel"


def test_query_does_not_coerce_non_json_geometry_properties(recording_client):
    from dataclasses import dataclass

    @dataclass
    class Note:
        text: str

    geometry = {**POINT, "properties": {"note": Note("private")}}
    client, requests = recording_client
    with pytest.raises(ValueError, match="Invalid Regrid request parameters") as error:
        client.query({"owner": {"eq": "example"}}, geojson=geometry)
    assert error.value.__context__ is None
    assert requests == []


@pytest.mark.parametrize("name", [[], {}])
def test_unhashable_schema_name_is_a_validation_error(recording_client, name):
    client, requests = recording_client
    with pytest.raises(ValueError, match="Unknown schema name"):
        client.schema(name)
    assert requests == []
