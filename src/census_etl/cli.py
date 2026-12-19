"""Provide interactive and scriptable commands for local Census ETL."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import platform
import re
import ssl
import sys
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any
from uuid import UUID

from census_etl import __version__
from census_etl.catalog import SUPPORTED_DATASETS
from census_etl.config import default_config, load_config
from census_etl.demo import run_demo
from census_etl.errors import CensusETLError, ConfigurationError, ValidationError
from census_etl.pipeline import Pipeline, discover, make_client, verify_archive


def _parser() -> argparse.ArgumentParser:
    """Build the command interface with explicit paths and modes."""
    parser = argparse.ArgumentParser(
        prog="census-etl",
        description="Acquire, audit, and maintain Census data with DuckDB, Parquet, and CSV (M3).",
    )
    parser.add_argument(
        "--version", action="version", version=f"CensusETL {__version__}"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser(
        "init", help="Create a configuration using interactive prompts."
    )
    init.add_argument("--config", type=Path, default=Path("config.toml"))
    init.add_argument(
        "--defaults",
        action="store_true",
        help="Write the example configuration without prompts.",
    )
    for name, help_text in [
        ("validate", "Validate configuration without networking."),
        ("plan", "Discover metadata and save a data-request plan."),
        ("fetch", "Acquire selected data responses and official bulk files."),
        ("run", "Acquire, normalize, validate, and publish a complete snapshot."),
        ("job", "Run unattended ETL and source audit with a persistent job report."),
    ]:
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--config", type=Path, default=Path("config.toml"))
        if name in {"plan", "fetch", "run", "job"}:
            command.add_argument(
                "--refresh",
                action="store_true",
                help="Re-fetch cached metadata and data to detect source changes.",
            )
        if name in {"fetch", "run"}:
            command.add_argument(
                "--prompt-key",
                action="store_true",
                help="Read a key from a hidden local prompt.",
            )
    discovery = commands.add_parser(
        "discover", help="Read and archive the current official release catalog."
    )
    discovery.add_argument("--dataset", choices=SUPPORTED_DATASETS)
    discovery.add_argument("--output", type=Path, default=Path("output"))
    demo = commands.add_parser(
        "demo",
        help="Run the synthetic offline demonstration twice and verify cache reuse.",
    )
    demo.add_argument("--output", type=Path, default=Path("output/demo"))
    verify = commands.add_parser(
        "verify", help="Verify archived checksums and manifest references."
    )
    verify.add_argument("--output", type=Path, default=Path("output"))
    for name, help_text in [
        ("transform", "Publish an existing complete acquisition without networking."),
        ("query", "Run a local read-only SQL query against current observations."),
        ("verify-analytics", "Verify all current analytical files and values."),
        ("demo-etl", "Test the full ETL with labeled synthetic fixtures offline."),
        ("sample", "Process bundled original Census data without a key or network."),
    ]:
        command = commands.add_parser(name, help=help_text)
        default = (
            "output/synthetic-etl"
            if name == "demo-etl"
            else "output/official-sample"
            if name == "sample"
            else "output"
        )
        command.add_argument("--output", type=Path, default=Path(default))
        if name == "transform":
            command.add_argument(
                "--run-id",
                help="Complete acquisition identifier; otherwise use the latest complete run.",
            )
        if name == "query":
            command.add_argument(
                "--sql", required=True, help="One SELECT or WITH statement."
            )
            command.add_argument(
                "--limit",
                type=int,
                default=1000,
                help="Maximum returned rows (1 to 100000).",
            )
    commands.add_parser("doctor", help="Check this Python installation and package.")
    for name, help_text in [
        ("audit", "Reproduce current observations from their archived sources."),
        ("status", "Inspect current generation and recent job/acquisition status."),
        ("accept", "Run local acceptance checks; networking requires --live."),
        ("backup", "Create a new verified ZIP snapshot of a Census output."),
    ]:
        command = commands.add_parser(name, help=help_text)
        command.add_argument(
            "--output",
            type=Path,
            default=Path("output/acceptance") if name == "accept" else Path("output"),
        )
        if name == "accept":
            command.add_argument(
                "--config",
                type=Path,
                help="Optional client selection to validate or test live.",
            )
            command.add_argument(
                "--live",
                action="store_true",
                help="Explicitly acquire the configured official sources in an isolated acceptance output.",
            )
            command.add_argument(
                "--prompt-key",
                action="store_true",
                help="Read a Census key from a hidden prompt for live acceptance.",
            )
        if name == "backup":
            command.add_argument(
                "--destination",
                type=Path,
                required=True,
                help="New backup ZIP path outside the source output.",
            )
            command.add_argument(
                "--max-bytes",
                type=int,
                default=4 * 1024**3,
                help="Maximum uncompressed snapshot bytes (default 4 GiB).",
            )
    for name, help_text in [
        (
            "inspect-backup",
            "Verify a backup's members, manifest, and hashes without extracting.",
        ),
        ("restore", "Restore a verified backup to a new output directory."),
    ]:
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--backup", type=Path, required=True)
        command.add_argument(
            "--max-bytes",
            type=int,
            default=4 * 1024**3,
            help="Maximum uncompressed snapshot bytes (default 4 GiB).",
        )
        if name == "restore":
            command.add_argument(
                "--destination",
                type=Path,
                required=True,
                help="New directory; an existing destination is never overwritten.",
            )
    commands.add_parser("menu", help="Open the interactive menu.")
    return parser


def _json(value: Any) -> None:
    """Print readable UTF-8-compatible JSON to the terminal."""

    def encode(item: Any) -> str:
        """Preserve exact decimal digits and standard temporal values."""
        if isinstance(item, Decimal):
            return format(item, "f")
        if isinstance(item, (date, datetime, time)):
            return item.isoformat()
        if isinstance(item, (timedelta, UUID)):
            return str(item)
        if isinstance(item, bytes):
            return "0x" + item.hex()
        raise TypeError(f"Unsupported JSON value: {type(item).__name__}.")

    print(
        json.dumps(
            value,
            indent=2,
            sort_keys=True,
            ensure_ascii=True,
            allow_nan=False,
            default=encode,
        )
    )


def _query_json(value: dict[str, Any]) -> None:
    """Print query output or explain unsupported JSON result values.

    Args:
        value: Result returned by a successful read-only warehouse query.

    Raises:
        ValidationError: A result scalar or dictionary key cannot be serialized,
            or a query produces nonfinite floating-point values.
    """
    try:
        _json(value)
    except (TypeError, ValueError):
        raise ValidationError(
            "This query returned a value that JSON cannot represent. "
            "Cast unusual result types to VARCHAR and replace nonfinite "
            "numbers before querying again."
        ) from None


def doctor() -> dict[str, Any]:
    """Check the local Python, DuckDB, and Polars runtime without networking.

    Returns:
        Runtime details suitable for a support report.

    Raises:
        ConfigurationError: Python or an installed runtime dependency is unsuitable.
    """
    if sys.version_info < (3, 11):
        raise ConfigurationError(
            "Use Python 3.11 or newer; Python 3.11 is the primary target."
        )
    try:
        import duckdb
        import polars

        runtime_versions = {"duckdb": version("duckdb"), "polars": version("polars")}
        if runtime_versions != {"duckdb": "2.0.1", "polars": "2.2.0"}:
            raise ConfigurationError(
                "Install the tested dependencies with requirements-runtime.txt or rerun SETUP."
            )
        duckdb.sql("SELECT 1").fetchall()
        polars.DataFrame({"ready": [True]}).height
    except (ImportError, PackageNotFoundError):
        raise ConfigurationError(
            "M3 needs DuckDB and Polars. Run SETUP or install requirements-runtime.txt in this environment."
        ) from None
    return {
        "status": "ready",
        "application_version": __version__,
        "python": platform.python_version(),
        "executable": sys.executable,
        "platform": platform.system(),
        "tls": ssl.OPENSSL_VERSION,
        "runtime_dependencies": runtime_versions,
        "primary_test_target": "Python 3.11",
        "api_key_present": bool(os.environ.get("CENSUS_API_KEY")),
        "api_key_value": "never displayed",
    }


def _prompt(message: str, default: str) -> str:
    """Read a local setting, using its displayed default for an empty answer."""
    return input(f"{message} [{default}]: ").strip() or default


def _parse_years(value: str) -> list[int] | str:
    """Parse an interactive release-year selection."""
    if value in {"latest", "all"}:
        return value
    if re.fullmatch(r"\d{4}-\d{4}", value):
        start, end = map(int, value.split("-"))
        if end < start or end - start > 110:
            raise ConfigurationError(
                "Use an ascending year range of at most 111 years."
            )
        return list(range(start, end + 1))
    try:
        return [int(item.strip()) for item in value.split(",")]
    except ValueError:
        raise ConfigurationError(
            "Enter years such as 2023, 2021-2023, latest, or all."
        ) from None


def initialize(path: Path, defaults: bool = False) -> Path:
    """Create and validate a new configuration without overwriting an existing file.

    Args:
        path: Destination TOML file.
        defaults: Whether to use the standard example without interactive input.

    Returns:
        Absolute path of the created configuration.

    Raises:
        ConfigurationError: Input is invalid or the destination already exists.
    """
    path = path.expanduser().resolve()
    if path.exists():
        raise ConfigurationError(
            f"{path.name} already exists. Choose a new --config path or edit that file."
        )
    text = default_config()
    if not defaults:
        name = _prompt("Project name", "municipal-census")
        output = _prompt("Output directory (relative to the configuration)", "output")
        product = _prompt(
            "Dataset: acs/acs5, acs/acs1, dec/sf1, dec/dhc, or dec/pl", "acs/acs5"
        )
        if product not in SUPPORTED_DATASETS:
            raise ConfigurationError("Choose one of the listed dataset identifiers.")
        default_year = (
            "2000,2010"
            if product == "dec/sf1"
            else "2020"
            if product.startswith("dec/")
            else "2023"
        )
        years = _parse_years(
            _prompt("Release years (comma list, range, latest, or all)", default_year)
        )
        locations = _prompt(
            "Municipalities as state:place pairs, separated by commas",
            "48:35000,06:44000",
        )
        text = (
            "# Created by CensusETL. The API key is read locally, never from this file.\n"
            "schema_version = 1\n\n[project]\n"
            f"name = {json.dumps(name, ensure_ascii=False)}\noutput_dir = {json.dumps(output, ensure_ascii=False)}\n\n"
            '[api]\nkey_env = "CENSUS_API_KEY"\n\n[[datasets]]\n'
            f"dataset = {json.dumps(product)}\nyears = {json.dumps(years)}\n"
            "# Omitted variables use the release-specific defaults.\n"
        )
        for pair in locations.split(","):
            parts = pair.strip().split(":")
            if len(parts) != 2:
                raise ConfigurationError(
                    "Each municipality must use state:place, such as 06:44000."
                )
            text += (
                '\n[[geographies]]\nlevel = "place"\n'
                f"state = {json.dumps(parts[0])}\ncode = {json.dumps(parts[1])}\n"
            )
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8") as stream:
            stream.write(text)
        load_config(path)
    except CensusETLError:
        path.unlink(missing_ok=True)
        raise
    except FileExistsError:
        raise ConfigurationError(
            "The configuration already exists; no file was overwritten."
        ) from None
    except OSError:
        raise ConfigurationError(
            "Cannot write the configuration at the selected path."
        ) from None
    return path


def _run_summary(manifest: dict[str, Any], output_dir: Path) -> int:
    """Print a compact result and return the correct process exit status."""
    _json(
        {
            "status": manifest["status"],
            "mode": manifest["mode"],
            "evidence_type": manifest["evidence_type"],
            "manifest": str(output_dir / "runs" / f"{manifest['run_id']}.json"),
            "planned_data_requests": manifest.get("planned_data_requests", 0),
            "planned_bulk_files": manifest.get("planned_bulk_files", 0),
            "completed_source_requests": len(manifest["results"]),
            "cached_artifacts": sum(a["cached"] for a in manifest["artifacts"]),
            "warnings": manifest["warnings"],
            "errors": manifest["errors"],
        }
    )
    return 0 if manifest["status"] in {"complete", "planned"} else 2


def menu() -> int:
    """Run the local interactive menu until the user exits.

    Returns:
        Zero when the user exits normally.
    """
    print(f"CensusETL M3 {__version__} | Python {platform.python_version()}")
    print(
        "Use 9 for complete ETL, 10 for real bundled data, or 11 for synthetic checks."
    )
    config_path = Path("config.toml")
    while True:
        print(
            "\n1. Run the offline demo\n2. Create a configuration\n3. Validate a configuration"
            "\n4. Discover Census releases\n5. Plan a live acquisition\n6. Fetch live sources"
            "\n7. Verify an archive\n8. Check the installation"
            "\n9. Acquire and publish a complete ETL snapshot"
            "\n10. Process the bundled official sample\n11. Run the synthetic ETL checks"
            "\n12. Verify analytical outputs\n13. Query current observations"
            "\n14. Run offline acceptance\n15. Audit sources against current outputs"
            "\n16. Inspect output status\n17. Create a verified backup"
            "\n18. Restore a backup to a new directory\n19. Run live client acceptance\n0. Exit"
        )
        choice = input("Choice: ").strip()
        try:
            if choice == "0":
                return 0
            if choice == "1":
                _json(run_demo(Path(_prompt("Demo output", "output/demo"))))
            elif choice == "2":
                config_path = initialize(
                    Path(_prompt("New configuration file", "config.local.toml"))
                )
                print(f"Created {config_path}")
            elif choice in {"3", "5", "6", "9"}:
                config_path = Path(_prompt("Configuration file", str(config_path)))
                settings = load_config(config_path)
                if choice == "3":
                    print(f"Configuration valid. Output: {settings.output_dir}")
                    continue
                key = None
                if (
                    choice in {"6", "9"}
                    and settings.datasets
                    and not os.environ.get(settings.key_env)
                ):
                    print(
                        "For live data, use your activated Census API key. It is not saved."
                    )
                    key = (
                        getpass.getpass(
                            "API key (hidden; Enter permits cached data only): "
                        ).strip()
                        or None
                    )
                refresh = False
                if choice in {"6", "9"}:
                    refresh = (
                        _prompt(
                            "Re-fetch cached sources to check for changes? yes/no", "no"
                        ).lower()
                        == "yes"
                    )
                if choice == "9":
                    from census_etl.etl import run_etl

                    _json(
                        run_etl(settings, make_client(settings, key), refresh=refresh)
                    )
                    continue
                manifest = Pipeline(
                    settings, make_client(settings, key), refresh=refresh
                ).run(plan_only=choice == "5")
                _run_summary(manifest, settings.output_dir)
            elif choice == "4":
                result = discover(
                    Path(_prompt("Output directory", "output")).resolve(),
                    _prompt("Dataset", "acs/acs5"),
                )
                _json(result["releases"])
            elif choice == "7":
                _json(verify_archive(Path(_prompt("Output directory", "output"))))
            elif choice == "8":
                _json(doctor())
            elif choice in {"10", "11"}:
                from census_etl.m2_demo import run_demo_etl, run_sample

                action = run_sample if choice == "10" else run_demo_etl
                default = (
                    "output/official-sample"
                    if choice == "10"
                    else "output/synthetic-etl"
                )
                _json(action(Path(_prompt("Output directory", default))))
            elif choice in {"12", "13"}:
                from census_etl.warehouse import Warehouse

                warehouse = Warehouse(Path(_prompt("Output directory", "output")))
                if choice == "12":
                    _json(warehouse.verify())
                else:
                    _query_json(
                        warehouse.query(
                            _prompt(
                                "Read-only SQL", "SELECT count(*) FROM observations"
                            )
                        )
                    )
            elif choice in {"14", "19"}:
                from census_etl.acceptance import run_acceptance

                destination = Path(_prompt("Acceptance directory", "output/acceptance"))
                selected_config = None
                key = None
                if choice == "19":
                    selected_config = Path(
                        _prompt("Client configuration", "config.local.toml")
                    )
                    settings = load_config(selected_config)
                    if settings.datasets and not os.environ.get(settings.key_env):
                        key = (
                            getpass.getpass(
                                "Census API key (hidden; never saved): "
                            ).strip()
                            or None
                        )
                _json(
                    run_acceptance(
                        destination,
                        config_path=selected_config,
                        live=choice == "19",
                        api_key=key,
                    )
                )
            elif choice == "15":
                from census_etl.audit import audit_output

                _json(audit_output(Path(_prompt("Output directory", "output"))))
            elif choice == "16":
                from census_etl.jobs import output_status

                _json(output_status(Path(_prompt("Output directory", "output"))))
            elif choice == "17":
                from census_etl.backup import backup_output

                _json(
                    backup_output(
                        Path(_prompt("Output directory", "output")),
                        Path(_prompt("New backup ZIP", "backups/census-backup.zip")),
                    )
                )
            elif choice == "18":
                from census_etl.backup import restore_backup

                _json(
                    restore_backup(
                        Path(_prompt("Backup ZIP", "backups/census-backup.zip")),
                        Path(_prompt("New restore directory", "restored-output")),
                    )
                )
            else:
                print("Choose a listed number.")
        except CensusETLError as exc:
            print(f"Error: {exc}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    """Execute a command and expose stable success and failure exit codes.

    Args:
        argv: Optional command arguments; defaults to the process arguments.

    Returns:
        Zero for success, 2 for an expected failure or partial acquisition,
        1 for an unexpected local failure, or 130 for interruption.
    """
    args = _parser().parse_args(argv)
    try:
        if args.command == "doctor":
            _json(doctor())
        elif args.command == "init":
            print(f"Created {initialize(args.config, args.defaults)}")
        elif args.command == "validate":
            settings = load_config(args.config)
            _json({"status": "valid", "configuration": settings.public_dict()})
        elif args.command == "discover":
            result = discover(args.output.expanduser().resolve(), args.dataset)
            _json(result["releases"])
        elif args.command in {"plan", "fetch", "run", "job"}:
            settings = load_config(args.config)
            key = None
            if args.command in {"fetch", "run"} and args.prompt_key:
                key = (
                    getpass.getpass("Census API key (hidden; never saved): ").strip()
                    or None
                )
            if args.command == "run":
                from census_etl.etl import run_etl

                result = run_etl(
                    settings, make_client(settings, key), refresh=args.refresh
                )
                _json(result)
                return 0 if result["status"] == "complete" else 2
            if args.command == "job":
                from census_etl.jobs import run_job

                result = run_job(settings, refresh=args.refresh)
                _json(result)
                return 0 if result["status"] == "passed" else 2
            manifest = Pipeline(
                settings, make_client(settings, key), refresh=args.refresh
            ).run(plan_only=args.command == "plan")
            return _run_summary(manifest, settings.output_dir)
        elif args.command == "demo":
            _json(run_demo(args.output.expanduser().resolve()))
        elif args.command == "verify":
            _json(verify_archive(args.output.expanduser().resolve()))
        elif args.command == "transform":
            from census_etl.etl import transform

            _json(transform(args.output, args.run_id))
        elif args.command in {"query", "verify-analytics"}:
            from census_etl.warehouse import Warehouse

            warehouse = Warehouse(args.output)
            if args.command == "query":
                _query_json(warehouse.query(args.sql, limit=args.limit))
            else:
                _json(warehouse.verify())
        elif args.command in {"demo-etl", "sample"}:
            from census_etl.m2_demo import run_demo_etl, run_sample

            action = run_demo_etl if args.command == "demo-etl" else run_sample
            _json(action(args.output))
        elif args.command == "audit":
            from census_etl.audit import audit_output

            _json(audit_output(args.output))
        elif args.command == "status":
            from census_etl.jobs import output_status

            _json(output_status(args.output))
        elif args.command == "accept":
            from census_etl.acceptance import run_acceptance

            if args.live and args.config is None:
                raise ConfigurationError(
                    "Live acceptance requires --config with the intended client selection."
                )
            if args.prompt_key and not args.live:
                raise ConfigurationError(
                    "Use --prompt-key only with --live and --config."
                )
            key = None
            if args.prompt_key:
                key = (
                    getpass.getpass("Census API key (hidden; never saved): ").strip()
                    or None
                )
            result = run_acceptance(
                args.output, config_path=args.config, live=args.live, api_key=key
            )
            _json(result)
            return 0 if result["status"] == "passed" else 2
        elif args.command == "backup":
            from census_etl.backup import backup_output

            _json(
                backup_output(args.output, args.destination, max_bytes=args.max_bytes)
            )
        elif args.command == "inspect-backup":
            from census_etl.backup import inspect_backup

            _json(inspect_backup(args.backup, max_bytes=args.max_bytes))
        elif args.command == "restore":
            from census_etl.backup import restore_backup

            _json(
                restore_backup(args.backup, args.destination, max_bytes=args.max_bytes)
            )
        elif args.command == "menu":
            return menu()
        return 0
    except CensusETLError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except ImportError as exc:
        module = (exc.name or "").split(".")[0]
        if module not in {
            "duckdb",
            "_duckdb",
            "polars",
            "polars_runtime_32",
            "polars_runtime_compat",
            "_polars_runtime_32",
            "_polars_runtime_compat",
        }:
            raise
        print(
            "Error: An M3 runtime dependency could not be imported. Run "
            "SETUP-WINDOWS.bat or sh setup.sh, then run the command using "
            "the project's .venv Python.",
            file=sys.stderr,
        )
        return 2
    except (KeyboardInterrupt, EOFError):
        print(
            "Stopped. Completed raw objects remain available for a later run.",
            file=sys.stderr,
        )
        return 130
    except OSError:
        print(
            "Error: A local file could not be read or written. Check paths and permissions.",
            file=sys.stderr,
        )
        return 1
