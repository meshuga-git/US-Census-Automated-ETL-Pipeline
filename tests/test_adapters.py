"""Test complete acquisition assembly, cached selections, and official bulk data."""

import copy
import json
from decimal import Decimal
from pathlib import Path

import pytest

from census_etl import adapters
from census_etl.adapters import assemble_cells
from census_etl.archive import Archive
from census_etl.errors import ArchiveError, ValidationError
from census_etl.http import HttpResponse, canonical_url
from census_etl.normalize import normalize_cells

PLACE = {"level": "place", "state": "01", "code": "00124", "county": None}
BULK_URL = "https://www2.census.gov/programs-surveys/acs/summary_file/2024/table-based-SF/data/1YRData/acsdt1y2024-b01003.dat"


def _store(archive, url, kind, body, context, evidence="synthetic"):
    if not isinstance(body, bytes):
        body = json.dumps(body).encode()
    response = HttpResponse(
        url=url,
        body=body,
        headers={},
        status=200,
        attempts=1,
        fetched_at="2025-01-01T00:00:00Z",
    )
    return archive.store(response, kind, {**context, "evidence_type": evidence})


def _metadata(archive, variables, dataset="acs/acs5", year=2023):
    definitions = {
        name: {
            "label": "Synthetic published field",
            "concept": "Synthetic table",
            "group": name.split("_")[0],
        }
        for name in variables
    }
    return _store(
        archive,
        f"https://api.census.gov/data/{year}/{dataset}/variables.json",
        "variable_metadata",
        {"variables": definitions},
        {"dataset": dataset, "release_year": year},
    )


def _api(
    archive,
    headers,
    rows,
    selection=None,
    dataset="acs/acs5",
    year=2023,
    requested=None,
):
    selection = copy.deepcopy(selection or PLACE)
    geo_fields = {"state", "county", "place", "county subdivision"}
    requested = requested or [name for name in headers if name not in geo_fields]
    params = {
        "get": ",".join(requested),
        "for": f"{selection['level']}:{selection['code']}",
    }
    if selection["level"] != "state":
        params["in"] = f"state:{selection['state']}"
        if selection.get("county"):
            params["in"] += f" county:{selection['county']}"
    return _store(
        archive,
        canonical_url(f"https://api.census.gov/data/{year}/{dataset}", params),
        "data",
        [headers, *rows],
        {"dataset": dataset, "release_year": year, "geography": selection},
    )


def _manifest(records, selections=None, maximum=1000000, evidence="synthetic"):
    data = [record for record in records if record["kind"] in {"data", "bulk"}]
    return {
        "status": "complete",
        "mode": "fetch",
        "evidence_type": evidence,
        "errors": [],
        "configuration": {
            "max_observations": maximum,
            "geographies": copy.deepcopy([PLACE] if selections is None else selections),
        },
        "planned_data_requests": sum(record["kind"] == "data" for record in data),
        "planned_bulk_files": sum(record["kind"] == "bulk" for record in data),
        "artifacts": [{"record": record, "cached": False} for record in records],
        "plan": [{"url": record["source_url"], "params": {}} for record in data],
        "results": [
            {
                "status": "acquired",
                "kind": record["kind"],
                "request_id": record["request_id"],
                "sha256": record["sha256"],
            }
            for record in data
        ],
    }


def _bulk(archive, body, variables=None, fmt="acs_table"):
    return _store(
        archive,
        BULK_URL,
        "bulk",
        body,
        {
            "dataset": "acs/acs1",
            "release_year": 2024,
            "format": fmt,
            "variables": variables or [],
        },
    )


