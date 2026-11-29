"""Regrid Parcel and Tileserver API client."""

from .client import (
    AuthenticationError,
    RegridClient,
    RegridDecodeError,
    RegridError,
    RegridHTTPError,
)
from .endpoints import QueryPagingError
from .paging import PagingError, paged_search, paged_search_typed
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
]
__version__ = "0.5.1"
