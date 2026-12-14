"""Boundary and invalid-response checks that prevent accidental API calls."""

import json

import httpx
import pytest
from http_fixtures import response_transport

from regrid import RegridClient, RegridDecodeError, RegridError

GENERIC = "Invalid Regrid request parameters"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"token": ""},
        {"token": "   "},
        {"token": 123},
        {"timeout": True},
        {"timeout": float("inf")},
        {"timeout": -1},
        {"base_url": "http://example.com"},
        {"base_url": "https://example.com?token=x"},
        {"base_url": "https://example.com#fragment"},
        {"tiles_base_url": "https://user:password@example.com"},
        {"default_limit": 0},
        {"max_limit": 1001},
    ],
)
def test_reject_invalid_client_configuration(kwargs):
    with pytest.raises(ValueError) as caught:
        RegridClient(**kwargs)
    assert str(caught.value) == "Invalid Regrid request parameters"


@pytest.mark.parametrize(
    "payload,error",
    [
        ([], RegridDecodeError),
        ({"status": "error", "message": "sensitive upstream message"}, RegridError),
    ],
    ids=["non-object", "api-error"],
)
def test_reject_unexpected_response_without_disclosing_body(payload, error):
    with RegridClient(
        "test-placeholder",
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=payload)),
    ) as client:
        with pytest.raises(error) as caught:
            client.usage()
    assert type(caught.value) is error
    assert str(caught.value) == (
        "Expected a JSON object from Regrid"
        if error is RegridDecodeError
        else "Regrid reported an API error"
    )


@pytest.mark.parametrize(
    "method,kwargs,error,message",
    [
        ("tilejson", {"format": "jpg"}, ValueError, "format must be mvt or png"),
        ("tile", {"z": 10, "x": 0, "y": 0, "format": "jpg"}, ValueError, GENERIC),
        ("tile", {"z": 10, "x": 0, "y": 0, "retina": "yes"}, ValueError, GENERIC),
        ("area", {"geojson": "broken"}, ValueError, "Invalid Regrid GeoJSON request"),
        ("area", {"geojson": "[]"}, ValueError, GENERIC),
        ("area", {"geojson": {}}, ValueError, GENERIC),
        (
            "area",
            {"geojson": {"type": "Point", "coordinates": [0, 0]}, "method": "DELETE"},
            ValueError,
            GENERIC,
        ),
        ("point", {"lat": 1, "lon": 2, "method": "DELETE"}, ValueError, GENERIC),
        ("point", {"lat": 1, "lon": 2, "offset_id": -1}, ValueError, GENERIC),
        ("point", {"lat": 1, "lon": 2, "offset_id": True}, ValueError, GENERIC),
        ("query", {"fields": {"owner": {"eq": float("inf")}}}, ValueError, GENERIC),
        ("query", {"fields": {"owner": {"illegal[eq]": "name"}}}, ValueError, GENERIC),
        ("query", {"fields": {"owner": {}}}, ValueError, GENERIC),
        ("schema", {"premium_only": "true"}, ValueError, GENERIC),
        ("usage", {"detailed": "yes"}, TypeError, "detailed must be a boolean"),
    ],
)
def test_invalid_arguments_never_reach_transport(method, kwargs, error, message):
    def unexpected_request(request):
        pytest.fail("Invalid arguments reached the network")

    with RegridClient(
        "test-placeholder", transport=httpx.MockTransport(unexpected_request)
    ) as client:
        with pytest.raises(error) as caught:
            getattr(client, method)(**kwargs)
    assert str(caught.value) == message


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_string_geometry_roundtrips_and_null_options_are_omitted(method):
    seen = []
    transport = response_transport([{"count": 1}], seen=seen)
    with RegridClient("test-placeholder", transport=transport) as client:
        assert client.area(
            '{"type": "Point", "coordinates": [0, 0]}',
            method=method,
            radius=None,
            offset_id=0,
            return_count=True,
        ) == {"count": 1}
    (request,) = seen
    assert request.method == method
    assert request.url.path == "/api/v2/parcels/area"
    expected = {
        "limit": "5",
        "return_parcels": "true",
        "return_count": "true",
        "offset_id": "0",
    }
    if method == "GET":
        expected["geojson"] = '{"type":"Point","coordinates":[0,0]}'
        assert request.content == b""
    else:
        assert json.loads(request.content) == {"geojson": {"type": "Point", "coordinates": [0, 0]}}
    assert sorted(request.url.params.multi_items()) == sorted(expected.items())
    assert request.headers["x-regrid-token"] == "test-placeholder"
