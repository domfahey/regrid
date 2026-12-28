"""Mocked unit tests for the zero-token 5-catalog public schema-drift check."""

from __future__ import annotations

import logging
import runpy
import sys
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from regrid import RegridClient, schema_check
from regrid.catalog import ADDON_SCHEMAS, load_addon_catalog, load_catalog


def _catalog_definitions(name: schema_check.SchemaName) -> dict[str, dict[str, str]]:
    if name == "parcel":
        return {field.name: {"type": field.datatype} for field in load_catalog().fields}
    return {field.name: {"type": field.datatype} for field in load_addon_catalog(name).fields}


def _matching_responses(*, wrapped: bool = True) -> dict[str, httpx.Response]:
    responses: dict[str, httpx.Response] = {}
    for name in schema_check.SCHEMA_NAMES:
        defs = _catalog_definitions(name)
        payload: dict[str, Any] = {"schema": defs} if wrapped else defs
        responses[f"/api/v2/schemas/{name}"] = httpx.Response(200, json=payload)
    return responses


def _make_transport(
    overrides: dict[str, httpx.Response | Callable[[httpx.Request], httpx.Response]] | None = None,
    *,
    wrapped: bool = True,
    seen: list[httpx.Request] | None = None,
) -> httpx.MockTransport:
    defaults = _matching_responses(wrapped=wrapped)
    override_map = overrides or {}

    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        path = request.url.path
        if path in override_map:
            value = override_map[path]
            return value(request) if callable(value) else value
        return defaults[path]

    return httpx.MockTransport(handle)


@pytest.mark.parametrize("wrapped", [True, False], ids=["wrapped", "direct"])
def test_all_five_schemas_matching_exits_zero_without_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], wrapped: bool
) -> None:
    monkeypatch.setenv("REGRID_TOKEN", "secret-token-never-used")
    seen: list[httpx.Request] = []
    transport = _make_transport(wrapped=wrapped, seen=seen)

    with RegridClient(token=None, transport=transport) as client:
        status = schema_check.run(client)
        assert client.request_count == 5
        # Caller-owned client stays open after run().
        assert client.schema("parcel")

    assert status == 0
    assert [r.url.path for r in seen[:5]] == [
        f"/api/v2/schemas/{name}" for name in schema_check.SCHEMA_NAMES
    ]
    for req in seen[:5]:
        assert "x-regrid-token" not in req.headers
        assert "token" not in req.url.params

    captured = capsys.readouterr()
    assert captured.err == ""
    assert "secret-token-never-used" not in captured.out
    lines = captured.out.splitlines()
    assert lines == [
        f"PASS {name}: {len(_catalog_definitions(name))} definitions; "
        "0 missing, 0 extra, 0 type differences"
        for name in schema_check.SCHEMA_NAMES
    ]


def test_missing_field_drift_exits_one_and_checks_all_five(
    capsys: pytest.CaptureFixture[str],
) -> None:
    zoning_defs = _catalog_definitions("zoning")
    removed = next(iter(zoning_defs))
    del zoning_defs[removed]

    transport = _make_transport(
        {"/api/v2/schemas/zoning": httpx.Response(200, json={"schema": zoning_defs})}
    )
    with RegridClient(token=None, transport=transport) as client:
        assert schema_check.run(client) == 1
        assert client.request_count == 5

    lines = capsys.readouterr().out.splitlines()
    assert (
        f"DRIFT zoning: {len(zoning_defs)} definitions; 1 missing, 0 extra, 0 type differences"
        in lines
    )
    assert all(removed not in line for line in lines)
    assert sum(line.startswith("PASS ") for line in lines) == 4


