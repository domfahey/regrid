"""Tests for scripts/verify_dist.py sdist, wheel, and isolated wheel smoke checks."""

from __future__ import annotations

import gzip
import importlib.util
import io
import json
import stat
import subprocess
import tarfile
import zipfile
import zlib
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from json_depth import DEEP_LOADS_DEPTH

DEEP_JSON = b"[" * DEEP_LOADS_DEPTH + b"]" * DEEP_LOADS_DEPTH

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

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        recorded["cmd"] = cmd
        recorded["kwargs"] = kwargs
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=0,
            stdout=json.dumps(_smoke_payload()).encode("utf-8"),
            stderr=b"",
        )

    monkeypatch.setenv("REGRID_TOKEN", "rg_fake_env_token_1234")
    monkeypatch.setattr(subprocess, "run", fake_run)
    verify_dist.smoke_install_wheel(wheel, uv_executable="custom-uv")
    assert recorded["cmd"] == [
        "custom-uv",
        "run",
        "--isolated",
        "--no-project",
        "--with",
        str(wheel.resolve()),
        "regrid",
        "fields",
        "--schema",
        "all",
        "explain",
        "ll_uuid",
    ]
    kwargs = recorded["kwargs"]
    assert kwargs["capture_output"] is True
    assert "text" not in kwargs
    assert "encoding" not in kwargs
    assert kwargs["check"] is False
    assert kwargs["timeout"] == verify_dist.SMOKE_INSTALL_TIMEOUT_SECONDS
    assert isinstance(kwargs["env"], dict)
    assert "REGRID_TOKEN" not in kwargs["env"]


def test_smoke_install_wheel_rejects_nonzero_exit_without_leaking_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wheel = tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl"

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=2,
            stdout=b"rg_secret_stdout_token\xff",
            stderr=b"rg_secret_stderr_token\x80\xff",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(ValueError, match="exit code 2") as exc_info:
        verify_dist.smoke_install_wheel(wheel)
    assert "rg_secret_" not in str(exc_info.value)


