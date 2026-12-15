import json

import httpx
import pytest
from http_fixtures import install_bodies, response_transport

from regrid import RegridClient, TypedRegridClient, cli

NOT_QUERYABLE = "Field is not queryable in the local catalog"
BAD_OPERATOR = "Operator is not supported for this catalog field"
BAD_VALUE = "Invalid value or pagination combination for catalog operator"


def _assert_query(request: httpx.Request, filters: dict[str, str], *, token: str = "test") -> None:
    assert request.method == "GET"
    assert request.url.path == "/api/v2/parcels/query"
    expected = {"limit": "5", "return_parcels": "true", **filters}
    assert sorted(request.url.params.multi_items()) == sorted(expected.items())
    assert request.headers["x-regrid-token"] == token


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"new_field": {"eq": "value"}}, NOT_QUERYABLE),
        ({"usecode": {"eq": "001"}}, NOT_QUERYABLE),
        ({"geoid": {"gt": "00123"}}, BAD_OPERATOR),
        ({"ll_gisacre": {"eq": True}}, BAD_VALUE),
        ({"ll_gisacre": {"between": [1]}}, BAD_VALUE),
        ({"ll_gisacre": {"between": [1, 2, 3]}}, BAD_VALUE),
        ({"ll_gisacre": {"between": [1, True]}}, BAD_VALUE),
        ({"owner": {"in": "SMITH"}}, BAD_VALUE),
        ({"owner": {"in": ["SMITH", 123]}}, BAD_VALUE),
        ({"owner": {"nin": []}}, BAD_VALUE),
        ({"owner": {"isnull": "true"}}, BAD_VALUE),
        ({"rdi": {"ilike": "R"}}, BAD_OPERATOR),
        ({"struct": {"eq": "true"}}, BAD_VALUE),
    ],
)
def test_invalid_catalog_queries_never_send(fields, message):
    with RegridClient("test", transport=response_transport([])) as client:
        with pytest.raises(ValueError) as error:
            client.query(fields, validate_fields=True)
        assert client.request_count == 0
    assert str(error.value) == message
    assert error.value.__context__ is None


def test_unknown_escape_hatch_and_legacy_queries_still_work():
    calls = []
    with RegridClient("test", transport=response_transport([{}, {}], seen=calls)) as client:
        client.query({"future": {"eq": "x"}}, validate_fields=True, allow_unknown_fields=True)
        client.query({"future": {"future_operator": "x"}})
    validated, legacy = calls
    _assert_query(validated, {"fields[future][eq]": "x"})
    _assert_query(legacy, {"fields[future][future_operator]": "x"})


def test_catalog_is_not_applied_to_canadian_fields():
    with RegridClient("test", transport=response_transport([])) as client:
        with pytest.raises(ValueError, match="US"):
            client.query({"postcode": {"eq": "R0B 0J0"}}, country="ca", validate_fields=True)


@pytest.mark.parametrize(
    ("fields", "wire"),
    [
        (
            {"geoid": {"eq": "00123"}, "ll_gisacre": {"between": [1, 2.5]}},
            {"fields[geoid][eq]": "00123", "fields[ll_gisacre][between]": "[1,2.5]"},
        ),
        ({"ll_gisacre": {"order": "ASC"}}, {"fields[ll_gisacre][order]": "ASC"}),
        (
            {"zoning": {"between": ["RS-1", "RS-9"], "order": "DESC"}},
            {"fields[zoning][between]": '["RS-1","RS-9"]', "fields[zoning][order]": "DESC"},
        ),
        (
            {"struct": {"eq": False, "isnull": True}},
            {"fields[struct][eq]": "false", "fields[struct][isnull]": "true"},
        ),
        ({"owner": {"in": ["SMITH", "JONES"]}}, {"fields[owner][in]": '["SMITH","JONES"]'}),
        (
            {"saledate": {"between": ["2020", "2021/04/22"]}},
            {"fields[saledate][between]": '["2020","2021/04/22"]'},
        ),
    ],
)
def test_catalog_query_preserves_wire_values_and_does_not_send_sdk_flags(fields, wire):
    calls = []
    with RegridClient("test", transport=response_transport([{}], seen=calls)) as client:
        client.query(fields, validate_fields=True)
    (request,) = calls
    _assert_query(request, wire)