def test_extra_field_drift_exits_one_without_leaking_field_name(
    capsys: pytest.CaptureFixture[str],
) -> None:
    building_defs = _catalog_definitions("building")
    building_defs["secret_upstream_col"] = {"type": "text"}

    transport = _make_transport(
        {"/api/v2/schemas/building": httpx.Response(200, json={"schema": building_defs})}
    )
    with RegridClient(token=None, transport=transport) as client:
        assert schema_check.run(client) == 1

    output = capsys.readouterr().out
    assert "secret_upstream_col" not in output
    assert (
        f"DRIFT building: {len(building_defs)} definitions; 0 missing, 1 extra, 0 type differences"
    ) in output.splitlines()


def test_datatype_diff_drift_exits_one_and_null_type_is_ignored(
    capsys: pytest.CaptureFixture[str],
) -> None:
    parcel_defs = _catalog_definitions("parcel")
    parcel_defs["parcelnumb"] = {"type": "integer"}  # catalog says text

    address_defs = _catalog_definitions("address")
    first_addr = next(iter(address_defs))
    address_defs[first_addr] = {}  # omitted type is not a type mismatch

    transport = _make_transport(
        {
            "/api/v2/schemas/parcel": httpx.Response(200, json={"schema": parcel_defs}),
            "/api/v2/schemas/address": httpx.Response(200, json={"schema": address_defs}),
        }
    )
    with RegridClient(token=None, transport=transport) as client:
        assert schema_check.run(client) == 1

    lines = capsys.readouterr().out.splitlines()
    assert (
        f"DRIFT parcel: {len(parcel_defs)} definitions; 0 missing, 0 extra, 1 type differences"
        in lines
    )
    assert (
        f"PASS address: {len(address_defs)} definitions; 0 missing, 0 extra, 0 type differences"
        in lines
    )


def test_http_decode_transport_validation_and_empty_errors(
    capsys: pytest.CaptureFixture[str],
) -> None:
    def boom(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("https://secret.example/internal-detail")

    transport = _make_transport(
        {
            "/api/v2/schemas/parcel": httpx.Response(503, text="secret-body-parcel"),
            "/api/v2/schemas/zoning": httpx.Response(200, text="{not-json-secret"),
            "/api/v2/schemas/building": boom,
            "/api/v2/schemas/address": httpx.Response(
                200, json={"schema": {"a_address": {"type": 123}}}
            ),
            "/api/v2/schemas/enhanced_ownership": httpx.Response(200, json={"schema": {}}),
        }
    )
    with RegridClient(token=None, transport=transport) as client:
        assert schema_check.run(client) == 1
        assert client.request_count == 5

    captured = capsys.readouterr()
    assert captured.err == ""
    assert "secret" not in captured.out
    assert "https://" not in captured.out
    assert captured.out.splitlines() == [
        "FAIL parcel: HTTP 503",
        "FAIL zoning: invalid JSON response",
        "FAIL building: transport request failed",
        "FAIL address: response validation failed",
        "FAIL enhanced_ownership: no field definitions",
    ]


def test_run_rejects_both_client_and_base_url() -> None:
    with RegridClient(token=None, transport=_make_transport()) as client:
        with pytest.raises(ValueError, match="either client or base_url"):
            schema_check.run(client, base_url="https://staging.example/api/v2")


def test_run_suppresses_logging_and_restores_prior_level(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    prior_log_level: int,
) -> None:
    levels: list[int] = []
    inner = _make_transport()

    def handle(request: httpx.Request) -> httpx.Response:
        levels.append(logging.root.manager.disable)
        return inner.handle_request(request)

    transport = httpx.MockTransport(handle)
    created: list[RegridClient] = []

    class ProbeClient(RegridClient):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            assert kwargs.get("token") is None
            super().__init__(*args, transport=transport, **kwargs)
            created.append(self)

    monkeypatch.setattr(schema_check, "RegridClient", ProbeClient)
    assert schema_check.run() == 0
    assert logging.root.manager.disable == prior_log_level
    assert len(levels) == 5 and all(level >= logging.CRITICAL for level in levels)
    assert len(created) == 1
    assert created[0]._http.is_closed
    assert len(capsys.readouterr().out.splitlines()) == 5


def test_main_success_with_custom_base_url_and_no_env_token_leak(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    prior_log_level: int,
) -> None:
    monkeypatch.setenv("REGRID_TOKEN", "do-not-read-this-token")
    seen: list[httpx.Request] = []
    transport = _make_transport(seen=seen)

    def make_client(*args: Any, **kwargs: Any) -> RegridClient:
        assert kwargs.get("token") is None
        return RegridClient(*args, transport=transport, **kwargs)

    monkeypatch.setattr(schema_check, "RegridClient", make_client)
    status = schema_check.main(["--base-url", "https://staging.example/api/v2"])
    assert status == 0
    assert logging.root.manager.disable == prior_log_level
    assert len(seen) == 5
    assert all(req.url.host == "staging.example" for req in seen)
    assert all(
        "x-regrid-token" not in req.headers and "token" not in req.url.params for req in seen
    )
    captured = capsys.readouterr()
    assert "do-not-read-this-token" not in captured.out
    assert "do-not-read-this-token" not in captured.err


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://app.regrid.com/api/v2",
        "https://user:secret-pass@app.regrid.com/api/v2",
        "https://app.regrid.com/api/v2?token=secret-qs",
        "not-a-url",
        "",
    ],
)
def test_main_rejects_invalid_base_url_with_exit_2(
    capsys: pytest.CaptureFixture[str],
    prior_log_level: int,
    bad_url: str,
) -> None:
    assert schema_check.main(["--base-url", bad_url]) == 2
    assert logging.root.manager.disable == prior_log_level
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.strip() == "FAIL schema check: invalid --base-url"
    assert "secret-pass" not in captured.err
    assert "secret-qs" not in captured.err


