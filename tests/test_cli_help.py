"""Public help must distinguish offline, billable, and state-changing commands."""

import argparse

from regrid import cli


def test_help_lists_commands_and_discloses_effects(monkeypatch, capsys):
    monkeypatch.setenv("COLUMNS", "120")
    assert cli.main(["--help"]) == 0
    out, err = capsys.readouterr()
    assert err == ""

    parser = cli._parser()
    commands = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    # argparse puts long names and their descriptions on separate lines.
    rendered = " ".join(out.lower().split())
    descriptions = {a.dest: (a.help or "").lower() for a in commands._choices_actions}
    assert descriptions.keys() == commands.choices.keys()
    for name, text in descriptions.items():
        assert len(text.split()) >= 3, f"{name} help is not descriptive: {text!r}"
        assert f"{name} {text}" in rendered

    for name in ("fields", "map", "export", "merge", "validate-query"):
        assert "offline" in descriptions[name] and "no api call" in descriptions[name]
    address_map = descriptions["address-map"]
    assert "one api request" in address_map and "two with --neighbours" in address_map
    assert "external report" in descriptions["report"]
    assert "public" in descriptions["schema"]
    assert "enterprise" in descriptions["typeahead"]
    assert "temporary" in descriptions["client-token-typeahead"]
    assert "typeahead-only" in descriptions["client-token-typeahead"]
