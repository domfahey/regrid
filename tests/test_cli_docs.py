"""Check the skill's documented commands against CLI requests and exported files."""

from __future__ import annotations

import argparse
import csv
import inspect
import json
import re
import shlex
from pathlib import Path
from typing import Any

import pytest
from http_fixtures import install_bodies, response_transport
from map_fixtures import good_feature, square, write_response
from test_api_contract import GET_OPTION_CASES, US_INPUT

from regrid import cli, endpoints
from regrid.client import RegridClient

CLI_MD = (
    Path(__file__).resolve().parents[1]
    / "plugins/regrid-research/skills/property-research/references/cli.md"
)
UUID = "00000000-0000-4000-8000-000000000000"
COUNTY = "/us/nj/camden"
PLACEHOLDERS = {
    "LL_UUID": UUID,
    "PATH": f"{COUNTY}/camden/1",
    "@FILE": "@polygon.json",
    '{"field":{"op":v}}': '{"owner":{"ilike":"smith"}}',
    "/us/<st>/<county>": COUNTY,
    "PARCELNUMB": "0012-A",
    "ADDRESS": "12 Example Ave",
    "RESPONSE": "saved.json",
}


def _section() -> str:
    text = CLI_MD.read_text(encoding="utf-8")
    start = text.index("## Command map")
    return text[start : text.index("\n## ", start + 1)]


def _strip_optional(span: str) -> str:
    """Drop the [ ] markers that sit outside quotes; keep JSON brackets intact."""
    out: list[str] = []
    quote = ""
    for ch in span:
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch in "[]":
            continue
        out.append(ch)
    return "".join(out)


def _example_args(span: str) -> list[str]:
    tokens = shlex.split(_strip_optional(span))
    argv = []
    for token in tokens:
        if token == "L":
            token = "39.9" if argv[-1] == "--lat" else "-75.03"
        elif token == "F":
            token = "out.csv" if argv[-1] == "--csv" else "out.geojson"
        token = re.sub(r"\bM\b", "100", token)
        argv.append(PLACEHOLDERS.get(token, token))
    return argv


def _examples(text: str, command: str = "") -> list[list[str]]:
    prefix = f"{command} " if command else ""
    spans = re.findall(rf"`regrid ({prefix}[^`]+)`", text)
    assert spans, f"Missing regrid {command} example in {text!r}"
    return [_example_args(span) for span in spans]


def _command_map(section: str) -> dict[str, list[list[str]]]:
    commands = {}
    for row in section.splitlines():
        if row.startswith("| `/"):
            _, paths, example = row.split("|", 2)
            for path in re.findall(r"`(/[^`]+)`", paths):
                assert path not in commands, f"Duplicate command map entry for {path}"
                commands[path] = [
                    [path.split("/")[-1] if t == "NAME" else t for t in args]
                    for args in _examples(example)
                ]
    return commands


COMMAND_MAP = _command_map(_section())


def test_command_map_keeps_alternative_invocations_for_the_same_endpoint() -> None:
    row = "| `/usage` | `regrid usage` or `regrid --timeout 5 usage` |"
    assert _command_map(row) == {"/usage": [["usage"], ["--timeout", "5", "usage"]]}


def test_command_map_covers_each_skill_endpoint_once() -> None:
    contract = json.loads(CLI_MD.with_name("endpoints.json").read_text(encoding="utf-8"))
    assert set(COMMAND_MAP) == set(contract["endpoints"])


