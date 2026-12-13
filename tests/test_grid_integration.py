"""Public SDK, typed validation, and CLI UTFGrid integration contracts."""

import json

import pytest
from http_fixtures import install_bodies, response_transport

from regrid import RegridClient, RegridDecodeError, TypedRegridClient, cli
from regrid.models import UTFGridResponse

METADATA = {"grid": "/interactive/{z}/{x}/{y}?token=stale"}
PAYLOAD = {"grid": [" !"], "keys": ["", "parcel-1"], "data": {"parcel-1": {"owner": None}}}


@pytest.mark.parametrize("typed", [False, True])
def test_public_grid_discovers_template_and_retains_response(typed):
    seen = []
    payload = {**PAYLOAD, "future": {"nullable": None}}

    client_type = TypedRegridClient if typed else RegridClient
    with client_type(
        "current", transport=response_transport([METADATA, payload], seen=seen)
    ) as client:
        result = client.grid(10, 3, 4)
        assert client.request_count == 2
    assert (result.to_dict() if typed else result) == payload
    if typed:
        assert isinstance(result, UTFGridResponse)
        assert result.data["parcel-1"]["owner"] is None
    assert [str(request.url) for request in seen] == [
        "https://tiles.regrid.com/api/v1/parcels?token=current",
        "https://tiles.regrid.com/interactive/10/3/4?token=current",
    ]


@pytest.mark.parametrize(
    "payload",
    [{}, {**PAYLOAD, "grid": [123]}, {**PAYLOAD, "keys": "bad"}, {**PAYLOAD, "data": []}],
    ids=["empty", "invalid-row", "invalid-keys", "invalid-data"],
)
def test_typed_grid_rejects_malformed_payload_without_sensitive_context(payload):
    payload = {**payload, "private": "response-secret"}
    with TypedRegridClient("current", transport=response_transport([payload])) as client:
        with pytest.raises(RegridDecodeError) as caught:
            client.grid(10, 3, 4, metadata=METADATA)
        assert client.request_count == 1
    assert "response-secret" not in str(caught.value)
    assert caught.value.__context__ is None


@pytest.mark.parametrize("source", ["discovery", "inline", "file"])
def test_cli_grid_runs_real_sdk_and_outputs_json(source, monkeypatch, capsys, tmp_path):
    bodies = [METADATA, PAYLOAD] if source == "discovery" else [PAYLOAD]
    seen = install_bodies(monkeypatch, bodies)
    argv = ["grid", "10", "3", "4"]
    if source == "inline":
        argv += ["--metadata", json.dumps(METADATA)]
    elif source == "file":
        file = tmp_path / "metadata.json"
        file.write_text(json.dumps(METADATA))
        argv += ["--metadata", "@" + str(file)]
    assert cli.main(argv) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == PAYLOAD
    expected = ["https://tiles.regrid.com/interactive/10/3/4?token=secret"]
    if source == "discovery":
        expected.insert(0, "https://tiles.regrid.com/api/v1/parcels?token=secret")
    assert captured.err == f"regrid: requests made: {len(expected)}\n"
    assert [str(request.url) for request in seen] == expected


@pytest.mark.parametrize("discover", [False, True], ids=["inline", "discovery"])
def test_cli_grid_rejects_cross_origin_without_fetching_grid(discover, monkeypatch, capsys):
    metadata = {"grid": "https://evil.example/{z}/{x}/{y}?token=metadata-secret"}
    seen = install_bodies(monkeypatch, [metadata] if discover else [])
    argv = ["grid", "10", "3", "4"]
    if not discover:
        argv += ["--metadata", json.dumps(metadata)]
    assert cli.main(argv) == 1
    expected = ["https://tiles.regrid.com/api/v1/parcels?token=secret"] if discover else []
    assert [str(request.url) for request in seen] == expected
    captured = capsys.readouterr()
    assert captured.out == ""
    assert (
        captured.err
        == f"regrid: Invalid input or output file\nregrid: requests made: {len(expected)}\n"
    )
