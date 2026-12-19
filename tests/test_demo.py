"""Verify that the self-test is offline and clearly separates synthetic data."""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

import pytest

from census_etl.config import load_config
from census_etl.demo import FixtureClient, demo_config, run_demo
from census_etl.errors import ArchiveError
from census_etl.pipeline import Pipeline


def test_demo_runs_offline_and_labels_every_archived_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise real acquisition orchestration without contacting a server."""

    def network_forbidden(*args, **kwargs):
        """Fail if a demonstration makes an actual network request."""
        pytest.fail("The synthetic demo attempted a network request.")

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", network_forbidden)
    result = run_demo(tmp_path / "demo")
    assert result["status"] == "passed"
    assert result["evidence_type"] == "synthetic"
    assert result["data_requests_per_run"] == 4
    assert result["second_run_data_network_calls"] == 0
    assert result["integrity"]["status"] == "verified"
    assert result["integrity"]["run_manifests"] == 2
    for path in (tmp_path / "demo" / "raw" / "history").glob("*/*.json"):
        record = json.loads(path.read_text())
        assert record["context"]["evidence_type"] == "synthetic"
    for path in (tmp_path / "demo" / "runs").glob("*.json"):
        manifest = json.loads(path.read_text())
        assert manifest["evidence_type"] == "synthetic"
        assert manifest["configuration"]["project_name"] == "synthetic-offline-demo"


def test_demo_can_be_repeated_without_overwriting_prior_run_manifests(
    tmp_path: Path,
) -> None:
    """Retain prior evidence when the user repeats the offline self-check."""
    first = run_demo(tmp_path / "demo")
    second = run_demo(tmp_path / "demo")
    assert first["status"] == second["status"] == "passed"
    assert first["first_run_id"] != second["first_run_id"]
    assert second["integrity"]["run_manifests"] == 4


def test_demo_refuses_a_directory_with_existing_live_archive_content(
    tmp_path: Path,
) -> None:
    """Avoid placing demonstration bytes in an existing acquisition archive."""
    directory = tmp_path / "existing"
    (directory / "raw").mkdir(parents=True)
    sentinel = directory / "raw" / "preserve-this.txt"
    sentinel.write_text("existing content", encoding="utf-8")
    with pytest.raises(ArchiveError):
        run_demo(directory)
    assert sentinel.read_text() == "existing content"
    assert not (directory / ".synthetic-demo").exists()


@pytest.mark.parametrize("refresh", [False, True])
def test_live_pipeline_cannot_reuse_or_refresh_a_synthetic_archive(
    tmp_path: Path, refresh: bool
) -> None:
    """Refuse evidence mixing before a live request can replace demo records."""
    output = tmp_path / "demo"
    run_demo(output)
    settings = load_config(output / "demo-config.toml")
    client = FixtureClient()
    try:
        result = Pipeline(settings, client, refresh=refresh, evidence_type="live").run()
    except ArchiveError:
        result = {"status": "failed"}
    assert result["status"] == "failed"
    assert client.calls == []
    assert all(
        json.loads(path.read_text())["context"]["evidence_type"] == "synthetic"
        for path in (output / "raw" / "history").glob("*/*.json")
    )


def test_synthetic_pipeline_cannot_write_to_a_live_archive(tmp_path: Path) -> None:
    """Reject the reverse mixing direction even for an explicit refresh."""
    output = tmp_path / "live"
    path = tmp_path / "config.toml"
    path.write_text(demo_config(output), encoding="utf-8")
    settings = load_config(path)
    # Labeling this controlled transport as live simulates an existing live
    # archive for the guard test; its bytes remain confined to temporary files.
    first = Pipeline(settings, FixtureClient(), evidence_type="live").run()
    assert first["status"] == "complete"
    client = FixtureClient()
    try:
        result = Pipeline(
            settings, client, refresh=True, evidence_type="synthetic"
        ).run()
    except ArchiveError:
        result = {"status": "failed"}
    assert result["status"] == "failed"
    assert client.calls == []