def test_api_companions_from_separate_batches_merge_optional_geoid_and_provenance(
    tmp_path,
):
    archive = Archive(tmp_path)
    metadata = _metadata(archive, ["B01003_001E", "B01003_001M"])
    first = _api(
        archive,
        ["NAME", "B01003_001E", "state", "place"],
        [["Synthetic place", "1234", "01", "00124"]],
    )
    second = _api(
        archive,
        ["NAME", "GEO_ID", "B01003_001M", "state", "place"],
        [["Synthetic place", "1600000US0100124", "56", "01", "00124"]],
    )
    cells, counts = assemble_cells(archive, _manifest([metadata, first, second]))
    assert len(cells) == 1
    assert cells[0]["raw_estimate"] == "1234" and cells[0]["raw_moe"] == "56"
    assert cells[0]["estimate_present"] and cells[0]["moe_present"]
    assert cells[0]["geography"]["source_geoid"] == "1600000US0100124"
    assert len(cells[0]["source_refs"]) == 3
    assert counts["api_source_rows"] == 2
    row = normalize_cells(cells, "synthetic")[0][0]
    assert row["estimate"] == Decimal("1234") and row["moe"] == Decimal("56")


def test_equivalent_short_and_long_api_geoids_do_not_create_batch_conflicts(tmp_path):
    archive = Archive(tmp_path)
    metadata = _metadata(archive, ["B01003_001E"])
    first = _api(
        archive,
        ["GEO_ID", "B01003_001E", "state", "place"],
        [["16000US0100124", "1234", "01", "00124"]],
    )
    second = _api(
        archive,
        ["GEO_ID", "B01003_001M", "state", "place"],
        [["1600000US0100124", "56", "01", "00124"]],
    )
    cells, _ = assemble_cells(archive, _manifest([metadata, first, second]))
    assert (
        normalize_cells(cells, "synthetic")[0][0]["census_geoid"] == "1600000US0100124"
    )


@pytest.mark.parametrize(
    "dataset,year,variable,companion",
    [
        ("dec/sf1", 2000, "P001001", "P001001ERR"),
        ("dec/sf1", 2010, "P001001", "P001001ERR"),
        ("dec/pl", 2000, "PL001001", "PL001001ERR"),
        ("dec/pl", 2020, "P1_001N", "P1_001NA"),
        ("dec/dhc", 2020, "H1_001N", "H1_001NA"),
        ("dec/sf1", 2010, "PCT012I001", "PCT012I001ERR"),
        ("dec/dhc", 2020, "P12A_001N", "P12A_001NA"),
    ],
)
def test_legacy_modern_and_letter_suffix_decennial_counts_keep_annotation_fields(
    tmp_path, dataset, year, variable, companion
):
    archive = Archive(tmp_path)
    metadata = _metadata(archive, [variable], dataset, year)
    record = _api(
        archive,
        ["NAME", variable, companion, "state", "place"],
        [["Synthetic place", "1234", None, "01", "00124"]],
        dataset=dataset,
        year=year,
    )
    cells, _ = assemble_cells(archive, _manifest([metadata, record]))
    row = normalize_cells(cells, "synthetic")[0][0]
    assert row["variable_id"] == variable
    assert row["estimate"] == Decimal("1234")
    assert row["moe_status"] == "not_applicable"
    assert cells[0]["estimate_annotation"] is None


def test_legacy_errata_zero_remains_conservatively_qualified(tmp_path):
    archive = Archive(tmp_path)
    metadata = _metadata(archive, ["P001001"], "dec/sf1", 2010)
    record = _api(
        archive,
        ["P001001", "P001001ERR", "state", "place"],
        [["1234", "0", "01", "00124"]],
        dataset="dec/sf1",
        year=2010,
    )
    cells, _ = assemble_cells(archive, _manifest([metadata, record]))
    row = normalize_cells(cells, "synthetic")[0][0]
    assert row["estimate_annotation"] == "0"
    assert row["raw_estimate"] == "1234"
    assert row["estimate"] is None
    assert row["estimate_status"] == "annotated_uninterpreted"


