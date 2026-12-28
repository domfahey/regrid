"""UTFGrid discovery, exact wire contracts, and credential-boundary regressions."""

import traceback

import httpx
import pytest
from http_fixtures import response_transport

from regrid import AuthenticationError, RegridClient, RegridDecodeError, RegridHTTPError

TOKEN = "active-test-token"
GRID = {"grid": [" !", "!!"], "keys": ["", "parcel-1"], "data": {"parcel-1": {"apn": "001"}}}


def test_grid_discovery_and_token_replacement():
    seen = []

    def handler(request):
        seen.append(request)
        if len(seen) == 1:
            assert request.method == "GET"
            assert request.url.path == "/api/v1/parcels"
            assert dict(request.url.params) == {"token": TOKEN}
            assert "x-regrid-token" not in request.headers
            return httpx.Response(
                200,
                json={
                    "grid": "https://tiles.regrid.com/utf/{z}/{x}/{y}.json?token=old-secret&token=other-secret&resolution=4"
                },
            )
        assert request.method == "GET"
        assert request.url.path == "/utf/10/12/34.json"
        assert request.url.params.multi_items() == [("resolution", "4"), ("token", TOKEN)]
        assert "x-regrid-token" not in request.headers
        assert request.content == b""
        return httpx.Response(200, json=GRID)

    with RegridClient(TOKEN, transport=httpx.MockTransport(handler)) as client:
        assert client.grid(10, 12, 34) == GRID
    assert len(seen) == 2


@pytest.mark.parametrize(
    ("metadata", "filename"),
    [
        ({"grid": "/utf/{z}/{x}/{y}.json?token={token}"}, "1.json"),
        ({"grid": ["utf/{z}/{x}/{y}.json", "https://unused.invalid/{z}/{x}/{y}"]}, "1.json"),
        ({"grids": ["https://tiles.regrid.com/utf/{z}/{x}/{y}.json"]}, "1.json"),
        ({"grid": None, "grids": ["/utf/{z}/{x}/{y}.json"]}, "1.json"),
        ({"grid": "https://tiles.regrid.com/utf/{z}/{x}/{y}@2x.json"}, "1@2x.json"),
    ],
)
def test_explicit_metadata_needs_only_one_request(metadata, filename):
    seen = []
    with RegridClient(TOKEN, transport=response_transport([GRID], seen=seen)) as client:
        assert client.grid(10, 0, 1, metadata=metadata) == GRID
        assert client.request_count == 1
    (request,) = seen
    assert request.method == "GET"
    assert str(request.url) == f"https://tiles.regrid.com/utf/10/0/{filename}?token={TOKEN}"


def test_custom_origin_relative_path_query_values_and_empty_grid():
    empty = {"grid": [], "keys": [], "data": {}}
    seen = []

    def handler(request):
        seen.append(request)
        assert request.url.scheme == "https"
        assert request.url.host == "tiles.example.test"
        assert request.url.port == 8443
        assert request.url.path == "/service/grid/10/1/0"
        assert request.url.params.multi_items() == [
            ("layer", "a"),
            ("layer", "b"),
            ("layer", "c"),
            ("label", "parcel grid#1"),
            ("token", TOKEN),
        ]
        return httpx.Response(200, json=empty)

    metadata = {
        "grid": "grid/{z}/{x}/{y}?layer=a&Token=old-secret&layer=b&layer=c"
        "&%74oken=older-secret&label=parcel%20grid%231"
    }
    with RegridClient(
        TOKEN,
        tiles_base_url="https://tiles.example.test:8443/service",
        transport=httpx.MockTransport(handler),
    ) as client:
        assert client.grid(10, 1, 0, metadata=metadata) == empty
    assert len(seen) == 1