def test_main_cli_arg_errors_and_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert schema_check.main(["--unknown-flag"]) == 2
    err = capsys.readouterr().err
    assert "unrecognized arguments" in err

    assert schema_check.main(["--help"]) == 0
    out = capsys.readouterr().out
    assert "--base-url" in out


def test_main_unexpected_init_error_exits_one_and_restores_logging(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    prior_log_level: int,
) -> None:
    def boom(*_args: Any, **_kwargs: Any) -> RegridClient:
        raise RuntimeError("secret-init-detail")

    monkeypatch.setattr(schema_check, "RegridClient", boom)
    assert schema_check.main([]) == 1
    assert logging.root.manager.disable == prior_log_level
    captured = capsys.readouterr()
    assert "secret-init-detail" not in captured.out
    assert captured.out.splitlines() == ["FAIL schema check initialization"]


def test_module_entrypoint(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["regrid.schema_check", "--base-url", "http://bad.example"])
    monkeypatch.delitem(sys.modules, "regrid.schema_check", raising=False)
    with pytest.raises(SystemExit) as exc:
        runpy.run_module("regrid.schema_check", run_name="__main__")
    assert exc.value.code == 2
    assert "invalid --base-url" in capsys.readouterr().err


def test_expected_datatypes_covers_all_five_catalogs() -> None:
    assert schema_check.SCHEMA_NAMES == ("parcel", *ADDON_SCHEMAS)
    assert len(schema_check.expected_datatypes("parcel")) == len(load_catalog().fields)
    for addon in ADDON_SCHEMAS:
        assert len(schema_check.expected_datatypes(addon)) == len(load_addon_catalog(addon).fields)


def test_main_catalog_loader_value_error_exits_one_not_invalid_base_url(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    prior_log_level: int,
) -> None:
    transport = _make_transport()

    def make_client(*args: Any, **kwargs: Any) -> RegridClient:
        return RegridClient(*args, transport=transport, **kwargs)

    def corrupt_catalog() -> Any:
        raise ValueError("corrupt-catalog-secret")

    monkeypatch.setattr(schema_check, "RegridClient", make_client)
    monkeypatch.setattr(schema_check, "load_catalog", corrupt_catalog)

    status = schema_check.main([])
    assert status == 1
    assert logging.root.manager.disable == prior_log_level
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "invalid --base-url" not in captured.err
    assert "corrupt-catalog-secret" not in captured.out
    assert "corrupt-catalog-secret" not in captured.err
    lines = captured.out.splitlines()
    assert "FAIL parcel: catalog comparison failed" in lines
    assert sum(line.startswith("PASS ") for line in lines) == 4


