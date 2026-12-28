"""Tests for opt-in bounded SDK pagination and typed pagination."""

from __future__ import annotations

import json
import traceback

import httpx
import pytest
from http_fixtures import response_transport

from regrid import (
    PagingError,
    RegridClient,
    RegridDecodeError,
    RegridHTTPError,
    TypedRegridClient,
    paged_search,
    paged_search_typed,
    paging,
    partial_paged_result,
)
from regrid.models import ParcelResponse


def _feats(*ids: object) -> list[dict[str, object]]:
    return [{"type": "Feature", "id": i, "properties": {}} for i in ids]


def _fc(ids: list[object]) -> dict[str, object]:
    return {"type": "FeatureCollection", "features": _feats(*ids)}


def _body(ids: list[object], **extra: object) -> dict[str, object]:
    return {"parcels": _fc(ids), **extra}


def _client_for_bodies(
    bodies: list[object],
    *,
    seen: list[httpx.Request] | None = None,
    max_limit: int = 1000,
) -> RegridClient:
    return RegridClient(
        "secret-test-token",
        max_limit=max_limit,
        transport=response_transport(bodies, seen=seen),
    )


@pytest.mark.parametrize("operation", ["address", "apn", "owner", "parcel", "unknown", ["point"]])
def test_paged_search_rejects_unsupported_operation_before_request(operation: object) -> None:
    seen: list[httpx.Request] = []
    with _client_for_bodies([_body([1])], seen=seen) as client:
        with pytest.raises(ValueError, match="point, area, and query") as caught:
            paged_search(client, operation, max_records=5, limit=2)  # type: ignore[arg-type]
    assert isinstance(caught.value, PagingError)
    assert caught.value.code == paging.PAGING_ERR_INVALID_OPERATION
    assert seen == [] and client.request_count == 0


@pytest.mark.parametrize("bound", ["max_records", "limit"])
@pytest.mark.parametrize("value", [0, -1, True, False, 1.5, "2", None])
def test_paged_search_rejects_invalid_bounds_before_request(bound: str, value: object) -> None:
    seen: list[httpx.Request] = []
    bounds: dict[str, object] = {"max_records": 5, "limit": 2}
    bounds[bound] = value
    with _client_for_bodies([_body([1])], seen=seen) as client:
        with pytest.raises(PagingError, match="positive integer max_records and limit") as caught:
            paged_search(client, "point", args={"lat": 30.0, "lon": -90.0}, **bounds)
    assert caught.value.code == paging.PAGING_ERR_INVALID_BOUNDS
    assert seen == [] and client.request_count == 0


@pytest.mark.parametrize(
    ("limit", "opt_limit"),
    [(2, 3), (1, True), (2, "2"), (2, None)],
)
def test_paged_search_rejects_conflicting_options_limit(limit: int, opt_limit: object) -> None:
    seen: list[httpx.Request] = []
    with _client_for_bodies([_body([1])], seen=seen) as client:
        with pytest.raises(PagingError, match="options\\['limit'\\]") as caught:
            paged_search(
                client,
                "point",
                max_records=5,
                limit=limit,
                args={"lat": 30.0, "lon": -90.0},
                options={"limit": opt_limit},
            )
    assert caught.value.code == paging.PAGING_ERR_LIMIT_CONFLICT
    assert seen == [] and client.request_count == 0


def test_paged_search_rejects_overlapping_args_and_options() -> None:
    seen: list[httpx.Request] = []
    with _client_for_bodies([_body([1])], seen=seen) as client:
        with pytest.raises(PagingError, match="conflicting keys") as caught:
            paged_search(
                client,
                "point",
                max_records=5,
                limit=2,
                args={"lat": 30.0, "lon": -90.0},
                options={"lat": 31.0},
            )
    assert caught.value.code == paging.PAGING_ERR_KEY_CONFLICT
    assert seen == [] and client.request_count == 0


@pytest.mark.parametrize(
    ("args", "options"),
    [
        ({"geojson": {"type": "Point", "coordinates": [0, 0]}, "method": "POST"}, {}),
        ({"geojson": {"type": "Point", "coordinates": [0, 0]}}, {"method": "POST"}),
    ],
)
def test_paged_search_rejects_post_point_before_request(
    args: dict[str, object], options: dict[str, object]
) -> None:
    seen: list[httpx.Request] = []
    with _client_for_bodies([_body([1])], seen=seen) as client:
        with pytest.raises(PagingError, match="POST point") as caught:
            paged_search(client, "point", max_records=5, limit=2, args=args, options=options)
    assert caught.value.code == paging.PAGING_ERR_POST_POINT
    assert seen == [] and client.request_count == 0


@pytest.mark.parametrize(
    ("operation", "args", "options", "match"),
    [
        ("point", {"lat": 30.0, "lon": -90.0}, {"offset_id": 0}, "offset_id"),
        ("point", {"lat": 30.0, "lon": -90.0}, {"paging": False}, "Invalid Regrid request"),
        ("point", {"lat": 30.0, "lon": -90.0}, {"return_count": True}, "return_count"),
        ("point", {"lat": 30.0, "lon": -90.0}, {"return_parcels": False}, "return_parcels=False"),
        (
            "query",
            {"fields": {"yearbuilt": {"order": "ASC"}}},
            {},
            "incompatible with these query filters",
        ),
        (
            "query",
            {"fields": {"nope_field": {"eq": "x"}}, "validate_fields": True},
            {},
            "Field is not queryable",
        ),
    ],
)
def test_paged_search_pre_billing_guards(
    operation: str,
    args: dict[str, object],
    options: dict[str, object],
    match: str,
) -> None:
    seen: list[httpx.Request] = []
    with _client_for_bodies([_body([1])], seen=seen) as client:
        with pytest.raises(PagingError, match=match) as caught:
            paged_search(
                client,
                operation,  # type: ignore[arg-type]
                max_records=4,
                limit=2,
                args=args,
                options=options,
            )
    assert "nope_field" not in str(caught.value)
    assert seen == [] and client.request_count == 0


def test_paged_search_rejects_limit_above_client_max_before_request() -> None:
    seen: list[httpx.Request] = []
    with _client_for_bodies([_body([1])], seen=seen, max_limit=10) as client:
        with pytest.raises(PagingError, match="limit exceeds configured maximum"):
            paged_search(
                client,
                "point",
                max_records=20,
                limit=50,
                args={"lat": 30.0, "lon": -90.0},
            )
    assert seen == [] and client.request_count == 0


