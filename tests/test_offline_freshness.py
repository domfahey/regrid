import errno
import json
import os
import stat
import sys
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest
from json_depth import DEEP_DUMPS_DEPTH, DEEP_LOADS_DEPTH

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
CAMDEN_DATES = {
    "path": "/us/nj/camden",
    "county": "Camden",
    "state": "NJ",
    "last_refresh": "2026-09-01",
    "assessor_data_date": "2026-08-15",
    "usps_data_date": None,
}


def test_county_path_trims_parcel_path():
    assert freshness.county_path("/us/nj/camden/haddonfield/123") == "/us/nj/camden"


@pytest.mark.parametrize(
    "bad",
    [
        "/ca/on/toronto",
        "/us/nj",
        "nj/camden",
        "",
        "/us//camden",
        "/us/ / ",
        "/us/nj/   ",
        "/us/\t/camden",
    ],
)
def test_county_path_rejects(bad):
    with pytest.raises(freshness.FreshnessError, match="^Expected a US path with state and county"):
        freshness.county_path(bad)


@pytest.mark.parametrize(
    "document", [VERSE, COLLECTION, COLLECTION["features"][0]], ids=["wrapped", "bare", "feature"]
)
def test_county_dates_reports_dates_only(document):
    assert freshness.county_dates(document, "/us/nj/camden/haddonfield/123") == CAMDEN_DATES


def test_county_dates_wrapped_without_features_is_not_found():
    with pytest.raises(freshness.FreshnessError, match="^No verse entry found"):
        freshness.county_dates({"verse": {"features": "x"}}, "/us/nj/camden")


def test_county_dates_resolves_real_wrapped_sample():
    props = {"county": "Camden", "state": "NJ", "last_refresh": "2026-08-19", "geoid": "34007"}
    real = {
        "verse": {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"path": "/us/pa/delaware", "county": "Delaware"},
                },
                {"type": "Feature", "properties": {"path": "/us/nj/camden", **props}, "id": 1},
            ],
        }
    }
    result = freshness.county_dates(real, "/us/nj/camden/x/1")
    assert result == {**CAMDEN_DATES, "last_refresh": "2026-08-19", "assessor_data_date": None}


def test_county_dates_non_string_values_become_none():
    feature = {"properties": {"path": "/us/nj/camden", "last_refresh": 5, "county": ["x"]}}
    result = freshness.county_dates(feature, "/us/nj/camden")
    assert result == {
        "path": "/us/nj/camden",
        "county": None,
        "state": None,
        "last_refresh": None,
        "assessor_data_date": None,
        "usps_data_date": None,
    }


@pytest.mark.parametrize(
    "document",
    [
        [],
        {"features": "x"},
        {"features": [{"properties": {"path": "/us/nj/other"}}, "junk", {"properties": 3}]},
        {"foo": 1},
    ],
)
def test_county_dates_unknown_county(document):
    with pytest.raises(freshness.FreshnessError, match="^No verse entry found for /us/nj/camden$"):
        freshness.county_dates(document, "/us/nj/camden")


def test_default_cache_path_posix():
    env = {"XDG_CACHE_HOME": "/x/cache"}
    assert freshness.default_cache_path(env, "posix").as_posix() == "/x/cache/regrid/verse.json"
    home = freshness.default_cache_path({}, "posix")
    assert home.parts[-3:] == (".cache", "regrid", "verse.json")


def test_default_cache_path_windows():
    path = freshness.default_cache_path({"LOCALAPPDATA": "C:/Users/a/AppData/Local"}, "nt")
    assert path.as_posix() == "C:/Users/a/AppData/Local/regrid/verse.json"
    fallback = freshness.default_cache_path({}, "nt")
    assert fallback.parts[-4:] == ("AppData", "Local", "regrid", "verse.json")


