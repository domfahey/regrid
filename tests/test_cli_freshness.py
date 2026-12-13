import errno
import json
import os
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from regrid import cli
from regrid.client import RegridClient
from regrid.offline import freshness

COLLECTION = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "properties": {
                "path": "/us/nj/camden",
                "county": "Camden",
                "state": "NJ",
                "last_refresh": "2026-09-01",
                "assessor_data_date": "2026-08-15",
                "usps_data_date": None,
            },
        }
    ],
}
# The real /verse body wraps the collection under a top-level "verse" key.
VERSE = {"verse": COLLECTION}


def _install(monkeypatch, handler):
    seen = []

    def handle(request):
        seen.append(request)
        return handler(request)

    monkeypatch.setenv("REGRID_TOKEN", "secret")
    monkeypatch.setattr(
        cli, "RegridClient", lambda **kw: RegridClient(**kw, transport=httpx.MockTransport(handle))
    )
    return seen


@pytest.fixture
def verse_server(monkeypatch):
    return _install(monkeypatch, lambda request: httpx.Response(200, json=VERSE))


@pytest.mark.parametrize("hard_links", [True, False])
def test_freshness_caches_and_reuses(tmp_path, verse_server, capsys, monkeypatch, hard_links):
    def unsupported(*args):
        raise OSError(errno.ENOTSUP, "no hard links")

    if not hard_links:
        monkeypatch.setattr(os, "link", unsupported)
    cache = tmp_path / "verse.json"
    assert cli.main(["freshness", "--path", "/us/nj/camden", "--cache", str(cache)]) == 0
    first = capsys.readouterr()
    out = json.loads(first.out)
    assert "requests made: 1" in first.err and out["cache"] == "miss"
    assert out["last_refresh"] == "2026-09-01" and out["verse_retrieved_at"]
    assert verse_server[0].url.path == "/api/v2/verse"
    assert dict(verse_server[0].url.params)["return_geometry"] == "false"
    assert cli.main(["freshness", "--path", "/us/nj/camden/x/1", "--cache", str(cache)]) == 0
    second = capsys.readouterr()
    assert "requests made: 0" in second.err and len(verse_server) == 1
    assert json.loads(second.out)["cache"] == "hit"
    assert "secret" not in cache.read_text()


def test_refresh_forces_request(tmp_path, verse_server, capsys):
    cache = tmp_path / "verse.json"
    args = ["freshness", "--path", "/us/nj/camden", "--cache", str(cache)]
    assert cli.main(args) == 0
    first = json.loads(capsys.readouterr().out)
    assert cli.main([*args, "--refresh"]) == 0
    second = json.loads(capsys.readouterr().out)
    assert len(verse_server) == 2
    assert first["cache"] == "miss" and second["cache"] == "miss"


@pytest.mark.parametrize(
    "response",
    [
        {**COLLECTION, "verse": None},
        {**COLLECTION["features"][0], "features": None},
    ],
    ids=["null-wrapper", "null-sibling"],
)
def test_bare_responses_with_null_optional_fields_hit_and_refresh(
    tmp_path, monkeypatch, capsys, response
):
    cache = tmp_path / "verse.json"
    cache.write_text(
        json.dumps({"retrieved_at": _aged(1), "base_url": DEFAULT_BASE, "response": response})
    )
    seen = _install(monkeypatch, lambda request: httpx.Response(200, json=response))
    args = ["freshness", "--path", "/us/nj/camden", "--cache", str(cache)]

    for _ in range(2):
        assert cli.main(args) == 0
        hit = capsys.readouterr()
        assert json.loads(hit.out)["cache"] == "hit"
        assert hit.err == "regrid: requests made: 0\n" and seen == []

    assert cli.main([*args, "--refresh"]) == 0
    refreshed = capsys.readouterr()
    result = json.loads(refreshed.out)
    assert result["cache"] == "miss" and result["last_refresh"] == "2026-09-01"
    assert refreshed.err == "regrid: requests made: 1\n" and len(seen) == 1
    assert freshness.read_cache(cache)[1] == response
    assert cli.main(args) == 0
    assert json.loads(capsys.readouterr().out)["cache"] == "hit" and len(seen) == 1