def test_bulk_selection_uses_current_context_without_mutating_cached_provenance(
    tmp_path,
):
    archive = Archive(tmp_path)
    metadata = _metadata(archive, ["B01003_001E", "B01003_002E"], "acs/acs1", 2024)
    body = b"GEO_ID|B01003_E001|B01003_M001|B01003_E002|B01003_M002\n1600000US0100124|10|1|20|2\n"
    record = _bulk(archive, body, ["B01003_001E"])
    before = copy.deepcopy(record)
    manifest = _manifest([metadata, record])
    manifest["artifacts"][-1].update(
        cached=True, selection_context={"variables": ["B01003_002E"]}
    )
    cells, _ = assemble_cells(archive, manifest)
    assert [cell["variable_id"] for cell in cells] == ["B01003_002E"]
    assert cells[0]["raw_estimate"] == "20"
    assert record == before
    assert archive.lookup(BULK_URL)["context"]["variables"] == ["B01003_001E"]


def test_current_raw_only_selection_does_not_transform_a_cached_table(tmp_path):
    archive = Archive(tmp_path)
    record = _bulk(archive, b"GEO_ID|B01003_E001\n1600000US0100124|10\n")
    manifest = _manifest([record])
    manifest["artifacts"][0]["selection_context"] = {"format": "raw"}
    cells, stats = assemble_cells(archive, manifest)
    assert cells == [] and stats["raw_only_sources"] == 1


def test_bulk_keeps_blank_scalar_separate_from_an_absent_companion(tmp_path):
    archive = Archive(tmp_path)
    metadata = _metadata(archive, ["B01003_001E", "B01003_002E"], "acs/acs1", 2024)
    record = _bulk(
        archive, b"GEO_ID|B01003_E001|B01003_M001|B01003_E002\n1600000US0100124|0||1\n"
    )
    cells, _ = assemble_cells(archive, _manifest([metadata, record]))
    rows, _ = normalize_cells(cells, "synthetic")
    assert rows[0]["raw_moe"] == "" and rows[0]["moe_status"] == "missing"
    assert rows[1]["raw_moe"] is None and rows[1]["moe_status"] == "not_provided"
    assert rows[0]["estimate"] == 0


def test_bulk_filters_current_geographies_and_uses_published_names(tmp_path):
    archive = Archive(tmp_path)
    metadata = _metadata(archive, ["B01003_001E"], "acs/acs1", 2024)
    record = _bulk(
        archive,
        b"GEO_ID|B01003_E001|B01003_M001\n01000A0US|100|5\n1600000US0100124|10|1\n1600000US0200124|20|2\n",
    )
    labels = _store(
        archive,
        "https://www2.census.gov/Geos20241YR.txt",
        "bulk_geography_metadata",
        b"GEO_ID|NAME\n1600000US0100124|Published municipality\n",
        {"dataset": "acs/acs1", "release_year": 2024},
    )
    cells, stats = assemble_cells(archive, _manifest([metadata, labels, record]))
    assert len(cells) == 1
    assert cells[0]["geography"]["name"] == "Published municipality"
    assert (
        stats["unsupported_bulk_geographies"] == stats["filtered_bulk_geographies"] == 1
    )
    assert any(
        ref["kind"] == "bulk_geography_metadata" for ref in cells[0]["source_refs"]
    )


def test_missing_bulk_geography_identifies_the_exact_source_and_requested_components(
    tmp_path,
):
    archive = Archive(tmp_path)
    metadata = _metadata(archive, ["B01003_001E"], "acs/acs1", 2024)
    record = _bulk(archive, b"GEO_ID|B01003_E001|B01003_M001\n1600000US0100200|10|1\n")
    with pytest.raises(ValidationError) as failure:
        assemble_cells(archive, _manifest([metadata, record]))
    message = str(failure.value)
    assert "acs/acs1/2024/B01003" in message
    assert "level='place'" in message and "state='01'" in message
    assert "code='00124'" in message and "county=None" in message