def test_default_cache_path_ignores_relative_and_blank_env():
    expected_posix = freshness.default_cache_path({}, "posix")
    for bad_posix in ("relative/cache", "   ", "", " /tmp/evil", "/tmp/a\x00b"):
        assert (
            freshness.default_cache_path({"XDG_CACHE_HOME": bad_posix}, "posix") == expected_posix
        )
    assert (
        freshness.default_cache_path({"XDG_CACHE_HOME": "/tmp/my cache "}, "posix").as_posix()
        == "/tmp/my cache /regrid/verse.json"
    )

    expected_nt = freshness.default_cache_path({}, "nt")
    for bad_nt in (
        "relative\\cache",
        "   ",
        "",
        "\\no-drive",
        " C:\\Users\\test",
        r"\\evil\share",
        "//evil/share",
        "C:\\a\x00b",
        "1:\\weird",
        "!:\\weird",
        "é:\\weird",
    ):
        assert freshness.default_cache_path({"LOCALAPPDATA": bad_nt}, "nt") == expected_nt
    accepted_nt = freshness.default_cache_path(
        {"LOCALAPPDATA": "C:\\Users\\test\\AppData\\Local"}, "nt"
    )
    assert accepted_nt == Path("C:\\Users\\test\\AppData\\Local") / "regrid" / "verse.json"


def test_cache_round_trip_is_private_and_atomic(tmp_path):
    cache = tmp_path / "new" / "verse.json"
    freshness.write_cache(cache, "2026-11-19T00:00:00Z", VERSE)
    assert freshness.read_cache(cache) == ("2026-11-19T00:00:00Z", VERSE)
    assert list(cache.parent.iterdir()) == [cache]
    if os.name != "nt":
        assert stat.S_IMODE(os.stat(cache.parent).st_mode) == 0o700


@pytest.mark.parametrize("text", ["nope", "[]", '{"retrieved_at": 1, "response": {}}', "{}"])
def test_read_cache_invalid_returns_none(tmp_path, text):
    cache = tmp_path / "v.json"
    cache.write_text(text)
    assert freshness.read_cache(cache) is None


def test_read_cache_missing_returns_none(tmp_path):
    assert freshness.read_cache(tmp_path / "none.json") is None


def test_is_replaceable_cache(tmp_path):
    path = tmp_path / "verse.json"
    assert freshness.is_replaceable_cache(path)
    assert not freshness.is_replaceable_cache(tmp_path)
    for payload in ["garbage", "[]", '{"parcels": {}}', '{"retrieved_at":"t","response":{}}']:
        path.write_text(payload)
        assert not freshness.is_replaceable_cache(path)
        assert freshness.read_cache(path) is None
    path.unlink()
    freshness.write_cache(path, "yesterday", VERSE, "https://other.example")
    assert freshness.is_replaceable_cache(path)


@pytest.mark.parametrize("response", [VERSE, COLLECTION, COLLECTION["features"][0]])
def test_supported_verse_cache_shapes(tmp_path, response):
    path = tmp_path / "verse.json"
    freshness.write_cache(path, "t", response)
    assert freshness.read_cache(path) == ("t", response)


