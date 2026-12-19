"""Transform complete acquisitions into reproducible analytical generations."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from census_etl import __version__
from census_etl.adapters import assemble_cells
from census_etl.archive import Archive
from census_etl.config import Settings
from census_etl.errors import ArchiveError, CensusETLError, ValidationError
from census_etl.files import output_lock, utc_now, write_json
from census_etl.normalize import normalize_cells
from census_etl.pipeline import Pipeline, _bind_evidence_type
from census_etl.schema import SCHEMA_VERSION

TRANSFORM_VERSION = "m2.1"
_RUN_ID = re.compile(r"^[0-9a-f]{32}$")


def load_acquisition(output_dir: Path, run_id: str | None = None) -> dict[str, Any]:
    """Load an explicit run or the latest complete acquisition manifest.

    Args:
        output_dir: Directory containing the raw archive and acquisition runs.
        run_id: Optional 32-character acquisition identifier. An explicit failed
            or partial run is rejected instead of falling back to an older run.

    Returns:
        A complete acquisition manifest with an identity matching its filename.

    Raises:
        ValidationError: A run is invalid, incomplete, or unavailable.
    """
    if run_id is not None and (
        not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id)
    ):
        raise ValidationError("run-id must be a 32-character acquisition identifier.")
    paths = (
        [output_dir / "runs" / f"{run_id}.json"]
        if run_id is not None
        else list((output_dir / "runs").glob("*.json"))
    )
    candidates = []
    for path in paths:
        try:
            manifest = json.loads(path.read_bytes())
            if (
                not isinstance(manifest, dict)
                or manifest.get("run_id") != path.stem
                or not _RUN_ID.fullmatch(path.stem)
                or not isinstance(manifest.get("started_at"), str)
            ):
                raise ValueError
        except (OSError, ValueError, UnicodeError):
            raise ValidationError(
                "An acquisition manifest is unreadable or has an invalid identity."
            ) from None
        if manifest.get("status") == "complete" and manifest.get("mode") == "fetch":
            candidates.append(manifest)
        elif run_id is not None:
            raise ValidationError(
                "Only a complete acquisition can be transformed. Resolve failed or partial source requests first."
            )
    if not candidates:
        raise ValidationError(
            "No complete acquisition is available in this output directory."
        )
    return max(candidates, key=lambda value: (value["started_at"], value["run_id"]))


def input_fingerprint(rows: list[dict[str, Any]], manifest: dict[str, Any]) -> str:
    """Identify normalized content and source definitions independently of time.

    Args:
        rows: Validated normalized observations.
        manifest: Complete acquisition provenance.

    Returns:
        A SHA-256 fingerprint. Retrieval timestamps, local event identifiers,
        and unrelated catalog changes do not create duplicate generations.
        Changed source bytes or variable definitions remain detectable.
    """
    sources = sorted(
        {
            (record["kind"], record["source_url"], record["sha256"])
            for artifact in manifest["artifacts"]
            if (record := artifact["record"])["kind"] != "catalog"
        }
    )
    value = {
        "schema_version": SCHEMA_VERSION,
        "transform_version": TRANSFORM_VERSION,
        "evidence_type": manifest["evidence_type"],
        "rows": sorted((row["observation_id"], row["record_hash"]) for row in rows),
        "sources": sources,
    }
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def transform(
    output_dir: str | Path, run_id: str | None = None, *, acquire_lock: bool = True
) -> dict[str, Any]:
    """Normalize and publish a complete raw acquisition without networking.

    Args:
        output_dir: Acquisition output directory.
        run_id: Optional explicit acquisition identifier; otherwise use the
            latest complete run, ordered by its recorded start time.
        acquire_lock: Acquire the writer lock. Set false only if the caller
            already holds the output directory's lock for the entire operation.

    Returns:
        The current generation receipt, including exact paths and change counts.

    Raises:
        CensusETLError: Input integrity, normalization, or publication fails.
        KeyboardInterrupt: Execution is interrupted after a journal checkpoint.
    """
    from census_etl.warehouse import Warehouse

    output_dir = Path(output_dir).expanduser().resolve()
    with output_lock(output_dir) if acquire_lock else nullcontext():
        manifest = load_acquisition(output_dir, run_id)
        evidence_type = manifest.get("evidence_type")
        if not isinstance(evidence_type, str) or evidence_type not in {
            "live",
            "synthetic",
        }:
            raise ValidationError(
                "The acquisition must identify live or synthetic evidence."
            )
        _bind_evidence_type(output_dir, evidence_type)
        attempt_id = uuid.uuid4().hex
        journal_path = output_dir / "transformations" / f"{attempt_id}.json"
        journal = {
            "schema_version": SCHEMA_VERSION,
            "transform_version": TRANSFORM_VERSION,
            "application_version": __version__,
            "attempt_id": attempt_id,
            "source_run_id": manifest["run_id"],
            "evidence_type": manifest["evidence_type"],
            "source_mode": manifest.get("source_mode", "unspecified"),
            "started_at": utc_now(),
            "status": "running",
        }
        write_json(journal_path, journal)
        try:
            cells, adapter_counts = assemble_cells(Archive(output_dir), manifest)
            rows, quality = normalize_cells(cells, manifest["evidence_type"])
            allow_empty = manifest.get("configuration", {}).get(
                "allow_empty_snapshot", False
            )
            if type(allow_empty) is not bool:
                raise ValidationError("allow_empty_snapshot must be a Boolean.")
            if not rows and not allow_empty:
                raise ValidationError(
                    "The complete acquisition produced no observations. An empty snapshot requires processing.allow_empty_snapshot=true."
                )
            quality.update(
                adapter_counts=adapter_counts,
                source_run_id=manifest["run_id"],
                source_mode=manifest.get("source_mode", "unspecified"),
                transform_version=TRANSFORM_VERSION,
                empty_snapshot_allowed=allow_empty,
                acquisition_warnings=manifest.get("warnings", []),
            )
            fingerprint = input_fingerprint(rows, manifest)
            receipt = Warehouse(output_dir).publish(
                rows, quality, manifest, fingerprint
            )
            journal.update(
                status=receipt["status"],
                finished_at=utc_now(),
                fingerprint=fingerprint,
                generation_id=receipt["generation_id"],
                row_count=len(rows),
                changes=receipt["changes"],
            )
            write_json(journal_path, journal)
            return {**receipt, "transformation_journal": str(journal_path)}
        except (CensusETLError, OSError) as exc:
            journal.update(status="failed", finished_at=utc_now(), error=str(exc))
            write_json(journal_path, journal)
            if isinstance(exc, OSError):
                raise ArchiveError(
                    "An ETL file operation failed. Check paths, space, and permissions."
                ) from None
            raise
        except KeyboardInterrupt:
            journal.update(status="interrupted", finished_at=utc_now())
            write_json(journal_path, journal)
            raise
        except Exception:
            message = (
                "The ETL transformation encountered an unexpected failure. "
                "Inspect the source manifests and application before retrying."
            )
            journal.update(status="failed", finished_at=utc_now(), error=message)
            write_json(journal_path, journal)
            raise ArchiveError(message) from None


def run_etl(
    settings: Settings,
    client: Any | None = None,
    refresh: bool = False,
    evidence_type: str = "live",
    *,
    acquire_lock: bool = True,
) -> dict[str, Any]:
    """Acquire selected sources and publish only a complete successful result.

    Args:
        settings: Validated configuration.
        client: Optional official or explicitly labeled fixture transport.
        refresh: Whether to check cached sources again for changed bytes.
        evidence_type: ``live`` for authentic sources or ``synthetic`` for tests.
        acquire_lock: Hold the output lock across acquisition and publication.
            Set false only when the caller already holds that lock.

    Returns:
        Acquisition status, manifest path, and the publication receipt when
        complete. A partial or failed acquisition leaves analytics unchanged.

    Raises:
        CensusETLError: Configuration, integrity, or ETL validation fails.
    """
    with output_lock(settings.output_dir) if acquire_lock else nullcontext():
        manifest = Pipeline(settings, client, refresh, evidence_type).run(
            acquire_lock=False
        )
        result = {
            "status": manifest["status"],
            "source_run_id": manifest["run_id"],
            "evidence_type": manifest["evidence_type"],
            "source_mode": manifest.get("source_mode"),
            "acquisition_manifest": str(
                settings.output_dir / "runs" / f"{manifest['run_id']}.json"
            ),
            "completed_source_requests": len(manifest["results"]),
            "warnings": manifest["warnings"],
            "errors": manifest["errors"],
        }
        if manifest["status"] == "complete":
            result["publication"] = transform(
                settings.output_dir, manifest["run_id"], acquire_lock=False
            )
        return result
