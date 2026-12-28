"""Unit tests for conftest.py marker expression parsing and browser test selection."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import conftest
import pytest


@pytest.mark.parametrize(
    "markexpr",
    [
        "browser",
        "browser and not slow",
        "e2e or browser",
        "not (not browser)",
        "browser or not e2e",
        "browser and slow",
        "browser or foo-bar",
        "not (e2e or not browser)",
        "browser and not v1.2",
        "ns:tag or browser",
        "browser and foo-bar and v1.2 and ns:tag",
        "not(not(browser))",
        "(browser and not slow) or (slow and not browser)",
        "browser and " + " and ".join(f"v{i}" for i in range(12)),
        "browser and not v0 and " + " and ".join(f"v{i}" for i in range(1, 12)),
        "browser and v0 and (not v0 or not v1) and not v1 and "
        + " and ".join(f"v{i}" for i in range(2, 12)),
    ],
)
def test_browser_selected_by_marker_true(markexpr: str) -> None:
    assert conftest._browser_selected_by_marker(markexpr) is True


@pytest.mark.parametrize(
    "markexpr",
    [
        "",
        "   ",
        "not e2e",
        "not browser",
        "e2e",
        "not (e2e and browser)",
        "e2e and not browser",
        "browser and not browser",
        "browser and (e2e and not e2e)",
        "not (browser and slow) and not slow",
        "e2e or (browser and not browser)",
        "not e2e and (browser or not browser)",
        "not e2e or (browser and not browser)",
        "((a or b) and browser) or (not browser and (b or a))",
        "browser-test",
        "not-browser",
        "browser.v1",
        "ns:browser",
        "browser and not browser and " + " and ".join(f"v{i}" for i in range(12)),
        "(v0 and not v0) and browser and " + " and ".join(f"v{i}" for i in range(1, 12)),
        # Malformed / excessive nesting
        "browser and",
        "(browser",
        "browser)",
        "()",
        "and browser",
        "browser e2e",
        "not",
        "browser && e2e",
        "browser, e2e",
        "-browser",
        ".browser",
        ":browser",
        "(" * 1500 + "browser" + ")" * 1500,
        "not " * 1500 + "browser",
    ],
)
def test_browser_selected_by_marker_false(markexpr: str) -> None:
    assert conftest._browser_selected_by_marker(markexpr) is False


@pytest.mark.parametrize(
    ("markexpr", "active", "expected"),
    [
        ("", set(), None),
        ("   ", {"browser"}, None),
        ("foo-bar", {"foo-bar"}, True),
        ("foo-bar", {"foo"}, False),
        ("v1.2 and ns:tag", {"v1.2", "ns:tag"}, True),
        ("v1.2 and ns:tag", {"v1.2"}, False),
        ("not-slow or foo:and", {"not-slow"}, True),
        ("not-slow or foo:and", {"foo:and"}, True),
        ("not-slow or foo:and", set(), False),
        ("a or b and c", {"a"}, True),
        ("a or b and c", {"b"}, False),
        ("(a or b) and c", {"a"}, False),
        ("(a or b) and c", {"a", "c"}, True),
        ("browser and", {"browser"}, None),
        ("(browser", {"browser"}, None),
        ("browser!", {"browser"}, None),
        ("(" * 1500 + "browser" + ")" * 1500, {"browser"}, None),
    ],
)
def test_parse_markexpr_and_eval_ast(
    markexpr: str, active: set[str], expected: bool | None
) -> None:
    expr = conftest._parse_markexpr(markexpr)
    if expected is None:
        assert expr is None
    else:
        assert expr is not None
        assert conftest._eval_ast(expr, active) is expected


def test_parse_markexpr_catches_recursion_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args: Any, **_kwargs: Any) -> Any:
        raise RecursionError("simulated stack overflow")

    monkeypatch.setattr(conftest, "_Var", boom)
    assert conftest._parse_markexpr("browser") is None
    assert conftest._browser_selected_by_marker("browser") is False


@dataclass
class _FakeConfig:
    markexpr: str = ""
    args: list[str] = field(default_factory=lambda: ["tests"])

    def getoption(self, name: str, default: Any = None) -> Any:
        if name == "-m":
            return self.markexpr
        return default


@dataclass
class _FakeItem:
    has_browser_marker: bool = False
    keywords: dict[str, Any] = field(default_factory=dict)
    markers: list[Any] = field(default_factory=list)

    def get_closest_marker(self, name: str) -> Any:
        return pytest.mark.browser if self.has_browser_marker and name == "browser" else None

    def add_marker(self, marker: Any) -> None:
        self.markers.append(marker)


@pytest.mark.parametrize(
    ("markexpr", "args", "expect_skip"),
    [
        ("", ["tests"], True),
        ("not e2e", ["tests"], True),
        ("not (e2e and browser)", ["tests"], True),
        ("browser and not browser", ["tests"], True),
        ("(" * 1500 + "browser" + ")" * 1500, ["tests"], True),
        ("browser", ["tests"], False),
        ("browser and slow", ["tests"], False),
        ("browser or not e2e", ["tests"], False),
        ("browser or foo-bar", ["tests"], False),
        ("not (e2e or not browser)", ["tests"], False),
        ("", ["tests/test_map_browser.py"], False),
        ("", ["tests/test_map_browser.py::test_browser_single_parcel_with_neighbours"], False),
        ("not e2e", ["tests/test_map_browser.py"], False),
    ],
)
def test_pytest_collection_modifyitems_browser_gating(
    markexpr: str, args: list[str], expect_skip: bool
) -> None:
    browser_item = _FakeItem(has_browser_marker=True, keywords={"browser": True})
    keyword_only_item = _FakeItem(has_browser_marker=False, keywords={"browser": True})
    ordinary_item = _FakeItem(has_browser_marker=False, keywords={"unit": True})
    config: Any = _FakeConfig(markexpr=markexpr, args=args)

    conftest.pytest_collection_modifyitems(
        config,
        [browser_item, keyword_only_item, ordinary_item],  # type: ignore[list-item]
    )

    assert ordinary_item.markers == []
    assert keyword_only_item.markers == []
    if expect_skip:
        assert len(browser_item.markers) == 1
        assert browser_item.markers[0].name == "skip"
    else:
        assert browser_item.markers == []


def test_browser_marker_batches_independent_terms(monkeypatch):
    visits = 0
    substitute = conftest._substitute

    def counted(*args):
        nonlocal visits
        visits += 1
        return substitute(*args)

    monkeypatch.setattr(conftest, "_substitute", counted)
    terms = [f"v{i}" if i % 2 else f"not v{i}" for i in range(128)]
    assert conftest._browser_selected_by_marker("browser and " + " and ".join(terms))
    assert visits < 8 * len(terms)
