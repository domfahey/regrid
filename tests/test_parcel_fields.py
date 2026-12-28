"""Opt-in parcel validation must not alter the raw response contract."""

import importlib.util
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from regrid import RegridDecodeError, TypedRegridClient
from regrid.catalog import PARCEL_FIELDS
from regrid.models import ParcelProperties
from regrid.parcel_fields import ParcelFields


def test_typed_access_preserves_original_payload_and_identifier_strings():
    fields = {
        "parcelnumb": "000123-A",
        "geoid": "06037",
        "szip": "00123",
        "lat": "32.50",
        "lon": "-96.00",
        "ll_uuid": "8B6F4F51-58AD-4969-93B3-FDFB348A7084",
        "saledate": "2024-02-29",
        "ll_updated_at": "2026-07-09T13:22:32.000Z",
        "saleprice": 125000,
        "ll_gisacre": 1.25,
        "struct": True,
        "county_future_field": {"code": "001", "values": [1, None]},
    }
    payload = {"parcels": {"features": [{"properties": {"fields": fields}}]}}
    with TypedRegridClient(
        "mock-token", transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload))
    ) as client:
        response = client.address("Example")
    properties = response.parcels.features[0].properties
    typed = properties.typed_fields
    assert typed.parcelnumb == "000123-A"
    assert typed.geoid == "06037"
    assert typed.lat == "32.50"
    assert typed.ll_uuid == "8B6F4F51-58AD-4969-93B3-FDFB348A7084"
    assert isinstance(typed.saleprice, int)
    assert typed.to_dict() == fields
    assert response.to_dict() == payload
    assert properties.fields == fields


@pytest.mark.parametrize("fields", [None, {}, {"owner": None}])
def test_absent_null_and_empty_fields_are_distinct(fields):
    properties = ParcelProperties.model_validate({"fields": fields})
    typed = properties.typed_fields
    assert (typed.to_dict() if typed is not None else None) == fields
    assert properties.to_dict() == {"fields": fields}
    absent = ParcelProperties.model_validate({})
    assert absent.typed_fields is None
    assert absent.to_dict() == {}


@pytest.mark.parametrize(
    "field,value",
    [
        ("parcelnumb", 123),
        ("geoid", 6037),
        ("lat", 32.5),
        ("yearbuilt", "2001"),
        ("yearbuilt", True),
        ("yearbuilt", 2001.5),
        ("struct", "true"),
        ("struct", 1),
        ("saleprice", True),
        ("saleprice", "125000"),
        ("saleprice", float("inf")),
        ("ll_gisacre", float("nan")),
        ("saledate", "2023-02-29"),
        ("saledate", "20240709"),
        ("saledate", "2024-02-29T00:00:00Z"),
        ("ll_updated_at", "2026-07-09T12:00:00"),
        ("ll_updated_at", "not-a-timestamp"),
        ("ll_uuid", "not-a-uuid"),
        ("ll_uuid", "１" * 32),
        ("ll_uuid", "+" + "1" * 31),
        ("ll_uuid", "1_" + "1" * 30),
        ("ll_uuid", "0x" + "1" * 30),
    ],
)
def test_opt_in_rejects_bad_known_fields_without_changing_raw(field, value):
    properties = ParcelProperties.model_validate({"fields": {field: value}})
    assert properties.fields[field] is value
    with pytest.raises(RegridDecodeError, match="Parcel fields failed schema validation") as error:
        _ = properties.typed_fields
    assert error.value.__context__ is None
    assert error.value.__cause__ is None
    with pytest.raises(ValidationError):
        ParcelFields.model_validate({field: value})