@pytest.mark.parametrize("bulk", [False, True])
def test_limits_stop_accumulation_before_excess_observations_are_built(
    tmp_path, monkeypatch, bulk
):
    archive = Archive(tmp_path)
    dataset, year = ("acs/acs1", 2024) if bulk else ("acs/acs5", 2023)
    metadata = _metadata(archive, ["B01003_001E", "B01003_002E"], dataset, year)
    if bulk:
        record = _bulk(
            archive,
            b"GEO_ID|B01003_E001|B01003_M001|B01003_E002|B01003_M002\n1600000US0100124|10|1|20|2\n",
        )
    else:
        record = _api(
            archive,
            ["B01003_001E", "B01003_001M", "B01003_002E", "state", "place"],
            [["10", "1", "20", "01", "00124"]],
        )
    added = []
    original = adapters._add_field

    def track(cell, role, value, reference, stats):
        added.append(cell["variable_id"])
        return original(cell, role, value, reference, stats)

    monkeypatch.setattr(adapters, "_add_field", track)
    with pytest.raises(ValidationError, match="max_observations"):
        assemble_cells(archive, _manifest([metadata, record], maximum=1))
    assert added == ["B01003_001E", "B01003_001E"]


@pytest.mark.parametrize("row", [["10", "02", "00124"], ["10", "01", "00200"]])
def test_api_rows_must_match_the_current_request_geography(tmp_path, row):
    archive = Archive(tmp_path)
    metadata = _metadata(archive, ["B01003_001E"])
    record = _api(archive, ["B01003_001E", "state", "place"], [row])
    with pytest.raises(ValidationError, match="outside"):
        assemble_cells(archive, _manifest([metadata, record]))


def test_cached_api_context_cannot_change_the_geography_in_its_request_url(tmp_path):
    archive = Archive(tmp_path)
    metadata = _metadata(archive, ["B01003_001E"])
    record = _api(archive, ["B01003_001E", "state", "place"], [["10", "01", "00124"]])
    manifest = _manifest([metadata, record])
    manifest["artifacts"][-1]["selection_context"] = {
        "geography": {**PLACE, "code": "00200"}
    }
    with pytest.raises(ValidationError, match="selection disagree"):
        assemble_cells(archive, manifest)


def test_api_batches_must_have_the_same_geography_set(tmp_path):
    archive = Archive(tmp_path)
    metadata = _metadata(archive, ["B01003_001E"])
    selection = {**PLACE, "code": "*"}
    first = _api(
        archive, ["B01003_001E", "state", "place"], [["10", "01", "00124"]], selection
    )
    second = _api(
        archive, ["B01003_001M", "state", "place"], [["1", "01", "00200"]], selection
    )
    with pytest.raises(ValidationError, match="Geographies differ"):
        assemble_cells(archive, _manifest([metadata, first, second], [selection]))


def test_missing_requested_api_field_fails_offline_revalidation(tmp_path):
    archive = Archive(tmp_path)
    metadata = _metadata(archive, ["B01003_001E"])
    record = _api(
        archive,
        ["B01003_001E", "state", "place"],
        [["10", "01", "00124"]],
        requested=["B01003_001E", "B01003_001M"],
    )
    with pytest.raises(ValidationError, match="missing requested"):
        assemble_cells(archive, _manifest([metadata, record]))


@pytest.mark.parametrize("duplicate_value", ["10", "11"])
def test_repeated_source_fields_are_counted_or_conflicting_duplicates_fail(
    tmp_path, duplicate_value
):
    archive = Archive(tmp_path)
    metadata = _metadata(archive, ["B01003_001E"])
    first = _api(
        archive,
        ["NAME", "B01003_001E", "state", "place"],
        [["Place", "10", "01", "00124"]],
    )
    second = _api(
        archive,
        ["B01003_001E", "NAME", "state", "place"],
        [[duplicate_value, "Place", "01", "00124"]],
    )
    manifest = _manifest([metadata, first, second])
    if duplicate_value == "11":
        with pytest.raises(ValidationError, match="Conflicting duplicate"):
            assemble_cells(archive, manifest)
    else:
        cells, counts = assemble_cells(archive, manifest)
        assert len(cells) == 1 and counts["repeated_source_fields"] == 1


