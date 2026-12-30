"""Unofficial Python client for the Regrid Parcel and Tileserver APIs."""

from .client import (
    AuthenticationError,
    RegridClient,
    RegridDecodeError,
    RegridError,
    RegridHTTPError,
)
from .endpoints import QueryPagingError
from .paging import PagingError, paged_search, paged_search_typed, partial_paged_result
from .typed import TypedRegridClient

__all__ = [
    "RegridClient",
    "TypedRegridClient",
    "RegridError",
    "RegridHTTPError",
    "AuthenticationError",
    "RegridDecodeError",
    "QueryPagingError",
    "PagingError",
    "paged_search",
    "paged_search_typed",
    "partial_paged_result",
]
__version__ = "0.10.1"
