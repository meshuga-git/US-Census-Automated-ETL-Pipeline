"""Verify unattended jobs, operational status, and one-lock ETL execution."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from census_etl import etl, jobs
from census_etl.config import load_config
from census_etl.demo import FixtureClient, demo_config
from census_etl.errors import ArchiveError, ValidationError
from census_etl.files import output_lock
from census_etl.pipeline import Pipeline
from census_etl.warehouse import Warehouse


@pytest.fixture
def settings(tmp_path):
    output = tmp_path / "job output אב"
    config = tmp_path / "selection.toml"
    config.write_text(demo_config(output), encoding="utf-8")
    return load_config(config)


def test_job_publishes_and_audits_then_reuses_unchanged_snapshot(settings):
    first = jobs.run_job(settings, client=FixtureClient(), evidence_type="synthetic")
    assert first["status"] == "passed"
    assert first["etl"]["publication"]["row_count"] == 24
    assert (
        first["audit"]["generation_id"] == first["etl"]["publication"]["generation_id"]
    )
    repeated = jobs.run_job(settings, client=FixtureClient(), evidence_type="synthetic")
    assert repeated["status"] == "passed"
    assert repeated["etl"]["publication"]["status"] == "unchanged"
    assert (
        repeated["etl"]["publication"]["generation_id"]
        == first["etl"]["publication"]["generation_id"]
    )
    report = jobs.output_status(settings.output_dir)
    assert report["latest_job"]["job_id"] == repeated["job_id"]
    assert report["latest_acquisition"]["status"] == "complete"
    assert report["acquisition_run_count"] == 2
    assert report["writer_lock_present"] is False
    assert len(list((settings.output_dir / "jobs").glob("*.json"))) == 3


def test_failed_job_retains_existing_snapshot_and_records_failure(settings):
    initial = jobs.run_job(settings, client=FixtureClient(), evidence_type="synthetic")
    failed = jobs.run_job(
        settings,
        client=FixtureClient(fail_data=True),
        refresh=True,
        evidence_type="synthetic",
    )
    assert failed["status"] == "failed"
    assert failed["etl"]["status"] == "failed"
    assert "publication" not in failed["etl"]
    status = jobs.output_status(settings.output_dir)
    assert (
        status["current"]["generation_id"]
        == initial["etl"]["publication"]["generation_id"]
    )
    assert status["latest_job"]["status"] == "failed"
    assert status["latest_acquisition"]["status"] == "failed"
    assert Warehouse(settings.output_dir).verify()["formats_equal"] is True


def test_refreshed_job_retains_exact_observation_history(settings):
    first = jobs.run_job(settings, client=FixtureClient(), evidence_type="synthetic")
    updated = jobs.run_job(
        settings,
        client=FixtureClient(revision=2),
        refresh=True,
        evidence_type="synthetic",
    )
    assert updated["status"] == "passed"
    assert updated["etl"]["publication"]["changes"]["updated"] == 24
    assert (
        updated["etl"]["publication"]["generation_id"]
        != first["etl"]["publication"]["generation_id"]
    )
    assert Warehouse(settings.output_dir).query(
        "SELECT count(*) FROM observation_history"
    )["rows"] == [[48]]


def test_etl_holds_one_lock_across_acquisition_and_publication(settings, monkeypatch):
    original = etl.transform
    visited = []

    class CheckingClient(FixtureClient):
        def get(self, *args, **kwargs):
            assert (settings.output_dir / ".census-etl.lock").is_file()
            return super().get(*args, **kwargs)

    def checked_transform(directory, run_id=None, **kwargs):
        assert (Path(directory) / ".census-etl.lock").is_file()
        assert kwargs["acquire_lock"] is False
        with pytest.raises(ArchiveError, match="locked"):
            Pipeline(settings, FixtureClient(), evidence_type="synthetic").run()
        visited.append(run_id)
        return original(directory, run_id, **kwargs)

    monkeypatch.setattr(etl, "transform", checked_transform)
    result = etl.run_etl(settings, CheckingClient(), evidence_type="synthetic")
    assert result["status"] == "complete"
    assert visited == [result["source_run_id"]]
    assert not (settings.output_dir / ".census-etl.lock").exists()


def test_job_holds_lock_during_source_audit(settings, monkeypatch):
    from census_etl import audit

    original = audit.audit_output

    def checked_audit(directory, *, acquire_lock=True):
        assert acquire_lock is False
        assert (Path(directory) / ".census-etl.lock").exists()
        with pytest.raises(ArchiveError, match="locked"):
            jobs.run_job(settings, client=FixtureClient(), evidence_type="synthetic")
        return original(directory, acquire_lock=False)

    monkeypatch.setattr(audit, "audit_output", checked_audit)
    assert (
        jobs.run_job(settings, client=FixtureClient(), evidence_type="synthetic")[
            "status"
        ]
        == "passed"
    )


@pytest.mark.parametrize(
    "failure",
    [
        ValidationError("Source mismatch"),
        OSError("Sensitive OS details"),
        RuntimeError("secret-api-key-do-not-persist"),
    ],
)
def test_job_checkpoints_controlled_and_unexpected_failures(
    settings, monkeypatch, failure
):
    def fail(*args, **kwargs):
        raise failure

    monkeypatch.setattr(jobs, "run_etl", fail)
    report = jobs.run_job(settings, client=FixtureClient(), evidence_type="synthetic")
    assert report["status"] == "failed"
    assert report["finished_at"] is not None
    saved = Path(report["report_path"]).read_text()
    assert "secret-api-key-do-not-persist" not in saved
    assert "Sensitive OS details" not in saved
    assert jobs._read_latest_job(settings.output_dir)["job_id"] == report["job_id"]
    assert not (settings.output_dir / ".census-etl.lock").exists()


def test_job_records_interruption_and_releases_lock(settings, monkeypatch):
    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(jobs, "run_etl", interrupt)
    with pytest.raises(KeyboardInterrupt):
        jobs.run_job(settings, client=FixtureClient(), evidence_type="synthetic")
    assert jobs._read_latest_job(settings.output_dir)["status"] == "interrupted"
    assert not (settings.output_dir / ".census-etl.lock").exists()


def test_job_rejects_an_existing_lock_without_starting_or_replacing_reports(settings):
    with output_lock(settings.output_dir):
        with pytest.raises(ArchiveError, match="locked"):
            jobs.run_job(settings, client=FixtureClient(), evidence_type="synthetic")
        assert not (settings.output_dir / "jobs").exists()


def test_job_does_not_report_success_for_a_failed_audit(settings, monkeypatch):
    from census_etl import audit

    def fail(*args, **kwargs):
        raise ArchiveError("Published data cannot be reproduced.")

    monkeypatch.setattr(audit, "audit_output", fail)
    result = jobs.run_job(settings, client=FixtureClient(), evidence_type="synthetic")
    assert result["status"] == "failed"
    assert result["etl"]["status"] == "complete"
    assert "cannot be reproduced" in result["error"]
    assert jobs.output_status(settings.output_dir)["latest_job"]["status"] == "failed"


def test_status_before_publication_reports_a_complete_raw_acquisition(settings):
    Pipeline(settings, FixtureClient(), evidence_type="synthetic").run()
    report = jobs.output_status(settings.output_dir)
    assert report["current"] is None
    assert report["latest_job"] is None
    assert report["latest_acquisition"]["status"] == "complete"


def test_status_does_not_create_a_missing_output(tmp_path):
    path = tmp_path / "missing"
    with pytest.raises(ArchiveError, match="No readable"):
        jobs.output_status(path)
    assert not path.exists()


@pytest.mark.parametrize(
    "changed", ["wrong-hash", "bad-id", "escape-path", "bad-json", "missing-report"]
)
def test_status_rejects_corrupted_latest_job_metadata(settings, changed):
    result = jobs.run_job(settings, client=FixtureClient(), evidence_type="synthetic")
    pointer_path = settings.output_dir / "jobs" / "latest.json"
    pointer = json.loads(pointer_path.read_bytes())
    if changed == "wrong-hash":
        pointer["sha256"] = "0" * 64
    elif changed == "bad-id":
        pointer["job_id"] = "../outside"
    elif changed == "escape-path":
        pointer["report_path"] = "../outside.json"
    elif changed == "missing-report":
        Path(result["report_path"]).unlink()
    if changed == "bad-json":
        pointer_path.write_bytes(b"bad JSON")
    else:
        pointer_path.write_text(json.dumps(pointer))
    with pytest.raises(ArchiveError, match="latest job"):
        jobs.output_status(settings.output_dir)


def test_status_displays_active_lock_without_removing_it(settings):
    Pipeline(settings, FixtureClient(), evidence_type="synthetic").run()
    with output_lock(settings.output_dir):
        assert jobs.output_status(settings.output_dir)["writer_lock_present"] is True
        assert (settings.output_dir / ".census-etl.lock").exists()