def test_point_paging_respects_remaining_record_budget() -> None:
    seen: list[httpx.Request] = []
    with _client_for_bodies([_body([1, 10]), _body([11, 20]), _body([21])], seen=seen) as client:
        result = paged_search(
            client,
            "point",
            max_records=5,
            limit=2,
            args={"lat": 30.0, "lon": -90.0},
            options={"return_count": False, "return_parcels": True},
        )
    assert result["pages"] == 3 and result["complete"] is True
    assert [f["id"] for f in result["parcels"]["features"]] == [1, 10, 11, 20, 21]
    assert [r.url.params["offset_id"] for r in seen] == ["0", "10", "20"]
    assert [r.url.params["limit"] for r in seen] == ["2", "2", "1"]


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_area_paging_keeps_geometry_on_every_request(method: str) -> None:
    geometry = {"type": "Polygon", "coordinates": [[[-75, 40], [-75, 41], [-74, 40], [-75, 40]]]}
    seen: list[httpx.Request] = []
    notes: list[str] = []
    with _client_for_bodies([_body([1, 2]), _body([3])], seen=seen) as client:
        area_res = paged_search(
            client,
            "area",
            max_records=5,
            limit=2,
            args={"geojson": geometry, "method": method},
            options={"limit": 2},
            on_note=notes.append,
        )
    assert area_res["pages"] == 2 and area_res["complete"] is True
    assert [f["id"] for f in area_res["parcels"]["features"]] == [1, 2, 3]
    assert notes == ["up to 3 requests for 5 records"]
    assert [request.url.params["offset_id"] for request in seen] == ["0", "2"]
    for request in seen:
        assert (request.method, request.url.path) == (method, "/api/v2/parcels/area")
        if method == "POST":
            assert "geojson" not in request.url.params
            assert json.loads(request.content) == {"geojson": geometry}
        else:
            assert request.content == b""
            assert json.loads(request.url.params["geojson"]) == geometry


def test_query_paging_retains_filter_and_initial_id_spelling() -> None:
    query_seen: list[httpx.Request] = []
    with _client_for_bodies([_body(["10", "011"]), _body([12])], seen=query_seen) as client:
        query_res = paged_search(
            client,
            "query",
            max_records=3,
            limit=2,
            args={"fields": {"geoid": {"eq": "06037"}}, "validate_fields": True},
        )
    assert query_res == {**_body(["10", "011", 12]), "pages": 2, "complete": True}
    assert [request.url.params["offset_id"] for request in query_seen] == ["0", "11"]
    for request in query_seen:
        assert request.url.path == "/api/v2/parcels/query"
        assert request.url.params["fields[geoid][eq]"] == "06037"
        assert "validate_fields" not in request.url.params


def test_paged_search_stopping_conditions_and_notes() -> None:
    notes: list[str] = []
    with _client_for_bodies([_body([1, 7]), _body([7, 8])]) as client:
        out = paged_search(
            client,
            "point",
            max_records=4,
            limit=2,
            args={"lat": 30.0, "lon": -90.0},
            on_note=notes.append,
        )
    assert out["complete"] is False and out["pages"] == 2
    assert [f["id"] for f in out["parcels"]["features"]] == [1, 7, 8]
    assert "paging stopped: results not in cursor order" in notes

    notes.clear()
    with _client_for_bodies([_body(["abc", 5]), _body(["abc", "abc"])]) as client:
        out = paged_search(
            client,
            "point",
            max_records=6,
            limit=2,
            args={"lat": 30.0, "lon": -90.0},
            on_note=notes.append,
        )
    assert out["complete"] is False and out["pages"] == 2
    assert "paging stopped: cursor did not advance" in notes

    notes.clear()
    with _client_for_bodies([_body([1, "bad"]), _body([2, 3])]) as client:
        out = paged_search(
            client,
            "point",
            max_records=4,
            limit=2,
            args={"lat": 30.0, "lon": -90.0},
            on_note=notes.append,
        )
    assert out["complete"] is False and out["pages"] == 1
    assert "paging stopped: no cursor in response" in notes


def test_paged_search_merges_siblings_trims_and_preserves_reserved_keys() -> None:
    def uuid_feat(fid: object, uuid: str) -> dict[str, object]:
        return {"type": "Feature", "id": fid, "properties": {"ll_uuid": uuid}}

    def building(bid: str, uuids: list[str]) -> dict[str, object]:
        return {"type": "Feature", "id": bid, "properties": {"ll_uuids": uuids}}

    first = {
        "parcels": {
            "type": "FeatureCollection",
            "features": [uuid_feat(1, "u1"), uuid_feat(2, "u2")],
        },
        "buildings": {"type": "FeatureCollection", "features": [building("b1", ["u1"])]},
        "extras": [1],
        "pages": "server-pages",
        "response_pages": "existing",
        "complete": "server-complete",
    }
    second = {
        "parcels": {
            "type": "FeatureCollection",
            "features": [uuid_feat(3, "u3"), uuid_feat(4, "u4")],
        },
        "buildings": {
            "type": "FeatureCollection",
            "features": [
                building("b3", ["u3"]),
                building("b4", ["u4"]),
                building("straddle", ["u3", "u4"]),
            ],
        },
        "extras": {"shape": "changed"},
    }
    notes: list[str] = []
    with _client_for_bodies([first, second]) as client:
        out = paged_search(
            client,
            "point",
            max_records=3,
            limit=2,
            args={"lat": 30.0, "lon": -90.0},
            on_note=notes.append,
        )
    assert [f["id"] for f in out["parcels"]["features"]] == [1, 2, 3]
    assert [f["id"] for f in out["buildings"]["features"]] == ["b1", "b3", "straddle"]
    assert out["extras"] == [1]
    assert out["pages"] == 2 and out["complete"] is False
    assert "paging stopped: page exceeded requested limit" in notes
    assert out["response_pages"] == "existing"
    assert out["response_complete"] == "server-complete"
    assert "paging note: extras shape changed; later pages ignored for it" in notes
    assert "paging note: response pages not kept (response_pages already present)" in notes
    assert "paging note: response complete kept as response_complete" in notes


