"""Offline field catalog helper, generator and bundled skill copy."""

import importlib.util
import json
import runpy
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest
from json_depth import DEEP_DUMPS_DEPTH, DEEP_LOADS_DEPTH

from regrid.offline import fields

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "plugins/regrid-research/skills/property-research"
SKILL_FIELDS = SKILL / "references/fields.json"
OWNER = {
    "name": "owner",
    "datatype": "text",
    "tier": "standard",
    "category": "Ownership",
    "description": "Owner name",
    "queryable": True,
    "standardized": "some",
    "aliases": ["property owner", "owner name"],
}
# Derived from the catalog file with the documented rule (name, description, category or aliases
# contains the term, case-insensitive), so catalog refreshes do not require editing a literal list.
ASSESSMENT_HITS = sorted(
    entry["name"]
    for entry in json.loads(SKILL_FIELDS.read_text(encoding="utf-8"))["fields"]
    if "assessment"
    in " ".join(
        [
            *(str(entry.get(k) or "") for k in ("name", "description", "category")),
            *(str(alias) for alias in entry.get("aliases", ())),
        ]
    ).lower()
)


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


generator = _load("generate_skill_fields", ROOT / "scripts/generate_skill_fields.py")


def test_explain_known_and_unknown():
    catalog = fields.load_catalog(SKILL_FIELDS)
    result = fields.explain(catalog, ["parval", "owner", "notafield", "owner"])
    # Found entries keep request order (and repeats); unknown names are reported separately.
    assert [f["name"] for f in result["found"]] == ["parval", "owner", "owner"]
    assert result["found"][1] == OWNER
    assert result["unknown"] == ["notafield"]


def test_search_matches_description_case_insensitive():
    catalog = fields.load_catalog(SKILL_FIELDS)
    hits = fields.search(catalog, "ASSESSMENT")
    assert ASSESSMENT_HITS and [h["name"] for h in hits] == ASSESSMENT_HITS
    assert fields.search(catalog, "no-such-field-term") == []
    # A term found only in a category (not in the name) still matches.
    assert OWNER in fields.search(catalog, "ownership")


def _expected_compact(entries: list[dict]) -> list[dict]:
    out = []
    for entry in sorted(entries, key=lambda item: item["name"]):
        compact = {key: entry.get(key) for key in fields.BASE_KEYS}
        for key in fields.OPTIONAL_KEYS:
            value = entry.get(key)
            if value is not None and value != []:
                compact[key] = value
        out.append(compact)
    return out


def test_compact_and_full_catalogs_agree():
    source = ROOT / "src/regrid/data/parcel_fields.json"
    assert fields.DEFAULT_CATALOG == source
    for schema_name in fields.SCHEMAS:
        sdk_path = ROOT / "src/regrid/data" / fields.DATA_FILES[schema_name]
        skill_path = SKILL / "references" / fields.REF_FILES[schema_name]
        entries = json.loads(sdk_path.read_text(encoding="utf-8"))["fields"]
        expected = _expected_compact(entries)
        assert fields.load_catalog(skill_path) == expected, schema_name
        assert fields.load_catalog(sdk_path) == expected, schema_name


def test_optional_keys_and_legacy_catalog_compatibility(tmp_path):
    catalog = fields.load_catalog(SKILL_FIELDS)
    explained = fields.explain(catalog, ["ogc_fid", "census_unified_school_district"])["found"]
    ogc_fid, school = explained
    assert ogc_fid["queryable"] is False
    assert ogc_fid["standardized"] == "yes"
    assert ogc_fid["preferred_alternatives"] == ["ll_uuid"]
    assert "queryable" not in school
    assert school["standardized"] == "yes"
    assert "preferred_alternatives" not in school

    legacy = tmp_path / "legacy.json"
    legacy_entry = {
        "name": "owner",
        "datatype": "text",
        "tier": "standard",
        "category": "Ownership",
        "description": "Legacy owner record",
    }
    legacy.write_text(json.dumps({"fields": [legacy_entry]}), encoding="utf-8")
    assert fields.load_catalog(legacy) == [legacy_entry]


