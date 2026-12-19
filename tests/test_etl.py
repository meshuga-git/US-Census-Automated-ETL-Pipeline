"""Exercise complete acquisition-to-publication orchestration and recovery."""

from __future__ import annotations

import copy
import json
import urllib.request
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

import census_etl.etl as etl_module
from census_etl.adapters import assemble_cells
from census_etl.archive import Archive
from census_etl.config import Settings, load_config
from census_etl.demo import FixtureClient, demo_config
from census_etl.errors import AcquisitionError, ArchiveError, ValidationError
from census_etl.etl import input_fingerprint, load_acquisition, run_etl, transform
from census_etl.files import write_json
from census_etl.normalize import normalize_cells
from census_etl.pipeline import Pipeline
from census_etl.warehouse import Warehouse


def _settings(directory: Path) -> Settings:
    path = directory / "config.toml"
    path.write_text(demo_config(directory / "output"), encoding="utf-8")
    return load_config(path)


def _manifest_path(settings: Settings, manifest: dict) -> Path:
    return settings.output_dir / "runs" / f"{manifest['run_id']}.json"


def _journals(settings: Settings) -> list[dict]:
    return [
        json.loads(path.read_bytes())
        for path in (settings.output_dir / "transformations").glob("*.json")
    ]


class EmptyClient(FixtureClient):
    """Return successful empty responses for the configured statistical sources."""

    def get(self, url, params=None, authenticate=False):
        response = super().get(url, params, authenticate)
        if params and "get" in params:
            payload = json.loads(response.body)
            return replace(response, body=(json.dumps([payload[0]]) + "\n").encode())
        return response


class PartialClient(FixtureClient):
    """Fail one source while allowing other independent sources to complete."""

    def __init__(self):
        super().__init__()
        self.failed = False

    def get(self, url, params=None, authenticate=False):
        response = super().get(url, params, authenticate)
        if params and "get" in params and not self.failed:
            self.failed = True
            raise AcquisitionError("Synthetic one-request acquisition failure.")
        return response


@pytest.fixture
def acquisition(tmp_path: Path) -> tuple[Settings, dict]:
    settings = _settings(tmp_path)
    manifest = Pipeline(settings, FixtureClient(), evidence_type="synthetic").run()
    assert manifest["status"] == "complete"
    return settings, load_acquisition(settings.output_dir, manifest["run_id"])


def test_complete_etl_is_offline_and_repeat_fingerprint_reuses_generation(
    tmp_path: Path, monkeypatch
) -> None:
    def network_forbidden(*args, **kwargs):
        pytest.fail("The synthetic ETL attempted a real network request.")

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", network_forbidden)
    settings = _settings(tmp_path)
    first = run_etl(settings, FixtureClient(), evidence_type="synthetic")
    second = run_etl(settings, FixtureClient(), evidence_type="synthetic")
    assert first["status"] == second["status"] == "complete"
    assert first["source_run_id"] != second["source_run_id"]
    assert (
        first["completed_source_requests"] == second["completed_source_requests"] == 4
    )
    initial, repeated = first["publication"], second["publication"]
    assert initial["status"] == "published" and repeated["status"] == "unchanged"
    assert initial["generation_id"] == repeated["generation_id"]
    assert initial["row_count"] == 24
    warehouse = Warehouse(settings.output_dir)
    assert warehouse.verify()["formats_equal"]
    assert warehouse.query("SELECT count(*) FROM etl_runs")["rows"] == [[1]]
    assert warehouse.query("SELECT count(*) FROM observation_history")["rows"] == [[24]]
    statuses = sorted(journal["status"] for journal in _journals(settings))
    assert statuses == ["published", "unchanged"]
    assert not (settings.output_dir / ".census-etl.lock").exists()


