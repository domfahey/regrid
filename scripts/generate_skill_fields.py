"""Generate the skill's compact field catalogs from src/regrid/data/*_fields.json.

Usage: python scripts/generate_skill_fields.py [--check]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path("src/regrid/data/parcel_fields.json")
TARGET = Path("plugins/regrid-research/skills/property-research/references/fields.json")
BASE_KEYS = ("name", "datatype", "tier", "category", "description")
OPTIONAL_KEYS = ("queryable", "standardized", "preferred_alternatives", "units", "aliases")
KEYS = (*BASE_KEYS, *OPTIONAL_KEYS)
CATALOGS: tuple[tuple[Path, Path], ...] = (
    (SOURCE, TARGET),
    (
        Path("src/regrid/data/zoning_fields.json"),
        Path("plugins/regrid-research/skills/property-research/references/zoning_fields.json"),
    ),
    (
        Path("src/regrid/data/building_fields.json"),
        Path("plugins/regrid-research/skills/property-research/references/building_fields.json"),
    ),
    (
        Path("src/regrid/data/address_fields.json"),
        Path("plugins/regrid-research/skills/property-research/references/address_fields.json"),
    ),
    (
        Path("src/regrid/data/enhanced_ownership_fields.json"),
        Path(
            "plugins/regrid-research/skills/property-research/references/"
            "enhanced_ownership_fields.json"
        ),
    ),
)


def _compact_entry(entry: dict[str, Any]) -> dict[str, Any]:
    compact: dict[str, Any] = {}
    for key in BASE_KEYS:
        if key in entry:
            compact[key] = entry[key]
    for key in OPTIONAL_KEYS:
        value = entry.get(key)
        if value is not None and value != []:
            compact[key] = value
    return compact


def render(root: Path, source: Path = SOURCE) -> str:
    document = json.loads((root / source).read_text(encoding="utf-8"))
    fields = sorted(
        (_compact_entry(entry) for entry in document["fields"]),
        key=lambda e: str(e["name"]),
    )
    if "schema" in document:
        compact: dict[str, Any] = {
            "schema": document["schema"],
            "observed_date": document["observed_date"],
            "country": document["country"],
            "fields": fields,
        }
    else:
        compact = {
            "version": document["version"],
            "country": document["country"],
            "fields": fields,
        }
    return json.dumps(compact, indent=1, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None, *, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="fail if any skill field catalog is stale"
    )
    args = parser.parse_args(argv)
    rendered = [(target_rel, render(root, source)) for source, target_rel in CATALOGS]
    stale: list[str] = []
    for target_rel, text in rendered:
        target = root / target_rel
        data = text.encode("utf-8")
        if target.is_file():
            with target.open("rb") as stream:
                if stream.read(len(data) + 1) == data:
                    continue
        if args.check:
            stale.append(target_rel.name)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=target.parent) as directory:
                staged = Path(directory) / target.name
                staged.write_bytes(data)
                staged.replace(target)
    if stale:
        verb = "is" if len(stale) == 1 else "are"
        joined = ", ".join(stale)
        print(f"{joined} {verb} stale; run python scripts/generate_skill_fields.py")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
