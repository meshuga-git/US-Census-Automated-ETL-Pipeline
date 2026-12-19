"""Reproduce a published analytical snapshot from its archived source bytes."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from census_etl import __version__
from census_etl.adapters import assemble_cells
from census_etl.archive import Archive
from census_etl.errors import ArchiveError, CensusETLError, ValidationError
from census_etl.files import output_lock, utc_now
from census_etl.normalize import normalize_cells
from census_etl.pipeline import verify_archive
from census_etl.schema import COLUMNS, SCHEMA_VERSION

_RUN_ID = re.compile(r"[0-9a-f]{32}")
_REFERENCE_FIELDS = (
    "request_id",
    "sha256",
    "source_url",
    "fetched_at",
    "object_path",
    "kind",
    "revision",
)


def _check_publication_metadata(connection: Any, current: dict[str, Any]) -> None:
    """Match publication and revision metadata to the saved database records."""
    metadata = dict(
        connection.execute("SELECT key, value FROM warehouse_metadata").fetchall()
    )
    expected_metadata = {
        "schema_version": str(SCHEMA_VERSION),
        "application_version": current["application_version"],
        "current_generation_id": current["generation_id"],
        "current_fingerprint": current["fingerprint"],
        "evidence_type": current["evidence_type"],
    }
    if any(metadata.get(name) != value for name, value in expected_metadata.items()):
        raise ValidationError(
            "Database publication metadata differs from its generation receipt."
        )
    changes = current["changes"]
    names = ["inserted", "updated", "deleted", "unchanged"]
    if (
        not isinstance(changes, dict)
        or set(changes) != set(names)
        or any(type(changes[name]) is not int or changes[name] < 0 for name in names)
        or changes["inserted"] + changes["updated"] + changes["unchanged"]
        != current["row_count"]
    ):
        raise ValidationError(
            "Publication change counts are inconsistent with its snapshot."
        )
    runs = connection.execute(
        "SELECT generation_id, fingerprint, source_run_id, evidence_type, row_count, inserted_count, updated_count, deleted_count, unchanged_count, previous_generation_id FROM etl_runs WHERE generation_id = ?",
        [current["generation_id"]],
    ).fetchall()
    expected_run = (
        current["generation_id"],
        current["fingerprint"],
        current["source_run_id"],
        current["evidence_type"],
        current["row_count"],
        *(changes[name] for name in names),
        current["previous_generation_id"],
    )
    if runs != [expected_run]:
        raise ValidationError(
            "The database ETL run differs from its generation receipt."
        )
    revisions = dict(
        connection.execute(
            "SELECT change_type, count(*) FROM observation_history WHERE generation_id = ? GROUP BY change_type",
            [current["generation_id"]],
        ).fetchall()
    )
    if set(revisions) - {"inserted", "updated", "deleted"} or any(
        revisions.get(name, 0) != changes[name] for name in names[:3]
    ):
        raise ValidationError(
            "Revision event counts differ from the publication change counts."
        )


def _read_json(path: Path, label: str) -> dict[str, Any]:
    """Read a required JSON object without exposing source contents in errors."""
    try:
        value = json.loads(path.read_bytes())
        if not isinstance(value, dict):
            raise ValueError
        return value
    except (OSError, ValueError, UnicodeError):
        raise ArchiveError(
            f"The {label} is missing, unreadable, or malformed."
        ) from None


def _check_references(
    rows: list[dict[str, Any]], manifest: dict[str, Any]
) -> dict[str, int]:
    """Check every observation reference against a successful source retrieval."""
    artifacts = defaultdict(list)
    for artifact in manifest["artifacts"]:
        record = artifact["record"]
        identity = record["request_id"], record["sha256"], record["kind"]
        artifacts[identity].append(record)
    count = 0
    referenced = set()
    for row in rows:
        references = json.loads(row["source_refs_json"])
        if not isinstance(references, list) or not references:
            raise ValidationError("An observation has no original source references.")
        for reference in references:
            identity = reference["request_id"], reference["sha256"], reference["kind"]
            candidates = artifacts.get(identity, [])
            if not any(
                all(
                    reference.get(field) == record.get(field)
                    for field in _REFERENCE_FIELDS
                )
                for record in candidates
            ):
                raise ValidationError(
                    "An observation reference does not match an accepted source retrieval."
                )
            count += 1
            referenced.add(identity)
    return {
        "observation_source_references": count,
        "referenced_source_objects": len(referenced),
    }


def _audit_locked(output_dir: Path) -> dict[str, Any]:
    """Verify and reconstruct one stable analytical generation under its lock."""
    from census_etl.etl import TRANSFORM_VERSION, input_fingerprint
    from census_etl.warehouse import Warehouse, _trusted_reader

    warehouse = Warehouse(output_dir)
    current = warehouse.current()
    if current is None:
        raise ArchiveError("No analytical generation is available to audit.")
    marker = _read_json(
        output_dir / ".census-etl-archive.json", "archive evidence marker"
    )
    if (
        marker.get("schema_version") != 1
        or marker.get("evidence_type") != current["evidence_type"]
    ):
        raise ValidationError(
            "The archive evidence marker and analytical generation disagree."
        )
    raw_verification = verify_archive(output_dir)
    analytical_verification = warehouse.verify()
    manifest = _read_json(
        Path(current["files"]["source_manifest"]), "generation source manifest"
    )
    run_id = manifest.get("run_id")
    if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
        raise ValidationError(
            "The generation source manifest has an invalid acquisition identifier."
        )
    if (
        run_id != current["source_run_id"]
        or manifest.get("evidence_type") != current["evidence_type"]
    ):
        raise ValidationError("The generation and acquisition provenance disagree.")
    recorded = _read_json(
        output_dir / "runs" / f"{run_id}.json", "original acquisition manifest"
    )
    if manifest != recorded:
        raise ValidationError(
            "The generation source manifest differs from its original acquisition record."
        )
    cells, adapter_counts = assemble_cells(Archive(output_dir), manifest)
    rows, quality = normalize_cells(cells, manifest["evidence_type"])
    if not rows and not manifest["configuration"].get("allow_empty_snapshot", False):
        raise ValidationError(
            "An empty analytical snapshot was not explicitly permitted."
        )
    if len(rows) != current["row_count"]:
        raise ValidationError(
            "The published row count differs from the complete archived source selection."
        )
    reference_counts = _check_references(rows, manifest)
    expected = {row["observation_id"]: row for row in rows}
    projection = ", ".join(f'"{name}"' for name in COLUMNS)
    compared = 0
    connection = _trusted_reader(Path(current["files"]["database"]))
    try:
        cursor = connection.execute(
            f"SELECT {projection} FROM observations ORDER BY observation_id"
        )
        while batch := cursor.fetchmany(2000):
            for values in batch:
                actual = dict(zip(COLUMNS, values))
                original = expected.pop(actual["observation_id"], None)
                if original is None:
                    raise ValidationError(
                        "The database contains an observation absent from the archived source selection."
                    )
                differences = [
                    name for name in COLUMNS if original[name] != actual[name]
                ]
                if differences:
                    raise ValidationError(
                        "Published observation fields differ from source reconstruction: "
                        + ", ".join(differences)
                        + "."
                    )
                compared += 1
        _check_publication_metadata(connection, current)
    finally:
        connection.close()
    if expected:
        raise ValidationError(
            "The database omits observations present in the archived source selection."
        )
    if input_fingerprint(rows, manifest) != current["fingerprint"]:
        raise ValidationError(
            "The generation fingerprint differs from the complete archived source reconstruction."
        )
    saved_quality = _read_json(
        Path(current["files"]["quality"]), "generation quality report"
    )
    if any(saved_quality.get(name) != value for name, value in quality.items()):
        raise ValidationError(
            "Published normalization quality counts differ from source reconstruction."
        )
    if saved_quality.get("adapter_counts") != adapter_counts:
        raise ValidationError(
            "Published source-adapter counts differ from source reconstruction."
        )
    expected_provenance = {
        "source_run_id": manifest["run_id"],
        "source_mode": manifest.get("source_mode", "unspecified"),
        "transform_version": TRANSFORM_VERSION,
        "empty_snapshot_allowed": manifest["configuration"].get(
            "allow_empty_snapshot", False
        ),
        "acquisition_warnings": manifest.get("warnings", []),
        "publication": current["changes"],
    }
    if any(
        saved_quality.get(name) != value for name, value in expected_provenance.items()
    ):
        raise ValidationError(
            "Published quality provenance differs from its acquisition or generation receipt."
        )
    return {
        "status": "verified",
        "audit_version": 1,
        "application_version": __version__,
        "schema_version": SCHEMA_VERSION,
        "audited_at_utc": utc_now(),
        "output_dir": str(output_dir),
        "generation_id": current["generation_id"],
        "source_run_id": run_id,
        "evidence_type": manifest["evidence_type"],
        "source_mode": manifest.get("source_mode", "unspecified"),
        "network_requests": 0,
        "source_cells": len(cells),
        "observations_compared": compared,
        "columns_compared_per_observation": len(COLUMNS),
        "scalar_comparisons": compared * len(COLUMNS),
        "source_reconstruction_equal": True,
        "quality_counts_equal": True,
        "publication_metadata_equal": True,
        "input_fingerprint_equal": True,
        **reference_counts,
        "raw_integrity": raw_verification,
        "analytical_integrity": analytical_verification,
        "scope": "Current snapshot reconstructed with this application from the generation's archived sources; not an independent statistical estimate or a new source retrieval.",
    }


def audit_output(
    output_dir: str | Path, *, acquire_lock: bool = True
) -> dict[str, Any]:
    """Reproduce every current observation and compare all stored fields offline.

    Args:
        output_dir: Existing complete CensusETL output, including raw sources,
            acquisition manifests, and the current analytical generation.
        acquire_lock: Whether to acquire the output writer lock. Set false only
            when the caller already owns that lock for the whole operation.

    Returns:
        JSON-compatible source, field-comparison, and integrity counts. The
        audit never publishes a generation or requests network resources.

    Raises:
        ArchiveError: An input, source reference, output, or lock is unavailable
            or corrupt; a source cannot be reproduced with this application.
        ValidationError: Evidence, selection completeness, values, or quality
            counts differ between saved sources and analytical observations.
    """
    output_dir = Path(output_dir).expanduser().resolve()
    if not output_dir.is_dir():
        raise ArchiveError("Choose an existing CensusETL output directory to audit.")
    if type(acquire_lock) is not bool:
        raise ValidationError("acquire_lock must be a Boolean.")
    context = output_lock(output_dir) if acquire_lock else nullcontext()
    with context:
        import duckdb

        try:
            return _audit_locked(output_dir)
        except CensusETLError:
            raise
        except (OSError, ValueError, KeyError, TypeError, duckdb.Error):
            raise ArchiveError(
                "Source reconstruction found malformed or unreadable evidence."
            ) from None