def test_refreshed_source_creates_semantic_versions_and_keeps_prior_values(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    first = run_etl(settings, FixtureClient(), evidence_type="synthetic")["publication"]
    second = run_etl(
        settings, FixtureClient(revision=1), refresh=True, evidence_type="synthetic"
    )["publication"]
    assert second["generation_id"] != first["generation_id"]
    assert second["changes"] == {
        "inserted": 0,
        "updated": 24,
        "deleted": 0,
        "unchanged": 0,
    }
    warehouse = Warehouse(settings.output_dir)
    assert warehouse.query(
        "SELECT revision, estimate FROM observation_history WHERE geoid='4835000' AND release_year=2023 AND variable_id='B01003_001E' ORDER BY revision"
    )["rows"] == [[1, Decimal("3023")], [2, Decimal("3024")]]
    assert warehouse.query("SELECT count(*) FROM etl_runs")["rows"] == [[2]]
    assert warehouse.verify()["row_count"] == 24


@pytest.mark.parametrize("partial", [False, True])
def test_failed_or_partial_acquisition_preserves_the_current_snapshot(
    tmp_path: Path, partial: bool
) -> None:
    settings = _settings(tmp_path)
    initial = run_etl(settings, FixtureClient(), evidence_type="synthetic")[
        "publication"
    ]
    client = PartialClient() if partial else FixtureClient(fail_data=True)
    result = run_etl(settings, client, refresh=True, evidence_type="synthetic")
    assert result["status"] == ("partial" if partial else "failed")
    assert "publication" not in result
    assert result["errors"]
    assert len(_journals(settings)) == 1
    warehouse = Warehouse(settings.output_dir)
    assert warehouse.current()["generation_id"] == initial["generation_id"]
    assert warehouse.verify()["row_count"] == 24


@pytest.mark.parametrize(
    "status,mode",
    [
        ("partial", "fetch"),
        ("failed", "fetch"),
        ("running", "fetch"),
        ("interrupted", "fetch"),
        ("planned", "plan"),
    ],
)
def test_explicit_incomplete_manifest_never_falls_back(
    acquisition, status: str, mode: str
) -> None:
    settings, complete = acquisition
    incomplete = {**complete, "run_id": "b" * 32, "status": status, "mode": mode}
    write_json(_manifest_path(settings, incomplete), incomplete)
    with pytest.raises(ValidationError, match="Only a complete acquisition"):
        transform(settings.output_dir, incomplete["run_id"])
    assert Warehouse(settings.output_dir).current() is None
    assert not _journals(settings)


def test_default_transform_selects_latest_complete_fetch_and_skips_newer_failed_or_planned_runs(
    acquisition,
) -> None:
    settings, first = acquisition
    second = Pipeline(
        settings, FixtureClient(revision=1), refresh=True, evidence_type="synthetic"
    ).run()
    failed = Pipeline(
        settings, FixtureClient(fail_data=True), refresh=True, evidence_type="synthetic"
    ).run()
    planned = Pipeline(settings, FixtureClient(), evidence_type="synthetic").run(
        plan_only=True
    )
    assert failed["status"] == "failed" and planned["status"] == "planned"
    for day, manifest in enumerate([first, second, failed, planned], 1):
        manifest["started_at"] = f"2024-01-0{day}T00:00:00+00:00"
        write_json(_manifest_path(settings, manifest), manifest)
    assert load_acquisition(settings.output_dir)["run_id"] == second["run_id"]
    receipt = transform(settings.output_dir)
    assert receipt["source_run_id"] == second["run_id"]
    assert Warehouse(settings.output_dir).query(
        "SELECT estimate FROM observations WHERE release_year=2023 AND variable_id='B01003_001E' ORDER BY geoid"
    )["rows"] == [[Decimal("3024")], [Decimal("3024")]]


def test_explicit_older_complete_run_is_reproducible_after_a_refresh(
    acquisition,
) -> None:
    settings, original = acquisition
    refreshed = Pipeline(
        settings, FixtureClient(revision=1), refresh=True, evidence_type="synthetic"
    ).run()
    assert refreshed["run_id"] != original["run_id"]
    receipt = transform(settings.output_dir, original["run_id"])
    assert receipt["source_run_id"] == original["run_id"]
    assert Warehouse(settings.output_dir).query(
        "SELECT estimate FROM observations WHERE release_year=2023 AND variable_id='B01003_001E' ORDER BY geoid"
    )["rows"] == [[Decimal("3023")], [Decimal("3023")]]


def test_empty_result_requires_explicit_snapshot_permission(tmp_path: Path) -> None:
    settings = replace(_settings(tmp_path), allow_empty=True)
    with pytest.raises(ValidationError, match="allow_empty_snapshot=true"):
        run_etl(settings, EmptyClient(), evidence_type="synthetic")
    assert Warehouse(settings.output_dir).current() is None
    journal = _journals(settings)[0]
    assert journal["status"] == "failed"
    assert "no observations" in journal["error"]
    assert not (settings.output_dir / ".census-etl.lock").exists()


def test_explicit_empty_snapshot_can_delete_current_selection(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    initial = run_etl(settings, FixtureClient(), evidence_type="synthetic")[
        "publication"
    ]
    settings = replace(settings, allow_empty=True, allow_empty_snapshot=True)
    empty = run_etl(settings, EmptyClient(), refresh=True, evidence_type="synthetic")[
        "publication"
    ]
    assert empty["generation_id"] != initial["generation_id"]
    assert empty["row_count"] == 0
    assert empty["changes"] == {
        "inserted": 0,
        "updated": 0,
        "deleted": 24,
        "unchanged": 0,
    }
    warehouse = Warehouse(settings.output_dir)
    assert warehouse.verify()["row_count"] == 0
    assert warehouse.query(
        "SELECT count(*) FROM observation_history WHERE change_type='deleted'"
    )["rows"] == [[24]]
    quality = json.loads(Path(empty["files"]["quality"]).read_bytes())
    assert quality["empty_snapshot_allowed"] is True


def test_raw_corruption_is_journaled_and_does_not_replace_a_valid_snapshot(
    acquisition,
) -> None:
    settings, manifest = acquisition
    initial = transform(settings.output_dir, manifest["run_id"])
    data = next(
        item["record"]
        for item in manifest["artifacts"]
        if item["record"]["kind"] == "data"
    )
    path = settings.output_dir / data["object_path"]
    path.write_bytes(path.read_bytes() + b"corruption")
    with pytest.raises(ArchiveError, match="byte-count"):
        transform(settings.output_dir, manifest["run_id"])
    assert sorted(item["status"] for item in _journals(settings)) == [
        "failed",
        "published",
    ]
    warehouse = Warehouse(settings.output_dir)
    assert warehouse.current()["generation_id"] == initial["generation_id"]
    assert warehouse.verify()["row_count"] == 24


@pytest.mark.parametrize(
    "mutation",
    [
        "errors",
        "missing-result",
        "missing-artifact",
        "wrong-sha",
        "wrong-kind",
        "wrong-evidence",
        "wrong-product",
        "invalid-empty-option",
    ],
)
def test_inconsistent_acquisition_provenance_fails_and_releases_lock(
    acquisition, mutation: str
) -> None:
    settings, manifest = acquisition
    data_artifact = next(
        item for item in manifest["artifacts"] if item["record"]["kind"] == "data"
    )
    if mutation == "errors":
        manifest["errors"] = [{"message": "A source did not complete."}]
    elif mutation == "missing-result":
        manifest["results"].pop()
    elif mutation == "missing-artifact":
        manifest["artifacts"].remove(data_artifact)
    elif mutation == "wrong-sha":
        manifest["results"][0]["sha256"] = "0" * 64
    elif mutation == "wrong-kind":
        manifest["results"][0]["kind"] = "bulk"
    elif mutation == "wrong-evidence":
        data_artifact["record"]["context"]["evidence_type"] = "live"
    elif mutation == "wrong-product":
        data_artifact.setdefault("selection_context", {})["dataset"] = "acs/acs1"
    elif mutation == "invalid-empty-option":
        manifest["configuration"]["allow_empty_snapshot"] = "true"
    write_json(_manifest_path(settings, manifest), manifest)
    with pytest.raises(ValidationError):
        transform(settings.output_dir, manifest["run_id"])
    assert Warehouse(settings.output_dir).current() is None
    assert _journals(settings)[0]["status"] == "failed"
    assert not (settings.output_dir / ".census-etl.lock").exists()


def test_fingerprint_ignores_retrieval_times_event_ids_catalog_and_input_order(
    acquisition,
) -> None:
    settings, manifest = acquisition
    cells, _ = assemble_cells(Archive(settings.output_dir), manifest)
    rows, _ = normalize_cells(cells, "synthetic")
    expected = input_fingerprint(rows, manifest)
    changed = copy.deepcopy(manifest)
    changed["run_id"] = "c" * 32
    changed["started_at"] = "2099-01-01T00:00:00Z"
    for artifact in changed["artifacts"]:
        record = artifact["record"]
        record["event_id"] = "d" * 32
        record["fetched_at"] = "2099-01-01T00:00:00Z"
        if record["kind"] == "catalog":
            record["sha256"] = "e" * 64
    changed["artifacts"].reverse()
    assert input_fingerprint(list(reversed(rows)), changed) == expected
    data = next(
        item["record"]
        for item in changed["artifacts"]
        if item["record"]["kind"] == "data"
    )
    data["sha256"] = "f" * 64
    assert input_fingerprint(rows, changed) != expected


def test_changed_variable_metadata_changes_fingerprint_and_semantic_history(
    acquisition,
) -> None:
    settings, manifest = acquisition
    initial = transform(settings.output_dir, manifest["run_id"])

    class MetadataClient(FixtureClient):
        def get(self, url, params=None, authenticate=False):
            response = super().get(url, params, authenticate)
            if url.endswith("/groups/B01003.json"):
                payload = json.loads(response.body)
                payload["variables"]["B01003_001E"]["label"] = "Revised synthetic label"
                return replace(response, body=(json.dumps(payload) + "\n").encode())
            return response

    changed = run_etl(
        settings, MetadataClient(), refresh=True, evidence_type="synthetic"
    )["publication"]
    assert changed["fingerprint"] != initial["fingerprint"]
    assert changed["changes"] == {
        "inserted": 0,
        "updated": 4,
        "deleted": 0,
        "unchanged": 20,
    }
    assert Warehouse(settings.output_dir).query(
        "SELECT DISTINCT label FROM observations WHERE variable_id='B01003_001E'"
    )["rows"] == [["Revised synthetic label"]]


@pytest.mark.parametrize(
    "run_id", ["", "../../outside", "a" * 31, "g" * 32, 123, [], True]
)
def test_invalid_explicit_run_ids_are_rejected(tmp_path: Path, run_id: str) -> None:
    with pytest.raises(ValidationError, match="run-id"):
        load_acquisition(tmp_path, run_id)


def test_missing_or_corrupt_manifest_cannot_be_transformed(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="No complete acquisition"):
        load_acquisition(tmp_path)
    with pytest.raises(ValidationError, match="unreadable"):
        load_acquisition(tmp_path, "a" * 32)
    path = tmp_path / "runs" / ("a" * 32 + ".json")
    path.parent.mkdir()
    path.write_text("{broken", encoding="utf-8")
    with pytest.raises(ValidationError, match="unreadable"):
        load_acquisition(tmp_path)


@pytest.mark.parametrize("evidence", [None, [], {}, 1, "unknown"])
def test_invalid_manifest_evidence_fails_before_archive_binding(
    acquisition, evidence
) -> None:
    settings, manifest = acquisition
    manifest["evidence_type"] = evidence
    write_json(_manifest_path(settings, manifest), manifest)
    with pytest.raises(ValidationError, match="live or synthetic"):
        transform(settings.output_dir, manifest["run_id"])
    assert Warehouse(settings.output_dir).current() is None
    assert not (settings.output_dir / ".census-etl.lock").exists()


def test_unexpected_adapter_failure_is_checkpointed_without_raw_error_details(
    acquisition, monkeypatch
) -> None:
    settings, manifest = acquisition

    def unexpected_failure(*args):
        raise RuntimeError("Untrusted source content that must not enter the journal")

    monkeypatch.setattr(etl_module, "assemble_cells", unexpected_failure)
    with pytest.raises(ArchiveError, match="unexpected failure"):
        transform(settings.output_dir, manifest["run_id"])
    journal = _journals(settings)[0]
    assert journal["status"] == "failed"
    assert "Untrusted source content" not in journal["error"]
    assert not (settings.output_dir / ".census-etl.lock").exists()


def test_interrupted_transformation_is_checkpointed_and_releases_lock(
    acquisition, monkeypatch
) -> None:
    settings, manifest = acquisition

    def interrupt(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(etl_module, "assemble_cells", interrupt)
    with pytest.raises(KeyboardInterrupt):
        transform(settings.output_dir, manifest["run_id"])
    assert _journals(settings)[0]["status"] == "interrupted"
    assert Warehouse(settings.output_dir).current() is None
    assert not (settings.output_dir / ".census-etl.lock").exists()
