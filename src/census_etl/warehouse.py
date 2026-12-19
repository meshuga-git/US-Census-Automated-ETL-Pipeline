"""Publish consistent DuckDB, Parquet, and CSV observation snapshots.

Every generation is immutable after publication. A small atomic pointer selects
the current generation only after its database, exports, and checks agree.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import uuid
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path
from typing import Any

import duckdb
import polars as pl

from census_etl import __version__
from census_etl.errors import ArchiveError, ValidationError
from census_etl.files import utc_now, write_json
from census_etl.schema import (
    COLUMNS,
    SCHEMA_VERSION,
    SQL_TYPES,
    polars_schema,
    record_hash,
    schema_document,
)

_GENERATION = re.compile(r"^[0-9a-f]{32}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_FILENAMES = {
    "database": "census.duckdb",
    "parquet": "observations.parquet",
    "csv": "observations.csv",
    "quality": "quality.json",
    "schema": "schema.json",
    "source_manifest": "source-manifest.json",
}
_QUERY_CONFIG = {
    "enable_external_access": False,
    "autoinstall_known_extensions": False,
    "autoload_known_extensions": False,
    "threads": 2,
    "memory_limit": "512MB",
}


def _literal(value: str) -> str:
    """Return a SQL string literal for an internally controlled value."""
    return "'" + value.replace("'", "''") + "'"


def _columns(alias: str | None = None) -> str:
    """Return the fixed observation-column projection in canonical order."""
    prefix = f"{alias}." if alias else ""
    return ", ".join(f'{prefix}"{name}"' for name in COLUMNS)


def _definitions() -> str:
    """Return the shared schema's SQL column declarations."""
    return ", ".join(f'"{name}" {SQL_TYPES[name]}' for name in COLUMNS)


def _csv_relation(path: Path | None = None) -> str:
    """Return a parameterized CSV reader with explicit lossless field types."""
    types = ", ".join(
        f"{_literal(name)}: {_literal(kind)}" for name, kind in SQL_TYPES.items()
    )
    source = "?" if path is None else _literal(str(path))
    return (
        f"read_csv({source}, header=true, auto_detect=false, delim=',', quote='\"', "
        f"escape='\"', nullstr='\\N', allow_quoted_nulls=false, columns={{{types}}})"
    )


