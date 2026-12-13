"""The skill's bundled helpers are generated copies of src/regrid/offline sources."""

import ast
import importlib.util
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKILL_SCRIPTS = Path("plugins/regrid-research/skills/property-research/scripts")
OFFLINE = Path("src/regrid/offline")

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


@pytest.mark.parametrize("name", ["map.py", "fields.py", "freshness.py"])
def test_skill_copies_match_sources_and_sync_repairs_drift(tmp_path, name):
    expected = (ROOT / OFFLINE / name).read_bytes()
    assert (ROOT / SKILL_SCRIPTS / name).read_bytes() == expected

    fake = make_tree(tmp_path)
    target = fake / SKILL_SCRIPTS / name
    # Include a line-ending change. Check mode must leave even this difference intact.
    edited = expected.replace(b"\n", b"\r\n")
    target.write_bytes(edited)
    assert sync_module.sync(fake, check=True) == [name]
    assert target.read_bytes() == edited
    assert sync_module.sync(fake, check=False) == [name]
    assert target.read_bytes() == expected
    assert (fake / OFFLINE / name).read_bytes() == expected
    assert sync_module.sync(fake, check=False) == []


def test_sync_can_rebuild_missing_helpers_without_touching_workflow(tmp_path):
    fake = make_tree(tmp_path)
    helpers = ["map.py", "fields.py", "freshness.py"]
    scripts = fake / SKILL_SCRIPTS
    workflow = (scripts / "workflow.py").read_bytes()
    for name in helpers:
        (scripts / name).unlink()
    assert sorted(sync_module.sync(fake, check=True)) == sorted(helpers)
    assert not any((scripts / name).exists() for name in helpers)
    assert sorted(sync_module.sync(fake, check=False)) == sorted(helpers)
    for name in helpers:
        assert (scripts / name).read_bytes() == (ROOT / OFFLINE / name).read_bytes()
    assert (scripts / "workflow.py").read_bytes() == workflow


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
    assert {"map.py", "fields.py", "freshness.py"} <= {p.name for p in paths}
    for path in paths:
        assert _disallowed_imports(path.read_text(encoding="utf-8")) == []
    assert _disallowed_imports("import os, regrid\n") == ["import regrid"]
    assert _disallowed_imports("from regrid.client import RegridClient\n") == ["from regrid.client"]
    assert _disallowed_imports("from . import fields\n") == ["from ."]
