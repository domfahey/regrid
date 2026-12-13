"""Capture SDK and CLI requests against a bounded sequence of mock responses."""

from collections.abc import Sequence

import httpx
import pytest

from regrid import RegridClient, cli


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
