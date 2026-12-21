from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, TypeAlias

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


_MARK_TOKEN = re.compile(r"\s*(?:([()])|([A-Za-z0-9_][A-Za-z0-9_.:-]*)|(\S))")
_MAX_MARK_DEPTH = 100
_MAX_EXACT_SAT_VARS = 10


@dataclass(frozen=True)
class _Const:
    value: bool


@dataclass(frozen=True)
class _Var:
    name: str


@dataclass(frozen=True)
class _Not:
    operand: _MarkExpr


@dataclass(frozen=True)
class _And:
    terms: tuple[_MarkExpr, ...]


@dataclass(frozen=True)
class _Or:
    terms: tuple[_MarkExpr, ...]


_MarkExpr: TypeAlias = _Const | _Var | _Not | _And | _Or


def _parse_markexpr(markexpr: str) -> _MarkExpr | None:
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
        return None
    idx = 0

    def parse_or(depth: int) -> _MarkExpr:
        nonlocal idx
        terms = [parse_and(depth)]
        while idx < len(tokens) and tokens[idx] == "or":
            idx += 1
            terms.append(parse_and(depth))
        return terms[0] if len(terms) == 1 else _Or(tuple(terms))

    def parse_and(depth: int) -> _MarkExpr:
        nonlocal idx
        terms = [parse_not(depth)]
        while idx < len(tokens) and tokens[idx] == "and":
            idx += 1
            terms.append(parse_not(depth))
        return terms[0] if len(terms) == 1 else _And(tuple(terms))

    def parse_not(depth: int) -> _MarkExpr:
        nonlocal idx
        if depth > _MAX_MARK_DEPTH:
            raise ValueError("marker expression nested too deeply")
        if idx < len(tokens) and tokens[idx] == "not":
            idx += 1
            return _Not(parse_not(depth + 1))
        if idx < len(tokens) and tokens[idx] == "(":
            idx += 1
            expr = parse_or(depth + 1)
            if idx >= len(tokens) or tokens[idx] != ")":
                raise ValueError("unclosed paren")
            idx += 1
            return expr
        if idx >= len(tokens) or tokens[idx] in {")", "and", "or"}:
            raise ValueError("unexpected token")
        name = tokens[idx]
        idx += 1
        return _Var(name)

    try:
        expr = parse_or(0)
    except (ValueError, RecursionError):
        return None
    return expr if idx == len(tokens) else None


def _eval_ast(expr: _MarkExpr, active: set[str]) -> bool:
    if isinstance(expr, _Const):
        return expr.value
    if isinstance(expr, _Var):
        return expr.name in active
    if isinstance(expr, _Not):
        return not _eval_ast(expr.operand, active)
    if isinstance(expr, _And):
        return all(_eval_ast(term, active) for term in expr.terms)
    return any(_eval_ast(term, active) for term in expr.terms)


def _eval_markexpr(markexpr: str, active: set[str]) -> bool | None:
    if not markexpr.strip():
        return False
    expr = _parse_markexpr(markexpr)
    if expr is None:
        return None
    try:
        return _eval_ast(expr, active)
    except (ValueError, RecursionError):
        return None


def _has_positive_var(expr: _MarkExpr, target: str, *, negated: bool = False) -> bool:
    if isinstance(expr, _Var):
        return expr.name == target and not negated
    if isinstance(expr, _Not):
        return _has_positive_var(expr.operand, target, negated=not negated)
    if isinstance(expr, (_And, _Or)):
        return any(_has_positive_var(term, target, negated=negated) for term in expr.terms)
    return False


def _substitute(expr: _MarkExpr, name: str, value: bool) -> _MarkExpr:
    if isinstance(expr, _Const):
        return expr
    if isinstance(expr, _Var):
        return _Const(value) if expr.name == name else expr
    if isinstance(expr, _Not):
        inner = _substitute(expr.operand, name, value)
        if isinstance(inner, _Const):
            return _Const(not inner.value)
        return _Not(inner)
    if isinstance(expr, _And):
        kept: list[_MarkExpr] = []
        for term in expr.terms:
            sub = _substitute(term, name, value)
            if isinstance(sub, _Const):
                if not sub.value:
                    return _Const(False)
                continue
            kept.append(sub)
        if not kept:
            return _Const(True)
        return kept[0] if len(kept) == 1 else _And(tuple(kept))
    kept = []
    for term in expr.terms:
        sub = _substitute(term, name, value)
        if isinstance(sub, _Const):
            if sub.value:
                return _Const(True)
            continue
        kept.append(sub)
    if not kept:
        return _Const(False)
    return kept[0] if len(kept) == 1 else _Or(tuple(kept))


def _var_polarities(expr: _MarkExpr) -> tuple[set[str], set[str]]:
    positive: set[str] = set()
    negative: set[str] = set()

    def walk(node: _MarkExpr, negated: bool) -> None:
        if isinstance(node, _Var):
            (negative if negated else positive).add(node.name)
        elif isinstance(node, _Not):
            walk(node.operand, not negated)
        elif isinstance(node, (_And, _Or)):
            for term in node.terms:
                walk(term, negated)

    walk(expr, False)
    return positive, negative


def _is_satisfiable(expr: _MarkExpr) -> bool:
    while not isinstance(expr, _Const):
        positive, negative = _var_polarities(expr)
        pure_positive = positive - negative
        pure_negative = negative - positive
        if not pure_positive and not pure_negative:
            break
        for name in sorted(pure_positive):
            expr = _substitute(expr, name, True)
            if isinstance(expr, _Const):
                return expr.value
        for name in sorted(pure_negative):
            expr = _substitute(expr, name, False)
            if isinstance(expr, _Const):
                return expr.value
    if isinstance(expr, _Const):
        return expr.value
    positive, negative = _var_polarities(expr)
    variables = sorted(positive | negative)
    if len(variables) <= _MAX_EXACT_SAT_VARS:
        for mask in range(1 << len(variables)):
            active = {name for bit, name in enumerate(variables) if mask & (1 << bit)}
            if _eval_ast(expr, active):
                return True
        return False
    return _eval_ast(expr, set(variables)) or _eval_ast(expr, set())


def _browser_selected_by_marker(markexpr: str) -> bool:
    if not markexpr:
        return False
    expr = _parse_markexpr(markexpr)
    if expr is None:
        return False
    if not _has_positive_var(expr, "browser"):
        return False
    when_true = _substitute(expr, "browser", True)
    when_false = _substitute(expr, "browser", False)
    if when_true == when_false:
        return False
    not_when_false = (
        _Const(not when_false.value) if isinstance(when_false, _Const) else _Not(when_false)
    )
    if isinstance(when_true, _Const):
        diff: _MarkExpr = not_when_false if when_true.value else _Const(False)
    elif isinstance(not_when_false, _Const):
        diff = when_true if not_when_false.value else _Const(False)
    else:
        diff = _And((when_true, not_when_false))
    return _is_satisfiable(diff)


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
        if item.get_closest_marker("browser") is not None:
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
def regrid_server() -> Iterator[FakeRegrid]:
    """Start a local verified-HTTPS fake Regrid server for E2E tests."""
    from e2e_support import start_regrid_server

    server = start_regrid_server()
    try:
        yield server
    finally:
        server.close()
