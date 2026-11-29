import httpx
import pytest

from regrid import (
    AuthenticationError,
    RegridClient,
    RegridDecodeError,
    RegridError,
    RegridHTTPError,
)

TOKEN = "secret-token-that-must-not-leak"


def client_for(handler, **kwargs):
    return RegridClient(token=TOKEN, transport=httpx.MockTransport(handler), **kwargs)


def test_address_sends_auth_scope_and_bounded_default():
    def handler(request):
        assert request.url.path == "/api/v2/parcels/address"
        assert request.url.params["token"] == TOKEN
        assert request.url.params["query"] == "123 Main St"
        assert request.url.params["path"] == "/us/tx/dallas"
        assert request.url.params["limit"] == "1"
        return httpx.Response(200, json={"parcels": {"features": []}})

    with client_for(handler) as client:
        assert client.address("123 Main St", path="/us/tx/dallas") == {"parcels": {"features": []}}


def test_public_schema_requires_no_token_and_never_sends_one():
    requests = []

    def handler(request):
        requests.append(request)
        assert request.url.path == "/api/v2/schemas/parcel"
        assert "token" not in request.url.params
        return httpx.Response(200, json={"fields": []})

    for token in (None, TOKEN):
        with RegridClient(token=token, transport=httpx.MockTransport(handler)) as client:
            assert client.schema() == {"fields": []}
    assert len(requests) == 2


def test_authenticated_endpoint_rejects_missing_token_before_network():
    def handler(request):
        pytest.fail("Unauthenticated request reached transport")

    with RegridClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(AuthenticationError):
            client.address("123 Main St")


@pytest.mark.parametrize("limit", [0, -1, 1001, True, 1.5, "5", [5]])
def test_invalid_limit_rejected_before_network(limit):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={})

    with client_for(handler) as client:
        with pytest.raises(ValueError, match="^Invalid Regrid request parameters$"):
            client.address("123 Main St", limit=limit)
    assert seen == []


@pytest.mark.parametrize("limit", [1, 1000])
def test_limit_bounds_are_inclusive(limit):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={})

    with client_for(handler) as client:
        client.address("123 Main St", limit=limit)
    assert seen[0].url.params["limit"] == str(limit)


def test_custom_max_limit_is_enforced():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={})

    with client_for(handler, max_limit=10) as client:
        with pytest.raises(ValueError, match="^Parcel limit exceeds configured maximum$"):
            client.address("123 Main St", limit=11)
        assert seen == []
        client.address("123 Main St", limit=10)
    assert seen[0].url.params["limit"] == "10"


@pytest.mark.parametrize("status", [401, 403, 429, 500])
def test_http_errors_are_redacted_and_not_retried(status):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status, text=f"Failed token={TOKEN} URL={request.url}")

    with client_for(handler) as client:
        with pytest.raises(RegridHTTPError) as caught:
            client.address("123 Main St")
    assert isinstance(caught.value, RegridError)
    assert caught.value.status_code == status
    assert TOKEN not in str(caught.value)
    assert TOKEN not in repr(caught.value)
    assert len(calls) == 1


def test_transport_failure_is_redacted_and_not_retried():
    calls = []

    def handler(request):
        calls.append(request)
        raise httpx.ConnectError(f"Failed URL {request.url}", request=request)

    with client_for(handler) as client:
        with pytest.raises(RegridError) as caught:
            client.address("123 Main St")
    assert TOKEN not in str(caught.value)
    assert TOKEN not in repr(caught.value)
    assert len(calls) == 1


def test_malformed_json_is_wrapped_without_exposing_response():
    with client_for(lambda request: httpx.Response(200, text=f"not json {TOKEN}")) as client:
        with pytest.raises(RegridDecodeError) as caught:
            client.address("123 Main St")
    assert TOKEN not in str(caught.value)
    assert TOKEN not in repr(caught.value)


