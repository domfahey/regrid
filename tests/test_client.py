import traceback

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
        assert request.headers["x-regrid-token"] == TOKEN
        assert "token" not in request.url.params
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
        assert "x-regrid-token" not in request.headers
        assert "authorization" not in request.headers
        assert all(TOKEN not in value for value in request.headers.values())
        assert request.content == b""
        return httpx.Response(200, json={"fields": []})

    for token in (None, TOKEN):
        with RegridClient(token=token, transport=httpx.MockTransport(handler)) as client:
            assert client.schema() == {"fields": []}
    assert len(requests) == 2


def test_authenticated_endpoint_rejects_missing_token_before_network():
    def handler(request):
        pytest.fail("Unauthenticated request reached transport")

    with RegridClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(AuthenticationError) as caught:
            client.address("123 Main St")
        assert caught.value.status_code == 401
        assert client.request_count == 0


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


@pytest.mark.parametrize(
    "status,error",
    [
        (401, AuthenticationError),
        (403, AuthenticationError),
        (429, RegridHTTPError),
        (500, RegridHTTPError),
    ],
)
def test_http_errors_are_classified_redacted_and_not_retried(status, error):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status, text=f"private-response {TOKEN}")

    with client_for(handler) as client:
        with pytest.raises(RegridHTTPError) as caught:
            client.address("123 Main St")
    # AuthenticationError is itself a RegridHTTPError. Callers distinguish
    # invalid credentials from throttling and server failures.
    assert type(caught.value) is error
    assert caught.value.status_code == status
    assert str(caught.value) == f"Regrid returned HTTP {status}"
    assert "private-response" not in repr(caught.value) and TOKEN not in repr(caught.value)
    assert client.request_count == len(calls) == 1


@pytest.mark.parametrize(
    "exception_type", [httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError]
)
def test_transport_failure_is_redacted_and_not_retried(exception_type):
    calls = []

    def handler(request):
        calls.append(request)
        header_token = request.headers["x-regrid-token"]
        assert header_token == TOKEN
        raise exception_type(f"Failed URL {request.url} token={header_token}", request=request)

    with client_for(handler) as client:
        with pytest.raises(RegridError, match="^Regrid transport request failed$") as caught:
            client.address("123 Main St")
    assert TOKEN not in "".join(traceback.format_exception(caught.value))
    assert TOKEN not in repr(caught.value)
    assert caught.value.__context__ is None and caught.value.__cause__ is None
    assert client.request_count == len(calls) == 1


@pytest.mark.parametrize(
    "exception_type", [httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError]
)
@pytest.mark.parametrize(
    "call",
    [
        lambda client: client.tilejson(),
        lambda client: client.tile(15, 9568, 12361),
        lambda client: client.grid(
            15,
            9568,
            12361,
            metadata={"grids": ["https://tiles.regrid.com/api/v1/parcels/{z}/{x}/{y}.grid.json"]},
        ),
    ],
    ids=["tilejson", "tile", "grid"],
)
def test_tileserver_transport_failure_redacts_query_token_and_is_not_retried(exception_type, call):
    calls = []

    def handler(request):
        calls.append(request)
        assert TOKEN in str(request.url)
        raise exception_type(f"Failed URL {request.url}", request=request)

    with client_for(handler) as client:
        with pytest.raises(RegridError, match="^Regrid transport request failed$") as caught:
            call(client)
    assert TOKEN not in "".join(traceback.format_exception(caught.value))
    assert TOKEN not in repr(caught.value)
    assert caught.value.__context__ is None and caught.value.__cause__ is None
    assert client.request_count == len(calls) == 1


def test_malformed_json_is_wrapped_without_exposing_response():
    with client_for(lambda request: httpx.Response(200, text=f"not json {TOKEN}")) as client:
        with pytest.raises(RegridDecodeError, match="^Regrid returned invalid JSON$") as caught:
            client.address("123 Main St")
    assert TOKEN not in "".join(traceback.format_exception(caught.value))
    assert TOKEN not in repr(caught.value)
    assert caught.value.__context__ is None and caught.value.__cause__ is None
    assert client.request_count == 1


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
    }
    assert request.headers["x-regrid-token"] == TOKEN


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


def test_send_sanitizes_unicode_encode_error_from_transport():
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


def test_send_sanitizes_local_protocol_error_without_leaking_token(monkeypatch):
    with client_for(lambda request: httpx.Response(200, json={})) as client:

        def raise_protocol_error(*args, **kwargs):
            raise httpx.LocalProtocolError(f"Illegal header value {TOKEN}")

        monkeypatch.setattr(client._http, "request", raise_protocol_error)
        with pytest.raises(RegridError, match="^Regrid transport request failed$") as excinfo:
            client.address("1 Main St")
    rendered = "".join(traceback.format_exception(excinfo.value))
    assert TOKEN not in str(excinfo.value)
    assert TOKEN not in rendered
    assert excinfo.value.__context__ is None
    assert excinfo.value.__cause__ is None


def test_mixed_failures_and_public_requests_on_reused_client():
    seen = []

    def handler(request):
        seen.append(request)
        if len(seen) == 1:
            raise httpx.ReadTimeout("interrupted", request=request)
        if len(seen) == 2:
            return httpx.Response(200, content=b'{"partial":')
        return httpx.Response(200, json={"ok": True})

    with client_for(handler) as client:
        with pytest.raises(RegridError, match="transport"):
            client.address("First")
        with pytest.raises(ValueError):
            client.point(91, 0)
        with pytest.raises(RegridDecodeError):
            client.schema()
        assert client.usage() == {"ok": True}
        assert client.schema() == {"ok": True}
        assert client.request_count == len(seen) == 4
    assert [r.headers.get("x-regrid-token") for r in seen] == [TOKEN, None, TOKEN, None]


@pytest.mark.parametrize(
    "body",
    [b'{"status":"error","status":"ok"}', rb'{"parcels":{"features":[1],"featur\u0065s":[]}}'],
)
def test_duplicate_response_keys_cannot_hide_errors_or_results(body):
    with client_for(lambda request: httpx.Response(200, content=body)) as client:
        with pytest.raises(RegridDecodeError, match="Regrid returned invalid JSON") as caught:
            client.address("123 Main St")
        assert caught.value.__context__ is None
        assert client.request_count == 1
