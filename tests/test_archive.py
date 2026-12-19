"""Test raw response preservation, revision history, and archive integrity."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from census_etl import archive as archive_module
from census_etl.archive import Archive
from census_etl.errors import ArchiveError
from census_etl.http import HttpResponse


def response(body: bytes = b'[["NAME"],["Example"]]') -> HttpResponse:
    """Create a successful response with deliberate credential redaction cases.

    Args:
        body: Original bytes to archive.

    Returns:
        A response fixture with a stable public request identity.
    """
    return HttpResponse(
        body=body,
        headers={"Content-Type": "application/json", "Set-Cookie": "private-cookie"},
        status=200,
        url="https://api.census.gov/data/2024/acs/acs5?get=NAME&for=state%3A06&key=private-key",
        attempts=1,
        fetched_at="2026-12-19T12:00:00+00:00",
    )


def test_preserves_original_bytes_and_safe_provenance(tmp_path: Path) -> None:
    """Keep exact source bytes and include neither keys nor cookies in metadata."""
    archive = Archive(tmp_path)
    source = response(b'[ ["NAME"], ["Example"] ]\n')
    record = archive.store(source, "data", {"dataset": "acs/acs5", "year": 2024})
    assert archive.read(record) == source.body
    assert archive.lookup(source.url) == record
    metadata = json.dumps(record)
    assert "private-key" not in metadata
    assert "private-cookie" not in metadata
    assert record["revision"] == 1
    assert record["previous_sha256"] is None
    assert record["context"]["year"] == 2024


def test_identical_retrievals_reuse_one_content_object(tmp_path: Path) -> None:
    """Record both retrieval events without duplicating identical content."""
    archive = Archive(tmp_path)
    first = archive.store(response(), "data")
    second = archive.store(response(), "data")
    assert first["sha256"] == second["sha256"]
    assert first["event_id"] != second["event_id"]
    assert first["revision"] == second["revision"] == 1
    assert len(list((tmp_path / "raw" / "objects").rglob("*.bin"))) == 1
    assert len(list((tmp_path / "raw" / "history").rglob("*.json"))) == 2
    assert archive.lookup(response().url) == second


def test_changed_content_preserves_old_version_and_advances_local_revision(
    tmp_path: Path,
) -> None:
    """Retain earlier bytes when refreshed official content changes."""
    archive = Archive(tmp_path)
    first = archive.store(response(b"first"), "data")
    second = archive.store(response(b"second"), "data")
    third = archive.store(response(b"second"), "data")
    assert archive.read(first) == b"first"
    assert archive.read(second) == b"second"
    assert second["revision"] == third["revision"] == 2
    assert second["previous_sha256"] == first["sha256"]
    assert third["previous_sha256"] == first["sha256"]
    assert len(list((tmp_path / "raw" / "objects").rglob("*.bin"))) == 2


def test_missing_request_is_a_cache_miss(tmp_path: Path) -> None:
    """Treat an unseen request as a cache miss without creating output files."""
    archive = Archive(tmp_path)
    assert archive.lookup("https://api.census.gov/data.json") is None
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("replacement", [b"bad", b"not-the-original-xx"])
def test_cache_lookup_rejects_corrupt_objects(
    tmp_path: Path, replacement: bytes
) -> None:
    """Validate cached bytes before allowing the pipeline to reuse them."""
    archive = Archive(tmp_path)
    record = archive.store(response(b"source-original-xx"), "data")
    (tmp_path / record["object_path"]).write_bytes(replacement)
    with pytest.raises(ArchiveError, match="check"):
        archive.lookup(response().url)


def test_missing_object_is_an_integrity_error(tmp_path: Path) -> None:
    """Distinguish a broken archive from an ordinary missing request."""
    archive = Archive(tmp_path)
    record = archive.store(response(), "data")
    (tmp_path / record["object_path"]).unlink()
    with pytest.raises(ArchiveError, match="missing"):
        archive.lookup(response().url)


def test_invalid_request_json_is_an_integrity_error(tmp_path: Path) -> None:
    """Reject malformed request metadata instead of silently downloading again."""
    archive = Archive(tmp_path)
    record = archive.store(response(), "data")
    latest = tmp_path / "raw" / "requests" / f"{record['request_id']}.json"
    latest.write_text("{broken", encoding="utf-8")
    with pytest.raises(ArchiveError, match="invalid JSON"):
        archive.lookup(response().url)


def test_record_path_cannot_escape_archive(tmp_path: Path) -> None:
    """Refuse a modified object path before reading unrelated local files."""
    archive = Archive(tmp_path)
    record = archive.store(response(), "data")
    record["object_path"] = "../../private.txt"
    with pytest.raises(ArchiveError, match="invalid schema"):
        archive.read(record)


def test_failed_latest_update_retains_previous_readable_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep the prior current record intact if publishing a refresh fails."""
    archive = Archive(tmp_path)
    first = archive.store(response(b"first"), "data")
    original_replace = archive_module.os.replace

    def fail_latest(source: str, destination: Path) -> None:
        """Simulate a write failure when replacing the latest request pointer."""
        if Path(destination).parent.name == "requests":
            raise OSError("simulated disk failure")
        original_replace(source, destination)

    monkeypatch.setattr(archive_module.os, "replace", fail_latest)
    with pytest.raises(ArchiveError, match="Cannot write"):
        archive.store(response(b"second"), "data")
    assert archive.lookup(response().url) == first
    assert archive.read(first) == b"first"
    assert not list(tmp_path.rglob("*.tmp"))


def test_context_cannot_store_credential_fields(tmp_path: Path) -> None:
    """Reject secret-bearing context before creating archive objects."""
    archive = Archive(tmp_path)
    with pytest.raises(ArchiveError, match="credential"):
        archive.store(response(), "data", {"nested": {"api_key": "secret"}})
    assert not list(tmp_path.iterdir())


def test_context_urls_remove_query_credentials(tmp_path: Path) -> None:
    """Remove secret parameters even from informational non-Census URLs."""
    archive = Archive(tmp_path)
    record = archive.store(
        response(), "data", {"reference": "https://example.com/doc?key=secret&v=1"}
    )
    assert record["context"]["reference"] == "https://example.com/doc?v=1"


def test_nonfinite_context_is_not_published(tmp_path: Path) -> None:
    """Avoid producing nonstandard JSON provenance documents."""
    archive = Archive(tmp_path)
    with pytest.raises(ArchiveError, match="finite"):
        archive.store(response(), "data", {"invalid": float("nan")})
    assert not list(tmp_path.iterdir())
