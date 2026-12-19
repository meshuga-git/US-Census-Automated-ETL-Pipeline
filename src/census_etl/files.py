"""Publish complete manifests and prevent concurrent archive writes."""

from __future__ import annotations

import json
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from census_etl.errors import ArchiveError


def utc_now() -> str:
    """Return the current UTC timestamp in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat()


def write_json(path: Path, value: Any) -> None:
    """Atomically publish JSON after flushing its complete contents.

    Args:
        path: Destination file.
        value: JSON-compatible content.

    Raises:
        ArchiveError: The complete file cannot be published.
    """
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=".pending-",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            json.dump(
                value,
                stream,
                indent=2,
                sort_keys=True,
                ensure_ascii=False,
                allow_nan=False,
            )
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
    except (OSError, ValueError, TypeError):
        raise ArchiveError(f"Cannot publish JSON file {path.name}.") from None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


@contextmanager
def output_lock(output_dir: Path) -> Iterator[None]:
    """Hold one writer lock for the output directory.

    Args:
        output_dir: Directory containing raw data and run manifests.

    Yields:
        Control while the caller owns the lock.

    Raises:
        ArchiveError: A writer exists or the directory is not writable.
    """
    path = output_dir / ".census-etl.lock"
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        stream = path.open("x", encoding="utf-8")
    except FileExistsError:
        raise ArchiveError(
            "The output directory is locked. Wait for its active run. If a process "
            "was terminated, confirm it has stopped before removing .census-etl.lock."
        ) from None
    except OSError:
        raise ArchiveError("Cannot create the output directory or its lock.") from None
    try:
        with stream:
            json.dump({"pid": os.getpid(), "started_at": utc_now()}, stream)
        yield
    finally:
        path.unlink(missing_ok=True)
