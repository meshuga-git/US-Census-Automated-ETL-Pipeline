"""Verify complete offline source reconstruction and its integrity boundaries."""

from __future__ import annotations

import hashlib
import json
import socket
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from census_etl.adapters import assemble_cells
from census_etl.archive import Archive
from census_etl.audit import audit_output
from census_etl.config import load_config
from census_etl.demo import FixtureClient, demo_config
from census_etl.errors import ArchiveError, ValidationError
from census_etl.etl import run_etl
from census_etl.files import output_lock, write_json
from census_etl.normalize import normalize_cells
from census_etl.schema import record_hash
from census_etl.warehouse import Warehouse


@pytest.fixture
def output(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(demo_config(tmp_path / "output"), encoding="utf-8")
    settings = load_config(path)
    assert (
        run_etl(settings, FixtureClient(), evidence_type="synthetic")["status"]
        == "complete"
    )
    return settings.output_dir


def _deny_network(*args, **kwargs):
    raise AssertionError("An audit must not request a network resource.")


def _files(directory):
    return {
        str(path.relative_to(directory)): path.read_bytes()
        for path in directory.rglob("*")
        if path.is_file()
    }


def _source(output):
    current = Warehouse(output).current()
    manifest = json.loads(Path(current["files"]["source_manifest"]).read_bytes())
    cells, adapter = assemble_cells(Archive(output), manifest)
    rows, quality = normalize_cells(cells, manifest["evidence_type"])
    quality["adapter_counts"] = adapter
    return current, manifest, rows, quality


def _publish(output, rows, quality, manifest):
    with output_lock(output):
        Warehouse(output).publish(rows, quality, manifest, "d" * 64)
    assert Warehouse(output).verify()["formats_equal"] is True


def _reseal_json(output, key, payload):
    current = Warehouse(output).current()
    artifact = Path(current["files"][key])
    write_json(artifact, payload)
    _reseal_hash(output, key)


def _reseal_hash(output, key):
    current = Warehouse(output).current()
    artifact = Path(current["files"][key])
    manifest_path = Path(current["manifest_path"])
    receipt = json.loads(manifest_path.read_bytes())
    receipt["hashes"][key] = {
        "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(),
        "byte_count": artifact.stat().st_size,
    }
    write_json(manifest_path, receipt)
    pointer = output / "analytics" / "current.json"
    value = json.loads(pointer.read_bytes())
    value["manifest_sha256"] = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    write_json(pointer, value)
    assert Warehouse(output).verify()["formats_equal"] is True


def test_audit_reconstructs_all_fields_without_network_or_persistent_mutation(
    output, monkeypatch
):
    before = _files(output)
    monkeypatch.setattr(socket, "create_connection", _deny_network)

    report = audit_output(output)

    assert report["status"] == "verified"
    assert report["observations_compared"] == 24
    assert report["columns_compared_per_observation"] == 43
    assert report["scalar_comparisons"] == 24 * 43
    assert report["generation_id"] == Warehouse(output).current()["generation_id"]
    assert report["source_reconstruction_equal"] is True
    assert report["quality_counts_equal"] is True
    assert report["publication_metadata_equal"] is True
    assert report["input_fingerprint_equal"] is True
    assert report["network_requests"] == 0
    assert report["observation_source_references"] > 24
    assert report["raw_integrity"]["status"] == "verified"
    assert report["analytical_integrity"]["formats_equal"] is True
    assert _files(output) == before
    json.dumps(report)


def test_supplied_m2_archive_reconstructs_with_the_m3_application(monkeypatch):
    monkeypatch.setattr(socket, "create_connection", _deny_network)
    output = Path(__file__).resolve().parents[1] / "examples" / "processed"
    source = Warehouse(output).current()
    assert source["application_version"] == "0.2.0"

    report = audit_output(output)

    assert report["observations_compared"] == 52
    assert report["scalar_comparisons"] == 2236
    assert report["evidence_type"] == "live"
    assert report["source_mode"] == "network"
    assert report["network_requests"] == 0


def test_audit_respects_an_existing_writer_and_allows_a_caller_held_lock(output):
    with output_lock(output):
        with pytest.raises(ArchiveError, match="locked"):
            audit_output(output)
        assert audit_output(output, acquire_lock=False)["observations_compared"] == 24
        assert (output / ".census-etl.lock").exists()
    assert not (output / ".census-etl.lock").exists()


@pytest.mark.parametrize("value", [None, 1, "yes"])
def test_audit_rejects_an_invalid_lock_option(output, value):
    with pytest.raises(ValidationError, match="Boolean"):
        audit_output(output, acquire_lock=value)


def test_missing_output_is_not_created(tmp_path):
    path = tmp_path / "absent"
    with pytest.raises(ArchiveError, match="existing"):
        audit_output(path)
    assert not path.exists()


def test_missing_analytical_generation_is_an_error(tmp_path):
    with pytest.raises(ArchiveError, match="No analytical"):
        audit_output(tmp_path)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("damage", ["remove", "change"])
def test_raw_source_damage_fails_the_audit(output, damage):
    current, manifest, _, _ = _source(output)
    record = next(
        item["record"]
        for item in manifest["artifacts"]
        if item["record"]["kind"] == "data"
    )
    path = output / record["object_path"]
    if damage == "remove":
        path.unlink()
    else:
        path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ArchiveError):
        audit_output(output)
    assert Warehouse(output).current()["generation_id"] == current["generation_id"]


