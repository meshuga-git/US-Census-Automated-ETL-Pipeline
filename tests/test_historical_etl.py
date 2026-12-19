"""Exercise historical API vintages through acquisition, ETL, and all exports.

Observation values, the catalog, and Decennial metadata are explicitly
synthetic interface fixtures. The ACS 2009 B15002 metadata bytes are the
bundled official snapshot. The combined test remains labeled synthetic.
"""

from __future__ import annotations

import csv
import hashlib
import json
import urllib.request
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

import polars as pl
import pytest

from census_etl.archive import Archive
from census_etl.catalog import CATALOG_URL
from census_etl.config import load_config
from census_etl.etl import run_etl
from census_etl.http import HttpResponse, canonical_url
from census_etl.pipeline import verify_archive
from census_etl.warehouse import Warehouse


class HistoricalFixtureClient:
    """Serve clearly labeled historical interface fixtures without networking.

    Attributes:
        calls: Public request URLs served by this fixture transport.
        acs_metadata: Original published 2009 B15002 metadata bytes.
    """

    source_mode = "synthetic_historical_interface"

    def __init__(self):
        self.calls = []
        self.acs_metadata = (
            Path(__file__).parents[1]
            / "examples/official/acs2009-acs5-B15002-group.json"
        ).read_bytes()

    def get(self, url, params=None, authenticate=False):
        """Return synthetic observations and the archived ACS table definition.

        Args:
            url: Official-host URL identifying the simulated interface.
            params: Query parameters prepared by the real acquisition planner.
            authenticate: Interface compatibility flag; no key is used.

        Returns:
            A response that the caller archives as synthetic evidence.
        """
        public = canonical_url(url, params)
        self.calls.append(public)
        path = urlsplit(url).path
        if url == CATALOG_URL:
            releases = [
                ("dec/sf1", 2000),
                ("dec/sf1", 2010),
                ("dec/dhc", 2020),
                ("acs/acs5", 2009),
            ]
            payload = {
                "dataset": [
                    {
                        "c_dataset": dataset.split("/"),
                        "c_vintage": year,
                        "title": f"Synthetic {dataset} historical fixture {year}",
                    }
                    for dataset, year in releases
                ]
            }
        elif path.endswith("/geography.json"):
            payload = {"fips": [{"name": "place", "requires": ["state"]}]}
        elif path.endswith("/2009/acs/acs5/groups/B15002.json"):
            return self._response(public, self.acs_metadata)
        elif path.endswith("/variables.json"):
            year = int(path.split("/")[2])
            variables = (
                ["P1_001N", "H1_001N"] if year == 2020 else ["P001001", "H001001"]
            )
            definitions = {"NAME": {"label": "Synthetic place label", "group": "N/A"}}
            for variable in variables:
                group = (
                    variable.split("_")[0]
                    if year == 2020
                    else variable[:-3]
                    if year == 2000
                    else variable[0] + "1"
                )
                detail = {
                    "label": "Synthetic total count fixture",
                    "concept": "Synthetic historical count",
                    "group": group,
                    "predicateType": "int",
                }
                if year >= 2010:
                    annotation = variable + ("A" if year == 2020 else "ERR")
                    detail["attributes"] = annotation
                    definitions[annotation] = {
                        "label": "Synthetic annotation fixture",
                        "group": group,
                        "predicateType": "string",
                    }
                definitions[variable] = detail
            payload = {"variables": definitions}
        elif params and "get" in params:
            assert authenticate is True
            year = int(path.split("/")[2])
            headers = params["get"].split(",")
            values = []
            for field in headers:
                if field == "NAME":
                    value = "Synthetic historical municipality, Alabama"
                elif field.endswith(("ERR", "NA")):
                    value = None
                elif field.endswith(("EA", "MA")):
                    value = "N" if field.startswith("B15002_035") else None
                elif field.endswith("M"):
                    value = "-999999999" if field == "B15002_035M" else "7"
                elif field.startswith("B15002_"):
                    value = {
                        "B15002_001E": "1000",
                        "B15002_015E": "123",
                        "B15002_032E": "234",
                        "B15002_035E": "-999999999",
                    }.get(field, str(int(field[-4:-1])))
                else:
                    value = str(
                        (10000 if field.startswith("P") else 4000)
                        + (year - 2000) * (100 if field.startswith("P") else 10)
                    )
                values.append(value)
            payload = [headers + ["state", "place"], values + ["01", "00124"]]
        else:
            pytest.fail(f"The historical fixture did not expect this URL: {public}")
        return self._response(public, (json.dumps(payload) + "\n").encode())

    @staticmethod
    def _response(url, body):
        """Build a deterministic synthetic retrieval envelope."""
        return HttpResponse(
            url=url,
            body=body,
            headers={"content-type": "application/json"},
            status=200,
            attempts=1,
            fetched_at="2025-01-01T00:00:00Z",
        )


