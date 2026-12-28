import httpx
import pytest
from http_fixtures import response_transport

from regrid import RegridClient


@pytest.mark.parametrize(
    ("format", "retina", "suffix"),
    [
        ("mvt", False, ".mvt"),
        ("png", False, ".png"),
        ("png", True, "@2x.png"),
    ],
)
def test_tile_paths_and_binary_response(format, retina, suffix):
    payload = b"\x00\xff\x01tile"
    seen = []

    transport = response_transport([httpx.Response(200, content=payload)], seen=seen)
    with RegridClient(token="tile-token", transport=transport) as client:
        assert client.tile(10, 123, 456, format=format, retina=retina) == payload
    (request,) = seen
    assert request.method == "GET"
    assert request.url.host == "tiles.regrid.com"
    assert request.url.path == f"/api/v1/parcels/10/123/456{suffix}"
    assert request.url.params.multi_items() == [("token", "tile-token")]
    assert "x-regrid-token" not in request.headers


@pytest.mark.parametrize(("z", "edge"), [(10, 1023), (21, 2**21 - 1)])
def test_empty_tile_at_largest_valid_coordinate_returns_empty_bytes(z, edge):
    seen = []
    transport = response_transport([httpx.Response(204)], seen=seen)
    with RegridClient(token="tile-token", transport=transport) as client:
        assert client.tile(z, edge, edge) == b""
        assert client.request_count == 1
    (request,) = seen
    assert request.url.path == f"/api/v1/parcels/{z}/{edge}/{edge}.mvt"


@pytest.mark.parametrize(
    ("format", "expected"),
    [("mvt", {"format": "mvt", "token": "tile-token"}), ("png", {"token": "tile-token"})],
)
def test_tilejson_preserves_metadata_and_only_sends_format_for_vectors(format, expected):
    metadata = {
        "tiles": ["https://tiles.example/{z}/{x}/{y}." + format],
        "minzoom": 10,
        "maxzoom": 21,
    }
    seen = []
    with RegridClient("tile-token", transport=response_transport([metadata], seen=seen)) as client:
        assert client.tilejson(format=format) == metadata
    (request,) = seen
    assert request.method == "GET"
    assert request.url.host == "tiles.regrid.com"
    assert request.url.path == "/api/v1/parcels"
    assert sorted(request.url.params.multi_items()) == sorted(expected.items())
    assert "x-regrid-token" not in request.headers


@pytest.mark.parametrize(
    ("z", "x", "y"),
    [
        (9, 0, 0),
        (22, 0, 0),
        (10, -1, 0),
        (10, 0, -1),
        (10, 1024, 0),
        (10, 0, 1024),
        (21, 2**21, 0),
        (21, 0, 2**21),
        (10.5, 0, 0),
        (10, True, 0),
    ],
)
def test_invalid_tile_coordinates_never_send_request(z, x, y):
    with RegridClient(token="tile-token", transport=response_transport([])) as client:
        with pytest.raises(ValueError, match="^Invalid Regrid request parameters$"):
            client.tile(z, x, y)
        assert client.request_count == 0


def test_retina_vector_is_rejected():
    with RegridClient(token="tile-token", transport=response_transport([])) as client:
        with pytest.raises(ValueError, match="^Invalid Regrid request parameters$"):
            client.tile(10, 0, 0, format="mvt", retina=True)
        assert client.request_count == 0


def test_tile_path_uses_validated_values():
    from enum import Enum

    class Format(str, Enum):  # noqa: UP042 - StrEnum would hide the wire regression.
        RASTER = "png"

    class Zoom(int, Enum):
        COUNTY = 10

    seen = []
    with RegridClient("mock", transport=response_transport([{}], seen=seen)) as client:
        client.tile(Zoom.COUNTY, 1, 2, format=Format.RASTER, retina=True)
    assert seen[0].url.path == "/api/v1/parcels/10/1/2@2x.png"


@pytest.mark.parametrize("value", [[], {}])
def test_unhashable_tilejson_format_is_a_validation_error(value):
    with RegridClient("mock", transport=response_transport([])) as client:
        with pytest.raises(ValueError, match="format must be mvt or png"):
            client.tilejson(format=value)
        assert client.request_count == 0