@pytest.mark.parametrize(
    "mutation",
    [
        {"status": "partial"},
        {"mode": "plan"},
        {"errors": [{"message": "failed"}]},
        {"planned_data_requests": 2},
        {"planned_data_requests": True},
        {"results": []},
        {"artifacts": []},
        {"configuration": None},
        {"evidence_type": "live"},
        {"evidence_type": "unknown"},
    ],
)
def test_incomplete_or_inconsistent_manifests_are_not_publishable(tmp_path, mutation):
    archive = Archive(tmp_path)
    metadata = _metadata(archive, ["B01003_001E"])
    record = _api(archive, ["B01003_001E", "state", "place"], [["10", "01", "00124"]])
    manifest = _manifest([metadata, record])
    manifest.update(mutation)
    with pytest.raises(ValidationError):
        assemble_cells(archive, manifest)


def test_request_plan_cannot_substitute_another_source_with_the_same_count(tmp_path):
    archive = Archive(tmp_path)
    metadata = _metadata(archive, ["B01003_001E"])
    record = _api(archive, ["B01003_001E", "state", "place"], [["10", "01", "00124"]])
    manifest = _manifest([metadata, record])
    manifest["plan"][0]["url"] = (
        "https://api.census.gov/data/2022/acs/acs5?get=B01003_001E&for=place%3A00124&in=state%3A01"
    )
    with pytest.raises(ValidationError, match="complete request plan"):
        assemble_cells(archive, manifest)


def test_corrupt_source_bytes_fail_integrity_before_becoming_observations(tmp_path):
    archive = Archive(tmp_path)
    metadata = _metadata(archive, ["B01003_001E"])
    record = _api(archive, ["B01003_001E", "state", "place"], [["10", "01", "00124"]])
    (tmp_path / record["object_path"]).write_bytes(b"changed")
    with pytest.raises(ArchiveError):
        assemble_cells(archive, _manifest([metadata, record]))


def test_official_bulk_sentinel_and_numeric_rows_keep_source_values_and_names(tmp_path):
    official = Path(__file__).parents[1] / "examples/official"
    inventory = json.loads((official / "PROVENANCE.json").read_text())["files"]
    required = {
        "acsdt1y2024-b01003.dat": "bulk",
        "acs2024-acs1-B01003-group.json": "variable_metadata",
        "Geos20241YR.txt": "bulk_geography_metadata",
    }
    archive = Archive(tmp_path)
    records = []
    for entry in inventory:
        if entry["filename"] not in required:
            continue
        context = {"dataset": "acs/acs1", "release_year": 2024}
        if required[entry["filename"]] == "bulk":
            context.update(format="acs_table", variables=["B01003_001E"])
        record = _store(
            archive,
            entry["source_url"],
            required[entry["filename"]],
            (official / entry["filename"]).read_bytes(),
            context,
            "live",
        )
        assert record["sha256"] == entry["sha256"]
        records.append(record)
    assert len(records) == 3
    selections = [
        {"level": "us", "code": "1", "state": None},
        {"level": "state", "state": "01", "code": "01"},
        {"level": "place", "state": "06", "code": "44000"},
    ]
    cells, stats = assemble_cells(
        archive, _manifest(records, selections, evidence="live")
    )
    rows, quality = normalize_cells(cells, "live")
    nation = next(row for row in rows if row["geography_level"] == "us")
    assert nation["estimate"] == Decimal("340110990")
    assert nation["raw_moe"] == "-555555555"
    assert nation["moe"] is None and nation["moe_status"] == "controlled"
    assert nation["geography_name"] == "United States"
    city = next(row for row in rows if row["geography_level"] == "place")
    assert city["geography_name"] == "Los Angeles city, California"
    assert city["estimate_status"] == "valid"
    assert len(rows) == 3 and quality["evidence_type"] == "live"
    assert stats["unsupported_bulk_geographies"] > 0