@pytest.mark.parametrize(
    "template",
    [
        "grid/{z}/{x}/{y}",
        "/service/grid/{z}/{x}/{y}",
        "https://tiles.example.test/service/grid/{z}/{x}/{y}",
    ],
)
def test_path_prefixed_base_accepts_templates_inside_service(template):
    seen = []
    with RegridClient(
        TOKEN,
        tiles_base_url="https://tiles.example.test/service",
        transport=response_transport([GRID], seen=seen),
    ) as client:
        assert client.grid(10, 1, 0, metadata={"grid": template}) == GRID
    (request,) = seen
    assert request.url.path == "/service/grid/10/1/0"


def test_path_prefixed_base_accepts_singly_encoded_characters():
    seen = []
    with RegridClient(
        TOKEN,
        tiles_base_url="https://tiles.example.test/service",
        transport=response_transport([GRID], seen=seen),
    ) as client:
        template = "/service/100%25%20grid/{z}/{x}/{y}?label=a%252fb"
        assert client.grid(10, 1, 0, metadata={"grid": template}) == GRID
    (request,) = seen
    assert request.url.path == "/service/100% grid/10/1/0"
    assert request.url.params["label"] == "a%2fb"


@pytest.mark.parametrize(
    "template",
    [
        "/internal-app/{z}/{x}/{y}",
        "/service-other/{z}/{x}/{y}",
        "/service",
        "../internal-app/{z}/{x}/{y}",
        "/service/../internal-app/{z}/{x}/{y}",
        "/service/%2e%2e/internal-app/{z}/{x}/{y}",
        "/service/grid%2F..%2F..%2Finternal-app/{z}/{x}/{y}",
        "/service/%252e%252e/internal-app/{z}/{x}/{y}",
        "/service/%25252E%25252E/internal-app/{z}/{x}/{y}",
        "/service/%25%32%65%25%32%65/internal-app/{z}/{x}/{y}",
        "/service/..%252finternal-app/{z}/{x}/{y}",
        "/service/..%255cinternal-app/{z}/{x}/{y}",
        "https://tiles.example.test/internal-app/{z}/{x}/{y}",
    ],
)
def test_path_prefixed_base_rejects_templates_outside_service(template):
    with RegridClient(
        TOKEN,
        tiles_base_url="https://tiles.example.test/service",
        transport=response_transport([]),
    ) as client:
        with pytest.raises(ValueError, match="^Unsafe UTFGrid endpoint in TileJSON$") as caught:
            client.grid(10, 0, 0, metadata={"grid": template})
        assert client.request_count == 0
    assert caught.value.__context__ is None


MISSING = "TileJSON must advertise a UTFGrid endpoint"
UNSAFE = "Unsafe UTFGrid endpoint in TileJSON"
NOT_OBJECT = "UTFGrid metadata must be a TileJSON object"


