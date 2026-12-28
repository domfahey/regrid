import logging
import runpy
import sys

import httpx
import pytest
from http_fixtures import INCOMPARABLE_USAGE, response_transport, usage

from regrid import RegridClient, live

TOKEN = "private-token"
ADDRESS = "private-address"
SCHEMA = {"schema": {"parcelnumb": {"type": "text"}}}
FEATURE = {"properties": {"fields": {"parcelnumb": "00123", "owner": "private-owner"}}}
WRONG_COUNT = "FAIL parcel lookup: expected exactly one result; no expanded search attempted"
LOOKUP_FAILED = "FAIL parcel lookup or typed validation"
DELTA = "PASS final usage: observed record delta 3"
UNAVAILABLE = "PASS final usage: comparable record counters unavailable"


def lookup(*features):
    return {"parcels": {"type": "FeatureCollection", "features": list(features)}}


def lines(capsys):
    output = capsys.readouterr()
    assert output.err == ""
    for private in (TOKEN, ADDRESS, "private-owner", "00123", "75.0123", "39.9456"):
        assert private not in output.out
    return output.out.splitlines()


@pytest.mark.parametrize("token", ["  ", " replace_with_your_regrid_api_token "])
def test_missing_configuration_makes_no_requests(monkeypatch, capsys, token):
    monkeypatch.setenv("REGRID_TOKEN", token)
    monkeypatch.setattr(live, "RegridClient", lambda *a, **kw: pytest.fail("unexpected client"))
    assert live.main() == 2
    assert lines(capsys) == ["NOT RUN: set REGRID_TOKEN in your environment"]


@pytest.mark.parametrize(
    ("parcel", "final", "failures"),
    [
        pytest.param(lookup(FEATURE), usage(26), [], id="ok"),
        pytest.param(lookup(), usage(26), [WRONG_COUNT], id="empty"),
        pytest.param(lookup(FEATURE, FEATURE), usage(26), [WRONG_COUNT], id="too-many"),
        pytest.param(
            lookup({"properties": {"fields": {"parcelnumb": 123}}}),
            usage(26),
            [LOOKUP_FAILED],
            id="wrong-type",
        ),
        pytest.param(
            lookup({"properties": None}),
            usage(26),
            ["FAIL parcel validation: missing properties or fields"],
            id="missing-properties",
        ),
        pytest.param(
            httpx.Response(401, text=f"{TOKEN} {ADDRESS}"),
            usage(26),
            [LOOKUP_FAILED],
            id="http",
        ),
        pytest.param(
            lookup(FEATURE),
            httpx.Response(500, text=TOKEN),
            ["FAIL final usage: consumption could not be checked"],
            id="final-usage",
        ),
    ],
)
def test_bounded_lookup_reports_outcome_and_always_checks_final_usage(
    parcel, final, failures, capsys
):
    seen = []
    transport = response_transport([SCHEMA, usage(23), parcel, final], seen=seen)
    with RegridClient(TOKEN, transport=transport) as client:
        assert live.run(client, ADDRESS) == (1 if failures else 0)
        assert client.request_count == 4

    assert [(r.method, r.url.path) for r in seen] == [
        ("GET", "/api/v2/schemas/parcel"),
        ("GET", "/api/v2/usage"),
        ("GET", "/api/v2/parcels/address"),
        ("GET", "/api/v2/usage"),
    ]
    assert "token" not in seen[0].url.params
    assert "x-regrid-token" not in seen[0].headers
    assert dict(seen[1].url.params) == dict(seen[3].url.params) == {}
    assert seen[1].headers["x-regrid-token"] == seen[3].headers["x-regrid-token"] == TOKEN
    assert dict(seen[2].url.params) == {
        "query": ADDRESS,
        "limit": "1",
        "return_parcels": "true",
        "return_stacked": "false",
        "return_zoning": "false",
        "return_matched_buildings": "false",
        "return_matched_addresses": "false",
        "return_enhanced_ownership": "false",
    }
    assert seen[2].headers["x-regrid-token"] == TOKEN
    output = lines(capsys)
    assert [line for line in output if line.startswith("FAIL")] == failures
    assert [line for line in output if line.startswith("PASS final usage")] == (
        [] if isinstance(final, httpx.Response) else [DELTA]
    )


@pytest.mark.parametrize(
    ("responses", "failure"),
    [
        (
            [httpx.Response(500, text=TOKEN)],
            "FAIL public schema: request or response validation failed",
        ),
        ([{"schema": {}}], "FAIL public schema: no field definitions"),
        (
            [SCHEMA, httpx.Response(401, text=TOKEN)],
            "FAIL usage baseline: request or response validation failed",
        ),
    ],
    ids=["schema-request", "empty-schema", "usage-baseline"],
)
def test_preflight_failure_stops_before_billable_lookup(responses, failure, capsys):
    seen = []
    with RegridClient(TOKEN, transport=response_transport(responses, seen=seen)) as client:
        assert live.run(client, ADDRESS) == 1
    assert [r.url.path for r in seen] == ["/api/v2/schemas/parcel", "/api/v2/usage"][
        : len(responses)
    ]
    assert "token" not in seen[0].url.params
    assert "x-regrid-token" not in seen[0].headers
    assert lines(capsys)[-1] == failure


