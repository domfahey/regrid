"""Synchronous transport for Regrid; retries and pagination are always explicit."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, Literal

import httpx

from .config import ClientSettings, TileRequest, validate_limit
from .endpoints import EndpointsMixin
from .grids import fetch_grid
from .requests import safe_validate


class RegridError(Exception):
    """Base SDK error. Messages never include request URLs or credentials."""


class RegridHTTPError(RegridError):
    def __init__(self, status_code: int):
        self.status_code = status_code
        super().__init__(f"Regrid returned HTTP {status_code}")


class AuthenticationError(RegridHTTPError):
    """Authentication failed or no token was provided."""


class RegridDecodeError(RegridError):
    """An endpoint returned an invalid JSON response."""


def _finite_float(value: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Non-finite JSON number")
    return result


def _reject_json_constant(value: str) -> None:
    raise ValueError("Nonstandard JSON number")


class RegridClient(EndpointsMixin):
    """Reusable, context-managed client. Dict responses preserve county-specific data."""

    def __init__(
        self,
        token: str | None = None,
        *,
        base_url: str = "https://app.regrid.com/api/v2",
        tiles_base_url: str = "https://tiles.regrid.com",
        timeout: float = 30,
        transport: httpx.BaseTransport | None = None,
        default_limit: int = 5,
        max_limit: int = 1000,
    ):
        settings = safe_validate(
            ClientSettings,
            {
                "token": token,
                "base_url": base_url,
                "tiles_base_url": tiles_base_url,
                "timeout": timeout,
                "default_limit": default_limit,
                "max_limit": max_limit,
            },
        )
        self.max_limit = settings.max_limit
        self.default_limit = settings.default_limit
        self._token = settings.token
        self._base_url = settings.base_url
        self._tiles_base_url = settings.tiles_base_url
        self._timeout = settings.timeout
        self.request_count = 0
        self._http = httpx.Client(
            timeout=settings.timeout,
            transport=transport,
            follow_redirects=False,
            event_hooks={"request": [self._count_request]},
        )

    @property
    def base_url(self) -> str:
        """Configured API base URL."""
        return self._base_url

    @property
    def tiles_base_url(self) -> str:
        """Configured tileserver base URL."""
        return self._tiles_base_url

    @property
    def timeout(self) -> float:
        """Configured request timeout in seconds."""
        return self._timeout

    def _count_request(self, request: httpx.Request) -> None:
        # Fires as httpx is about to send, so requests rejected before sending count 0.
        self.request_count += 1

    def __enter__(self) -> RegridClient:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    def _send(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any],
        json: Any = None,
        public: bool = False,
        auth_in: Literal["header", "query"] = "header",
    ) -> httpx.Response:
        params = {key: value for key, value in params.items() if value is not None}
        if "token" in params:
            raise ValueError("Pass credentials to RegridClient, not endpoint options")
        headers: dict[str, str] | None = None
        if not public:
            if self._token is None:
                raise AuthenticationError(401)
            secret = self._token.get_secret_value()
            if auth_in == "header":
                headers = {"x-regrid-token": secret}
            else:
                params["token"] = secret
        response = None
        try:
            response = self._http.request(method, url, params=params, json=json, headers=headers)
        except (httpx.HTTPError, httpx.InvalidURL, UnicodeError):
            pass
        # Raise outside the except block: __context__ would retain the token-bearing request or input.
        if response is None:
            raise RegridError("Regrid transport request failed")
        if not 200 <= response.status_code < 300:
            error = AuthenticationError if response.status_code in (401, 403) else RegridHTTPError
            raise error(response.status_code)
        return response

    @staticmethod
    def _decode(response: httpx.Response) -> dict[str, Any]:
        from .offline.fields import unique_json_object

        valid = True
        data: Any = None
        try:
            data = response.json(
                parse_float=_finite_float,
                parse_constant=_reject_json_constant,
                object_pairs_hook=unique_json_object,
            )
        except (ValueError, UnicodeError, RecursionError):
            valid = False
        # Raise outside the except block: __context__ would retain the raw response body.
        if not valid:
            raise RegridDecodeError("Regrid returned invalid JSON")
        if not isinstance(data, dict):
            raise RegridDecodeError("Expected a JSON object from Regrid")
        if data.get("status") == "error":
            raise RegridError("Regrid reported an API error")
        return data

    def _request(
        self, method: str, path: str, params: dict[str, Any] | None = None, json: Any = None
    ) -> dict[str, Any]:
        params = dict(params or {})
        if path in {
            prefix + search
            for prefix in ("/parcels/", "/ca/parcels/")
            for search in ("point", "area", "address", "apn", "owner", "query")
        }:
            limit = params.get("limit")
            if limit is None:
                limit = 1 if path.endswith("/address") else self.default_limit
            params["limit"] = validate_limit(limit, self.max_limit)
        response = self._send(
            method,
            self._base_url + path,
            params=params,
            json=json,
            public=path.startswith("/schemas/"),
        )
        return self._decode(response)

    def tilejson(self, *, format: str = "mvt") -> dict[str, Any]:
        """Return TileJSON metadata for vector (mvt) or raster (png) tiles."""
        if format not in ("mvt", "png"):
            raise ValueError("format must be mvt or png")
        params = {"format": "mvt"} if format == "mvt" else {}
        return self._decode(
            self._send(
                "GET", self._tiles_base_url + "/api/v1/parcels", params=params, auth_in="query"
            )
        )

    def tile(self, z: int, x: int, y: int, *, format: str = "mvt", retina: bool = False) -> bytes:
        """Fetch a tile without decoding it. Empty successful responses return b''."""
        tile = safe_validate(
            TileRequest, {"z": z, "x": x, "y": y, "format": format, "retina": retina}
        )
        suffix = "@2x" if tile.retina else ""
        url = f"{self._tiles_base_url}/api/v1/parcels/{tile.z}/{tile.x}/{tile.y}{suffix}.{tile.format}"
        return self._send("GET", url, params={}, auth_in="query").content

    def grid(
        self, z: int, x: int, y: int, *, metadata: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        """Fetch UTFGrid JSON using the endpoint advertised in raster TileJSON."""
        return fetch_grid(self, z, x, y, metadata=metadata)
