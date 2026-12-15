"""Catalog correctness independent of generated response models."""

import json
from importlib.resources import files

import pytest
from pydantic import ValidationError

from regrid.catalog import (
    ADDON_SCHEMAS,
    CATALOG_VERSION,
    PARCEL_FIELDS,
    AddonCatalog,
    ParcelCatalog,
    load_addon_catalog,
    load_catalog,
)


def test_catalog_matches_supplied_snapshot_and_preserves_identifier_types():
    assert CATALOG_VERSION == "2026-07-09"
    assert len(PARCEL_FIELDS) == 169
    assert list(PARCEL_FIELDS)[0] == "ogc_fid"
    assert list(PARCEL_FIELDS)[-1] == "lowest_parcel_elevation"
    for name in ("geoid", "parcelnumb", "tax_id", "szip", "lat", "lon", "cdl_raw"):
        assert PARCEL_FIELDS[name].datatype == "text"
    assert PARCEL_FIELDS["ll_uuid"].datatype == "uuid"
    assert PARCEL_FIELDS["ll_stack_uuid"].datatype == "text"
    assert PARCEL_FIELDS["ll_gissqft"].datatype == "bigint"
    assert PARCEL_FIELDS["year_built_effective_date"].datatype == "integer"
    assert PARCEL_FIELDS["ll_updated_at"].datatype == "timestamp with time zone"


def test_tier_query_and_coverage_metadata_are_distinct():
    assert PARCEL_FIELDS["owner"].tier == "standard"
    assert PARCEL_FIELDS["zoning_type"].tier == "premium"
    assert PARCEL_FIELDS["owner"].queryable is True
    assert PARCEL_FIELDS["struct"].queryable is True
    assert PARCEL_FIELDS["tax_id"].queryable is False
    assert PARCEL_FIELDS["geoid"].coverage_column == "geoid_pct"
    assert PARCEL_FIELDS["city"].preferred_alternatives == ("scity",)


def test_catalog_entries_and_mapping_cannot_be_mutated():
    with pytest.raises(TypeError):
        PARCEL_FIELDS["owner"] = PARCEL_FIELDS["parcelnumb"]
    with pytest.raises(ValidationError, match="frozen"):
        PARCEL_FIELDS["parcelnumb"].datatype = "integer"