def test_mid_stream_error_preserves_only_accepted_pages_for_recovery() -> None:
    progress: dict[str, object] = {}
    failure = httpx.Response(500, text="secret-upstream-body")
    with _client_for_bodies([_body([1, 10], pages="srv"), failure]) as client:
        with pytest.raises(RegridHTTPError) as caught:
            paged_search(
                client,
                "point",
                max_records=6,
                limit=2,
                args={"lat": 30.0, "lon": -90.0},
                progress=progress,
            )
    assert caught.value.status_code == 500 and client.request_count == 2
    rendered = "".join(traceback.format_exception(caught.value))
    assert "secret-test-token" not in rendered and "secret-upstream-body" not in rendered
    notes: list[str] = []
    partial = partial_paged_result(progress, on_note=notes.append)
    assert partial == _body([1, 10], pages=1, complete=False, response_pages="srv")
    assert notes == ["paging note: response pages kept as response_pages"]
    partial["parcels"]["features"].clear()
    assert partial_paged_result(progress)["parcels"]["features"] == _feats(1, 10)


@pytest.mark.parametrize(
    "bad_page",
    [{"parcels": "oops"}, {"parcels": {"features": "oops"}}, {"parcels": []}],
)
def test_paged_search_malformed_page_raises_paging_error(bad_page: object) -> None:
    progress: dict[str, object] = {}
    with _client_for_bodies([_body([1, 2]), bad_page]) as client:
        with pytest.raises(PagingError, match="malformed page") as caught:
            paged_search(
                client,
                "point",
                max_records=4,
                limit=2,
                args={"lat": 30.0, "lon": -90.0},
                progress=progress,
            )
    assert caught.value.code == paging.PAGING_ERR_MALFORMED_PAGE
    assert client.request_count == 2
    assert partial_paged_result(progress) == {**_body([1, 2]), "pages": 1, "complete": False}


def test_paged_search_non_dict_body_raises_decode_error_and_parse_page_guards() -> None:
    progress: dict[str, object] = {}
    with _client_for_bodies([_body([1, 2]), ["not-a-dict"]]) as client:
        with pytest.raises(RegridDecodeError, match="JSON object"):
            paged_search(
                client,
                "point",
                max_records=4,
                limit=2,
                args={"lat": 30.0, "lon": -90.0},
                progress=progress,
            )
    assert progress["pages"] == 1
    with pytest.raises(PagingError, match="malformed page"):
        paging._parse_page(["not-a-dict"])
    assert paging._parse_page({"parcels": {"type": "FeatureCollection"}}) is None


def test_paged_search_merge_variants_and_cap_exhaustion() -> None:
    first = {
        "parcels": _fc(["dup", 1]),
        "buildings": _fc(["b1"]),
        "extras": [1],
        "zoning": None,
        "notes_list": "not-a-list",
        "coll_later": "not-a-coll",
    }
    second = {
        "parcels": _fc(["dup", 2]),
        "buildings": _fc(["b1", "b2"]),
        "extras": {"changed": True},
        "zoning": _fc(["z1"]),
        "later_list": ["a", "a"],
        "notes_list": [1],
        "coll_later": _fc(["c1"]),
    }
    third = {
        "parcels": _fc([4]),
        "extras": [2],
        "later_list": ["b"],
    }
    notes: list[str] = []
    # max_records=4, limit=2 -> requests_cap=2; "dup" is skipped on page 2 so 3 features < 4.
    seen: list[httpx.Request] = []
    with _client_for_bodies([first, second, third], seen=seen) as client:
        out = paged_search(
            client,
            "point",
            max_records=4,
            limit=2,
            args={"lat": 30.0, "lon": -90.0},
            on_note=notes.append,
        )
    assert out["pages"] == 2 and out["complete"] is False
    assert [f["id"] for f in out["parcels"]["features"]] == ["dup", 1, 2]
    assert [f["id"] for f in out["buildings"]["features"]] == ["b1", "b2"]
    assert [f["id"] for f in out["zoning"]["features"]] == ["z1"]
    assert out["later_list"] == ["a", "a"]
    assert "paging note: extras shape changed; later pages ignored for it" in notes
    assert "paging note: notes_list shape changed; later pages ignored for it" in notes
    assert "paging note: coll_later shape changed; later pages ignored for it" in notes

    notes.clear()
    seen.clear()
    with _client_for_bodies([first, second, third], seen=seen) as client:
        out3 = paged_search(
            client,
            "point",
            max_records=5,
            limit=2,
            args={"lat": 30.0, "lon": -90.0},
            on_note=notes.append,
        )
    assert [request.url.params["limit"] for request in seen] == ["2", "2", "1"]
    assert out3["pages"] == 3 and out3["complete"] is False
    assert [f["id"] for f in out3["parcels"]["features"]] == ["dup", 1, 2, 4]
    assert out3["later_list"] == ["a", "a", "b"]
    assert sum("extras shape changed" in n for n in notes) == 1


def test_paged_search_populates_later_metadata_after_null_and_tracks_shape_changes() -> None:
    bodies = [
        {"parcels": _fc([1]), "area": None, "flag": False, "explicit_null": None},
        {"parcels": _fc([2]), "area": {"acres": 1.5}, "flag": True},
    ]
    with _client_for_bodies(bodies) as client:
        out = paged_search(
            client, "point", max_records=2, limit=1, args={"lat": 30.0, "lon": -90.0}
        )
    assert out["area"] == {"acres": 1.5}
    assert out["flag"] is False
    assert "explicit_null" in out and out["explicit_null"] is None

    # A null key first seen on page 2 must not block a non-null dict on page 3.
    later_null_bodies = [
        {"parcels": _fc([1])},
        {"parcels": _fc([2]), "area": None},
        {"parcels": _fc([3]), "area": {"acres": 2.0}},
    ]
    with _client_for_bodies(later_null_bodies) as client:
        out_later = paged_search(
            client, "point", max_records=3, limit=1, args={"lat": 30.0, "lon": -90.0}
        )
    assert out_later["area"] == {"acres": 2.0}

    # Once a null key becomes a non-collection dict on page 2, a list on page 3 is a shape change.
    notes: list[str] = []
    shape_bodies = [
        {"parcels": _fc([1]), "meta": None},
        {"parcels": _fc([2]), "meta": {"a": 1}},
        {"parcels": _fc([3]), "meta": [1, 2]},
    ]
    with _client_for_bodies(shape_bodies) as client:
        out_shape = paged_search(
            client,
            "point",
            max_records=3,
            limit=1,
            args={"lat": 30.0, "lon": -90.0},
            on_note=notes.append,
        )
    assert out_shape["meta"] == {"a": 1}
    assert "paging note: meta shape changed; later pages ignored for it" in notes


