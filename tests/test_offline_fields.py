"""Offline field catalog helper, generator and bundled skill copy."""

import importlib.util
import json
import runpy
import shutil
import subprocess
import sys
from pathlib import Path
from types import MappingProxyType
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
    valid_query = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            str(helper),
            "validate-query",
            "--fields",
            '{"geoid":{"eq":"48113"}}',
        ],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert valid_query.returncode == 0, valid_query.stderr
    assert valid_query.stderr == ""
    assert json.loads(valid_query.stdout) == {
        "valid": True,
        "country": "us",
        "paging": False,
        "validate_fields": True,
    }
    bad_paging = subprocess.run(
        [
            sys.executable,
            "-I",
            str(helper),
            "validate-query",
            "--fields",
            '{"ll_gisacre":{"order":"ASC"}}',
            "--paging",
        ],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert bad_paging.returncode == 1
    assert bad_paging.stdout == ""
    assert bad_paging.stderr == "fields: Query filters are incompatible with offset_id paging\n"
    bad_schema = subprocess.run(
        [
            sys.executable,
            "-I",
            str(helper),
            "validate-query",
            "--schema",
            "zoning",
            "--fields",
            '{"geoid":{"eq":"48113"}}',
        ],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert bad_schema.returncode == 1
    assert bad_schema.stdout == ""
    assert bad_schema.stderr == "fields: Query validation applies to the US parcel schema only\n"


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


def test_fields_module_runs_with_warnings_as_errors():
    result = subprocess.run(
        [sys.executable, "-W", "error", "-m", "regrid.offline.fields", "explain", "owner"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert json.loads(result.stdout) == {"found": [OWNER], "unknown": []}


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


def test_validate_query_cli_happy_paths_and_file_input(tmp_path, capsys):
    assert fields.main(["validate-query", "--fields", '{"geoid":{"eq":"48113"}}']) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == {
        "valid": True,
        "country": "us",
        "paging": False,
        "validate_fields": True,
    }

    filters_file = tmp_path / "filters.json"
    filters_file.write_text(
        json.dumps(
            {
                "geoid": {"eq": "48113"},
                "ll_gisacre": {"between": [1, 2.5]},
                "struct": {"eq": False, "isnull": True},
                "zoning": {"between": ["RS-1", "RS-9"]},
            }
        ),
        encoding="utf-8",
    )
    assert (
        fields.main(
            [
                "--schema",
                "parcel",
                "validate-query",
                "--fields",
                f"@{filters_file}",
                "--paging",
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == {
        "valid": True,
        "country": "us",
        "paging": True,
        "validate_fields": True,
    }

    # --catalog works before or after validate-query against compact references/fields.json
    for argv in (
        [
            "validate-query",
            "--catalog",
            str(SKILL_FIELDS),
            "--fields",
            '{"zoning":{"order":"DESC"},"usps_vacancy":{"eq":"Y"},"rdi":{"ne":"N"}}',
        ],
        [
            "--catalog",
            str(SKILL_FIELDS),
            "validate-query",
            "--fields",
            '{"zoning":{"order":"DESC"},"usps_vacancy":{"eq":"Y"},"rdi":{"ne":"N"}}',
        ],
    ):
        assert fields.main(argv) == 0
        assert json.loads(capsys.readouterr().out)["valid"] is True


@pytest.mark.parametrize(
    "school_field",
    [
        "census_elementary_school_district",
        "census_secondary_school_district",
        "census_unified_school_district",
    ],
)
def test_validate_query_three_state_queryable_parity_on_both_catalogs(school_field, capsys):
    sdk_catalog = ROOT / "src/regrid/data/parcel_fields.json"
    for catalog_path in (SKILL_FIELDS, sdk_catalog):
        payload = json.dumps({school_field: {"eq": "District 1"}})
        # queryable: null / omitted fails by default
        assert (
            fields.main(["validate-query", "--catalog", str(catalog_path), "--fields", payload])
            == 1
        )
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == "fields: Field is not queryable in the local catalog\n"
        # allowed with --allow-unknown-fields
        assert (
            fields.main(
                [
                    "validate-query",
                    "--catalog",
                    str(catalog_path),
                    "--fields",
                    payload,
                    "--allow-unknown-fields",
                ]
            )
            == 0
        )
        assert json.loads(capsys.readouterr().out)["valid"] is True
        # still rejects order with --paging even when --allow-unknown-fields is set
        order_payload = json.dumps({school_field: {"order": "ASC"}})
        assert (
            fields.main(
                [
                    "validate-query",
                    "--catalog",
                    str(catalog_path),
                    "--fields",
                    order_payload,
                    "--allow-unknown-fields",
                    "--paging",
                ]
            )
            == 1
        )
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == "fields: Query filters are incompatible with offset_id paging\n"

    # Explicitly non-queryable fields ALWAYS fail even with --allow-unknown-fields.
    for non_queryable in ("usecode", "ogc_fid", "tax_id"):
        assert (
            fields.main(
                [
                    "validate-query",
                    "--catalog",
                    str(SKILL_FIELDS),
                    "--fields",
                    json.dumps({non_queryable: {"eq": "secret-val"}}),
                    "--allow-unknown-fields",
                ]
            )
            == 1
        )
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == "fields: Field is not queryable in the local catalog\n"
        assert "secret-val" not in captured.err


@pytest.mark.parametrize(
    "bad_schema", ["zoning", "building", "address", "enhanced_ownership", "all"]
)
def test_validate_query_rejects_non_parcel_schemas_and_catalog_conflicts(bad_schema, capsys):
    for argv in (
        ["--schema", bad_schema, "validate-query", "--fields", '{"geoid":{"eq":"48113"}}'],
        ["validate-query", "--schema", bad_schema, "--fields", '{"geoid":{"eq":"48113"}}'],
    ):
        assert fields.main(argv) == 1
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == "fields: Query validation applies to the US parcel schema only\n"

    assert (
        fields.main(
            [
                "--schema",
                bad_schema,
                "--catalog",
                str(SKILL_FIELDS),
                "validate-query",
                "--fields",
                '{"geoid":{"eq":"48113"}}',
            ]
        )
        == 1
    )
    assert capsys.readouterr().err == "fields: Cannot combine --catalog with --schema\n"

    with pytest.raises(SystemExit) as exc:
        fields.main(["validate-query"])
    assert exc.value.code == 2


@pytest.mark.parametrize(
    ("raw_json", "expected_err"),
    [
        ("not-json", "fields: Expected valid JSON or @file containing JSON\n"),
        ("[]", "fields: JSON input must be an object\n"),
        ('{"geoid":{"eq":NaN}}', "fields: Expected valid JSON or @file containing JSON\n"),
        ('{"geoid":{"eq":Infinity}}', "fields: Expected valid JSON or @file containing JSON\n"),
        ('{"geoid":{"eq":-Infinity}}', "fields: Expected valid JSON or @file containing JSON\n"),
        ('{"ll_gisacre":{"eq":1e400}}', "fields: Expected valid JSON or @file containing JSON\n"),
        (
            '{"ll_gisacre":{"eq":' + ("9" * 5000) + "}}",
            "fields: Expected valid JSON or @file containing JSON\n",
        ),
        (
            '\ufeff{"geoid":{"eq":"48113"}}',
            "fields: Expected valid JSON or @file containing JSON\n",
        ),
        ('{"owner":{"eq":"secret-\\ud800"}}', "fields: Invalid Regrid request parameters\n"),
        ("{}", "fields: Invalid Regrid request parameters\n"),
        ('{"owner":{}}', "fields: Invalid Regrid request parameters\n"),
        ('{"owner\\n":{"eq":"secret"}}', "fields: Invalid Regrid request parameters\n"),
        ('{"owner":{"eq\\n":"secret"}}', "fields: Invalid Regrid request parameters\n"),
        ('{"1bad":{"eq":"secret"}}', "fields: Invalid Regrid request parameters\n"),
        ('{"owner":{"EQ":"secret"}}', "fields: Invalid Regrid request parameters\n"),
        (
            json.dumps({f"f_{i}": {"eq": "secret"} for i in range(5)}),
            "fields: Invalid Regrid request parameters\n",
        ),
        (
            '{"owner":{"ilike":"secret"},"rdi":{"ilike":"R"}}',
            "fields: Operator is not supported for this catalog field\n",
        ),
        (
            '{"usps_vacancy":{"eq":true}}',
            "fields: Invalid value or pagination combination for catalog operator\n",
        ),
        (
            '{"ll_gisacre":{"eq":true}}',
            "fields: Invalid value or pagination combination for catalog operator\n",
        ),
        (
            '{"ll_gisacre":{"between":[1]}}',
            "fields: Invalid value or pagination combination for catalog operator\n",
        ),
        (
            '{"owner":{"in":[]}}',
            "fields: Invalid value or pagination combination for catalog operator\n",
        ),
        (
            '{"struct":{"eq":"true"}}',
            "fields: Invalid value or pagination combination for catalog operator\n",
        ),
        (
            '{"ll_gisacre":{"order":"UP"}}',
            "fields: Invalid value or pagination combination for catalog operator\n",
        ),
    ],
)
def test_validate_query_cli_rejects_invalid_inputs_without_value_echo(
    raw_json, expected_err, capsys
):
    assert fields.main(["validate-query", "--fields", raw_json]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == expected_err
    assert "secret" not in captured.err


def test_validate_query_cli_rejects_missing_or_deep_fields_files(tmp_path, monkeypatch, capsys):
    missing = tmp_path / "missing-secret-path.json"
    assert fields.main(["validate-query", "--fields", f"@{missing}"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "fields: Expected valid JSON or @file containing JSON\n"
    assert "missing-secret-path" not in captured.err

    assert fields.main(["validate-query", "--fields", "@"]) == 1
    assert capsys.readouterr().err == "fields: Expected valid JSON or @file containing JSON\n"

    assert fields.main(["validate-query", "--fields", f"@{tmp_path}"]) == 1
    assert capsys.readouterr().err == "fields: Expected valid JSON or @file containing JSON\n"

    assert fields.main(["validate-query", "--fields", "@bad\x00path.json"]) == 1
    assert capsys.readouterr().err == "fields: Expected valid JSON or @file containing JSON\n"

    bad_utf8 = tmp_path / "bad-utf8.json"
    bad_utf8.write_bytes(b"\xff\xfe")
    assert fields.main(["validate-query", "--fields", f"@{bad_utf8}"]) == 1
    assert capsys.readouterr().err == "fields: Expected valid JSON or @file containing JSON\n"

    # Depth 999 hits json.loads RecursionError on Python 3.11 and _check_json_depth on 3.12+.
    depth_999 = tmp_path / "depth_999.json"
    depth_999.write_text(
        '{"future":{"eq":' + "[" * 999 + "]" * 999 + "}}",
        encoding="utf-8",
    )
    assert (
        fields.main(["validate-query", "--fields", f"@{depth_999}", "--allow-unknown-fields"]) == 1
    )
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err in {
        "fields: Expected valid JSON or @file containing JSON\n",
        "fields: Invalid Regrid request parameters\n",
    }

    deep_file = tmp_path / "deep.json"
    deep_file.write_text(
        '{"owner":{"eq":' + "[" * DEEP_LOADS_DEPTH + "]" * DEEP_LOADS_DEPTH + "}}",
        encoding="utf-8",
    )
    assert fields.main(["validate-query", "--fields", f"@{deep_file}"]) == 1
    assert capsys.readouterr().err == "fields: Expected valid JSON or @file containing JSON\n"

    # Deterministically exercise _check_json_depth via CLI validate-query on all Python versions.
    deep_obj: list[object] = []
    for _ in range(1_050):
        deep_obj = [deep_obj]
    monkeypatch.setattr(fields, "_load_json_object", lambda _raw: {"future": {"eq": deep_obj}})
    assert fields.main(["validate-query", "--fields", "{}", "--allow-unknown-fields"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "fields: Invalid Regrid request parameters\n"


def test_validate_filter_structure_direct_edge_cases_and_no_context():
    # MappingProxyType at top two levels normalizes to plain dicts without mutating caller input.
    proxy = MappingProxyType({"owner": MappingProxyType({"eq": "SMITH"})})
    assert fields.validate_filter_structure(proxy) == {"owner": {"eq": "SMITH"}}

    deep: list[object] = []
    for _ in range(1_050):
        deep = [deep]
    cyclic: list[object] = []
    cyclic.append(cyclic)
    for bad in (
        None,
        "owner",
        [],
        {},
        {1: {"eq": "x"}},
        {"owner": "eq"},
        {"owner": {1: "x"}},
        {"owner\n": {"eq": "x"}},
        {"owner": {"eq\n": "x"}},
        {"owner\u00e9": {"eq": "x"}},
        {"owner": {"eq": float("nan")}},
        {"owner": {"eq": float("inf")}},
        {"owner": {"eq": "secret-\ud800"}},
        {"owner": {"eq": 10**5000}},
        {"owner": {"eq": object()}},
        {"owner": {"eq": MappingProxyType({"nested": "x"})}},
        {"owner": {"eq": deep}},
        {"owner": {"eq": cyclic}},
        {f"f_{i}": {"eq": "x"} for i in range(5)},
    ):
        with pytest.raises(ValueError, match="^Invalid Regrid request parameters$") as caught:
            fields.validate_filter_structure(bad)
        assert "secret" not in str(caught.value)
        assert caught.value.__context__ is None
        assert caught.value.__cause__ is None


def test_validate_catalog_and_query_filters_malformed_catalogs_and_flags(tmp_path, capsys):
    catalog = fields.load_catalog(SKILL_FIELDS)
    with pytest.raises(ValueError, match="^The field catalog currently covers US queries only$"):
        fields.validate_catalog_filters({"owner": {"eq": "x"}}, catalog=catalog, country="ca")
    with pytest.raises(ValueError, match="^Catalog validation flags must be booleans$"):
        fields.validate_catalog_filters(
            {"owner": {"eq": "x"}},
            catalog=catalog,
            allow_unknown="true",  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError, match="^Catalog validation flags must be booleans$"):
        fields.validate_catalog_filters(
            {"owner": {"eq": "x"}},
            catalog=catalog,
            paging=1,  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError, match="^Catalog validation flags must be booleans$"):
        fields.validate_query_filters(
            {"owner": {"eq": "x"}},
            catalog=catalog,
            allow_unknown=1,  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError, match="^paging must be a boolean$"):
        fields.validate_query_filters(
            {"owner": {"eq": "x"}},
            catalog=catalog,
            allow_unknown="true",  # type: ignore[arg-type]
            paging="true",  # type: ignore[arg-type]
        )
    # Direct non-finite float rejected even when validate_catalog_filters is called directly.
    for bad_float in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(
            ValueError, match="^Invalid value or pagination combination for catalog operator$"
        ):
            fields.validate_catalog_filters({"ll_gisacre": {"eq": bad_float}}, catalog=catalog)

    # Malformed catalogs rejected cleanly
    for bad_catalog in ("not-a-catalog", 42, ["not-a-mapping"], {"owner": "not-a-mapping"}):
        with pytest.raises(ValueError, match="^Unrecognized field catalog format$"):
            fields.validate_catalog_filters(
                {"owner": {"eq": "x"}},
                catalog=bad_catalog,  # type: ignore[arg-type]
            )
    with pytest.raises(
        ValueError, match="^Each field catalog entry needs a non-empty string name$"
    ):
        fields.validate_catalog_filters({"owner": {"eq": "x"}}, catalog=[{"name": ""}])
    with pytest.raises(ValueError, match="^Duplicate field name in catalog$"):
        fields.validate_catalog_filters(
            {"dup_f": {"eq": "x"}},
            catalog=[
                {"name": "dup_f", "datatype": "text", "queryable": False},
                {"name": "dup_f", "datatype": "text", "queryable": True},
            ],
        )

    # Duplicate field names in custom catalog JSON fail via CLI too.
    dup_path = tmp_path / "dup.json"
    dup_path.write_text(
        json.dumps(
            {
                "fields": [
                    {"name": "dup_f", "datatype": "text", "queryable": False},
                    {"name": "dup_f", "datatype": "text", "queryable": True},
                ]
            }
        ),
        encoding="utf-8",
    )
    assert (
        fields.main(
            ["validate-query", "--catalog", str(dup_path), "--fields", '{"dup_f":{"eq":"x"}}']
        )
        == 1
    )
    assert capsys.readouterr().err == "fields: Duplicate field name in catalog\n"

    # Non-boolean truthy queryable values in custom catalogs never pass as queryable or unknown.
    for bad_queryable in (1, "true"):
        custom = tmp_path / "truthy.json"
        custom.write_text(
            json.dumps(
                {"fields": [{"name": "custom_f", "datatype": "text", "queryable": bad_queryable}]}
            ),
            encoding="utf-8",
        )
        assert (
            fields.main(
                [
                    "validate-query",
                    "--catalog",
                    str(custom),
                    "--fields",
                    '{"custom_f":{"eq":"x"}}',
                    "--allow-unknown-fields",
                ]
            )
            == 1
        )
        assert capsys.readouterr().err == "fields: Field is not queryable in the local catalog\n"

    # Custom catalog with timestamp with time zone accepts ordered string operators and rejects ilike.
    tz_catalog = [{"name": "custom_ts", "datatype": "timestamp with time zone", "queryable": True}]
    fields.validate_query_filters(
        {"custom_ts": {"gte": "2026-01-01T00:00:00Z", "order": "DESC"}},
        catalog=tz_catalog,
    )
    with pytest.raises(ValueError, match="^Operator is not supported for this catalog field$"):
        fields.validate_query_filters({"custom_ts": {"ilike": "2026"}}, catalog=tz_catalog)

    # Missing, blank, or non-string datatype on a queryable: true custom catalog entry fails cleanly.
    for bad_dt in (None, "", "   ", "\t\n", 123):
        bad_dt_path = tmp_path / "bad_dt.json"
        bad_dt_path.write_text(
            json.dumps({"fields": [{"name": "custom_f", "datatype": bad_dt, "queryable": True}]}),
            encoding="utf-8",
        )
        assert (
            fields.main(
                [
                    "validate-query",
                    "--catalog",
                    str(bad_dt_path),
                    "--fields",
                    '{"custom_f":{"eq":"x"}}',
                ]
            )
            == 1
        )
        assert capsys.readouterr().err == "fields: Catalog field is missing a valid datatype\n"


@pytest.mark.parametrize("from_file", [False, True])
def test_standalone_rejects_duplicate_operators(tmp_path, capsys, from_file):
    raw = r'{"geoid":{"eq":"private","\u0065q":"48113"}}'
    if from_file:
        path = tmp_path / "filters.json"
        path.write_text(raw, encoding="utf-8")
        raw = f"@{path}"
    assert fields.main(["validate-query", "--fields", raw]) == 1
    captured = capsys.readouterr()
    assert not captured.out
    assert "Expected valid JSON" in captured.err
    assert "private" not in captured.err


@pytest.fixture(params=["parcel", "skill"])
def field_generator(request, tmp_path):
    if request.param == "skill":
        _copy_all_data_catalogs(tmp_path)
        return generator, tmp_path / generator.TARGET
    module = _load("generate_parcel_fields", ROOT / "scripts/generate_parcel_fields.py")
    return module, tmp_path / "src/regrid/parcel_fields.py"


def test_generator_replaces_hard_link_without_overwriting_other_file(field_generator, tmp_path):
    module, target = field_generator
    target.parent.mkdir(parents=True)
    original = tmp_path / "original"
    original.write_bytes(b"unrelated")
    target.hardlink_to(original)
    assert module.main([], root=tmp_path) == 0
    assert original.read_bytes() == b"unrelated"
    assert module.main(["--check"], root=tmp_path) == 0


def test_generator_bounds_stale_output_reads(field_generator, tmp_path, monkeypatch):
    module, target = field_generator
    assert module.main([], root=tmp_path) == 0
    expected_size = target.stat().st_size
    with target.open("ab") as stream:
        stream.write(b"x" * 100_000)

    original_open = Path.open

    def observe(path, *args, **kwargs):
        stream = original_open(path, *args, **kwargs)
        if path == target:
            read = stream.read

            def bounded_read(size=-1):
                assert 0 <= size <= expected_size + 1
                return read(size)

            stream.read = bounded_read
        return stream

    monkeypatch.setattr(Path, "open", observe)
    assert module.main(["--check"], root=tmp_path) == 1


def test_catalog_duplicate_queryable_cannot_reverse_restriction(tmp_path, capsys):
    path = tmp_path / "catalog.json"
    path.write_text(
        '{"fields":[{"name":"owner","datatype":"text","queryable":false,"queryable":true}]}',
        encoding="utf-8",
    )
    args = ["validate-query", "--catalog", str(path), "--fields", '{"owner":{"eq":"Example"}}']
    assert fields.main(args) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "Duplicate JSON object key" in output.err


def test_explain_reports_stdout_encoding_failure(monkeypatch, capsys):
    import io

    with monkeypatch.context() as patch:
        patch.setattr(sys, "stdout", io.TextIOWrapper(io.BytesIO(), encoding="ascii"))
        assert fields.main(["explain", "café"]) == 1
    assert "fields:" in capsys.readouterr().err
