"""Run scoped technical acceptance and retain explicit evidence of each check."""

from __future__ import annotations

import json
import os
import platform
import uuid
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, quote_plus

from census_etl import __version__
from census_etl.audit import audit_output
from census_etl.config import Settings, load_config
from census_etl.errors import (
    ArchiveError,
    CensusETLError,
    ConfigurationError,
    ValidationError,
)
from census_etl.etl import run_etl
from census_etl.files import output_lock, utc_now, write_json
from census_etl.m2_demo import run_demo_etl, run_sample
from census_etl.pipeline import make_client

_MARKER = ".census-etl-acceptance.json"
_MARKER_VALUE = {"schema_version": 1, "kind": "census-etl-acceptance"}


def _claim_directory(directory: Path) -> None:
    """Reserve an empty or previously marked acceptance directory without replacing data."""
    if directory.exists() and not directory.is_dir():
        raise ArchiveError("Acceptance output must be a directory.")
    marker = directory / _MARKER
    if marker.exists():
        try:
            if marker.is_symlink() or json.loads(marker.read_bytes()) != _MARKER_VALUE:
                raise ValueError
        except (OSError, ValueError, UnicodeError):
            raise ArchiveError("The acceptance directory marker is invalid.") from None
    elif directory.exists() and any(directory.iterdir()):
        raise ArchiveError(
            "Choose an empty acceptance directory. Existing project data will not be overwritten."
        )
    for relative in ["attempts", "acceptance-report.json", "acceptance-report.md"]:
        if (directory / relative).is_symlink():
            raise ArchiveError("Acceptance report paths must not be symbolic links.")
    directory.mkdir(parents=True, exist_ok=True)


def _redacted_error(error: Exception, secrets: list[str]) -> str:
    """Explain expected failures while excluding supplied authentication values."""
    if isinstance(error, CensusETLError):
        message = str(error)
    elif isinstance(error, ImportError):
        message = "A required runtime package could not be imported. Run SETUP with Python 3.11."
    else:
        message = f"An unexpected {type(error).__name__} interrupted this check. Inspect the local installation and saved inputs before retrying."
    for secret in secrets:
        if secret:
            for variant in {secret, quote(secret, safe=""), quote_plus(secret)}:
                message = message.replace(variant, "[redacted]")
    return message


def _markdown(report: dict[str, Any]) -> str:
    """Render the report as a self-contained technical acceptance summary."""
    lines = [
        "# CensusETL technical acceptance",
        "",
        f"**Result:** {report['status']}  ",
        f"**Scope:** {report['scope']}  ",
        f"**Application:** {report['application_version']}  ",
        f"**Attempt:** {report['attempt_id']}  ",
        f"**Started:** {report['started_at_utc']}",
        "",
        "This report records executed technical checks. It is not a client sign-off",
        "or evidence of an external check marked `not_run` or `not_requested`.",
        "",
        "## Check results",
        "",
        "| Check | Status | Detail |",
        "| --- | --- | --- |",
    ]
    for name, result in report["checks"].items():
        detail = (
            result.get("error")
            or result.get("reason")
            or result.get("summary", "See the JSON report for counts and paths.")
        )
        detail = str(detail).replace("|", "\\|").replace("\n", " ")
        lines.append(f"| `{name}` | {result['status']} | {detail} |")
    lines.extend(
        [
            "",
            "## External acceptance gates",
            "",
            "| Gate | Status | Detail |",
            "| --- | --- | --- |",
        ]
    )
    for name, result in report["external_gates"].items():
        detail = result["reason"].replace("|", "\\|").replace("\n", " ")
        lines.append(f"| `{name}` | {result['status']} | {detail} |")
    lines.extend(
        [
            "",
            "## Interpret this evidence",
            "",
            "Offline synthetic checks validate workflow, revisions, and failure behavior.",
            "The bundled sample contains original published Census values and is replayed",
            "without networking. Source reconstruction compares the archived selection",
            "with every analytical field using this application; it is not an independent",
            "statistical estimator or a new request to the Census Bureau.",
            "",
            "Live checks run only when explicitly selected. They use an isolated output",
            "inside this acceptance attempt and force fresh source requests. The client's",
            "configured production output is not used. API keys are never written to the",
            "report. A successful public bulk check does not prove authenticated API access.",
            "",
            "Review the JSON report for exact counts, platform information, generation",
            "identifiers, paths, and the preserved source configuration.",
            "",
        ]
    )
    return "\n".join(lines)