def test_paged_search_empty_page_is_complete() -> None:
    with _client_for_bodies([{}]) as client:
        out = paged_search(
            client,
            "point",
            max_records=4,
            limit=2,
            args={"lat": 30.0, "lon": -90.0},
        )
    assert out["parcels"] == {"type": "FeatureCollection", "features": []}
    assert out["pages"] == 1 and out["complete"] is True


@pytest.mark.parametrize(
    "continuation",
    [
        {},
        {"parcels": None},
        {"parcels": {"type": "FeatureCollection"}},
        {"parcels": {"features": None}},
    ],
)
def test_paged_search_missing_continuation_stops_incomplete(
    continuation: dict[str, object],
) -> None:
    seen: list[httpx.Request] = []
    notes: list[str] = []
    progress: dict[str, object] = {}
    bodies = [_body([1, 2]), {**continuation, "discarded": ["invalid"]}, _body([3, 4])]
    with _client_for_bodies(bodies, seen=seen) as client:
        result = paged_search(
            client,
            "point",
            max_records=6,
            limit=2,
            args={"lat": 30.0, "lon": -90.0},
            on_note=notes.append,
            progress=progress,
        )
    assert result["complete"] is False and result["pages"] == len(seen) == 2
    assert result["parcels"]["features"] == _feats(1, 2)
    assert "discarded" not in result
    assert partial_paged_result(progress) == result
    assert "paging stopped: page has no parcels" in notes


def test_paged_search_empty_continuation_is_complete() -> None:
    seen: list[httpx.Request] = []
    with _client_for_bodies([_body([1, 2]), _body([]), _body([3, 4])], seen=seen) as client:
        result = paged_search(
            client, "point", max_records=6, limit=2, args={"lat": 30.0, "lon": -90.0}
        )
    assert result["complete"] is True and result["pages"] == len(seen) == 2
    assert result["parcels"]["features"] == _feats(1, 2)


@pytest.mark.parametrize("first_page", [True, False], ids=["first", "later"])
def test_paged_search_stops_on_overreturn_before_using_more_budget(first_page: bool) -> None:
    seen: list[httpx.Request] = []
    notes: list[str] = []
    progress: dict[str, object] = {}
    initial = [] if first_page else [_body([1, 2])]
    overrun = [1, 2, 3] if first_page else [3, 4, 5]
    with _client_for_bodies([*initial, _body(overrun), _body([6, 7])], seen=seen) as client:
        result = paged_search(
            client,
            "point",
            max_records=8,
            limit=2,
            args={"lat": 30.0, "lon": -90.0},
            on_note=notes.append,
            progress=progress,
        )
    assert result["complete"] is False and result["pages"] == len(seen) == len(initial) + 1
    assert result["parcels"]["features"] == _feats(*range(1, overrun[-1] + 1))
    assert partial_paged_result(progress) == result
    assert "paging stopped: page exceeded requested limit" in notes


@pytest.mark.parametrize(("first_id", "second_id"), [(2, "002"), ("002", 2)])
def test_paged_search_matches_numeric_cursor_representations_for_parcels_only(
    first_id: int | str, second_id: int | str
) -> None:
    bodies = [
        _body([1, first_id], linked=_fc([first_id])),
        _body([second_id, 3], linked=_fc([second_id])),
    ]
    notes: list[str] = []
    with _client_for_bodies(bodies) as client:
        result = paged_search(
            client,
            "point",
            max_records=4,
            limit=2,
            args={"lat": 30.0, "lon": -90.0},
            on_note=notes.append,
        )
    assert result["complete"] is False
    assert result["parcels"]["features"] == _feats(1, first_id, 3)
    assert result["linked"]["features"] == _feats(first_id, second_id)
    assert "paging stopped: results not in cursor order" in notes


@pytest.mark.parametrize(
    "operation,args,max_records,last_ids",
    [
        ("point", {"lat": 30.0, "lon": -90.0}, 5, [3]),
        ("query", {"fields": {"geoid": {"eq": "48113"}}}, 4, [3, 4]),
    ],
    ids=["short-final-page", "full-record-budget"],
)
def test_typed_paging_preserves_new_fields_and_explicit_nulls(
    operation: str, args: dict[str, object], max_records: int, last_ids: list[int]
) -> None:
    seen: list[httpx.Request] = []
    pages = [_body([1, 2], county_note=None), _body(last_ids, future_data={"code": "001"})]
    with TypedRegridClient(
        "secret-test-token", transport=response_transport(pages, seen=seen)
    ) as client:
        result = paged_search_typed(client, operation, max_records=max_records, limit=2, args=args)
    assert isinstance(result, ParcelResponse)
    assert result.parcels is not None
    assert [feature.id for feature in result.parcels.features] == [1, 2, *last_ids]
    assert result.to_dict() == _body(
        [1, 2, *last_ids], county_note=None, future_data={"code": "001"}, pages=2, complete=True
    )
    assert client.request_count == 2
    assert [r.url.params["offset_id"] for r in seen] == ["0", "2"]


def test_typed_paging_rejects_invalid_first_page_without_leaking_evidence() -> None:
    bad_payload = {
        "parcels": {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "id": 1,
                    "properties": {"headline": {"sensitive": "secret-field-value"}},
                }
            ],
        }
    }
    progress: dict[str, object] = {}
    with TypedRegridClient(
        "secret-test-token",
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=bad_payload)),
    ) as typed_client:
        with pytest.raises(RegridDecodeError, match="response failed schema validation") as caught:
            paged_search_typed(
                typed_client,
                "point",
                max_records=2,
                limit=2,
                args={"lat": 30.0, "lon": -90.0},
                progress=progress,
            )
    assert progress == {}
    rendered = "".join(traceback.format_exception(caught.value))
    assert "secret-field-value" not in rendered
    assert "secret-test-token" not in rendered
    assert caught.value.__context__ is None
    assert caught.value.__cause__ is None


@pytest.mark.parametrize(
    "malformed",
    [
        {"parcels": {**_fc([2]), "type": "secret-invalid-type"}},
        {"parcels": {"features": [{"id": 2, "properties": "secret-invalid-properties"}]}},
        _body([2], buildings={"features": "secret-invalid-buildings"}),
    ],
)
def test_paged_search_typed_validates_continuation_before_accepting_it(
    malformed: dict[str, object],
) -> None:
    progress: dict[str, object] = {}
    bodies = [_body([1]), {**malformed, "discarded": "invalid"}, _body([3])]
    responses = iter(bodies)
    with TypedRegridClient(
        "secret-test-token",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=next(responses))),
    ) as client:
        with pytest.raises(RegridDecodeError, match="response failed schema validation") as caught:
            paged_search_typed(
                client,
                "point",
                max_records=3,
                limit=1,
                args={"lat": 30.0, "lon": -90.0},
                progress=progress,
            )
        assert client.request_count == 2
    assert partial_paged_result(progress) == {**bodies[0], "pages": 1, "complete": False}
    assert "secret-" not in "".join(traceback.format_exception(caught.value))
    assert caught.value.__context__ is None and caught.value.__cause__ is None