def test_historical_api_vintages_and_old_acs_companions_survive_complete_etl(
    tmp_path, monkeypatch
):
    """Preserve vintages, source definitions, qualification, and exact exports."""

    def network_forbidden(*args, **kwargs):
        pytest.fail("The explicitly synthetic historical test attempted networking.")

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", network_forbidden)
    config = tmp_path / "historical-fixture.toml"
    output = tmp_path / "historical-output"
    config.write_text(
        f"""schema_version = 1
[project]
name = "synthetic-historical-interface-test"
output_dir = {json.dumps(str(output))}
[[datasets]]
dataset = "dec/sf1"
years = [2000, 2010]
variables = ["P001001", "H001001"]
[[datasets]]
dataset = "dec/dhc"
years = [2020]
variables = ["P1_001N", "H1_001N"]
[[datasets]]
dataset = "acs/acs5"
years = [2009]
groups = ["B15002"]
[[geographies]]
level = "place"
state = "01"
code = "00124"
name = "Synthetic historical municipality"
""",
        encoding="utf-8",
    )
    settings = load_config(config)
    client = HistoricalFixtureClient()
    result = run_etl(settings, client, evidence_type="synthetic")
    assert result["status"] == "complete", result
    assert result["evidence_type"] == "synthetic"
    assert result["completed_source_requests"] == 6
    assert result["publication"]["row_count"] == 41
    assert len([url for url in client.calls if "/2009/acs/acs5?" in url]) == 3

    manifest = json.loads(Path(result["acquisition_manifest"]).read_bytes())
    assert all(
        artifact["record"]["context"]["evidence_type"] == "synthetic"
        for artifact in manifest["artifacts"]
    )
    official_metadata = next(
        artifact["record"]
        for artifact in manifest["artifacts"]
        if artifact["record"]["source_url"].endswith(
            "/2009/acs/acs5/groups/B15002.json"
        )
    )
    assert Archive(output).read(official_metadata) == client.acs_metadata
    assert (
        official_metadata["sha256"] == hashlib.sha256(client.acs_metadata).hexdigest()
    )
    warehouse = Warehouse(output)
    assert warehouse.query(
        "SELECT dataset, release_year, count(*) FROM observations GROUP BY dataset, release_year ORDER BY dataset, release_year"
    )["rows"] == [
        ["acs/acs5", 2009, 35],
        ["dec/dhc", 2020, 2],
        ["dec/sf1", 2000, 2],
        ["dec/sf1", 2010, 2],
    ]
    assert warehouse.query(
        "SELECT count(DISTINCT observation_id), count(DISTINCT geoid) FROM observations"
    )["rows"] == [[41, 1]]
    assert warehouse.query(
        "SELECT release_year, variable_id, table_id, estimate, moe, moe_status, moe_confidence_level, reference_date FROM observations WHERE dataset LIKE 'dec/%' AND variable_id LIKE 'P%' ORDER BY release_year"
    )["rows"] == [
        [
            2000,
            "P001001",
            "P001",
            Decimal("10000"),
            None,
            "not_applicable",
            None,
            "2000-04-01",
        ],
        [
            2010,
            "P001001",
            "P1",
            Decimal("11000"),
            None,
            "not_applicable",
            None,
            "2010-04-01",
        ],
        [
            2020,
            "P1_001N",
            "P1",
            Decimal("12000"),
            None,
            "not_applicable",
            None,
            "2020-04-01",
        ],
    ]
    assert warehouse.query(
        "SELECT variable_id, estimate, moe, period_start_year, period_end_year, moe_confidence_level FROM observations WHERE variable_id IN ('B15002_013E','B15002_015E','B15002_032E') ORDER BY variable_id"
    )["rows"] == [
        ["B15002_013E", Decimal("13"), Decimal("7"), 2005, 2009, Decimal("0.9")],
        ["B15002_015E", Decimal("123"), Decimal("7"), 2005, 2009, Decimal("0.9")],
        ["B15002_032E", Decimal("234"), Decimal("7"), 2005, 2009, Decimal("0.9")],
    ]
    assert warehouse.query(
        "SELECT estimate, moe, estimate_status, moe_status, raw_estimate, estimate_annotation FROM observations WHERE variable_id='B15002_035E'"
    )["rows"] == [[None, None, "suppressed", "suppressed", "-999999999", "N"]]
    definitions = json.loads(client.acs_metadata)["variables"]
    assert warehouse.query(
        "SELECT label, concept, universe FROM observations WHERE variable_id='B15002_015E'"
    )["rows"] == [
        [
            definitions["B15002_015E"]["label"],
            definitions["B15002_015E"]["concept"],
            None,
        ]
    ]
    assert warehouse.query(
        "SELECT DISTINCT state_fips, place_fips, geoid, boundary_harmonized, evidence_type FROM observations"
    )["rows"] == [["01", "00124", "0100124", False, "synthetic"]]

    receipt = result["publication"]
    parquet = pl.read_parquet(receipt["files"]["parquet"])
    assert parquet.height == 41
    assert parquet["estimate"].dtype == pl.Decimal(38, 9)
    with Path(receipt["files"]["csv"]).open(newline="", encoding="utf-8") as stream:
        csv_rows = list(csv.DictReader(stream))
    assert len(csv_rows) == 41 and {row["geoid"] for row in csv_rows} == {"0100124"}
    assert all(
        row["moe"] == "\\N" for row in csv_rows if row["dataset"].startswith("dec/")
    )
    assert warehouse.verify()["formats_equal"] is True
    assert verify_archive(output)["status"] == "verified"

    repeated_client = HistoricalFixtureClient()
    repeated = run_etl(settings, repeated_client, evidence_type="synthetic")
    assert repeated["publication"]["generation_id"] == receipt["generation_id"]
    assert repeated["publication"]["status"] == "unchanged"
    assert repeated_client.calls == [CATALOG_URL]
