"""Verify built sdist and wheel contents and optionally smoke-test an isolated wheel install."""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import stat
import subprocess
import sys
import tarfile
import tomllib
import zipfile
import zlib
from collections.abc import Sequence
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]

ADDON_SCHEMAS: frozenset[str] = frozenset({"zoning", "building", "address", "enhanced_ownership"})
STANDARD_SDIST_FILES: frozenset[str] = frozenset({".gitignore", "PKG-INFO"})
FORBIDDEN_TOP_LEVEL_DIRS: frozenset[str] = frozenset({"tests", "plans", "plugins", "dist", ".git"})
FORBIDDEN_ANYWHERE_PARTS: frozenset[str] = frozenset({".env", ".git", "__pycache__"})
TOKEN_PATTERN = re.compile(rb"(?<![A-Za-z0-9_])rg_[A-Za-z0-9_-]{8,}")
PRIVATE_KEY_PATTERN = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----")
SMOKE_INSTALL_TIMEOUT_SECONDS = 120

REQUIRED_SDIST_FILES: tuple[str, ...] = (
    "src/regrid/py.typed",
    "src/regrid/schema_check.py",
    "src/regrid/data/parcel_fields.json",
    "src/regrid/data/zoning_fields.json",
    "src/regrid/data/building_fields.json",
    "src/regrid/data/address_fields.json",
    "src/regrid/data/enhanced_ownership_fields.json",
    "pyproject.toml",
    "README.md",
    "LICENSE",
    "changelog.md",
)

REQUIRED_WHEEL_FILES: tuple[str, ...] = (
    "regrid/__init__.py",
    "regrid/py.typed",
    "regrid/schema_check.py",
    "regrid/offline/map.py",
    "regrid/offline/fields.py",
    "regrid/offline/freshness.py",
    "regrid/data/parcel_fields.json",
    "regrid/data/zoning_fields.json",
    "regrid/data/building_fields.json",
    "regrid/data/address_fields.json",
    "regrid/data/enhanced_ownership_fields.json",
)


REQUIRED_DIST_INFO_FILES: tuple[str, ...] = ("METADATA", "WHEEL", "RECORD")

_WHEEL_FILENAME_RE = re.compile(
    r"^(?P<dist>[A-Za-z0-9](?:[A-Za-z0-9._]*[A-Za-z0-9])?)"
    r"-(?P<version>[A-Za-z0-9_.+!]+)"
    r"(?:-[0-9][A-Za-z0-9_]*)?-[^-]+-[^-]+-[^-]+\.whl$"
)


def _normalize_dist_name(name: str) -> str:
    return re.sub(r"[-_.]+", "_", name).lower()


def _validate_relative_path(raw: str, *, label: str) -> str:
    if not raw or "\\" in raw:
        raise ValueError(f"Invalid {label} path: {raw!r}")
    parts = raw.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError(f"Invalid {label} path: {raw!r}")
    return raw


def _load_pyproject_metadata(project_root: Path) -> tuple[str, str, tuple[str, ...]]:
    pyproject_path = project_root / "pyproject.toml"
    with pyproject_path.open("rb") as handle:
        data: Any = tomllib.load(handle)
    if not isinstance(data, dict):
        raise ValueError("Invalid pyproject.toml root table")

    project = data.get("project")
    if not isinstance(project, dict):
        raise ValueError("pyproject.toml is missing [project] metadata")
    raw_name = project.get("name")
    raw_version = project.get("version")
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise ValueError("pyproject.toml is missing project.name")
    if not isinstance(raw_version, str) or not raw_version.strip():
        raise ValueError("pyproject.toml is missing project.version")

    tool = data.get("tool")
    hatch = tool.get("hatch") if isinstance(tool, dict) else None
    build = hatch.get("build") if isinstance(hatch, dict) else None
    targets = build.get("targets") if isinstance(build, dict) else None
    sdist = targets.get("sdist") if isinstance(targets, dict) else None
    raw_only_include = sdist.get("only-include") if isinstance(sdist, dict) else None
    if (
        not isinstance(raw_only_include, list)
        or not raw_only_include
        or not all(isinstance(entry, str) for entry in raw_only_include)
    ):
        raise ValueError("pyproject.toml is missing [tool.hatch.build.targets.sdist].only-include")

    normalized_entries: list[str] = []
    for entry in raw_only_include:
        cleaned = entry.removesuffix("/")
        _validate_relative_path(cleaned, label="sdist only-include")
        normalized_entries.append(cleaned)

    return (
        _normalize_dist_name(raw_name.strip()),
        raw_version.strip(),
        tuple(normalized_entries),
    )