def test_single_request_methods_do_not_auto_paginate() -> None:
    seen: list[httpx.Request] = []
    with _client_for_bodies([_body([1, 2]), _body([3, 4])], seen=seen) as client:
        res = client.point(30.0, -90.0, limit=2)
    assert len(seen) == 1
    assert [f["id"] for f in res["parcels"]["features"]] == [1, 2]


def test_feature_uuid_variants() -> None:
    assert paging._feature_uuid("not-a-dict") is None
    assert paging._feature_uuid({"properties": None}) is None
    assert paging._feature_uuid({"properties": None, "ll_uuid": "root-u"}) == "root-u"
    assert paging._feature_uuid({"ll_uuid": "root-only-u"}) == "root-only-u"
    assert paging._feature_uuid({"ll_uuid": ""}) is None
    assert paging._feature_uuid({"ll_uuid": 123}) is None
    assert paging._feature_uuid({"properties": {"ll_uuid": "top-u"}, "ll_uuid": "root-u"}) == (
        "top-u"
    )
    assert (
        paging._feature_uuid(
            {"properties": {"ll_uuid": "", "fields": {"ll_uuid": "sub-u"}}, "ll_uuid": "root-u"}
        )
        == "sub-u"
    )
    assert (
        paging._feature_uuid(
            {"properties": {"ll_uuid": "", "fields": {"ll_uuid": ""}}, "ll_uuid": "root-u"}
        )
        == "root-u"
    )
    assert paging._feature_uuid({"properties": {"fields": {"ll_uuid": ""}}}) is None
    assert paging._feature_uuid({"properties": {"fields": "bad"}}) is None


@pytest.mark.parametrize(
    ("args", "options"),
    [
        (["bad"], {}),
        ({}, 123),
        ({1: "x"}, {}),
        ({}, {1: "x"}),
    ],
)
def test_paged_search_rejects_non_mapping_or_non_str_keys(args: object, options: object) -> None:
    seen: list[httpx.Request] = []
    with _client_for_bodies([_body([1])], seen=seen) as client:
        with pytest.raises(PagingError) as caught:
            paged_search(
                client,
                "point",
                max_records=5,
                limit=2,
                args=args,  # type: ignore[arg-type]
                options=options,  # type: ignore[arg-type]
            )
    assert caught.value.code == paging.PAGING_ERR_INVALID_MAPPING
    assert seen == [] and client.request_count == 0


@pytest.mark.parametrize(
    ("operation", "args", "options", "match"),
    [
        ("point", {"lat": 30.0, "lon": -90.0, "limit": 2}, {}, "args\\['limit'\\]"),
        ("point", {"lat": 30.0, "lon": -90.0, "limit": 5}, {}, "args\\['limit'\\]"),
        ("point", {"lat": 30.0, "lon": -90.0, "offset_id": 0}, {}, "offset_id"),
        ("point", {"lat": 30.0, "lon": -90.0, "paging": False}, {}, "Invalid Regrid request"),
        ("point", {"lat": 30.0, "lon": -90.0, "return_count": True}, {}, "return_count"),
        ("point", {"lat": 30.0, "lon": -90.0, "return_parcels": False}, {}, "return_parcels=False"),
        (
            "point",
            {"geojson": {"type": "Point", "coordinates": [0, 0]}, "method": "post"},
            {},
            "POST point",
        ),
        (
            "point",
            {"geojson": {"type": "Point", "coordinates": [0, 0]}},
            {"method": "Post"},
            "POST point",
        ),
    ],
)
def test_paged_search_validates_args_and_lowercase_post_before_request(
    operation: str,
    args: dict[str, object],
    options: dict[str, object],
    match: str,
) -> None:
    seen: list[httpx.Request] = []
    with _client_for_bodies([_body([1])], seen=seen) as client:
        with pytest.raises(PagingError, match=match):
            paged_search(
                client,
                operation,  # type: ignore[arg-type]
                max_records=4,
                limit=2,
                args=args,
                options=options,
            )
    assert seen == [] and client.request_count == 0


def test_paged_search_oversized_digit_cursor_stops_cleanly() -> None:
    huge_id = "9" * 5000
    notes: list[str] = []
    seen: list[httpx.Request] = []
    with _client_for_bodies([_body([1, huge_id]), _body([2])], seen=seen) as client:
        out = paged_search(
            client,
            "point",
            max_records=4,
            limit=2,
            args={"lat": 30.0, "lon": -90.0},
            on_note=notes.append,
        )
    assert len(seen) == 1
    assert out["complete"] is False and out["pages"] == 1
    assert [f["id"] for f in out["parcels"]["features"]] == [1, huge_id]
    assert "paging stopped: no cursor in response" in notes


def test_paged_search_clears_reused_progress_before_fetch() -> None:
    progress: dict[str, object] = {
        "pages": 9,
        "features": [{"id": 99}],
        "merged": {"parcels": _fc([99])},
    }
    with _client_for_bodies([httpx.Response(500)]) as client:
        with pytest.raises(RegridHTTPError):
            paged_search(
                client,
                "point",
                max_records=4,
                limit=2,
                args={"lat": 30.0, "lon": -90.0},
                progress=progress,
            )
    assert progress == {}


def test_paged_search_does_not_mutate_merged_if_order_check_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    progress: dict[str, object] = {}
    calls = 0
    real_order = paging._in_cursor_order

    def failing_order(page: list[object], cursor: int) -> bool:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("order check failed")
        return real_order(page, cursor)

    monkeypatch.setattr(paging, "_in_cursor_order", failing_order)
    first = _body([1, 2])
    second = _body([3, 4], buildings=_fc(["b3"]), extras=[1])
    with _client_for_bodies([first, second]) as client:
        with pytest.raises(RuntimeError, match="order check failed"):
            paged_search(
                client,
                "point",
                max_records=4,
                limit=2,
                args={"lat": 30.0, "lon": -90.0},
                progress=progress,
            )
    assert progress["pages"] == 1
    assert [f["id"] for f in progress["features"]] == [1, 2]  # type: ignore[index]
    assert "buildings" not in progress["merged"]  # type: ignore[operator]
    assert "extras" not in progress["merged"]  # type: ignore[operator]