def _file_hash(path: Path) -> str:
    """Return a file's SHA-256 without loading the entire file into memory."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _row_digest(rows: list[dict[str, Any]]) -> str:
    """Hash an ordered identity/content list independently of provenance."""
    value = [(row["observation_id"], row["record_hash"]) for row in rows]
    return hashlib.sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


def _trusted_reader(database: Path) -> duckdb.DuckDBPyConnection:
    """Attach an immutable database read-only for internal artifact checks.

    A private in-memory catalog avoids incompatible-configuration errors when
    a restricted user-query connection already reads the same database file.
    Only internally constructed SQL and generated paths use this connection.
    """
    connection = duckdb.connect(
        ":memory:",
        config={
            "threads": 2,
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
        },
    )
    try:
        connection.execute(f"ATTACH {_literal(str(database))} AS published (READ_ONLY)")
        connection.execute("USE published")
        return connection
    except BaseException:
        connection.close()
        raise


class Warehouse:
    """Manage published analytical generations in one acquisition output.

    The caller must hold the output writer lock while publishing. Read-only
    queries do not alter the current pointer or a published database.

    Attributes:
        output_dir: Acquisition output containing ``analytics``.
        analytics_dir: Analytical generations and the current pointer.
    """

    def __init__(self, output_dir: str | Path) -> None:
        """Select the local analytical output without creating files.

        Args:
            output_dir: Acquisition output directory.
        """
        self.output_dir = Path(output_dir).expanduser().resolve()
        self.analytics_dir = self.output_dir / "analytics"

    def current(self) -> dict[str, Any] | None:
        """Read the current immutable generation's receipt.

        Returns:
            A receipt with absolute user-facing file paths, or None before
            the first publication. Hash and data checks are provided by verify.

        Raises:
            ArchiveError: The pointer or generation manifest is malformed.
        """
        pointer_path = self.analytics_dir / "current.json"
        if not pointer_path.exists():
            return None
        try:
            pointer = json.loads(pointer_path.read_bytes())
            generation_id = pointer["generation_id"]
            if (
                pointer.get("schema_version") != SCHEMA_VERSION
                or not isinstance(generation_id, str)
                or not _GENERATION.fullmatch(generation_id)
            ):
                raise ValueError
            expected = f"analytics/generations/{generation_id}/manifest.json"
            if pointer["manifest_path"] != expected:
                raise ValueError
            manifest_path = self.output_dir / expected
            manifest_path.resolve().relative_to(self.output_dir)
            if _file_hash(manifest_path) != pointer["manifest_sha256"]:
                raise ArchiveError(
                    "The current analytical manifest failed its checksum check."
                )
            receipt = json.loads(manifest_path.read_bytes())
            if (
                receipt["generation_id"] != generation_id
                or receipt["schema_version"] != SCHEMA_VERSION
                or receipt["evidence_type"] not in {"live", "synthetic"}
                or not _SHA256.fullmatch(receipt["fingerprint"])
            ):
                raise ValueError
            if set(receipt["files"]) != set(_FILENAMES):
                raise ValueError
            for name, filename in _FILENAMES.items():
                relative = f"analytics/generations/{generation_id}/{filename}"
                if receipt["files"][name] != relative:
                    raise ValueError
                (self.output_dir / relative).resolve().relative_to(self.output_dir)
            result = dict(receipt)
            result["files"] = {
                name: str(self.output_dir / path)
                for name, path in receipt["files"].items()
            }
            result["generation_dir"] = str(manifest_path.parent)
            result["manifest_path"] = str(manifest_path)
            return result
        except ArchiveError:
            raise
        except (OSError, ValueError, KeyError, TypeError):
            raise ArchiveError(
                "The current analytical pointer or generation is unreadable or invalid."
            ) from None

    def publish(
        self,
        rows: list[dict[str, Any]],
        quality: dict[str, Any],
        source_manifest: dict[str, Any],
        fingerprint: str,
    ) -> dict[str, Any]:
        """Publish one complete selected snapshot with transactional history.

        Args:
            rows: Fully normalized rows with all shared-schema columns.
            quality: Normalization quality counts and diagnostics.
            source_manifest: Complete acquisition manifest for this selection.
            fingerprint: SHA-256 of the transformation inputs and options.

        Returns:
            Publication receipt and exact database/export paths. Reusing the
            current fingerprint returns status ``unchanged`` without a new
            generation or duplicate history.

        Raises:
            ValidationError: Inputs are incomplete, inconsistent, or duplicated.
            ArchiveError: Persistence or verification fails. Previously
                published files remain selected by the prior pointer.
        """
        if not isinstance(fingerprint, str) or not _SHA256.fullmatch(fingerprint):
            raise ValidationError(
                "The analytical input fingerprint must be a SHA-256 hash."
            )
        if (
            not isinstance(source_manifest, dict)
            or source_manifest.get("status") != "complete"
        ):
            raise ValidationError(
                "Only a complete acquisition can publish an analytical snapshot."
            )
        if not isinstance(quality, dict):
            raise ValidationError("Analytical quality diagnostics must be a mapping.")
        evidence_type = source_manifest.get("evidence_type")
        if not isinstance(evidence_type, str) or evidence_type not in {
            "live",
            "synthetic",
        }:
            raise ValidationError(
                "The source manifest must identify live or synthetic evidence."
            )
        rows = self._validate_rows(rows, evidence_type)
        digest = _row_digest(rows)
        previous = self.current()
        if previous is not None:
            if previous["evidence_type"] != evidence_type:
                raise ValidationError(
                    "Live and synthetic analytical snapshots require separate output directories."
                )
            self.verify()
            if previous["fingerprint"] == fingerprint:
                if previous["row_digest"] != digest:
                    raise ValidationError(
                        "An existing input fingerprint was reused for different observation content."
                    )
                return {
                    **previous,
                    "status": "unchanged",
                    "changes": {
                        "inserted": 0,
                        "updated": 0,
                        "deleted": 0,
                        "unchanged": len(rows),
                    },
                }
        generation_id = uuid.uuid4().hex
        staging = self.analytics_dir / ".staging" / generation_id
        destination = self.analytics_dir / "generations" / generation_id
        try:
            staging.mkdir(parents=True, exist_ok=False)
            parquet = staging / _FILENAMES["parquet"]
            frame = pl.DataFrame(rows, schema=polars_schema(), strict=True)
            frame.write_parquet(parquet, compression="zstd")
            database = staging / _FILENAMES["database"]
            if previous is not None:
                shutil.copyfile(previous["files"]["database"], database)
            changes = self._load_database(
                database, parquet, generation_id, source_manifest, fingerprint, previous
            )
            self._write_csv(database, staging / _FILENAMES["csv"])
            schema = schema_document()
            schema["csv"] = {
                "encoding": "UTF-8",
                "header": True,
                "delimiter": ",",
                "null_string": "\\N",
                "allow_quoted_nulls": False,
                "quote_all_non_null_values": True,
            }
            write_json(staging / _FILENAMES["schema"], schema)
            write_json(
                staging / _FILENAMES["quality"], {**quality, "publication": changes}
            )
            write_json(staging / _FILENAMES["source_manifest"], source_manifest)
            self._verify_formats(staging, len(rows), digest)
            files = {
                name: f"analytics/generations/{generation_id}/{filename}"
                for name, filename in _FILENAMES.items()
            }
            hashes = {
                name: {
                    "sha256": _file_hash(staging / filename),
                    "byte_count": (staging / filename).stat().st_size,
                }
                for name, filename in _FILENAMES.items()
            }
            receipt = {
                "schema_version": SCHEMA_VERSION,
                "application_version": __version__,
                "status": "published",
                "generation_id": generation_id,
                "previous_generation_id": previous["generation_id"]
                if previous
                else None,
                "created_at": utc_now(),
                "fingerprint": fingerprint,
                "source_run_id": source_manifest.get("run_id"),
                "evidence_type": evidence_type,
                "row_count": len(rows),
                "row_digest": digest,
                "changes": changes,
                "files": files,
                "hashes": hashes,
            }
            write_json(staging / "manifest.json", receipt)
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staging, destination)
            write_json(
                self.analytics_dir / "current.json",
                {
                    "schema_version": SCHEMA_VERSION,
                    "generation_id": generation_id,
                    "manifest_path": f"analytics/generations/{generation_id}/manifest.json",
                    "manifest_sha256": _file_hash(destination / "manifest.json"),
                },
            )
            result = self.current()
            if result is None:
                raise ArchiveError(
                    "The analytical publication pointer was not created."
                )
            return result
        except (ValidationError, ArchiveError):
            raise
        except (
            duckdb.Error,
            pl.exceptions.PolarsError,
            OSError,
            ValueError,
            TypeError,
        ):
            raise ArchiveError(
                "Analytical publication failed; the previous generation remains usable. Check input types, disk space, and permissions."
            ) from None
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)

    @staticmethod
    def _validate_rows(
        rows: list[dict[str, Any]], evidence_type: str
    ) -> list[dict[str, Any]]:
        """Validate row identities, types, and semantic content hashes."""
        if not isinstance(rows, list):
            raise ValidationError("Normalized observations must be a list of records.")
        identities = set()
        for row in rows:
            if not isinstance(row, dict) or set(row) != set(COLUMNS):
                raise ValidationError(
                    "A normalized observation does not match the analytical schema."
                )
            identity = row["observation_id"]
            if not isinstance(identity, str) or not _SHA256.fullmatch(identity):
                raise ValidationError(
                    "A normalized observation has an invalid identity."
                )
            if identity in identities:
                raise ValidationError(
                    "Duplicate observation identities must be resolved before publication."
                )
            identities.add(identity)
            if row["evidence_type"] != evidence_type:
                raise ValidationError(
                    "An observation's evidence type differs from its source manifest."
                )
            for name, data_type in SQL_TYPES.items():
                value = row[name]
                if value is None:
                    continue
                valid = True
                if data_type == "VARCHAR":
                    valid = isinstance(value, str)
                elif data_type == "BOOLEAN":
                    valid = type(value) is bool
                elif data_type in {"INTEGER", "BIGINT"}:
                    bits = 32 if data_type == "INTEGER" else 64
                    valid = type(value) is int and -(2 ** (bits - 1)) <= value < 2 ** (
                        bits - 1
                    )
                elif data_type.startswith("DECIMAL"):
                    valid = isinstance(value, Decimal) and value.is_finite()
                    if valid:
                        try:
                            with localcontext() as context:
                                context.prec = 50
                                valid = (
                                    abs(value) < Decimal("1e29")
                                    and value.quantize(Decimal("1e-9")) == value
                                )
                        except InvalidOperation:
                            valid = False
                if not valid:
                    raise ValidationError(
                        f"Observation column {name} does not match its exact {data_type} type."
                    )
            try:
                if row["record_hash"] != record_hash(row):
                    raise ValidationError(
                        "A normalized observation failed its semantic hash check."
                    )
            except (TypeError, ValueError):
                raise ValidationError(
                    "A normalized observation contains an invalid scalar value."
                ) from None
        return sorted(rows, key=lambda row: row["observation_id"])

    @staticmethod
    def _load_database(
        database: Path,
        parquet: Path,
        generation_id: str,
        source_manifest: dict[str, Any],
        fingerprint: str,
        previous: dict[str, Any] | None,
    ) -> dict[str, int]:
        """Apply a complete snapshot and its history in a database transaction."""
        connection = duckdb.connect(str(database), config={"threads": 2})
        now = utc_now()
        try:
            connection.execute("BEGIN TRANSACTION")
            connection.execute(
                f"CREATE TABLE IF NOT EXISTS observations ({_definitions()}, PRIMARY KEY (observation_id))"
            )
            connection.execute(
                f"CREATE TABLE IF NOT EXISTS observation_history ({_definitions()}, revision BIGINT NOT NULL, change_type VARCHAR NOT NULL, generation_id VARCHAR NOT NULL, changed_at VARCHAR NOT NULL, PRIMARY KEY(observation_id, revision))"
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS etl_runs (generation_id VARCHAR PRIMARY KEY, fingerprint VARCHAR NOT NULL, source_run_id VARCHAR, evidence_type VARCHAR NOT NULL, published_at VARCHAR NOT NULL, row_count BIGINT NOT NULL, inserted_count BIGINT NOT NULL, updated_count BIGINT NOT NULL, deleted_count BIGINT NOT NULL, unchanged_count BIGINT NOT NULL, previous_generation_id VARCHAR)"
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS warehouse_metadata (key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)"
            )
            current_schema = connection.execute(
                "SELECT value FROM warehouse_metadata WHERE key='schema_version'"
            ).fetchone()
            if current_schema is not None and current_schema[0] != str(SCHEMA_VERSION):
                raise ArchiveError(
                    "The existing analytical database requires a schema migration."
                )
            connection.execute(
                "CREATE TEMP TABLE incoming AS SELECT * FROM read_parquet(?)",
                [str(parquet)],
            )
            projections = _columns("i")
            changes = {
                "inserted": connection.execute(
                    "SELECT count(*) FROM incoming i LEFT JOIN observations o USING(observation_id) WHERE o.observation_id IS NULL"
                ).fetchone()[0],
                "updated": connection.execute(
                    "SELECT count(*) FROM incoming i JOIN observations o USING(observation_id) WHERE i.record_hash <> o.record_hash"
                ).fetchone()[0],
                "deleted": connection.execute(
                    "SELECT count(*) FROM observations o LEFT JOIN incoming i USING(observation_id) WHERE i.observation_id IS NULL"
                ).fetchone()[0],
                "unchanged": connection.execute(
                    "SELECT count(*) FROM incoming i JOIN observations o USING(observation_id) WHERE i.record_hash = o.record_hash"
                ).fetchone()[0],
            }
            connection.execute(
                "CREATE TEMP TABLE revisions AS SELECT observation_id, max(revision) AS latest FROM observation_history GROUP BY observation_id"
            )
            connection.execute(
                f"INSERT INTO observation_history SELECT {projections}, coalesce(r.latest,0)+1, CASE WHEN o.observation_id IS NULL THEN 'inserted' ELSE 'updated' END, ?, ? FROM incoming i LEFT JOIN observations o USING(observation_id) LEFT JOIN revisions r USING(observation_id) WHERE o.observation_id IS NULL OR i.record_hash <> o.record_hash",
                [generation_id, now],
            )
            connection.execute(
                f"INSERT INTO observation_history SELECT {_columns('o')}, coalesce(r.latest,0)+1, 'deleted', ?, ? FROM observations o LEFT JOIN incoming i USING(observation_id) LEFT JOIN revisions r ON r.observation_id=o.observation_id WHERE i.observation_id IS NULL",
                [generation_id, now],
            )
            connection.execute("DELETE FROM observations")
            connection.execute(
                f"INSERT INTO observations SELECT {_columns()} FROM incoming"
            )
            count = changes["inserted"] + changes["updated"] + changes["unchanged"]
            connection.execute(
                "INSERT INTO etl_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    generation_id,
                    fingerprint,
                    source_manifest.get("run_id"),
                    source_manifest["evidence_type"],
                    now,
                    count,
                    changes["inserted"],
                    changes["updated"],
                    changes["deleted"],
                    changes["unchanged"],
                    previous["generation_id"] if previous else None,
                ],
            )
            for key, value in {
                "schema_version": str(SCHEMA_VERSION),
                "application_version": __version__,
                "current_generation_id": generation_id,
                "current_fingerprint": fingerprint,
                "evidence_type": source_manifest["evidence_type"],
            }.items():
                connection.execute(
                    "INSERT OR REPLACE INTO warehouse_metadata VALUES (?, ?)",
                    [key, value],
                )
            connection.execute("COMMIT")
            connection.execute("CHECKPOINT")
            return changes
        except BaseException:
            try:
                connection.execute("ROLLBACK")
            except duckdb.Error:
                pass
            raise
        finally:
            connection.close()

    @staticmethod
    def _write_csv(database: Path, destination: Path) -> None:
        """Export all nonnull values quoted and reserve bare backslash-N for null."""
        connection = duckdb.connect(str(database), read_only=True)
        try:
            connection.execute(
                f"COPY (SELECT {_columns()} FROM observations ORDER BY observation_id) TO ? (FORMAT CSV, HEADER TRUE, NULL '\\N', FORCE_QUOTE *)",
                [str(destination)],
            )
        finally:
            connection.close()

    @staticmethod
    def _verify_formats(
        directory: Path, expected_count: int, expected_digest: str
    ) -> None:
        """Check types, counts, all values, identities, and hashes across formats."""
        connection = _trusted_reader(directory / _FILENAMES["database"])
        try:
            actual_schema = connection.execute(
                "SELECT column_name, data_type FROM information_schema.columns WHERE table_name='observations' ORDER BY ordinal_position"
            ).fetchall()
            if actual_schema != list(SQL_TYPES.items()):
                raise ArchiveError(
                    "The analytical database has an unexpected observation schema."
                )
            connection.execute(
                f"CREATE TEMP VIEW parquet_rows AS SELECT * FROM read_parquet({_literal(str(directory / _FILENAMES['parquet']))})"
            )
            connection.execute(
                f"CREATE TEMP VIEW csv_rows AS SELECT * FROM {_csv_relation(directory / _FILENAMES['csv'])}"
            )
            for relation in ["observations", "parquet_rows", "csv_rows"]:
                relation_schema = [
                    (entry[0], entry[1])
                    for entry in connection.execute(f"DESCRIBE {relation}").fetchall()
                ]
                if relation_schema != list(SQL_TYPES.items()):
                    raise ArchiveError(
                        "An analytical export has an unexpected observation schema."
                    )
                count, unique = connection.execute(
                    f"SELECT count(*), count(DISTINCT observation_id) FROM {relation}"
                ).fetchone()
                if count != expected_count or unique != count:
                    raise ArchiveError(
                        "The analytical formats have inconsistent counts or duplicate identities."
                    )
                if relation != "observations":
                    comparison = connection.execute(
                        f"SELECT count(*) FROM ((SELECT {_columns()} FROM observations EXCEPT ALL SELECT {_columns()} FROM {relation}) UNION ALL (SELECT {_columns()} FROM {relation} EXCEPT ALL SELECT {_columns()} FROM observations))"
                    ).fetchone()[0]
                    if comparison:
                        raise ArchiveError(
                            "CSV, Parquet, and DuckDB contain different observation values."
                        )
            cursor = connection.execute(
                f"SELECT {_columns()} FROM observations ORDER BY observation_id"
            )
            identity_hashes = []
            while batch := cursor.fetchmany(1000):
                for values in batch:
                    row = dict(zip(COLUMNS, values))
                    if record_hash(row) != row["record_hash"]:
                        raise ArchiveError(
                            "An analytical observation failed its semantic hash check."
                        )
                    identity_hashes.append((row["observation_id"], row["record_hash"]))
            digest = hashlib.sha256(
                json.dumps(identity_hashes, separators=(",", ":")).encode()
            ).hexdigest()
            if digest != expected_digest:
                raise ArchiveError(
                    "The analytical snapshot differs from its expected row digest."
                )
        finally:
            connection.close()

    def verify(self) -> dict[str, Any]:
        """Verify the published database, exports, and provenance file hashes.

        Returns:
            Verification status, generation identifier, row count, and file count.

        Raises:
            ArchiveError: No generation exists or a published artifact is invalid.
        """
        current = self.current()
        if current is None:
            raise ArchiveError(
                "No analytical snapshot has been published in this output directory."
            )
        try:
            for name, raw_path in current["files"].items():
                path = Path(raw_path)
                expected = current["hashes"][name]
                if (
                    path.stat().st_size != expected["byte_count"]
                    or _file_hash(path) != expected["sha256"]
                ):
                    raise ArchiveError(
                        f"The published {name} artifact failed its integrity check."
                    )
            schema = json.loads(Path(current["files"]["schema"]).read_bytes())
            if schema.get("columns") != schema_document()["columns"]:
                raise ArchiveError(
                    "The published schema dictionary does not match the application."
                )
            self._verify_formats(
                Path(current["generation_dir"]),
                current["row_count"],
                current["row_digest"],
            )
            connection = _trusted_reader(Path(current["files"]["database"]))
            try:
                metadata = dict(
                    connection.execute(
                        "SELECT key, value FROM warehouse_metadata"
                    ).fetchall()
                )
                if (
                    metadata.get("current_generation_id") != current["generation_id"]
                    or metadata.get("current_fingerprint") != current["fingerprint"]
                ):
                    raise ArchiveError(
                        "The database metadata does not match its publication manifest."
                    )
            finally:
                connection.close()
        except ArchiveError:
            raise
        except (OSError, ValueError, KeyError, TypeError, duckdb.Error):
            raise ArchiveError(
                "Analytical verification found an unreadable or malformed artifact."
            ) from None
        return {
            "status": "verified",
            "generation_id": current["generation_id"],
            "row_count": current["row_count"],
            "verified_files": len(_FILENAMES),
            "formats_equal": True,
        }

    def query(self, sql: str, limit: int = 1000) -> dict[str, Any]:
        """Run one read-only local SELECT query with a bounded returned row count.

        Args:
            sql: One SELECT or WITH query over the local analytical database.
            limit: Maximum returned rows, from 1 through 100,000.

        Returns:
            Column names, row arrays, row count, and a truncation flag. Decimal
            values remain Decimal instances for exact caller-controlled output.

        Raises:
            ValidationError: The query is invalid, writable, external, or fails.
            ArchiveError: No valid published database is available.
        """
        if not isinstance(sql, str) or not sql.strip():
            raise ValidationError("Supply one nonempty SELECT query.")
        if type(limit) is not int or not 1 <= limit <= 100000:
            raise ValidationError("Query limit must be an integer from 1 to 100000.")
        current = self.current()
        if current is None:
            raise ArchiveError(
                "No analytical snapshot has been published in this output directory."
            )
        database = Path(current["files"]["database"])
        try:
            if _file_hash(database) != current["hashes"]["database"]["sha256"]:
                raise ArchiveError("The published database failed its integrity check.")
            connection = duckdb.connect(
                str(database), read_only=True, config=_QUERY_CONFIG
            )
            try:
                statements = connection.extract_statements(sql)
                if (
                    len(statements) != 1
                    or statements[0].type != duckdb.StatementType.SELECT
                ):
                    raise ValidationError(
                        "Queries must contain exactly one SELECT or WITH statement."
                    )
                # The engine's external-access restriction is the main boundary.
                # Reject dynamic SQL and explicit external readers as well.
                tokens = re.sub(
                    r"'(?:''|[^'])*'|--[^\n]*|/\*.*?\*/", " ", sql, flags=re.S
                )
                if re.search(
                    r'\b(?:read_[a-z0-9_]+|glob|query|query_table|sqlite_scan|postgres_scan|getenv)"?\s*\(',
                    tokens,
                    re.I,
                ):
                    raise ValidationError(
                        "Query only the published local tables; external readers and dynamic SQL are disabled."
                    )
                cursor = connection.execute(sql)
                columns = [item[0] for item in cursor.description]
                values = cursor.fetchmany(limit + 1)
                truncated = len(values) > limit
                values = values[:limit]
                return {
                    "columns": columns,
                    "rows": [list(row) for row in values],
                    "row_count": len(values),
                    "truncated": truncated,
                }
            finally:
                connection.close()
        except (ArchiveError, ValidationError):
            raise
        except (OSError, duckdb.Error):
            raise ValidationError(
                "The read-only query could not be executed. Check the SQL, table names, and local-only query restrictions."
            ) from None
