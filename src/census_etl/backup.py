"""Create and restore verified, portable snapshots of CensusETL outputs.

Backups contain regular files and an explicit SHA-256 manifest. Restoration
uses a private staging directory, validates the raw archive and current
analytical generation, and publishes into a new destination only.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import unicodedata
import uuid
import zipfile
import zlib
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Any, Iterator

from census_etl import __version__
from census_etl.errors import ArchiveError, CensusETLError, ValidationError
from census_etl.files import output_lock, utc_now
from census_etl.pipeline import verify_archive

BACKUP_SCHEMA_VERSION = 1
DEFAULT_MAX_BYTES = 4 * 1024**3
MAX_FILES = 100000
_MAX_MANIFEST_BYTES = 32 * 1024**2
_CHUNK = 1024 * 1024
_MANIFEST = "BACKUP-MANIFEST.json"
_MARKER = ".census-etl-archive.json"
_LOCK = ".census-etl.lock"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_IDENTIFIER = re.compile(r"^[0-9a-f]{32}$")
_RESERVED = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", re.I)


def _limit(value: int) -> int:
    """Require a positive caller-selected uncompressed-byte bound."""
    if type(value) is not int or value < 1:
        raise ValidationError("max_bytes must be a positive integer.")
    return value


def _linked(info: os.stat_result) -> bool:
    """Identify symbolic links and Windows filesystem reparse points."""
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    )


def _path(value: str | Path) -> Path:
    """Resolve a path without permitting a symlink in any existing component."""
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = Path.cwd() / path
    current = Path(path.anchor)
    try:
        for part in path.parts[1:]:
            current = current.parent if part == ".." else current / part
            try:
                info = current.lstat()
            except FileNotFoundError:
                continue
            if _linked(info):
                raise ValidationError(
                    "Backup paths and their parents must not be symbolic links or reparse points."
                )
    except OSError:
        raise ArchiveError(
            "Cannot inspect the backup path or its parent directories."
        ) from None
    return current


def _portable_name(name: Any) -> str:
    """Validate one relative file path for safe cross-platform restoration."""
    if (
        not isinstance(name, str)
        or not name
        or "\\" in name
        or name.startswith("/")
        or PurePosixPath(name).is_absolute()
    ):
        raise ValidationError("A backup contains an unsafe relative file path.")
    parts = name.split("/")
    for part in parts:
        try:
            byte_length = len(part.encode("utf-8"))
        except UnicodeError:
            raise ValidationError(
                "Backup file names must be valid Unicode text."
            ) from None
        if (
            not part
            or part in {".", ".."}
            or part[-1:] in {".", " "}
            or any(ord(character) < 32 or character in '<>:"|?*' for character in part)
            or _RESERVED.match(part)
            or byte_length > 255
        ):
            raise ValidationError(
                "A backup contains a nonportable or unsafe file name."
            )
    if name == _LOCK:
        raise ValidationError("An active writer lock must not be included in a backup.")
    return name


def _check_names(names: list[str]) -> None:
    """Reject duplicate, file/directory, case, and Unicode-normalization clashes."""
    prefixes: dict[str, str] = {}
    files = set()
    for name in names:
        _portable_name(name)
        normalized = unicodedata.normalize("NFC", name).casefold()
        if normalized in files:
            raise ValidationError(
                "A backup contains duplicate or case-colliding file paths."
            )
        files.add(normalized)
        pieces = name.split("/")
        for count in range(1, len(pieces) + 1):
            prefix = "/".join(pieces[:count])
            key = unicodedata.normalize("NFC", prefix).casefold()
            if key in prefixes and prefixes[key] != prefix:
                raise ValidationError(
                    "Backup paths collide under case or Unicode normalization."
                )
            prefixes[key] = prefix
    for name in names:
        pieces = unicodedata.normalize("NFC", name).casefold().split("/")
        if any("/".join(pieces[:count]) in files for count in range(1, len(pieces))):
            raise ValidationError("A backup file path is also used as a directory.")


def _inventory(root: Path, max_bytes: int) -> list[tuple[str, Path]]:
    """Collect regular source files without following links or special files."""
    entries = []
    total = 0
    try:
        for directory, directories, filenames in os.walk(root, followlinks=False):
            for name in directories:
                path = Path(directory) / name
                info = path.lstat()
                if _linked(info) or not stat.S_ISDIR(info.st_mode):
                    raise ValidationError(
                        "Backup source directories must not contain symbolic links or special entries."
                    )
            for name in filenames:
                path = Path(directory) / name
                relative = path.relative_to(root).as_posix()
                if relative == _LOCK:
                    continue
                info = path.lstat()
                if _linked(info) or not stat.S_ISREG(info.st_mode):
                    raise ValidationError(
                        "A backup can contain regular files only; links and special files are not supported."
                    )
                entries.append((_portable_name(relative), path))
                total += info.st_size
                if len(entries) > MAX_FILES or total > max_bytes:
                    raise ValidationError(
                        "The output exceeds the backup file-count or uncompressed-byte limit."
                    )
    except OSError:
        raise ArchiveError(
            "Cannot enumerate the output directory for backup."
        ) from None
    _check_names([name for name, _ in entries])
    return sorted(entries)


def _verify_output(root: Path) -> dict[str, Any]:
    """Require a real CensusETL archive and verify its available data layers."""
    from census_etl.warehouse import Warehouse

    try:
        marker = json.loads((root / _MARKER).read_bytes())
        if (
            not isinstance(marker, dict)
            or type(marker.get("schema_version")) is not int
            or marker["schema_version"] != 1
            or marker.get("evidence_type") not in {"live", "synthetic"}
        ):
            raise ValueError
    except (OSError, ValueError, TypeError):
        raise ArchiveError(
            "A valid CensusETL archive marker is required for backup or restore."
        ) from None
    raw = verify_archive(root)
    warehouse = Warehouse(root)
    current = warehouse.current()
    analytical = warehouse.verify() if current is not None else None
    if current is not None and current["evidence_type"] != marker["evidence_type"]:
        raise ArchiveError("The archive marker and analytical evidence type disagree.")
    return {
        "evidence_type": marker["evidence_type"],
        "current_generation_id": current["generation_id"] if current else None,
        "raw_integrity": raw,
        "analytical_integrity": analytical,
    }


def _hash_file(path: Path) -> str:
    """Hash a file using a bounded read buffer."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _new_destination(value: str | Path) -> Path:
    """Validate a new destination and create safe missing parent directories."""
    path = _path(value)
    _portable_name(path.name)
    if path.exists():
        raise ArchiveError(
            "The destination already exists; choose a new backup or restore path."
        )
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise ArchiveError(
            "Cannot create the destination's parent directory."
        ) from None
    _path(path.parent)
    return path