@pytest.mark.parametrize("overrun", [False, True])
def test_recovered_progress_keeps_only_budgeted_rows_after_result_mutation(overrun: bool) -> None:
    progress: dict[str, object] = {}
    last = _body([3, 4, 5] if overrun else [3, 4])
    with _client_for_bodies([_body([1, 2]), last]) as client:
        result = paged_search(
            client,
            "point",
            max_records=4,
            limit=2,
            args={"lat": 30.0, "lon": -90.0},
            progress=progress,
        )
    assert result == {**_body([1, 2, 3, 4]), "pages": 2, "complete": not overrun}
    result["parcels"]["features"].clear()
    assert partial_paged_result(progress) == {**_body([1, 2, 3, 4]), "pages": 2, "complete": False}


@pytest.mark.parametrize(
    "progress", ["not-a-mapping", {}, {"merged": {}, "features": [], "pages": 0}]
)
def test_partial_result_rejects_missing_progress(progress: object) -> None:
    with pytest.raises(PagingError) as caught:
        partial_paged_result(progress)  # type: ignore[arg-type]
    assert caught.value.code == paging.PAGING_ERR_INVALID_PROGRESS


@pytest.mark.parametrize(
    "operation,args,body",
    [
        ("point", {"lat": 30.0, "lon": -90.0}, {}),
        ("query", {"fields": {"geoid": {"eq": "48113"}}}, {"unexpected": 1}),
    ],
)
def test_typed_paging_requires_a_dataset_before_recording_progress(
    operation: str, args: dict[str, object], body: dict[str, object]
) -> None:
    progress: dict[str, object] = {}
    with TypedRegridClient("secret-test-token", transport=response_transport([body])) as client:
        with pytest.raises(RegridDecodeError, match="response failed schema validation"):
            paged_search_typed(
                client, operation, max_records=2, limit=1, args=args, progress=progress
            )
    assert client.request_count == 1 and progress == {}


@pytest.mark.parametrize(
    "body",
    [{"parcels": None}, {"buildings": _fc([1])}, {"buildings": None}, {"zoning": None}],
    ids=["null-parcels", "buildings-only", "null-buildings", "null-zoning"],
)
def test_typed_first_page_without_parcels_keeps_sibling_datasets(body: dict[str, object]) -> None:
    with TypedRegridClient(
        "secret-test-token",
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=body)),
    ) as client:
        result = paged_search_typed(
            client,
            "point",
            max_records=4,
            limit=2,
            args={"lat": 30.0, "lon": -90.0},
        )
    assert client.request_count == 1
    assert isinstance(result, ParcelResponse)
    assert result.to_dict() == {**body, "parcels": _fc([]), "pages": 1, "complete": True}


def test_paged_search_clears_reused_progress_on_pre_validation_error() -> None:
    progress: dict[str, object] = {
        "pages": 3,
        "features": [{"id": 99}],
        "merged": {"parcels": _fc([99])},
    }
    with _client_for_bodies([_body([1])]) as client:
        with pytest.raises(PagingError) as caught:
            paged_search(
                client,
                "point",
                max_records=4,
                limit=2,
                args={"lat": 30.0, "lon": -90.0},
                options={"return_parcels": False},
                progress=progress,
            )
    assert caught.value.code == paging.PAGING_ERR_RETURN_PARCELS
    assert progress == {}


def test_partial_paged_result_snapshot_in_on_note_not_mutated_by_later_pages() -> None:
    progress: dict[str, object] = {}
    snapshots: list[dict[str, object]] = []
    notes: list[str] = []

    def on_note(message: str) -> None:
        notes.append(message)
        if "shape changed" in message:
            snapshots.append(partial_paged_result(progress))

    first = {
        "parcels": _fc([1, 2]),
        "buildings": _fc(["b1"]),
        "extras": [1],
    }
    second = {
        "parcels": _fc([3, 4]),
        "buildings": _fc(["b2"]),
        "extras": {"changed": True},
    }
    third = {
        "parcels": _fc([5]),
        "buildings": _fc(["b3"]),
        "extras": [3],
    }

    with _client_for_bodies([first, second, third]) as client:
        final = paged_search(
            client,
            "point",
            max_records=6,
            limit=2,
            args={"lat": 30.0, "lon": -90.0},
            progress=progress,
            on_note=on_note,
        )

    assert len(snapshots) == 1
    snap = snapshots[0]
    assert snap["pages"] == 2
    assert [f["id"] for f in snap["parcels"]["features"]] == [1, 2, 3, 4]  # type: ignore[index]
    assert [f["id"] for f in snap["buildings"]["features"]] == ["b1", "b2"]  # type: ignore[index]
    assert [f["id"] for f in final["buildings"]["features"]] == ["b1", "b2", "b3"]


def test_paged_search_sanitizes_control_characters_in_shape_note_key() -> None:
    bad_key = "extra\nregrid: fake\x1b[31m\x9b31m\x85\u2028\u2029\u202e\x7f"
    first = {"parcels": _fc([1, 2]), bad_key: [1]}
    second = {"parcels": _fc([3]), bad_key: {"changed": True}}
    notes: list[str] = []

    with _client_for_bodies([first, second]) as client:
        paged_search(
            client,
            "point",
            max_records=4,
            limit=2,
            args={"lat": 30.0, "lon": -90.0},
            on_note=notes.append,
        )

    shape_notes = [n for n in notes if "shape changed" in n]
    assert len(shape_notes) == 1
    for forbidden in ("\n", "\r", "\x1b", "\x7f", "\x85", "\x9b", "\u2028", "\u2029", "\u202e"):
        assert forbidden not in shape_notes[0]
    assert "regrid: fake" in shape_notes[0]


def test_paged_search_typed_converts_recursion_error_to_decode_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom(_cls: type[ParcelResponse], _data: object) -> ParcelResponse:
        raise RecursionError("secret-nested-payload")

    monkeypatch.setattr(ParcelResponse, "model_validate", classmethod(_boom))
    with TypedRegridClient(
        "secret-test-token",
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"parcels": _fc([1])})),
    ) as typed_client:
        with pytest.raises(RegridDecodeError, match="schema validation") as exc_info:
            paged_search_typed(
                typed_client,
                "point",
                max_records=2,
                limit=2,
                args={"lat": 30.0, "lon": -90.0},
            )
    assert "secret-nested-payload" not in str(exc_info.value)
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None