@pytest.mark.parametrize(
    "path,argv", [(path, args) for path, examples in COMMAND_MAP.items() for args in examples]
)
def test_documented_command_calls_the_listed_endpoint(path, argv, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    if path == "/parcels/area":
        Path("polygon.json").write_text(json.dumps(square()), encoding="utf-8")
    response = (
        {"features": [{"properties": {"path": COUNTY}}]} if path == "/verse" else {"endpoint": path}
    )
    requests = install_bodies(monkeypatch, [response])
    assert cli.main(argv) == 0, (argv, capsys.readouterr().err)
    out, err = capsys.readouterr()
    (request,) = requests
    assert (request.method, request.url.path) == ("GET", "/api/v2" + path.format(ll_uuid=UUID))
    assert err == "regrid: requests made: 1\n"
    if path == "/verse":
        assert json.loads(out)["path"] == COUNTY
        assert request.url.params["return_geometry"] == "false"
    else:
        assert json.loads(out) == response
    if path in {"/parcels/address", "/parcels/apn", "/parcels/owner"}:
        assert request.url.params["path"] == COUNTY
        assert request.url.params["limit"] == "1"
    if path == "/parcels/point":
        assert request.url.params["limit"] == "1"
        assert request.url.params["radius"] == "100"
    if path == "/parcels/area":
        assert json.loads(request.url.params["geojson"]) == square()
    if path == "/parcels/query":
        assert request.url.params["fields[owner][ilike]"] == "smith"


@pytest.mark.parametrize("argv", _examples(_section(), "address-map"))
def test_documented_address_map_saves_subject_and_neighbours(argv, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    subject = good_feature(lat="39.9", lon="-75.03")
    neighbour = good_feature()
    neighbour["properties"]["ll_uuid"] = UUID
    responses = [{"parcels": {"features": [item]}} for item in (subject, neighbour)]
    requests = install_bodies(monkeypatch, responses)
    assert cli.main(argv) == 0
    out, err = capsys.readouterr()
    assert [r.url.path for r in requests] == ["/api/v2/parcels/address", "/api/v2/parcels/point"]
    assert [r.url.params["limit"] for r in requests] == ["1", "25"]
    assert err == "regrid: requests made: 2\n"
    summary = json.loads(out)
    assert summary["neighbours"] == 1
    for key, response in zip(("response", "neighbours_response"), responses, strict=True):
        assert json.loads(Path(summary[key]).read_text(encoding="utf-8")) == response
    assert "12 Example Ave" in Path(summary["output"]).read_text(encoding="utf-8")


@pytest.mark.parametrize("guide", ["cli.md", "mcp-tools.md"])
def test_documented_query_validation_checks_the_us_catalog_offline(guide, monkeypatch, capsys):
    text = CLI_MD.with_name(guide).read_text(encoding="utf-8")
    requests = install_bodies(monkeypatch, [])
    checked = []
    for argv in _examples(text, "validate-query"):
        assert cli.main(argv) == 0, (argv, capsys.readouterr().err)
        out, err = capsys.readouterr()
        assert requests == [] and err == ""
        checked.append(json.loads(out)["validate_fields"])
    assert any(checked), f"{guide} needs an example that checks the US field catalog"


@pytest.mark.parametrize("argv", _examples(_section(), "export"))
def test_documented_export_writes_both_formats_offline(argv, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    requests = install_bodies(monkeypatch, [])
    write_response(Path("saved.json"), good_feature(parcelnumb="0012-A", extra="preserved"))
    assert cli.main(argv) == 0
    out, err = capsys.readouterr()
    assert requests == [] and err == ""
    assert json.loads(out)["features"] == 1
    with Path("out.csv").open(encoding="utf-8-sig", newline="") as stream:
        (row,) = csv.DictReader(stream)
    (feature,) = json.loads(Path("out.geojson").read_text(encoding="utf-8"))["features"]
    assert row["parcelnumb"] == feature["properties"]["parcelnumb"] == "0012-A"
    assert row["extra"] == feature["properties"]["extra"] == "preserved"


def _walk(parser: argparse.ArgumentParser) -> tuple[set[str], dict[str, set[str]]]:
    """Return (subcommand names, {subcommand or "global": long option strings})."""
    names: set[str] = set()
    flags: dict[str, set[str]] = {}

    def visit(p: argparse.ArgumentParser, owner: str) -> None:
        # argparse has no public API for listing actions or subparsers; use the private ones.
        for action in p._actions:
            if isinstance(action, argparse._SubParsersAction):
                for name, sub in action.choices.items():
                    names.add(name)
                    visit(sub, name)
            else:
                found = {
                    opt for opt in action.option_strings if opt.startswith("--") and opt != "--help"
                }
                if found:
                    flags.setdefault(owner, set()).update(found)

    visit(parser, "global")
    return names, flags


def _word(token: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![\w-]){re.escape(token)}(?![\w-])")


def _command(name: str) -> re.Pattern[str]:
    """A subcommand shown as code: `regrid NAME` or a backtick right before NAME."""
    return re.compile(rf"(?:regrid |`){re.escape(name)}(?![\w-])")


def test_cli_md_mentions_every_subcommand_and_flag() -> None:
    names, flags = _walk(cli._parser())
    lines = CLI_MD.read_text(encoding="utf-8").splitlines()
    missing = sorted(n for n in names if not any(_command(n).search(ln) for ln in lines))
    for owner, owned in flags.items():
        for flag in sorted(owned):
            flag_re = _word(flag)
            if owner == "global":
                ok = any(flag_re.search(ln) for ln in lines)
            else:
                cmd_re = _command(owner)
                ok = any(flag_re.search(ln) and cmd_re.search(ln) for ln in lines)
            if not ok:
                missing.append(f"{owner} {flag}")
    assert not missing, f"cli.md does not show on one line: {missing}"


def _options_bullets(text: str | None = None) -> list[tuple[list[str], list[str], str]]:
    """Return (commands, backticked keys, text) for each `--options` bullet in cli.md."""
    source = CLI_MD.read_text(encoding="utf-8") if text is None else text
    bullets = re.findall(r"^- (`--options` on .+?)(?=\n- |\n\n|\Z)", source, re.M | re.S)
    out = []
    for raw in bullets:
        head, _, body = " ".join(raw.split()).partition(": ")
        commands = re.findall(r"`([a-z-]+)`", head.replace("`--options`", ""))
        # Only the first sentence names keys; later ones (e.g. "`typeahead` takes no ...") do not.
        sentence = re.split(r"(?<=[.)])\.? (?=[A-Z`])", body)[0]
        accepted = re.sub(
            r"\([^)]*(?:rejected|omits)[^)]*\)", "", sentence
        )  # e.g. "(`limit` is rejected)" or "(`point --method POST` omits `offset_id`...)"
        out.append((commands, re.findall(r"`([a-z_]+)`", accepted), body))
    return out


def test_options_bullets_ignores_omitted_and_rejected_parentheticals() -> None:
    sample = (
        "- `--options` on `point` and `area`: `limit`, `radius`, plus return flags "
        "(`point --method POST` omits `offset_id` and `return_geometry`).\n"
        "- `--options` on `parcel`: return flags only (`limit` is rejected).\n\n"
    )
    parsed = _options_bullets(sample)
    assert parsed[0][0] == ["point", "area"]
    assert parsed[0][1] == ["limit", "radius"]
    assert parsed[1][0] == ["parcel"]
    assert parsed[1][1] == []


def test_documented_get_options_match_contract_and_sdk(monkeypatch: pytest.MonkeyPatch) -> None:
    documented: dict[str, set[str]] = {}
    for commands, keys, body in _options_bullets():
        for command in commands:
            assert command not in documented, f"{command} appears in two --options bullets"
            documented[command] = set(keys)
            if "return flags" in body:
                documented[command].update(US_INPUT)
            if command in {"parcel", "parcel-path"}:
                assert "`limit` is rejected" in body
    assert documented == {name: set(case.options) for name, case in GET_OPTION_CASES.items()}

    # Examples cannot expose newly accepted keys. Capture the full set each
    # endpoint sends for validation while still running its real validator.
    accepted: set[str] = set()
    validate = endpoints.validate_options

    def record_options(options: dict[str, Any], allowed: set[str]) -> dict[str, Any]:
        accepted.update(allowed)
        return validate(options, allowed)

    monkeypatch.setattr(endpoints, "validate_options", record_options)
    with RegridClient("test", transport=response_transport([{}] * len(GET_OPTION_CASES))) as client:
        for command, case in GET_OPTION_CASES.items():
            accepted.clear()
            getattr(client, case.sdk)(**case.kwargs, **case.options)
            assert accepted == documented[command], command


@pytest.mark.parametrize("command", sorted(GET_OPTION_CASES))
def test_cli_rejects_options_exclusive_to_other_commands(command, monkeypatch, capsys):
    requests = install_bodies(monkeypatch, [])
    case = GET_OPTION_CASES[command]
    samples = {k: v for op in GET_OPTION_CASES.values() for k, v in op.options.items()}
    for key in sorted(samples.keys() - case.options.keys()):
        # Use the same valid value accepted by another command, one key per attempt.
        argv = [*case.command, "--options", json.dumps({key: samples[key]})]
        assert cli.main(argv) == 1, (command, key)
        out, err = capsys.readouterr()
        assert out == "" and err.splitlines()[-1] == "regrid: requests made: 0", (command, key)
        assert requests == [], (command, key)


def test_typeahead_takes_no_options(monkeypatch, capsys):
    requests = install_bodies(monkeypatch, [])
    assert "`typeahead` takes no `--options`" in CLI_MD.read_text(encoding="utf-8")
    assert cli.main(["typeahead", "Main", "--options", '{"limit":1}']) == 2
    out, err = capsys.readouterr()
    assert out == "" and "unrecognized arguments: --options" in err
    assert requests == []


def test_readme_methods_match_client_signatures() -> None:
    readme_path = Path(__file__).resolve().parents[1] / "README.md"
    text = readme_path.read_text(encoding="utf-8")
    start = text.index("## Methods")
    table_text = text[start : text.index("\n## ", start + 1)]

    pattern = re.compile(r"^\| `([a-z_]+)\((.*)\)` \|", re.M)
    matches = pattern.findall(table_text)
    methods = [
        name
        for name, _ in inspect.getmembers(RegridClient, inspect.isfunction)
        if not name.startswith("_") and name != "close"
    ]
    assert sorted(name for name, _ in matches) == methods

    for name, sig_str in matches:
        client_sig = inspect.signature(getattr(RegridClient, name))
        # Build exact expected string from client_sig (ignoring types and self)
        parts = []
        has_kw_only = False
        for p in client_sig.parameters.values():
            if p.name == "self":
                continue
            if p.kind is inspect.Parameter.KEYWORD_ONLY and not has_kw_only:
                parts.append("*")
                has_kw_only = True
            s = p.name
            if p.default is not inspect.Parameter.empty:
                s = f"{p.name}={p.default!r}"
            elif p.kind is inspect.Parameter.VAR_KEYWORD:
                s = f"**{p.name}"
            parts.append(s)
        expected_sig_str = ", ".join(parts)
        assert sig_str == expected_sig_str, (
            f"README method {name}({sig_str}) does not match actual signature ({expected_sig_str})"
        )