def _identity(path: Path) -> tuple[int, int]:
    """Identify a filesystem entry without following a symbolic link."""
    info = path.lstat()
    return info.st_dev, info.st_ino


def _remove_owned(
    path: Path, identity: tuple[int, int], *, directory: bool = False
) -> None:
    """Clean up only the same staging or reservation entry this process created."""
    try:
        if _identity(path) != identity:
            return
        if directory:
            shutil.rmtree(path)
        else:
            path.unlink()
    except FileNotFoundError:
        pass


@contextmanager
def _destination_lock(destination: Path) -> Iterator[None]:
    """Reserve a destination for one cooperating backup or restore operation."""
    name = hashlib.sha256(str(destination).encode("utf-8")).hexdigest()[:24]
    lock = destination.parent / f".census-destination-{name}.lock"
    identity = None
    try:
        try:
            with lock.open("x", encoding="utf-8") as stream:
                info = os.fstat(stream.fileno())
                identity = info.st_dev, info.st_ino
                json.dump({"pid": os.getpid(), "started_at": utc_now()}, stream)
        except FileExistsError:
            raise ArchiveError(
                "Another backup or restore operation reserved this destination."
            ) from None
        except OSError:
            raise ArchiveError(
                "Cannot reserve the backup or restore destination."
            ) from None
        if destination.exists():
            raise ArchiveError(
                "The destination already exists; no content was replaced."
            )
        yield
    finally:
        if identity is not None:
            _remove_owned(lock, identity)