def _write_markdown(path: Path, text: str) -> None:
    """Atomically publish a complete UTF-8 report next to its JSON counterpart."""
    temporary = path.with_name(f".pending-{uuid.uuid4().hex}.md")
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except OSError:
        raise ArchiveError(
            "The acceptance Markdown report could not be saved."
        ) from None
    finally:
        temporary.unlink(missing_ok=True)


def _save_report(directory: Path, attempt: Path, report: dict[str, Any]) -> None:
    """Keep both this attempt's evidence and the latest acceptance report."""
    for parent in [attempt, directory]:
        write_json(parent / "acceptance-report.json", report)
        _write_markdown(parent / "acceptance-report.md", _markdown(report))


def _runtime() -> dict[str, Any]:
    """Check installed runtime versions without inspecting credential values."""
    from census_etl.cli import doctor

    result = doctor()
    result.pop("api_key_present", None)
    result.pop("api_key_value", None)
    return result


def _official_sample(directory: Path) -> dict[str, Any]:
    """Check known values in the original bundled official population sample."""
    from census_etl.warehouse import Warehouse

    result = run_sample(directory)
    expected = {
        "0600562": (Decimal("78807"), Decimal("46")),
        "0644000": (Decimal("3878718"), Decimal("69")),
        "4835000": (Decimal("2387910"), Decimal("2025")),
    }
    query = Warehouse(directory).query(
        "SELECT geoid, estimate, moe, dataset, release_year, variable_id FROM observations ORDER BY geoid"
    )
    actual = {}
    for geoid, estimate, moe, dataset, year, variable in query["rows"]:
        if (dataset, year, variable) != ("acs/acs1", 2024, "B01003_001E"):
            raise ValidationError(
                "The bundled sample's product, period, or variable differs from its acceptance definition."
            )
        actual[geoid] = (estimate, moe)
    if actual != expected or query["row_count"] != 3:
        raise ValidationError(
            "The bundled official sample does not match its six known estimate/MOE values."
        )
    return {
        "status": "passed",
        "known_source_scalars_compared": 6,
        "row_count": 3,
        "source_mode": "bundled_official",
        "network_requests": 0,
        "generation_id": result["publication"]["generation_id"],
        "output_dir": str(directory),
    }


def _live_selection(
    settings: Settings, directory: Path, key: str | None
) -> dict[str, Any]:
    """Acquire and audit a fresh configured selection in an isolated destination."""
    isolated = replace(settings, output_dir=directory)
    if isolated.datasets and not key:
        raise ConfigurationError(
            "Live API acceptance requires an activated Census key. Use --prompt-key or the configuration's key environment variable. No live request was made."
        )
    with output_lock(directory):
        result = run_etl(
            isolated, make_client(isolated, key), refresh=True, acquire_lock=False
        )
        if result["status"] != "complete":
            raise ValidationError(
                "The live acquisition did not complete. Inspect this attempt's source run manifest for the failed requests."
            )
        try:
            manifest = json.loads(Path(result["acquisition_manifest"]).read_bytes())
        except (OSError, ValueError, UnicodeError):
            raise ArchiveError(
                "The live acquisition did not save readable source evidence."
            ) from None
        if (
            manifest.get("evidence_type") != "live"
            or manifest.get("source_mode") != "network"
            or manifest.get("refresh") is not True
        ):
            raise ValidationError(
                "Live acceptance requires new network acquisition evidence."
            )
        artifacts = manifest["artifacts"]
        if any(item.get("cached") is not False for item in artifacts):
            raise ValidationError(
                "Live acceptance cannot be satisfied by cached source responses."
            )
        data = [item for item in artifacts if item["record"]["kind"] == "data"]
        if isolated.datasets and not data:
            raise ValidationError(
                "The requested live API check acquired no statistical API responses."
            )
        reconstruction = audit_output(directory, acquire_lock=False)
        if reconstruction["generation_id"] != result["publication"]["generation_id"]:
            raise ValidationError(
                "The audited generation differs from this acceptance acquisition's publication."
            )
    return {
        "status": "passed",
        "output_dir": str(directory),
        "source_run_id": result["source_run_id"],
        "generation_id": result["publication"]["generation_id"],
        "row_count": result["publication"]["row_count"],
        "fresh_source_requests": len(artifacts),
        "fresh_statistical_api_responses": len(data),
        "fresh_bulk_responses": sum(
            item["record"]["kind"] == "bulk" for item in artifacts
        ),
        "source_mode": "network",
        "cache_reused": False,
        "authenticated_api_data_tested": bool(data),
        "audit": reconstruction,
    }


