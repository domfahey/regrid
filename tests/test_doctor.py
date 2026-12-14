import runpy
import sys

import pytest

from regrid import doctor

FOOTER = "Local check only; API authentication was not tested"


@pytest.mark.parametrize(
    ("env_path", "token", "configured"),
    [
        ("missing", None, False),
        ("missing", "secret-value", True),
        ("directory", "secret-value", True),
        ("file", None, False),
        ("file", "", False),
        ("file", "  ", False),
        ("file", " replace_with_your_regrid_api_token ", False),
        ("file", "secret-value", True),
    ],
)
def test_configuration_checks(tmp_path, monkeypatch, capsys, env_path, token, configured):
    monkeypatch.chdir(tmp_path)
    if env_path == "file":
        # The caller loads the environment. Doctor must not source this file.
        (tmp_path / ".env").write_text("REGRID_TOKEN=file-only-value\n", encoding="utf-8")
    elif env_path == "directory":
        (tmp_path / ".env").mkdir()
    if token is None:
        monkeypatch.delenv("REGRID_TOKEN", raising=False)
    else:
        monkeypatch.setenv("REGRID_TOKEN", token)
    assert doctor.main() == (0 if env_path == "file" and configured else 1)
    output = capsys.readouterr()
    assert output.err == ""
    assert output.out.splitlines() == [
        "PASS .env exists" if env_path == "file" else "FAIL .env missing",
        "PASS REGRID_TOKEN configured"
        if configured
        else "FAIL REGRID_TOKEN missing or placeholder",
        FOOTER,
    ]


def test_module_entrypoint(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").touch()
    monkeypatch.setenv("REGRID_TOKEN", "secret-value")
    monkeypatch.delitem(sys.modules, "regrid.doctor", raising=False)
    with pytest.raises(SystemExit) as exc:
        runpy.run_module("regrid.doctor", run_name="__main__")
    assert exc.value.code == 0
    output = capsys.readouterr()
    assert output.err == ""
    assert output.out.splitlines() == [
        "PASS .env exists",
        "PASS REGRID_TOKEN configured",
        FOOTER,
    ]
