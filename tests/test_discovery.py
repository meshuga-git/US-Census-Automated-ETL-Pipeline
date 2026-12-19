"""Verify discovery provenance and prevent invalid or mixed-source archives."""

import json
from dataclasses import replace

import pytest

from census_etl.archive import Archive
from census_etl.catalog import CATALOG_URL
from census_etl.demo import FixtureClient, run_demo
from census_etl.errors import ArchiveError, ValidationError
from census_etl.pipeline import discover, verify_archive


def test_discovery_preserves_catalog_bytes_and_filters_exact_product(tmp_path):
    """Archive the original response and publish only the requested product."""
    client = FixtureClient()
    result = discover(tmp_path, "acs/acs5", client)
    assert [entry["year"] for entry in result["releases"]] == [2022, 2023]
    archived = Archive(tmp_path).read(result["catalog"])
    assert json.loads(archived)["dataset"][0]["c_vintage"] == 2022
    assert result["catalog"]["context"]["evidence_type"] == "live"
    assert json.loads((tmp_path / "discovery.json").read_text()) == result
    assert verify_archive(tmp_path)["latest_requests"] == 1
    assert client.calls == [CATALOG_URL]


def test_invalid_catalog_does_not_publish_a_discovery_result(tmp_path):
    """Reject a source error page before publishing successful provenance."""

    class InvalidCatalog(FixtureClient):
        def get(self, *args, **kwargs):
            return replace(super().get(*args, **kwargs), body=b"<html>Not data</html>")

    with pytest.raises(ValidationError):
        discover(tmp_path, client=InvalidCatalog())
    assert not (tmp_path / "discovery.json").exists()
    assert not (tmp_path / ".census-etl.lock").exists()


def test_unavailable_discovery_filter_does_not_claim_success(tmp_path):
    """Retain the valid catalog but decline to publish an unavailable selection."""
    with pytest.raises(ValidationError, match="No releases"):
        discover(tmp_path, "dec/dhc", FixtureClient())
    assert Archive(tmp_path).lookup(CATALOG_URL) is not None
    assert not (tmp_path / "discovery.json").exists()


def test_discovery_cannot_relabel_a_synthetic_archive(tmp_path):
    """Reject live discovery in a synthetic destination before any network call."""
    run_demo(tmp_path)
    client = FixtureClient()
    with pytest.raises(ArchiveError, match="separate live"):
        discover(tmp_path, client=client)
    assert not client.calls


def test_missing_archive_has_an_actionable_verification_error(tmp_path):
    """Do not report verification success when no source history exists."""
    with pytest.raises(ArchiveError, match="No raw retrieval history"):
        verify_archive(tmp_path)