@pytest.mark.parametrize(
    "field", ["estimate", "label", "source_refs_json", "source_methods", "source_geoid"]
)
def test_internally_consistent_exports_must_still_equal_the_archived_sources(
    output, field
):
    _, manifest, rows, quality = _source(output)
    changes = {
        "estimate": Decimal("999999.125"),
        "label": "A label not present in the source metadata",
        "source_refs_json": "[]",
        "source_methods": "bulk",
        "source_geoid": "1600000US9999999",
    }
    rows[0][field] = changes[field]
    rows[0]["record_hash"] = record_hash(rows[0])
    _publish(output, rows, quality, manifest)

    with pytest.raises(ValidationError, match="fields differ"):
        audit_output(output)


def test_loss_of_an_observation_cannot_pass_with_resealed_exports(output):
    _, manifest, rows, quality = _source(output)
    _publish(output, rows[:-1], quality, manifest)
    with pytest.raises(ValidationError, match="row count differs"):
        audit_output(output)


def test_generation_manifest_must_match_the_original_acquisition(output):
    _, manifest, _, _ = _source(output)
    manifest["warnings"].append("An alteration after acquisition.")
    _reseal_json(output, "source_manifest", manifest)
    with pytest.raises(ValidationError, match="differs from its original acquisition"):
        audit_output(output)


@pytest.mark.parametrize("field", ["observation_count", "adapter_counts"])
def test_resealed_quality_counts_must_be_reproducible(output, field):
    current = Warehouse(output).current()
    quality = json.loads(Path(current["files"]["quality"]).read_bytes())
    quality[field] = 999 if field == "observation_count" else {"invented_count": 1}
    _reseal_json(output, "quality", quality)
    with pytest.raises(ValidationError, match="counts differ"):
        audit_output(output)


@pytest.mark.parametrize(
    "field,value",
    [
        ("source_run_id", "a" * 32),
        ("source_mode", "bundled_official"),
        ("transform_version", "unknown-normalizer"),
        ("empty_snapshot_allowed", True),
        ("acquisition_warnings", ["An invented warning"]),
        ("publication", {"inserted": 1}),
    ],
)
def test_resealed_quality_provenance_must_match_acquisition_and_publication(
    output, field, value
):
    current = Warehouse(output).current()
    quality = json.loads(Path(current["files"]["quality"]).read_bytes())
    quality[field] = value
    _reseal_json(output, "quality", quality)
    with pytest.raises(ValidationError, match="quality provenance differs"):
        audit_output(output)


