"""Run noninteractive ETL jobs and inspect their recorded operational status."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from pathlib import Path
from typing import Any

from census_etl import __version__
from census_etl.config import Settings
from census_etl.errors import ArchiveError, CensusETLError
from census_etl.etl import run_etl
from census_etl.files import output_lock, utc_now, write_json

_IDENTIFIER = re.compile(r"^[0-9a-f]{32}$")


def _save_job(output_dir: Path, report: dict[str, Any], *, finished: bool) -> None:
    """Checkpoint a job and update its verified latest pointer after completion."""
    relative = f"jobs/{report['job_id']}.json"
    path = output_dir / relative
    write_json(path, report)
    if finished:
        write_json(
            output_dir / "jobs" / "latest.json",
            {
                "schema_version": 1,
                "job_id": report["job_id"],
                "report_path": relative,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            },
        )


def run_job(
    settings: Settings,
    *,
    refresh: bool = False,
    client: Any | None = None,
    evidence_type: str = "live",
) -> dict[str, Any]:
    """Acquire, publish, and audit one job while holding a single writer lock.

    Args:
        settings: Validated client-controlled selection and output directory.
        refresh: Re-fetch cached sources to check for newly observed revisions.
            Schedulers should normally pass true. False retains normal ETL
            cache behavior while API catalog discovery still checks releases.
        client: Optional injectable transport for explicitly labeled tests.
        evidence_type: ``live`` for authentic data or ``synthetic`` for fixtures.

    Returns:
        A persisted job report with ``passed`` or ``failed`` status, source run,
        publication, and audit results. A failed acquisition does not publish.
        An audit failure is reported without claiming the published data passed.

    Raises:
        ArchiveError: The output lock or job journal cannot be created safely.
        KeyboardInterrupt: The job was interrupted after checkpointing its state.
    """
    from census_etl.audit import audit_output

    output_dir = settings.output_dir
    with output_lock(output_dir):
        job_id = uuid.uuid4().hex
        report = {
            "schema_version": 1,
            "application_version": __version__,
            "job_id": job_id,
            "started_at": utc_now(),
            "finished_at": None,
            "status": "running",
            "evidence_type": evidence_type,
            "project": settings.project_name,
            "config_path": str(settings.config_path),
            "output_dir": str(output_dir),
            "refresh": refresh,
            "report_path": str(output_dir / "jobs" / f"{job_id}.json"),
        }
        _save_job(output_dir, report, finished=False)
        try:
            result = run_etl(
                settings,
                client,
                refresh,
                evidence_type,
                acquire_lock=False,
            )
            report["etl"] = result
            if result["status"] != "complete":
                report.update(
                    status="failed",
                    error="Acquisition did not complete. Review the referenced run errors; analytics were not replaced by this job.",
                )
            else:
                audit = audit_output(output_dir, acquire_lock=False)
                if audit["generation_id"] != result["publication"]["generation_id"]:
                    raise ArchiveError(
                        "The audited generation differs from this job's publication."
                    )
                report.update(status="passed", audit=audit)
        except CensusETLError as exc:
            report.update(
                status="failed", error=str(exc), error_type=type(exc).__name__
            )
        except OSError:
            report.update(
                status="failed",
                error="A local job file operation failed. Check paths, disk space, and permissions.",
                error_type="OSError",
            )
        except KeyboardInterrupt:
            report.update(status="interrupted", finished_at=utc_now())
            _save_job(output_dir, report, finished=True)
            raise
        except Exception:
            report.update(
                status="failed",
                error="An unexpected job failure occurred. Inspect the saved source run and verify the current generation before retrying.",
                error_type="unexpected",
            )
        report["finished_at"] = utc_now()
        _save_job(output_dir, report, finished=True)
        return report


def _read_latest_job(output_dir: Path) -> dict[str, Any] | None:
    """Read a completed job only when its pointer and report identities agree."""
    pointer = output_dir / "jobs" / "latest.json"
    if not pointer.exists():
        return None
    try:
        reference = json.loads(pointer.read_bytes())
        identifier = reference["job_id"]
        if (
            reference["schema_version"] != 1
            or not isinstance(identifier, str)
            or not _IDENTIFIER.fullmatch(identifier)
            or reference["report_path"] != f"jobs/{identifier}.json"
        ):
            raise ValueError
        path = output_dir / reference["report_path"]
        body = path.read_bytes()
        if hashlib.sha256(body).hexdigest() != reference["sha256"]:
            raise ValueError
        report = json.loads(body)
        if report["job_id"] != identifier or report["status"] not in {
            "passed",
            "failed",
            "interrupted",
        }:
            raise ValueError
        return report
    except (OSError, ValueError, KeyError, TypeError):
        raise ArchiveError(
            "The latest job pointer or report is unreadable or failed its integrity check."
        ) from None


def output_status(output_dir: str | Path) -> dict[str, Any]:
    """Summarize current publication and recent operations without networking.

    Args:
        output_dir: Existing acquisition/analytical output directory.

    Returns:
        Current generation, latest acquisition, latest completed job, and lock
        presence. This is an operational summary; use audit for full integrity
        and source-reproducibility checks.

    Raises:
        ArchiveError: The directory or a status record is absent or malformed.
    """
    from census_etl.warehouse import Warehouse

    output_dir = Path(output_dir).expanduser().resolve()
    marker = output_dir / ".census-etl-archive.json"
    try:
        kind = json.loads(marker.read_bytes())
        if kind["schema_version"] != 1 or kind["evidence_type"] not in {
            "live",
            "synthetic",
        }:
            raise ValueError
        runs = []
        for path in (output_dir / "runs").glob("*.json"):
            run = json.loads(path.read_bytes())
            if (
                run["run_id"] != path.stem
                or not _IDENTIFIER.fullmatch(path.stem)
                or not isinstance(run["started_at"], str)
                or run["status"]
                not in {
                    "running",
                    "planned",
                    "complete",
                    "partial",
                    "failed",
                    "interrupted",
                }
            ):
                raise ValueError
            runs.append(run)
    except (OSError, ValueError, TypeError, KeyError):
        raise ArchiveError(
            "No readable Census output status is available. Check the archive directory and its manifests."
        ) from None
    latest_run = (
        max(runs, key=lambda item: (item["started_at"], item["run_id"]))
        if runs
        else None
    )
    current = Warehouse(output_dir).current()
    latest_job = _read_latest_job(output_dir)
    return {
        "status": "available",
        "checked_at": utc_now(),
        "application_version": __version__,
        "output_dir": str(output_dir),
        "evidence_type": kind["evidence_type"],
        "writer_lock_present": (output_dir / ".census-etl.lock").exists(),
        "current": current,
        "acquisition_run_count": len(runs),
        "latest_acquisition": None
        if latest_run is None
        else {
            field: latest_run.get(field)
            for field in [
                "run_id",
                "status",
                "mode",
                "started_at",
                "finished_at",
                "source_mode",
                "errors",
            ]
        },
        "latest_job": latest_job,
        "integrity_scope": "Status pointers and manifests only; run audit for source-to-output verification.",
    }
