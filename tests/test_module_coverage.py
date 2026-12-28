"""Tests for scripts/check_module_coverage.py per-module coverage gate."""

import gc
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


checker = _load("check_module_coverage", ROOT / "scripts/check_module_coverage.py")


def _run_coverage(
    cwd: Path,
    script: Path,
    *,
    data_file: Path,
    branch: bool = True,
    source: str | None = None,
) -> None:
    cmd = [sys.executable, "-m", "coverage", "run", f"--data-file={data_file}"]
    if branch:
        cmd.append("--branch")
    if source is not None:
        cmd.append(f"--source={source}")
    cmd.append(str(script))
    run = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
    assert run.returncode == 0, run.stderr


def test_evaluate_report_passes_and_identifies_lowest():
    report = {
        "meta": {"branch_coverage": True},
        "files": {
            "src/regrid/a.py": {"summary": {"percent_covered": 100.0}},
            "src/regrid/b.py": {"summary": {"percent_covered": 95.0}},
        },
    }
    failures, lowest, count = checker.evaluate_report(report, 95.0)
    assert failures == []
    assert lowest == ("src/regrid/b.py", 95.0, "95.00")
    assert count == 2


def test_evaluate_report_matches_coverage_rounding_semantics():
    # At precision=2, 94.9975% displays as 95.00% and passes coverage.results.should_fail_under.
    report = {
        "meta": {"branch_coverage": True},
        "files": {
            "src/regrid/borderline_pass.py": {"summary": {"percent_covered": 94.9975}},
            "src/regrid/borderline_fail.py": {"summary": {"percent_covered": 94.994}},
            "src/regrid/offline/low.py": {"summary": {"percent_covered": 82.5}},
        },
    }
    failures, lowest, count = checker.evaluate_report(report, 95.0, precision=2)
    assert failures == [
        ("src/regrid/borderline_fail.py", 94.994, "94.99"),
        ("src/regrid/offline/low.py", 82.5, "82.50"),
    ]
    assert lowest == ("src/regrid/offline/low.py", 82.5, "82.50")
    assert count == 3


@pytest.mark.parametrize(
    ("report", "match"),
    [
        ({"meta": {"branch_coverage": True}, "files": {}}, "No measured modules"),
        ({"meta": {"branch_coverage": True}, "files": "bad"}, "No measured modules"),
        ({"meta": {"branch_coverage": False}, "files": {"a.py": {}}}, "lacks branch coverage"),
        (
            {"meta": {"branch_coverage": True}, "files": {"a.py": {"summary": {}}}},
            "Invalid coverage summary",
        ),
        (
            {
                "meta": {"branch_coverage": True},
                "files": {"a.py": {"summary": {"percent_covered": float("nan")}}},
            },
            "Invalid coverage summary",
        ),
        (
            {
                "meta": {"branch_coverage": True},
                "files": {"a.py": {"summary": {"percent_covered": True}}},
            },
            "Invalid coverage summary",
        ),
    ],
)
def test_evaluate_report_rejects_malformed_and_line_only_reports(report, match):
    with pytest.raises(ValueError, match=match):
        checker.evaluate_report(report, 95.0)


@pytest.mark.parametrize("bad_threshold", ["-1", "101", "nan", "inf", "-inf"])
def test_main_rejects_out_of_range_and_non_finite_thresholds(
    tmp_path, monkeypatch, capsys, bad_threshold
):
    monkeypatch.chdir(tmp_path)
    dummy = tmp_path / "dummy.coverage"
    dummy.write_bytes(b"")
    assert checker.main(["--data-file", str(dummy), f"--fail-under={bad_threshold}"]) == 1
    assert "Invalid coverage threshold" in capsys.readouterr().err


@pytest.mark.parametrize("content", [b"", b"not-a-sqlite-db"], ids=["empty", "corrupt"])
def test_main_handles_missing_empty_and_corrupt_data_files(
    tmp_path, monkeypatch, capsys, recwarn, content
):
    monkeypatch.chdir(tmp_path)
    missing = tmp_path / "missing.coverage"
    assert checker.main(["--data-file", str(missing), "--fail-under", "95"]) == 1
    assert "not found" in capsys.readouterr().err

    bad = tmp_path / "bad.coverage"
    bad.write_bytes(content)
    gc.collect()
    recwarn.clear()
    assert checker.main(["--data-file", str(bad), "--fail-under", "95"]) == 1
    assert capsys.readouterr().err.startswith("module-coverage:")
    # Python 3.13+ reports unclosed SQLite connections when they are collected.
    gc.collect()
    assert not [
        w for w in recwarn if w.category is ResourceWarning and "database" in str(w.message)
    ]