def test_skill_catalog_is_current():
    assert generator.main(["--check"]) == 0


def _copy_all_data_catalogs(tmp_path: Path) -> None:
    data_dir = tmp_path / "src/regrid/data"
    data_dir.mkdir(parents=True)
    for source_rel, _ in generator.CATALOGS:
        (tmp_path / source_rel).write_bytes((ROOT / source_rel).read_bytes())


def test_generator_detects_stale_and_writes(tmp_path, capsys):
    _copy_all_data_catalogs(tmp_path)
    assert generator.main(["--check"], root=tmp_path) == 1
    out = capsys.readouterr().out
    assert "fields.json" in out and "zoning_fields.json" in out and "are stale" in out
    assert generator.main([], root=tmp_path) == 0
    for _, target_rel in generator.CATALOGS:
        assert (tmp_path / target_rel).read_bytes() == (ROOT / target_rel).read_bytes()
    assert generator.main(["--check"], root=tmp_path) == 0


def test_generator_aborts_before_writing_if_any_source_is_missing(tmp_path):
    _copy_all_data_catalogs(tmp_path)
    (tmp_path / "src/regrid/data/zoning_fields.json").unlink()
    with pytest.raises(FileNotFoundError):
        generator.main([], root=tmp_path)
    assert not (tmp_path / generator.TARGET).exists()


def test_generator_writes_lf_and_check_rejects_crlf(tmp_path, capsys):
    _copy_all_data_catalogs(tmp_path)
    assert generator.main([], root=tmp_path) == 0
    for _, target_rel in generator.CATALOGS:
        target = tmp_path / target_rel
        lf_bytes = target.read_bytes()
        assert b"\r\n" not in lf_bytes
    for stale_rel in (generator.TARGET, generator.CATALOGS[1][1]):
        target = tmp_path / stale_rel
        lf_bytes = target.read_bytes()
        target.write_bytes(lf_bytes.replace(b"\n", b"\r\n"))
        assert generator.main(["--check"], root=tmp_path) == 1
        assert stale_rel.name in capsys.readouterr().out
        target.write_bytes(lf_bytes)


def test_load_catalog_rejects_bad_documents(tmp_path):
    bad = tmp_path / "bad.json"
    for body in ('{"fields": 3}', "[]", '{"fields": [1]}'):
        bad.write_text(body)
        with pytest.raises(ValueError, match="^Unrecognized field catalog format$"):
            fields.load_catalog(bad)


def test_main_explain_and_search(capsys):
    assert fields.main(["explain", "owner", "zzz", "--catalog", str(SKILL_FIELDS)]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"found": [OWNER], "unknown": ["zzz"]}
    assert captured.err == ""
    assert fields.main(["search", "assessment", "--catalog", str(SKILL_FIELDS)]) == 0
    matches = json.loads(capsys.readouterr().out)["matches"]
    assert [m["name"] for m in matches] == ASSESSMENT_HITS


def test_main_default_catalog_and_errors(tmp_path, capsys):
    assert fields.main(["explain", "owner"]) == 0
    assert json.loads(capsys.readouterr().out) == {"found": [OWNER], "unknown": []}
    missing = tmp_path / "none.json"
    assert fields.main(["explain", "owner", "--catalog", str(missing)]) == 1
    captured = capsys.readouterr()
    assert captured.err == f"fields: [Errno 2] No such file or directory: {str(missing)!r}\n"
    assert captured.out == ""


def test_default_catalog_prefers_references_then_packaged_data(tmp_path):
    here = tmp_path / "pkg" / "offline"
    here.mkdir(parents=True)
    with pytest.raises(FileNotFoundError, match="No field catalog found"):
        fields.default_catalog(here)
    data = here.parent / "data"
    data.mkdir()
    (data / "parcel_fields.json").write_text("{}")
    assert fields.default_catalog(here) == data / "parcel_fields.json"
    refs = here.parent / "references"
    refs.mkdir()
    (refs / "fields.json").write_text("{}")
    assert fields.default_catalog(here) == refs / "fields.json"


