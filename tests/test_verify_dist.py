"""Tests for scripts/verify_dist.py sdist, wheel, and isolated wheel smoke checks."""

from __future__ import annotations

import importlib.util
import io
import json
import stat
import subprocess
import tarfile
import zipfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("verify_dist", ROOT / "scripts" / "verify_dist.py")
assert SPEC and SPEC.loader
verify_dist: Any = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verify_dist)

DEFAULT_ONLY_INCLUDE = (
    "src/regrid",
    "pyproject.toml",
    "README.md",
    "LICENSE",
    "changelog.md",
)


def _write_pyproject(
    project_root: Path,
    *,
    name: str = "regrid-sdk",
    version: str = "0.8.0",
    only_include: Sequence[str] = DEFAULT_ONLY_INCLUDE,
    existing_dirs: Sequence[str] = ("src/regrid",),
) -> Path:
    entries = ", ".join(f'"{item}"' for item in only_include)
    content = (
        "[project]\n"
        f'name = "{name}"\n'
        f'version = "{version}"\n'
        "\n"
        "[tool.hatch.build.targets.sdist]\n"
        f"only-include = [{entries}]\n"
    )
    path = project_root / "pyproject.toml"
    path.write_text(content, encoding="utf-8")
    for rel_dir in existing_dirs:
        (project_root / rel_dir).mkdir(parents=True, exist_ok=True)
    return path


def _valid_sdist_members() -> dict[str, bytes]:
    members: dict[str, bytes] = dict.fromkeys(verify_dist.REQUIRED_SDIST_FILES, b"ok\n")
    members["src/regrid/__init__.py"] = b"__version__ = '0.8.0'\n"
    members[".gitignore"] = b".env\n"
    members["PKG-INFO"] = b"Metadata-Version: 2.3\nName: regrid-sdk\nVersion: 0.8.0\n"
    return members


def _valid_wheel_members() -> dict[str, bytes]:
    members: dict[str, bytes] = dict.fromkeys(verify_dist.REQUIRED_WHEEL_FILES, b"ok\n")
    members["regrid_sdk-0.8.0.dist-info/METADATA"] = b"Metadata-Version: 2.3\n"
    members["regrid_sdk-0.8.0.dist-info/WHEEL"] = b"Wheel-Version: 1.0\n"
    members["regrid_sdk-0.8.0.dist-info/RECORD"] = b""
    return members


