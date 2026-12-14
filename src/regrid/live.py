"""Explicit, bounded live-service smoke test; ordinary checks exercise this module only with mocked transports."""

from __future__ import annotations

import logging
import os

from .catalog import PARCEL_FIELDS
from .client import RegridClient
from .models import ParcelResponse, SchemaResponse, UsageResponse

DEFAULT_ADDRESS = "24 pennbrook dr haddonfield nj 08033"


def report_final_usage(baseline: UsageResponse | None, final: UsageResponse) -> None:
    """Only compare counters from the same fully identified billing cycle."""
    before = baseline.usage if baseline is not None else None
    after = final.usage
    dates = after.cycle_dates
    if (
        before is not None
        and dates is not None
        and dates.begin is not None
        and dates.end is not None
        and dates == before.cycle_dates
        and before.cycle_usage is not None
        and after.cycle_usage is not None
        and before.cycle_usage.results is not None
        and after.cycle_usage.results is not None
    ):
        delta = after.cycle_usage.results - before.cycle_usage.results
        print(f"PASS final usage: observed record delta {delta}")
    else:
        print("PASS final usage: comparable record counters unavailable")
    print("NOTE usage may lag or include other clients; delta is not a billing guarantee")


def run(client: RegridClient, address: str) -> int:
    """Run at most four requests; print status and aggregate counts only."""
    stage = "public schema"
    try:
        schema = SchemaResponse.model_validate(client.schema("parcel"))
        definitions = schema.field_definitions
        if not definitions:
            print("FAIL public schema: no field definitions")
            return 1
        mismatches = sum(
            field.type is not None and field.type != PARCEL_FIELDS[name].datatype
            for name, field in definitions.items()
            if name in PARCEL_FIELDS
        )
        print(f"PASS public schema: {len(definitions)} definitions; {mismatches} type differences")
        # Report drift without treating added/removed fields as a service failure.
        if mismatches:
            print("NOTE schema differs from local catalog; typed validation may fail")
        stage = "usage baseline"
        baseline = UsageResponse.model_validate(client.usage())
        print("PASS usage baseline")
    except Exception:
        print(f"FAIL {stage}: request or response validation failed")
        return 1

    status = 0
    try:
        payload = client.address(
            address,
            limit=1,
            return_parcels=True,
            return_stacked=False,
            return_zoning=False,
            return_matched_buildings=False,
            return_matched_addresses=False,
            return_enhanced_ownership=False,
        )
        response = ParcelResponse.model_validate(payload)
        if response.parcels is None or len(response.parcels.features) != 1:
            print("FAIL parcel lookup: expected exactly one result; no expanded search attempted")
            status = 1
        else:
            properties = response.parcels.features[0].properties
            if properties is None or properties.typed_fields is None:
                print("FAIL parcel validation: missing properties or fields")
                status = 1
            else:
                print("PASS one-record lookup and typed fields (same response)")
                # Inspect the raw feature: the typed model does not retain geometry presence.
                raw_feature = payload["parcels"]["features"][0]
                if "geometry" not in raw_feature:
                    print("NOTE geometry field absent (map would fail)")
                elif raw_feature["geometry"] is None:
                    print("NOTE geometry null (no boundary on file)")
                else:
                    print("PASS geometry present")
                print("NOTE a returned result does not confirm the address is an exact match")
    except Exception:
        print("FAIL parcel lookup or typed validation")
        status = 1
    # Always attempt final usage after a potentially billable request, even on failure.
    try:
        final = UsageResponse.model_validate(client.usage())
        report_final_usage(baseline, final)
    except Exception:
        print("FAIL final usage: consumption could not be checked")
        status = 1
    return status


def main() -> int:
    """Require explicit configuration; never read .env or print exception details."""
    token = os.environ.get("REGRID_TOKEN", "").strip()
    address = os.environ.get("REGRID_LIVE_ADDRESS", "").strip() or DEFAULT_ADDRESS
    if not token or token == "replace_with_your_regrid_api_token":
        print("NOT RUN: set REGRID_TOKEN in your environment")
        return 2
    # HTTPX debug logging can reveal request details or credentials. Suppress it for this process.
    previous_level = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        with RegridClient(token, max_limit=1, default_limit=1) as client:
            return run(client, address)
    except Exception:
        print("FAIL live smoke test initialization")
        return 1
    finally:
        logging.disable(previous_level)


if __name__ == "__main__":
    raise SystemExit(main())