@pytest.mark.parametrize(
    ("operation", "args"),
    [
        ("point", {"lat": 30.0, "lon": -90.0}),
        ("area", {"geojson": {"type": "Point", "coordinates": [-90.0, 30.0]}}),
        ("query", {"fields": {"geoid": {"eq": "48113"}}}),
    ],
)
@pytest.mark.parametrize("bad_return_count", ["false", 1])
def test_paged_search_rejects_non_bool_truthy_return_count_as_validation(
    operation: str, args: dict[str, object], bad_return_count: object
) -> None:
    seen: list[httpx.Request] = []
    notes: list[str] = []
    with _client_for_bodies([_body([1])], seen=seen) as client:
        with pytest.raises(PagingError, match="^Invalid Regrid request parameters$") as caught:
            paged_search(
                client,
                operation,  # type: ignore[arg-type]
                max_records=4,
                limit=2,
                args=args,
                options={"return_count": bad_return_count},
                on_note=notes.append,
            )
    assert caught.value.code == paging.PAGING_ERR_VALIDATION
    assert caught.value.__context__ is None
    assert caught.value.__cause__ is None
    assert notes == []
    assert seen == [] and client.request_count == 0


@pytest.mark.parametrize(
    ("operation", "args", "options", "match"),
    [
        ("point", {"lat": 999, "lon": -90.0}, {}, "^Invalid Regrid request parameters$"),
        ("point", {"geojson": "{not-json SECRET"}, {}, "^Invalid Regrid GeoJSON request$"),
        (
            "point",
            {"geojson": {"type": "Polygon", "coordinates": []}},
            {},
            "^Invalid Regrid request parameters$",
        ),
        (
            "point",
            {"lat": 30.0, "lon": -90.0, "unexpected_arg": "secret"},
            {},
            "^Invalid Regrid request parameters$",
        ),
        (
            "point",
            {"lat": 30.0, "lon": -90.0},
            {"unsupported_opt": True},
            "^Invalid Regrid request parameters$",
        ),
        (
            "point",
            {"lat": 30.0, "lon": -90.0, "country": "ca"},
            {"return_zoning": True},
            "^Invalid Regrid request parameters$",
        ),
        (
            "point",
            {"lat": 30.0, "lon": -90.0, "self": 1},
            {},
            "^Invalid Regrid request parameters$",
        ),
        ("area", {}, {}, "^Invalid Regrid request parameters$"),
        ("area", {"unexpected_arg": 1}, {}, "^Invalid Regrid request parameters$"),
        ("area", {"geojson": "{not-json SECRET"}, {}, "^Invalid Regrid GeoJSON request$"),
        (
            "area",
            {"geojson": "{not-json SECRET", "method": "POST"},
            {},
            "^Invalid Regrid GeoJSON request$",
        ),
        (
            "area",
            {"geojson": {"type": "Point", "coordinates": [-90.0, 30.0]}},
            {"unsupported_opt": 1},
            "^Invalid Regrid request parameters$",
        ),
        (
            "area",
            {"geojson": {"type": "Point", "coordinates": [-90.0, 30.0]}, "unexpected_arg": 1},
            {},
            "^Invalid Regrid request parameters$",
        ),
        ("query", {}, {}, "^Invalid Regrid request parameters$"),
        (
            "query",
            {"fields": {"geoid": {"eq": "48113"}}, "self": 1},
            {},
            "^Invalid Regrid request parameters$",
        ),
        (
            "query",
            {"fields": {"geoid": {"eq": "48113"}}, "max_limit": 5},
            {},
            "^Invalid Regrid request parameters$",
        ),
    ],
)
def test_paged_search_prevalidates_args_before_emitting_budget_note(
    operation: str, args: dict[str, object], options: dict[str, object], match: str
) -> None:
    seen: list[httpx.Request] = []
    notes: list[str] = []
    with _client_for_bodies([_body([1])], seen=seen) as client:
        with pytest.raises(PagingError, match=match) as caught:
            paged_search(
                client,
                operation,  # type: ignore[arg-type]
                max_records=4,
                limit=2,
                args=args,
                options=options,
                on_note=notes.append,
            )
    assert caught.value.code == paging.PAGING_ERR_VALIDATION
    assert caught.value.__context__ is None
    assert caught.value.__cause__ is None
    assert "SECRET" not in str(caught.value)
    assert notes == []
    assert seen == [] and client.request_count == 0


def test_paged_search_incompatible_query_and_limit_error_strip_context_before_note() -> None:
    seen: list[httpx.Request] = []
    notes: list[str] = []
    with _client_for_bodies([_body([1])], seen=seen, max_limit=10) as client:
        with pytest.raises(PagingError) as incompatible:
            paged_search(
                client,
                "query",
                max_records=4,
                limit=2,
                args={"fields": {"yearbuilt": {"order": "ASC"}}},
                on_note=notes.append,
            )
        assert incompatible.value.code == paging.PAGING_ERR_INCOMPATIBLE_QUERY
        assert incompatible.value.__context__ is None
        assert incompatible.value.__cause__ is None

        with pytest.raises(PagingError, match="exceeds configured maximum") as over_max:
            paged_search(
                client,
                "point",
                max_records=20,
                limit=50,
                args={"lat": 30.0, "lon": -90.0},
                on_note=notes.append,
            )
        assert over_max.value.code == paging.PAGING_ERR_VALIDATION
        assert over_max.value.__context__ is None
        assert over_max.value.__cause__ is None
    assert notes == []
    assert seen == []


@pytest.mark.parametrize(
    ("tail_id", "expected_ids"),
    [("non-numeric-tail", ["dup", 1, "non-numeric-tail"]), (2, ["dup", 1, 2])],
    ids=["non-numeric-tail", "numeric-tail"],
)
def test_paged_search_emits_record_budget_reached_before_cursor_check(
    tail_id: object, expected_ids: list[object]
) -> None:
    seen: list[httpx.Request] = []
    notes: list[str] = []
    bodies = [_body(["dup", 1]), _body(["dup", tail_id]), _body([99])]
    with _client_for_bodies(bodies, seen=seen) as client:
        out = paged_search(
            client,
            "point",
            max_records=4,
            limit=2,
            args={"lat": 30.0, "lon": -90.0},
            on_note=notes.append,
        )
    assert len(seen) == 2
    assert out["pages"] == 2
    assert out["complete"] is False
    assert [f["id"] for f in out["parcels"]["features"]] == expected_ids
    assert "paging stopped: record budget reached" in notes
    assert "paging stopped: no cursor in response" not in notes