@pytest.mark.parametrize(
    ("metadata", "message"),
    [
        ({}, MISSING),
        ({"grid": None}, MISSING),
        ({"grid": []}, MISSING),
        ({"grid": [""]}, MISSING),
        ({"grid": [1]}, MISSING),
        ({"grid": ["/utf/{z}/{x}/{y}", " "]}, MISSING),
        ({"grid": " "}, MISSING),
        ({"grid": 42}, MISSING),
        ([], NOT_OBJECT),
        ({"grid": "https://evil.example/{z}/{x}/{y}?token=secret-marker"}, UNSAFE),
        ({"grid": "//evil.example/{z}/{x}/{y}"}, UNSAFE),
        ({"grid": "http://tiles.regrid.com/{z}/{x}/{y}"}, UNSAFE),
        ({"grid": "https://tiles.regrid.com:8443/{z}/{x}/{y}"}, UNSAFE),
        ({"grid": "https://secret-marker@tiles.regrid.com/{z}/{x}/{y}"}, UNSAFE),
        ({"grid": "https://@tiles.regrid.com/{z}/{x}/{y}"}, UNSAFE),
        ({"grid": "https://:@tiles.regrid.com/{z}/{x}/{y}"}, UNSAFE),
        ({"grid": "//:@tiles.regrid.com/{z}/{x}/{y}"}, UNSAFE),
        ({"grid": "https://tiles.regrid.com/{z}/{x}/{y}#secret-marker"}, UNSAFE),
        ({"grid": "https://tiles.regrid.com/{z}/{x}/{y}#"}, UNSAFE),
        ({"grid": "https://tiles.regrid.com/{z}/{x}/{y}/{unknown}"}, UNSAFE),
        ({"grid": "https://tiles.regrid.com/{z.__class__}/{x}/{y}"}, UNSAFE),
        ({"grid": "https://tiles.regrid.com/{z}/{x}/{y}/%7Bunknown%7D"}, UNSAFE),
        ({"grid": "https://tiles.regrid.com/{z}/{x}/{y}/%5Cevil"}, UNSAFE),
        ({"grid": "/utf/{z}/{x}/{y}?label=parcel%0Asecret-marker"}, UNSAFE),
        ({"grid": "/utf/{z}/{x}/{y}/%7F"}, UNSAFE),
        ({"grid": "https://tiles.regrid.com/\n/{z}/{x}/{y}"}, UNSAFE),
        ({"grid": "https://xn--a.test/grid?token=secret-marker"}, UNSAFE),
        ({"grid": "https://tiles.regrid.com:bad/{z}/{x}/{y}?token=secret-marker"}, UNSAFE),
    ],
)
def test_unsafe_or_missing_template_fails_before_network(metadata, message):
    with RegridClient(TOKEN, transport=response_transport([])) as client:
        with pytest.raises(ValueError) as caught:
            client.grid(10, 0, 0, metadata=metadata)
        assert client.request_count == 0
    assert str(caught.value) == message
    assert "secret-marker" not in "".join(traceback.format_exception(caught.value))
    assert caught.value.__context__ is None


@pytest.mark.parametrize(
    "coords", [(9, 0, 0), (22, 0, 0), (10, -1, 0), (10, 0, 1024), (True, 0, 0)]
)
def test_invalid_coordinates_do_not_even_discover_metadata(coords):
    with RegridClient(TOKEN, transport=response_transport([])) as client:
        with pytest.raises(ValueError, match="^Invalid Regrid request parameters$"):
            client.grid(*coords)


@pytest.mark.parametrize(
    "response,error",
    [
        (httpx.Response(302, headers={"Location": "https://evil.example/token"}), RegridHTTPError),
        (httpx.Response(401, text=TOKEN), AuthenticationError),
        (httpx.Response(200, text="invalid-json " + TOKEN), RegridDecodeError),
        (httpx.Response(200, json=[]), RegridDecodeError),
    ],
)
def test_grid_transport_errors_are_safe_and_not_retried(response, error):
    with RegridClient(TOKEN, transport=response_transport([response])) as client:
        with pytest.raises(error) as caught:
            client.grid(10, 0, 0, metadata={"grid": "/grid/{z}/{x}/{y}"})
        assert client.request_count == 1
    assert type(caught.value) is error
    if isinstance(caught.value, RegridHTTPError):
        assert caught.value.status_code == response.status_code
    assert TOKEN not in "".join(traceback.format_exception(caught.value))
    assert caught.value.__context__ is None


@pytest.mark.parametrize("grid", ["", " ", 42, [], [""]])
def test_explicit_invalid_grid_does_not_fall_back_to_grids(grid):
    def handler(request):
        pytest.fail("Invalid explicit grid fell back to grids")

    metadata = {"grid": grid, "grids": ["https://tiles.regrid.com/utf/{z}/{x}/{y}.json"]}
    with RegridClient(TOKEN, transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError, match="TileJSON must advertise a UTFGrid endpoint"):
            client.grid(10, 0, 1, metadata=metadata)


def test_grid_substitutes_numeric_coordinate_values():
    from enum import Enum

    class Index(int, Enum):
        COLUMN = 5

    seen = []
    with RegridClient(TOKEN, transport=response_transport([GRID], seen=seen)) as client:
        client.grid(10, Index.COLUMN, 2, metadata={"grid": "/grid/{z}/{x}/{y}"})
    assert seen[0].url.path == "/grid/10/5/2"