def _make_sdist(
    path: Path,
    members: dict[str, bytes],
    *,
    root_prefix: str = "regrid_sdk-0.8.0/",
    directories: Sequence[str] = (),
    extra_raw_members: Sequence[tuple[str, bytes]] = (),
    symlink_member: tuple[str, str] | None = None,
    extra_tarinfos: Sequence[tarfile.TarInfo] = (),
) -> Path:
    with tarfile.open(path, "w:gz") as archive:
        for directory in directories:
            dir_info = tarfile.TarInfo(directory)
            dir_info.type = tarfile.DIRTYPE
            archive.addfile(dir_info)
        for rel_name, data in members.items():
            info = tarfile.TarInfo(f"{root_prefix}{rel_name}")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        for raw_name, data in extra_raw_members:
            info = tarfile.TarInfo(raw_name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        if symlink_member is not None:
            link_name, link_target = symlink_member
            link_info = tarfile.TarInfo(link_name)
            link_info.type = tarfile.SYMTYPE
            link_info.linkname = link_target
            archive.addfile(link_info)
        for tarinfo in extra_tarinfos:
            archive.addfile(tarinfo)
    return path


def _make_wheel(path: Path, members: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return path


def _smoke_payload() -> dict[str, Any]:
    return {
        "found": [
            {"schema": "address", "name": "ll_uuid", "datatype": "text"},
            {"schema": "enhanced_ownership", "name": "ll_uuid", "datatype": "text"},
            {"schema": "parcel", "name": "ll_uuid", "datatype": "uuid"},
        ],
        "unknown": [],
    }


def test_verify_sdist_accepts_valid_archive_and_directory_entries(tmp_path: Path) -> None:
    _write_pyproject(tmp_path)
    members = _valid_sdist_members()
    sdist = _make_sdist(
        tmp_path / "regrid_sdk-0.8.0.tar.gz",
        members,
        directories=(
            "regrid_sdk-0.8.0/",
            "regrid_sdk-0.8.0/src/",
            "regrid_sdk-0.8.0/src/regrid/",
        ),
    )
    assert verify_dist.verify_sdist(sdist, tmp_path) == sorted(members)


@pytest.mark.parametrize(
    "leaked_path",
    [
        "scratch.md",
        ".env",
        "src/regrid/.env",
        "tests/test_client.py",
        "plans/roadmap.md",
        "plugins/regrid-research/README.md",
        "dist/regrid_sdk-0.8.0.tar.gz",
        ".git/config",
        "src/regrid/__pycache__/cli.cpython-312.pyc",
    ],
)
def test_verify_sdist_rejects_leaked_or_forbidden_files(tmp_path: Path, leaked_path: str) -> None:
    _write_pyproject(tmp_path)
    members = _valid_sdist_members()
    members[leaked_path] = b"SECRET\n"
    sdist = _make_sdist(tmp_path / "regrid_sdk-0.8.0.tar.gz", members)
    with pytest.raises(ValueError, match="Forbidden|Unexpected"):
        verify_dist.verify_sdist(sdist, tmp_path)


@pytest.mark.parametrize(
    "missing_path",
    [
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
    ],
)
def test_verify_sdist_rejects_missing_required_file(tmp_path: Path, missing_path: str) -> None:
    _write_pyproject(tmp_path)
    members = _valid_sdist_members()
    del members[missing_path]
    sdist = _make_sdist(tmp_path / "regrid_sdk-0.8.0.tar.gz", members)
    with pytest.raises(ValueError, match=missing_path):
        verify_dist.verify_sdist(sdist, tmp_path)


@pytest.mark.parametrize(
    "bad_raw_name",
    [
        "wrong_sdk-0.8.0/README.md",
        "regrid_sdk-0.9.0/README.md",
        "README.md",
    ],
)
def test_verify_sdist_rejects_bad_root_prefix(tmp_path: Path, bad_raw_name: str) -> None:
    _write_pyproject(tmp_path)
    sdist = _make_sdist(
        tmp_path / "regrid_sdk-0.8.0.tar.gz",
        _valid_sdist_members(),
        extra_raw_members=[(bad_raw_name, b"bad\n")],
    )
    with pytest.raises(ValueError, match="outside expected root"):
        verify_dist.verify_sdist(sdist, tmp_path)


def test_verify_sdist_rejects_symlink_and_corrupt_archive(tmp_path: Path) -> None:
    _write_pyproject(tmp_path)
    symlink_sdist = _make_sdist(
        tmp_path / "symlink.tar.gz",
        _valid_sdist_members(),
        symlink_member=("regrid_sdk-0.8.0/src/regrid/link.py", "/etc/passwd"),
    )
    with pytest.raises(ValueError, match="Link entry"):
        verify_dist.verify_sdist(symlink_sdist, tmp_path)

    corrupt = tmp_path / "corrupt.tar.gz"
    corrupt.write_bytes(b"not a gzip archive")
    with pytest.raises(ValueError, match="Invalid sdist archive"):
        verify_dist.verify_sdist(corrupt, tmp_path)


def test_verify_wheel_accepts_valid_archive(tmp_path: Path) -> None:
    members = _valid_wheel_members()
    wheel = _make_wheel(tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl", members)
    assert verify_dist.verify_wheel(wheel) == sorted(members)


@pytest.mark.parametrize(
    "missing_path",
    [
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
    ],
)
def test_verify_wheel_rejects_missing_required_file(tmp_path: Path, missing_path: str) -> None:
    members = _valid_wheel_members()
    del members[missing_path]
    wheel = _make_wheel(tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl", members)
    with pytest.raises(ValueError, match=missing_path):
        verify_dist.verify_wheel(wheel)


@pytest.mark.parametrize(
    "leaked_path",
    [
        "tests/test_client.py",
        "plugins/regrid-research/README.md",
        "plans/plan.md",
        ".env",
        "regrid/.env",
        "stray.txt",
        "regrid/__pycache__/cli.cpython-312.pyc",
    ],
)
def test_verify_wheel_rejects_leaked_files(tmp_path: Path, leaked_path: str) -> None:
    members = _valid_wheel_members()
    members[leaked_path] = b"LEAK\n"
    wheel = _make_wheel(tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl", members)
    with pytest.raises(ValueError, match="Forbidden|Unexpected"):
        verify_dist.verify_wheel(wheel)


def test_verify_wheel_rejects_corrupt_zip_and_crc_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad_zip = tmp_path / "bad.whl"
    bad_zip.write_bytes(b"not a zip file")
    with pytest.raises(ValueError, match="Invalid wheel archive"):
        verify_dist.verify_wheel(bad_zip)

    wheel = _make_wheel(
        tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl",
        _valid_wheel_members(),
    )
    monkeypatch.setattr(zipfile.ZipFile, "testzip", lambda self: "regrid/__init__.py")
    with pytest.raises(ValueError, match="Corrupt wheel member"):
        verify_dist.verify_wheel(wheel)


def test_smoke_install_wheel_succeeds_with_expected_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wheel = tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl"
    recorded: dict[str, Any] = {}

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        recorded["cmd"] = cmd
        recorded["kwargs"] = kwargs
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=0,
            stdout=json.dumps(_smoke_payload()),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    verify_dist.smoke_install_wheel(wheel, uv_executable="custom-uv")
    assert recorded["cmd"] == [
        "custom-uv",
        "run",
        "--isolated",
        "--no-project",
        "--with",
        str(wheel),
        "regrid",
        "fields",
        "--schema",
        "all",
        "explain",
        "ll_uuid",
    ]
    assert recorded["kwargs"] == {"capture_output": True, "text": True, "check": False}


def test_smoke_install_wheel_rejects_nonzero_exit_without_leaking_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wheel = tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl"

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=2,
            stdout="rg_secret_stdout_token",
            stderr="rg_secret_stderr_token",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(ValueError, match="exit code 2") as exc_info:
        verify_dist.smoke_install_wheel(wheel)
    assert "rg_secret_" not in str(exc_info.value)


def test_smoke_install_wheel_rejects_invalid_json_without_leaking_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wheel = tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl"

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=0,
            stdout="not-json rg_secret_token",
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(ValueError, match="invalid JSON") as exc_info:
        verify_dist.smoke_install_wheel(wheel)
    assert "rg_secret_" not in str(exc_info.value)
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        (["unexpected"], "unexpected JSON payload"),
        ({"found": [], "unknown": []}, "no matching field definitions"),
        (
            {
                "found": [{"schema": "parcel", "name": "ll_uuid"}],
                "unknown": ["ll_uuid"],
            },
            "unknown field",
        ),
        (
            {
                "found": [{"schema": "address", "name": "ll_uuid"}],
                "unknown": [],
            },
            "missing the 'parcel' schema",
        ),
        (
            {
                "found": [{"schema": "parcel", "name": "ll_uuid"}],
                "unknown": [],
            },
            "missing addon schema",
        ),
    ],
)
def test_smoke_install_wheel_rejects_incomplete_schema_payload(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    payload: Any,
    match: str,
) -> None:
    wheel = tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl"

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=0,
            stdout=json.dumps(payload),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(ValueError, match=match):
        verify_dist.smoke_install_wheel(wheel)


def test_main_passes_without_and_with_smoke_install(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_pyproject(tmp_path)
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    _make_sdist(dist_dir / "regrid_sdk-0.8.0.tar.gz", _valid_sdist_members())
    wheel = _make_wheel(dist_dir / "regrid_sdk-0.8.0-py3-none-any.whl", _valid_wheel_members())
    # Plugin zip archives built earlier in CI live alongside sdist/wheel in dist/.
    (dist_dir / "regrid-research-cowork-0.3.2.zip").write_bytes(b"zip")

    smoke_calls: list[Path] = []
    monkeypatch.setattr(verify_dist, "smoke_install_wheel", smoke_calls.append)

    rc = verify_dist.main(["--dist-dir", str(dist_dir), "--project-root", str(tmp_path)])
    assert rc == 0
    assert smoke_calls == []
    out = capsys.readouterr().out
    assert "PASS sdist regrid_sdk-0.8.0.tar.gz" in out
    assert "PASS wheel regrid_sdk-0.8.0-py3-none-any.whl" in out
    assert "PASS smoke-install" not in out

    rc_smoke = verify_dist.main(
        ["--dist-dir", str(dist_dir), "--project-root", str(tmp_path), "--smoke-install"]
    )
    assert rc_smoke == 0
    assert smoke_calls == [wheel]
    out_smoke = capsys.readouterr().out
    assert "PASS smoke-install regrid_sdk-0.8.0-py3-none-any.whl" in out_smoke


@pytest.mark.parametrize("omit", ["sdist", "wheel"])
def test_main_returns_1_when_expected_archive_is_missing(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    omit: str,
) -> None:
    _write_pyproject(tmp_path)
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    if omit != "sdist":
        _make_sdist(dist_dir / "regrid_sdk-0.8.0.tar.gz", _valid_sdist_members())
    if omit != "wheel":
        _make_wheel(dist_dir / "regrid_sdk-0.8.0-py3-none-any.whl", _valid_wheel_members())

    rc = verify_dist.main(["--dist-dir", str(dist_dir), "--project-root", str(tmp_path)])
    assert rc == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("verify_dist: ")
    assert omit in captured.err


def test_main_returns_1_on_archive_verification_error(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_pyproject(tmp_path)
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    bad_sdist = _valid_sdist_members()
    bad_sdist[".env"] = b"REGRID_TOKEN=rg_secret\n"
    _make_sdist(dist_dir / "regrid_sdk-0.8.0.tar.gz", bad_sdist)
    _make_wheel(dist_dir / "regrid_sdk-0.8.0-py3-none-any.whl", _valid_wheel_members())

    rc = verify_dist.main(["--dist-dir", str(dist_dir), "--project-root", str(tmp_path)])
    assert rc == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("verify_dist: ")
    assert ".env" in captured.err


@pytest.mark.parametrize(
    "bad_path",
    [
        "",
        "./",
        "./README.md",
        "a/./b",
        "a/.",
        "README.md/",
        "a//b",
        "/README.md",
        "../README.md",
        "a\\b",
    ],
)
def test_validate_relative_path_rejects_dot_empty_and_trailing_slash(bad_path: str) -> None:
    with pytest.raises(ValueError, match="Invalid test path"):
        verify_dist._validate_relative_path(bad_path, label="test")


@pytest.mark.parametrize(
    "bad_member",
    [
        "./README.md",
        "src/./regrid/extra.py",
        "src/regrid/extra.py/",
        "src/regrid/.",
    ],
)
def test_verify_sdist_rejects_unnormalized_member_paths(tmp_path: Path, bad_member: str) -> None:
    _write_pyproject(tmp_path)
    members = _valid_sdist_members()
    members[bad_member] = b"dup\n"
    sdist = _make_sdist(tmp_path / "regrid_sdk-0.8.0.tar.gz", members)
    with pytest.raises(ValueError, match="Invalid sdist member path"):
        verify_dist.verify_sdist(sdist, tmp_path)


def test_verify_sdist_rejects_fifo_and_missing_entry_dir_prefix(tmp_path: Path) -> None:
    _write_pyproject(tmp_path, only_include=(*DEFAULT_ONLY_INCLUDE, "missing_entry"))

    fifo = tarfile.TarInfo("regrid_sdk-0.8.0/src/regrid/pipe")
    fifo.type = tarfile.FIFOTYPE
    fifo_sdist = _make_sdist(
        tmp_path / "fifo.tar.gz",
        _valid_sdist_members(),
        extra_tarinfos=(fifo,),
    )
    with pytest.raises(ValueError, match="Non-file entry"):
        verify_dist.verify_sdist(fifo_sdist, tmp_path)

    # A missing file entry in only-include (neither file nor dir on disk) must NOT act as a dir prefix.
    for prefix_abuse in ("missing_entry/evil.py", "README.md/evil.py"):
        members = _valid_sdist_members()
        members[prefix_abuse] = b"evil\n"
        bad_sdist = _make_sdist(tmp_path / "prefix_abuse.tar.gz", members)
        with pytest.raises(ValueError, match="Unexpected file in sdist"):
            verify_dist.verify_sdist(bad_sdist, tmp_path)


@pytest.mark.parametrize(
    "bad_member",
    [
        "./regrid/__init__.py",
        "regrid/./extra.py",
        "regrid/.",
        "regrid/./",
        "regrid//",
    ],
)
def test_verify_wheel_rejects_unnormalized_member_paths(tmp_path: Path, bad_member: str) -> None:
    members = _valid_wheel_members()
    members[bad_member] = b"" if bad_member.endswith("/") else b"dup\n"
    wheel = _make_wheel(tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl", members)
    with pytest.raises(ValueError, match="Invalid wheel"):
        verify_dist.verify_wheel(wheel)


def test_verify_wheel_rejects_symlink_entry(tmp_path: Path) -> None:
    wheel_path = tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in _valid_wheel_members().items():
            archive.writestr(name, data)
        sym = zipfile.ZipInfo("regrid/link.py")
        sym.create_system = 3
        sym.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(sym, "/etc/passwd")
    with pytest.raises(ValueError, match="Symlink entry"):
        verify_dist.verify_wheel(wheel_path)


@pytest.mark.parametrize(
    "bad_dist_info",
    [
        ".dist-info",
        "other_pkg-0.8.0.dist-info",
        "regrid_sdk-0.9.0.dist-info",
    ],
)
def test_verify_wheel_rejects_bare_or_mismatched_dist_info(
    tmp_path: Path, bad_dist_info: str
) -> None:
    members: dict[str, bytes] = dict.fromkeys(verify_dist.REQUIRED_WHEEL_FILES, b"ok\n")
    members[f"{bad_dist_info}/METADATA"] = b"Metadata-Version: 2.3\n"
    members[f"{bad_dist_info}/WHEEL"] = b"Wheel-Version: 1.0\n"
    members[f"{bad_dist_info}/RECORD"] = b""
    wheel = _make_wheel(tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl", members)
    with pytest.raises(ValueError, match="Unexpected path in wheel"):
        verify_dist.verify_wheel(wheel)


@pytest.mark.parametrize("missing_meta", ["METADATA", "WHEEL", "RECORD"])
def test_verify_wheel_requires_dist_info_metadata_files(tmp_path: Path, missing_meta: str) -> None:
    members = _valid_wheel_members()
    del members[f"regrid_sdk-0.8.0.dist-info/{missing_meta}"]
    wheel = _make_wheel(tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl", members)
    with pytest.raises(ValueError, match=f"regrid_sdk-0\\.8\\.0\\.dist-info/{missing_meta}"):
        verify_dist.verify_wheel(wheel)
