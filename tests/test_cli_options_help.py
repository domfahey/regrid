"""Each command's `--options` help example must be accepted by that command."""

from __future__ import annotations

import argparse
import json
import re

import pytest
from http_fixtures import install_bodies
from test_api_contract import GET_OPTION_CASES

from regrid import cli


def test_every_options_command_is_exercised() -> None:
    parser = cli._parser()
    subparsers = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    options_commands = {
        name
        for name, sub in subparsers.choices.items()
        if any("--options" in action.option_strings for action in sub._actions)
    }
    assert options_commands == set(GET_OPTION_CASES) | {"validate-query"}


def test_validate_query_help_example_runs_offline(monkeypatch, capsys) -> None:
    monkeypatch.setenv("COLUMNS", "160")
    monkeypatch.delenv("REGRID_TOKEN", raising=False)
    monkeypatch.setattr(
        cli, "RegridClient", lambda **kw: pytest.fail("offline command used client")
    )
    assert cli.main(["validate-query", "--help"]) == 0
    help_text = capsys.readouterr().out
    match = re.search(r"^ +--options OPTIONS\s+[^'\n]*\s*'(\{.*?\})'", help_text, re.M)
    assert match, f"validate-query --options help has no example: {help_text!r}"
    example = match.group(1)
    options = json.loads(example)
    assert isinstance(options, dict) and options
    assert (
        cli.main(["validate-query", "--fields", '{"geoid":{"eq":"48113"}}', "--options", example])
        == 0
    )
    captured = capsys.readouterr()
    assert json.loads(captured.out)["valid"] is True
    assert captured.err == ""


@pytest.mark.parametrize("command", sorted(GET_OPTION_CASES))
def test_help_example_reaches_its_command(command, monkeypatch, capsys):
    # Read the example a CLI user would copy, including the actual option spelling.
    monkeypatch.setenv("COLUMNS", "160")
    assert cli.main([command, "--help"]) == 0
    help_text = capsys.readouterr().out
    match = re.search(r"^ +--options OPTIONS\s+[^'\n]*\s*'(\{.*?\})'", help_text, re.M)
    assert match, f"{command} --options help has no example: {help_text!r}"
    example = match.group(1)
    options = json.loads(example)
    assert isinstance(options, dict) and options

    seen = install_bodies(monkeypatch, [{"ok": True}])
    case = GET_OPTION_CASES[command]
    assert cli.main([*case.command, "--options", example]) == 0
    (request,) = seen
    assert request.url.path == "/api/v2" + case.path
    for key, value in options.items():
        expected = value if isinstance(value, str) else json.dumps(value, separators=(",", ":"))
        assert request.url.params.get_list(key) == [expected]
    assert capsys.readouterr().err == "regrid: requests made: 1\n"
