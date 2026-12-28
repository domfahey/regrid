"""Build credential-free Claude packages from one canonical set of skills."""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Protocol, cast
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


class _SkillFilesModule(Protocol):
    SKILL_HELPERS: tuple[str, ...]

    def is_excluded_part(self, part: str) -> bool: ...

    def check_no_symlinks_under(
        self,
        root: Path,
        relative: str | Path,
        *,
        message_prefix: str = ...,
    ) -> Path: ...

    def iter_skill_reference_files(
        self,
        skill_root: Path,
        *,
        error_message: str = ...,
    ) -> list[Path]: ...


def _load_skill_files() -> _SkillFilesModule:
    path = (REPO_ROOT / "plugins" / "regrid-research" / "evals" / "_skill_files.py").resolve()
    existing = sys.modules.get("_regrid_evals_skill_files")
    existing_file = getattr(existing, "__file__", None)
    if existing is not None and existing_file and Path(existing_file).resolve() == path:
        return cast(_SkillFilesModule, existing)
    spec = importlib.util.spec_from_file_location("_regrid_evals_skill_files", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load skill files helper from {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["_regrid_evals_skill_files"] = module
    spec.loader.exec_module(module)
    return cast(_SkillFilesModule, module)


_SKILL_FILES = _load_skill_files()


def read_public_file(root: Path, relative: str) -> bytes:
    """Read an allowlisted file only after rejecting symlinks in every component."""
    path = _SKILL_FILES.check_no_symlinks_under(
        root, relative, message_prefix="Symlink not allowed in package"
    )
    data = path.read_bytes()
    if TOKEN_PATTERN.search(data) or PRIVATE_KEY_PATTERN.search(data):
        raise ValueError(f"Possible credential in package file: {relative}")
    return data


def skill_files(root: Path, name: str) -> dict[str, bytes]:
    prefix = f"skills/{name}"
    result = {f"{prefix}/SKILL.md": read_public_file(root, f"{prefix}/SKILL.md")}
    for path in _SKILL_FILES.iter_skill_reference_files(
        root / prefix, error_message="Symlink not allowed in package"
    ):
        relative = path.relative_to(root).as_posix()
        result[relative] = read_public_file(root, relative)
    if name == "property-research":
        for helper in _SKILL_FILES.SKILL_HELPERS:
            relative = f"{prefix}/scripts/{helper}"
            result[relative] = read_public_file(root, relative)
    return result


def command_files(root: Path) -> dict[str, bytes]:
    directory = _SKILL_FILES.check_no_symlinks_under(
        root, "commands", message_prefix="Symlink not allowed in package"
    )
    if not directory.exists():
        return {}
    result: dict[str, bytes] = {}
    for path in sorted(directory.glob("*.md")):
        if path.is_symlink():
            raise ValueError(f"Symlink not allowed in package: commands/{path.name}")
        if not path.is_file() or _SKILL_FILES.is_excluded_part(path.name):
            continue
        result[f"commands/{path.name}"] = read_public_file(root, f"commands/{path.name}")
    return result


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode()


def write_archive(path: Path, files: dict[str, bytes]) -> None:
    """Use stable ordering, timestamps, and permissions for reproducible output."""
    with TemporaryDirectory(dir=path.parent) as directory:
        staged = Path(directory) / path.name
        with ZipFile(staged, "w", ZIP_DEFLATED) as archive:
            for name, data in sorted(files.items()):
                info = ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
                info.compress_type = ZIP_DEFLATED
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(info, data)
        with ZipFile(staged) as archive:
            if archive.testzip() is not None or set(archive.namelist()) != set(files):
                raise ValueError("Archive integrity check failed")
        staged.replace(path)


def _reject_constant(value: str) -> None:
    raise ValueError("Nonstandard JSON number in plugin metadata")


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate key in plugin metadata")
    return result


def build(source: Path, output: Path) -> list[Path]:
    if source.is_symlink():
        raise ValueError("Plugin source cannot be a symlink")
    common = {name: read_public_file(source, name) for name in BASE_FILES}
    manifest = json.loads(
        common[".claude-plugin/plugin.json"].decode("utf-8"),
        object_pairs_hook=_unique_object,
        parse_constant=_reject_constant,
    )
    version = manifest["version"]
    if not isinstance(version, str) or not re.fullmatch(
        r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", version
    ):
        raise ValueError("Plugin version must be three numeric components")
    license_bytes = read_public_file(source, LICENSE_FILE)
    skills_only = dict(common)
    for name in SKILLS:
        skills_only.update(skill_files(source, name))
    common = {**skills_only, **command_files(source), LICENSE_FILE: license_bytes}
    local_config = json.loads(
        common[".mcp.json"].decode("utf-8"),
        object_pairs_hook=_unique_object,
        parse_constant=_reject_constant,
    )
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
