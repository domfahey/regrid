"""Exercise real verified TLS transport for the SDK without contacting Regrid."""

import pytest
from e2e_support import inprocess_tls_env

from regrid import AuthenticationError, RegridClient

pytestmark = pytest.mark.e2e
TILE = b"\x00\xffmock-tile\x80"


@pytest.fixture
def server(regrid_server):
    regrid_server.route("/api/v2/parcels/address", json={"ok": True})
    regrid_server.route("/api/v2/usage", status=403, body=b"private account data")
    regrid_server.route("/api/v1/parcels/10/0/0.mvt", body=TILE)
    return regrid_server


def test_sdk_counts_each_https_request_and_remains_usable_after_denial(server, monkeypatch):
    inprocess_tls_env(monkeypatch, server.cert)
    with RegridClient("secret-token", base_url=server.api, tiles_base_url=server.base) as client:
        assert client.address("123 Main", limit=2) == {"ok": True}
        with pytest.raises(AuthenticationError) as caught:
            client.usage()
        assert caught.value.status_code == 403
        assert str(caught.value) == "Regrid returned HTTP 403"
        assert client.request_count == 2
        assert client.tile(10, 0, 0) == TILE
        assert client.request_count == 3
    first, denied, tile = server.requests
    assert (first.method, first.path) == ("GET", "/api/v2/parcels/address")
    assert first.params == {
        "query": ["123 Main"],
        "limit": ["2"],
        "return_parcels": ["true"],
    }
    assert first.headers["x-regrid-token"] == "secret-token"
    assert (denied.method, denied.path) == ("GET", "/api/v2/usage")
    assert denied.params == {} and denied.headers["x-regrid-token"] == "secret-token"
    assert (tile.method, tile.path) == ("GET", "/api/v1/parcels/10/0/0.mvt")
    assert tile.params == {"token": ["secret-token"]}
    assert "x-regrid-token" not in tile.headers
