import io
import json
import sys

import httpx
import pytest
from json_depth import DEEP_DUMPS_DEPTH, DEEP_LOADS_DEPTH
from map_fixtures import good_feature

from regrid import cli
from regrid.client import RegridClient, RegridDecodeError

POINT = ["point", "--lat", "30", "--lon", "-90"]


def _nested(depth):
    value = []
    for _ in range(depth):
        value = [value]
    return value


def _install(monkeypatch, handler):
    seen = []

    def handle(request):
        seen.append(request)
        return handler(request)

    monkeypatch.setenv("REGRID_TOKEN", "secret")
    monkeypatch.setattr(
        cli, "RegridClient", lambda **kw: RegridClient(**kw, transport=httpx.MockTransport(handle))
    )
    return seen


# Deep enough to exceed the recursion limit on every supported Python: 3.10 fails near 1000
# frames, while 3.12/3.13 only fail past the ~10k C-stack limit for the parser and encoder.
DEEP_LEVELS = DEEP_LOADS_DEPTH


def _deep_body(depth, wrap='{"parcels":{"features":[]},"x":%s}'):
    return (wrap % ("[" * depth + "]" * depth)).encode()


# Which message appears depends on where the parser gives up (RecursionError vs invalid JSON).
DEEP = (
    "Response or input is nested too deeply",
    "Regrid returned invalid JSON",
)
# Only the freshness command can reach a decodable body that is not a verse listing.
DEEP_FRESHNESS = (*DEEP, "Invalid verse response")
BAD_INPUT = "Invalid input or output file"


def _assert_clean_failure(capsys, requests_made, message):
    out, err = capsys.readouterr()
    lines = err.splitlines()
    assert out == ""
    assert "Traceback" not in err and "secret" not in err
    assert lines.count(f"regrid: requests made: {requests_made}") == 1
    assert sum("requests made" in line for line in lines) == 1
    messages = (message,) if isinstance(message, str) else message
    assert sum(lines.count(f"regrid: {m}") for m in messages) == 1


def test_decode_deep_json_raises_decode_error():
    response = httpx.Response(200, content=_deep_body(DEEP_LOADS_DEPTH))
    with pytest.raises(RegridDecodeError) as info:
        RegridClient._decode(response)
    assert info.value.__context__ is None


@pytest.mark.parametrize("depth", [DEEP_LOADS_DEPTH, DEEP_LOADS_DEPTH + 10_000])
@pytest.mark.parametrize(
    "argv",
    [
        POINT,
        ["address-map", "1 Main St", "OUTPATH"],
        ["freshness", "--path", "/us/nj/camden", "--cache", "CACHE"],
        [*POINT, "--max-records", "3", "--options", '{"limit":2}'],
    ],
    ids=["plain", "address-map", "freshness", "paging"],
)
def test_deep_response_body(monkeypatch, capsys, tmp_path, argv, depth):
    seen = _install(monkeypatch, lambda r: httpx.Response(200, content=_deep_body(depth)))
    argv = [str(tmp_path / "m.html") if a == "OUTPATH" else a for a in argv]
    argv = [str(tmp_path / "c.json") if a == "CACHE" else a for a in argv]
    assert cli.main(argv) == 1
    _assert_clean_failure(capsys, 1, DEEP_FRESHNESS if argv[0] == "freshness" else DEEP)
    assert len(seen) == 1


@pytest.mark.parametrize(
    "argv",
    [
        POINT,
        ["address-map", "1 Main St", "OUTPATH"],
        [*POINT, "--max-records", "3", "--options", '{"limit":2}'],
    ],
    ids=["plain", "address-map", "paging"],
)
def test_deep_decoded_result_fails_at_output(monkeypatch, capsys, tmp_path, argv):
    """A result that decodes but cannot be serialized still fails cleanly."""
    seen = _install(monkeypatch, lambda r: httpx.Response(200, json={}))
    deep = {"parcels": {"features": [{"id": 1, "properties": {"x": _nested(DEEP_DUMPS_DEPTH)}}]}}
    monkeypatch.setattr(RegridClient, "_decode", staticmethod(lambda response: deep))
    argv = [str(tmp_path / "m.html") if a == "OUTPATH" else a for a in argv]
    assert cli.main(argv) == 1
    _assert_clean_failure(capsys, 1, DEEP)
    assert len(seen) == 1


