"""The skill's bundled helpers are generated copies of src/regrid/offline sources."""

import ast
import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKILL_SCRIPTS = Path("plugins/regrid-research/skills/property-research/scripts")
OFFLINE = Path("src/regrid/offline")
HELPERS = ("map.py", "fields.py", "freshness.py")

_spec = importlib.util.spec_from_file_location(
    "sync_skill_helpers", ROOT / "scripts/sync_skill_helpers.py"
)
assert _spec and _spec.loader
sync_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sync_module)


def make_tree(tmp_path: Path) -> Path:
    """Copy the offline sources and skill scripts into a tmp tree mirroring repo paths."""
    shutil.copytree(
        ROOT / OFFLINE, tmp_path / OFFLINE, ignore=shutil.ignore_patterns("__pycache__")
    )
    shutil.copytree(
        ROOT / SKILL_SCRIPTS, tmp_path / SKILL_SCRIPTS, ignore=shutil.ignore_patterns("__pycache__")
    )
    return tmp_path


@pytest.mark.parametrize("name", HELPERS)
def test_skill_copies_match_sources_and_sync_repairs_drift(tmp_path, name):
    expected = (ROOT / OFFLINE / name).read_bytes()
    assert (ROOT / SKILL_SCRIPTS / name).read_bytes() == expected

    fake = make_tree(tmp_path)
    source = fake / OFFLINE / name
    target = fake / SKILL_SCRIPTS / name
    # Only the caller's tree has this change. Check mode must leave both files intact.
    edited = (
        expected.replace(b"\r\n", b"\n")
        if b"\r\n" in expected
        else expected.replace(b"\n", b"\r\n")
    )
    source.write_bytes(edited)
    assert sync_module.sync(fake, check=True) == [name]
    assert source.read_bytes() == edited
    assert target.read_bytes() == expected
    assert sync_module.sync(fake, check=False) == [name]
    assert target.read_bytes() == source.read_bytes() == edited
    assert sync_module.sync(fake, check=False) == []


@pytest.mark.parametrize("existing", [False, True], ids=["missing-directory", "keep-workflow"])
def test_sync_can_rebuild_missing_helpers_without_touching_workflow(tmp_path, existing):
    scripts = tmp_path / SKILL_SCRIPTS
    expected = {name: (ROOT / OFFLINE / name).read_bytes() for name in HELPERS}
    (tmp_path / OFFLINE).mkdir(parents=True)
    for name, data in expected.items():
        (tmp_path / OFFLINE / name).write_bytes(data)
    if existing:
        scripts.mkdir(parents=True)
        expected["workflow.py"] = b"# local workflow\n"
        (scripts / "workflow.py").write_bytes(expected["workflow.py"])

    assert sorted(sync_module.sync(tmp_path, check=True)) == sorted(HELPERS)
    assert scripts.exists() is existing
    assert not any((scripts / name).exists() for name in HELPERS)
    assert sorted(sync_module.sync(tmp_path, check=False)) == sorted(HELPERS)
    assert {path.name: path.read_bytes() for path in scripts.iterdir()} == expected


@pytest.mark.parametrize("name", HELPERS)
def test_bundled_helpers_start_without_site_packages(tmp_path, name):
    result = subprocess.run(
        [sys.executable, "-I", "-S", str(ROOT / SKILL_SCRIPTS / name), "--help"],
        cwd=tmp_path,
        capture_output=True,
    )
    assert result.returncode == 0, result.stderr
    assert b"--help" in result.stdout


def test_cli_check_exit_codes(tmp_path, capsys):
    assert sync_module.main(["--check"], root=ROOT) == 0
    fake = make_tree(tmp_path)
    (fake / SKILL_SCRIPTS / "map.py").write_text("# edited\n", encoding="utf-8")
    assert sync_module.main(["--check"], root=fake) == 1
    assert (
        "out of sync: map.py; run python scripts/sync_skill_helpers.py" in capsys.readouterr().out
    )
    assert sync_module.main([], root=fake) == 0
    assert sync_module.main(["--check"], root=fake) == 0


def _disallowed_imports(source: str) -> list[str]:
    tree = ast.parse(source)
    bad: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "regrid" or alias.name.startswith("regrid."):
                    bad.append(f"import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level > 0 or module == "regrid" or module.startswith("regrid."):
                bad.append(f"from {'.' * node.level}{module}")
    return bad


def test_offline_helpers_import_nothing_from_regrid():
    paths = sorted((ROOT / "src/regrid/offline").glob("*.py"))
    assert set(HELPERS) <= {p.name for p in paths}
    for path in paths:
        assert _disallowed_imports(path.read_text(encoding="utf-8")) == []
    assert _disallowed_imports("import os, regrid\n") == ["import regrid"]
    assert _disallowed_imports("from regrid.client import RegridClient\n") == ["from regrid.client"]
    assert _disallowed_imports("from . import fields\n") == ["from ."]


def test_sync_preserves_hard_linked_workflow(tmp_path):
    root = make_tree(tmp_path)
    scripts = root / SKILL_SCRIPTS
    workflow = scripts / "workflow.py"
    original = workflow.read_bytes()
    target = scripts / "fields.py"
    target.unlink()
    target.hardlink_to(workflow)
    assert sync_module.sync(root, check=False) == ["fields.py"]
    assert target.read_bytes() == (root / OFFLINE / "fields.py").read_bytes()
    assert workflow.read_bytes() == original


def test_interrupted_sync_keeps_previous_helper(tmp_path, monkeypatch):
    root = make_tree(tmp_path)
    target = root / SKILL_SCRIPTS / "fields.py"
    target.write_bytes(b"# previous helper")
    write = Path.write_bytes

    def interrupt(path, data):
        write(path, data[:8])
        raise OSError("interrupted")

    monkeypatch.setattr(Path, "write_bytes", interrupt)
    with pytest.raises(OSError, match="interrupted"):
        sync_module.sync(root, check=False)
    assert target.read_bytes() == b"# previous helper"


def test_sync_bounds_reads_of_oversized_copy(tmp_path, monkeypatch):
    root = make_tree(tmp_path)
    target = root / SKILL_SCRIPTS / "fields.py"
    size = target.stat().st_size
    with target.open("ab") as stream:
        stream.truncate(size * 100)
    original = Path.open

    def track(path, *args, **kwargs):
        stream = original(path, *args, **kwargs)
        if path == target:
            read = stream.read

            def bounded_read(limit=-1):
                assert 0 <= limit <= size + 1
                return read(limit)

            stream.read = bounded_read
        return stream

    monkeypatch.setattr(Path, "open", track)
    assert sync_module.sync(root, check=True) == ["fields.py"]