def test_order_and_pagination_are_incompatible():
    with RegridClient("test", transport=response_transport([])) as client:
        with pytest.raises(ValueError, match="pagination"):
            client.query({"ll_gisacre": {"order": "ASC"}}, offset_id=0, validate_fields=True)
        assert client.request_count == 0


@pytest.mark.parametrize("flag", ["validate_fields", "allow_unknown_fields"])
def test_catalog_flags_require_real_booleans(flag):
    with RegridClient("test", transport=response_transport([])) as client:
        with pytest.raises(ValueError, match="booleans"):
            client.query({"owner": {"eq": "SMITH"}}, **{flag: "true"})
        assert client.request_count == 0


def test_unknown_escape_does_not_disable_four_field_maximum():
    seen = []
    fields = {f"future_{i}": {"eq": f"00{i}"} for i in range(4)}
    with RegridClient("test", transport=response_transport([{}], seen=seen)) as client:
        with pytest.raises(ValueError, match="^Invalid Regrid request parameters$"):
            client.query(
                {**fields, "future_4": {"eq": "004"}},
                validate_fields=True,
                allow_unknown_fields=True,
            )
        assert seen == []
        client.query(fields, validate_fields=True, allow_unknown_fields=True)
    (request,) = seen
    _assert_query(
        request,
        {
            "fields[future_0][eq]": "000",
            "fields[future_1][eq]": "001",
            "fields[future_2][eq]": "002",
            "fields[future_3][eq]": "003",
        },
    )


def test_unknown_field_does_not_skip_validation_of_later_filters():
    for non_queryable in ("tax_id", "usecode"):
        fields = {"future": {"eq": "x"}, non_queryable: {"eq": "001"}}
        with RegridClient("test", transport=response_transport([])) as client:
            with pytest.raises(ValueError, match="not queryable"):
                client.query(fields, validate_fields=True, allow_unknown_fields=True)
            assert client.request_count == 0


@pytest.mark.parametrize("allow_unknown", [False, True], ids=["strict", "unknown-queryability"])
def test_typed_client_and_cli_send_the_same_validated_filters(monkeypatch, capsys, allow_unknown):
    fields = {"geoid": {"eq": "00123"}}
    expected = {"fields[geoid][eq]": "00123"}
    options = {}
    flags = ["--validate-fields"]
    if allow_unknown:
        # census_unified_school_district is in the snapshot, with unknown queryability.
        fields["census_unified_school_district"] = {"eq": "District 1"}
        expected["fields[census_unified_school_district][eq]"] = "District 1"
        options["allow_unknown_fields"] = True
        flags.append("--allow-unknown-fields")
    payload = {"parcels": {"type": "FeatureCollection", "features": []}}
    typed_calls = []
    with TypedRegridClient(
        "secret", transport=response_transport([payload], seen=typed_calls)
    ) as client:
        result = client.query(fields, validate_fields=True, **options)
        assert result.parcels.features == []
        assert result.to_dict() == payload

    cli_calls = install_bodies(monkeypatch, [payload])
    assert cli.main(["query", "--fields", json.dumps(fields), *flags]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == payload
    assert captured.err == "regrid: requests made: 1\n"
    for calls in (typed_calls, cli_calls):
        (request,) = calls
        _assert_query(request, expected, token="secret")


def test_typed_client_and_cli_reject_unknown_fields_before_sending(monkeypatch, capsys):
    invalid = {"new_field": {"eq": "sensitive-value"}}
    with TypedRegridClient("secret", transport=response_transport([])) as client:
        with pytest.raises(ValueError, match="not queryable"):
            client.query(invalid, validate_fields=True)
        assert client.request_count == 0

    cli_calls = install_bodies(monkeypatch, [])
    assert cli.main(["query", "--fields", json.dumps(invalid), "--validate-fields"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "sensitive-value" not in captured.err
    assert captured.err.endswith("regrid: requests made: 0\n")
    assert cli_calls == []