def test_freshness_deep_verse_cache_failure_is_a_warning(monkeypatch, capsys, tmp_path):
    verse = {
        "features": [{"properties": {"path": "/us/nj/camden", "x": _nested(DEEP_DUMPS_DEPTH)}}]
    }
    seen = _install(monkeypatch, lambda r: httpx.Response(200, json={}))
    monkeypatch.setattr(RegridClient, "_decode", staticmethod(lambda response: verse))
    cache = tmp_path / "c.json"
    assert cli.main(["freshness", "--path", "/us/nj/camden", "--cache", str(cache)]) == 0
    err = capsys.readouterr().err
    assert "regrid: warning: verse cache not saved" in err
    assert err.count("requests made: 1") == 1 and len(seen) == 1


def test_map_recursion_error_fails_cleanly(monkeypatch, capsys, tmp_path):
    def fail_render(*args, **kwargs):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(cli.parcel_map, "render", fail_render)
    assert cli.main(["map", str(tmp_path / "resp.json"), str(tmp_path / "m.html")]) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert err == "regrid: Response or input is nested too deeply\n"
    assert "Traceback" not in err


@pytest.mark.parametrize("flag", ["--options", "--fields", "--geojson"])
@pytest.mark.parametrize("depth", [DEEP_LOADS_DEPTH, DEEP_LOADS_DEPTH + 10_000])
def test_deep_json_argument_makes_no_request(monkeypatch, capsys, flag, depth):
    seen = _install(monkeypatch, lambda r: httpx.Response(200, json={}))
    deep = "[" * depth + "]" * depth
    command = {
        "--options": [*POINT, "--options", '{"a":' + deep + "}"],
        "--fields": ["query", "--fields", '{"a":' + deep + "}"],
        "--geojson": ["area", "--geojson", '{"a":' + deep + "}"],
    }[flag]
    assert cli.main(command) == 1
    _assert_clean_failure(capsys, 0, BAD_INPUT)
    assert seen == []


def test_address_map_case_insensitive_collision(monkeypatch, tmp_path, capsys):
    seen = _install(
        monkeypatch,
        lambda r: httpx.Response(200, json={"parcels": {"features": [good_feature()]}}),
    )
    out = tmp_path / "map.html"
    response = tmp_path / "MAP.html"
    code = cli.main(["address-map", "1 Main St", str(out), "--save-response", str(response)])
    assert code == 1
    assert seen == []
    err = capsys.readouterr().err
    assert "must be different files" in err
    assert "regrid: requests made: 0" in err


def test_paging_preserves_response_pages_and_complete(monkeypatch, capsys):
    def handle(request):
        return httpx.Response(
            200,
            json={
                "parcels": {"type": "FeatureCollection", "features": _feats(1, 2)},
                "pages": "server-pages",
                "complete": "server-complete",
            },
        )

    _install(monkeypatch, handle)
    code = cli.main([*POINT, "--max-records", "2", "--options", '{"limit":2}'])
    out, err = capsys.readouterr()
    assert code == 0
    data = json.loads(out)
    assert data["pages"] == 1 and data["complete"] is True
    assert data["response_pages"] == "server-pages"
    assert data["response_complete"] == "server-complete"
    note = "regrid: paging note: response pages/complete kept as response_pages/response_complete"
    assert err.splitlines().count(note) == 1


def _feats(*ids):
    return [{"type": "Feature", "id": i, "properties": {}} for i in ids]


def test_paging_dedupe_distinguishes_id_types(monkeypatch, capsys):
    pages = [_feats(True, 1), _feats(1, 1.0, 5)]
    seen = []

    def handle(request):
        seen.append(request)
        body = pages[len(seen) - 1]
        return httpx.Response(200, json={"parcels": {"features": body}})

    _install(monkeypatch, handle)
    code = cli.main([*POINT, "--max-records", "4", "--options", '{"limit":2}'])
    data = json.loads(capsys.readouterr().out)
    assert code == 0
    ids = [f["id"] for f in data["parcels"]["features"]]
    assert ids == [True, 1, 1.0, 5]
    assert [type(i) for i in ids] == [bool, int, float, int]


def test_cli_indented_output_caps_nesting_depth_before_quadratic_indent(monkeypatch, capsys):
    seen = _install(monkeypatch, lambda r: httpx.Response(200, json={}))
    deep = {"parcels": {"features": [{"id": 1, "properties": {"x": _nested(1_100)}}]}}
    monkeypatch.setattr(RegridClient, "_decode", staticmethod(lambda response: deep))
    assert cli.main(POINT) == 1
    _assert_clean_failure(capsys, 1, DEEP)
    assert len(seen) == 1