def _is_forbidden_path(relative: str) -> bool:
    parts = relative.split("/")
    if parts[0].lower() in FORBIDDEN_TOP_LEVEL_DIRS:
        return True
    for part in parts:
        low = part.lower()
        if low in FORBIDDEN_ANYWHERE_PARTS:
            return True
        if low.startswith(".env.") and low != ".env.sample":
            return True
        if low in {".ds_store", ".appledouble"} or low.startswith("._"):
            return True
        if low.endswith((".pyc", ".pyo", ".pem", ".key", ".swp", ".swo")):
            return True
        if low.startswith(("credentials", "secrets")) and low.endswith(".json"):
            return True
        if low.startswith(".") and relative != ".gitignore":
            return True
    return False


def _check_member_bytes(data: bytes, *, archive_kind: str, member_name: str) -> None:
    if TOKEN_PATTERN.search(data) or PRIVATE_KEY_PATTERN.search(data):
        raise ValueError(f"Possible credential in {archive_kind} member: {member_name}")


def _is_allowed_sdist_path(
    relative: str, only_include: tuple[str, ...], project_root: Path
) -> bool:
    if relative in STANDARD_SDIST_FILES:
        return True
    for entry in only_include:
        if relative == entry:
            return True
        if (project_root / entry).is_dir() and relative.startswith(f"{entry}/"):
            return True
    return False


def _is_allowed_sdist_dir(relative: str, only_include: tuple[str, ...], project_root: Path) -> bool:
    if _is_allowed_sdist_path(relative, only_include, project_root):
        return True
    return any(entry.startswith(f"{relative}/") for entry in only_include)


def _verify_gzip_stream(sdist_path: Path) -> None:
    with gzip.open(sdist_path, "rb") as stream:
        while stream.read(65536):
            pass


def verify_sdist(sdist_path: Path, project_root: Path) -> list[str]:
    """Verify sdist archive root, allowlist compliance, forbidden paths, and required files."""
    dist_name, version, only_include = _load_pyproject_metadata(project_root)
    expected_root = f"{dist_name}-{version}"
    expected_prefix = f"{expected_root}/"

    members: list[str] = []
    seen: set[str] = set()
    try:
        _verify_gzip_stream(sdist_path)
        with tarfile.open(sdist_path, "r:gz") as archive:
            for member in archive.getmembers():
                if member.issym() or member.islnk():
                    raise ValueError(f"Link entry not allowed in sdist: {member.name}")
                raw_name = member.name
                if member.isdir() and raw_name in {expected_root, expected_prefix}:
                    continue
                if not raw_name.startswith(expected_prefix):
                    raise ValueError(
                        f"sdist member outside expected root '{expected_prefix}': {raw_name}"
                    )
                stripped = raw_name[len(expected_prefix) :]
                if member.isdir():
                    rel_dir = stripped.removesuffix("/")
                    if not rel_dir:
                        continue
                    _validate_relative_path(rel_dir, label="sdist directory")
                    if _is_forbidden_path(rel_dir):
                        raise ValueError(f"Forbidden path in sdist: {rel_dir}")
                    if not _is_allowed_sdist_dir(rel_dir, only_include, project_root):
                        raise ValueError(
                            f"Unexpected directory in sdist outside only-include allowlist: {rel_dir}"
                        )
                    continue
                if not member.isfile():
                    raise ValueError(f"Non-file entry not allowed in sdist: {raw_name}")

                _validate_relative_path(stripped, label="sdist member")
                if _is_forbidden_path(stripped):
                    raise ValueError(f"Forbidden path in sdist: {stripped}")
                if not _is_allowed_sdist_path(stripped, only_include, project_root):
                    raise ValueError(
                        f"Unexpected file in sdist outside only-include allowlist: {stripped}"
                    )
                if stripped in seen:
                    raise ValueError(f"Duplicate member in sdist: {stripped}")
                extracted = archive.extractfile(member)
                if extracted is None:
                    raise ValueError(f"Unable to read sdist member: {stripped}")
                with extracted:
                    _check_member_bytes(
                        extracted.read(), archive_kind="sdist", member_name=stripped
                    )
                seen.add(stripped)
                members.append(stripped)
    except (tarfile.TarError, gzip.BadGzipFile, EOFError, zlib.error) as exc:
        raise ValueError(f"Invalid sdist archive {sdist_path.name}: {exc}") from exc

    missing = [required for required in REQUIRED_SDIST_FILES if required not in seen]
    if missing:
        raise ValueError(f"Missing required sdist file(s): {', '.join(missing)}")

    return sorted(members)