def _manifest(archive: zipfile.ZipFile, max_bytes: int) -> dict[str, Any]:
    """Validate ZIP membership and its bounded, exact file manifest."""
    infos = archive.infolist()
    if len(infos) > MAX_FILES + 1:
        raise ValidationError("The backup contains too many files.")
    names = []
    for info in infos:
        if info.orig_filename != info.filename or info.is_dir():
            raise ValidationError(
                "A backup contains an invalid or directory ZIP entry."
            )
        name = _portable_name(info.filename)
        mode = info.external_attr >> 16
        if stat.S_IFMT(mode) and not stat.S_ISREG(mode):
            raise ValidationError("ZIP links and special entries are not supported.")
        if info.flag_bits & 1 or info.compress_type not in {
            zipfile.ZIP_STORED,
            zipfile.ZIP_DEFLATED,
        }:
            raise ValidationError(
                "Encrypted or unsupported ZIP compression is not supported."
            )
        names.append(name)
    _check_names(names)
    if names.count(_MANIFEST) != 1:
        raise ValidationError("The backup must contain exactly one backup manifest.")
    info = archive.getinfo(_MANIFEST)
    if info.file_size > _MAX_MANIFEST_BYTES:
        raise ValidationError("The backup manifest exceeds the supported size limit.")
    try:
        document = json.loads(archive.read(info))
        if (
            not isinstance(document, dict)
            or type(document.get("backup_schema_version")) is not int
            or document["backup_schema_version"] != BACKUP_SCHEMA_VERSION
            or document.get("kind") != "census-etl-backup"
            or not isinstance(document.get("backup_id"), str)
            or not _IDENTIFIER.fullmatch(document["backup_id"])
            or document.get("evidence_type") not in {"live", "synthetic"}
            or (
                document.get("current_generation_id") is not None
                and (
                    not isinstance(document["current_generation_id"], str)
                    or not _IDENTIFIER.fullmatch(document["current_generation_id"])
                )
            )
            or not isinstance(document.get("files"), list)
            or not document["files"]
        ):
            raise ValueError
        files = document["files"]
        paths = []
        total = 0
        for item in files:
            if not isinstance(item, dict) or set(item) != {
                "path",
                "byte_count",
                "sha256",
            }:
                raise ValueError
            paths.append(_portable_name(item["path"]))
            if (
                type(item["byte_count"]) is not int
                or item["byte_count"] < 0
                or not isinstance(item["sha256"], str)
                or not _SHA256.fullmatch(item["sha256"])
            ):
                raise ValueError
            total += item["byte_count"]
        if (
            type(document.get("file_count")) is not int
            or document["file_count"] != len(files)
            or len(files) > MAX_FILES
            or type(document.get("total_bytes")) is not int
            or document["total_bytes"] != total
            or total > max_bytes
            or _MARKER not in paths
        ):
            raise ValueError
        _check_names(paths)
        expected = {_MANIFEST, *("data/" + name for name in paths)}
        if set(names) != expected:
            raise ValidationError(
                "ZIP files and the backup manifest do not match exactly."
            )
        for item in files:
            if archive.getinfo("data/" + item["path"]).file_size != item["byte_count"]:
                raise ValidationError(
                    "A ZIP member size differs from its backup manifest."
                )
        return document
    except (ValueError, KeyError, TypeError, UnicodeError):
        raise ValidationError(
            "The backup manifest is malformed or exceeds the uncompressed-byte limit."
        ) from None


def _stream_member(
    archive: zipfile.ZipFile, item: dict[str, Any], target: Path | None = None
) -> None:
    """Verify one member while optionally writing it into private staging."""
    digest = hashlib.sha256()
    count = 0
    stream = None
    try:
        if target is not None:
            target.parent.mkdir(parents=True, exist_ok=True)
            stream = target.open("xb")
        with archive.open("data/" + item["path"], "r") as source:
            for chunk in iter(lambda: source.read(_CHUNK), b""):
                count += len(chunk)
                if count > item["byte_count"]:
                    raise ValidationError("A backup member exceeds its declared size.")
                digest.update(chunk)
                if stream is not None:
                    stream.write(chunk)
        if count != item["byte_count"] or digest.hexdigest() != item["sha256"]:
            raise ValidationError("A backup file failed its size or SHA-256 check.")
        if stream is not None:
            stream.flush()
            os.fsync(stream.fileno())
    finally:
        if stream is not None:
            stream.close()