def test_main_defaults_to_95_when_config_omits_fail_under(tmp_path, monkeypatch, capsys):
    mod = tmp_path / "sample.py"
    mod.write_text(
        "def classify(x):\n    if x > 0:\n        return 'pos'\n    return 'nonpos'\nclassify(1)\n",
        encoding="utf-8",
    )
    data_file = tmp_path / ".coverage"
    _run_coverage(tmp_path, mod, data_file=data_file, branch=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("COVERAGE_FILE", raising=False)

    # No pyproject.toml and no --fail-under must still default to 95%, never 0%.
    assert checker.main([]) == 1
    err = capsys.readouterr().err
    assert "FAIL per-module coverage gate (95.00%)" in err
    assert "sample.py" in err

    # Explicit --fail-under 0 is still respected.
    assert checker.main(["--fail-under", "0"]) == 0
    assert "PASS per-module coverage >= 0.00% across 1 modules" in capsys.readouterr().out


def test_main_honors_coverage_file_env_var_instead_of_stale_dot_coverage(
    tmp_path, monkeypatch, capsys
):
    good = tmp_path / "good.py"
    good.write_text("x = 1\n", encoding="utf-8")
    low = tmp_path / "low.py"
    low.write_text(
        "def f(x):\n    if x:\n        return 1\n    return 2\nf(True)\n",
        encoding="utf-8",
    )
    stale_default = tmp_path / ".coverage"
    fresh_custom = tmp_path / "custom.coverage"
    _run_coverage(tmp_path, good, data_file=stale_default, branch=True)
    _run_coverage(tmp_path, low, data_file=fresh_custom, branch=True)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("COVERAGE_FILE", str(fresh_custom))
    assert checker.main(["--fail-under", "95"]) == 1
    err = capsys.readouterr().err
    assert "low.py" in err
    assert "good.py" not in err


def test_main_rejects_line_only_coverage_data(tmp_path, monkeypatch, capsys):
    mod = tmp_path / "branchy.py"
    mod.write_text(
        "def f(x):\n    if x:\n        return 1\n    return 2\nf(True)\n",
        encoding="utf-8",
    )
    data_file = tmp_path / ".coverage"
    _run_coverage(tmp_path, mod, data_file=data_file, branch=False)

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("COVERAGE_FILE", raising=False)
    assert checker.main(["--fail-under", "50"]) == 1
    assert "lacks branch coverage" in capsys.readouterr().err


def test_main_multi_module_config_and_source_dir_completeness(tmp_path, monkeypatch, capsys):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "high.py").write_text(
        "\n".join(f"v{i} = {i}" for i in range(40)) + "\n", encoding="utf-8"
    )
    (pkg / "low.py").write_text(
        "def f(x):\n    if x:\n        return 1\n    return 2\n", encoding="utf-8"
    )
    driver = tmp_path / "run.py"
    driver.write_text("import pkg.high, pkg.low\npkg.low.f(True)\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        '[tool.coverage.run]\nsource = ["pkg"]\nbranch = true\n'
        "[tool.coverage.report]\nfail_under = 95\nprecision = 2\n",
        encoding="utf-8",
    )
    data_file = tmp_path / ".coverage"
    _run_coverage(tmp_path, driver, data_file=data_file, branch=True, source="pkg")

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("COVERAGE_FILE", raising=False)

    # All 3 modules are measured; low.py fails without 'not measured'.
    assert checker.main(["--source-dir", "pkg"]) == 1
    err = capsys.readouterr().err
    assert "FAIL per-module coverage gate (95.00%)" in err
    assert "not measured" not in err
    assert "failed for 1 of 3 module(s)" in err
    assert "low.py" in err

    # Newly added nested modules must fail the gate even when all measured files pass.
    missing = pkg / "offline" / "unmeasured.py"
    missing.parent.mkdir()
    missing.write_text("x = 1\n", encoding="utf-8")
    assert checker.main(["--fail-under", "50", "--source-dir", "pkg"]) == 1
    err = capsys.readouterr().err
    assert "failed for 1 of 4 module(s)" in err
    assert f"{missing.relative_to(tmp_path)} (not measured): 0.00% < 50.00%" in err

    # Missing --source-dir fails cleanly.
    assert checker.main(["--source-dir", "does_not_exist"]) == 1
    assert "Source directory not found" in capsys.readouterr().err


