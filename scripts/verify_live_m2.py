"""Verify a bounded real Census bulk ETL and incremental updates.

This opt-in script downloads the sources named by the supplied configuration.
Its default example uses 24 public ACS tables and no Census API key. It compares
every selected estimate and MOE with the original downloaded table fields.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from census_etl.archive import Archive
from census_etl.config import load_config
from census_etl.etl import run_etl
from census_etl.files import utc_now, write_json
from census_etl.pipeline import verify_archive
from census_etl.warehouse import Warehouse


def main() -> int:
    """Download the selected example and record direct source comparisons.

    Returns:
        Zero after all checks pass. An assertion or source failure propagates
        with the failed condition; no successful verification report is saved.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config", type=Path, default=Path("examples/bulk-six-topics.toml")
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    settings = replace(load_config(args.config), output_dir=args.output.resolve())
    earlier = replace(
        settings,
        bulk_files=tuple(item for item in settings.bulk_files if "/2023/" in item.url),
    )
    print("Acquiring 2023 official tables...", flush=True)
    first = run_etl(earlier)
    assert first["status"] == "complete", first
    assert first["publication"]["row_count"] == 26, first
    print("Extending the same snapshot with 2024 official tables...", flush=True)
    expanded = run_etl(settings)
    assert expanded["status"] == "complete", expanded
    assert expanded["publication"]["row_count"] == 52, expanded
    assert expanded["publication"]["changes"] == {
        "inserted": 26,
        "updated": 0,
        "deleted": 0,
        "unchanged": 26,
    }
    print("Repeating the complete selection from verified cache...", flush=True)
    repeated = run_etl(settings)
    assert repeated["publication"]["status"] == "unchanged", repeated
    assert (
        repeated["publication"]["generation_id"]
        == expanded["publication"]["generation_id"]
    )
    warehouse = Warehouse(settings.output_dir)
    result = warehouse.query(
        "SELECT dataset, release_year, census_geoid, variable_id, raw_estimate, raw_moe, estimate, moe, estimate_status, moe_status, topic FROM observations ORDER BY release_year, geoid, variable_id"
    )
    manifest = json.loads(Path(expanded["acquisition_manifest"]).read_bytes())
    tables = {}
    sources = []
    archive = Archive(settings.output_dir)
    for artifact in manifest["artifacts"]:
        record = artifact["record"]
        if record["kind"] != "bulk":
            continue
        context = artifact["selection_context"]
        body = archive.read(record)
        tables[context["release_year"], context["table"]] = {
            row["GEO_ID"]: row
            for row in csv.DictReader(
                io.StringIO(body.decode("utf-8-sig")), delimiter="|"
            )
        }
        sources.append(
            {
                key: record[key]
                for key in [
                    "source_url",
                    "sha256",
                    "byte_count",
                    "fetched_at",
                    "revision",
                ]
            }
        )
    scalar_checks = 0
    topics = set()
    for row in result["rows"]:
        (
            product,
            year,
            geoid,
            variable,
            raw_estimate,
            raw_moe,
            estimate,
            moe,
            estimate_status,
            moe_status,
            topic,
        ) = row
        assert product == "acs/acs1"
        table, field = variable.split("_")
        source = tables[year, table][geoid]
        original_estimate = source[f"{table}_E{field[:-1]}"]
        original_moe = source[f"{table}_M{field[:-1]}"]
        assert raw_estimate == original_estimate
        assert raw_moe == original_moe
        assert estimate_status == "valid" and estimate == Decimal(original_estimate)
        assert moe_status == "valid" and moe == Decimal(original_moe)
        scalar_checks += 2
        topics.add(topic)
    assert scalar_checks == 104
    assert topics == {
        "population",
        "households",
        "income",
        "age",
        "education",
        "housing",
    }
    report = {
        "status": "passed",
        "verified_at_utc": utc_now(),
        "evidence_type": "live",
        "source_mode": "network",
        "authenticated_api_data_tested": False,
        "records": 52,
        "municipalities": 2,
        "release_years": [2023, 2024],
        "topics": sorted(topics),
        "bulk_files": len(sources),
        "direct_source_scalar_comparisons": scalar_checks,
        "first": first,
        "expanded": expanded,
        "repeated": repeated,
        "archive_integrity": verify_archive(settings.output_dir),
        "analytical_integrity": warehouse.verify(),
        "sources": sources,
    }
    write_json(args.report, report)
    print(
        json.dumps(
            {
                "status": "passed",
                "records": 52,
                "scalar_comparisons": scalar_checks,
                "report": str(args.report.resolve()),
            },
            indent=2,
        ),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
