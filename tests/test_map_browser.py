"""Opt-in Playwright headless-browser QA tests for rendered offline parcel HTML maps."""

import base64
import copy
import hashlib
import struct
import threading
import zlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from map_fixtures import expected_sqft, feature, good_feature, square, write_response

from regrid.offline import map as parcel_map

pytestmark = pytest.mark.browser

LEAFLET_DIR = Path(__file__).resolve().parent / "fixtures/leaflet-1.9.4"
TILE_PREFIX = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/"
ESRI_ATTRIBUTION = (
    "Tiles © Esri — Source: Esri, Maxar, Earthstar Geographics, and the GIS User Community"
)
_ASSET_CONTENT_TYPES = {
    ".css": "text/css",
    ".js": "application/javascript",
    ".png": "image/png",
}


def _png_1x1() -> bytes:
    """Return a minimal valid 1x1 RGBA PNG for synthetic tile responses."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        crc = zlib.crc32(body) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + body + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
    idat = zlib.compress(b"\x00\x00\x00\x00\xff")
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _sri_sha256(path: Path) -> str:
    digest = hashlib.sha256(path.read_bytes()).digest()
    return f"sha256-{base64.b64encode(digest).decode('ascii')}"


def _neighbour(
    geometry: dict[str, Any],
    *,
    uuid_suffix: str,
    headline: str,
    path: str,
    **fields: Any,
) -> dict[str, Any]:
    item = feature(geometry, **fields)
    item["properties"]["headline"] = headline
    item["properties"]["path"] = path
    item["properties"]["ll_uuid"] = f"00000000-0000-4000-8000-{uuid_suffix}"
    return item


@dataclass
class BrowserSession:
    page: Any
    base_url: str
    external_urls: list[str] = field(default_factory=list)
    unexpected_urls: list[str] = field(default_factory=list)
    console_errors: list[str] = field(default_factory=list)
    page_errors: list[str] = field(default_factory=list)
    request_failures: list[str] = field(default_factory=list)
    http_errors: list[str] = field(default_factory=list)

    def assert_clean(self) -> None:
        assert self.unexpected_urls == [], f"Unexpected external requests: {self.unexpected_urls}"
        assert self.request_failures == [], f"Failed network requests: {self.request_failures}"
        assert self.http_errors == [], f"HTTP error responses: {self.http_errors}"
        assert self.page_errors == [], f"Uncaught page errors: {self.page_errors}"
        assert self.console_errors == [], f"Browser console errors: {self.console_errors}"
        for url in self.external_urls:
            assert url.startswith(parcel_map.LEAFLET_BASE) or url.startswith(TILE_PREFIX)


def _make_route_handler(
    server_url: str,
    *,
    live_cdn: bool,
    external_urls: list[str],
    unexpected_urls: list[str],
) -> Callable[[Any], None]:
    server_origin = urlsplit(server_url)
    leaflet_root = LEAFLET_DIR.resolve()
    png_bytes = _png_1x1()

    def handle(route: Any) -> None:
        url = route.request.url
        parsed = urlsplit(url)
        if (
            parsed.scheme == server_origin.scheme
            and parsed.hostname == server_origin.hostname
            and parsed.port == server_origin.port
        ):
            route.continue_()
            return

        external_urls.append(url)
        if url.startswith(parcel_map.LEAFLET_BASE) and not parsed.query and not parsed.fragment:
            if live_cdn:
                route.continue_()
                return
            rel = url.removeprefix(parcel_map.LEAFLET_BASE)
            rel_path = Path(rel)
            if ".." not in rel_path.parts:
                asset = (leaflet_root / rel_path).resolve()
                content_type = _ASSET_CONTENT_TYPES.get(asset.suffix)
                if asset.is_relative_to(leaflet_root) and asset.is_file() and content_type:
                    route.fulfill(
                        status=200,
                        content_type=content_type,
                        headers={"Access-Control-Allow-Origin": "*"},
                        body=asset.read_bytes(),
                    )
                    return

        if url.startswith(TILE_PREFIX) and not parsed.query and not parsed.fragment:
            if live_cdn:
                route.continue_()
                return
            route.fulfill(status=200, content_type="image/png", body=png_bytes)
            return

        unexpected_urls.append(url)
        route.abort()

    return handle


@pytest.fixture(scope="session")
def live_cdn(request: pytest.FixtureRequest) -> bool:
    return bool(request.config.getoption("--live-cdn"))


@pytest.fixture(scope="session")
def browser() -> Iterator[Any]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.fail(
            "Playwright is not installed; run: "
            "uv sync --group dev --group browser && .venv/bin/playwright install chromium"
        )

    with sync_playwright() as p:
        try:
            instance = p.chromium.launch(headless=True)
        except Exception as exc:
            if "executable doesn't exist" not in str(exc).lower():
                raise
            try:
                instance = p.chromium.launch(headless=True, channel="chrome")
            except Exception as fallback_exc:
                pytest.fail(
                    "Playwright Chromium browser is not installed and system Chrome fallback "
                    f"failed ({fallback_exc}); run: .venv/bin/playwright install chromium"
                )
        try:
            yield instance
        finally:
            instance.close()


@pytest.fixture
def map_server(tmp_path: Path) -> Iterator[tuple[str, Path]]:
    root = tmp_path.resolve()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_GET(self) -> None:
            req_path = urlsplit(self.path).path
            if req_path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return
            rel = req_path.lstrip("/")
            if not rel:
                self.send_error(404)
                return
            target = (root / rel).resolve()
            if not target.is_relative_to(root) or not target.is_file():
                self.send_error(404)
                return
            content_type = (
                "text/html; charset=utf-8"
                if target.suffix == ".html"
                else "application/octet-stream"
            )
            body = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", root
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def open_map(
    browser: Any,
    map_server: tuple[str, Path],
    live_cdn: bool,
) -> Iterator[Callable[..., BrowserSession]]:
    base_url, _ = map_server
    contexts: list[Any] = []

    def _open(
        filename: str,
        *,
        wait_for_map: bool = True,
        force_offline: bool = False,
    ) -> BrowserSession:
        context = browser.new_context(viewport={"width": 1280, "height": 720})
        contexts.append(context)
        page = context.new_page()
        session = BrowserSession(page=page, base_url=base_url)

        page.on("pageerror", lambda exc: session.page_errors.append(str(exc)))
        page.on(
            "console",
            lambda msg: session.console_errors.append(msg.text) if msg.type == "error" else None,
        )
        page.on(
            "requestfailed",
            lambda req: session.request_failures.append(f"{req.url}: {req.failure}"),
        )

        def _on_response(resp: Any) -> None:
            resp_url = resp.url
            if resp.status >= 400:
                session.http_errors.append(f"{resp.status} {resp_url}")
            if not resp_url.startswith(f"{base_url}/") and not (
                resp_url.startswith(parcel_map.LEAFLET_BASE) or resp_url.startswith(TILE_PREFIX)
            ):
                session.unexpected_urls.append(resp_url)

        page.on("response", _on_response)
        page.route(
            "**/*",
            _make_route_handler(
                base_url,
                live_cdn=False if force_offline else live_cdn,
                external_urls=session.external_urls,
                unexpected_urls=session.unexpected_urls,
            ),
        )

        page.goto(f"{base_url}/{filename}", wait_until="load")
        if wait_for_map:
            page.wait_for_selector("#map.leaflet-container")
            page.wait_for_function(
                """() => {
                    const tiles = Array.from(
                        document.querySelectorAll('.leaflet-tile-pane img.leaflet-tile')
                    );
                    return tiles.length > 0
                        && tiles.every(img => img.complete && img.naturalWidth > 0);
                }"""
            )
        return session

    try:
        yield _open
    finally:
        errors: list[Exception] = []
        for context in contexts:
            try:
                context.unroute_all(behavior="ignoreErrors")
            except Exception as exc:  # pragma: no cover - teardown guard
                errors.append(exc)
            try:
                context.close()
            except Exception as exc:  # pragma: no cover - teardown guard
                errors.append(exc)
        if errors:
            raise errors[0]


def test_browser_single_parcel_with_neighbours(
    tmp_path: Path, open_map: Callable[..., BrowserSession]
) -> None:
    subject = good_feature(
        owner="Example Owner LLC",
        parcelnumb="09-00101",
        ll_last_refresh="2025-02-15",
        ll_gisacre=2.45,
    )
    n1 = _neighbour(
        square(lon=-75.0285, lat=39.9),
        uuid_suffix="000000000002",
        headline="14 Example Ave",
        path="/us/nj/camden/haddonfield/2",
        owner="East Neighbour LLC",
        parcelnumb="09-00102",
    )
    n2 = _neighbour(
        square(lon=-75.0285, lat=39.8985),
        uuid_suffix="000000000003",
        headline="16 Example Ave",
        path="/us/nj/camden/haddonfield/3",
        owner="South Neighbour LLC",
        parcelnumb="09-00103",
    )
    response = write_response(tmp_path / "r.json", subject)
    neighbours = write_response(tmp_path / "n.json", n1, copy.deepcopy(subject), n2)
    output = tmp_path / "single.html"
    summary = parcel_map.render(
        response,
        output,
        retrieved_at="2026-04-01T12:00:00Z",
        neighbours_path=neighbours,
    )
    assert summary["features"] == 1
    assert summary["neighbours"] == 2

    session = open_map("single.html")
    page = session.page

    assert page.locator("#map.leaflet-container").count() == 1
    tiles = page.evaluate(
        """() => Array.from(
            document.querySelectorAll('.leaflet-tile-pane img.leaflet-tile')
        ).map(img => ({ complete: img.complete, naturalWidth: img.naturalWidth }))"""
    )
    assert len(tiles) > 0
    assert all(tile["complete"] and tile["naturalWidth"] > 0 for tile in tiles)

    paths = page.evaluate(
        """() => Array.from(
            document.querySelectorAll('.leaflet-overlay-pane svg path.leaflet-interactive')
        ).map(el => ({
            stroke: el.getAttribute('stroke'),
            weight: el.getAttribute('stroke-width'),
        }))"""
    )
    assert len(paths) == 3
    assert paths.count({"stroke": "#ffeb3b", "weight": "3"}) == 1
    assert paths.count({"stroke": "#ffffff", "weight": "1"}) == 2

    assert page.locator("#panel h2").inner_text() == "12 Example Ave"
    facts = page.evaluate(
        """() => {
            const dts = Array.from(document.querySelectorAll('#panel dl dt'))
                .map(node => node.textContent);
            const dds = Array.from(document.querySelectorAll('#panel dl dd'))
                .map(node => node.textContent);
            return dts.map((dt, i) => [dt, dds[i]]);
        }"""
    )
    assert facts == [
        ["Headline", "12 Example Ave"],
        ["Owner", "Example Owner LLC"],
        ["Parcel number", "09-00101"],
        ["Path", "/us/nj/camden/haddonfield/1"],
        ["Last refreshed", "2025-02-15"],
        ["GIS acres", "2.45"],
        ["Retrieved", "2026-04-01T12:00:00Z"],
    ]

    attribution = page.locator(".leaflet-control-attribution").inner_text()
    assert ESRI_ATTRIBUTION in attribution
    assert page.locator("footer").inner_text() == parcel_map.FOOTER

    page.locator('.leaflet-overlay-pane svg path.leaflet-interactive[stroke="#ffeb3b"]').click()
    popup = page.locator(".leaflet-popup-content")
    popup.wait_for(state="visible")
    popup_text = popup.inner_text()
    assert "12 Example Ave" in popup_text
    assert "Example Owner LLC" in popup_text
    assert "09-00101" in popup_text

    session.assert_clean()


def test_browser_all_candidates_mode(
    tmp_path: Path, open_map: Callable[..., BrowserSession]
) -> None:
    first = good_feature(owner="Candidate One LLC", parcelnumb="09-00201")
    first["properties"]["headline"] = "100 First St"
    second = _neighbour(
        square(lon=-75.028, lat=39.9),
        uuid_suffix="000000000002",
        headline="200 Second St",
        path="/us/nj/camden/haddonfield/2",
        owner="Candidate Two LLC",
        parcelnumb="09-00202",
        ll_gissqft=expected_sqft(-75.028, 39.9),
    )
    response = write_response(tmp_path / "r.json", first, second)
    parcel_map.render(response, tmp_path / "candidates.html", all_candidates=True)

    session = open_map("candidates.html")
    page = session.page

    headings = page.locator("#panel h2").all_inner_texts()
    assert headings == ["Candidate 1: 100 First St", "Candidate 2: 200 Second St"]

    paths = page.evaluate(
        """() => Array.from(
            document.querySelectorAll('.leaflet-overlay-pane svg path.leaflet-interactive')
        ).map(el => ({
            stroke: el.getAttribute('stroke'),
            weight: el.getAttribute('stroke-width'),
        }))"""
    )
    assert paths == [
        {"stroke": parcel_map.COLORS[0], "weight": "3"},
        {"stroke": parcel_map.COLORS[1], "weight": "3"},
    ]
    session.assert_clean()


def test_browser_null_geometry_fallback_and_area_mismatch_banner(
    tmp_path: Path, open_map: Callable[..., BrowserSession]
) -> None:
    null_geom = feature(None, lat="39.9005", lon="-75.0295", owner="Point Only Owner")
    parcel_map.render(
        write_response(tmp_path / "null.json", null_geom),
        tmp_path / "null_geom.html",
    )
    null_session = open_map("null_geom.html")
    null_page = null_session.page
    marker = null_page.locator(".leaflet-marker-icon")
    marker.wait_for(state="visible")
    assert marker.count() == 1
    null_page.wait_for_function(
        """() => {
            const img = document.querySelector('.leaflet-marker-icon');
            return Boolean(img && img.complete && img.naturalWidth > 0);
        }"""
    )
    assert null_page.locator("#banners .banner").inner_text() == parcel_map.NO_BOUNDARY
    assert null_page.locator(".leaflet-overlay-pane svg path.leaflet-interactive").count() == 0
    null_session.assert_clean()

    mismatch = good_feature(owner="Mismatch Owner", ll_gissqft=1.0)
    parcel_map.render(
        write_response(tmp_path / "mismatch.json", mismatch),
        tmp_path / "mismatch.html",
    )
    mismatch_session = open_map("mismatch.html")
    mismatch_page = mismatch_session.page
    alert = mismatch_page.locator('.banner[role="alert"]')
    assert alert.count() == 1
    assert "area mismatch" in alert.inner_text()
    mismatch_session.assert_clean()


def test_browser_adversarial_xss_payloads_neutralized(
    tmp_path: Path, open_map: Callable[..., BrowserSession]
) -> None:
    payload_img = '</script><img src=x onerror="window.__xss=1">"\''
    payload_svg = '<svg onload="window.__xss=2">'

    subject = good_feature(owner=payload_svg, parcelnumb=payload_img)
    subject["properties"]["headline"] = f"12 {payload_img}"
    subject["properties"]["path"] = f"/us/nj/camden/{payload_svg}"

    nbr = _neighbour(
        square(lon=-75.0285, lat=39.9),
        uuid_suffix="000000000002",
        headline=f"14 {payload_svg}",
        path=f"/us/nj/camden/{payload_img}",
        owner=payload_img,
        parcelnumb=payload_svg,
    )
    parcel_map.render(
        write_response(tmp_path / "r.json", subject),
        tmp_path / "xss.html",
        neighbours_path=write_response(tmp_path / "n.json", nbr),
    )

    session = open_map("xss.html")
    page = session.page

    assert page.evaluate("() => window.__xss === undefined") is True
    assert page.locator("#panel img, #panel svg").count() == 0
    panel_text = page.locator("#panel").inner_text()
    assert payload_img in panel_text
    assert payload_svg in panel_text

    page.locator('.leaflet-overlay-pane svg path.leaflet-interactive[stroke="#ffeb3b"]').click()
    popup = page.locator(".leaflet-popup-content")
    popup.wait_for(state="visible")
    assert page.locator(".leaflet-popup-content img, .leaflet-popup-content svg").count() == 0
    subject_popup_text = popup.inner_text()
    assert payload_img in subject_popup_text
    assert payload_svg in subject_popup_text

    page.locator(".leaflet-popup-close-button").click()
    popup.wait_for(state="detached")

    page.locator('.leaflet-overlay-pane svg path.leaflet-interactive[stroke="#ffffff"]').click()
    popup.wait_for(state="visible")
    assert page.locator(".leaflet-popup-content img, .leaflet-popup-content svg").count() == 0
    neighbour_popup_text = popup.inner_text()
    assert payload_img in neighbour_popup_text
    assert payload_svg in neighbour_popup_text

    assert page.evaluate("() => window.__xss === undefined") is True
    session.assert_clean()


def test_browser_vendored_leaflet_sri_matches_map_constants(
    tmp_path: Path, open_map: Callable[..., BrowserSession]
) -> None:
    assert _sri_sha256(LEAFLET_DIR / "leaflet.css") == parcel_map.LEAFLET_CSS_SRI
    assert _sri_sha256(LEAFLET_DIR / "leaflet.js") == parcel_map.LEAFLET_JS_SRI

    valid_html = tmp_path / "valid.html"
    parcel_map.render(write_response(tmp_path / "r.json", good_feature()), valid_html)
    rendered = valid_html.read_text(encoding="utf-8")
    bad_sri = "sha256-" + base64.b64encode(b"\x00" * 32).decode("ascii")

    tampered_js = tmp_path / "tampered_js.html"
    assert parcel_map.LEAFLET_JS_SRI in rendered
    tampered_js.write_text(
        rendered.replace(parcel_map.LEAFLET_JS_SRI, bad_sri, 1),
        encoding="utf-8",
    )
    js_session = open_map("tampered_js.html", wait_for_map=False, force_offline=True)
    assert js_session.unexpected_urls == []
    assert js_session.page.locator("#map.leaflet-container").count() == 0
    assert any(
        "integrity" in msg.lower() or "digest" in msg.lower() for msg in js_session.console_errors
    )
    assert any("L is not defined" in err for err in js_session.page_errors)

    tampered_css = tmp_path / "tampered_css.html"
    assert parcel_map.LEAFLET_CSS_SRI in rendered
    tampered_css.write_text(
        rendered.replace(parcel_map.LEAFLET_CSS_SRI, bad_sri, 1),
        encoding="utf-8",
    )
    css_session = open_map("tampered_css.html", wait_for_map=False, force_offline=True)
    assert css_session.unexpected_urls == []
    assert css_session.page_errors == []
    assert parcel_map.LEAFLET_BASE + "leaflet.css" in css_session.external_urls
    assert any(
        "integrity" in msg.lower() or "digest" in msg.lower() for msg in css_session.console_errors
    )
    loaded_hrefs = css_session.page.evaluate(
        "() => Array.from(document.styleSheets).map(sheet => sheet.href).filter(Boolean)"
    )
    assert loaded_hrefs == []
