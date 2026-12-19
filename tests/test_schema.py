"""Test the exact shared schema and hashes across typed storage boundaries."""

from decimal import Decimal

import polars as pl
import pytest

from census_etl.schema import (
    COLUMNS,
    DECIMAL_COLUMNS,
    SCHEMA_VERSION,
    SQL_TYPES,
    polars_schema,
    record_hash,
    schema_document,
)


def _row():
    """Build a deliberately sparse record for storage-schema tests."""
    row = dict.fromkeys(COLUMNS)
    row.update(
        {
            "observation_id": "id",
            "record_hash": "initial",
            "dataset": "acs/acs5",
            "release_year": 2023,
            "period_start_year": 2019,
            "period_end_year": 2023,
            "geoid": "0100124",
            "state_fips": "01",
            "place_fips": "00124",
            "estimate": Decimal("99999999999999999999999999999.123456789"),
            "moe": Decimal("56"),
            "moe_confidence_level": Decimal("0.90"),
            "boundary_harmonized": False,
            "evidence_type": "synthetic",
            "raw_estimate": "99999999999999999999999999999.123456789",
            "raw_moe": "56",
            "source_refs_json": "[]",
            "source_methods": "api",
        }
    )
    row["record_hash"] = record_hash(row)
    return row


def test_all_exports_share_the_same_column_order_and_explicit_decimal_types():
    assert len(COLUMNS) == len(set(COLUMNS)) == 43
    assert list(SQL_TYPES) == list(polars_schema()) == COLUMNS
    assert set(DECIMAL_COLUMNS) == {
        "estimate",
        "moe",
        "moe_confidence_level",
        "bound_value",
    }
    assert all(SQL_TYPES[column] == "DECIMAL(38,9)" for column in DECIMAL_COLUMNS)
    assert all(
        polars_schema()[column] == pl.Decimal(38, 9) for column in DECIMAL_COLUMNS
    )
    assert polars_schema()["state_fips"] == pl.String


def test_machine_readable_schema_declares_identity_and_geographic_limitations():
    schema = schema_document()
    assert schema["schema_version"] == SCHEMA_VERSION
    assert [column["name"] for column in schema["columns"]] == COLUMNS
    assert schema["primary_key"] == ["observation_id"]
    assert schema["observation_identity"] == [
        "dataset",
        "release_year",
        "geography_level",
        "geoid",
        "variable_id",
    ]
    assert schema["decimal_precision"] == 38 and schema["decimal_scale"] == 9
    assert "none" in schema["boundary_harmonization"]


@pytest.mark.parametrize(
    "field", ["source_refs_json", "source_methods", "source_geoid", "record_hash"]
)
def test_volatile_provenance_does_not_change_observation_content_hash(field):
    first = _row()
    second = {**first, field: "new acquisition representation"}
    assert record_hash(first) == record_hash(second)


@pytest.mark.parametrize(
    "field",
    [
        "estimate",
        "raw_estimate",
        "estimate_status",
        "moe_status",
        "geoid",
        "label",
        "evidence_type",
        "bound_direction",
    ],
)
def test_semantic_raw_and_annotation_changes_are_visible_to_revision_detection(field):
    first = _row()
    second = {**first, field: Decimal("1") if field == "estimate" else "changed"}
    assert record_hash(first) != record_hash(second)


@pytest.mark.parametrize(
    "first,second",
    [
        ("1", "1.000000000"),
        ("100", "100.000"),
        ("0", "-0.000000000"),
        ("-10.20", "-10.200000000"),
    ],
)
def test_decimal_hashes_are_stable_after_storage_adds_scale_padding(first, second):
    row = _row()
    assert record_hash({**row, "moe": Decimal(first)}) == record_hash(
        {**row, "moe": Decimal(second)}
    )


@pytest.mark.parametrize("value", [Decimal("NaN"), Decimal("Infinity"), float("nan")])
def test_nonfinite_values_cannot_produce_a_record_hash(value):
    with pytest.raises(ValueError):
        record_hash({**_row(), "estimate": value})


def test_parquet_round_trip_preserves_large_decimals_nulls_zeroes_and_hashes(tmp_path):
    row = _row()
    frame = pl.DataFrame([row], schema=polars_schema(), strict=True)
    path = tmp_path / "observations.parquet"
    frame.write_parquet(path)
    restored = pl.read_parquet(path)
    assert dict(restored.schema) == polars_schema()
    loaded = restored.to_dicts()[0]
    assert loaded["estimate"] == row["estimate"]
    assert loaded["bound_value"] is None
    assert loaded["geoid"] == "0100124"
    assert loaded["state_fips"] == "01"
    assert loaded["record_hash"] == record_hash(loaded) == record_hash(row)
