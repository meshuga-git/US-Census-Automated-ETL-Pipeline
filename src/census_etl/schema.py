"""Define the versioned observation schema shared by Parquet, CSV, and DuckDB."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from typing import Any

SCHEMA_VERSION = 1
DECIMAL_PRECISION = 38
DECIMAL_SCALE = 9

# Insertion order is the canonical column order for every published format.
SQL_TYPES: dict[str, str] = {
    "observation_id": "VARCHAR",
    "record_hash": "VARCHAR",
    "dataset": "VARCHAR",
    "release_year": "INTEGER",
    "period_start_year": "INTEGER",
    "period_end_year": "INTEGER",
    "period_kind": "VARCHAR",
    "reference_date": "VARCHAR",
    "geography_level": "VARCHAR",
    "summary_level": "VARCHAR",
    "state_fips": "VARCHAR",
    "county_fips": "VARCHAR",
    "place_fips": "VARCHAR",
    "county_subdivision_fips": "VARCHAR",
    "geoid": "VARCHAR",
    "census_geoid": "VARCHAR",
    "source_geoid": "VARCHAR",
    "geography_name": "VARCHAR",
    "geography_reference_year": "INTEGER",
    "boundary_harmonized": "BOOLEAN",
    "variable_id": "VARCHAR",
    "table_id": "VARCHAR",
    "label": "VARCHAR",
    "concept": "VARCHAR",
    "universe": "VARCHAR",
    "topic": "VARCHAR",
    "unit": "VARCHAR",
    "dollar_basis_year": "INTEGER",
    "estimate": "DECIMAL(38,9)",
    "moe": "DECIMAL(38,9)",
    "moe_confidence_level": "DECIMAL(38,9)",
    "estimate_status": "VARCHAR",
    "moe_status": "VARCHAR",
    "raw_estimate": "VARCHAR",
    "raw_moe": "VARCHAR",
    "estimate_annotation": "VARCHAR",
    "moe_annotation": "VARCHAR",
    "bound_value": "DECIMAL(38,9)",
    "bound_direction": "VARCHAR",
    "quality_flags_json": "VARCHAR",
    "source_refs_json": "VARCHAR",
    "source_methods": "VARCHAR",
    "evidence_type": "VARCHAR",
}
COLUMNS = list(SQL_TYPES)
DECIMAL_COLUMNS = tuple(
    name for name, data_type in SQL_TYPES.items() if data_type.startswith("DECIMAL")
)
_HASH_EXCLUSIONS = {
    "record_hash",
    "source_refs_json",
    "source_methods",
    "source_geoid",
}


def polars_schema() -> dict[str, Any]:
    """Return explicit types for constructing a typed observation DataFrame.

    Returns:
        An ordered mapping from each observation column to its Polars type.

    Raises:
        ImportError: The required analytical dependencies have not been installed.
    """
    import polars as pl

    kinds = {
        "VARCHAR": pl.String,
        "INTEGER": pl.Int32,
        "BIGINT": pl.Int64,
        "BOOLEAN": pl.Boolean,
        "DECIMAL(38,9)": pl.Decimal(DECIMAL_PRECISION, DECIMAL_SCALE),
    }
    return {name: kinds[kind] for name, kind in SQL_TYPES.items()}


def _json_scalar(value: Any) -> Any:
    """Convert exact decimal values without using a floating-point intermediary."""
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Observation decimals must be finite.")
        if value == 0:
            return "0"
        text = format(value, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    return value


def record_hash(row: dict[str, Any]) -> str:
    """Hash normalized observation content independently of retrieval provenance.

    Args:
        row: An observation mapping with the shared schema's fields.

    Returns:
        A SHA-256 hash of canonical semantic and raw scalar fields. Source
        references, source method, source-specific GEO_ID representation, and
        the existing hash are excluded. Their acquisition history remains in
        the raw archive and generation provenance.

    Raises:
        ValueError: A numeric value is nonfinite or cannot be serialized.
    """
    value = {
        name: _json_scalar(row.get(name))
        for name in COLUMNS
        if name not in _HASH_EXCLUSIONS
    }
    data = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def schema_document() -> dict[str, Any]:
    """Return a machine-readable description for exported observations."""
    return {
        "schema_version": SCHEMA_VERSION,
        "columns": [
            {"name": name, "sql_type": data_type}
            for name, data_type in SQL_TYPES.items()
        ],
        "primary_key": ["observation_id"],
        "observation_identity": [
            "dataset",
            "release_year",
            "geography_level",
            "geoid",
            "variable_id",
        ],
        "decimal_precision": DECIMAL_PRECISION,
        "decimal_scale": DECIMAL_SCALE,
        "geographic_identifiers": "strings; leading zeroes are significant",
        "nulls": "preserve status and original scalar fields beside numeric nulls",
        "boundary_harmonization": "none; geography_reference_year is the dataset vintage",
    }
