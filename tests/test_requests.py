"""Strict request schemas reject bad values before transport without leaking data."""

import json
import traceback

import httpx
import pytest
from pydantic import ValidationError

from regrid import RegridClient
from regrid.requests import (
    GeometryInput,
    PointRequest,
    QueryRequest,
    TextInput,
    TokenRequest,
    safe_validate,
    validate_options,
)


@pytest.fixture
def client():
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(200, json={"ok": True})

    with RegridClient("placeholder", transport=httpx.MockTransport(handle)) as sdk:
        yield sdk, calls


def test_explicit_false_and_zero_options_survive_request_serialization(client):
    sdk, calls = client
    sdk.point(
        0,
        0,
        radius=0,
        offset_id=0,
        limit=1,
        return_count=False,
        return_geometry=False,
        return_parcels=False,
    )
    assert len(calls) == 1
    assert dict(calls[0].url.params) == {
        "lat": "0",
        "lon": "0",
        "radius": "0",
        "offset_id": "0",
        "limit": "1",
        "return_count": "false",
        "return_geometry": "false",
        "return_parcels": "false",
    }
    assert calls[0].headers["x-regrid-token"] == "placeholder"


@pytest.mark.parametrize(
    "value,accepted",
    [
        (1, True),
        (1000, True),
        (True, False),
        ("2", False),
        (2.0, False),
        (-1, False),
        (1001, False),
    ],
)
def test_limits_are_strict_and_bounded(client, value, accepted):
    sdk, calls = client
    if accepted:
        assert sdk.owner("Smith", limit=value) == {"ok": True}
        assert len(calls) == 1
        assert calls[0].url.params["limit"] == str(value)
    else:
        with pytest.raises(ValueError, match="^Invalid Regrid request parameters$"):
            sdk.owner("Smith", limit=value)
        assert calls == []


@pytest.mark.parametrize(
    "value,accepted",
    [
        (0, True),
        ((1 << 63) - 1, True),
        (-1, False),
        (1 << 63, False),
        pytest.param(10**5000, False, id="10**5000"),
        (True, False),
        ("0", False),
        (1.0, False),
    ],
)
def test_offset_ids_are_strict_and_bounded(client, value, accepted):
    sdk, calls = client
    if accepted:
        assert sdk.point(30, -90, offset_id=value) == {"ok": True}
        assert len(calls) == 1
        assert calls[0].url.params["offset_id"] == str(value)
    else:
        with pytest.raises(ValueError, match="^Invalid Regrid request parameters$") as exc_info:
            sdk.point(30, -90, offset_id=value)
        assert exc_info.value.__context__ is None
        assert calls == []


@pytest.mark.parametrize("value", [1, "true", [], {}])
def test_flags_do_not_coerce(value):
    with pytest.raises(ValueError, match="^Invalid Regrid request parameters$"):
        validate_options({"return_geometry": value}, {"return_geometry"})


def test_model_rejects_extra_keys_even_if_they_are_known_on_other_endpoints():
    with pytest.raises(ValueError, match="^Invalid Regrid request parameters$"):
        validate_options({"return_count": True}, {"limit"})
    assert validate_options(
        {"limit": None, "return_parcels": False}, {"limit", "return_parcels"}
    ) == {"return_parcels": False}


@pytest.mark.parametrize(
    "model,data",
    [
        (TextInput, {"value": 123456789}),
        (TextInput, {"value": " "}),
        (TokenRequest, {"exp": True}),
        (TokenRequest, {"exp": "3600"}),
        (TokenRequest, {"exp": float("inf")}),
        (PointRequest, {"lat": True, "lon": 1}),
        (PointRequest, {"lat": "1", "lon": 1}),
        (PointRequest, {"lat": float("nan"), "lon": 1}),
        (PointRequest, {"lat": 0, "lon": 0, "method": "POST"}),
        (PointRequest, {"geojson": {"type": "Point", "coordinates": [0, 0, float("inf")]}}),
        (GeometryInput, {"geojson": {"type": 1}}),
        (GeometryInput, {"geojson": {"type": "Point", "coordinates": [float("inf"), 0]}}),
        (GeometryInput, {"geojson": {"type": "Point", "custom": object()}}),
        (QueryRequest, {"fields": {"name": {"eq": object()}}}),
    ],
)
def test_request_models_reject_invalid_inputs(model, data):
    with pytest.raises(ValueError, match="Invalid Regrid request parameters"):
        safe_validate(model, data)


