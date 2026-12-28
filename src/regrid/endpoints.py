"""Typed endpoint helpers for Regrid's supplied v2 OpenAPI contract.

Results remain dictionaries to preserve county-specific and premium attributes.
Only options documented for the selected endpoint are accepted.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from ._uuid import parcel_uuid
from .config import validate_limit
from .requests import (
    CountryInput,
    GeometryInput,
    MethodInput,
    PointRequest,
    QueryRequest,
    TextInput,
    TokenRequest,
    safe_validate,
    validate_options,
)

_COMMON = {"return_custom", "return_field_labels", "return_stacked"}
_PREMIUM = {
    "return_zoning",
    "return_matched_buildings",
    "return_matched_addresses",
    "return_enhanced_ownership",
    "return_parcels",
}
_USAGE = {
    "return_full_history",
    "begin_date",
    "end_date",
    "return_by_token",
    "return_by_this_token",
}
_SCHEMA_NAMES = {"parcel", "building", "address", "enhanced_ownership", "zoning", "ca"}


class QueryPagingError(ValueError):
    """Query filters that are valid on their own but cannot be used with offset_id paging."""


def _country(country: str) -> str:
    value = country.lower() if isinstance(country, str) else country
    country = safe_validate(CountryInput, {"value": value}).value
    return "" if country == "us" else "/ca"


def _text(value: str) -> str:
    return safe_validate(TextInput, {"value": value}).value


def _json(value: Any) -> str:
    try:
        dumped = json.dumps(value, separators=(",", ":"), allow_nan=False, ensure_ascii=False)
        dumped.encode("utf-8")
        return dumped
    except (TypeError, ValueError, OverflowError, RecursionError, UnicodeError):
        pass
    # Raise outside the except block: __context__ would retain the raw input.
    raise ValueError("Invalid Regrid JSON request")


class _InvalidJsonKeyError(Exception):
    pass


def _plain_json(value: Any, *, kind: str = "GeoJSON") -> Any:
    def convert(item: Any) -> Any:
        if isinstance(item, Mapping):
            out: dict[str, Any] = {}
            for key, val in item.items():
                if not isinstance(key, str):
                    raise _InvalidJsonKeyError
                out[key] = convert(val)
            return out
        if isinstance(item, (list, tuple)):
            return [convert(val) for val in item]
        return item

    reason = ""
    try:
        return convert(value)
    except _InvalidJsonKeyError:
        reason = "Invalid Regrid request parameters"
    except RecursionError:
        reason = f"Invalid Regrid {kind} request"
    # Raise outside the except block: __context__ would retain the raw input.
    raise ValueError(reason)


def _parse_geometry(value: Mapping[str, Any] | str) -> dict[str, Any]:
    if isinstance(value, str):
        from .offline.fields import unique_json_object

        valid = True
        try:
            value = json.loads(value, object_pairs_hook=unique_json_object)
        except (ValueError, TypeError, RecursionError):
            valid = False
        # Raise outside the except block: __context__ would retain the raw input.
        if not valid:
            raise ValueError("Invalid Regrid GeoJSON request")
    elif isinstance(value, Mapping):
        value = _plain_json(value)
    if not isinstance(value, dict) or not isinstance(value.get("type"), str) or not value["type"]:
        raise ValueError("Invalid Regrid request parameters")
    return value


def _geometry(value: Mapping[str, Any] | str) -> dict[str, Any]:
    return safe_validate(GeometryInput, {"geojson": _parse_geometry(value)}).geojson


def _geometry_with_json(value: Mapping[str, Any] | str) -> tuple[dict[str, Any], str]:
    parsed = _parse_geometry(value)
    valid = True
    dumped = ""
    try:
        dumped = json.dumps(parsed, separators=(",", ":"), allow_nan=False, ensure_ascii=False)
        dumped.encode("utf-8")
    except (TypeError, ValueError, OverflowError, RecursionError, UnicodeError):
        valid = False
    # Raise outside the except block: __context__ would retain the raw input.
    if not valid:
        raise ValueError("Invalid Regrid request parameters")
    return parsed, dumped


def _options(options: dict[str, Any], allowed: set[str]) -> dict[str, Any]:
    return validate_options(options, allowed)


def _parcel_options_for_prefix(prefix: str) -> set[str]:
    return _COMMON | (_PREMIUM if not prefix else set())


def _point_request(
    lat: float | None = None,
    lon: float | None = None,
    *,
    geojson: Mapping[str, Any] | str | None = None,
    country: str = "us",
    method: str = "GET",
    **options: Any,
) -> tuple[str, str, dict[str, Any], dict[str, Any] | None]:
    prefix = _country(country)
    req_method = safe_validate(
        MethodInput, {"value": method.upper() if isinstance(method, str) else method}
    ).value
    allowed = _parcel_options_for_prefix(prefix) | {"radius", "limit", "return_count"}
    if not prefix:
        allowed.add("return_custom_id")
    if req_method == "GET":
        allowed |= {"offset_id", "return_geometry"}
    params = _options(options, allowed)
    geometry: dict[str, Any] | None = None
    serialized_geometry: str | None = None
    if geojson is not None:
        if req_method == "POST":
            geometry = _geometry(geojson)
        else:
            geometry, serialized_geometry = _geometry_with_json(geojson)
    point = safe_validate(
        PointRequest, {"lat": lat, "lon": lon, "geojson": geometry, "method": req_method}
    )
    if point.lat is not None:
        params["lat"] = point.lat
    if point.lon is not None:
        params["lon"] = point.lon
    body = None
    if geometry is not None:
        if req_method == "POST":
            body = {"geojson": geometry}
        else:
            params["geojson"] = serialized_geometry
    return req_method, f"{prefix}/parcels/point", params, body


def _area_request(
    geojson: Mapping[str, Any] | str,
    *,
    country: str = "us",
    method: str = "GET",
    **options: Any,
) -> tuple[str, str, dict[str, Any], dict[str, Any] | None]:
    prefix = _country(country)
    req_method = safe_validate(
        MethodInput, {"value": method.upper() if isinstance(method, str) else method}
    ).value
    allowed = _parcel_options_for_prefix(prefix) | {
        "radius",
        "offset_id",
        "limit",
        "return_geometry",
        "return_count",
    }
    if not prefix:
        allowed.add("return_custom_id")
    params = _options(options, allowed)
    if req_method == "POST":
        return req_method, f"{prefix}/parcels/area", params, {"geojson": _geometry(geojson)}
    _, params["geojson"] = _geometry_with_json(geojson)
    return req_method, f"{prefix}/parcels/area", params, None


def _query_params(
    fields: Mapping[str, Mapping[str, Any]],
    *,
    country: str,
    validate_fields: bool,
    allow_unknown_fields: bool,
    options: dict[str, Any],
    paging: bool = False,
) -> tuple[str, dict[str, Any]]:
    if type(validate_fields) is not bool or type(allow_unknown_fields) is not bool:
        raise ValueError("Catalog validation flags must be booleans")
    prefix = _country(country)
    allowed = _parcel_options_for_prefix(prefix) | {
        "offset_id",
        "geojson",
        "radius",
        "limit",
        "path",
        "return_count",
        "return_geometry",
    }
    if not prefix:
        allowed.add("return_custom_id")
    params = _options(options, allowed)
    if "geojson" in params:
        _, params["geojson"] = _geometry_with_json(params["geojson"])
    if isinstance(fields, Mapping):
        fields = {
            key: dict(value) if isinstance(value, Mapping) else value
            for key, value in fields.items()
        }
    validated = safe_validate(QueryRequest, {"fields": fields}).fields
    if validate_fields:
        from .query_catalog import validate_catalog_filters

        validate_catalog_filters(
            validated,
            country="ca" if prefix else "us",
            allow_unknown=allow_unknown_fields,
            paging=paging or params.get("offset_id") is not None,
        )
    if (paging or params.get("offset_id") is not None) and any(
        "order" in operators for operators in validated.values()
    ):
        raise ValueError("order operator cannot be used with offset_id paging")
    for field, operators in validated.items():
        for operator, value in operators.items():
            # HTTPX uses str(value), which can return an enum name instead of its value.
            value = str.__str__(value) if isinstance(value, str) else _json(value)
            params[f"fields[{field}][{operator}]"] = value
    return prefix, params


def _validate_query(
    fields: Mapping[str, Mapping[str, Any]],
    *,
    country: str = "us",
    paging: bool = False,
    validate_fields: bool = False,
    allow_unknown_fields: bool = False,
    max_limit: int = 1000,
    options: dict[str, Any],
) -> None:
    if type(paging) is not bool:
        raise ValueError("paging must be a boolean")
    max_limit = validate_limit(max_limit, 1000)
    if options.get("limit") is not None:
        validate_limit(options["limit"], max_limit)
    kwargs: dict[str, Any] = {
        "country": country,
        "validate_fields": validate_fields,
        "allow_unknown_fields": allow_unknown_fields,
        "options": options,
    }
    if not paging:
        _query_params(fields, **kwargs)
        return
    # The bounded pager owns the cursor: check offset_id's type alone so an explicit
    # cursor cannot turn an ordering conflict into an ordinary validation error.
    cursorless = {key: value for key, value in options.items() if key != "offset_id"}
    if "offset_id" in options:
        validate_options({"offset_id": options["offset_id"]}, {"offset_id"})
    _query_params(fields, **{**kwargs, "options": cursorless})
    if "offset_id" in options:
        raise QueryPagingError("offset_id cannot be used with paging")
    if options.get("return_count") is True:
        raise QueryPagingError("return_count cannot be used with paging")
    if options.get("return_parcels") is False:
        raise QueryPagingError("return_parcels=False cannot be used with paging")
    try:
        _query_params(fields, paging=True, **kwargs)
    except ValueError:
        pass  # leave the except block so the sanitized error carries no context
    else:
        return
    raise QueryPagingError("Query filters are incompatible with offset_id paging")


def validate_query_offline(
    fields: Mapping[str, Mapping[str, Any]],
    *,
    country: str = "us",
    paging: bool = False,
    validate_fields: bool = False,
    allow_unknown_fields: bool = False,
    max_limit: int = 1000,
    **options: Any,
) -> None:
    """Validate a query without constructing a client or sending a request.

    With ``paging=True`` the filters are also checked for use with ``offset_id`` paging;
    a filter that is valid unpaged but not pageable raises ``QueryPagingError``.
    """
    _validate_query(
        fields,
        country=country,
        paging=paging,
        validate_fields=validate_fields,
        allow_unknown_fields=allow_unknown_fields,
        max_limit=max_limit,
        options=options,
    )


class EndpointsMixin:
    """Endpoint methods used by the synchronous client transport."""

    max_limit: int

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raise NotImplementedError

    def point(
        self,
        lat: float | None = None,
        lon: float | None = None,
        *,
        geojson: Mapping[str, Any] | str | None = None,
        country: str = "us",
        method: str = "GET",
        **options: Any,
    ) -> dict[str, Any]:
        """Find parcels at coordinates or GeoJSON points; POST requires GeoJSON."""
        req_method, path, params, body = _point_request(
            lat, lon, geojson=geojson, country=country, method=method, **options
        )
        return self._request(req_method, path, params=params, json=body)

    def area(
        self,
        geojson: Mapping[str, Any] | str,
        *,
        country: str = "us",
        method: str = "GET",
        **options: Any,
    ) -> dict[str, Any]:
        """Search geometry using GET query JSON or a POST JSON body."""
        req_method, path, params, body = _area_request(
            geojson, country=country, method=method, **options
        )
        return self._request(req_method, path, params=params, json=body)

    def address(self, query: str, *, country: str = "us", **options: Any) -> dict[str, Any]:
        """Search an address; use path to disambiguate its geography."""
        prefix = _country(country)
        params = _options(options, _parcel_options_for_prefix(prefix) | {"path", "limit"})
        params["query"] = _text(query)
        return self._request("GET", f"{prefix}/parcels/address", params=params)

    def apn(self, parcelnumb: str, *, country: str = "us", **options: Any) -> dict[str, Any]:
        """Search an APN as a string, preserving leading zeros and letters."""
        prefix = _country(country)
        params = _options(options, _parcel_options_for_prefix(prefix) | {"path", "limit"})
        params["parcelnumb"] = _text(parcelnumb)
        return self._request("GET", f"{prefix}/parcels/apn", params=params)

    def owner(self, owner: str, *, country: str = "us", **options: Any) -> dict[str, Any]:
        """Search an owner-name prefix (US only, at least four characters)."""
        prefix = _country(country)
        if prefix:
            raise ValueError("owner search is only documented for the US")
        owner = _text(owner)
        if len(owner.strip()) < 4:
            raise ValueError("owner must contain at least four characters")
        params = _options(options, _parcel_options_for_prefix(prefix) | {"path", "limit"})
        params["owner"] = owner
        return self._request("GET", "/parcels/owner", params=params)

    def query(
        self,
        fields: Mapping[str, Mapping[str, Any]],
        *,
        country: str = "us",
        validate_fields: bool = False,
        allow_unknown_fields: bool = False,
        **options: Any,
    ) -> dict[str, Any]:
        """Query up to four fields, e.g. {'geoid': {'eq': '48113'}}."""
        prefix, params = _query_params(
            fields,
            country=country,
            validate_fields=validate_fields,
            allow_unknown_fields=allow_unknown_fields,
            options=options,
        )
        return self._request("GET", f"{prefix}/parcels/query", params=params)

    def validate_query(
        self,
        fields: Mapping[str, Mapping[str, Any]],
        *,
        country: str = "us",
        paging: bool = False,
        validate_fields: bool = False,
        allow_unknown_fields: bool = False,
        **options: Any,
    ) -> None:
        """Validate a query exactly as ``query`` would, without sending a request.

        With ``paging=True`` the filters are also checked for use with ``offset_id`` paging;
        a filter that is valid unpaged but not pageable raises ``QueryPagingError``.
        """
        _validate_query(
            fields,
            country=country,
            paging=paging,
            validate_fields=validate_fields,
            allow_unknown_fields=allow_unknown_fields,
            max_limit=self.max_limit,
            options=options,
        )

    def parcel(self, ll_uuid: str, *, country: str = "us", **options: Any) -> dict[str, Any]:
        """Retrieve one parcel by its Regrid UUID."""
        prefix = _country(country)
        params = _options(options, _parcel_options_for_prefix(prefix))
        try:
            parcel_id = str(parcel_uuid(_text(ll_uuid)))
        except (ValueError, AttributeError):
            pass  # Leave the parser exception and its rejected input behind.
        else:
            return self._request("GET", f"{prefix}/parcels/{parcel_id}", params=params)
        raise ValueError("ll_uuid must be a valid UUID")

    def parcel_path(self, path: str, *, country: str = "us", **options: Any) -> dict[str, Any]:
        """Retrieve one parcel by its full canonical path."""
        prefix = _country(country)
        params = _options(options, _parcel_options_for_prefix(prefix))
        params["path"] = _text(path)
        return self._request("GET", f"{prefix}/parcels/path", params=params)

    def typeahead(self, query: str, *, country: str = "us") -> dict[str, Any]:
        """Enterprise US address autocomplete; accepts a client token at client creation."""
        if _country(country):
            raise ValueError("typeahead is only documented for the US")
        return self._request("GET", "/parcels/typeahead", params={"query": _text(query)})

    def client_token_typeahead(self, exp: float | None = None) -> dict[str, Any]:
        """Create a temporary typeahead-only token; exp is a duration in seconds."""
        params = safe_validate(TokenRequest, {"exp": exp}).model_dump(exclude_none=True)
        return self._request("GET", "/client_token/typeahead", params=params)

    def schema(self, name: str = "parcel", **options: Any) -> dict[str, Any]:
        """Fetch a public schema; parcel accepts premium_only=True or False."""
        if not isinstance(name, str) or name not in _SCHEMA_NAMES:
            raise ValueError("Unknown schema name")
        params = _options(options, {"premium_only"} if name == "parcel" else set())
        return self._request("GET", "/schemas/" + name, params=params)

    def verse(self, *, country: str = "us", **options: Any) -> dict[str, Any]:
        """Retrieve county or Canadian administrative-area source metadata."""
        params = _options(options, {"return_geometry"})
        return self._request("GET", f"{_country(country)}/verse", params=params)

    def usage(
        self, *, country: str = "us", detailed: bool = False, **options: Any
    ) -> dict[str, Any]:
        """Retrieve usage; detailed breakdown is available at the global US-base route."""
        prefix = _country(country)
        if not isinstance(detailed, bool):
            raise TypeError("detailed must be a boolean")
        if prefix and detailed:
            raise ValueError("/ca/usage/detailed is not documented; use usage(detailed=True)")
        params = _options(options, _USAGE)
        path = f"{prefix}/usage" + ("/detailed" if detailed else "")
        return self._request("GET", path, params=params)

    def report(
        self,
        comment: str | None = None,
        *,
        path: str | None = None,
        ll_uuid: str | None = None,
        details: Mapping[str, Any] | str | None = None,
    ) -> dict[str, Any]:
        """Submit a data issue to Regrid. This method creates an external report."""
        params: dict[str, Any] = {}
        if comment is not None:
            params["comment"] = _text(comment)
        if path is not None:
            params["path"] = _text(path)
        if ll_uuid is not None:
            params["ll_uuid"] = _text(ll_uuid)
        if details is not None:
            params["details"] = (
                _json(_plain_json(details, kind="JSON"))
                if isinstance(details, Mapping)
                else _text(details)
            )
        return self._request("POST", "/report", params=params)