@pytest.mark.parametrize("bad_fail_under", ["-5", "105", "nan"])
def test_main_rejects_invalid_configured_fail_under(tmp_path, monkeypatch, capsys, bad_fail_under):
    mod = tmp_path / "sample.py"
    mod.write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        f"[tool.coverage.report]\nfail_under = {bad_fail_under}\n",
        encoding="utf-8",
    )
    data_file = tmp_path / ".coverage"
    _run_coverage(tmp_path, mod, data_file=data_file, branch=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("COVERAGE_FILE", raising=False)

    assert checker.main([]) == 1
    assert "Invalid coverage threshold" in capsys.readouterr().err


def test_main_rejects_negative_configured_precision_and_evaluate_report(
    tmp_path, monkeypatch, capsys
):
    with pytest.raises(ValueError, match="Invalid coverage precision"):
        checker.evaluate_report(
            {
                "meta": {"branch_coverage": True},
                "files": {"a.py": {"summary": {"percent_covered": 100.0}}},
            },
            95.0,
            precision=-1,
        )

    mod = tmp_path / "sample.py"
    mod.write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        "[tool.coverage.report]\nfail_under = 80\nprecision = -1\n",
        encoding="utf-8",
    )
    data_file = tmp_path / ".coverage"
    _run_coverage(tmp_path, mod, data_file=data_file, branch=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("COVERAGE_FILE", raising=False)

    assert checker.main([]) == 1
    assert "Invalid coverage precision" in capsys.readouterr().err


@pytest.mark.parametrize(("precision", "expected_threshold"), [(0, "80%"), (1, "80.0%")])
def test_main_honors_configured_fail_under_and_precision(
    tmp_path, monkeypatch, capsys, precision, expected_threshold
):
    mod = tmp_path / "sample.py"
    mod.write_text(
        "def f(x):\n    if x:\n        return 1\n    return 2\nf(True)\n",
        encoding="utf-8",
    )
    (tmp_path / "pyproject.toml").write_text(
        f"[tool.coverage.report]\nfail_under = 80\nprecision = {precision}\n",
        encoding="utf-8",
    )
    data_file = tmp_path / ".coverage"
    _run_coverage(tmp_path, mod, data_file=data_file, branch=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("COVERAGE_FILE", raising=False)

    assert checker.main([]) == 1
    err = capsys.readouterr().err
    assert f"FAIL per-module coverage gate ({expected_threshold})" in err


def test_source_dir_empty_and_duplicate_expected_files(tmp_path, monkeypatch, capsys):
    # Empty existing --source-dir fails cleanly.
    empty_dir = tmp_path / "empty_pkg"
    empty_dir.mkdir()
    monkeypatch.chdir(tmp_path)
    assert checker.main(["--source-dir", str(empty_dir)]) == 1
    assert "No Python modules found under source directory" in capsys.readouterr().err

    # Duplicate expected_files must not double-count unmeasured modules.
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    report = {
        "meta": {"branch_coverage": True},
        "files": {"pkg/high.py": {"summary": {"percent_covered": 100.0}}},
    }
    unmeasured = pkg / "unmeasured.py"
    failures, lowest, count = checker.evaluate_report(
        report,
        95.0,
        expected_files=[unmeasured, pkg / "." / "unmeasured.py"],
    )
    assert count == 2
    assert len(failures) == 1
    assert lowest[0].endswith("unmeasured.py (not measured)")


def test_check_data_file_defaults_to_precision_2_when_pyproject_omits_precision(
    tmp_path, monkeypatch
):
    mod = tmp_path / "near_miss.py"
    lines = [f"v{i} = {i}" for i in range(32)]
    lines.extend(["def f(x):", "    if x:", "        return 1", "    return 2", "f(True)"])
    mod.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    data_file = tmp_path / ".coverage"
    _run_coverage(tmp_path, mod, data_file=data_file, branch=True)

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("COVERAGE_FILE", raising=False)

    # 37/39 = 94.87%: must fail 95% gate at default precision=2 even when pyproject.toml exists.
    threshold, precision, failures, lowest, count = checker.check_data_file()
    assert threshold == 95.0
    assert precision == 2
    assert count == 1
    assert len(failures) == 1
    assert lowest[2] == "94.87"

    # Explicit precision = 0 in [tool.coverage.report] is still honored (94.87% rounds to 95%).
    (tmp_path / "pyproject.toml").write_text(
        "[tool.coverage.report]\nprecision = 0\n", encoding="utf-8"
    )
    threshold, precision, failures, lowest, count = checker.check_data_file()
    assert precision == 0
    assert failures == []
    assert lowest[2] == "95"

    # setup.cfg without [coverage:report] precision also defaults to precision=2, while
    # .coveragerc [report] precision = 0 is honored.
    (tmp_path / "pyproject.toml").unlink()
    (tmp_path / "setup.cfg").write_text("[report]\nprecision = 0\n", encoding="utf-8")
    _, precision, failures, _, _ = checker.check_data_file()
    assert precision == 2
    assert len(failures) == 1

    (tmp_path / ".coveragerc").write_text("[report]\nprecision = 0\n", encoding="utf-8")
    _, precision, failures, _, _ = checker.check_data_file()
    assert precision == 0
    assert failures == []


def test_collect_source_files_allows_pycache_ancestor_and_format_threshold_precision(tmp_path):
    parent_pycache = tmp_path / "__pycache__" / "pkg"
    parent_pycache.mkdir(parents=True)
    mod = parent_pycache / "mod.py"
    mod.write_text("x = 1\n", encoding="utf-8")
    inner_pycache = parent_pycache / "__pycache__"
    inner_pycache.mkdir()
    (inner_pycache / "cached.py").write_text("x = 2\n", encoding="utf-8")

    assert checker._collect_source_files(parent_pycache) == [mod]
    assert checker._format_threshold(95.00001, 2) == "95.00001"


def test_precision_detection_respects_case_active_config_and_ini_section_precedence(
    tmp_path, monkeypatch
):
    mod = tmp_path / "near_miss.py"
    lines = [f"v{i} = {i}" for i in range(32)]
    lines.extend(["def f(x):", "    if x:", "        return 1", "    return 2", "f(True)"])
    mod.write_text("\n".join(lines) + "\n", encoding="utf-8")
    data_file = tmp_path / ".coverage"
    _run_coverage(tmp_path, mod, data_file=data_file, branch=True)

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("COVERAGE_FILE", raising=False)

    # Uppercase SETUP.CFG without [coverage:report] precision must default to precision=2,
    # even when bare [report] sets precision = 0.
    setup_cfg = tmp_path / "SETUP.CFG"
    setup_cfg.write_text("[report]\nprecision = 0\n", encoding="utf-8")
    assert checker._has_configured_precision([str(setup_cfg)]) is False

    # Uppercase PYPROJECT.TOML ignores bare [report] precision.
    pyproject = tmp_path / "PYPROJECT.TOML"
    pyproject.write_text("[report]\nprecision = 0\n", encoding="utf-8")
    assert checker._has_configured_precision([str(pyproject)]) is False

    # In .coveragerc, [coverage:report] takes precedence over [report] when present,
    # matching coverage.py HandyConfigParser.real_section("report").
    rc = tmp_path / ".coveragerc"
    rc.write_text("[coverage:report]\nfail_under = 95\n[report]\nprecision = 0\n", encoding="utf-8")
    _, precision, failures, lowest, _ = checker.check_data_file()
    assert precision == 2
    assert lowest[2] == "94.87"
    assert len(failures) == 1

    # When [coverage:report] defines precision, it is honored.
    rc.write_text("[coverage:report]\nprecision = 0\n[report]\nfail_under = 80\n", encoding="utf-8")
    _, precision, failures, lowest, _ = checker.check_data_file()
    assert precision == 0
    assert lowest[2] == "95"
    assert failures == []

    # Active config file preference: ignore precision in non-active config_files_read entries.
    other = tmp_path / "other.ini"
    other.write_text("[report]\nprecision = 0\n", encoding="utf-8")
    rc.write_text("[report]\nfail_under = 80\n", encoding="utf-8")
    assert checker._has_configured_precision([str(other), str(rc)], active_config=str(rc)) is False


def test_main_handles_configparser_error_cleanly(tmp_path, monkeypatch, capsys):
    import configparser

    mod = tmp_path / "sample.py"
    mod.write_text("x = 1\n", encoding="utf-8")
    (tmp_path / ".coveragerc").write_text("[report]\nfail_under = 80\n", encoding="utf-8")
    data_file = tmp_path / ".coverage"
    _run_coverage(tmp_path, mod, data_file=data_file, branch=True)

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("COVERAGE_FILE", raising=False)

    real_read = configparser.ConfigParser.read
    calls = 0

    def broken_read(self, filenames, encoding=None):
        nonlocal calls
        calls += 1
        if calls == 1:
            return real_read(self, filenames, encoding=encoding)
        raise configparser.ParsingError("broken.cfg")

    monkeypatch.setattr(checker.configparser.ConfigParser, "read", broken_read)
    assert checker.main([]) == 1
    assert capsys.readouterr().err.startswith("module-coverage:")


@pytest.mark.parametrize("percent", [-0.01, 100.01, 10**400])
def test_rejects_impossible_module_percentages(percent):
    report = {
        "meta": {"branch_coverage": True},
        "files": {"bad.py": {"summary": {"percent_covered": percent}}},
    }
    with pytest.raises(ValueError, match="Invalid coverage summary"):
        checker.evaluate_report(report, 95.0)