def test_smoke_install_wheel_rejects_invalid_json_without_leaking_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wheel = tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl"

    for bad_stdout in (DEEP_JSON, b"not-json rg_secret_token", b"\xff\xfe rg_secret_bytes"):

        def fake_run(
            cmd: list[str], _out: bytes = bad_stdout, **kwargs: Any
        ) -> subprocess.CompletedProcess[bytes]:
            return subprocess.CompletedProcess(
                args=cmd,
                returncode=0,
                stdout=_out,
                stderr=b"\xff",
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

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=0,
            stdout=json.dumps(payload).encode("utf-8"),
            stderr=b"",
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
    ("bad_dist_info", "expected_error"),
    [
        (".dist-info", "Forbidden path in wheel"),
        ("other_pkg-0.8.0.dist-info", "Unexpected path in wheel"),
        ("regrid_sdk-0.9.0.dist-info", "Unexpected path in wheel"),
    ],
)
def test_verify_wheel_rejects_bare_or_mismatched_dist_info(
    tmp_path: Path, bad_dist_info: str, expected_error: str
) -> None:
    members: dict[str, bytes] = dict.fromkeys(verify_dist.REQUIRED_WHEEL_FILES, b"ok\n")
    members[f"{bad_dist_info}/METADATA"] = b"Metadata-Version: 2.3\n"
    members[f"{bad_dist_info}/WHEEL"] = b"Wheel-Version: 1.0\n"
    members[f"{bad_dist_info}/RECORD"] = b""
    wheel = _make_wheel(tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl", members)
    with pytest.raises(ValueError, match=expected_error):
        verify_dist.verify_wheel(wheel)


@pytest.mark.parametrize("missing_meta", ["METADATA", "WHEEL", "RECORD"])
def test_verify_wheel_requires_dist_info_metadata_files(tmp_path: Path, missing_meta: str) -> None:
    members = _valid_wheel_members()
    del members[f"regrid_sdk-0.8.0.dist-info/{missing_meta}"]
    wheel = _make_wheel(tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl", members)
    with pytest.raises(ValueError, match=f"regrid_sdk-0\\.8\\.0\\.dist-info/{missing_meta}"):
        verify_dist.verify_wheel(wheel)


@pytest.mark.parametrize(
    "forbidden_name",
    [
        ".env.local",
        ".env.sample",
        ".ENV",
        "dev.pem",
        "dev.key",
        "secrets_dev.json",
        "credentials.json",
        ".DS_Store",
        ".hidden",
        "._metadata",
        "notes.swp",
        "notes.swo",
        ".gitignore",
    ],
)
def test_verify_sdist_rejects_hardened_forbidden_filenames(
    tmp_path: Path, forbidden_name: str
) -> None:
    _write_pyproject(tmp_path)
    members = _valid_sdist_members()
    members[f"src/regrid/{forbidden_name}"] = b"leaked\n"
    sdist = _make_sdist(tmp_path / "regrid_sdk-0.8.0.tar.gz", members)
    with pytest.raises(ValueError, match="Forbidden path in sdist"):
        verify_dist.verify_sdist(sdist, tmp_path)


def test_verify_sdist_allows_top_level_gitignore_and_rejects_uppercase_top_level_dir(
    tmp_path: Path,
) -> None:
    _write_pyproject(tmp_path)
    members = _valid_sdist_members()
    sdist = _make_sdist(tmp_path / "regrid_sdk-0.8.0.tar.gz", members)
    verified = verify_dist.verify_sdist(sdist, tmp_path)
    assert ".gitignore" in verified

    upper_members = _valid_sdist_members()
    upper_members["TESTS/leak.py"] = b"x = 1\n"
    bad_sdist = _make_sdist(tmp_path / "upper.tar.gz", upper_members)
    with pytest.raises(ValueError, match="Forbidden path in sdist"):
        verify_dist.verify_sdist(bad_sdist, tmp_path)


@pytest.mark.parametrize(
    "forbidden_name",
    [
        ".env.local",
        ".env.sample",
        ".ENV",
        "dev.pem",
        "dev.key",
        "secrets_dev.json",
        "credentials.json",
        ".DS_Store",
        ".hidden",
        "._metadata",
        "notes.swp",
        "notes.swo",
    ],
)
def test_verify_wheel_rejects_hardened_forbidden_filenames(
    tmp_path: Path, forbidden_name: str
) -> None:
    members = _valid_wheel_members()
    members[f"regrid/{forbidden_name}"] = b"leaked\n"
    wheel = _make_wheel(tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl", members)
    with pytest.raises(ValueError, match="Forbidden path in wheel"):
        verify_dist.verify_wheel(wheel)


@pytest.mark.parametrize(
    ("secret_bytes", "secret_fragment"),
    [
        (b"TOKEN = 'rg_1234567890'\n", "rg_1234567890"),
        (
            b"-----BEGIN PRIVATE KEY-----\nabc123\n-----END PRIVATE KEY-----\n",
            "BEGIN PRIVATE KEY",
        ),
        (
            b"-----BEGIN RSA PRIVATE KEY-----\nabc123\n-----END RSA PRIVATE KEY-----\n",
            "BEGIN RSA PRIVATE KEY",
        ),
    ],
)
def test_verify_sdist_and_wheel_reject_embedded_credentials_without_echo(
    tmp_path: Path, secret_bytes: bytes, secret_fragment: str
) -> None:
    _write_pyproject(tmp_path)
    sdist_members = _valid_sdist_members()
    sdist_members["src/regrid/__init__.py"] = secret_bytes
    sdist = _make_sdist(tmp_path / "regrid_sdk-0.8.0.tar.gz", sdist_members)
    with pytest.raises(
        ValueError, match=r"Possible credential in sdist member: src/regrid/__init__\.py"
    ) as sdist_exc:
        verify_dist.verify_sdist(sdist, tmp_path)
    assert secret_fragment not in str(sdist_exc.value)

    wheel_members = _valid_wheel_members()
    wheel_members["regrid/__init__.py"] = secret_bytes
    wheel = _make_wheel(tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl", wheel_members)
    with pytest.raises(
        ValueError, match=r"Possible credential in wheel member: regrid/__init__\.py"
    ) as wheel_exc:
        verify_dist.verify_wheel(wheel)
    assert secret_fragment not in str(wheel_exc.value)


@pytest.mark.parametrize(
    "unix_type",
    [
        stat.S_IFIFO,
        stat.S_IFCHR,
        stat.S_IFBLK,
        stat.S_IFSOCK,
        stat.S_IFDIR,
    ],
)
def test_verify_wheel_rejects_non_regular_file_unix_modes(tmp_path: Path, unix_type: int) -> None:
    wheel_path = tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in _valid_wheel_members().items():
            archive.writestr(name, data)
        special = zipfile.ZipInfo("regrid/special_entry")
        special.create_system = 3
        special.external_attr = (unix_type | 0o644) << 16
        archive.writestr(special, b"")
    with pytest.raises(ValueError, match="Non-regular entry not allowed in wheel"):
        verify_dist.verify_wheel(wheel_path)


@pytest.mark.parametrize("unix_type", [stat.S_IFREG, stat.S_IFIFO])
def test_verify_wheel_rejects_non_directory_mode_on_directory_entry(
    tmp_path: Path, unix_type: int
) -> None:
    wheel_path = tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in _valid_wheel_members().items():
            archive.writestr(name, data)
        bad_dir = zipfile.ZipInfo("regrid/sub/")
        bad_dir.create_system = 3
        bad_dir.external_attr = (unix_type | 0o755) << 16
        archive.writestr(bad_dir, b"")
    with pytest.raises(ValueError, match="Non-directory Unix mode not allowed for wheel directory"):
        verify_dist.verify_wheel(wheel_path)


def test_verify_wheel_accepts_unset_and_regular_unix_modes(tmp_path: Path) -> None:
    wheel_path = tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl"
    members = _valid_wheel_members()
    with zipfile.ZipFile(wheel_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        dir_unset = zipfile.ZipInfo("regrid/")
        dir_unset.external_attr = 0
        archive.writestr(dir_unset, b"")
        dir_unix = zipfile.ZipInfo("regrid/offline/")
        dir_unix.create_system = 3
        dir_unix.external_attr = (stat.S_IFDIR | 0o755) << 16
        archive.writestr(dir_unix, b"")
        for idx, (name, data) in enumerate(members.items()):
            info = zipfile.ZipInfo(name)
            if idx % 2 == 0:
                info.external_attr = 0
            else:
                info.create_system = 3
                info.external_attr = (stat.S_IFREG | 0o644) << 16
            archive.writestr(info, data)
    assert verify_dist.verify_wheel(wheel_path) == sorted(members)


def test_verify_sdist_rejects_corrupt_gzip_trailer_and_truncated_stream(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_pyproject(tmp_path)
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    sdist_path = dist_dir / "regrid_sdk-0.8.0.tar.gz"
    _make_sdist(sdist_path, _valid_sdist_members())
    _make_wheel(dist_dir / "regrid_sdk-0.8.0-py3-none-any.whl", _valid_wheel_members())
    valid_bytes = sdist_path.read_bytes()

    # Flip a byte in the gzip CRC-32 trailer (last 8 bytes are CRC32 + ISIZE).
    bad_crc = bytearray(valid_bytes)
    bad_crc[-5] ^= 0xFF
    sdist_path.write_bytes(bytes(bad_crc))
    with pytest.raises(ValueError, match="Invalid sdist archive") as crc_exc:
        verify_dist.verify_sdist(sdist_path, tmp_path)
    assert isinstance(crc_exc.value.__cause__, gzip.BadGzipFile)
    assert verify_dist.main(["--dist-dir", str(dist_dir), "--project-root", str(tmp_path)]) == 1
    assert "Invalid sdist archive" in capsys.readouterr().err

    # Truncate the gzip trailer to trigger EOFError.
    sdist_path.write_bytes(valid_bytes[:-4])
    with pytest.raises(ValueError, match="Invalid sdist archive") as eof_exc:
        verify_dist.verify_sdist(sdist_path, tmp_path)
    assert isinstance(eof_exc.value.__cause__, EOFError)
    assert verify_dist.main(["--dist-dir", str(dist_dir), "--project-root", str(tmp_path)]) == 1
    assert "Invalid sdist archive" in capsys.readouterr().err


def test_verify_wheel_converts_zlib_error_to_value_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_pyproject(tmp_path)
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    _make_sdist(dist_dir / "regrid_sdk-0.8.0.tar.gz", _valid_sdist_members())
    wheel_path = dist_dir / "regrid_sdk-0.8.0-py3-none-any.whl"
    members = _valid_wheel_members()
    members["regrid/payload.py"] = b"value = '" + (b"abcdef0123456789" * 64) + b"'\n"
    _make_wheel(wheel_path, members)

    with zipfile.ZipFile(wheel_path, "r") as archive:
        info = archive.getinfo("regrid/payload.py")
        data_offset = info.header_offset + 30 + len(info.filename.encode("utf-8")) + len(info.extra)
        compress_size = info.compress_size
    assert compress_size >= 8

    corrupt = bytearray(wheel_path.read_bytes())
    corrupt[data_offset : data_offset + compress_size] = b"\xff" * compress_size
    wheel_path.write_bytes(bytes(corrupt))

    with pytest.raises(ValueError, match="Invalid wheel archive") as exc_info:
        verify_dist.verify_wheel(wheel_path)
    assert isinstance(exc_info.value.__cause__, zlib.error)
    assert verify_dist.main(["--dist-dir", str(dist_dir), "--project-root", str(tmp_path)]) == 1
    assert "Invalid wheel archive" in capsys.readouterr().err


def test_smoke_install_wheel_resolves_dash_prefixed_relative_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dash_dir = tmp_path / "-dist"
    dash_dir.mkdir()
    wheel = dash_dir / "regrid_sdk-0.8.0-py3-none-any.whl"
    recorded: dict[str, Any] = {}

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        recorded["cmd"] = cmd
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=0,
            stdout=json.dumps(_smoke_payload()).encode("utf-8"),
            stderr=b"",
        )

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(subprocess, "run", fake_run)
    rel_wheel = Path("-dist") / wheel.name
    verify_dist.smoke_install_wheel(rel_wheel)
    with_arg = recorded["cmd"][recorded["cmd"].index("--with") + 1]
    assert with_arg == str(wheel.resolve())
    assert not with_arg.startswith("-")


def test_smoke_install_wheel_timeout_without_context_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wheel = tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl"

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        raise subprocess.TimeoutExpired(
            cmd=cmd,
            timeout=kwargs["timeout"],
            output=b"rg_secret_partial_stdout\xff",
            stderr=b"rg_secret_partial_stderr\x80",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(ValueError, match="timed out") as exc_info:
        verify_dist.smoke_install_wheel(wheel, timeout=5)
    assert "rg_secret_" not in str(exc_info.value)
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None


def _write_plugin_manifest(project_root: Path, version: str = "0.9.14") -> Path:
    manifest = project_root / verify_dist.PLUGIN_MANIFEST_REL
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(
        json.dumps({"name": "regrid-research", "version": version}), encoding="utf-8"
    )
    return manifest


def _valid_plugin_members(variant: str, *, version: str = "0.9.14") -> dict[str, bytes]:
    if variant == "skill":
        return dict.fromkeys(verify_dist.SKILL_REQUIRED_FILES, b"ok\n")
    members: dict[str, bytes] = dict.fromkeys(verify_dist.PLUGIN_REQUIRED_FILES, b"ok\n")
    members[".claude-plugin/plugin.json"] = json.dumps(
        {"name": "regrid-research", "version": version}
    ).encode("utf-8")
    server: dict[str, Any] = {"type": "http", "url": verify_dist.PLUGIN_MCP_URL}
    if variant == "claude-code":
        server["headers"] = {"x-regrid-token": "${REGRID_TOKEN}"}
    members[".mcp.json"] = json.dumps({"mcpServers": {"regrid": server}}).encode("utf-8")
    return members


def _write_all_plugin_zips(dist_dir: Path, version: str = "0.9.14") -> None:
    for prefix, variant in verify_dist.PLUGIN_VARIANTS:
        _make_wheel(
            dist_dir / f"{prefix}-{version}.zip",
            _valid_plugin_members(variant, version=version),
        )


def test_verify_plugin_archives_accepts_real_built_archives(tmp_path: Path) -> None:
    builder_spec = importlib.util.spec_from_file_location(
        "build_claude_plugins", ROOT / "scripts" / "build_claude_plugins.py"
    )
    assert builder_spec and builder_spec.loader
    builder: Any = importlib.util.module_from_spec(builder_spec)
    builder_spec.loader.exec_module(builder)

    builder.build(builder.SOURCE, tmp_path)
    results = verify_dist.verify_plugin_archives(tmp_path, ROOT)
    version = verify_dist._load_plugin_version(ROOT)
    assert [name for name, _count in results] == [
        f"{prefix}-{version}.zip" for prefix, _variant in verify_dist.PLUGIN_VARIANTS
    ]
    assert all(count > 0 for _name, count in results)


def test_verify_plugin_archive_rejects_unknown_variant_corrupt_and_crc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive_path = _make_wheel(tmp_path / "cowork.zip", _valid_plugin_members("cowork"))
    with pytest.raises(ValueError, match="Unknown plugin archive variant"):
        verify_dist.verify_plugin_archive(archive_path, variant="desktop")

    bad_zip = tmp_path / "bad.zip"
    bad_zip.write_bytes(b"not a zip")
    with pytest.raises(ValueError, match="Invalid plugin archive"):
        verify_dist.verify_plugin_archive(bad_zip, variant="cowork")

    monkeypatch.setattr(zipfile.ZipFile, "testzip", lambda self: ".mcp.json")
    with pytest.raises(ValueError, match="Corrupt plugin archive member"):
        verify_dist.verify_plugin_archive(archive_path, variant="cowork")


def test_verify_plugin_archive_rejects_symlink_dir_non_regular_and_duplicate(
    tmp_path: Path,
) -> None:
    symlink_zip = tmp_path / "symlink.zip"
    with zipfile.ZipFile(symlink_zip, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in _valid_plugin_members("cowork").items():
            archive.writestr(name, data)
        sym = zipfile.ZipInfo("skills/link.py")
        sym.create_system = 3
        sym.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(sym, "/etc/passwd")
    with pytest.raises(ValueError, match="Symlink entry not allowed in plugin archive"):
        verify_dist.verify_plugin_archive(symlink_zip, variant="cowork")

    dir_zip = tmp_path / "dir.zip"
    with zipfile.ZipFile(dir_zip, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("skills/", b"")
        for name, data in _valid_plugin_members("cowork").items():
            archive.writestr(name, data)
    with pytest.raises(ValueError, match="Directory entry not allowed in plugin archive"):
        verify_dist.verify_plugin_archive(dir_zip, variant="cowork")

    fifo_zip = tmp_path / "fifo.zip"
    with zipfile.ZipFile(fifo_zip, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in _valid_plugin_members("cowork").items():
            archive.writestr(name, data)
        fifo = zipfile.ZipInfo("skills/pipe")
        fifo.create_system = 3
        fifo.external_attr = (stat.S_IFIFO | 0o644) << 16
        archive.writestr(fifo, b"")
    with pytest.raises(ValueError, match="Non-regular entry not allowed in plugin archive"):
        verify_dist.verify_plugin_archive(fifo_zip, variant="cowork")

    dup_zip = tmp_path / "dup.zip"
    with (
        pytest.warns(UserWarning, match="Duplicate name"),
        zipfile.ZipFile(dup_zip, "w", compression=zipfile.ZIP_DEFLATED) as archive,
    ):
        for name, data in _valid_plugin_members("cowork").items():
            archive.writestr(name, data)
        archive.writestr("README.md", b"duplicate\n")
    with pytest.raises(ValueError, match="Duplicate member in plugin archive"):
        verify_dist.verify_plugin_archive(dup_zip, variant="cowork")


@pytest.mark.parametrize(
    "forbidden_path",
    [
        ".env",
        ".gitignore",
        ".claude-plugin/.env",
        ".claude-plugin/secret.txt",
        ".DS_Store",
        "skills/property-research/dev.key",
        "skills/property-research/__pycache__/map.cpython-312.pyc",
    ],
)
def test_verify_plugin_archive_rejects_forbidden_paths(tmp_path: Path, forbidden_path: str) -> None:
    members = _valid_plugin_members("cowork")
    members[forbidden_path] = b"leak\n"
    archive_path = _make_wheel(tmp_path / "forbidden.zip", members)
    with pytest.raises(ValueError, match="Forbidden path in plugin archive"):
        verify_dist.verify_plugin_archive(archive_path, variant="cowork")


@pytest.mark.parametrize(
    ("manifest_bytes", "expected_version", "match"),
    [
        (json.dumps({"version": "0.９.14"}).encode(), "0.９.14", "Invalid plugin manifest version"),
        (b"{not-json", "0.9.14", r"Invalid \.claude-plugin/plugin\.json"),
        (b"\xff\xfe", "0.9.14", r"Invalid \.claude-plugin/plugin\.json"),
        (
            json.dumps({"name": "regrid-research", "version": "0.9"}).encode("utf-8"),
            "0.9.14",
            "Invalid plugin manifest version",
        ),
        (
            json.dumps({"name": "regrid-research", "version": "0.9.13"}).encode("utf-8"),
            "0.9.14",
            "does not match expected '0.9.14'",
        ),
    ],
)
def test_verify_plugin_archive_validates_archived_manifest(
    tmp_path: Path,
    manifest_bytes: bytes,
    expected_version: str,
    match: str,
) -> None:
    members = _valid_plugin_members("cowork")
    members[".claude-plugin/plugin.json"] = manifest_bytes
    archive_path = _make_wheel(tmp_path / "bad-manifest.zip", members)
    with pytest.raises(ValueError, match=match):
        verify_dist.verify_plugin_archive(
            archive_path, variant="cowork", expected_version=expected_version
        )


def test_verify_plugin_archive_rejects_credentials_without_echo(tmp_path: Path) -> None:
    members = _valid_plugin_members("skill")
    members["property-research/SKILL.md"] = b"token: rg_supersecret999\n"
    archive_path = _make_wheel(tmp_path / "cred.zip", members)
    with pytest.raises(ValueError, match="Possible credential in plugin archive") as exc_info:
        verify_dist.verify_plugin_archive(archive_path, variant="skill")
    assert "rg_supersecret999" not in str(exc_info.value)


def test_verify_plugin_archive_rejects_missing_required_and_skill_leaks(tmp_path: Path) -> None:
    cowork_members = _valid_plugin_members("cowork")
    del cowork_members["commands/address-map.md"]
    with pytest.raises(ValueError, match="commands/address-map.md"):
        verify_dist.verify_plugin_archive(
            _make_wheel(tmp_path / "missing-cmd.zip", cowork_members), variant="cowork"
        )

    skill_members = _valid_plugin_members("skill")
    del skill_members["property-research/SKILL.md"]
    with pytest.raises(ValueError, match="property-research/SKILL.md"):
        verify_dist.verify_plugin_archive(
            _make_wheel(tmp_path / "missing-skill.zip", skill_members), variant="skill"
        )

    for leaked in (".mcp.json", "commands/address-map.md"):
        leaked_skill = _valid_plugin_members("skill")
        leaked_skill[leaked] = b"{}\n"
        with pytest.raises(ValueError, match="Unexpected path in standalone skill archive"):
            verify_dist.verify_plugin_archive(
                _make_wheel(tmp_path / "leaked-skill.zip", leaked_skill), variant="skill"
            )


@pytest.mark.parametrize(
    ("variant", "mcp_payload", "match"),
    [
        ("cowork", b"{not-json", r"Invalid \.mcp\.json"),
        ("cowork", b"\xff\xfe", r"Invalid \.mcp\.json"),
        (
            "cowork",
            json.dumps(
                {
                    "mcpServers": {
                        "regrid": {
                            "type": "http",
                            "url": verify_dist.PLUGIN_MCP_URL,
                            "headers": {"x-regrid-token": "${REGRID_TOKEN}"},
                        }
                    }
                }
            ).encode("utf-8"),
            r"Unexpected \.mcp\.json configuration",
        ),
        (
            "claude-code",
            json.dumps(
                {"mcpServers": {"regrid": {"type": "http", "url": verify_dist.PLUGIN_MCP_URL}}}
            ).encode("utf-8"),
            r"Unexpected \.mcp\.json configuration",
        ),
        (
            "claude-code",
            json.dumps(
                {
                    "mcpServers": {
                        "regrid": {
                            "type": "http",
                            "url": verify_dist.PLUGIN_MCP_URL,
                            "headers": {"x-regrid-token": "literal-token"},
                        }
                    }
                }
            ).encode("utf-8"),
            r"Unexpected \.mcp\.json configuration",
        ),
    ],
)
def test_verify_plugin_archive_validates_mcp_json(
    tmp_path: Path, variant: str, mcp_payload: bytes, match: str
) -> None:
    members = _valid_plugin_members(variant)
    members[".mcp.json"] = mcp_payload
    archive_path = _make_wheel(tmp_path / "bad-mcp.zip", members)
    with pytest.raises(ValueError, match=match):
        verify_dist.verify_plugin_archive(archive_path, variant=variant)


def test_verify_plugin_archives_rejects_bad_manifest_and_missing_zip(tmp_path: Path) -> None:
    _write_plugin_manifest(tmp_path, version="0.09.14")
    with pytest.raises(ValueError, match="three numeric components"):
        verify_dist._load_plugin_version(tmp_path)

    _write_plugin_manifest(tmp_path, version="0.9")
    with pytest.raises(ValueError, match="three numeric components"):
        verify_dist.verify_plugin_archives(tmp_path, tmp_path)

    _write_plugin_manifest(tmp_path, version="0.9.14")
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    _make_wheel(
        dist_dir / "regrid-research-cowork-0.9.14.zip",
        _valid_plugin_members("cowork"),
    )
    with pytest.raises(FileNotFoundError, match="regrid-research-claude-code-0.9.14.zip"):
        verify_dist.verify_plugin_archives(dist_dir, tmp_path)


def test_main_verify_plugins_passes_and_fails_cleanly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_pyproject(tmp_path)
    _write_plugin_manifest(tmp_path, version="0.9.14")
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    _make_sdist(dist_dir / "regrid_sdk-0.8.0.tar.gz", _valid_sdist_members())
    _make_wheel(dist_dir / "regrid_sdk-0.8.0-py3-none-any.whl", _valid_wheel_members())
    _write_all_plugin_zips(dist_dir, version="0.9.14")

    rc = verify_dist.main(
        ["--dist-dir", str(dist_dir), "--project-root", str(tmp_path), "--verify-plugins"]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "PASS plugin regrid-research-cowork-0.9.14.zip" in out
    assert "PASS plugin regrid-research-claude-code-0.9.14.zip" in out
    assert "PASS plugin regrid-property-research-skill-0.9.14.zip" in out

    (dist_dir / "regrid-property-research-skill-0.9.14.zip").unlink()
    rc_missing = verify_dist.main(
        ["--dist-dir", str(dist_dir), "--project-root", str(tmp_path), "--verify-plugins"]
    )
    assert rc_missing == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("verify_dist: ")
    assert "regrid-property-research-skill-0.9.14.zip" in captured.err


@pytest.mark.parametrize("variant", ["wheel", "sdist", "skill"])
@pytest.mark.parametrize("parent_first", [True, False])
def test_archive_rejects_file_used_as_directory(tmp_path, variant, parent_first):
    if variant == "sdist":
        _write_pyproject(tmp_path)
        members = _valid_sdist_members()
        parent = "src/regrid/data"
    elif variant == "wheel":
        members = _valid_wheel_members()
        parent = "regrid/data"
    else:
        members = _valid_plugin_members("skill")
        parent = "property-research/scripts"
    extra = {parent: b"file"}
    members = extra | members if parent_first else members | extra
    if variant == "sdist":
        path = _make_sdist(tmp_path / "sample.tar.gz", members)
        with pytest.raises(ValueError, match="directory"):
            verify_dist.verify_sdist(path, tmp_path)
    else:
        path = _make_wheel(tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl", members)
        with pytest.raises(ValueError, match="directory"):
            if variant == "wheel":
                verify_dist.verify_wheel(path)
            else:
                verify_dist.verify_plugin_archive(path, variant="skill")


@pytest.mark.parametrize("variant", ["wheel", "sdist"])
def test_archive_rejects_directory_below_regular_file(tmp_path, variant):
    if variant == "sdist":
        _write_pyproject(tmp_path)
        members = _valid_sdist_members()
        members["src/regrid/leaf"] = b"file"
        path = _make_sdist(
            tmp_path / "sample.tar.gz",
            members,
            directories=["regrid_sdk-0.8.0/src/regrid/leaf/sub/"],
        )
        with pytest.raises(ValueError, match="directory"):
            verify_dist.verify_sdist(path, tmp_path)
    else:
        path = _make_wheel(
            tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl",
            _valid_wheel_members() | {"regrid/leaf": b"file", "regrid/leaf/sub/": b""},
        )
        with pytest.raises(ValueError, match="directory"):
            verify_dist.verify_wheel(path)


@pytest.mark.parametrize("name", [".claude-plugin/plugin.json", ".mcp.json"])
def test_verify_deep_plugin_metadata(tmp_path, name):
    members = _valid_plugin_members("cowork")
    members[name] = DEEP_JSON
    path = _make_wheel(tmp_path / "deep.zip", members)
    with pytest.raises(ValueError, match="Invalid"):
        verify_dist.verify_plugin_archive(path, variant="cowork")


def test_verify_deep_source_manifest(tmp_path):
    _write_plugin_manifest(tmp_path).write_bytes(DEEP_JSON)
    with pytest.raises(ValueError, match="Invalid"):
        verify_dist._load_plugin_version(tmp_path)


@pytest.mark.parametrize("variant", ["wheel", "skill"])
@pytest.mark.parametrize("encrypted", [True, False])
def test_unsupported_zip_reports_invalid_archive(tmp_path, variant, encrypted):
    path = _make_wheel(tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl", {"entry": b"data"})
    data = bytearray(path.read_bytes())
    # Set the encryption flag or an unknown compression method in both headers.
    offset, value = (6, 1) if encrypted else (8, 255)
    data[offset] = value
    data[data.index(b"PK\x01\x02") + offset + 2] = value
    path.write_bytes(data)
    with pytest.raises(ValueError, match="Invalid .* archive"):
        if variant == "wheel":
            verify_dist.verify_wheel(path)
        else:
            verify_dist.verify_plugin_archive(path, variant=variant)


@pytest.mark.parametrize("variant", ["wheel", "skill"])
def test_corrupt_lzma_member_reports_invalid_archive(tmp_path, variant):
    pytest.importorskip("lzma")
    path = tmp_path / "regrid_sdk-0.8.0-py3-none-any.whl"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_LZMA) as archive:
        archive.writestr("entry", b"data")
    data = bytearray(path.read_bytes())
    # Keep the ZIP and LZMA headers intact, corrupt the first range coder byte.
    data[30 + len("entry") + 9] = 255
    path.write_bytes(data)
    with pytest.raises(ValueError, match="Invalid .* archive"):
        if variant == "wheel":
            verify_dist.verify_wheel(path)
        else:
            verify_dist.verify_plugin_archive(path, variant=variant)


@pytest.mark.parametrize(
    "name,key", [(".claude-plugin/plugin.json", "version"), (".mcp.json", "url")]
)
def test_archive_rejects_duplicate_metadata_keys(tmp_path, name, key):
    members = _valid_plugin_members("cowork")
    marker = b'"' + key.encode() + b'":'
    members[name] = members[name].replace(marker, marker + b"null," + marker)
    path = _make_wheel(tmp_path / "duplicate.zip", members)
    with pytest.raises(ValueError, match="Invalid"):
        verify_dist.verify_plugin_archive(path, variant="cowork")


def test_source_manifest_rejects_duplicate_metadata_keys(tmp_path):
    _write_plugin_manifest(tmp_path).write_bytes(b'{"version":"1.0.0","version":"2.0.0"}')
    with pytest.raises(ValueError, match="Invalid"):
        verify_dist._load_plugin_version(tmp_path)


def test_archive_rejects_nonstandard_manifest_number(tmp_path):
    members = _valid_plugin_members("cowork")
    name = ".claude-plugin/plugin.json"
    members[name] = b'{"weight":-Infinity,' + members[name][1:]
    path = _make_wheel(tmp_path / "invalid.zip", members)
    with pytest.raises(ValueError, match="Invalid"):
        verify_dist.verify_plugin_archive(path, variant="cowork")


def test_source_rejects_nonstandard_manifest_number(tmp_path):
    _write_plugin_manifest(tmp_path).write_bytes(b'{"version":"1.0.0","weight":Infinity}')
    with pytest.raises(ValueError, match="Invalid"):
        verify_dist._load_plugin_version(tmp_path)