def test_compare_schema_matches_all_five_catalogs() -> None:
    from regrid.models import SchemaField

    for name in schema_check.SCHEMA_NAMES:
        expected = schema_check.expected_datatypes(name)
        definitions = {field: SchemaField(type=datatype) for field, datatype in expected.items()}
        diff = schema_check.compare_schema(name, definitions)
        assert diff == schema_check.SchemaDiff(
            definitions=len(expected),
            missing=(),
            extra=(),
            type_differences=(),
        )
        assert diff.has_drift is False
        assert diff.summary() == (
            f"{len(expected)} definitions; 0 missing, 0 extra, 0 type differences"
        )


def test_compare_schema_reports_sorted_missing_extra_and_type_differences() -> None:
    from regrid.models import SchemaField

    expected = schema_check.expected_datatypes("zoning")
    names = sorted(expected)
    removed = (names[0], names[2])
    type_changed = (names[1], names[3])
    null_typed = names[4]

    definitions = {
        field: SchemaField(type=datatype)
        for field, datatype in expected.items()
        if field not in removed
    }
    for field in type_changed:
        definitions[field] = SchemaField(type="unexpected_sql_type")
    definitions[null_typed] = SchemaField(type=None)
    definitions["z_extra"] = SchemaField(type="text")
    definitions["a_extra"] = SchemaField(type="integer")

    diff = schema_check.compare_schema("zoning", definitions)
    assert diff.has_drift is True
    assert diff.definitions == len(definitions)
    assert diff.missing == removed
    assert diff.extra == ("a_extra", "z_extra")
    assert diff.type_differences == type_changed
    assert diff.summary() == (
        f"{len(definitions)} definitions; 2 missing, 2 extra, 2 type differences"
    )


@pytest.mark.parametrize(
    "argv",
    [[], ["--base-url", "https://staging.example/api/v2"]],
    ids=["default-base-url", "valid-custom-base-url"],
)
def test_main_invalid_proxy_env_reports_initialization_failure_not_invalid_base_url(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    prior_log_level: int,
    argv: list[str],
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "badscheme://proxy.local")
    assert schema_check.main(argv) == 1
    assert logging.root.manager.disable == prior_log_level
    captured = capsys.readouterr()
    assert captured.out.splitlines() == ["FAIL schema check initialization"]
    assert captured.err == ""
    assert "badscheme" not in captured.out
    assert "badscheme" not in captured.err


def test_main_invalid_base_url_fails_before_client_init_even_with_bad_proxy(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    prior_log_level: int,
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "badscheme://proxy.local")
    assert schema_check.main(["--base-url", "http://insecure.example/api/v2"]) == 2
    assert logging.root.manager.disable == prior_log_level
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.strip() == "FAIL schema check: invalid --base-url"
    assert "badscheme" not in captured.err


def test_overlapping_checks_restore_logging_only_after_last_exit(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    entered, release = Event(), Event()
    prior = logging.root.manager.disable

    def check(client):
        if client == "second":
            entered.set()
            assert release.wait(5)
        else:
            second.append(pool.submit(schema_check.run, "second"))
            assert entered.wait(5)
        return 0

    second = []
    monkeypatch.setattr(schema_check, "_check_all", check)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                assert schema_check.run("first") == 0
                assert logging.root.manager.disable >= logging.CRITICAL
            finally:
                release.set()
            assert second[0].result() == 0
        assert logging.root.manager.disable == prior
    finally:
        logging.disable(prior)
