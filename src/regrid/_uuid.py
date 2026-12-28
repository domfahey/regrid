"""Parcel identifiers shared by lookup and opt-in field validation."""

import re
from uuid import UUID


def parcel_uuid(value: str) -> UUID:
    # UUID delegates to int(..., 16), which also accepts signs and Unicode digits.
    digits = value.removeprefix("urn:uuid:").strip("{}").replace("-", "")
    if not re.fullmatch(r"[0-9a-fA-F]{32}", digits):
        raise ValueError("Expected 32 hexadecimal UUID digits")
    return UUID(value)
