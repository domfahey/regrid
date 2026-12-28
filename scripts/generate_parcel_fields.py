"""Generate statically discoverable ParcelFields attributes from the versioned catalog."""

from __future__ import annotations

import argparse
from pathlib import Path

HEADER = r'''"""Generated parcel field model; regenerate with scripts/generate_parcel_fields.py.

Catalog version: {version}. Values stay in their original JSON representation.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Annotated, Any
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict


def _date_string(value: str) -> str:
    if len(value) != 10 or value[4] != "-" or value[7] != "-":
        raise ValueError("Expected an ISO calendar date")
    date.fromisoformat(value)
    return value


_TIMESTAMP = re.compile(
    r"(\d\d\d\d-\d\d-\d\d)[Tt ](\d\d:\d\d:\d\d)(?:\.(\d+))?(?:([Zz])| ?([+-]\d\d)(?::?([0-5]\d))?)",
    re.ASCII,
)


def _timestamp_string(value: str) -> str:
    match = _TIMESTAMP.fullmatch(value)
    if match is None:
        raise ValueError("Expected an ISO timestamp with time zone")
    day, time, fraction, zulu, hours, minutes = match.groups()
    base = day + "T" + time
    if fraction:
        base += "." + fraction[:6].ljust(6, "0")
    offset = "+00:00" if zulu else hours + ":" + (minutes or "00")
    datetime.fromisoformat(base + offset)
    return value


def _uuid_string(value: str) -> str:
    # UUID delegates to int(..., 16), which also accepts signs and Unicode digits.
    digits = value.removeprefix("urn:uuid:").strip("{{}}").replace("-", "")
    if not re.fullmatch(r"[0-9a-fA-F]{{32}}", digits):
        raise ValueError("Expected 32 hexadecimal UUID digits")
    UUID(value)
    return value


DateString = Annotated[str, AfterValidator(_date_string)]
TimestampString = Annotated[str, AfterValidator(_timestamp_string)]
UUIDString = Annotated[str, AfterValidator(_uuid_string)]


class ParcelFields(BaseModel):
    """Opt-in US fields with strict known types and lossless unknown attributes."""

    model_config = ConfigDict(
        extra="allow", strict=True, hide_input_in_errors=True, allow_inf_nan=False
    )

    def to_dict(self) -> dict[str, Any]:
        """Preserve aliases, unknown fields, and missing versus explicit null values."""
        return self.model_dump(mode="json", by_alias=True, exclude_unset=True)

'''

TYPES = {
    "text": "str",
    "serial primary key": "int",
    "integer": "int",
    "bigint": "int",
    "boolean": "bool",
    "double precision": "int | float",
    "numeric": "int | float",
    "date": "DateString",
    "timestamp with time zone": "TimestampString",
    "uuid": "UUIDString",
}


def render() -> str:
    from regrid.catalog import CATALOG_VERSION, PARCEL_FIELDS

    return HEADER.format(version=CATALOG_VERSION) + "".join(
        f"    {name}: {TYPES[field.datatype]} | None = None\n"
        for name, field in PARCEL_FIELDS.items()
    )


def main(argv: list[str] | None = None, *, root: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail if generated fields are stale")
    args = parser.parse_args(argv)
    base = Path(__file__).resolve().parents[1] if root is None else root
    target = base / "src/regrid/parcel_fields.py"
    generated = render()
    if args.check:
        if not target.exists() or target.read_bytes() != generated.encode("utf-8"):
            print("ParcelFields is stale; run scripts/generate_parcel_fields.py")
            return 1
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(generated, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