def _recovery(directory: Path, source: Path) -> dict[str, Any]:
    """Back up, restore, and reconstruct the official sample in isolated paths."""
    from census_etl.backup import backup_output, inspect_backup, restore_backup

    created = backup_output(source, directory / "official-backup.zip")
    inspected = inspect_backup(directory / "official-backup.zip")
    restored = restore_backup(
        directory / "official-backup.zip", directory / "restored-official"
    )
    audited = audit_output(directory / "restored-official")
    if audited["observations_compared"] != 3:
        raise ValidationError(
            "The restored official sample does not contain its three expected observations."
        )
    return {
        "status": "passed",
        "backup": created,
        "inspection": inspected,
        "restoration": restored,
        "audit": audited,
    }


def run_acceptance(
    output_dir: str | Path,
    *,
    config_path: str | Path | None = None,
    live: bool = False,
    api_key: str | None = None,
) -> dict[str, Any]:
    """Execute scoped acceptance checks and save JSON and Markdown evidence.

    Args:
        output_dir: Empty or previously marked acceptance directory. Every
            invocation creates an isolated attempt and retains earlier evidence.
        config_path: Optional client configuration to validate. Required when
            live is true; its production output directory is never used.
        live: Explicit opt-in for fresh network acquisition of the client
            selection. Offline checks always run without network requests.
        api_key: Optional in-memory Census key. Otherwise read the selected
            configuration's key environment variable for live API acceptance.

    Returns:
        A JSON-compatible report with status passed or failed for the requested
        technical scope, per-check results, external gates, and saved paths.
        Checks not executed are never described as passed.

    Raises:
        ArchiveError: Output is unsafe, locked, or reports cannot be persisted.
        ConfigurationError: An option has an invalid type.
        KeyboardInterrupt: The run is interrupted after saving its report.
    """
    if type(live) is not bool or (api_key is not None and not isinstance(api_key, str)):
        raise ConfigurationError(
            "live must be a Boolean and api_key must be a string or null."
        )
    directory = Path(output_dir).expanduser().resolve()
    _claim_directory(directory)
    with output_lock(directory):
        write_json(directory / _MARKER, _MARKER_VALUE)
        attempt_id = uuid.uuid4().hex
        attempt = directory / "attempts" / attempt_id
        attempt.mkdir(parents=True, exist_ok=False)
        report: dict[str, Any] = {
            "report_version": 1,
            "application_version": __version__,
            "attempt_id": attempt_id,
            "started_at_utc": utc_now(),
            "finished_at_utc": None,
            "status": "running",
            "scope": "offline_and_requested_live_selection" if live else "offline",
            "platform": platform.system(),
            "python": platform.python_version(),
            "checks": {},
            "external_gates": {
                "authenticated_api_data": {
                    "status": "not_run",
                    "reason": "No fresh authenticated API statistical response has been checked in this attempt.",
                },
                "windows_execution": {
                    "status": "not_run",
                    "reason": "Acceptance has not completed on Windows in this attempt.",
                },
                "client_sign_off": {
                    "status": "not_run",
                    "reason": "Technical execution does not record a client's contractual sign-off.",
                },
                "client_git_delivery": {
                    "status": "not_run",
                    "reason": "Acceptance does not push code or verify a client-controlled Git remote.",
                },
            },
            "paths": {
                "attempt_dir": str(attempt),
                "json": str(directory / "acceptance-report.json"),
                "markdown": str(directory / "acceptance-report.md"),
            },
            "requirement_evidence": {
                "installation": "runtime",
                "incremental_updates_and_failure_recovery": "synthetic_etl",
                "original_statistical_values": "official_sample",
                "source_provenance_and_exact_exports": "official_audit",
                "backup_and_restore": "recovery",
                "configured_source_selection": "configuration",
                "fresh_live_source_access": "live_selection",
            },
        }
        secrets = [api_key.strip()] if api_key else []
        settings = None
        _save_report(directory, attempt, report)

        def check(
            name: str, action: Callable[[], dict[str, Any]], summary: str
        ) -> dict[str, Any] | None:
            """Execute one check and save its outcome before continuing."""
            started = utc_now()
            try:
                result = action()
                if not isinstance(result, dict) or result.get("status") in {
                    "failed",
                    "partial",
                    "interrupted",
                }:
                    raise ValidationError(
                        "The check did not produce a successful result."
                    )
                report["checks"][name] = {
                    "status": "passed",
                    "summary": summary,
                    "started_at_utc": started,
                    "finished_at_utc": utc_now(),
                    "result": result,
                }
            except Exception as error:
                report["checks"][name] = {
                    "status": "failed",
                    "error": _redacted_error(error, secrets),
                    "started_at_utc": started,
                    "finished_at_utc": utc_now(),
                }
                result = None
            except KeyboardInterrupt:
                report["checks"][name] = {
                    "status": "interrupted",
                    "reason": "The operator interrupted this check before it completed.",
                    "started_at_utc": started,
                    "finished_at_utc": utc_now(),
                }
                raise
            _save_report(directory, attempt, report)
            return result

        try:
            check(
                "runtime",
                _runtime,
                "Installed Python, DuckDB, and Polars checks completed.",
            )
            synthetic = check(
                "synthetic_etl",
                lambda: run_demo_etl(attempt / "synthetic"),
                "24 synthetic observations; unchanged repeat, revisions, and failed-acquisition preservation.",
            )
            if synthetic is not None:
                check(
                    "synthetic_audit",
                    lambda: audit_output(attempt / "synthetic"),
                    "All current synthetic fields reconstructed from archived inputs.",
                )
            else:
                report["checks"]["synthetic_audit"] = {
                    "status": "not_run",
                    "reason": "The prerequisite synthetic ETL check did not complete.",
                }
            official = check(
                "official_sample",
                lambda: _official_sample(attempt / "official"),
                "Three authentic bundled population observations and six known source scalars.",
            )
            if official is not None:
                check(
                    "official_audit",
                    lambda: audit_output(attempt / "official"),
                    "All current official sample fields reconstructed from original archived bytes.",
                )
                check(
                    "recovery",
                    lambda: _recovery(attempt, attempt / "official"),
                    "Verified backup, restore to a new directory, and complete source reconstruction.",
                )
            else:
                for dependent in ["official_audit", "recovery"]:
                    report["checks"][dependent] = {
                        "status": "not_run",
                        "reason": "The prerequisite bundled official sample check did not complete.",
                    }
            if config_path is not None:

                def configuration() -> dict[str, Any]:
                    """Validate the client's selection without touching its output."""
                    nonlocal settings
                    settings = load_config(config_path)
                    return json.loads(json.dumps(settings.public_dict()))

                check(
                    "configuration",
                    configuration,
                    "Client settings validated locally; live checks use an isolated output. Source availability is not inferred by this local check.",
                )
            elif live:
                report["checks"]["configuration"] = {
                    "status": "failed",
                    "error": "Specify --config when requesting live acceptance.",
                }
            else:
                report["checks"]["configuration"] = {
                    "status": "not_requested",
                    "reason": "No client configuration was supplied; the bundled examples define this offline scope.",
                }
            if live and settings is not None:
                key = (
                    api_key or os.environ.get(settings.key_env) or ""
                ).strip() or None
                if key:
                    secrets.append(key)
                selected = check(
                    "live_selection",
                    lambda: _live_selection(settings, attempt / "live", key),
                    "Fresh configured acquisition and complete source reconstruction.",
                )
                if selected is not None and selected["authenticated_api_data_tested"]:
                    report["external_gates"]["authenticated_api_data"] = {
                        "status": "passed",
                        "reason": f"Validated {selected['fresh_statistical_api_responses']} fresh authenticated statistical API responses for this selected configuration.",
                    }
                elif settings.datasets:
                    report["external_gates"]["authenticated_api_data"] = {
                        "status": "failed",
                        "reason": "The requested fresh authenticated API acceptance did not complete.",
                    }
                else:
                    report["external_gates"]["authenticated_api_data"] = {
                        "status": "not_requested",
                        "reason": "This live configuration contains bulk files only; authenticated API data was not tested.",
                    }
            else:
                report["checks"]["live_selection"] = {
                    "status": "not_run",
                    "reason": "Live acquisition was not requested or no valid client configuration is available.",
                }
            failures = [
                name
                for name, result in report["checks"].items()
                if result["status"] == "failed"
            ]
            report["status"] = "failed" if failures else "passed"
            report["failed_checks"] = failures
            if report["platform"] == "Windows":
                report["external_gates"]["windows_execution"] = {
                    "status": "failed" if failures else "passed",
                    "reason": "This technical acceptance attempt executed on Windows; its check results are recorded above.",
                }
            report["finished_at_utc"] = utc_now()
            _save_report(directory, attempt, report)
            return report
        except KeyboardInterrupt:
            report.update(status="interrupted", finished_at_utc=utc_now())
            _save_report(directory, attempt, report)
            raise
