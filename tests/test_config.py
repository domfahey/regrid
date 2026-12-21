import traceback

import httpx
import pytest
from http_fixtures import response_transport
from pydantic import SecretStr

from regrid import RegridClient, RegridDecodeError, TypedRegridClient
from regrid.config import ClientSettings, TileRequest, validate_limit


@pytest.mark.parametrize("client_class", [RegridClient, TypedRegridClient])
@pytest.mark.parametrize(
    "kwargs",
    [
        {"token": {"secret-value": "do-not-print"}},
        {"base_url": "https://secret-value:do-not-print@example.com"},
        {"timeout": "secret-value"},
        {"default_limit": 10, "max_limit": 5},
        {"base_url": "https://example.com:invalid"},
    ],
)
def test_configuration_validation_does_not_retain_sensitive_errors(client_class, kwargs):
    with pytest.raises(ValueError) as caught:
        client_class(**kwargs)
    assert "secret-value" not in "".join(traceback.format_exception(caught.value))
    assert caught.value.__context__ is None
    assert caught.value.__cause__ is None


def test_token_stays_masked_until_transport():
    def handler(request):
        assert request.headers["x-regrid-token"] == "private-test-placeholder"
        assert "token" not in request.url.params
        return httpx.Response(200, json={"usage": {}})

    with RegridClient("private-test-placeholder", transport=httpx.MockTransport(handler)) as client:
        assert "private-test-placeholder" not in repr(client._token)
        assert client.usage() == {"usage": {}}


@pytest.mark.parametrize("client_class", [RegridClient, TypedRegridClient])
@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e9999"])
def test_nonfinite_upstream_json_is_rejected_instead_of_lost(client_class, number):
    body = '{"usage": {}, "county_extra": ["private-record", ' + number + "]}"
    transport = response_transport([httpx.Response(200, text=body)])
    with client_class("test-placeholder", transport=transport) as client:
        with pytest.raises(RegridDecodeError, match="invalid JSON") as caught:
            client.usage()
        assert client.request_count == 1
    assert "private-record" not in "".join(traceback.format_exception(caught.value))
    assert caught.value.__context__ is None


@pytest.mark.parametrize("client_class", [RegridClient, TypedRegridClient])
def test_finite_response_numbers_are_preserved(client_class):
    payload = {
        "usage": {"cycle_usage": {"requests": 1}},
        "county_extra": [0.125, 1e-25, 9007199254740993],
    }
    with client_class("test-placeholder", transport=response_transport([payload])) as client:
        result = client.usage()
    actual = result.to_dict() if client_class is TypedRegridClient else result
    assert actual == payload
    assert type(actual["county_extra"][-1]) is int


@pytest.mark.parametrize("field", ["base_url", "tiles_base_url"])
@pytest.mark.parametrize(
    "bad_url",
    [
        "https://app.regrid.com/api/v2?",
        "https://app.regrid.com/api/v2#",
        "https://:@app.regrid.com/api/v2",
        "https://@app.regrid.com/api/v2",
        "https://app.regrid.com/api/v2 ",
        "https://app.regrid.com/api\u00a0v2",
        "https://app.regrid.com/api\\v2",
        "https://app.regrid.com/api/v2\x00",
        "https://app.regrid.com/api/v2\x1f",
        "https://app.regrid.com/api/v2\x7f",
    ],
)
def test_service_url_rejects_empty_delimiters(field, bad_url):
    with pytest.raises(ValueError, match="Service URLs must be HTTPS"):
        ClientSettings(**{field: bad_url})


@pytest.mark.parametrize("field", ["base_url", "tiles_base_url"])
@pytest.mark.parametrize(
    "bad_url",
    [
        "https://app.regrid.com:0/api/v2",
        "https://app.regrid.com:65536/api/v2",
        "https://app.regrid.com:99999/api/v2",
        "https://tiles.regrid.com:0",
        "https://tiles.regrid.com:65536",
        "https://tiles.regrid.com:99999",
    ],
)
def test_service_url_rejects_out_of_range_ports(field, bad_url):
    with pytest.raises(ValueError, match="Service URLs must be HTTPS"):
        ClientSettings(**{field: bad_url})


@pytest.mark.parametrize("field", ["base_url", "tiles_base_url"])
@pytest.mark.parametrize(
    "good_url",
    [
        "https://app.regrid.com/api/v2",
        "https://tiles.regrid.com",
        "https://app.regrid.com/api/v2/",
        "https://localhost:8443/api/v2",
        "https://localhost:1/api/v2",
        "https://localhost:65535/api/v2",
    ],
)
def test_service_url_accepts_plain_https_origins(field, good_url):
    settings = ClientSettings(**{field: good_url})
    assert getattr(settings, field) == good_url.rstrip("/")


@pytest.mark.parametrize("client_class", [RegridClient, TypedRegridClient])
@pytest.mark.parametrize(
    "bad_token",
    [
        "secret-\ud800-token",
        "secret-\r\nX-Injected: 1",
        "secret-\ntoken",
        "secret-\rtoken",
        "secret-\x00token",
        "secret-\x1ftoken",
        "secret-\x7ftoken",
        " secret-token",
        "secret-token ",
        "secret token",
        "secret\ttoken",
        "secret\u00a0token",
        "secret-café",
    ],
)
def test_token_with_unsafe_header_characters_is_rejected_without_leaking_token(
    client_class, bad_token
):
    with pytest.raises(ValueError) as caught:
        client_class(token=bad_token)
    assert "secret" not in str(caught.value)
    assert "secret" not in "".join(traceback.format_exception(caught.value))
    assert caught.value.__context__ is None
    assert caught.value.__cause__ is None


@pytest.mark.parametrize("blank_token", ["", "   ", "\t\n"])
def test_empty_or_blank_token_is_rejected(blank_token):
    with pytest.raises(ValueError, match="token must not be empty"):
        ClientSettings(token=SecretStr(blank_token))
    with pytest.raises(ValueError, match="Invalid Regrid request parameters"):
        RegridClient(token=blank_token)


def test_tile_request_bounds_and_retina_validation():
    assert TileRequest(z=10, x=0, y=0).format == "mvt"
    assert TileRequest(z=10, x=1023, y=1023, format="png", retina=True).retina is True
    with pytest.raises(ValueError, match="Tile coordinates exceed the zoom grid"):
        TileRequest(z=10, x=1024, y=0)
    with pytest.raises(ValueError, match="Tile coordinates exceed the zoom grid"):
        TileRequest(z=10, x=0, y=1024)
    with pytest.raises(ValueError, match="Retina tiles require PNG"):
        TileRequest(z=10, x=0, y=0, format="mvt", retina=True)


def test_validate_limit_checks_configured_maximum():
    assert validate_limit(5, 10) == 5
    with pytest.raises(ValueError, match="Parcel limit exceeds configured maximum"):
        validate_limit(11, 10)