def _expected_wheel_dist_info(
    wheel_path: Path,
    *,
    dist_name: str | None = None,
    version: str | None = None,
) -> str:
    if (dist_name is None) != (version is None):
        raise ValueError("Pass both dist_name and version, or neither")
    if dist_name is not None and version is not None:
        if not dist_name.strip() or not version.strip():
            raise ValueError("dist_name and version must be non-empty")
        return f"{_normalize_dist_name(dist_name.strip())}-{version.strip()}.dist-info"
    match = _WHEEL_FILENAME_RE.match(wheel_path.name)
    if match is None:
        raise ValueError(f"Invalid wheel filename: {wheel_path.name}")
    return f"{_normalize_dist_name(match.group('dist'))}-{match.group('version')}.dist-info"


def verify_wheel(
    wheel_path: Path,
    *,
    dist_name: str | None = None,
    version: str | None = None,
) -> list[str]:
    """Verify wheel zip integrity, required package files, and absence of leaked paths."""
    members: list[str] = []
    seen: set[str] = set()
    try:
        with zipfile.ZipFile(wheel_path) as archive:
            bad_member = archive.testzip()
            if bad_member is not None:
                raise ValueError(f"Corrupt wheel member in {wheel_path.name}: {bad_member}")
            expected_dist_info = _expected_wheel_dist_info(
                wheel_path, dist_name=dist_name, version=version
            )
            allowed_roots = {"regrid", expected_dist_info}
            for info in archive.infolist():
                name = info.filename
                unix_mode = info.external_attr >> 16
                file_type = stat.S_IFMT(unix_mode)
                if file_type == stat.S_IFLNK:
                    raise ValueError(f"Symlink entry not allowed in wheel: {name}")
                if info.is_dir():
                    if file_type not in (0, stat.S_IFDIR):
                        raise ValueError(
                            f"Non-directory Unix mode not allowed for wheel directory: {name}"
                        )
                    rel_dir = name.removesuffix("/")
                    _validate_relative_path(rel_dir, label="wheel directory")
                    if _is_forbidden_path(rel_dir):
                        raise ValueError(f"Forbidden path in wheel: {rel_dir}")
                    top_dir = rel_dir.split("/", 1)[0]
                    if top_dir not in allowed_roots:
                        raise ValueError(f"Unexpected path in wheel: {rel_dir}")
                    continue

                if file_type not in (0, stat.S_IFREG):
                    raise ValueError(f"Non-regular entry not allowed in wheel: {name}")
                _validate_relative_path(name, label="wheel member")
                if _is_forbidden_path(name):
                    raise ValueError(f"Forbidden path in wheel: {name}")
                parts = name.split("/")
                if len(parts) < 2 or parts[0] not in allowed_roots:
                    raise ValueError(f"Unexpected path in wheel: {name}")
                if name in seen:
                    raise ValueError(f"Duplicate member in wheel: {name}")
                _check_member_bytes(archive.read(info), archive_kind="wheel", member_name=name)
                seen.add(name)
                members.append(name)
    except (zipfile.BadZipFile, EOFError, zlib.error) as exc:
        raise ValueError(f"Invalid wheel archive {wheel_path.name}: {exc}") from exc

    required_files = (
        *REQUIRED_WHEEL_FILES,
        *(f"{expected_dist_info}/{entry}" for entry in REQUIRED_DIST_INFO_FILES),
    )
    missing = [required for required in required_files if required not in seen]
    if missing:
        raise ValueError(f"Missing required wheel file(s): {', '.join(missing)}")

    return sorted(members)


