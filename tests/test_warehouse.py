"""Exercise analytical snapshots, revisions, validation, and read-only queries."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

import census_etl.warehouse as warehouse_module
from census_etl.errors import ArchiveError, ValidationError
from census_etl.schema import COLUMNS, SQL_TYPES, record_hash
from census_etl.warehouse import Warehouse


def _hash(value: str | bytes) -> str:
    return hashlib.sha256(
        value.encode() if isinstance(value, str) else value
    ).hexdigest()


def _row(key: str = "one", **changes: object) -> dict:
    row = dict.fromkeys(COLUMNS)
    row.update(
        observation_id=_hash(key),
        dataset="acs/acs5",
        release_year=2023,
        period_start_year=2019,
        period_end_year=2023,
        period_kind="five_year",
        geography_level="place",
        summary_level="160",
        state_fips="06",
        place_fips="00100",
        geoid="0600100",
        census_geoid="1600000US0600100",
        geography_name="Test municipality, California",
        geography_reference_year=2023,
        boundary_harmonized=False,
        variable_id=f"B01003_{key}E",
        table_id="B01003",
        label="Estimate!!Total",
        concept="TOTAL POPULATION",
        topic="population",
        unit="persons",
        estimate=Decimal("10"),
        moe=Decimal("1.5"),
        moe_confidence_level=Decimal("90"),
        estimate_status="valid",
        moe_status="valid",
        raw_estimate="10",
        raw_moe="1.5",
        quality_flags_json="[]",
        source_refs_json='[{"artifact_id":"fixture"}]',
        source_methods="api",
        evidence_type="synthetic",
    )
    row.update(changes)
    row["record_hash"] = record_hash(row)
    return row


def _publish(
    warehouse: Warehouse, rows: list[dict], version: str = "one", **manifest: object
) -> dict:
    return warehouse.publish(
        rows,
        {"normalized_records": len(rows)},
        {
            "status": "complete",
            "run_id": version,
            "evidence_type": "synthetic",
            **manifest,
        },
        _hash(version),
    )


@pytest.fixture
def populated(tmp_path: Path) -> tuple[Warehouse, dict]:
    warehouse = Warehouse(tmp_path)
    receipt = _publish(warehouse, [_row("one"), _row("two", estimate=Decimal("20"))])
    return warehouse, receipt


def _rewrite_manifest(warehouse: Warehouse, receipt: dict, mutate) -> None:
    manifest_path = Path(receipt["manifest_path"])
    manifest = json.loads(manifest_path.read_bytes())
    mutate(manifest)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    pointer_path = warehouse.analytics_dir / "current.json"
    pointer = json.loads(pointer_path.read_bytes())
    pointer["manifest_sha256"] = _hash(manifest_path.read_bytes())
    pointer_path.write_text(json.dumps(pointer), encoding="utf-8")


def test_no_snapshot_is_explicit(tmp_path: Path) -> None:
    warehouse = Warehouse(tmp_path)
    assert warehouse.current() is None
    assert not warehouse.analytics_dir.exists()
    with pytest.raises(ArchiveError, match="No analytical snapshot"):
        warehouse.verify()
    with pytest.raises(ArchiveError, match="No analytical snapshot"):
        warehouse.query("SELECT 1")


def test_publish_verifies_all_formats_and_records_initial_history(populated) -> None:
    warehouse, receipt = populated
    assert receipt["status"] == "published"
    assert receipt["changes"] == {
        "inserted": 2,
        "updated": 0,
        "deleted": 0,
        "unchanged": 0,
    }
    assert all(Path(path).is_file() for path in receipt["files"].values())
    assert warehouse.verify() == {
        "status": "verified",
        "generation_id": receipt["generation_id"],
        "row_count": 2,
        "verified_files": 6,
        "formats_equal": True,
    }
    assert warehouse.query(
        "SELECT count(*), min(revision), max(revision) FROM observation_history"
    )["rows"] == [[2, 1, 1]]
    assert warehouse.query("SELECT inserted_count FROM etl_runs")["rows"] == [[2]]
    pointer = json.loads((warehouse.analytics_dir / "current.json").read_bytes())
    assert not Path(pointer["manifest_path"]).is_absolute()
    stored = json.loads(Path(receipt["manifest_path"]).read_bytes())
    assert all(not Path(path).is_absolute() for path in stored["files"].values())


def test_repeat_fingerprint_does_not_create_generation_or_history(populated) -> None:
    warehouse, original = populated
    repeated = _publish(warehouse, [_row("two", estimate=Decimal("20")), _row("one")])
    assert repeated["status"] == "unchanged"
    assert repeated["generation_id"] == original["generation_id"]
    assert repeated["changes"] == {
        "inserted": 0,
        "updated": 0,
        "deleted": 0,
        "unchanged": 2,
    }
    assert len(list((warehouse.analytics_dir / "generations").iterdir())) == 1
    assert warehouse.query("SELECT count(*) FROM etl_runs")["rows"] == [[1]]
    assert warehouse.query("SELECT count(*) FROM observation_history")["rows"] == [[2]]


def test_same_fingerprint_cannot_hide_changed_content(populated) -> None:
    warehouse, original = populated
    with pytest.raises(ValidationError, match="reused for different"):
        _publish(warehouse, [_row("one", estimate=Decimal("11"))])
    assert warehouse.current()["generation_id"] == original["generation_id"]


def test_revision_deletion_and_reinsertion_retain_all_versions(populated) -> None:
    warehouse, first = populated
    second = _publish(
        warehouse, [_row("one", estimate=Decimal("11")), _row("three")], "two"
    )
    assert second["changes"] == {
        "inserted": 1,
        "updated": 1,
        "deleted": 1,
        "unchanged": 0,
    }
    assert second["previous_generation_id"] == first["generation_id"]
    history = warehouse.query(
        "SELECT variable_id, revision, change_type, estimate FROM observation_history ORDER BY variable_id, revision"
    )["rows"]
    assert history == [
        ["B01003_oneE", 1, "inserted", Decimal("10")],
        ["B01003_oneE", 2, "updated", Decimal("11")],
        ["B01003_threeE", 1, "inserted", Decimal("10")],
        ["B01003_twoE", 1, "inserted", Decimal("20")],
        ["B01003_twoE", 2, "deleted", Decimal("20")],
    ]
    third = _publish(
        warehouse,
        [
            _row("one", estimate=Decimal("11")),
            _row("three"),
            _row("two", estimate=Decimal("21")),
        ],
        "three",
    )
    assert third["changes"] == {
        "inserted": 1,
        "updated": 0,
        "deleted": 0,
        "unchanged": 2,
    }
    assert warehouse.query(
        "SELECT revision, change_type, estimate FROM observation_history WHERE variable_id='B01003_twoE' ORDER BY revision"
    )["rows"][-1] == [3, "inserted", Decimal("21")]
    with duckdb.connect(first["files"]["database"], read_only=True) as previous:
        assert (
            previous.execute("SELECT count(*) FROM observation_history").fetchone()[0]
            == 2
        )
        assert previous.execute(
            "SELECT estimate FROM observations WHERE variable_id='B01003_oneE'"
        ).fetchone()[0] == Decimal("10")
    assert warehouse.verify()["formats_equal"]


def test_provenance_refresh_is_a_generation_without_semantic_revision(
    populated,
) -> None:
    warehouse, first = populated
    rows = [
        _row("one", source_refs_json='[{"artifact_id":"new"}]'),
        _row("two", estimate=Decimal("20")),
    ]
    receipt = _publish(warehouse, rows, "refreshed")
    assert receipt["generation_id"] != first["generation_id"]
    assert receipt["changes"] == {
        "inserted": 0,
        "updated": 0,
        "deleted": 0,
        "unchanged": 2,
    }
    assert warehouse.query(
        "SELECT source_refs_json FROM observations WHERE variable_id='B01003_oneE'"
    )["rows"] == [['[{"artifact_id":"new"}]']]
    assert warehouse.query("SELECT count(*) FROM observation_history")["rows"] == [[2]]


def test_empty_complete_selection_removes_rows_and_keeps_typed_exports(
    populated,
) -> None:
    warehouse, _ = populated
    receipt = _publish(warehouse, [], "empty")
    assert receipt["row_count"] == 0
    assert receipt["changes"] == {
        "inserted": 0,
        "updated": 0,
        "deleted": 2,
        "unchanged": 0,
    }
    assert warehouse.verify()["row_count"] == 0
    assert warehouse.query(
        "SELECT count(*) FROM observation_history WHERE change_type='deleted'"
    )["rows"] == [[2]]


def test_verify_and_publish_allow_an_existing_read_only_query(populated) -> None:
    warehouse, original = populated
    with duckdb.connect(
        original["files"]["database"],
        read_only=True,
        config=warehouse_module._QUERY_CONFIG,
    ) as reader:
        assert warehouse.verify()["row_count"] == 2
        updated = _publish(warehouse, [_row("one")], "while-reading")
        assert updated["changes"]["deleted"] == 1
        assert reader.execute("SELECT count(*) FROM observations").fetchone()[0] == 2
        assert warehouse.query("SELECT count(*) FROM observations")["rows"] == [[1]]


def test_csv_preserves_identifiers_null_empty_literal_marker_and_exact_decimals(
    tmp_path: Path,
) -> None:
    warehouse = Warehouse(tmp_path / "output's folder")
    rows = [
        _row(
            "one",
            label="",
            concept=None,
            universe=r"\N",
            geography_name='A "quoted" name, with\na newline',
            estimate=Decimal("99999999999999999999999999999.999999999"),
        ),
        _row(
            "two", estimate=Decimal("-0.000000001"), moe=None, boundary_harmonized=None
        ),
    ]
    receipt = _publish(warehouse, rows)
    assert warehouse.verify()["formats_equal"]
    result = warehouse.query(
        "SELECT state_fips, place_fips, label, concept, universe, geography_name, estimate FROM observations WHERE variable_id='B01003_oneE'"
    )
    assert result["rows"] == [
        [
            "06",
            "00100",
            "",
            None,
            r"\N",
            'A "quoted" name, with\na newline',
            Decimal("99999999999999999999999999999.999999999"),
        ]
    ]
    csv = Path(receipt["files"]["csv"]).read_text(encoding="utf-8")
    assert '"06"' in csv and '"00100"' in csv and '"\\N"' in csv and ",\\N," in csv
    schema = json.loads(Path(receipt["files"]["schema"]).read_bytes())
    assert schema["csv"]["null_string"] == r"\N"
    assert schema["csv"]["allow_quoted_nulls"] is False
    with duckdb.connect() as connection:
        actual = connection.execute(
            "DESCRIBE SELECT * FROM read_parquet(?)", [receipt["files"]["parquet"]]
        ).fetchall()
        assert [(item[0], item[1]) for item in actual] == list(SQL_TYPES.items())


@pytest.mark.parametrize("status", ["failed", "running", None])
def test_incomplete_acquisition_is_never_published(tmp_path: Path, status: str) -> None:
    warehouse = Warehouse(tmp_path)
    with pytest.raises(ValidationError, match="complete acquisition"):
        _publish(warehouse, [_row()], status=status)
    assert warehouse.current() is None


def test_duplicate_identity_invalid_hash_and_schema_are_rejected(
    tmp_path: Path,
) -> None:
    warehouse = Warehouse(tmp_path)
    with pytest.raises(ValidationError, match="Duplicate"):
        _publish(warehouse, [_row(), _row()])
    row = _row()
    row["estimate"] = Decimal("999")
    with pytest.raises(ValidationError, match="semantic hash"):
        _publish(warehouse, [row])
    row = _row()
    row.pop("moe")
    with pytest.raises(ValidationError, match="schema"):
        _publish(warehouse, [row])
    assert warehouse.current() is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("estimate", 0.1),
        ("estimate", Decimal("0.0000000001")),
        ("estimate", Decimal("1e29")),
        ("estimate", Decimal("Infinity")),
        ("release_year", True),
        ("release_year", 2**31),
        ("state_fips", 6),
        ("boundary_harmonized", "false"),
    ],
)
def test_exact_scalar_types_are_required(tmp_path: Path, field: str, value) -> None:
    warehouse = Warehouse(tmp_path)
    row = _row()
    row[field] = value
    with pytest.raises(ValidationError, match="does not match its exact"):
        _publish(warehouse, [row])


def test_synthetic_and_live_evidence_cannot_mix(populated) -> None:
    warehouse, receipt = populated
    with pytest.raises(ValidationError, match="evidence type differs"):
        _publish(warehouse, [_row(evidence_type="live")], "live")
    with pytest.raises(ValidationError, match="separate output directories"):
        _publish(warehouse, [_row(evidence_type="live")], "live", evidence_type="live")
    assert warehouse.current()["generation_id"] == receipt["generation_id"]


def test_export_failure_preserves_previous_pointer_and_database(
    populated, monkeypatch
) -> None:
    warehouse, receipt = populated
    pointer_before = (warehouse.analytics_dir / "current.json").read_bytes()
    database_before = Path(receipt["files"]["database"]).read_bytes()

    def fail_export(*args):
        raise OSError("simulated full disk")

    monkeypatch.setattr(Warehouse, "_write_csv", fail_export)
    with pytest.raises(ArchiveError, match="previous generation"):
        _publish(warehouse, [_row(estimate=Decimal("11"))], "changed")
    assert (warehouse.analytics_dir / "current.json").read_bytes() == pointer_before
    assert Path(receipt["files"]["database"]).read_bytes() == database_before
    assert list((warehouse.analytics_dir / ".staging").iterdir()) == []
    assert warehouse.verify()["row_count"] == 2


def test_pointer_failure_leaves_previous_generation_selected(
    populated, monkeypatch
) -> None:
    warehouse, receipt = populated
    write_json = warehouse_module.write_json

    def fail_pointer(path, value):
        if path.name == "current.json":
            raise ArchiveError("simulated pointer failure")
        write_json(path, value)

    monkeypatch.setattr(warehouse_module, "write_json", fail_pointer)
    with pytest.raises(ArchiveError, match="pointer failure"):
        _publish(warehouse, [_row(estimate=Decimal("11"))], "changed")
    assert warehouse.current()["generation_id"] == receipt["generation_id"]
    assert warehouse.verify()["row_count"] == 2
    assert len(list((warehouse.analytics_dir / "generations").iterdir())) == 2


@pytest.mark.parametrize(
    "artifact", ["database", "parquet", "csv", "quality", "schema", "source_manifest"]
)
def test_artifact_corruption_is_detected_before_idempotent_skip(
    populated, artifact: str
) -> None:
    warehouse, receipt = populated
    with Path(receipt["files"][artifact]).open("ab") as stream:
        stream.write(b"corruption")
    with pytest.raises(ArchiveError, match="integrity check"):
        warehouse.verify()
    with pytest.raises(ArchiveError, match="integrity check"):
        _publish(warehouse, [_row("one"), _row("two", estimate=Decimal("20"))])
    if artifact == "database":
        with pytest.raises(ArchiveError, match="integrity check"):
            warehouse.query("SELECT 1")


def test_roundtrip_verification_detects_changed_csv_even_with_new_file_hash(
    populated,
) -> None:
    warehouse, receipt = populated
    path = Path(receipt["files"]["csv"])
    path.write_bytes(path.read_bytes().replace(b'"10.000000000"', b'"11.000000000"', 1))

    def mutate(manifest):
        manifest["hashes"]["csv"] = {
            "sha256": _hash(path.read_bytes()),
            "byte_count": path.stat().st_size,
        }

    _rewrite_manifest(warehouse, receipt, mutate)
    with pytest.raises(ArchiveError, match="different observation values"):
        warehouse.verify()


def test_declared_row_count_is_verified(populated) -> None:
    warehouse, receipt = populated
    _rewrite_manifest(
        warehouse, receipt, lambda manifest: manifest.update(row_count=99)
    )
    with pytest.raises(ArchiveError, match="inconsistent counts"):
        warehouse.verify()


def test_pointer_cannot_escape_generation_directory(populated) -> None:
    warehouse, _ = populated
    path = warehouse.analytics_dir / "current.json"
    pointer = json.loads(path.read_bytes())
    pointer["manifest_path"] = "../../outside/manifest.json"
    path.write_text(json.dumps(pointer), encoding="utf-8")
    with pytest.raises(ArchiveError, match="unreadable or invalid"):
        warehouse.current()


def test_cte_aggregation_literals_and_row_limit(populated) -> None:
    warehouse, _ = populated
    result = warehouse.query(
        "WITH selected AS (SELECT estimate FROM observations) SELECT sum(estimate) AS total FROM selected;"
    )
    assert result == {
        "columns": ["total"],
        "rows": [[Decimal("30")]],
        "row_count": 1,
        "truncated": False,
    }
    assert warehouse.query("SELECT 'read_csv(;)' AS harmless; -- comment")["rows"] == [
        ["read_csv(;)"]
    ]
    limited = warehouse.query(
        "SELECT variable_id FROM observations ORDER BY variable_id", limit=1
    )
    assert limited["rows"] == [["B01003_oneE"]]
    assert limited["truncated"] is True
    assert warehouse.query("SELECT * FROM observations WHERE false")["row_count"] == 0


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM observations",
        "INSERT INTO observations SELECT * FROM observations",
        "UPDATE observations SET estimate=1",
        "CREATE TABLE scratch AS SELECT 1",
        "COPY observations TO '/tmp/census-should-not-exist.csv'",
        "ATTACH '/tmp/census-should-not-exist.duckdb' AS other",
        "INSTALL httpfs",
        "PRAGMA enable_external_access=true",
        "SELECT 1; SELECT 2",
        "SELECT * FROM read_csv('/etc/passwd')",
        "SELECT * FROM read_parquet('https://example.com/a.parquet')",
        "SELECT * FROM glob('/etc/*')",
        "SELECT * FROM query('SELECT 1')",
        "SELECT * FROM query /* comment */ ('SELECT 1')",
        "SELECT * FROM \"read_csv\"('/etc/passwd')",
        "SELECT * FROM '/etc/passwd'",
        "SELECT * FROM nonexistent_table",
        "SELEC invalid",
    ],
)
def test_query_rejects_writes_external_readers_and_invalid_sql(
    populated, sql: str
) -> None:
    warehouse, _ = populated
    with pytest.raises(ValidationError):
        warehouse.query(sql)
    assert warehouse.query("SELECT count(*) FROM observations")["rows"] == [[2]]


@pytest.mark.parametrize("limit", [0, -1, 100001, True, 1.5, "1"])
def test_invalid_query_limits_fail_before_execution(populated, limit) -> None:
    warehouse, _ = populated
    with pytest.raises(ValidationError, match="Query limit"):
        warehouse.query("SELECT 1", limit=limit)
