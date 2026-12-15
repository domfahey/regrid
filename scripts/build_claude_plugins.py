"""Build credential-free Claude packages from one canonical set of skills."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCE = REPO_ROOT / "plugins" / "regrid-research"
MCP_URL = "https://support.regrid.com/mcp"
SKILLS = ("property-research", "setup")
BASE_FILES = (
    ".claude-plugin/plugin.json",
    ".claude-plugin/icon.png",
    ".mcp.json",
    "README.md",
    "PRIVACY.md",
)
LICENSE_FILE = "LICENSE"  # read from the plugin source directory
TOKEN_PATTERN = re.compile(rb"(?<![A-Za-z0-9_])rg_[A-Za-z0-9_-]{8,}")
PRIVATE_KEY_PATTERN = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----")


def read_public_file(root: Path, relative: str) -> bytes:
    """Read an allowlisted file only after rejecting symlinks in every component."""
    path = root
    for component in Path(relative).parts:
        path = path / component
        if path.is_symlink():
            raise ValueError(f"Symlink not allowed in package: {relative}")
    data = path.read_bytes()
    if TOKEN_PATTERN.search(data) or PRIVATE_KEY_PATTERN.search(data):
        raise ValueError(f"Possible credential in package file: {relative}")
    return data


def skill_files(root: Path, name: str) -> dict[str, bytes]:
    prefix = f"skills/{name}"
    result = {f"{prefix}/SKILL.md": read_public_file(root, f"{prefix}/SKILL.md")}
    references = root / prefix / "references"
    if references.is_symlink():
        raise ValueError(f"Symlink not allowed in package: {prefix}/references")
    if references.exists():
        for path in sorted(references.rglob("*")):
            relative = path.relative_to(root).as_posix()
            if path.is_symlink():
                raise ValueError(f"Symlink not allowed in package: {relative}")
            if path.is_file() and path.suffix in {".md", ".json"}:
                parts = path.relative_to(references).parts
                if any(
                    part.startswith(".") or part.lower().startswith(("credentials", "secrets"))
                    for part in parts
                ):
                    continue
                result[relative] = read_public_file(root, relative)
    if name == "property-research":
        for helper in ("workflow.py", "map.py", "fields.py", "freshness.py"):
            relative = f"{prefix}/scripts/{helper}"
            result[relative] = read_public_file(root, relative)
    return result


def command_files(root: Path) -> dict[str, bytes]:
    directory = root / "commands"
    if directory.is_symlink():
        raise ValueError("Symlink not allowed in package: commands")
    if not directory.exists():
        return {}
    result: dict[str, bytes] = {}
    for path in sorted(directory.glob("*.md")):
        if path.is_symlink():
            raise ValueError(f"Symlink not allowed in package: commands/{path.name}")
        if not path.is_file():
            continue
        if path.name.startswith(".") or path.name.lower().startswith(("credentials", "secrets")):
            continue
        result[f"commands/{path.name}"] = read_public_file(root, f"commands/{path.name}")
    return result


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode()


def write_archive(path: Path, files: dict[str, bytes]) -> None:
    """Use stable ordering, timestamps, and permissions for reproducible output."""
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        for name, data in sorted(files.items()):
            info = ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
    with ZipFile(path) as archive:
        if archive.testzip() is not None or set(archive.namelist()) != set(files):
            raise ValueError("Archive integrity check failed")


def build(source: Path, output: Path) -> list[Path]:
    if source.is_symlink():
        raise ValueError("Plugin source cannot be a symlink")
    common = {name: read_public_file(source, name) for name in BASE_FILES}
    manifest = json.loads(common[".claude-plugin/plugin.json"])
    version = manifest["version"]
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("Plugin version must be three numeric components")
    license_bytes = read_public_file(source, LICENSE_FILE)
    skills_only = dict(common)
    for name in SKILLS:
        skills_only.update(skill_files(source, name))
    common = {**skills_only, **command_files(source), LICENSE_FILE: license_bytes}
    local_config = json.loads(common[".mcp.json"])
    expected = {
        "mcpServers": {
            "regrid": {
                "type": "http",
                "url": MCP_URL,
                "headers": {"x-regrid-token": "${REGRID_TOKEN}"},
            }
        }
    }
    if local_config != expected:
        raise ValueError("Local MCP config must use the approved native HTTP token placeholder")
    cowork = dict(common)
    cowork[".mcp.json"] = json_bytes({"mcpServers": {"regrid": {"type": "http", "url": MCP_URL}}})
    standalone = {
        name.removeprefix("skills/"): data
        for name, data in skills_only.items()
        if name.startswith("skills/property-research/")
    }
    standalone["property-research/" + LICENSE_FILE] = license_bytes
    output.mkdir(parents=True, exist_ok=True)
    paths = []
    for label, files in (
        ("regrid-research-cowork", cowork),
        ("regrid-research-claude-code", common),
        ("regrid-property-research-skill", standalone),
    ):
        path = output / f"{label}-{version}.zip"
        write_archive(path, files)
        paths.append(path)
    return paths


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--output", type=Path, default=REPO_ROOT / "dist")
    args = parser.parse_args()
    for path in build(args.source, args.output):
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
