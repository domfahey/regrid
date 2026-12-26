import json
from pathlib import Path
from types import MappingProxyType

import httpx
import pytest
from http_fixtures import install_bodies, response_transport

from regrid import RegridClient, TypedRegridClient, cli, endpoints, query_catalog
from regrid.catalog import PARCEL_FIELDS
from regrid.offline import fields as offline_fields

ROOT = Path(__file__).resolve().parents[1]
SKILL_FIELDS = ROOT / "plugins/regrid-research/skills/property-research/references/fields.json"
SDK_FIELDS = ROOT / "src/regrid/data/parcel_fields.json"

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


def test_query_catalog_index_is_read_only_and_complete():
    assert isinstance(query_catalog._CATALOG_INDEX, MappingProxyType)
    assert set(query_catalog._CATALOG_INDEX) == set(PARCEL_FIELDS)
    for name, entry in query_catalog._CATALOG_INDEX.items():
        assert isinstance(entry, MappingProxyType)
        assert entry["datatype"] == PARCEL_FIELDS[name].datatype
        assert entry["queryable"] is PARCEL_FIELDS[name].queryable


@pytest.mark.parametrize(
    ("filters", "allow_unknown", "paging", "expected_error"),
    [
        ({"geoid": {"eq": "00123"}, "ll_gisacre": {"between": [1, 2.5]}}, False, False, None),
        ({"ll_gisacre": {"order": "ASC"}}, False, False, None),
        ({"zoning": {"between": ["RS-1", "RS-9"], "order": "DESC"}}, False, False, None),
        ({"struct": {"eq": False, "isnull": True}}, False, False, None),
        ({"saledate": {"between": ["2020", "2021/04/22"]}}, False, True, None),
        (
            {
                "lbcs_activity": {"gte": 1000},
                "ll_uuid": {"eq": "00000000-0000-4000-8000-000000000000"},
            },
            False,
            True,
            None,
        ),
        ({"ll_gissqft": {"gt": 5000}, "yearbuilt": {"lte": 2020}}, False, True, None),
        ({"usps_vacancy": {"eq": "Y"}, "rdi": {"ne": "N"}}, False, True, None),
        ({"census_unified_school_district": {"eq": "District 1"}}, True, False, None),
        ({"custom_unknown": {"eq": "x"}}, True, True, None),
        ({"new_field": {"eq": "value"}}, False, False, NOT_QUERYABLE),
        ({"census_unified_school_district": {"eq": "District 1"}}, False, False, NOT_QUERYABLE),
        ({"usecode": {"eq": "001"}}, True, False, NOT_QUERYABLE),
        ({"geoid": {"gt": "00123"}}, False, False, BAD_OPERATOR),
        ({"rdi": {"ilike": "R"}}, False, False, BAD_OPERATOR),
        ({"ll_gisacre": {"eq": True}}, False, False, BAD_VALUE),
        ({"ll_gisacre": {"between": [1, True]}}, False, False, BAD_VALUE),
        ({"owner": {"in": []}}, False, False, BAD_VALUE),
        ({"struct": {"eq": "true"}}, False, False, BAD_VALUE),
        (
            {"ll_gisacre": {"order": "ASC"}},
            False,
            True,
            "Query filters are incompatible with offset_id paging",
        ),
        (
            {"zoning": {"order": "DESC"}},
            False,
            True,
            "Query filters are incompatible with offset_id paging",
        ),
        (
            {"custom_unknown": {"order": "ASC"}},
            True,
            True,
            "Query filters are incompatible with offset_id paging",
        ),
        (
            {"census_unified_school_district": {"order": "ASC"}},
            True,
            True,
            "Query filters are incompatible with offset_id paging",
        ),
        (
            {"usecode": {"order": "ASC"}},
            True,
            True,
            NOT_QUERYABLE,
        ),
        (
            {"owner": {"order": "ASC"}},
            False,
            True,
            BAD_OPERATOR,
        ),
        (
            {"ll_gisacre": {"order": "UP"}},
            False,
            True,
            BAD_VALUE,
        ),
        (
            {"geoid": {"eq": "00123"}, "ll_gisacre": {"order": "ASC"}},
            False,
            True,
            "Query filters are incompatible with offset_id paging",
        ),
        (
            {"owner\n": {"eq": "SMITH"}},
            False,
            False,
            "Invalid Regrid request parameters",
        ),
        (
            {"owner": {"eq\n": "SMITH"}},
            False,
            False,
            "Invalid Regrid request parameters",
        ),
        (
            {"owner": {"eq": "bad-\ud800"}},
            False,
            False,
            "Invalid Regrid request parameters",
        ),
        (
            {"ll_gisacre": {"eq": float("nan")}},
            False,
            False,
            "Invalid Regrid request parameters",
        ),
        (
            {"ll_gisacre": {"eq": 10**5000}},
            False,
            False,
            "Invalid Regrid request parameters",
        ),
        (
            {f"f_{i}": {"eq": "x"} for i in range(5)},
            True,
            False,
            "Invalid Regrid request parameters",
        ),
    ],
)
def test_offline_fields_matches_sdk_validate_query_offline_parity(
    filters, allow_unknown, paging, expected_error
):
    for catalog_path in (SKILL_FIELDS, SDK_FIELDS):
        catalog = offline_fields.load_catalog(catalog_path)
        if expected_error is None:
            endpoints.validate_query_offline(
                filters,
                country="us",
                paging=paging,
                validate_fields=True,
                allow_unknown_fields=allow_unknown,
            )
            offline_fields.validate_query_filters(
                filters,
                catalog=catalog,
                allow_unknown=allow_unknown,
                paging=paging,
            )
        else:
            with pytest.raises(ValueError) as sdk_err:
                endpoints.validate_query_offline(
                    filters,
                    country="us",
                    paging=paging,
                    validate_fields=True,
                    allow_unknown_fields=allow_unknown,
                )
            with pytest.raises(ValueError) as offline_err:
                offline_fields.validate_query_filters(
                    filters,
                    catalog=catalog,
                    allow_unknown=allow_unknown,
                    paging=paging,
                )
            assert str(sdk_err.value) == expected_error
            assert str(offline_err.value) == expected_error
            assert offline_err.value.__context__ is None
            assert offline_err.value.__cause__ is None