def smoke_install_wheel(
    wheel_path: Path,
    *,
    uv_executable: str = "uv",
    timeout: float = SMOKE_INSTALL_TIMEOUT_SECONDS,
) -> None:
    """Install the built wheel in an isolated uv environment and run an offline CLI check."""
    resolved_wheel = str(wheel_path.resolve())
    child_env = {k: v for k, v in os.environ.items() if k != "REGRID_TOKEN"}
    timed_out = False
    completed: subprocess.CompletedProcess[str] | None = None
    try:
        completed = subprocess.run(
            [
                uv_executable,
                "run",
                "--isolated",
                "--no-project",
                "--with",
                resolved_wheel,
                "regrid",
                "fields",
                "--schema",
                "all",
                "explain",
                "ll_uuid",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            env=child_env,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        timed_out = True
    # Raise outside the except block so __cause__/__context__ cannot retain partial output.
    if timed_out or completed is None:
        raise ValueError("Isolated wheel smoke install timed out")
    if completed.returncode != 0:
        raise ValueError(f"Isolated wheel smoke install failed (exit code {completed.returncode})")

    invalid_json = False
    payload: Any = None
    try:
        payload = json.loads(completed.stdout)
    except ValueError:
        invalid_json = True
    # Raise outside the except block so __cause__/__context__ cannot retain completed.stdout.
    if invalid_json:
        raise ValueError("Isolated wheel smoke install produced invalid JSON output")

    if not isinstance(payload, dict):
        raise ValueError("Isolated wheel smoke install returned unexpected JSON payload")

    found = payload.get("found")
    unknown = payload.get("unknown")
    if not isinstance(found, list) or not found:
        raise ValueError("Isolated wheel smoke install returned no matching field definitions")
    if unknown not in (None, []):
        raise ValueError("Isolated wheel smoke install reported unknown field(s) for ll_uuid")

    schemas: set[str] = set()
    for entry in found:
        if not isinstance(entry, dict):
            raise ValueError("Isolated wheel smoke install returned a non-object field entry")
        if entry.get("name") != "ll_uuid":
            raise ValueError("Isolated wheel smoke install returned unexpected field name")
        schema_name = entry.get("schema")
        if isinstance(schema_name, str) and schema_name:
            schemas.add(schema_name)

    if "parcel" not in schemas:
        raise ValueError("Isolated wheel smoke install output is missing the 'parcel' schema entry")
    if not (schemas & ADDON_SCHEMAS):
        raise ValueError("Isolated wheel smoke install output is missing addon schema entries")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Verify built sdist and wheel archives and optionally run an isolated wheel "
            "CLI smoke test."
        )
    )
    parser.add_argument(
        "--dist-dir",
        type=Path,
        default=REPO_ROOT / "dist",
        help="Directory containing built sdist and wheel archives (default: dist/)",
    )
    parser.add_argument(
        "--project-root",
        type=Path,
        default=REPO_ROOT,
        help="Repository root containing pyproject.toml (default: repo root)",
    )
    parser.add_argument(
        "--smoke-install",
        action="store_true",
        help="Install the built wheel in an isolated uv environment and run an offline CLI check",
    )
    args = parser.parse_args(argv)

    try:
        dist_name, version, _ = _load_pyproject_metadata(args.project_root)
        sdist_path = args.dist_dir / f"{dist_name}-{version}.tar.gz"
        wheel_path = args.dist_dir / f"{dist_name}-{version}-py3-none-any.whl"
        if not sdist_path.is_file():
            raise FileNotFoundError(f"Expected sdist archive not found: {sdist_path}")
        if not wheel_path.is_file():
            raise FileNotFoundError(f"Expected wheel archive not found: {wheel_path}")
        sdist_members = verify_sdist(sdist_path, args.project_root)
        wheel_members = verify_wheel(wheel_path, dist_name=dist_name, version=version)
        if args.smoke_install:
            smoke_install_wheel(wheel_path)
    except (OSError, ValueError) as exc:
        print(f"verify_dist: {exc}", file=sys.stderr)
        return 1

    print(f"PASS sdist {sdist_path.name} ({len(sdist_members)} files)")
    print(f"PASS wheel {wheel_path.name} ({len(wheel_members)} files)")
    if args.smoke_install:
        print(f"PASS smoke-install {wheel_path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