def test_unknown_county_exits_1_without_retry(tmp_path, verse_server, capsys):
    cache = tmp_path / "verse.json"
    args = ["freshness", "--path", "/us/nj/nowhere", "--cache", str(cache)]
    assert cli.main(args) == 1
    captured = capsys.readouterr()
    assert len(verse_server) == 1 and "requests made: 1" in captured.err
    assert "/us/nj/nowhere" in captured.err and captured.out == ""
    # A cached unknown county is reported without another request.
    assert cli.main(args) == 1
    assert len(verse_server) == 1
    err = capsys.readouterr().err
    assert "requests made: 0" in err and "use --refresh" in err


def test_bad_path_makes_no_request(tmp_path, verse_server, capsys):
    assert cli.main(["freshness", "--path", "/ca/on/x", "--cache", str(tmp_path / "v.json")]) == 1
    assert verse_server == [] and "requests made: 0" in capsys.readouterr().err


@pytest.mark.parametrize("path", ["/us/ / ", "/us/nj/   ", "/us/\t/camden"])
def test_whitespace_path_makes_no_request(tmp_path, verse_server, capsys, path):
    assert cli.main(["freshness", "--path", path, "--cache", str(tmp_path / "v.json")]) == 1
    assert verse_server == [] and "requests made: 0" in capsys.readouterr().err


def test_api_error_reports_count(tmp_path, monkeypatch, capsys):
    seen = _install(monkeypatch, lambda request: httpx.Response(401, text="secret"))
    assert cli.main(["freshness", "--path", "/us/nj/camden", "--cache", str(tmp_path / "v")]) == 1
    err = capsys.readouterr().err
    assert len(seen) == 1 and err.index("requests made: 1") < err.index("HTTP 401")
    assert "secret" not in err and not (tmp_path / "v").exists()


@pytest.mark.parametrize("refresh", [False, True])
@pytest.mark.parametrize(
    "original",
    [
        b"garbage",
        b"\xff",
        b'{"parcels": {"features": []}}',
        b'{"retrieved_at":"today","response":{"parcels":{}}}',
        b'{"verse":{"features":[]}}',
    ],
)
def test_explicit_cache_never_overwrites_foreign_files(
    tmp_path, verse_server, capsys, original, refresh
):
    cache = tmp_path / "response.json"
    cache.write_bytes(original)
    args = ["freshness", "--path", "/us/nj/camden", "--cache", str(cache)]
    assert cli.main([*args, "--refresh"] if refresh else args) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["cache"] == "miss" and len(verse_server) == 1
    assert cache.read_bytes() == original and list(tmp_path.iterdir()) == [cache]
    assert captured.err.splitlines() == [
        "regrid: warning: --cache file is not a verse cache; not overwritten",
        "regrid: requests made: 1",
    ]


@pytest.mark.skipif(os.name == "nt", reason="Creating symlinks can require privileges on Windows")
@pytest.mark.parametrize("dangling", [True, False])
def test_explicit_cache_neither_follows_nor_replaces_symlinks(
    tmp_path, verse_server, capsys, dangling
):
    cache = tmp_path / "link"
    target = tmp_path / "target"
    if not dangling:
        freshness.write_cache(target, _aged(1), VERSE, DEFAULT_BASE)
        original = target.read_bytes()
    cache.symlink_to(target)
    assert cli.main(["freshness", "--path", "/us/nj/camden", "--cache", str(cache)]) == 0
    captured = capsys.readouterr()
    assert cache.is_symlink() and len(verse_server) == 1
    assert not target.exists() if dangling else target.read_bytes() == original
    assert "not a verse cache; not overwritten" in captured.err