def test_main_reports_missing_default_catalog(monkeypatch, capsys):
    def missing(*args):
        raise FileNotFoundError("No field catalog found")

    monkeypatch.setattr(fields, "default_catalog", missing)
    assert fields.main(["search", "owner"]) == 1
    captured = capsys.readouterr()
    assert captured.err == "fields: No field catalog found\n"
    assert captured.out == ""


def test_fields_helper_runs_from_extracted_archive(tmp_path):
    builder = _load("fields_test_builder", ROOT / "scripts/build_claude_plugins.py")
    archives = builder.build(ROOT / "plugins/regrid-research", tmp_path / "archives")
    with ZipFile(archives[-1]) as archive:
        archive.extractall(tmp_path / "extracted")
    helper = tmp_path / "extracted/property-research/scripts/fields.py"
    result = subprocess.run(
        [sys.executable, "-I", str(helper), "explain", "owner"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"found": [OWNER], "unknown": []}
    for schema_name, field_name in (
        ("zoning", "max_far"),
        ("building", "ed_max_height"),
        ("address", "regrid_address_uuid"),
        ("enhanced_ownership", "eo_deedowner"),
    ):
        addon = subprocess.run(
            [sys.executable, "-I", str(helper), "--schema", schema_name, "explain", field_name],
            capture_output=True,
            text=True,
            cwd=tmp_path,
        )
        assert addon.returncode == 0, addon.stderr
        assert [f["name"] for f in json.loads(addon.stdout)["found"]] == [field_name]
    combined = subprocess.run(
        [sys.executable, "-I", str(helper), "--schema", "all", "explain", "ll_uuid"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert combined.returncode == 0, combined.stderr
    assert [f["schema"] for f in json.loads(combined.stdout)["found"]] == [
        "address",
        "enhanced_ownership",
        "parcel",
    ]


@pytest.mark.parametrize(
    ("schema_name", "field_name", "search_term", "expected_count"),
    [
        ("zoning", "max_far", "setback", 26),
        ("building", "ed_max_height", "elevation", 19),
        ("address", "regrid_address_uuid", "usps", 37),
        ("enhanced_ownership", "eo_deedowner", "deed", 60),
    ],
)
def test_main_addon_schemas_before_and_after_subcommand(
    capsys, schema_name, field_name, search_term, expected_count
):
    assert len(fields.load_schema(schema_name)) == expected_count
    assert fields.main(["--schema", schema_name, "explain", field_name]) == 0
    first = json.loads(capsys.readouterr().out)
    assert [f["name"] for f in first["found"]] == [field_name]
    assert "schema" not in first["found"][0]

    assert fields.main(["explain", field_name, "--schema", schema_name]) == 0
    assert json.loads(capsys.readouterr().out) == first

    assert fields.main(["--schema", schema_name, "search", search_term]) == 0
    hits = json.loads(capsys.readouterr().out)["matches"]
    assert hits and all("schema" not in h for h in hits)
    assert fields.main(["search", search_term, "--schema", schema_name]) == 0
    assert json.loads(capsys.readouterr().out)["matches"] == hits


def test_main_schema_all_tags_entries_and_retains_overlapping_names(capsys):
    combined = fields.load_schema("all")
    assert len(combined) == 169 + 26 + 19 + 37 + 60
    assert (
        fields.main(["--schema", "all", "explain", "ll_uuid", "max_far", "ll_uuid", "notafield"])
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["unknown"] == ["notafield"]
    assert [(f["name"], f["schema"]) for f in payload["found"]] == [
        ("ll_uuid", "address"),
        ("ll_uuid", "enhanced_ownership"),
        ("ll_uuid", "parcel"),
        ("max_far", "zoning"),
        ("ll_uuid", "address"),
        ("ll_uuid", "enhanced_ownership"),
        ("ll_uuid", "parcel"),
    ]
    assert fields.main(["search", "zoning_code_link", "--schema", "all"]) == 0
    matches = json.loads(capsys.readouterr().out)["matches"]
    assert [(m["name"], m["schema"]) for m in matches] == [
        ("zoning_code_link", "parcel"),
        ("zoning_code_link", "zoning"),
    ]


def test_schema_errors_and_catalog_conflict(tmp_path, capsys):
    for bad_schema in ("bogus", ["parcel"]):
        with pytest.raises(ValueError, match="Unknown schema"):
            fields.default_catalog(schema=bad_schema)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="Unknown schema"):
            fields.load_schema(bad_schema)  # type: ignore[arg-type]
    for argv in (
        ["--schema", "zoning", "explain", "max_far", "--catalog", str(SKILL_FIELDS)],
        ["--catalog", str(SKILL_FIELDS), "explain", "max_far", "--schema", "zoning"],
        ["--schema", "parcel", "--catalog", "", "explain", "owner"],
    ):
        assert fields.main(argv) == 1
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == "fields: Cannot combine --catalog with --schema\n"
    assert fields.main(["--catalog", "", "explain", "owner"]) == 1
    assert capsys.readouterr().err == "fields: Catalog path cannot be empty\n"
    assert fields.main(["--catalog", str(SKILL_FIELDS), "explain", "owner"]) == 0
    assert json.loads(capsys.readouterr().out) == {"found": [OWNER], "unknown": []}
    with pytest.raises(SystemExit) as exc:
        fields.main(["--schema", "bogus", "explain", "owner"])
    assert exc.value.code == 2

    # Per-schema default_catalog/load_schema with explicit `here`
    here = tmp_path / "pkg" / "offline"
    here.mkdir(parents=True)
    data = here.parent / "data"
    data.mkdir()
    entry = {"name": "max_far", "datatype": "double precision", "description": "FAR"}
    (data / "zoning_fields.json").write_text(json.dumps({"fields": [entry]}), encoding="utf-8")
    assert fields.default_catalog(here, "zoning") == data / "zoning_fields.json"
    assert fields.load_schema("zoning", here=here) == [
        {
            "name": "max_far",
            "datatype": "double precision",
            "tier": None,
            "category": None,
            "description": "FAR",
        }
    ]


def test_custom_catalog_optional_keys_and_surrogate_rejection(tmp_path, capsys):
    custom = tmp_path / "custom.json"
    custom.write_text(
        json.dumps(
            {
                "fields": [
                    {
                        "name": "a_field",
                        "datatype": "text",
                        "tier": "standard",
                        "category": "Cat",
                        "description": "Desc",
                        "queryable": False,
                        "standardized": "no",
                        "preferred_alternatives": [],
                    },
                    {
                        "name": "b_field",
                        "datatype": "text",
                        "tier": "standard",
                        "category": "Cat",
                        "description": "Desc",
                        "queryable": None,
                        "standardized": None,
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    loaded = fields.load_catalog(custom)
    assert loaded[0] == {
        "name": "a_field",
        "datatype": "text",
        "tier": "standard",
        "category": "Cat",
        "description": "Desc",
        "queryable": False,
        "standardized": "no",
    }
    assert loaded[1] == {
        "name": "b_field",
        "datatype": "text",
        "tier": "standard",
        "category": "Cat",
        "description": "Desc",
    }

    surrogate = tmp_path / "surrogate.json"
    surrogate.write_text(
        '{"fields": [{"name": "bad", "datatype": "text", "description": "\\ud800"}]}',
        encoding="utf-8",
    )
    assert fields.main(["explain", "bad", "--catalog", str(surrogate)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("fields:") and len(captured.err.strip().splitlines()) == 1


@pytest.mark.parametrize("name", [["x"], None, "", 5])
def test_load_catalog_requires_string_names(tmp_path, name):
    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"fields": [{"name": name}]}))
    with pytest.raises(ValueError, match="non-empty string"):
        fields.load_catalog(path)


def test_deeply_nested_catalog_is_a_clean_error(tmp_path, capsys):
    path = tmp_path / "deep.json"
    path.write_text("[" * (DEEP_LOADS_DEPTH * 2) + "]" * (DEEP_LOADS_DEPTH * 2))
    assert fields.main(["search", "x", "--catalog", str(path)]) == 1
    err = capsys.readouterr().err
    assert err.startswith("fields:") and len(err.strip().splitlines()) == 1


@pytest.mark.parametrize("argv", [["search", "deep"], ["explain", "deep"]])
def test_deep_description_fails_cleanly_on_output(tmp_path, capsys, argv):
    # Exceeds the C-stack limit on every Python version.
    nested = "[" * DEEP_LOADS_DEPTH + "]" * DEEP_LOADS_DEPTH
    path = tmp_path / "deep.json"
    path.write_text(
        '{"fields": [{"name": "deep", "datatype": "text", "tier": "standard", "category": "Deep",'
        f' "description": {nested}}}]}}',
        encoding="utf-8",
    )
    assert fields.main([*argv, "--catalog", str(path)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("fields:") and len(captured.err.strip().splitlines()) == 1


@pytest.mark.parametrize("argv", [["search", "deep"], ["search", "no-match"], ["explain", "deep"]])
def test_deep_description_fails_cleanly_in_json_dumps(monkeypatch, capsys, argv):
    deep: list = []
    for _ in range(DEEP_DUMPS_DEPTH):
        deep = [deep]
    record = {
        "name": "deep",
        "datatype": "text",
        "tier": "standard",
        "category": "Deep",
        "description": deep,
    }
    monkeypatch.setattr(fields, "load_catalog", lambda _path: [record])
    assert fields.main(argv) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("fields:") and len(captured.err.strip().splitlines()) == 1


def test_main_rejects_empty_catalog_path(capsys):
    assert fields.main(["explain", "owner", "--catalog", ""]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "fields: Catalog path cannot be empty\n"


def test_main_does_not_catch_oserror_from_json_dumps(monkeypatch):
    def boom(*_args, **_kwargs):
        raise OSError("unexpected")

    monkeypatch.setattr(fields.json, "dumps", boom)
    with pytest.raises(OSError, match="unexpected"):
        fields.main(["explain", "owner"])


@pytest.mark.parametrize("bad_number", ["NaN", "Infinity", "-Infinity"])
@pytest.mark.parametrize("argv", [["explain", "x"], ["search", "x"]])
def test_non_finite_catalog_values_fail_cleanly_on_output(tmp_path, capsys, argv, bad_number):
    path = tmp_path / "nan.json"
    path.write_text(
        '{"fields": [{"name": "x", "datatype": "text", "tier": "standard", "category": "X",'
        f' "description": {bad_number}}}]}}',
        encoding="utf-8",
    )
    assert fields.main([*argv, "--catalog", str(path)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("fields:") and len(captured.err.strip().splitlines()) == 1


def test_module_runs_with_explicit_catalog_when_no_bundled_catalog_exists(tmp_path, capsys):
    standalone_dir = tmp_path / "pkg" / "scripts"
    standalone_dir.mkdir(parents=True)
    copy_path = standalone_dir / "fields.py"
    shutil.copy2(ROOT / "src/regrid/offline/fields.py", copy_path)
    loaded = _load("regrid_offline_fields_standalone", copy_path)
    assert loaded.DEFAULT_CATALOG == (tmp_path / "pkg" / "references" / "fields.json").resolve()
    assert loaded.main(["explain", "owner", "--catalog", str(SKILL_FIELDS)]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"found": [OWNER], "unknown": []}
    assert captured.err == ""


def test_module_entrypoint(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["fields.py", "explain", "owner"])
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(ROOT / "src/regrid/offline/fields.py"), run_name="__main__")
    assert exc.value.code == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"found": [OWNER], "unknown": []}
    assert captured.err == ""


def test_default_catalog_is_lazy_on_import(monkeypatch):
    calls: list[Path] = []
    real_is_file = Path.is_file

    def spy_is_file(self: Path) -> bool:
        calls.append(self)
        return real_is_file(self)

    monkeypatch.setattr(Path, "is_file", spy_is_file)
    loaded = _load("regrid_offline_fields_lazy_probe", ROOT / "src/regrid/offline/fields.py")
    assert calls == []
    assert loaded.DEFAULT_CATALOG == ROOT / "src/regrid/data/parcel_fields.json"
    assert len(calls) >= 1
    assert "DEFAULT_CATALOG" in dir(fields)
    with pytest.raises(AttributeError):
        _ = loaded.NOT_A_REAL_ATTRIBUTE


@pytest.mark.parametrize("argv", [["search", "deep"], ["search", "no-match"], ["explain", "deep"]])
def test_indented_output_caps_nesting_depth_before_quadratic_indent(monkeypatch, capsys, argv):
    deep: list = []
    for _ in range(1_100):
        deep = [deep]
    record = {
        "name": "deep",
        "datatype": "text",
        "tier": "standard",
        "category": "Deep",
        "description": deep,
    }
    monkeypatch.setattr(fields, "load_catalog", lambda _path: [record])
    assert fields.main(argv) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("fields:") and len(captured.err.strip().splitlines()) == 1


@pytest.mark.parametrize(
    ("query", "expected_names"),
    [
        ("market value", {"parval"}),
        ("MARKET VALUE", {"parval"}),
        ("acreage", {"ll_gisacre", "deeded_acres", "gisacre"}),
        ("assessed", {"parval"}),
        ("apn", {"parcelnumb", "parcelnumb_no_formatting"}),
        ("APN", {"parcelnumb", "parcelnumb_no_formatting"}),
    ],
)
def test_search_matches_local_aliases_case_insensitively(query, expected_names):
    catalog = fields.load_catalog(SKILL_FIELDS)
    hit_names = {entry["name"] for entry in fields.search(catalog, query)}
    assert expected_names <= hit_names


def test_explain_surfaces_units_and_aliases_when_populated_and_omits_when_absent():
    catalog = fields.load_catalog(SKILL_FIELDS)
    explained = {
        entry["name"]: entry
        for entry in fields.explain(
            catalog,
            ["parval", "ll_gisacre", "owner", "account_number", "transmission_line_distance"],
        )["found"]
    }
    assert explained["parval"]["units"] == "USD"
    assert "market value" in explained["parval"]["aliases"]
    assert explained["ll_gisacre"]["units"] == "acres"
    assert "acreage" in explained["ll_gisacre"]["aliases"]
    assert "units" not in explained["owner"]
    assert explained["owner"]["aliases"] == ["property owner", "owner name"]
    assert "units" not in explained["account_number"]
    assert "aliases" not in explained["account_number"]
    assert "units" not in explained["transmission_line_distance"]
    assert "aliases" not in explained["transmission_line_distance"]


def test_legacy_catalog_without_units_or_aliases_searches_and_explains(tmp_path):
    legacy = tmp_path / "legacy.json"
    entries = [
        {
            "name": "owner",
            "datatype": "text",
            "tier": "standard",
            "category": "Ownership",
            "description": "Legacy owner record",
        },
        {
            "name": "parval",
            "datatype": "double precision",
            "tier": "standard",
            "category": "Assessment & Tax",
            "description": "Legacy total value",
            "units": None,
            "aliases": [],
        },
    ]
    legacy.write_text(json.dumps({"fields": entries}), encoding="utf-8")
    loaded = fields.load_catalog(legacy)
    assert len(loaded) == 2
    assert all("units" not in item and "aliases" not in item for item in loaded)
    assert [m["name"] for m in fields.search(loaded, "legacy owner")] == ["owner"]
    assert fields.search(loaded, "market value") == []
    assert [f["name"] for f in fields.explain(loaded, ["parval"])["found"]] == ["parval"]


def test_search_ignores_none_in_aliases(tmp_path):
    custom = tmp_path / "null_alias.json"
    custom.write_text(
        json.dumps(
            {
                "fields": [
                    {
                        "name": "parcelnumb",
                        "datatype": "text",
                        "tier": "standard",
                        "category": "Identifiers",
                        "description": "Parcel identifier",
                        "aliases": [None, "apn"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    loaded = fields.load_catalog(custom)
    assert fields.search(loaded, "none") == []
    assert [entry["name"] for entry in fields.search(loaded, "apn")] == ["parcelnumb"]
