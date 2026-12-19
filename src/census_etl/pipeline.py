"""Plan, acquire, validate, and archive unmodified Census source responses.

Acquisition preserves original source bytes. The separate ETL layer interprets
statistical values and publishes analytical generations after acquisition.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from contextlib import nullcontext
from dataclasses import asdict
from functools import partial
from pathlib import Path
from typing import Any, Callable

from census_etl import __version__
from census_etl.archive import Archive
from census_etl.bulk import describe_table, parse_labels
from census_etl.catalog import (
    CATALOG_URL,
    default_variables,
    expand_variables,
    find_release,
    parse_catalog,
    parse_group,
    resolve_years,
)
from census_etl.config import GEOGRAPHY_WIDTHS, Geography, Settings
from census_etl.errors import (
    ArchiveError,
    CensusETLError,
    ValidationError,
)
from census_etl.files import output_lock, utc_now, write_json
from census_etl.http import HttpClient, canonical_url


def _bind_evidence_type(output_dir: Path, evidence_type: str) -> None:
    """Keep synthetic fixture archives separate from real source archives."""
    if evidence_type not in {"live", "synthetic"}:
        raise ArchiveError("An acquisition evidence type must be live or synthetic.")
    marker = output_dir / ".census-etl-archive.json"
    if marker.exists():
        try:
            data = json.loads(marker.read_bytes())
        except (OSError, ValueError):
            raise ArchiveError("The archive type marker is unreadable.") from None
        if not isinstance(data, dict) or data.get("evidence_type") != evidence_type:
            raise ArchiveError(
                "Use separate output directories for live sources and synthetic fixtures."
            )
        return
    for path in (output_dir / "raw" / "requests").glob("*.json"):
        try:
            data = json.loads(path.read_bytes())
            previous_type = data["context"]["evidence_type"]
        except (OSError, ValueError, KeyError, TypeError):
            raise ArchiveError(
                "Existing raw sources lack a consistent evidence type."
            ) from None
        if previous_type != evidence_type:
            raise ArchiveError(
                "Use separate output directories for live sources and synthetic fixtures."
            )
    write_json(marker, {"schema_version": 1, "evidence_type": evidence_type})


def parse_geographies(body: bytes) -> list[dict[str, Any]]:
    """Validate a release's geography metadata.

    Args:
        body: Original geography metadata response.

    Returns:
        The published geography definitions.

    Raises:
        ValidationError: The response is malformed.
    """
    try:
        data = json.loads(body)
    except (ValueError, UnicodeError):
        raise ValidationError("Geography metadata is not valid JSON.") from None
    if not isinstance(data, dict) or not isinstance(data.get("fips"), list):
        raise ValidationError("Geography metadata has no fips definitions.")
    if not data["fips"] or any(not isinstance(item, dict) for item in data["fips"]):
        raise ValidationError("Geography metadata has invalid definitions.")
    for item in data["fips"]:
        required = item.get("requires", [])
        if (
            not isinstance(item.get("name"), str)
            or not isinstance(required, list)
            or any(not isinstance(parent, str) for parent in required)
        ):
            raise ValidationError(
                "Geography metadata contains invalid names or parent definitions."
            )
    return data["fips"]


def validate_geography(geography: Geography, definitions: list[dict[str, Any]]) -> None:
    """Check that the release supports the configured geographic hierarchy.

    Args:
        geography: Geographic selection to validate.
        definitions: Published definitions returned by ``parse_geographies``.

    Raises:
        ValidationError: The required hierarchy is unavailable.
    """
    parents = set() if geography.level == "state" else {"state"}
    if geography.county is not None:
        parents.add("county")
    for definition in definitions:
        required = definition.get("requires", [])
        if (
            definition.get("name") == geography.level
            and isinstance(required, list)
            and all(isinstance(parent, str) for parent in required)
            and set(required).issubset(parents)
        ):
            return
    raise ValidationError(
        f"The release does not support the requested {geography.level} hierarchy."
    )


def validate_data(
    body: bytes, variables: list[str], geography: Geography, allow_empty: bool = False
) -> dict[str, Any]:
    """Validate response shape, requested fields, and geographic identities.

    Args:
        body: Original API JSON bytes.
        variables: Requested variables, including NAME.
        geography: Expected geographic selection.
        allow_empty: Whether zero rows are accepted with an explicit status.

    Returns:
        Row count, headers, empty flag, and sorted geographic identity tuples.

    Raises:
        ValidationError: Rows are malformed, absent, duplicated, or mismatched.
    """
    if not body.strip():
        payload = []
    else:
        try:
            payload = json.loads(body)
        except (ValueError, UnicodeError):
            raise ValidationError(
                "The Census data response is not JSON; check the API key and source status."
            ) from None
    if not isinstance(payload, list):
        raise ValidationError("The Census data response must be an array of rows.")
    if not payload:
        if allow_empty:
            return {"row_count": 0, "headers": [], "empty": True, "geography_keys": []}
        raise ValidationError(
            "No data returned for the requested geography and release."
        )
    headers = payload[0]
    if (
        not isinstance(headers, list)
        or not headers
        or any(not isinstance(name, str) for name in headers)
        or len(headers) != len(set(headers))
    ):
        raise ValidationError(
            "The Census response contains an invalid or duplicate header."
        )
    geo_fields = ["state"]
    if geography.county is not None:
        geo_fields.append("county")
    if geography.level != "state":
        geo_fields.append(geography.level)
    missing = set(variables + geo_fields) - set(headers)
    if missing:
        raise ValidationError(
            f"The Census response is missing requested fields: {', '.join(sorted(missing))}."
        )
    expected = {"state": geography.state}
    if geography.county is not None:
        expected["county"] = geography.county
    if geography.code != "*":
        expected[geography.level] = geography.code
    identities = set()
    for row in payload[1:]:
        if not isinstance(row, list) or len(row) != len(headers):
            raise ValidationError(
                "The Census response contains a row with the wrong number of fields."
            )
        if any(value is not None and not isinstance(value, str) for value in row):
            raise ValidationError(
                "The Census response contains a non-string data value."
            )
        values = dict(zip(headers, row))
        if any(values[key] != value for key, value in expected.items()):
            raise ValidationError(
                "The Census response contains an unexpected geographic identifier."
            )
        identity = tuple(values[field] for field in geo_fields)
        if any(
            value is None
            or not re.fullmatch(rf"[0-9]{{{GEOGRAPHY_WIDTHS[field]}}}", value)
            for field, value in zip(geo_fields, identity)
        ):
            raise ValidationError(
                "The Census response contains an invalid geographic identifier."
            )
        if identity in identities:
            raise ValidationError(
                "The Census response contains duplicate geographic rows."
            )
        identities.add(identity)
    count = len(payload) - 1
    if not count and not allow_empty:
        raise ValidationError(
            "No data returned for the requested geography and release."
        )
    if geography.code != "*" and count > 1:
        raise ValidationError(
            "The Census response contains multiple rows for one requested geography."
        )
    return {
        "row_count": count,
        "headers": headers,
        "empty": not bool(count),
        "geography_keys": sorted(identities),
    }


def validate_bulk(body: bytes, checksum: str | None = None) -> None:
    """Reject empty or HTML downloads and enforce an optional expected hash.

    Args:
        body: Original downloaded file bytes.
        checksum: Optional expected SHA-256 supplied by the user.

    Raises:
        ValidationError: The body fails the selected checks.
    """
    prefix = body[:1024].lstrip().lower()
    if not body or b"<!doctype html" in prefix or b"<html" in prefix:
        raise ValidationError(
            "The bulk download is empty or contains an HTML page instead of a data file."
        )
    if checksum and hashlib.sha256(body).hexdigest() != checksum:
        raise ValidationError("The bulk file does not match its expected SHA-256.")


def make_client(settings: Settings, api_key: str | None = None) -> HttpClient:
    """Create a bounded transport using a local, client-owned API key.

    Args:
        settings: Validated runtime configuration.
        api_key: Optional in-memory key from a hidden interactive prompt.

    Returns:
        An HTTP client configured for the selected request limits.
    """
    return HttpClient(
        timeout=settings.timeout_seconds,
        max_attempts=settings.max_attempts,
        backoff_seconds=settings.backoff_seconds,
        max_response_bytes=settings.max_response_bytes,
        api_key=api_key or os.environ.get(settings.key_env),
    )


class Pipeline:
    """Orchestrate one resumable acquisition using a raw provenance archive.

    Attributes:
        settings: Validated configuration.
        archive: Content-addressed raw response store.
        client: HTTP transport or a labeled offline test transport.
        refresh: Whether to re-fetch cached metadata and data responses.
    """

    def __init__(
        self,
        settings: Settings,
        client: Any | None = None,
        refresh: bool = False,
        evidence_type: str = "live",
    ) -> None:
        """Initialize the pipeline without acquiring data.

        Args:
            settings: Validated configuration.
            client: Optional transport with the ``HttpClient.get`` interface.
            refresh: Whether to re-fetch existing responses.
            evidence_type: ``live`` or ``synthetic`` for provenance labels.
        """
        self.settings = settings
        self.archive = Archive(settings.output_dir)
        self.client = client if client is not None else make_client(settings)
        self.refresh = refresh
        self.evidence_type = evidence_type
        self.source_mode = getattr(
            self.client,
            "source_mode",
            "network" if evidence_type == "live" else "synthetic",
        )
        self.manifest: dict[str, Any] = {}
        self.manifest_path = settings.output_dir / "runs" / "pending.json"

    def _save(self) -> None:
        """Publish a checkpoint of the current run."""
        write_json(self.manifest_path, self.manifest)

    def _event(self, event: str, **fields: Any) -> None:
        """Append a structured, credential-free run event."""
        path = self.settings.output_dir / "logs" / f"{self.manifest['run_id']}.jsonl"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as stream:
                stream.write(
                    json.dumps(
                        {"time": utc_now(), "event": event, **fields}, sort_keys=True
                    )
                    + "\n"
                )
        except OSError:
            raise ArchiveError("Cannot write the acquisition log.") from None

    def _obtain(
        self,
        url: str,
        *,
        kind: str,
        validator: Callable[[bytes], Any],
        params: dict[str, str] | None = None,
        context: dict[str, Any] | None = None,
        authenticate: bool = False,
        force: bool = False,
    ) -> tuple[bytes, dict[str, Any], Any]:
        """Reuse verified bytes or fetch, validate, and archive a resource.

        Args:
            url: Official source endpoint.
            kind: Resource type used in provenance records.
            validator: Callable that checks the bytes before publication.
            params: Credential-free request parameters.
            context: Dataset, period, and geography provenance.
            authenticate: Whether the statistical API requires a local key.
            force: Whether to bypass the cache for this request.

        Returns:
            Original bytes, retrieval record, and validator result.

        Raises:
            CensusETLError: Fetching, validation, or safe persistence fails.
        """
        record = None if self.refresh or force else self.archive.lookup(url, params)
        cached = record is not None
        if cached:
            if record.get("context", {}).get("evidence_type") != self.evidence_type:
                raise ArchiveError(
                    "This archive contains a different evidence type. Use separate outputs for live and synthetic runs."
                )
            body = self.archive.read(record)
            result = validator(body)
        else:
            try:
                response = self.client.get(
                    url, params=params, authenticate=authenticate
                )
                body = response.body
                result = validator(body)
            except CensusETLError as exc:
                raise type(exc)(f"{exc} Source: {canonical_url(url, params)}") from None
            record = self.archive.store(
                response,
                kind,
                {
                    **(context or {}),
                    "evidence_type": self.evidence_type,
                    "source_mode": self.source_mode,
                },
            )
        artifact = {
            "record": record,
            "cached": cached,
            "selection_context": context or {},
        }
        self.manifest["artifacts"].append(artifact)
        self._event(
            "cache_hit" if cached else "acquired",
            kind=kind,
            source_url=record["source_url"],
            sha256=record["sha256"],
            byte_count=record["byte_count"],
        )
        return body, record, result

    def _plan(self) -> list[dict[str, Any]]:
        """Discover exact releases and prepare bounded, validated data queries.

        Returns:
            Credential-free request descriptions after metadata validation.

        Raises:
            CensusETLError: A source, variable, hierarchy, or limit is invalid.
        """
        plan = []
        catalog = []
        if self.settings.datasets:
            _, _, catalog = self._obtain(
                CATALOG_URL, kind="catalog", validator=parse_catalog, force=True
            )
        for dataset in self.settings.datasets:
            selection = (
                dataset.years if isinstance(dataset.years, str) else list(dataset.years)
            )
            for year in resolve_years(catalog, dataset.dataset, selection):
                release = find_release(catalog, dataset.dataset, year)
                base = release["base_url"]
                context = {"dataset": dataset.dataset, "release_year": year}
                _, _, geography_defs = self._obtain(
                    base + "/geography.json",
                    kind="geography_metadata",
                    validator=parse_geographies,
                    context=context,
                )
                for geography in self.settings.geographies:
                    validate_geography(geography, geography_defs)
                requested = list(dataset.variables)
                if not requested and not dataset.groups:
                    requested = list(default_variables(dataset.dataset, year))
                metadata: dict[str, dict[str, Any]] = {}
                if dataset.dataset.startswith("acs/"):
                    group_ids = set(dataset.groups)
                    for variable in requested:
                        if variable not in {"NAME", "GEO_ID"}:
                            if "_" not in variable:
                                raise ValidationError(
                                    f"ACS variable {variable} must include its table prefix."
                                )
                            group_ids.add(variable.split("_", 1)[0])
                    for group in sorted(group_ids):
                        _, _, group_metadata = self._obtain(
                            base + f"/groups/{group}.json",
                            kind="variable_metadata",
                            validator=parse_group,
                            context={**context, "group": group},
                        )
                        metadata.update(group_metadata)
                else:
                    _, _, metadata = self._obtain(
                        base + "/variables.json",
                        kind="variable_metadata",
                        validator=parse_group,
                        context=context,
                    )
                for group in dataset.groups:
                    members = sorted(
                        name
                        for name, detail in metadata.items()
                        if detail.get("group") == group
                        and (
                            name.endswith("E")
                            if dataset.dataset.startswith("acs/")
                            else (name.endswith("N") or name[-1:].isdigit())
                        )
                    )
                    if not members:
                        raise ValidationError(
                            f"No count or estimate variables found in group {group}."
                        )
                    requested.extend(members)
                requested = list(dict.fromkeys(requested))
                expanded, warnings = expand_variables(
                    requested,
                    metadata,
                    dataset.include_moe,
                    dataset.include_annotations,
                )
                self.manifest["warnings"].extend(
                    f"{dataset.dataset}/{year}: {item}" for item in warnings
                )
                variables = [name for name in expanded if name != "NAME"]
                if not variables:
                    raise ValidationError(
                        "Select at least one data variable in addition to NAME."
                    )
                for geography in self.settings.geographies:
                    for index in range(0, len(variables), 49):
                        batch = ["NAME", *variables[index : index + 49]]
                        params = {"get": ",".join(batch), **geography.predicates()}
                        plan.append(
                            {
                                "kind": "data",
                                "url": base,
                                "params": params,
                                "variables": batch,
                                "geography": asdict(geography),
                                "context": {
                                    **context,
                                    "title": release["title"],
                                    "period_start_year": year - 4
                                    if dataset.dataset == "acs/acs5"
                                    else year,
                                    "period_end_year": year,
                                    "geography": asdict(geography),
                                    "variable_batch": index // 49 + 1,
                                },
                            }
                        )
                if len(plan) > self.settings.max_data_requests:
                    raise ValidationError(
                        "The request plan exceeds acquisition.max_data_requests. Narrow the selection or raise the limit."
                    )
        for bulk in self.settings.bulk_files:
            bulk_context = {
                "name": bulk.name,
                "reporting_period": bulk.reporting_period,
                "format": bulk.format,
                "variables": list(bulk.variables),
            }
            description = describe_table(bulk.url)
            if bulk.format == "acs_table" and not description:
                raise ValidationError(
                    "format='acs_table' requires an official ACS table-based .dat URL."
                )
            if description and bulk.format != "raw":
                context = {
                    "dataset": description["dataset"],
                    "release_year": description["release_year"],
                }
                _, _, definitions = self._obtain(
                    description["metadata_url"],
                    kind="variable_metadata",
                    validator=parse_group,
                    context={**context, "group": description["table"]},
                )
                if any(variable not in definitions for variable in bulk.variables):
                    raise ValidationError(
                        "A selected bulk variable is absent from the published table metadata."
                    )
                labels_url = bulk.geography_labels_url or description["labels_url"]
                self._obtain(
                    labels_url,
                    kind="bulk_geography_metadata",
                    validator=parse_labels,
                    context=context,
                )
                bulk_context.update(
                    **context,
                    table=description["table"],
                    format="acs_table",
                    geography_labels_url=labels_url,
                )
            plan.append(
                {
                    "kind": "bulk",
                    "url": bulk.url,
                    "params": {},
                    "expected_sha256": bulk.sha256,
                    "context": bulk_context,
                }
            )
        self.manifest["plan"] = plan
        self.manifest["planned_data_requests"] = sum(
            item["kind"] == "data" for item in plan
        )
        self.manifest["planned_bulk_files"] = sum(
            item["kind"] == "bulk" for item in plan
        )
        self._save()
        return plan

    def run(
        self, *, plan_only: bool = False, acquire_lock: bool = True
    ) -> dict[str, Any]:
        """Execute an acquisition or metadata-only plan and checkpoint its result.

        Args:
            plan_only: Validate source availability and save requests without
                acquiring selected statistical responses or bulk files.
            acquire_lock: Acquire the output writer lock. Set false only when
                the calling ETL operation already holds that same lock.

        Returns:
            Run manifest. A partial or failed run has explicit errors and must
            not be treated as a successful complete dataset.

        Raises:
            ArchiveError: The output directory cannot safely store the run.
            KeyboardInterrupt: The user interrupts execution; a checkpoint is
                saved before propagating the interruption.
        """
        with output_lock(self.settings.output_dir) if acquire_lock else nullcontext():
            marker = self.settings.output_dir / ".synthetic-demo"
            if self.evidence_type == "live" and marker.exists():
                raise ArchiveError(
                    "This directory is reserved for synthetic data. Use a separate live output directory."
                )
            _bind_evidence_type(self.settings.output_dir, self.evidence_type)
            run_id = uuid.uuid4().hex
            self.manifest_path = self.settings.output_dir / "runs" / f"{run_id}.json"
            self.manifest = {
                "schema_version": 1,
                "application_version": __version__,
                "run_id": run_id,
                "started_at": utc_now(),
                "finished_at": None,
                "status": "running",
                "mode": "plan" if plan_only else "fetch",
                "evidence_type": self.evidence_type,
                "source_mode": self.source_mode,
                "configuration": self.settings.public_dict(),
                "refresh": self.refresh,
                "artifacts": [],
                "results": [],
                "warnings": [],
                "errors": [],
            }
            self._save()
            self._event("run_started", mode=self.manifest["mode"])
            try:
                plan = self._plan()
                batch_keys: dict[str, Any] = {}
                if not plan_only:
                    for request in plan:
                        source_url = canonical_url(request["url"], request["params"])
                        try:
                            if request["kind"] == "data":
                                geography = Geography(**request["geography"])
                                validator = partial(
                                    validate_data,
                                    variables=request["variables"],
                                    geography=geography,
                                    allow_empty=self.settings.allow_empty,
                                )
                            else:
                                validator = partial(
                                    validate_bulk, checksum=request["expected_sha256"]
                                )
                            _, record, validation = self._obtain(
                                request["url"],
                                kind=request["kind"],
                                validator=validator,
                                params=request["params"],
                                context=request["context"],
                                authenticate=request["kind"] == "data",
                            )
                            if request["kind"] == "data":
                                identity = request["url"] + json.dumps(
                                    request["geography"], sort_keys=True
                                )
                                keys = validation.pop("geography_keys")
                                if (
                                    identity in batch_keys
                                    and batch_keys[identity] != keys
                                ):
                                    raise ValidationError(
                                        "Geographies differ between variable batches for the same selection."
                                    )
                                batch_keys[identity] = keys
                                if validation["empty"]:
                                    self.manifest["warnings"].append(
                                        f"Empty response accepted: {source_url}"
                                    )
                            self.manifest["results"].append(
                                {
                                    "status": "acquired",
                                    "kind": request["kind"],
                                    "request_id": record["request_id"],
                                    "sha256": record["sha256"],
                                    "validation": validation,
                                }
                            )
                        except CensusETLError as exc:
                            self.manifest["errors"].append(
                                {"source_url": source_url, "message": str(exc)}
                            )
                            self._event(
                                "request_failed",
                                source_url=source_url,
                                message=str(exc),
                            )
                        self._save()
                if self.manifest["errors"]:
                    self.manifest["status"] = (
                        "partial" if self.manifest["results"] else "failed"
                    )
                else:
                    self.manifest["status"] = "planned" if plan_only else "complete"
            except CensusETLError as exc:
                self.manifest["status"] = "failed"
                self.manifest["errors"].append({"message": str(exc)})
            except KeyboardInterrupt:
                self.manifest["status"] = "interrupted"
                raise
            except Exception:
                self.manifest["status"] = "failed"
                self.manifest["errors"].append(
                    {
                        "message": "Unexpected internal failure; inspect the application and configuration."
                    }
                )
                raise
            finally:
                self.manifest["finished_at"] = utc_now()
                self._save()
                self._event("run_finished", status=self.manifest["status"])
            return self.manifest


def discover(
    output_dir: Path, dataset: str | None = None, client: Any | None = None
) -> dict[str, Any]:
    """Fetch and archive the current official catalog without an API key.

    Args:
        output_dir: Destination archive directory.
        dataset: Optional exact product filter.
        client: Optional injected HTTP client.

    Returns:
        Catalog retrieval record and selected releases.

    Raises:
        CensusETLError: Discovery or persistence fails.
    """
    with output_lock(output_dir):
        if (output_dir / ".synthetic-demo").exists():
            raise ArchiveError(
                "Use a separate live output directory for source discovery."
            )
        _bind_evidence_type(output_dir, "live")
        response = (client or HttpClient()).get(CATALOG_URL)
        releases = parse_catalog(response.body)
        record = Archive(output_dir).store(
            response, "catalog", {"evidence_type": "live"}
        )
        if dataset:
            releases = [item for item in releases if item["dataset"] == dataset]
            if not releases:
                raise ValidationError("No releases found for the selected dataset.")
        result = {"catalog": record, "releases": releases}
        write_json(output_dir / "discovery.json", result)
        return result


def verify_archive(output_dir: Path) -> dict[str, Any]:
    """Check all historical objects, latest pointers, and run references.

    Args:
        output_dir: Existing acquisition output directory.

    Returns:
        Counts of verified history records, requests, runs, and unique objects.

    Raises:
        ArchiveError: The archive is absent, malformed, incomplete, or corrupt.
    """
    output_dir = output_dir.resolve()
    archive = Archive(output_dir)
    histories = sorted((output_dir / "raw" / "history").glob("*/*.json"))
    if not histories:
        raise ArchiveError("No raw retrieval history found in this output directory.")
    objects = set()
    requests = sorted((output_dir / "raw" / "requests").glob("*.json"))
    runs = sorted((output_dir / "runs").glob("*.json"))
    try:
        request_identities = set()
        for path in histories + requests:
            record = json.loads(path.read_bytes())
            archive.read(record)
            if path in requests and path.stem != record["request_id"]:
                raise ArchiveError(
                    "A latest request pointer has an inconsistent identifier."
                )
            history_path = (
                output_dir
                / "raw"
                / "history"
                / record["request_id"]
                / f"{record['event_id']}.json"
            )
            if json.loads(history_path.read_bytes()) != record:
                raise ArchiveError(
                    "A retrieval record does not match its immutable history."
                )
            if path in histories and path != history_path:
                raise ArchiveError(
                    "A history path does not match its retrieval identifiers."
                )
            request_identities.add(record["request_id"])
            objects.add(record["sha256"])
        if request_identities != {path.stem for path in requests}:
            raise ArchiveError("A raw request is missing its latest pointer.")
        for path in runs:
            manifest = json.loads(path.read_bytes())
            if not isinstance(manifest, dict) or not isinstance(
                manifest.get("artifacts"), list
            ):
                raise ArchiveError("A run manifest has an invalid structure.")
            for artifact in manifest["artifacts"]:
                record = artifact["record"]
                archive.read(record)
                history_path = (
                    output_dir
                    / "raw"
                    / "history"
                    / record["request_id"]
                    / f"{record['event_id']}.json"
                )
                if json.loads(history_path.read_bytes()) != record:
                    raise ArchiveError(
                        "A run references a missing or inconsistent retrieval history."
                    )
    except (OSError, ValueError, KeyError, TypeError):
        raise ArchiveError(
            "Archive verification found an unreadable or malformed record."
        ) from None
    return {
        "history_records": len(histories),
        "latest_requests": len(requests),
        "run_manifests": len(runs),
        "unique_objects": len(objects),
        "status": "verified",
    }