def test_cache_exclusive_publication_preserves_file_created_at_publish_time(tmp_path, monkeypatch):
    path = tmp_path / "verse.json"
    link = os.link

    def create_then_link(source, destination):
        path.write_text("saved elsewhere")
        link(source, destination)

    monkeypatch.setattr(os, "link", create_then_link)
    with pytest.raises(FileExistsError):
        freshness.write_cache(path, "t", VERSE, replace=False)
    assert path.read_text() == "saved elsewhere"
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("change", ["replace", "rewrite"])
@pytest.mark.parametrize("operation", ["read", "refresh"])
def test_cache_changed_during_decode_is_neither_used_nor_overwritten(
    tmp_path, monkeypatch, change, operation
):
    path = tmp_path / "verse.json"
    freshness.write_cache(path, "old", VERSE)
    original = path.stat()
    unrelated = b"x" * original.st_size
    loads = json.loads

    def change_during_decode(raw, **kwargs):
        if change == "replace":
            other = tmp_path / "other"
            other.write_bytes(unrelated)
            os.utime(other, ns=(original.st_atime_ns, original.st_mtime_ns))
            other.replace(path)
        else:
            path.write_bytes(unrelated)
            os.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns - 10**10))
        return loads(raw, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(json, "loads", change_during_decode)
        if operation == "read":
            assert freshness.read_cache(path) is None
        else:
            with pytest.raises(freshness.CacheConflictError):
                freshness.write_cache(path, "new", VERSE)
    assert path.read_bytes() == unrelated
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize(
    "symlink",
    [
        False,
        pytest.param(True, marks=pytest.mark.skipif(os.name == "nt", reason="Symlink privileges")),
    ],
)
def test_cache_entry_changed_before_open_is_not_decoded(tmp_path, monkeypatch, symlink):
    path, other = tmp_path / "cache", tmp_path / "other"
    freshness.write_cache(path, "old", VERSE)
    freshness.write_cache(other, "new", VERSE)
    if symlink:
        link = tmp_path / "link"
        link.symlink_to(other)
        other = link
    lstat = Path.lstat

    def swap_after_stat(candidate):
        info = lstat(candidate)
        if candidate == path:
            other.replace(path)
        return info

    with monkeypatch.context() as patch:
        patch.setattr(Path, "lstat", swap_after_stat)
        patch.setattr(json, "loads", lambda raw: pytest.fail("decoded a different file"))
        assert freshness.read_cache(path) is None
    assert json.loads(path.read_text())["retrieved_at"] == "new"
    assert path.is_symlink() == symlink


def test_cache_first_write_without_hard_links_is_private(tmp_path, monkeypatch):
    path = tmp_path / "verse.json"

    def unsupported(*args):
        raise OSError(errno.ENOTSUP, "no hard links")

    monkeypatch.setattr(os, "link", unsupported)
    freshness.write_cache(path, "t", VERSE, replace=False)
    assert freshness.read_cache(path) == ("t", VERSE)
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert list(tmp_path.iterdir()) == [path]


def test_cache_fallback_never_clobbers_a_late_file(tmp_path, monkeypatch):
    path = tmp_path / "verse.json"

    def unsupported(*args):
        path.write_text("saved elsewhere")
        raise OSError(errno.EPERM, "no hard links")

    monkeypatch.setattr(os, "link", unsupported)
    with pytest.raises(freshness.CacheConflictError):
        freshness.write_cache(path, "t", VERSE, replace=False)
    assert path.read_text() == "saved elsewhere"
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.skipif(os.name == "nt", reason="Windows rename refuses existing destinations")
@pytest.mark.parametrize("change", [None, "replace", "rewrite"])
def test_cache_fallback_write_failure_cleans_only_its_own_file(tmp_path, monkeypatch, change):
    path = tmp_path / "verse.json"

    def unsupported(*args):
        raise OSError(errno.ENOTSUP, "no hard links")

    @contextmanager
    def failing_write(file, mode="r", **kwargs):
        with open(file, mode, **kwargs) as stream:
            yield stream
            if mode != "x":
                return
            stream.flush()
            if change == "replace":
                other = tmp_path / "other"
                other.write_text("saved elsewhere")
                other.replace(path)
            elif change == "rewrite":
                path.write_text("saved elsewhere")
            raise OSError("disk full")

    monkeypatch.setattr(os, "link", unsupported)
    monkeypatch.setattr(freshness, "open", failing_write, raising=False)
    with pytest.raises(OSError, match="disk full"):
        freshness.write_cache(path, "t", VERSE, replace=False)
    if change:
        assert path.read_text() == "saved elsewhere"
    assert list(tmp_path.iterdir()) == ([path] if change else [])


def test_write_cache_preserves_unrelated_files_by_default(tmp_path):
    cache = tmp_path / "parcel.json"
    cache.write_text("not a cache")
    with pytest.raises(FileExistsError):
        freshness.write_cache(cache, "t", VERSE)
    assert cache.read_text() == "not a cache" and list(tmp_path.iterdir()) == [cache]


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {"verse": "not a collection"},
        {"verse": {"features": []}},
        {"features": ["invalid"]},
        {"features": [{"properties": {"path": "/us/nj/camden/town/parcel"}}]},
        {"properties": {"path": "/ca/on/example"}},
        {"type": "FeatureCollection", "properties": {"path": "/us/nj/camden"}},
    ],
)
def test_unusable_responses_never_replace_valid_cached_dates(tmp_path, bad):
    cache = tmp_path / "verse.json"
    freshness.write_cache(cache, "old", VERSE)
    with pytest.raises(freshness.FreshnessError, match="^Invalid verse response$"):
        freshness.write_cache(cache, "new", bad)
    assert freshness.read_cache(cache) == ("old", VERSE)