def test_direct_model_error_display_hides_values():
    with pytest.raises(ValidationError) as caught:
        TextInput.model_validate({"value": {"secret-value": "private"}})
    assert "secret-value" not in str(caught.value)
    assert "private" not in str(caught.value)


@pytest.mark.parametrize(
    "method,kwargs",
    [
        ("address", {"query": "address", "sensitive-unknown-key": "sensitive-value"}),
        ("point", {"lat": "sensitive-value", "lon": 0}),
        ("area", {"geojson": {"type": "Point", "coordinates": object()}}),
        ("query", {"fields": {"sensitive-unknown-key": {"eq": "sensitive-value"}}}),
        ("apn", {"parcelnumb": {"sensitive-value": "private"}}),
    ],
)
def test_sdk_errors_are_sanitized_before_transport(client, method, kwargs):
    sdk, calls = client
    with pytest.raises(ValueError) as caught:
        getattr(sdk, method)(**kwargs)
    rendered = "".join(traceback.format_exception(caught.value))
    assert "sensitive-value" not in str(caught.value)
    assert "sensitive-unknown-key" not in str(caught.value)
    # Traceback source lines may mention fixture variable names, never the input value.
    assert "input_value=" not in rendered
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    assert not calls


def test_endpoint_validation_preserves_apn_and_integer_duration(client):
    sdk, calls = client
    sdk.apn("0000123-A", limit=2)
    sdk.client_token_typeahead(exp=3600)
    assert calls[0].url.params["parcelnumb"] == "0000123-A"
    assert calls[1].url.params["exp"] == "3600"


def test_feature_point_and_coordinates_are_validated_without_losing_geometry(client):
    sdk, calls = client
    geometry = {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [1, 2]},
        "properties": {"custom_id": "my-id"},
    }
    sdk.point(0, 0, geojson=geometry, method="POST", return_custom_id=True)
    assert json.loads(calls[0].content) == {"geojson": geometry}
    assert calls[0].url.params["lat"] == "0"
    assert calls[0].url.params["lon"] == "0"


@pytest.mark.parametrize("method", ["GET", "POST"])
@pytest.mark.parametrize(
    "geometry",
    [
        {"type": "Point"},
        {"type": "Point", "coordinates": [0]},
        {"type": "Point", "coordinates": ["1", 2]},
        {"type": "Point", "coordinates": [False, 2]},
        {"type": "Point", "coordinates": [180.01, 0]},
        {"type": "Point", "coordinates": [0, -90.01]},
        {"type": "Point", "coordinates": [0, 1, None]},
        {"type": "Point", "coordinates": [0, 1, 2, 3]},
        {"type": "Point", "coordinates": [10**400, 1]},
        {"type": "MultiPoint", "coordinates": []},
        {"type": "MultiPoint", "coordinates": [1, 2]},
        {"type": "MultiPoint", "coordinates": [[1, 2], [3]]},
        {"type": "MultiPoint", "coordinates": [[1, 2], [-181, 20]]},
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": []}},
        {"type": "Feature", "geometry": {"type": [], "coordinates": [0, 0]}},
    ],
)
def test_invalid_geojson_points_fail_before_transport(client, geometry, method):
    sdk, calls = client
    with pytest.raises(ValueError, match="^Invalid Regrid request parameters$") as caught:
        sdk.point(1, 2, geojson=geometry, method=method)
    assert caught.value.__context__ is None
    assert sdk.request_count == 0 and not calls


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_multipoint_preserves_boundary_coordinates_altitude_and_properties(client, method):
    sdk, calls = client
    feature = {
        "type": "Feature",
        "geometry": {"type": "MultiPoint", "coordinates": [[-180, 90, 1.25], [180, -90]]},
        "properties": {"custom_id": "001", "other": None},
    }
    sdk.point(geojson=json.dumps(feature), method=method)
    request = calls[0]
    if method == "GET":
        assert json.loads(request.url.params["geojson"]) == feature
    else:
        assert json.loads(request.content) == {"geojson": feature}


def test_out_of_range_integer_coordinates_fail_cleanly(client):
    sdk, calls = client
    with pytest.raises(ValueError, match="^Invalid Regrid request parameters$") as caught:
        sdk.point(10**400, 0)
    assert caught.value.__context__ is None and not calls


def test_known_path_and_dates_require_strings(client):
    sdk, calls = client
    with pytest.raises(ValueError, match="^Invalid Regrid request parameters$"):
        sdk.address("Main", path=42)
    with pytest.raises(ValueError, match="^Invalid Regrid request parameters$"):
        sdk.usage(begin_date=20261027)
    assert not calls