@pytest.mark.parametrize("exists", [False, True])
def test_cache_path_changed_during_request_is_protected(tmp_path, monkeypatch, capsys, exists):
    cache = tmp_path / "verse.json"
    if exists:
        freshness.write_cache(cache, _aged(1), VERSE, DEFAULT_BASE)

    def replace_during_fetch(request):
        cache.write_text("unrelated")
        return httpx.Response(200, json=VERSE)

    seen = _install(monkeypatch, replace_during_fetch)
    assert (
        cli.main(["freshness", "--path", "/us/nj/camden", "--cache", str(cache), "--refresh"]) == 0
    )
    captured = capsys.readouterr()
    assert cache.read_text() == "unrelated" and list(tmp_path.iterdir()) == [cache]
    assert len(seen) == 1 and json.loads(captured.out)["cache"] == "miss"
    assert "not overwritten" in captured.err


def test_cache_changed_while_staging_refresh_is_protected(
    tmp_path, verse_server, monkeypatch, capsys
):
    cache = tmp_path / "verse.json"
    freshness.write_cache(cache, _aged(1), VERSE, DEFAULT_BASE)
    mkstemp = freshness.tempfile.mkstemp

    def stage(**kwargs):
        cache.write_text("unrelated")
        return mkstemp(**kwargs)

    monkeypatch.setattr(freshness.tempfile, "mkstemp", stage)
    assert (
        cli.main(["freshness", "--path", "/us/nj/camden", "--cache", str(cache), "--refresh"]) == 0
    )
    assert len(verse_server) == 1 and "not overwritten" in capsys.readouterr().err
    assert cache.read_text() == "unrelated" and list(tmp_path.iterdir()) == [cache]


def test_default_cache_still_self_heals(tmp_path, verse_server, monkeypatch, capsys):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    cache = tmp_path / "regrid" / "verse.json"
    cache.parent.mkdir()
    cache.write_text("garbage")
    assert cli.main(["freshness", "--path", "/us/nj/camden"]) == 0
    assert freshness.read_cache(cache)[1] == VERSE and len(verse_server) == 1
    assert capsys.readouterr().err == "regrid: requests made: 1\n"