HAWAIIAN_ADDRESS = "123 Hawai\u02bbi Kai Dr, K\u0101ne\u02bbohe"


def _install_cp1252_stdout(monkeypatch):
    buf = io.BytesIO()
    stream = io.TextIOWrapper(buf, encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", stream)
    return buf, stream


def test_lone_surrogate_partial_recovery_fails_cleanly(monkeypatch, capsys):
    page1 = (
        b'{"parcels":{"type":"FeatureCollection","features":'
        b'[{"type":"Feature","id":1,"properties":{"address":"bad \\ud800"}}]}}'
    )
    calls = 0

    def handle(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(200, content=page1)
        return httpx.Response(500, json={"message": "boom"})

    seen = _install(monkeypatch, handle)
    code = cli.main([*POINT, "--max-records", "2", "--options", '{"limit":1}'])
    assert code == 1
    assert len(seen) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert "Traceback" not in err and "secret" not in err
    assert "\ud800" not in err and "\\ud800" not in err
    lines = err.splitlines()
    assert lines.count("regrid: Regrid returned HTTP 500") == 1
    assert lines.count("regrid: requests made: 2") == 1
    assert sum("requests made" in line for line in lines) == 1


def test_lone_surrogate_plain_stdout_fails_cleanly(monkeypatch, capsys):
    body = (
        b'{"parcels":{"type":"FeatureCollection","features":'
        b'[{"type":"Feature","id":1,"properties":{"address":"bad \\ud800"}}]}}'
    )
    seen = _install(monkeypatch, lambda r: httpx.Response(200, content=body))
    assert cli.main(POINT) == 1
    _assert_clean_failure(capsys, 1, BAD_INPUT)
    assert len(seen) == 1
    with pytest.raises(ValueError) as info:
        cli._dumps_indented({"address": "bad \ud800"})
    assert info.value.__context__ is None


def test_cp1252_stdout_online_point_preserves_unicode(monkeypatch, capsys):
    seen = _install(
        monkeypatch,
        lambda r: httpx.Response(
            200,
            json={
                "parcels": {
                    "type": "FeatureCollection",
                    "features": [
                        {"type": "Feature", "id": 1, "properties": {"address": HAWAIIAN_ADDRESS}}
                    ],
                }
            },
        ),
    )
    buf, stream = _install_cp1252_stdout(monkeypatch)
    code = cli.main(POINT)
    stream.flush()
    err = capsys.readouterr().err
    assert code == 0
    assert len(seen) == 1
    data = json.loads(buf.getvalue().decode("cp1252"))
    assert data["parcels"]["features"][0]["properties"]["address"] == HAWAIIAN_ADDRESS
    assert err.splitlines() == ["regrid: requests made: 1"]


def test_cp1252_stdout_partial_recovery_preserves_unicode(monkeypatch, capsys):
    calls = 0

    def handle(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(
                200,
                json={
                    "parcels": {
                        "type": "FeatureCollection",
                        "features": [
                            {
                                "type": "Feature",
                                "id": 1,
                                "properties": {"address": HAWAIIAN_ADDRESS},
                            }
                        ],
                    }
                },
            )
        return httpx.Response(500, json={"message": "boom"})

    seen = _install(monkeypatch, handle)
    buf, stream = _install_cp1252_stdout(monkeypatch)
    code = cli.main([*POINT, "--max-records", "2", "--options", '{"limit":1}'])
    stream.flush()
    err = capsys.readouterr().err
    assert code == 1
    assert len(seen) == 2
    data = json.loads(buf.getvalue().decode("cp1252"))
    assert data["parcels"]["features"][0]["properties"]["address"] == HAWAIIAN_ADDRESS
    assert data["complete"] is False
    lines = err.splitlines()
    assert lines.count("regrid: Regrid returned HTTP 500") == 1
    assert lines.count("regrid: requests made: 2") == 1


def test_cp1252_stdout_offline_fields_preserves_unicode(monkeypatch, capsys):
    buf, stream = _install_cp1252_stdout(monkeypatch)
    code = cli.main(["fields", "explain", "ll_uuid", HAWAIIAN_ADDRESS])
    stream.flush()
    err = capsys.readouterr().err
    assert code == 0
    assert err == ""
    data = json.loads(buf.getvalue().decode("cp1252"))
    assert [entry["name"] for entry in data["found"]] == ["ll_uuid"]
    assert data["unknown"] == [HAWAIIAN_ADDRESS]


@pytest.mark.parametrize(
    "raw",
    [
        '{"grids": ["https://tiles.regrid.com/grid/{z}/{x}/{y}.json"], "extra": NaN}',
        '{"grids": ["https://tiles.regrid.com/grid/{z}/{x}/{y}.json"], "extra": Infinity}',
        '{"grids": ["https://tiles.regrid.com/grid/{z}/{x}/{y}.json"], "extra": -Infinity}',
        '{"grids": ["https://tiles.regrid.com/grid/{z}/{x}/{y}.json"], "extra": 1e400}',
    ],
)
@pytest.mark.parametrize("as_file", [False, True], ids=["inline", "file"])
def test_nonfinite_json_metadata_makes_no_request(monkeypatch, capsys, tmp_path, raw, as_file):
    seen = _install(monkeypatch, lambda r: httpx.Response(200, json={}))
    if as_file:
        path = tmp_path / "metadata.json"
        path.write_text(raw, encoding="utf-8")
        arg = f"@{path}"
    else:
        arg = raw
    with pytest.raises(ValueError, match="^Expected valid JSON or @file containing JSON$") as info:
        cli._object(arg)
    assert info.value.__context__ is None
    assert info.value.__cause__ is None
    assert cli.main(["grid", "10", "1", "2", "--metadata", arg]) == 1
    _assert_clean_failure(capsys, 0, BAD_INPUT)
    assert seen == []


def test_cli_paging_stops_cleanly_on_oversized_cursor_id(monkeypatch, capsys):
    page1 = {
        "parcels": {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "id": 1, "properties": {}},
                {"type": "Feature", "id": 1 << 63, "properties": {}},
            ],
        }
    }
    seen = _install(monkeypatch, lambda r: httpx.Response(200, json=page1))
    code = cli.main([*POINT, "--max-records", "4", "--options", '{"limit":2}'])
    assert code == 0
    assert len(seen) == 1
    out, err = capsys.readouterr()
    data = json.loads(out)
    assert data["pages"] == 1 and data["complete"] is False
    assert [f["id"] for f in data["parcels"]["features"]] == [1, 1 << 63]
    assert err.splitlines() == [
        "regrid: up to 2 requests for 4 records",
        "regrid: paging stopped: no cursor in response",
        "regrid: requests made: 1",
    ]


def test_partial_recovery_broken_pipe_still_reports_stderr_accounting(monkeypatch, capsys):
    calls = 0

    def handle(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(
                200,
                json={
                    "parcels": {
                        "type": "FeatureCollection",
                        "features": [{"type": "Feature", "id": 1, "properties": {}}],
                    }
                },
            )
        return httpx.Response(500, json={"message": "boom"})

    seen = _install(monkeypatch, handle)

    def broken_print(_value):
        raise BrokenPipeError("broken pipe")

    monkeypatch.setattr(cli, "_print_json", broken_print)
    code = cli.main([*POINT, "--max-records", "2", "--options", '{"limit":1}'])
    assert code == 1
    assert len(seen) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert err.splitlines() == [
        "regrid: up to 2 requests for 2 records",
        "regrid: Regrid returned HTTP 500",
        "regrid: requests made: 2",
    ]


@pytest.mark.parametrize("as_file", [False, True])
def test_duplicate_filter_names_fail_before_request(tmp_path, monkeypatch, capsys, as_file):
    seen = _install(monkeypatch, lambda r: httpx.Response(200, json={}))
    raw = r'{"geoid":{"eq":"48113","e\u0071":"48115"}}'
    if as_file:
        path = tmp_path / "query.json"
        path.write_text(raw, encoding="utf-8")
        raw = f"@{path}"
    assert cli.main(["query", "--fields", raw]) == 1
    assert seen == []
    _assert_clean_failure(capsys, 0, BAD_INPUT)
    assert cli.main(["validate-query", "--fields", raw]) == 1
    assert capsys.readouterr().err == "regrid: Expected valid JSON or @file containing JSON\n"
    with pytest.raises(ValueError) as error:
        cli._object(raw)
    assert error.value.__context__ is None