@pytest.mark.parametrize(
    "model,data",
    [
        (
            GeometryInput,
            {"geojson": {"type": "Point", "coordinates": [0, 0], "note": "bad-\ud800"}},
        ),
        (QueryRequest, {"fields": {"owner": {"eq": "bad-\ud800"}}}),
    ],
)
def test_request_models_reject_lone_surrogates_without_context(model, data):
    with pytest.raises(ValueError, match="^Invalid Regrid request parameters$") as caught:
        safe_validate(model, data)
    assert "bad-" not in str(caught.value)
    assert caught.value.__context__ is None
    assert caught.value.__cause__ is None


@pytest.mark.parametrize(
    "method,kwargs",
    [
        (
            "area",
            {
                "geojson": {
                    "type": "Polygon",
                    "coordinates": [[[0, 0], [0, 1], [1, 1], [0, 0]]],
                    "note": "bad-\ud800",
                },
                "method": "POST",
            },
        ),
        ("query", {"fields": {"owner": {"eq": "bad-\ud800"}}}),
    ],
)
def test_sdk_endpoints_reject_lone_surrogates_before_transport(method, kwargs):
    def fail_transport(request):
        pytest.fail("Lone surrogate input reached transport")

    with RegridClient("placeholder", transport=httpx.MockTransport(fail_transport)) as sdk:
        with pytest.raises(ValueError, match="^Invalid Regrid request parameters$") as caught:
            getattr(sdk, method)(**kwargs)
    assert "bad-" not in str(caught.value)
    assert caught.value.__context__ is None
    assert caught.value.__cause__ is None


def test_utf8_and_query_delimiters_survive_request_serialization(client):
    sdk, calls = client
    owner = "José García & Peña + Co. #1"
    geometry = {"type": "Point", "coordinates": [-75, 40], "note": "Café — 東京"}
    sdk.query({"owner": {"eq": owner, "in": [owner, "李"]}})
    sdk.area(geojson=geometry, method="POST")

    query, area = calls
    assert query.url.params["fields[owner][eq]"] == owner
    assert json.loads(query.url.params["fields[owner][in]"]) == [owner, "李"]
    assert area.method == "POST" and "geojson" not in area.url.params
    assert json.loads(area.content) == {"geojson": geometry}


@pytest.mark.parametrize("field_name", ["begin_date", "end_date"])
@pytest.mark.parametrize(
    ("value", "accepted"),
    [
        ("2024-02-29", True),
        ("2026-11-29", True),
        ("2026-02-30", False),
        ("2026-13-01", False),
        ("2026-00-10", False),
        ("٢٠٢٦-٠١-٠١", False),
    ],
)
def test_usage_dates_require_valid_ascii_iso_calendar_dates(client, field_name, value, accepted):
    sdk, calls = client
    if accepted:
        assert sdk.usage(detailed=True, **{field_name: value}) == {"ok": True}
        assert len(calls) == 1
        assert calls[0].url.params[field_name] == value
    else:
        with pytest.raises(ValueError, match="^Invalid Regrid request parameters$"):
            sdk.usage(detailed=True, **{field_name: value})
        assert calls == []


@pytest.mark.parametrize(
    "key, spelling", [(1, "1"), (None, "null"), (False, "false"), (1.5, "1.5")]
)
def test_query_rejects_nested_keys_that_collide_on_wire(client, key, spelling):
    from regrid.offline.fields import validate_filter_structure

    sdk, calls = client
    filters = {"custom": {"in": [{"meta": {key: "private", spelling: "other"}}]}}
    for validate in (validate_filter_structure, sdk.validate_query, sdk.query):
        with pytest.raises(ValueError, match="^Invalid Regrid request parameters$") as error:
            validate(filters)
        assert error.value.__context__ is None
    assert not calls and sdk.request_count == 0


def test_usage_month_end_boundaries_across_leap_centuries(client):
    from calendar import monthrange

    sdk, calls = client
    for year in (1, 1900, 2000, 2100, 9999):
        for month in range(1, 13):
            last = monthrange(year, month)[1]
            prefix = f"{year:04}-{month:02}-"
            day = f"{prefix}{last}"
            sdk.usage(begin_date=day, end_date=day)
            assert calls[-1].url.params["begin_date"] == calls[-1].url.params["end_date"] == day
            with pytest.raises(ValueError, match="Invalid Regrid request parameters"):
                sdk.usage(end_date=f"{prefix}{last + 1}")
    assert len(calls) == sdk.request_count == 60