def test_typed_fields_revalidates_mutations_and_recovers_after_invalid_input():
    properties = ParcelProperties(fields={"yearbuilt": 1980, "owner": "First owner"})
    original = properties.typed_fields
    assert original.yearbuilt == 1980
    properties.fields["yearbuilt"] = "private-record-value"
    with pytest.raises(RegridDecodeError) as error:
        _ = properties.typed_fields
    assert "private-record-value" not in str(error.value)
    assert error.value.__context__ is None
    assert properties.fields["yearbuilt"] == "private-record-value"

    properties.fields.update(yearbuilt=2001, owner="New owner")
    assert properties.typed_fields.to_dict() == {"yearbuilt": 2001, "owner": "New owner"}
    assert original.to_dict() == {"yearbuilt": 1980, "owner": "First owner"}


def test_generated_attributes_match_catalog_without_runtime_model_construction():
    assert set(ParcelFields.model_fields) == set(PARCEL_FIELDS)
    result = subprocess.run(
        [sys.executable, "scripts/generate_parcel_fields.py", "--check"],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "value",
    [
        "2026-07-09T13:22:32Z",
        "2026-07-09T13:22:32z",
        "2026-07-09t13:22:32Z",
        "2026-07-09T13:22:32.1Z",
        "2026-07-09T13:22:32.12Z",
        "2026-07-09T13:22:32.123Z",
        "2026-07-09T13:22:32.1234Z",
        "2026-07-09T13:22:32.123456Z",
        "2026-07-09 13:22:32+00",
        "2026-07-09T13:22:32+0000",
        "2026-07-09T13:22:32+00:00",
        "2026-07-09T13:22:32-05:00",
        "2025-03-14 09:26:53 -0400",
        "2025-03-14T09:26:53 -0400",
        "2025-03-14 09:26:53 -04:00",
        "2025-03-14 09:26:53.12 +0530",
        "2025-03-14 09:26:53 +00",
    ],
)
def test_ll_updated_at_accepts_timezone_aware_timestamps_unchanged(value):
    fields = ParcelFields.model_validate({"ll_updated_at": value})
    assert fields.ll_updated_at == value
    assert fields.to_dict() == {"ll_updated_at": value}


@pytest.mark.parametrize(
    "value",
    [
        "2026-07-09T13:22:32",
        "2026-07-09",
        "not-a-timestamp",
        "",
        "2026-07-09T13:22Z",
        "20260709T132232Z",
        "2026-07-09T13:22:32+05:30:15",
        "2026-07-09T13:22:32.Z",
        "2026-07-09T13:22:32.123456\u0667Z",
        "2026-07-09T13:22:32+24:00",
        "2026-07-09T13:22:32+05:60",
        "2026-07-09T13:22:32+05:99",
        "2026-07-09T13:22:32+0560",
        "2026-02-30T13:22:32Z",
        "2025-03-14 09:26:53 Z",
        "2025-03-14 09:26:53  -0400",
        "2025-03-14 09:26:53 -2500",
        "2025-03-14 09:26:53 -04:60",
        "2025-03-14 09:26:53 ",
        "2025-03-14 09:26:53",
    ],
)
def test_ll_updated_at_rejects_naive_date_only_and_garbage(value):
    with pytest.raises(ValidationError):
        ParcelFields.model_validate({"ll_updated_at": value})


def test_generator_checks_missing_stale_crlf_and_writes_lf(tmp_path, capsys):
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "generate_parcel_fields", root / "scripts/generate_parcel_fields.py"
    )
    assert spec and spec.loader
    generator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generator)

    assert generator.main(["--check"], root=tmp_path) == 1
    assert "stale" in capsys.readouterr().out

    assert generator.main([], root=tmp_path) == 0
    target = tmp_path / "src/regrid/parcel_fields.py"
    lf_bytes = target.read_bytes()
    assert b"\r\n" not in lf_bytes
    assert lf_bytes == (root / "src/regrid/parcel_fields.py").read_bytes()
    assert generator.main(["--check"], root=tmp_path) == 0

    target.write_text("# stale\n", encoding="utf-8")
    assert generator.main(["--check"], root=tmp_path) == 1
    assert "stale" in capsys.readouterr().out

    target.write_bytes(lf_bytes.replace(b"\n", b"\r\n"))
    assert generator.main(["--check"], root=tmp_path) == 1
    assert "stale" in capsys.readouterr().out