@pytest.mark.parametrize(
    ("extra", "expected"),
    [
        pytest.param(
            {
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[-75.0123, 39.9456], [-75.0124, 39.9457]]],
                }
            },
            "PASS geometry present",
            id="polygon",
        ),
        pytest.param({"geometry": None}, "NOTE geometry null (no boundary on file)", id="null"),
        pytest.param({}, "NOTE geometry field absent (map would fail)", id="absent"),
    ],
)
def test_geometry_presence_without_coordinates(extra, expected, capsys):
    responses = [SCHEMA, usage(23), lookup({**FEATURE, **extra}), usage(26)]
    with RegridClient(TOKEN, transport=response_transport(responses)) as client:
        assert live.run(client, ADDRESS) == 0
        assert client.request_count == 4
    output = lines(capsys)
    assert [line for line in output if line.startswith(("PASS geometry", "NOTE geometry"))] == [
        expected
    ]
    assert "NOTE a returned result does not confirm the address is an exact match" in output


def test_schema_drift_warns_without_blocking_a_valid_lookup(capsys):
    drift = {"schema": {"parcelnumb": {"type": "integer"}}}
    transport = response_transport([drift, usage(23), lookup(FEATURE), usage(26)])
    with RegridClient(TOKEN, transport=transport) as client:
        assert live.run(client, ADDRESS) == 0
    output = lines(capsys)
    assert "PASS public schema: 1 definitions; 1 type differences" in output
    assert "NOTE schema differs from local catalog; typed validation may fail" in output
    assert "PASS one-record lookup and typed fields (same response)" in output
    assert DELTA in output


@pytest.mark.parametrize(("baseline", "final"), INCOMPARABLE_USAGE)
def test_incomparable_usage_is_reported_without_a_delta(baseline, final, capsys):
    transport = response_transport([SCHEMA, baseline, lookup(FEATURE), final])
    with RegridClient(TOKEN, transport=transport) as client:
        assert live.run(client, ADDRESS) == 0
    output = lines(capsys)
    assert [line for line in output if line.startswith("PASS final usage")] == [UNAVAILABLE]


@pytest.mark.parametrize(
    ("address", "expected"), [("  private-address  ", ADDRESS), ("  ", live.DEFAULT_ADDRESS)]
)
def test_main_uses_environment_and_suppresses_logging_during_requests(
    monkeypatch, capsys, prior_log_level, address, expected
):
    levels = []
    seen = []
    replies = response_transport([SCHEMA, usage(23), lookup(FEATURE), usage(26)], seen=seen)

    def handle(request):
        levels.append(logging.root.manager.disable)
        return replies.handle_request(request)

    monkeypatch.setenv("REGRID_TOKEN", f" {TOKEN} ")
    monkeypatch.setenv("REGRID_LIVE_ADDRESS", address)
    monkeypatch.setattr(
        live,
        "RegridClient",
        lambda *a, **kw: RegridClient(*a, transport=httpx.MockTransport(handle), **kw),
    )
    assert live.main() == 0
    assert logging.root.manager.disable == prior_log_level
    assert len(levels) == 4 and all(level >= logging.CRITICAL for level in levels)
    assert seen[2].url.params["query"] == expected
    assert seen[2].headers["x-regrid-token"] == TOKEN
    assert "token" not in seen[2].url.params
    assert DELTA in lines(capsys)


def test_main_initialization_failure_is_generic(monkeypatch, capsys, prior_log_level):
    monkeypatch.setenv("REGRID_TOKEN", TOKEN)

    def boom(*_args, **_kwargs):
        raise RuntimeError(TOKEN)

    monkeypatch.setattr(live, "RegridClient", boom)
    assert live.main() == 1
    assert logging.root.manager.disable == prior_log_level
    assert lines(capsys) == ["FAIL live smoke test initialization"]


def test_module_entrypoint(monkeypatch, capsys):
    monkeypatch.delenv("REGRID_TOKEN", raising=False)
    monkeypatch.delitem(sys.modules, "regrid.live", raising=False)
    with pytest.raises(SystemExit) as exc:
        runpy.run_module("regrid.live", run_name="__main__")
    assert exc.value.code == 2
    assert lines(capsys) == ["NOT RUN: set REGRID_TOKEN in your environment"]


def test_cycle_metadata_changes_do_not_hide_same_cycle_delta(capsys):
    final = usage(26)
    final["usage"]["cycle_dates"]["label"] = "current"
    transport = response_transport([SCHEMA, usage(23), lookup(FEATURE), final])
    with RegridClient(TOKEN, transport=transport) as client:
        assert live.run(client, ADDRESS) == 0
    assert DELTA in lines(capsys)