def test_fingerprint_must_reconstruct_from_sources_even_when_the_database_agrees(
    output,
):
    current, manifest, rows, _ = _source(output)
    quality = json.loads(Path(current["files"]["quality"]).read_bytes())
    _publish(output, rows, quality, manifest)
    with pytest.raises(ValidationError, match="fingerprint differs"):
        audit_output(output)


@pytest.mark.parametrize(
    "statement,parameters,message",
    [
        (
            "UPDATE warehouse_metadata SET value = ? WHERE key = 'evidence_type'",
            ["live"],
            "Database publication metadata differs",
        ),
        (
            "UPDATE warehouse_metadata SET value = ? WHERE key = 'application_version'",
            ["unknown-release"],
            "Database publication metadata differs",
        ),
        (
            "UPDATE etl_runs SET source_run_id = ?",
            ["a" * 32],
            "database ETL run differs",
        ),
        (
            "DELETE FROM observation_history WHERE observation_id = ?",
            None,
            "Revision event counts differ",
        ),
    ],
)
def test_resealed_database_publication_metadata_cannot_disagree_with_receipts(
    output, statement, parameters, message
):
    import duckdb

    current = Warehouse(output).current()
    with duckdb.connect(current["files"]["database"]) as connection:
        if parameters is None:
            parameters = [
                connection.execute(
                    "SELECT observation_id FROM observations LIMIT 1"
                ).fetchone()[0]
            ]
        connection.execute(statement, parameters)
    _reseal_hash(output, "database")
    with pytest.raises(ValidationError, match=message):
        audit_output(output)


def test_missing_database_run_metadata_fails_with_a_controlled_error(output):
    import duckdb

    current = Warehouse(output).current()
    with duckdb.connect(current["files"]["database"]) as connection:
        connection.execute("DROP TABLE etl_runs")
    _reseal_hash(output, "database")
    with pytest.raises(ArchiveError, match="malformed or unreadable evidence"):
        audit_output(output)


@pytest.mark.parametrize(
    "payload",
    [
        {"schema_version": 1, "evidence_type": "live"},
        {"schema_version": 2, "evidence_type": "synthetic"},
    ],
)
def test_marker_evidence_must_match_the_generation(output, payload):
    write_json(output / ".census-etl-archive.json", payload)
    with pytest.raises(ValidationError, match="marker"):
        audit_output(output)


def test_audit_can_reconstruct_current_data_after_a_later_failed_acquisition(output):
    settings = load_config(output.parent / "config.toml")
    failed = run_etl(
        settings, FixtureClient(fail_data=True), refresh=True, evidence_type="synthetic"
    )
    assert failed["status"] == "failed"
    assert audit_output(output)["observations_compared"] == 24


class ManyPlacesClient(FixtureClient):
    """Return enough distinct synthetic places to exceed the query default limit."""

    def get(self, url, params=None, authenticate=False):
        response = super().get(url, params, authenticate)
        if params and "get" in params:
            header, base = json.loads(response.body)
            rows = [header]
            for index in range(2003):
                row = list(base)
                row[header.index("place")] = f"{index + 1:05d}"
                row[header.index("NAME")] = f"Synthetic place {index + 1}"
                rows.append(row)
            return replace(response, body=json.dumps(rows).encode())
        return response


def test_audit_compares_more_than_one_read_chunk_and_query_default_limit(tmp_path):
    config = tmp_path / "many.toml"
    config.write_text("""schema_version=1
[project]
output_dir="many"
[[datasets]]
dataset="acs/acs5"
years=[2023]
variables=["B01003_001E"]
[[geographies]]
level="place"
state="06"
code="*"
""")
    settings = load_config(config)
    result = run_etl(settings, ManyPlacesClient(), evidence_type="synthetic")
    assert result["publication"]["row_count"] == 2003
    report = audit_output(settings.output_dir)
    assert report["observations_compared"] == 2003
    assert report["scalar_comparisons"] == 2003 * 43