def test_packaged_catalog_loads_outside_repository(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    catalog = load_catalog()
    assert catalog.country == "us"
    assert catalog.metadata_reviewed_on == "2026-12-14"
    assert catalog.query_documentation_url.endswith("/filter-parcels-query-by-field")
    assert catalog.version == CATALOG_VERSION
    assert list(PARCEL_FIELDS.items()) == [(field.name, field) for field in catalog.fields]


def test_parcel_catalog_metadata_gap_fill_is_complete_and_honest():
    fields = list(PARCEL_FIELDS.values())
    assert all(f.category is not None for f in fields)
    assert all(f.standardized is not None for f in fields)
    assert all(f.source is not None for f in fields)
    assert len({f.documentation_url for f in fields}) == 15
    assert sum(f.queryable is True for f in fields) == 34
    assert sum(f.queryable is False for f in fields) == 132
    unknown_queryable = sorted(f.name for f in fields if f.queryable is None)
    assert unknown_queryable == [
        "census_elementary_school_district",
        "census_secondary_school_district",
        "census_unified_school_district",
    ]
    assert PARCEL_FIELDS["usecode"].preferred_alternatives == ("lbcs_function", "lbcs_activity")
    assert PARCEL_FIELDS["usedesc"].preferred_alternatives == ("lbcs_function", "lbcs_activity")
    assert PARCEL_FIELDS["zoning"].preferred_alternatives == ("zoning_type", "zoning_subtype")
    assert PARCEL_FIELDS["unmodified_owner"].preferred_alternatives == ("owner",)
    assert PARCEL_FIELDS["numunits"].preferred_alternatives == ("ll_address_count",)


@pytest.mark.parametrize(
    ("name", "expected_count", "sample_field"),
    [
        ("zoning", 26, "max_far"),
        ("building", 19, "ed_max_height"),
        ("address", 37, "regrid_address_uuid"),
        ("enhanced_ownership", 60, "eo_deedowner"),
    ],
)
def test_addon_catalogs_load_outside_repository_and_are_immutable(
    monkeypatch, tmp_path, name, expected_count, sample_field
):
    monkeypatch.chdir(tmp_path)
    assert name in ADDON_SCHEMAS
    catalog = load_addon_catalog(name)
    assert catalog.schema_name == name
    assert catalog.country == "us"
    assert catalog.observed_date == "2026-12-14"
    assert len(catalog.fields) == expected_count
    by_name = {f.name: f for f in catalog.fields}
    assert sample_field in by_name
    with pytest.raises(ValidationError, match="frozen"):
        by_name[sample_field].datatype = "integer"


def test_addon_catalog_validation_and_unknown_schema_rejection():
    with pytest.raises(ValueError, match="Unknown addon schema"):
        load_addon_catalog("not_a_schema")  # type: ignore[arg-type]
    raw = json.loads(
        files("regrid").joinpath("data/zoning_fields.json").read_text(encoding="utf-8")
    )
    dup = {**raw, "fields": [*raw["fields"], {**raw["fields"][0], "description": "Duplicate"}]}
    with pytest.raises(ValidationError, match="Duplicate addon field names"):
        AddonCatalog.model_validate_json(json.dumps(dup))
    bad = {**raw, "fields": [{**raw["fields"][0], "extra_key": True}]}
    with pytest.raises(ValidationError) as caught:
        AddonCatalog.model_validate_json(json.dumps(bad))
    assert caught.value.errors()[0]["loc"] == ("fields", 0, "extra_key")
    for mutated, expected_loc in (
        ({**raw, "extra_top": True}, ("extra_top",)),
        ({**raw, "country": "ca"}, ("country",)),
        ({**raw, "schema": "parcel"}, ("schema",)),
        (
            {**raw, "fields": [{**raw["fields"][0], "description": ""}]},
            ("fields", 0, "description"),
        ),
        ({**raw, "fields": [{**raw["fields"][0], "name": "BadName"}]}, ("fields", 0, "name")),
        ({**raw, "fields": [{**raw["fields"][0], "datatype": "money"}]}, ("fields", 0, "datatype")),
    ):
        with pytest.raises(ValidationError) as err:
            AddonCatalog.model_validate_json(json.dumps(mutated))
        assert err.value.errors()[0]["loc"] == expected_loc


@pytest.fixture
def catalog_data():
    return json.loads(
        files("regrid").joinpath("data/parcel_fields.json").read_text(encoding="utf-8")
    )


def test_catalog_rejects_duplicate_names_even_when_descriptions_differ(catalog_data):
    fields = catalog_data["fields"]
    fields.append({**fields[0], "description": "New description for an existing name"})
    with pytest.raises(ValidationError, match="Duplicate parcel field names"):
        ParcelCatalog.model_validate_json(json.dumps(catalog_data))


def test_catalog_rejects_unknown_alternative_alongside_known_field(catalog_data):
    catalog_data["fields"][0]["preferred_alternatives"] = ["scity", "nonexistent_field"]
    with pytest.raises(ValidationError, match="Unknown preferred parcel field"):
        ParcelCatalog.model_validate_json(json.dumps(catalog_data))


@pytest.mark.parametrize(("key", "value"), [("datatype", "money"), ("typo", True)])
def test_catalog_reports_invalid_field_metadata(catalog_data, key, value):
    catalog_data["fields"][0][key] = value
    with pytest.raises(ValidationError) as caught:
        ParcelCatalog.model_validate_json(json.dumps(catalog_data))
    assert caught.value.errors()[0]["loc"] == ("fields", 0, key)