def _read_backup(
    path: Path, max_bytes: int, staging: Path | None = None
) -> dict[str, Any]:
    """Read one stable ZIP handle and validate or extract every declared file."""
    try:
        if (
            not path.is_file()
            or path.stat().st_size > max_bytes + _MAX_MANIFEST_BYTES + MAX_FILES * 2048
        ):
            raise ValidationError(
                "The backup is absent, not a regular file, or exceeds its size bound."
            )
        with path.open("rb") as stream, zipfile.ZipFile(stream, "r") as archive:
            document = _manifest(archive, max_bytes)
            for item in document["files"]:
                _stream_member(
                    archive, item, staging / item["path"] if staging else None
                )
        return document
    except (
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        RuntimeError,
        EOFError,
        UnicodeError,
        zlib.error,
    ):
        raise ArchiveError(
            "The backup ZIP is malformed, truncated, or corrupt."
        ) from None
    except OSError:
        raise ArchiveError(
            "The backup could not be read or staged. Check space and permissions."
        ) from None


def _receipt(path: Path, manifest: dict[str, Any], status: str) -> dict[str, Any]:
    """Return small, JSON-safe backup identity and size details."""
    return {
        "status": status,
        "backup_path": str(path),
        "backup_id": manifest["backup_id"],
        "file_count": manifest["file_count"],
        "total_bytes": manifest["total_bytes"],
        "evidence_type": manifest["evidence_type"],
        "current_generation_id": manifest.get("current_generation_id"),
    }


def inspect_backup(
    backup_path: str | Path, *, max_bytes: int = DEFAULT_MAX_BYTES
) -> dict[str, Any]:
    """Verify ZIP structure, safe paths, exact membership, and every file hash.

    Args:
        backup_path: Existing backup ZIP. Links and linked parent paths fail.
        max_bytes: Maximum total uncompressed payload bytes, excluding the
            separately bounded manifest; defaults to 4 GiB.

    Returns:
        A verified receipt and the full file manifest. This operation writes
        nothing and does not open the contained database or run its contents.

    Raises:
        CensusETLError: The path, format, bounds, membership, or hashes are invalid.
    """
    path = _path(backup_path)
    manifest = _read_backup(path, _limit(max_bytes))
    return {**_receipt(path, manifest, "verified"), "manifest": manifest}