def test_point_preserves_coordinate_order():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"parcels": {"features": []}})

    with client_for(handler) as client:
        assert client.point(40.5, -105.2, limit=1) == {"parcels": {"features": []}}
    (request,) = seen
    assert request.method == "GET"
    assert request.url.path == "/api/v2/parcels/point"
    assert dict(request.url.params) == {
        "lat": "40.5",
        "lon": "-105.2",
        "limit": "1",
        "return_parcels": "true",
        "token": TOKEN,
    }


def test_redirect_is_not_followed_or_forwarded():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(302, headers={"Location": "https://other.example/collect"})

    with client_for(handler) as client:
        with pytest.raises(RegridHTTPError) as caught:
            client.address("123 Main St")
    assert caught.value.status_code == 302
    assert len(requests) == 1
    assert requests[0].url.host == "app.regrid.com"


@pytest.mark.parametrize("exception_type", [httpx.ReadTimeout, httpx.RemoteProtocolError])
def test_network_error_traceback_does_not_disclose_token(exception_type):
    import traceback

    def handler(request):
        raise exception_type(f"Failed {request.url}", request=request)

    with client_for(handler) as client:
        with pytest.raises(RegridError) as caught:
            client.address("123 Main St")
    rendered = "".join(traceback.format_exception(caught.value))
    assert TOKEN not in rendered


def test_transport_error_does_not_retain_token_bearing_context():
    def handler(request):
        raise httpx.ConnectError("boom", request=request)

    with client_for(handler) as client:
        with pytest.raises(RegridError) as excinfo:
            client.address("1 Main St")
    assert excinfo.value.__context__ is None
    assert excinfo.value.__cause__ is None


def test_decode_error_does_not_retain_response_body_context():
    def handler(request):
        return httpx.Response(200, content=b"not json SECRET-BODY")

    with client_for(handler) as client:
        with pytest.raises(RegridDecodeError) as excinfo:
            client.address("1 Main St")
    assert excinfo.value.__context__ is None
    assert excinfo.value.__cause__ is None


def test_send_sanitizes_unicode_encode_error_from_transport():
    import traceback

    def handler(request):
        raise UnicodeEncodeError("utf-8", "secret-token", 0, 1, "surrogates not allowed")

    with client_for(handler) as client:
        with pytest.raises(RegridError, match="^Regrid transport request failed$") as excinfo:
            client.address("1 Main St")
    assert "secret-token" not in str(excinfo.value)
    assert "secret-token" not in "".join(traceback.format_exception(excinfo.value))
    assert excinfo.value.__context__ is None
    assert excinfo.value.__cause__ is None


def test_send_sanitizes_unicode_error_on_unvalidated_surrogate_param():
    import traceback

    def handler(request):
        pytest.fail("Request with lone surrogate should fail during encoding before handler")

    bad_params = {"query": "bad-\ud800-payload"}
    with client_for(handler) as client:
        with pytest.raises(RegridError, match="^Regrid transport request failed$") as excinfo:
            client._send(
                "GET",
                client.base_url + "/parcels/address",
                params=bad_params,
            )
    rendered = "".join(traceback.format_exception(excinfo.value))
    assert "bad-" not in str(excinfo.value)
    assert TOKEN not in str(excinfo.value)
    assert "bad-" not in rendered
    assert TOKEN not in rendered
    assert excinfo.value.__context__ is None
    assert excinfo.value.__cause__ is None


def test_send_sanitizes_invalid_url_without_leaking_token(monkeypatch):
    import traceback

    with client_for(lambda request: httpx.Response(200, json={})) as client:

        def raise_invalid_url(*args, **kwargs):
            raise httpx.InvalidURL(f"Bad URL https://app.regrid.com/?token={TOKEN}")

        monkeypatch.setattr(client._http, "request", raise_invalid_url)
        with pytest.raises(RegridError, match="^Regrid transport request failed$") as excinfo:
            client.address("1 Main St")
    rendered = "".join(traceback.format_exception(excinfo.value))
    assert TOKEN not in str(excinfo.value)
    assert TOKEN not in rendered
    assert excinfo.value.__context__ is None
    assert excinfo.value.__cause__ is None
