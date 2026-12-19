"""Store original Census responses with checksums and retrieval history.

Each body has a content-addressed object. Each successful retrieval adds an
immutable history record and atomically replaces that request's latest pointer.
The pipeline must hold its output-directory lock while writing.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import urllib.parse
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from census_etl.errors import AcquisitionError, ArchiveError
from census_etl.http import SECRET_FIELDS, HttpResponse, canonical_url, request_id

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_RESPONSE_HEADERS = frozenset(
    {"content-type", "content-length", "etag", "last-modified", "date"}
)


def _atomic_write(path: Path, body: bytes) -> None:
    """Publish a complete file with an atomic replace operation.

    Args:
        path: Destination file path.
        body: Complete content to write.

    Raises:
        OSError: The directory or file cannot be written.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=".pending-", suffix=".tmp", delete=False
        ) as stream:
            temporary = stream.name
            stream.write(body)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass


def _safe_context(value: Any) -> Any:
    """Copy JSON-compatible context while refusing credential field names.

    Args:
        value: User-supplied provenance context.

    Returns:
        A JSON-compatible copy with credential-free official URLs.

    Raises:
        ArchiveError: A credential field or non-JSON value is present.
    """
    if isinstance(value, dict):
        if any(not isinstance(key, str) for key in value):
            raise ArchiveError("Archive context must use string object keys.")
        if any(key.lower() in SECRET_FIELDS for key in value):
            raise ArchiveError("Archive context must not contain credential fields.")
        return {key: _safe_context(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe_context(item) for item in value]
    if isinstance(value, str) and value.startswith(("https://", "http://")):
        try:
            parsed = urllib.parse.urlsplit(value)
            if parsed.username is not None or parsed.password is not None:
                raise ArchiveError("Archive context must not contain URL credentials.")
            query = [
                (key, item)
                for key, item in urllib.parse.parse_qsl(
                    parsed.query, keep_blank_values=True
                )
                if key.lower() not in SECRET_FIELDS
            ]
            return urllib.parse.urlunsplit(
                parsed._replace(query=urllib.parse.urlencode(query))
            )
        except ValueError:
            raise ArchiveError("Archive context contains an invalid URL.") from None
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise ArchiveError("Archive context must contain JSON-compatible values.")


class Archive:
    """Manage raw objects and request history within one output directory.

    Attributes:
        output_dir: Resolved directory containing the raw archive.
    """

    def __init__(self, output_dir: str | Path) -> None:
        """Initialize the archive location without creating files.

        Args:
            output_dir: Pipeline output directory.
        """
        self.output_dir = Path(output_dir).resolve()

    def lookup(
        self, url: str, params: Mapping[str, str | int] | None = None
    ) -> dict[str, Any] | None:
        """Find and verify the latest stored response for a request.

        Args:
            url: Official Census resource URL.
            params: Additional query parameters.

        Returns:
            Latest record, or None if the request has never been archived.

        Raises:
            ArchiveError: A record or its content is missing, corrupt, or unsafe.
            AcquisitionError: The source URL is not an allowed Census URL.
        """
        identity = request_id(url, params)
        path = self.output_dir / "raw" / "requests" / f"{identity}.json"
        try:
            payload = path.read_bytes()
        except FileNotFoundError:
            return None
        except OSError:
            raise ArchiveError("Cannot read the raw archive request record.") from None
        try:
            record = json.loads(payload)
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ArchiveError(
                "Raw archive request record contains invalid JSON."
            ) from None
        self._validate_record(record)
        if record["request_id"] != identity:
            raise ArchiveError("Raw archive request identity does not match its path.")
        if record["source_url"] != canonical_url(url, params):
            raise ArchiveError("Raw archive source URL does not match the request.")
        self.read(record)
        return record

    def read(self, record: Mapping[str, Any]) -> bytes:
        """Read an archived object and verify its checksum and size.

        Args:
            record: Retrieval record returned by store or lookup.

        Returns:
            Original response bytes.

        Raises:
            ArchiveError: The record, object path, checksum, or size is invalid.
        """
        self._validate_record(record)
        path = self.output_dir / record["object_path"]
        try:
            path.resolve().relative_to(self.output_dir)
        except ValueError:
            raise ArchiveError(
                "Raw archive object resolves outside its directory."
            ) from None
        try:
            body = path.read_bytes()
        except OSError:
            raise ArchiveError(
                "Raw archive object is missing or cannot be read."
            ) from None
        if len(body) != record["byte_count"]:
            raise ArchiveError("Raw archive object failed its byte-count check.")
        if hashlib.sha256(body).hexdigest() != record["sha256"]:
            raise ArchiveError("Raw archive object failed its SHA-256 check.")
        return body

    def store(
        self,
        response: HttpResponse,
        kind: str,
        context: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Archive a successful response and its acquisition provenance.

        Repeated identical bodies share one object and keep the same revision.
        A changed body increments the locally observed revision. This number
        does not claim to be an official Census revision identifier.

        Args:
            response: Successful response with its original bytes.
            kind: Descriptive resource type, such as catalog, metadata, or data.
            context: Credential-free JSON-compatible provenance fields.

        Returns:
            Published retrieval record, including the raw object's relative path.

        Raises:
            ArchiveError: Metadata is invalid or storage fails.
            AcquisitionError: The response URL is not an allowed Census URL.
        """
        if not isinstance(kind, str) or not kind:
            raise ArchiveError("A nonempty resource kind is required.")
        if not isinstance(response.body, bytes) or not 200 <= response.status < 300:
            raise ArchiveError("Only successful binary responses can be archived.")
        source_url = canonical_url(response.url)
        identity = request_id(source_url)
        prior = self.lookup(source_url)
        digest = hashlib.sha256(response.body).hexdigest()
        relative = f"raw/objects/{digest[:2]}/{digest}.bin"
        event_id = uuid.uuid4().hex
        changed = prior is not None and prior["sha256"] != digest
        revision = 1 if prior is None else prior["revision"] + int(changed)
        previous = (
            (prior["sha256"] if changed else prior.get("previous_sha256"))
            if prior
            else None
        )
        record = {
            "schema_version": 1,
            "event_id": event_id,
            "request_id": identity,
            "source_url": source_url,
            "sha256": digest,
            "byte_count": len(response.body),
            "fetched_at": response.fetched_at,
            "object_path": relative,
            "kind": kind,
            "context": _safe_context(dict(context or {})),
            "response_headers": {
                key.lower(): value
                for key, value in response.headers.items()
                if key.lower() in _RESPONSE_HEADERS
            },
            "status": response.status,
            "attempts": response.attempts,
            "revision": revision,
            "previous_sha256": previous,
        }
        self._validate_record(record)
        try:
            encoded = (
                json.dumps(record, indent=2, sort_keys=True, allow_nan=False) + "\n"
            ).encode("utf-8")
        except (ValueError, TypeError):
            raise ArchiveError(
                "Archive metadata must be finite JSON-compatible data."
            ) from None
        object_path = self.output_dir / relative
        try:
            if object_path.exists():
                if object_path.read_bytes() != response.body:
                    raise ArchiveError(
                        "An existing raw object failed its integrity check."
                    )
            else:
                _atomic_write(object_path, response.body)
            history = (
                self.output_dir / "raw" / "history" / identity / f"{event_id}.json"
            )
            _atomic_write(history, encoded)
            latest = self.output_dir / "raw" / "requests" / f"{identity}.json"
            _atomic_write(latest, encoded)
        except OSError:
            raise ArchiveError(
                "Cannot write the raw archive. Check disk space and directory permissions."
            ) from None
        return record

    @staticmethod
    def _validate_record(record: Mapping[str, Any]) -> None:
        """Check record fields before following an archived object reference.

        Args:
            record: Decoded retrieval metadata.

        Raises:
            ArchiveError: A required field is absent or invalid.
        """
        try:
            if not isinstance(record, Mapping) or record["schema_version"] != 1:
                raise ValueError
            digest = record["sha256"]
            if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
                raise ValueError
            identity = record["request_id"]
            if not isinstance(identity, str) or not _SHA256.fullmatch(identity):
                raise ValueError
            if record["object_path"] != f"raw/objects/{digest[:2]}/{digest}.bin":
                raise ValueError
            if (
                isinstance(record["byte_count"], bool)
                or not isinstance(record["byte_count"], int)
                or record["byte_count"] < 0
            ):
                raise ValueError
            if (
                isinstance(record["revision"], bool)
                or not isinstance(record["revision"], int)
                or record["revision"] < 1
            ):
                raise ValueError
            if not isinstance(record["source_url"], str):
                raise ValueError
            if canonical_url(record["source_url"]) != record["source_url"]:
                raise ValueError
            if request_id(record["source_url"]) != identity:
                raise ValueError
            if not re.fullmatch(r"[0-9a-f]{32}", record.get("event_id", "")):
                raise ValueError
        except (KeyError, TypeError, ValueError, AcquisitionError):
            raise ArchiveError("Raw archive record has an invalid schema.") from None