def test_helper_cli_county(tmp_path, capsys):
    verse = tmp_path / "v.json"
    verse.write_text(json.dumps(VERSE))
    assert freshness.main(["county", str(verse), "--path", "/us/nj/camden/x/1"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == CAMDEN_DATES and captured.err == ""


def test_helper_cli_errors(tmp_path, capsys):
    verse = tmp_path / "v.json"
    verse.write_text(json.dumps(VERSE))
    assert freshness.main(["county", str(verse), "--path", "/us/nj/other"]) == 1
    captured = capsys.readouterr()
    assert captured.err == "freshness: No verse entry found for /us/nj/other\n"
    assert captured.out == ""
    missing = tmp_path / "missing.json"
    assert freshness.main(["county", str(missing), "--path", "/us/nj/a"]) == 1
    captured = capsys.readouterr()
    assert captured.err == f"freshness: [Errno 2] No such file or directory: {str(missing)!r}\n"
    assert captured.out == ""
    verse.write_text("not json")
    assert freshness.main(["county", str(verse), "--path", "/us/nj/camden"]) == 1
    captured = capsys.readouterr()
    assert captured.err.startswith("freshness: Expecting value")
    assert captured.err.count("\n") == 1 and captured.out == ""


def test_write_cache_failure_cleans_temp(tmp_path, monkeypatch):
    def boom(*args):
        raise OSError("disk")

    cache = tmp_path / "v.json"
    freshness.write_cache(cache, "old", VERSE)
    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        freshness.write_cache(cache, "t", VERSE)
    assert list(tmp_path.iterdir()) == [cache]
    assert freshness.read_cache(cache) == ("old", VERSE)


def test_helper_cli_main_guard(tmp_path):
    import subprocess

    verse = tmp_path / "v.json"
    verse.write_text(json.dumps(VERSE))
    result = subprocess.run(
        [sys.executable, freshness.__file__, "county", str(verse), "--path", "/us/nj/camden"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0 and result.stderr == ""
    assert json.loads(result.stdout) == CAMDEN_DATES


def test_cache_base_url_round_trip_and_mismatch(tmp_path):
    cache = tmp_path / "verse.json"
    freshness.write_cache(cache, "2026-11-19T00:00:00Z", VERSE, "https://a.example")
    assert freshness.read_cache(cache, "https://a.example") == ("2026-11-19T00:00:00Z", VERSE)
    assert freshness.read_cache(cache, "https://b.example") is None
    assert freshness.read_cache(cache) == ("2026-11-19T00:00:00Z", VERSE)


def test_cache_expires_only_after_the_maximum_age():
    now = datetime(2026, 11, 19, tzinfo=UTC)
    assert not freshness.is_stale("2026-10-20T00:00:00Z", 30, now)
    assert freshness.is_stale("2026-10-19T23:59:59Z", 30, now)
    assert not freshness.is_stale("2026-11-18T07:00:00-05:00", 0.5, now)
    assert freshness.is_stale("2026-11-18T06:59:59-05:00", 0.5, now)
    assert freshness.is_stale("garbage", 30, now)
    assert not freshness.is_stale("2026-10-19T00:00:00Z", 60, now)
    assert not freshness.is_stale("2026-10-20T00:00:00", 30, now)  # naive treated as UTC
    assert freshness.is_stale("2026-10-19T23:59:59", 30, now)


@pytest.mark.parametrize("age", [float("inf"), float("nan"), 1e18, -1e18])
def test_is_stale_rejects_unusable_max_age(age):
    now = datetime(2026, 11, 19, tzinfo=UTC)
    with pytest.raises(ValueError, match="max_age_days"):
        freshness.is_stale("2026-10-19T00:00:00Z", age, now)


def test_is_stale_validates_max_age_before_parsing():
    with pytest.raises(ValueError, match="max_age_days"):
        freshness.is_stale("garbage", float("nan"))
    with pytest.raises(ValueError, match="max_age_days"):
        freshness.is_stale("garbage", -1)
    with pytest.raises(ValueError, match="max_age_days"):
        freshness.is_stale("garbage", freshness.MAX_AGE_DAYS_LIMIT + 1)
    assert freshness.is_stale("garbage", 0) is True


@pytest.mark.parametrize("bad", ["abc", None, float("inf"), -0.1, 36501, "nan", True, False])
def test_check_max_age_days_rejects(bad):
    with pytest.raises(ValueError, match="36500"):
        freshness.check_max_age_days(bad)


def test_check_max_age_days_accepts_bounds():
    assert freshness.check_max_age_days("0") == 0.0
    assert freshness.check_max_age_days(36500) == 36500.0


def test_cache_normalises_trailing_slash_in_base_url(tmp_path):
    cache = tmp_path / "verse.json"
    freshness.write_cache(cache, "2026-11-19T00:00:00Z", VERSE, "https://a.example/")
    assert json.loads(cache.read_text())["base_url"] == "https://a.example"
    expected = ("2026-11-19T00:00:00Z", VERSE)
    assert freshness.read_cache(cache, "https://a.example//") == expected
    assert freshness.read_cache(cache, "https://a.example") == expected


def test_future_retrieved_at_is_stale():
    now = datetime(2026, 11, 1, tzinfo=UTC)
    assert freshness.is_stale("2999-01-01T00:00:00Z", 30, now)
    assert freshness.is_stale("2026-11-01T00:05:01Z", 30, now)
    assert not freshness.is_stale("2026-11-01T00:05:00Z", 30, now)


def test_read_cache_treats_deeply_nested_json_as_corrupt(tmp_path):
    path = tmp_path / "verse.json"
    path.write_text("[" * DEEP_LOADS_DEPTH + "]" * DEEP_LOADS_DEPTH)
    assert freshness.read_cache(path) is None


def test_main_treats_deeply_nested_verse_as_clean_error(tmp_path, capsys):
    path = tmp_path / "verse.json"
    path.write_text("[" * DEEP_LOADS_DEPTH + "]" * DEEP_LOADS_DEPTH, encoding="utf-8")
    assert freshness.main(["county", str(path), "--path", "/us/nj/camden"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("freshness:") and len(err.strip().splitlines()) == 1


def test_main_rejects_nan_in_result(tmp_path, monkeypatch, capsys):
    verse = tmp_path / "v.json"
    verse.write_text(json.dumps(VERSE), encoding="utf-8")
    monkeypatch.setattr(
        freshness, "county_dates", lambda _doc, path: {"path": path, "bad": float("nan")}
    )
    assert freshness.main(["county", str(verse), "--path", "/us/nj/camden"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert (
        captured.err.startswith("freshness:")
        and len(captured.err.strip().splitlines()) == 1
        and "Traceback" not in captured.err
    )


def test_main_handles_nan_in_verse_file(tmp_path, capsys):
    verse = tmp_path / "v.json"
    verse.write_text(
        '{"verse": {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": '
        '{"path": "/us/nj/camden", "county": "Camden", "state": "NJ", '
        '"last_refresh": NaN, "extra": NaN}}]}}',
        encoding="utf-8",
    )
    assert freshness.main(["county", str(verse), "--path", "/us/nj/camden"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == {
        "path": "/us/nj/camden",
        "county": "Camden",
        "state": "NJ",
        "last_refresh": None,
        "assessor_data_date": None,
        "usps_data_date": None,
    }


def test_main_treats_deeply_nested_result_as_clean_error(tmp_path, monkeypatch, capsys):
    verse = tmp_path / "v.json"
    verse.write_text(json.dumps(VERSE), encoding="utf-8")
    deep: list = []
    for _ in range(DEEP_DUMPS_DEPTH):
        deep = [deep]
    monkeypatch.setattr(freshness, "county_dates", lambda _doc, path: {"path": path, "deep": deep})
    assert freshness.main(["county", str(verse), "--path", "/us/nj/camden"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("freshness:") and len(captured.err.strip().splitlines()) == 1


def test_main_rejects_empty_verse_path(capsys):
    assert freshness.main(["county", "", "--path", "/us/nj/camden"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "freshness: Verse path cannot be empty\n"


def test_main_indented_output_caps_nesting_depth_before_quadratic_indent(
    tmp_path, monkeypatch, capsys
):
    verse = tmp_path / "v.json"
    verse.write_text(json.dumps(VERSE), encoding="utf-8")
    deep: list = []
    for _ in range(1_100):
        deep = [deep]
    monkeypatch.setattr(freshness, "county_dates", lambda _doc, path: {"path": path, "deep": deep})
    assert freshness.main(["county", str(verse), "--path", "/us/nj/camden"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("freshness:") and len(captured.err.strip().splitlines()) == 1


def test_main_rejects_lone_surrogate_in_verse_output(tmp_path, capsys):
    import subprocess

    verse = tmp_path / "v.json"
    verse.write_text(
        '{"verse": {"type": "FeatureCollection", "features": [{"type": "Feature", '
        '"properties": {"path": "/us/nj/camden", "county": "\\ud800", "state": "NJ"}}]}}',
        encoding="utf-8",
    )
    assert freshness.main(["county", str(verse), "--path", "/us/nj/camden"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("freshness:")
    assert len(captured.err.strip().splitlines()) == 1
    assert "Traceback" not in captured.err

    proc = subprocess.run(
        [sys.executable, "-I", freshness.__file__, "county", str(verse), "--path", "/us/nj/camden"],
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    assert proc.returncode == 1
    assert proc.stdout == ""
    assert proc.stderr.startswith("freshness:")
    assert len(proc.stderr.strip().splitlines()) == 1
    assert "Traceback" not in proc.stderr


def test_malformed_feature_cannot_shadow_valid_county_in_cache(tmp_path):
    invalid = {"type": "Point", "properties": {"path": CAMDEN_DATES["path"], "county": "Wrong"}}
    verse = {"features": [invalid, *COLLECTION["features"]]}
    path = tmp_path / "verse.json"
    freshness.write_cache(path, "2026-11-01T00:00:00Z", verse)
    _, cached = freshness.read_cache(path)
    assert freshness.county_dates(cached, CAMDEN_DATES["path"]) == CAMDEN_DATES


def test_growing_cache_read_stops_at_original_size(tmp_path, monkeypatch):
    path = tmp_path / "verse.json"
    freshness.write_cache(path, "old", VERSE)
    size = path.stat().st_size
    reads = []
    original_open = open

    def growing_file(*args, **kwargs):
        stream = original_open(*args, **kwargs)
        read = stream.read

        def append_then_read(*args, **kwargs):
            with path.open("ab") as writer:
                writer.write(b" " * (size * 10))
            data = read(*args, **kwargs)
            reads.append(len(data))
            return data

        stream.read = append_then_read
        return stream

    monkeypatch.setattr(freshness, "open", growing_file, raising=False)
    assert freshness.read_cache(path) is None
    assert len(reads) == 1 and reads[0] <= size + 1


def test_county_reports_stdout_encoding_failure(tmp_path, monkeypatch, capsys):
    import io

    path = tmp_path / "verse.json"
    props = {"path": "/us/pr/san-juan", "county": "San Juán"}
    path.write_text(json.dumps({"properties": props}), encoding="utf-8")
    with monkeypatch.context() as patch:
        patch.setattr(sys, "stdout", io.TextIOWrapper(io.BytesIO(), encoding="ascii"))
        assert freshness.main(["county", str(path), "--path", props["path"]]) == 1
    assert "freshness:" in capsys.readouterr().err


def test_conflicting_cache_responses_are_not_replaceable(tmp_path):
    path = tmp_path / "saved.json"
    original = '{"retrieved_at":"old","response":{"other":1},"response":' + json.dumps(VERSE) + "}"
    path.write_text(original, encoding="utf-8")
    with pytest.raises(freshness.CacheConflictError):
        freshness.write_cache(path, "new", VERSE)
    assert path.read_text(encoding="utf-8") == original
    assert freshness.read_cache(path) is None


def test_county_rejects_conflicting_dates(tmp_path, capsys):
    path = tmp_path / "verse.json"
    path.write_text(
        '{"properties":{"path":"/us/nj/camden","last_refresh":"old","last_refresh":"new"}}',
        encoding="utf-8",
    )
    assert freshness.main(["county", str(path), "--path", "/us/nj/camden"]) == 1
    assert capsys.readouterr().out == ""
