"""Capture SDK and CLI requests against a bounded sequence of mock responses."""

from collections.abc import Sequence

import httpx
import pytest

from regrid import RegridClient, cli


def _usage_summary(results: int | None, **fields: object) -> dict:
    return {"usage": {"cycle_usage": {"results": results}, **fields}}


def usage(results: int | None, *, begin: int = 1, end: int | None = None) -> dict:
    return _usage_summary(
        results, cycle_dates={"begin": begin, "end": begin + 1 if end is None else end}
    )


# Keep the dates equal when testing missing counters. A cycle change alone
# would make the results incomparable even if both counters were present.
NO_COUNTERS = {"usage": {"cycle_dates": {"begin": 1, "end": 2}}}
INCOMPARABLE_USAGE = [
    pytest.param({"usage": {}}, {"usage": {}}, id="empty-summaries"),
    pytest.param(_usage_summary(23), usage(26), id="undated-baseline"),
    pytest.param(usage(23), _usage_summary(26), id="undated-final"),
    pytest.param(_usage_summary(23), _usage_summary(26), id="undated-both"),
    *[
        pytest.param(
            _usage_summary(23, cycle_dates=dates),
            _usage_summary(26, cycle_dates=dates),
            id=case,
        )
        for case, dates in [
            ("null-dates", None),
            ("empty-dates", {}),
            ("missing-begin", {"end": 2}),
            ("missing-end", {"begin": 1}),
        ]
    ],
    pytest.param(NO_COUNTERS, usage(26), id="missing-baseline"),
    pytest.param(usage(23), NO_COUNTERS, id="missing-final"),
    pytest.param(usage(None), usage(26), id="null-baseline-results"),
    pytest.param(usage(23), usage(None), id="null-final-results"),
    pytest.param(usage(23), usage(1, begin=3), id="new-cycle"),
    # A new cycle can already have more results than the old one.
    pytest.param(usage(23), usage(26, begin=3), id="new-cycle-increasing"),
    pytest.param(usage(23, begin=1, end=3), usage(26, begin=2, end=3), id="only-begin-changed"),
    pytest.param(usage(23, begin=1, end=3), usage(26, begin=1, end=4), id="only-end-changed"),
]


def response_transport(
    bodies: Sequence[object], *, seen: list[httpx.Request] | None = None
) -> httpx.MockTransport:
    requests = seen if seen is not None else []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) > len(bodies):
            pytest.fail(f"Unexpected request #{len(requests)} to {request.url.path}")
        body = bodies[len(requests) - 1]
        return body if isinstance(body, httpx.Response) else httpx.Response(200, json=body)

    return httpx.MockTransport(handle)


def install_bodies(
    monkeypatch: pytest.MonkeyPatch, bodies: Sequence[object]
) -> list[httpx.Request]:
    seen: list[httpx.Request] = []
    transport = response_transport(bodies, seen=seen)
    monkeypatch.setenv("REGRID_TOKEN", "secret")
    monkeypatch.setattr(cli, "RegridClient", lambda **kw: RegridClient(**kw, transport=transport))
    return seen