def backup_output(
    output_dir: str | Path,
    destination: str | Path,
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> dict[str, Any]:
    """Create a verified ZIP snapshot without overwriting another backup.

    Args:
        output_dir: Existing CensusETL output, including its archive marker.
        destination: New backup ZIP path outside the output tree. Its parent
            filesystem must support atomic hard-link publication.
        max_bytes: Maximum uncompressed payload bytes; defaults to 4 GiB.

    Returns:
        Backup identity, path, sizes, SHA-256, and raw/analytical validation.

    Raises:
        CensusETLError: Source validation, a bound, locking, or persistence fails.
        KeyboardInterrupt: The caller interrupts; unpublished staging is removed.
    """
    max_bytes = _limit(max_bytes)
    root = _path(output_dir)
    if not root.is_dir() or not (root / _MARKER).is_file():
        raise ArchiveError(
            "Choose an existing CensusETL output with its archive marker."
        )
    target = _path(destination)
    if target.is_relative_to(root):
        raise ValidationError("Store backups outside the source output directory.")
    target = _new_destination(target)
    temporary = None
    temporary_identity = None
    with _destination_lock(target), output_lock(root):
        try:
            entries = _inventory(root, max_bytes)
            validation = _verify_output(root)
            handle, name = tempfile.mkstemp(
                prefix=".census-backup-", suffix=".zip", dir=target.parent
            )
            os.close(handle)
            temporary = Path(name)
            temporary_identity = _identity(temporary)
            documents = []
            total_written = 0
            with zipfile.ZipFile(
                temporary,
                "w",
                compression=zipfile.ZIP_DEFLATED,
                compresslevel=6,
                allowZip64=True,
            ) as archive:
                for relative, path in entries:
                    digest = hashlib.sha256()
                    count = 0
                    info = zipfile.ZipInfo("data/" + relative)
                    info.create_system = 3
                    info.external_attr = (stat.S_IFREG | 0o600) << 16
                    info.compress_type = zipfile.ZIP_DEFLATED
                    _path(path)
                    with (
                        path.open("rb") as source,
                        archive.open(info, "w", force_zip64=True) as saved,
                    ):
                        start = os.fstat(source.fileno())
                        if not stat.S_ISREG(start.st_mode):
                            raise ValidationError(
                                "A source entry changed to a nonregular file during backup."
                            )
                        for chunk in iter(lambda: source.read(_CHUNK), b""):
                            count += len(chunk)
                            total_written += len(chunk)
                            if total_written > max_bytes:
                                raise ValidationError(
                                    "The output exceeds the backup uncompressed-byte limit."
                                )
                            digest.update(chunk)
                            saved.write(chunk)
                        end = os.fstat(source.fileno())
                        if count != start.st_size or (
                            start.st_size,
                            start.st_mtime_ns,
                        ) != (end.st_size, end.st_mtime_ns):
                            raise ArchiveError(
                                "A source file changed while its backup was being read."
                            )
                    documents.append(
                        {
                            "path": relative,
                            "byte_count": count,
                            "sha256": digest.hexdigest(),
                        }
                    )
                manifest = {
                    "backup_schema_version": BACKUP_SCHEMA_VERSION,
                    "kind": "census-etl-backup",
                    "backup_id": uuid.uuid4().hex,
                    "application_version": __version__,
                    "created_at_utc": utc_now(),
                    "source_basename": root.name,
                    "file_count": len(documents),
                    "total_bytes": sum(item["byte_count"] for item in documents),
                    "files": documents,
                    **validation,
                }
                body = (
                    json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False)
                    + "\n"
                ).encode("utf-8")
                if len(body) > _MAX_MANIFEST_BYTES:
                    raise ValidationError(
                        "The backup manifest exceeds the supported size limit."
                    )
                archive.writestr(_MANIFEST, body)
            with temporary.open("rb") as stream:
                os.fsync(stream.fileno())
            _read_backup(temporary, max_bytes)
            digest = _hash_file(temporary)
            backup_bytes = temporary.stat().st_size
            try:
                os.link(temporary, target)
            except FileExistsError:
                raise ArchiveError(
                    "The backup destination already exists; no file was replaced."
                ) from None
            except OSError:
                raise ArchiveError(
                    "Cannot publish the verified backup. Choose a local destination filesystem that supports hard links and check permissions."
                ) from None
            return {
                **_receipt(target, manifest, "created"),
                "backup_sha256": digest,
                "backup_bytes": backup_bytes,
                **validation,
            }
        except CensusETLError:
            raise
        except OSError:
            raise ArchiveError(
                "Backup creation failed. The source output remains unchanged."
            ) from None
        finally:
            if temporary is not None and temporary_identity is not None:
                _remove_owned(temporary, temporary_identity)


def restore_backup(
    backup_path: str | Path,
    destination: str | Path,
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> dict[str, Any]:
    """Restore a fully verified snapshot into a new directory.

    Args:
        backup_path: Existing ZIP created by ``backup_output``.
        destination: New output directory. Existing files or directories are
            never accepted as restoration targets.
        max_bytes: Maximum total uncompressed payload bytes; defaults to 4 GiB.

    Returns:
        Restored path, backup identity, and raw/analytical verification results.

    Raises:
        CensusETLError: The input is unsafe, invalid, corrupt, or cannot be
            validated and published without replacing an existing destination.
        KeyboardInterrupt: The caller interrupts; unpublished staging is removed.
    """
    max_bytes = _limit(max_bytes)
    source = _path(backup_path)
    target = _new_destination(destination)
    staging = None
    staging_identity = None
    with _destination_lock(target):
        try:
            staging = Path(
                tempfile.mkdtemp(prefix=".census-restore-", dir=target.parent)
            )
            staging_identity = _identity(staging)
            manifest = _read_backup(source, max_bytes, staging)
            validation = _verify_output(staging)
            if validation["evidence_type"] != manifest["evidence_type"] or validation[
                "current_generation_id"
            ] != manifest.get("current_generation_id"):
                raise ArchiveError(
                    "The restored archive identity differs from its backup manifest."
                )
            _path(target)
            if target.exists():
                raise ArchiveError(
                    "The restore destination appeared during validation; no directory was replaced."
                )
            os.rename(staging, target)
            staging = None
            return {
                **_receipt(source, manifest, "restored"),
                "output_dir": str(target),
                **validation,
            }
        except CensusETLError:
            raise
        except OSError:
            raise ArchiveError(
                "Restoration failed before publication. The backup and existing outputs remain available."
            ) from None
        finally:
            if staging is not None and staging_identity is not None:
                _remove_owned(staging, staging_identity, directory=True)