@pytest.mark.parametrize(
    "bad",
    [
        {"message": "secret"},
        {"verse": None},
        {"verse": {"features": "secret"}},
        {"verse": {"features": [{"properties": None}]}},
        {"verse": {**COLLECTION, "type": "Feature"}},
        {"type": "FeatureCollection", "features": [{"properties": {"path": 5}}]},
        {"verse": {"type": "FeatureCollection", "features": [], "verse": COLLECTION}},
        {"type": "FeatureCollection", "features": None},
        {**COLLECTION["features"][0], "features": "secret"},
    ],
)
def test_malformed_successful_refresh_preserves_usable_cache(tmp_path, monkeypatch, capsys, bad):
    cache = tmp_path / "verse.json"
    freshness.write_cache(cache, _aged(1), VERSE, DEFAULT_BASE)
    original = cache.read_bytes()
    seen = _install(monkeypatch, lambda request: httpx.Response(200, json=bad))
    args = ["freshness", "--path", "/us/nj/camden", "--cache", str(cache)]
    assert cli.main([*args, "--refresh"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "regrid: requests made: 1\nregrid: Invalid verse response\n"
    assert cache.read_bytes() == original and list(tmp_path.iterdir()) == [cache]
    assert cli.main(args) == 0 and len(seen) == 1
    hit = capsys.readouterr()
    assert json.loads(hit.out)["cache"] == "hit" and "requests made: 0" in hit.err


def test_malformed_first_response_is_never_cached(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    seen = _install(monkeypatch, lambda request: httpx.Response(200, json={"error": "secret"}))
    assert cli.main(["freshness", "--path", "/us/nj/camden"]) == 1
    assert not (tmp_path / "regrid" / "verse.json").exists() and len(seen) == 1
    assert "secret" not in capsys.readouterr().err


def test_default_cache_location_from_environment(tmp_path, verse_server, monkeypatch, capsys):
    # The default directory comes from LOCALAPPDATA on Windows and XDG_CACHE_HOME elsewhere.
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert cli.main(["freshness", "--path", "/us/nj/camden"]) == 0
    capsys.readouterr()
    assert (tmp_path / "regrid" / "verse.json").exists()


@pytest.mark.parametrize("nested", [False, True], ids=["blocked-parent", "blocked-ancestor"])
def test_unwritable_cache_keeps_result(tmp_path, verse_server, capsys, nested):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    parent = blocker / "sub" if nested else blocker
    args = ["freshness", "--path", "/us/nj/camden", "--cache", str(parent / "v.json")]
    assert cli.main(args) == 0
    captured = capsys.readouterr()
    assert blocker.read_text() == "x" and len(verse_server) == 1
    assert json.loads(captured.out)["cache"] == "miss"
    assert "requests made: 1" in captured.err
    assert "regrid: warning: verse cache not saved" in captured.err
    assert "not a verse cache" not in captured.err
    assert str(tmp_path) not in captured.err


def test_missing_token_makes_no_request(tmp_path, verse_server, monkeypatch, capsys):
    monkeypatch.delenv("REGRID_TOKEN")
    assert cli.main(["freshness", "--path", "/us/nj/camden", "--cache", str(tmp_path / "v")]) == 1
    assert verse_server == [] and "requests made: 0" in capsys.readouterr().err


def test_freshness_keeps_result_when_cache_cannot_be_serialized(tmp_path, monkeypatch, capsys):
    nan_verse = json.loads(json.dumps(VERSE))
    nan_verse["verse"]["features"][0]["properties"]["extra"] = float("nan")

    class NanClient(RegridClient):
        def verse(self, **kwargs):
            self.request_count += 1
            return nan_verse

    monkeypatch.setenv("REGRID_TOKEN", "secret")
    monkeypatch.setattr(cli, "RegridClient", NanClient)
    cache = tmp_path / "verse.json"
    assert cli.main(["freshness", "--path", "/us/nj/camden", "--cache", str(cache)]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["last_refresh"] == "2026-09-01"
    assert "verse cache not saved" in captured.err
    assert captured.err.count("requests made") == 1 and "requests made: 1" in captured.err
    assert not cache.exists() and list(tmp_path.iterdir()) == []


DEFAULT_BASE = "https://app.regrid.com/api/v2"


def _aged(days):
    when = datetime.now(timezone.utc) - timedelta(days=days)
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def test_cache_stores_base_url(tmp_path, verse_server, capsys):
    cache = tmp_path / "verse.json"
    assert cli.main(["freshness", "--path", "/us/nj/camden", "--cache", str(cache)]) == 0
    assert json.loads(cache.read_text())["base_url"] == DEFAULT_BASE


def test_old_cache_is_refetched_and_reported(tmp_path, verse_server, capsys):
    cache = tmp_path / "verse.json"
    freshness.write_cache(cache, _aged(40), VERSE, DEFAULT_BASE)
    assert cli.main(["freshness", "--path", "/us/nj/camden", "--cache", str(cache)]) == 0
    captured = capsys.readouterr()
    assert len(verse_server) == 1 and "requests made: 1" in captured.err
    assert "older than 30 days" in captured.err
    out = json.loads(captured.out)
    assert out["cache"] == "miss" and out["verse_retrieved_at"] != _aged(40)


def test_max_age_days_extends_cache_lifetime(tmp_path, verse_server, capsys):
    cache = tmp_path / "verse.json"
    freshness.write_cache(cache, _aged(40), VERSE, DEFAULT_BASE)
    args = ["freshness", "--path", "/us/nj/camden", "--cache", str(cache)]
    assert cli.main([*args, "--max-age-days", "60"]) == 0
    captured = capsys.readouterr()
    assert verse_server == [] and json.loads(captured.out)["cache"] == "hit"
    assert "requests made: 0" in captured.err
    assert cli.main([*args, "--max-age-days", "10"]) == 0
    assert len(verse_server) == 1


def test_recent_cache_is_a_hit(tmp_path, verse_server, capsys):
    cache = tmp_path / "verse.json"
    freshness.write_cache(cache, _aged(29), VERSE, DEFAULT_BASE)
    assert cli.main(["freshness", "--path", "/us/nj/camden", "--cache", str(cache)]) == 0
    assert verse_server == [] and json.loads(capsys.readouterr().out)["cache"] == "hit"


def test_unparseable_timestamp_is_refetched(tmp_path, verse_server, capsys):
    cache = tmp_path / "verse.json"
    freshness.write_cache(cache, "yesterday", VERSE, DEFAULT_BASE)
    assert cli.main(["freshness", "--path", "/us/nj/camden", "--cache", str(cache)]) == 0
    captured = capsys.readouterr()
    assert len(verse_server) == 1 and json.loads(captured.out)["cache"] == "miss"
    assert "requests made: 1" in captured.err
    assert json.loads(cache.read_text())["retrieved_at"] != "yesterday"


def test_different_base_url_is_a_miss(tmp_path, verse_server, capsys):
    cache = tmp_path / "verse.json"
    freshness.write_cache(cache, _aged(1), VERSE, "https://other.example/api/v2")
    assert cli.main(["freshness", "--path", "/us/nj/camden", "--cache", str(cache)]) == 0
    assert len(verse_server) == 1 and json.loads(capsys.readouterr().out)["cache"] == "miss"
    assert json.loads(cache.read_text())["base_url"] == DEFAULT_BASE


def test_cache_without_base_url_is_a_miss(tmp_path, verse_server, capsys):
    cache = tmp_path / "verse.json"
    cache.write_text(json.dumps({"retrieved_at": _aged(1), "response": VERSE}))
    assert cli.main(["freshness", "--path", "/us/nj/camden", "--cache", str(cache)]) == 0
    assert len(verse_server) == 1 and json.loads(capsys.readouterr().out)["cache"] == "miss"
    assert json.loads(cache.read_text())["base_url"] == DEFAULT_BASE


@pytest.mark.parametrize("value", ["inf", "-inf", "nan", "1e10", "-1", "36501", "abc"])
def test_max_age_days_rejects_unsafe_values(tmp_path, verse_server, capsys, value):
    cache = tmp_path / "verse.json"
    stamp = _aged(1)
    freshness.write_cache(cache, stamp, VERSE, DEFAULT_BASE)
    argv = ["freshness", "--path", "/us/nj/camden", "--cache", str(cache), "--max-age-days", value]
    assert cli.main(argv) == 2
    captured = capsys.readouterr()
    assert verse_server == [] and captured.out == ""
    assert "--max-age-days" in captured.err and "secret" not in captured.err
    assert json.loads(cache.read_text())["retrieved_at"] == stamp


@pytest.mark.parametrize("value", ["0", "36500", "0.5"])
def test_max_age_days_accepts_bounds(tmp_path, verse_server, capsys, value):
    cache = tmp_path / "verse.json"
    argv = ["freshness", "--path", "/us/nj/camden", "--cache", str(cache), "--max-age-days", value]
    assert cli.main(argv) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["last_refresh"] == "2026-09-01"
    assert len(verse_server) == 1 and "requests made: 1" in captured.err


def test_trailing_slash_base_url_shares_cache(tmp_path, verse_server, capsys):
    cache = tmp_path / "verse.json"
    base = ["--base-url", DEFAULT_BASE + "/"]
    args = [*base, "freshness", "--path", "/us/nj/camden", "--cache", str(cache)]
    assert cli.main(args) == 0
    assert json.loads(cache.read_text())["base_url"] == DEFAULT_BASE
    capsys.readouterr()
    assert cli.main(args) == 0
    assert len(verse_server) == 1 and json.loads(capsys.readouterr().out)["cache"] == "hit"


def test_freshness_rejects_empty_cache_path_before_request(
    tmp_path, verse_server, monkeypatch, capsys
):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert cli.main(["freshness", "--path", "/us/nj/camden", "--cache", ""]) == 1
    err = capsys.readouterr().err
    assert verse_server == []
    assert "requests made: 0" in err
    assert "Cache path cannot be empty" in err
    assert not (tmp_path / "regrid" / "verse.json").exists()