def test_paged_search_trims_overrun_siblings_with_top_level_ll_uuid() -> None:
    first = {
        "parcels": {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "id": 1, "ll_uuid": "u1"},
                {"type": "Feature", "id": 2, "properties": None, "ll_uuid": "u2"},
            ],
        },
        "buildings": {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "id": "b1", "properties": {"ll_uuids": ["u1"]}},
                {"type": "Feature", "id": "b2", "ll_uuid": "u2"},
            ],
        },
    }
    second = {
        "parcels": {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "id": 3, "properties": None, "ll_uuid": "u3"},
                {"type": "Feature", "id": 4, "ll_uuid": "u4"},
            ],
        },
        "buildings": {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "id": "b3", "ll_uuid": "u3"},
                {"type": "Feature", "id": "b4", "ll_uuid": "u4"},
                {"type": "Feature", "id": "b4_prop", "properties": {"ll_uuids": ["u4"]}},
                {"type": "Feature", "id": "straddle", "properties": {"ll_uuids": ["u3", "u4"]}},
            ],
        },
    }
    notes: list[str] = []
    with _client_for_bodies([first, second]) as client:
        out = paged_search(
            client,
            "point",
            max_records=3,
            limit=2,
            args={"lat": 30.0, "lon": -90.0},
            on_note=notes.append,
        )
    assert out["pages"] == 2 and out["complete"] is False
    assert [f["id"] for f in out["parcels"]["features"]] == [1, 2, 3]
    assert [f["id"] for f in out["buildings"]["features"]] == ["b1", "b2", "b3", "straddle"]
    assert "paging stopped: page exceeded requested limit" in notes


@pytest.mark.parametrize("oversized_id", [1 << 63, str(1 << 63)])
def test_paged_search_stops_cleanly_when_next_cursor_exceeds_max_offset_id(
    oversized_id: int | str,
) -> None:
    page1 = _body([1, oversized_id])
    notes: list[str] = []
    with _client_for_bodies([page1]) as client:
        out = paged_search(
            client,
            "point",
            max_records=4,
            limit=2,
            args={"lat": 30.0, "lon": -90.0},
            on_note=notes.append,
        )
        assert client.request_count == 1
    assert out["pages"] == 1 and out["complete"] is False
    assert [f["id"] for f in out["parcels"]["features"]] == [1, oversized_id]
    assert notes == [
        "up to 2 requests for 4 records",
        "paging stopped: no cursor in response",
    ]


def test_paged_search_still_detects_non_ascending_order_with_oversized_id() -> None:
    page1 = _body([1 << 63, 10])
    notes: list[str] = []
    with _client_for_bodies([page1]) as client:
        out = paged_search(
            client,
            "point",
            max_records=4,
            limit=2,
            args={"lat": 30.0, "lon": -90.0},
            on_note=notes.append,
        )
        assert client.request_count == 1
    assert out["pages"] == 1 and out["complete"] is False
    assert notes == [
        "up to 2 requests for 4 records",
        "paging stopped: results not in cursor order",
    ]


def test_zero_padding_beyond_integer_digit_limit_cannot_hide_duplicate():
    padded = "0" * 5000 + "42"
    seen = []
    with _client_for_bodies([_body([padded]), _body([42])], seen=seen) as client:
        result = paged_search(client, "point", max_records=2, limit=1, args={"lat": 30, "lon": -90})
    assert [r.url.params["offset_id"] for r in seen] == ["0", "42"]
    assert result["parcels"]["features"] == _feats(padded)
    assert not result["complete"]


def test_overrun_trims_only_list_siblings_exclusive_to_dropped_parcel():
    shared = {"properties": {"ll_uuids": ["keep", "drop"]}}
    siblings = [{"ll_uuid": "keep"}, {"ll_uuid": "drop"}, shared, None, "metadata"]
    page = _body([1, 2], matches=siblings)
    for parcel, uuid in zip(page["parcels"]["features"], ["keep", "drop"], strict=True):
        parcel["ll_uuid"] = uuid
    progress = {}
    with _client_for_bodies([page]) as client:
        result = paged_search(
            client, "point", max_records=1, limit=1, args={"lat": 30, "lon": -90}, progress=progress
        )
    assert result["matches"] == [siblings[0], shared, None, "metadata"]
    assert partial_paged_result(progress) == result


def test_invalid_progress_fails_before_request() -> None:
    progress = ["previous result"]
    with _client_for_bodies([_body([1])]) as client:
        with pytest.raises(PagingError) as caught:
            paged_search(
                client,
                "point",
                max_records=1,
                limit=1,
                args={"lat": 30, "lon": -90},
                progress=progress,  # type: ignore[arg-type]
            )
    assert caught.value.code == paging.PAGING_ERR_INVALID_PROGRESS
    assert client.request_count == 0
    assert progress == ["previous result"]


def test_progress_cannot_erase_conflicting_options_before_validation() -> None:
    options = {"return_count": True}
    with _client_for_bodies([_body([1])]) as client:
        with pytest.raises(PagingError) as caught:
            paged_search(
                client,
                "point",
                max_records=1,
                limit=1,
                args={"lat": 30, "lon": -90},
                options=options,
                progress=options,
            )
    assert caught.value.code == paging.PAGING_ERR_INVALID_PROGRESS
    assert client.request_count == 0
    assert options == {"return_count": True}


def test_overrun_matches_equivalent_uuid_references():
    keep = "123e4567-e89b-42d3-a456-426614174000"
    drop = "123e4567-e89b-42d3-a456-426614174001"
    shared = {"properties": {"ll_uuids": [keep.upper(), drop]}}
    siblings = [
        {"ll_uuid": drop.upper()},
        {"properties": {"ll_uuids": [drop.replace("-", "")]}},
        shared,
    ]
    page = _body([1, 2], matches=siblings)
    for parcel, uuid in zip(page["parcels"]["features"], [keep, drop], strict=True):
        parcel["ll_uuid"] = uuid
    with _client_for_bodies([page]) as client:
        result = paged_search(client, "point", max_records=1, limit=1, args={"lat": 30, "lon": -90})
    assert result["matches"] == [shared]
