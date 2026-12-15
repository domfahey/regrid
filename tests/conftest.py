import logging
import re
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from e2e_support import FakeRegrid


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--live-cdn",
        action="store_true",
        default=False,
        help=(
            "Allow live unpkg.com and Esri tile requests in browser QA tests "
            "instead of vendored offline assets."
        ),
    )


_MARK_TOKEN = re.compile(r"\s*(?:([()])|([A-Za-z_][A-Za-z0-9_]*)|(\S))")


def _eval_markexpr(markexpr: str, active: set[str]) -> bool | None:
    tokens: list[str] = []
    pos = 0
    while pos < len(markexpr):
        match = _MARK_TOKEN.match(markexpr, pos)
        if match is None:
            break
        pos = match.end()
        if match.group(3):
            return None
        tokens.append(match.group(1) or match.group(2))
    if not tokens:
        return False
    idx = 0

    def parse_or() -> bool:
        nonlocal idx
        val = parse_and()
        while idx < len(tokens) and tokens[idx] == "or":
            idx += 1
            right = parse_and()
            val = val or right
        return val

    def parse_and() -> bool:
        nonlocal idx
        val = parse_not()
        while idx < len(tokens) and tokens[idx] == "and":
            idx += 1
            right = parse_not()
            val = val and right
        return val

    def parse_not() -> bool:
        nonlocal idx
        if idx < len(tokens) and tokens[idx] == "not":
            idx += 1
            return not parse_not()
        if idx < len(tokens) and tokens[idx] == "(":
            idx += 1
            val = parse_or()
            if idx >= len(tokens) or tokens[idx] != ")":
                raise ValueError("unclosed paren")
            idx += 1
            return val
        if idx >= len(tokens) or tokens[idx] in {")", "and", "or"}:
            raise ValueError("unexpected token")
        name = tokens[idx]
        idx += 1
        return name in active

    try:
        result = parse_or()
    except ValueError:
        return None
    return result if idx == len(tokens) else None


def _browser_selected_by_marker(markexpr: str) -> bool:
    if not markexpr:
        return False
    with_browser = _eval_markexpr(markexpr, {"browser"})
    without_any = _eval_markexpr(markexpr, set())
    if with_browser is None or without_any is None:
        return False
    # True iff `browser` positively enables the expression (excludes bare `not e2e`,
    # `not (e2e and browser)`, etc., while allowing `browser`, `browser and not slow`,
    # `e2e or browser`, and `not (not browser)`).
    return with_browser and not without_any


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    markexpr = (config.getoption("-m", default="") or "").strip()
    selected_by_marker = _browser_selected_by_marker(markexpr)
    selected_by_args = any(
        Path(str(arg).split("::", 1)[0]).name == "test_map_browser.py" for arg in config.args
    )
    if selected_by_marker or selected_by_args:
        return
    skip_browser = pytest.mark.skip(
        reason="opt-in browser QA test; run with -m browser or target tests/test_map_browser.py"
    )
    for item in items:
        if "browser" in item.keywords:
            item.add_marker(skip_browser)


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path_factory, monkeypatch):
    """Keep every test away from the real home and cache directories."""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / ".cache"))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData" / "Local"))


@pytest.fixture
def prior_log_level() -> Iterator[int]:
    """Make an unconditional reset to NOTSET observable after a smoke test."""
    previous = logging.root.manager.disable
    logging.disable(logging.WARNING)
    try:
        yield logging.WARNING
    finally:
        logging.disable(previous)


@pytest.fixture
def regrid_server() -> Iterator["FakeRegrid"]:
    """Start a local verified-HTTPS fake Regrid server for E2E tests."""
    from e2e_support import start_regrid_server

    server = start_regrid_server()
    try:
        yield server
    finally:
        server.close()
