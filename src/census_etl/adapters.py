"""Assemble source observations from verified API and ACS bulk artifacts."""

from __future__ import annotations

import csv
import json
import re
from collections import defaultdict
from typing import Any
from urllib.parse import parse_qs, urlsplit

from census_etl.archive import Archive
from census_etl.bulk import (
    api_column,
    delimited_rows,
    describe_table,
    geography_from_geoid,
    matches_selection,
    parse_labels,
)
from census_etl.catalog import parse_group
from census_etl.errors import ValidationError
from census_etl.http import request_id


def source_reference(record: dict[str, Any], **detail: Any) -> dict[str, Any]:
    """Return a credential-free source reference for an analytical observation.

    Args:
        record: Verified raw retrieval record.
        detail: Field and row details identifying the source observation.

    Returns:
        Source provenance suitable for serializing into an observation.
    """
    fields = [
        "request_id",
        "sha256",
        "source_url",
        "fetched_at",
        "object_path",
        "kind",
        "revision",
    ]
    return {**{name: record[name] for name in fields}, **detail}


def _field_role(name: str, dataset: str) -> tuple[str, str]:
    """Map published estimate/count companion fields to their base observation."""
    if dataset.startswith("acs/"):
        match = re.fullmatch(r"([BC][0-9]{5}[A-Z]?_[0-9]{3})(EA|MA|E|M)", name)
        if match:
            return match.group(1) + "E", {
                "E": "raw_estimate",
                "M": "raw_moe",
                "EA": "estimate_annotation",
                "MA": "moe_annotation",
            }[match.group(2)]
    elif dataset.startswith("dec/"):
        modern = r"[PH](?:CT|L)?[0-9]+[A-Z]?_[0-9]{3}"
        legacy = r"[PH](?:CT|L)?[0-9]{3}[A-Z]?[0-9]{3}"
        if re.fullmatch(modern + "NA", name):
            return name[:-1], "estimate_annotation"
        if name.endswith("ERR") and re.fullmatch(legacy, name[:-3]):
            return name[:-3], "estimate_annotation"
        if re.fullmatch(modern + "N|" + legacy, name):
            return name, "raw_estimate"
    raise ValidationError(f"Unsupported statistical source field: {name}.")


def _metadata_index(
    archive: Archive, artifacts: list[dict[str, Any]]
) -> tuple[dict, dict, dict]:
    """Collect published variable definitions and bulk geographic names."""
    metadata, references, labels = {}, {}, {}
    seen = set()
    for artifact in artifacts:
        record = artifact["record"]
        identity = record["request_id"], record["sha256"]
        if identity in seen:
            continue
        seen.add(identity)
        context = record.get("context", {})
        if record["kind"] == "variable_metadata":
            dataset, year = context.get("dataset"), context.get("release_year")
            if not isinstance(dataset, str) or type(year) is not int:
                raise ValidationError(
                    "Variable metadata is missing product or vintage provenance."
                )
            values = parse_group(archive.read(record))
            for variable, detail in values.items():
                if variable in {"NAME", "GEO_ID", "for", "in", "ucgid"}:
                    continue
                key = dataset, year, variable
                if key in metadata and metadata[key] != detail:
                    raise ValidationError(
                        "Conflicting variable definitions were retrieved in one acquisition."
                    )
                metadata[key] = detail
                references.setdefault(key, []).append(
                    source_reference(record, field=variable)
                )
        elif record["kind"] == "bulk_geography_metadata":
            key = context.get("dataset"), context.get("release_year")
            data = parse_labels(archive.read(record))
            if key in labels and labels[key][0] != data:
                raise ValidationError(
                    "Conflicting geography label files were retrieved in one acquisition."
                )
            labels[key] = data, source_reference(record)
    return metadata, references, labels


def _add_field(
    cell: dict[str, Any], role: str, value: Any, reference: dict[str, Any], stats: dict
) -> None:
    """Merge source batches, detecting conflicting or repeated scalar fields."""
    if value is not None and not isinstance(value, str):
        raise ValidationError(
            "Source values must remain strings or null before normalization."
        )
    if role in cell:
        if cell[role] != value:
            raise ValidationError(
                "Conflicting duplicate source observations were found across requests."
            )
        stats["repeated_source_fields"] += 1
    cell[role] = value
    if role == "raw_estimate":
        cell["estimate_present"] = True
    if role == "raw_moe":
        cell["moe_present"] = True
    cell["source_refs"].append(reference)


def _merge_geography(existing: dict[str, Any], incoming: dict[str, Any]) -> None:
    """Merge optional geographic labels without hiding conflicting identities."""
    for field, value in incoming.items():
        prior = existing.get(field)
        if prior is None:
            existing[field] = value
        elif value is None:
            continue
        elif field == "source_geoid":
            if not prior:
                existing[field] = value
            elif value and re.sub(r"^([0-9]{3})00US", r"\g<1>0000US", prior) != re.sub(
                r"^([0-9]{3})00US", r"\g<1>0000US", value
            ):
                raise ValidationError(
                    "Geographic identifiers differ between API batches."
                )
        elif prior != value:
            raise ValidationError(
                "Geographic labels or identifiers differ between API batches."
            )


def _api_cells(
    archive: Archive,
    record: dict[str, Any],
    cells: dict,
    stats: dict,
    max_observations: int,
) -> set[tuple]:
    """Merge one API batch into its source observations."""
    context = record["context"]
    dataset, year = context.get("dataset"), context.get("release_year")
    if not isinstance(dataset, str) or type(year) is not int:
        raise ValidationError("API data is missing product or release provenance.")
    if not record["source_url"].startswith(
        f"https://api.census.gov/data/{year}/{dataset}?"
    ):
        raise ValidationError("API source URL and product/vintage provenance disagree.")
    body = archive.read(record)
    try:
        payload = json.loads(body) if body.strip() else []
    except (ValueError, UnicodeError):
        raise ValidationError("An archived API response is not valid JSON.") from None
    if not isinstance(payload, list):
        raise ValidationError("An archived API response must contain rows.")
    if not payload:
        stats["empty_source_responses"] += 1
        return set()
    headers = payload[0]
    if (
        not isinstance(headers, list)
        or not headers
        or any(not isinstance(name, str) for name in headers)
        or len(headers) != len(set(headers))
    ):
        raise ValidationError("An API response has an invalid or duplicate header.")
    selection = context.get("geography", {})
    if not isinstance(selection, dict):
        raise ValidationError("An API response has invalid geographic provenance.")
    level = selection.get("level")
    if not isinstance(level, str) or level not in {
        "place",
        "state",
        "county",
        "county subdivision",
    }:
        raise ValidationError("An API response has unsupported geographic provenance.")
    query = parse_qs(urlsplit(record["source_url"]).query)
    requested = query.get("get", [])
    if (
        len(requested) != 1
        or not requested[0]
        or not set(requested[0].split(",")).issubset(headers)
    ):
        raise ValidationError(
            "An API response is missing requested fields from its source URL."
        )
    if query.get("for") != [f"{level}:{selection.get('code')}"]:
        raise ValidationError(
            "The API request and current geographic selection disagree."
        )
    parent = f"state:{selection.get('state')}"
    if selection.get("county") is not None:
        parent += f" county:{selection['county']}"
    if level != "state" and query.get("in") != [parent]:
        raise ValidationError(
            "The API request and current geographic parent selection disagree."
        )
    geographic_fields = {
        "state",
        "county",
        "place",
        "county subdivision",
        "NAME",
        "GEO_ID",
    }
    seen_geographies = set()
    for number, row in enumerate(payload[1:], 2):
        if not isinstance(row, list) or len(row) != len(headers):
            raise ValidationError("An archived API row has an incorrect field count.")
        values = dict(zip(headers, row))
        if any(value is not None and not isinstance(value, str) for value in row):
            raise ValidationError("API source values must remain strings or null.")
        if "state" not in values or level not in values:
            raise ValidationError(
                "An archived API response is missing geographic identifiers."
            )
        geography = {
            "level": level,
            "state": values["state"],
            "code": values[level],
            "county": values.get("county") if level == "county subdivision" else None,
            "name": values.get("NAME"),
            "source_geoid": values.get("GEO_ID"),
        }
        if not matches_selection(geography, [selection]):
            raise ValidationError(
                "An API source row falls outside the current geographic selection."
            )
        geo_key = level, geography["state"], geography["county"], geography["code"]
        if geo_key in seen_geographies:
            raise ValidationError("An API source contains duplicate geographic rows.")
        seen_geographies.add(geo_key)
        stats["api_source_rows"] += 1
        for name, value in values.items():
            if name in geographic_fields:
                continue
            variable, role = _field_role(name, dataset)
            key = dataset, year, geo_key, variable
            if key not in cells:
                if len(cells) >= max_observations:
                    raise ValidationError(
                        "The normalized selection exceeds processing.max_observations."
                    )
                cells[key] = {
                    "dataset": dataset,
                    "release_year": year,
                    "geography": geography.copy(),
                    "variable_id": variable,
                    "estimate_present": False,
                    "moe_present": False,
                    "source_refs": [],
                }
            _merge_geography(cells[key]["geography"], geography)
            _add_field(
                cells[key],
                role,
                value,
                source_reference(record, row_number=number, field=name),
                stats,
            )
    if len(payload) == 1:
        stats["empty_source_responses"] += 1
    return seen_geographies


def _bulk_cells(
    archive: Archive,
    record: dict[str, Any],
    selections: list[dict],
    metadata: dict,
    labels: dict,
    stats: dict,
    max_observations: int,
) -> list[dict[str, Any]]:
    """Read selected source cells from an official ACS table-based data file."""
    context = record["context"]
    if context.get("format") == "raw":
        archive.read(record)
        stats["raw_only_sources"] += 1
        return []
    description = describe_table(record["source_url"])
    if not description:
        raise ValidationError(
            "No adapter matches this bulk file. Use an ACS table-based .dat file or mark an ancillary file format='raw'."
        )
    dataset, year, table = (
        description[field] for field in ["dataset", "release_year", "table"]
    )
    for field, value in [("dataset", dataset), ("release_year", year)]:
        if field in context and context[field] != value:
            raise ValidationError(
                "Bulk source URL and product/vintage provenance disagree."
            )
    requested = context.get("variables", [])
    if not isinstance(requested, list) or any(
        not isinstance(variable, str) or not variable.startswith(table + "_")
        for variable in requested
    ):
        raise ValidationError("A bulk variable selection belongs to a different table.")
    if len(requested) != len(set(requested)):
        raise ValidationError("A bulk variable selection contains duplicates.")
    header, reader = delimited_rows(archive.read(record))
    if "GEO_ID" not in header:
        raise ValidationError("The ACS table must contain GEO_ID.")
    mapping = {
        name: api_column(name, table)
        for name in header
        if name not in {"GEO_ID", "NAME"}
    }
    grouped_fields = defaultdict(list)
    for name, api_name in mapping.items():
        base, role = _field_role(api_name, dataset)
        grouped_fields[base].append((name, role))
    selected = sorted(
        {field[:-1] + "E" for field in mapping.values() if field.endswith("E")}
    )
    if requested:
        if not set(requested).issubset(selected):
            raise ValidationError(
                "A selected bulk estimate field is missing from the source table."
            )
        selected = list(requested)
    if not selected:
        raise ValidationError("No estimate fields were found in the ACS table.")
    if any((dataset, year, variable) not in metadata for variable in selected):
        raise ValidationError(
            "Bulk variable metadata is absent. Acquire this source with M2 or later before transforming it."
        )
    label_data, label_reference = labels.get((dataset, year), ({}, None))
    found_geographies = set()
    selected_geographies = []
    result = []
    try:
        for number, row in enumerate(reader, 2):
            if not row:
                continue
            if len(row) != len(header):
                raise ValidationError(
                    "An ACS bulk row has an incorrect number of fields."
                )
            values = dict(zip(header, row))
            source_geoid = values["GEO_ID"]
            name = (
                label_data[source_geoid]
                if source_geoid in label_data
                else values.get("NAME")
            )
            geography = geography_from_geoid(source_geoid, name)
            if geography is None:
                stats["unsupported_bulk_geographies"] += 1
                continue
            if not matches_selection(geography, selections):
                stats["filtered_bulk_geographies"] += 1
                continue
            if source_geoid in found_geographies:
                raise ValidationError(
                    "An ACS bulk file contains duplicate selected geographic rows."
                )
            found_geographies.add(source_geoid)
            selected_geographies.append(geography)
            stats["bulk_source_rows_selected"] += 1
            for variable in selected:
                if len(result) >= max_observations:
                    raise ValidationError(
                        "The normalized selection exceeds processing.max_observations."
                    )
                cell = {
                    "dataset": dataset,
                    "release_year": year,
                    "geography": geography,
                    "variable_id": variable,
                    "estimate_present": False,
                    "moe_present": False,
                    "source_refs": [],
                }
                if label_reference:
                    cell["source_refs"].append(label_reference)
                for name, role in grouped_fields[variable]:
                    _add_field(
                        cell,
                        role,
                        values[name],
                        source_reference(record, row_number=number, field=name),
                        stats,
                    )
                result.append(cell)
    except csv.Error:
        raise ValidationError("The ACS bulk file contains malformed quoting.") from None
    for selection in selections:
        if not any(
            matches_selection(geography, [selection])
            for geography in selected_geographies
        ):
            raise ValidationError(
                "A configured geographic selection is absent from the bulk table "
                f"{dataset}/{year}/{table}: "
                + ", ".join(
                    f"{field}={selection.get(field)!r}"
                    for field in ("level", "state", "code", "county")
                )
                + "."
            )
    return result


def assemble_cells(
    archive: Archive, manifest: dict[str, Any]
) -> tuple[list[dict], dict[str, Any]]:
    """Assemble observations using only a complete acquisition's accepted data.

    Args:
        archive: Raw archive used by the acquisition.
        manifest: A complete supported acquisition manifest.

    Returns:
        Source cell dictionaries and detailed adapter counts.

    Raises:
        ValidationError: Acquisition provenance, metadata, or source data is
            incomplete, inconsistent, malformed, or unsupported.
    """
    if (
        not isinstance(manifest, dict)
        or manifest.get("status") != "complete"
        or manifest.get("mode") != "fetch"
        or manifest.get("errors")
    ):
        raise ValidationError(
            "Only a complete acquisition can be published. Resolve partial or failed requests first."
        )
    artifacts = manifest.get("artifacts")
    results = manifest.get("results")
    if not isinstance(artifacts, list) or not isinstance(results, list):
        raise ValidationError("The acquisition manifest has no accepted source list.")
    configuration = manifest.get("configuration")
    if not isinstance(configuration, dict):
        raise ValidationError(
            "The acquisition manifest has no valid configuration snapshot."
        )
    max_observations = configuration.get("max_observations", 1000000)
    if type(max_observations) is not int or max_observations < 1:
        raise ValidationError("processing.max_observations must be a positive integer.")
    selections = configuration.get("geographies", [])
    if not isinstance(selections, list) or any(
        not isinstance(item, dict) for item in selections
    ):
        raise ValidationError("The geographic selection must be an array of objects.")
    counts = [
        manifest.get("planned_data_requests", 0),
        manifest.get("planned_bulk_files", 0),
    ]
    if any(type(count) is not int or count < 0 for count in counts) or len(
        results
    ) != sum(counts):
        raise ValidationError(
            "The acquisition results do not cover the complete planned selection."
        )
    evidence = manifest.get("evidence_type")
    if not isinstance(evidence, str) or evidence not in {"live", "synthetic"}:
        raise ValidationError(
            "The acquisition must identify live or synthetic evidence."
        )
    effective_artifacts = []
    records = {}
    for artifact in artifacts:
        if not isinstance(artifact, dict) or not isinstance(
            artifact.get("record"), dict
        ):
            raise ValidationError(
                "The acquisition contains an invalid raw artifact reference."
            )
        record = artifact["record"]
        original_context = record.get("context")
        if (
            not isinstance(original_context, dict)
            or original_context.get("evidence_type") != evidence
        ):
            raise ValidationError(
                "Acquisition artifacts mix synthetic and official source evidence."
            )
        selection_context = artifact.get("selection_context", {})
        if not isinstance(selection_context, dict):
            raise ValidationError(
                "A current acquisition selection context must be an object."
            )
        if selection_context.get("evidence_type", evidence) != evidence:
            raise ValidationError(
                "A current selection cannot override its source evidence type."
            )
        effective = {**record, "context": {**original_context, **selection_context}}
        effective_artifacts.append({**artifact, "record": effective})
        try:
            identity = record["request_id"], record["sha256"]
            previous = records.get(identity)
        except (KeyError, TypeError):
            raise ValidationError(
                "An artifact has an invalid request or content identity."
            ) from None
        if previous is not None and (
            previous["context"] != effective["context"]
            or previous["kind"] != effective["kind"]
        ):
            raise ValidationError(
                "An acquisition repeats one raw source with conflicting context."
            )
        records[identity] = effective
    metadata, meta_refs, labels = _metadata_index(archive, effective_artifacts)
    plan = manifest.get("plan")
    if plan is not None:
        if not isinstance(plan, list) or len(plan) != sum(counts):
            raise ValidationError(
                "The acquisition plan does not match its declared request count."
            )
        try:
            planned = {request_id(item["url"], item.get("params", {})) for item in plan}
            acquired = {item["request_id"] for item in results}
        except (KeyError, TypeError, AttributeError):
            raise ValidationError(
                "The acquisition plan has an invalid request identity."
            ) from None
        if acquired != planned:
            raise ValidationError(
                "The acquired sources do not cover the complete request plan."
            )
    stats = defaultdict(int)
    api_cells, bulk_cells = {}, []
    batch_geographies = {}
    seen = set()
    for result in results:
        if not isinstance(result, dict):
            raise ValidationError("An acquisition result must be an object.")
        identity = result.get("request_id"), result.get("sha256")
        if result.get("status") != "acquired" or identity not in records:
            raise ValidationError(
                "An accepted source has no matching raw provenance record."
            )
        if identity in seen:
            raise ValidationError(
                "The acquisition manifest contains a duplicated result."
            )
        seen.add(identity)
        record = records[identity]
        if record["kind"] != result.get("kind"):
            raise ValidationError(
                "The source kind does not match its acquisition result."
            )
        if record["kind"] == "data":
            found = _api_cells(
                archive, record, api_cells, stats, max_observations - len(bulk_cells)
            )
            context = record["context"]
            key = (
                context["dataset"],
                context["release_year"],
                json.dumps(context["geography"], sort_keys=True),
            )
            if key in batch_geographies and batch_geographies[key] != found:
                raise ValidationError(
                    "Geographies differ between API batches for one selection."
                )
            batch_geographies[key] = found
            if not found and not configuration.get("allow_empty", False):
                raise ValidationError(
                    "An empty API response requires acquisition.allow_empty=true."
                )
        elif record["kind"] == "bulk":
            bulk_cells.extend(
                _bulk_cells(
                    archive,
                    record,
                    selections,
                    metadata,
                    labels,
                    stats,
                    max_observations - len(api_cells) - len(bulk_cells),
                )
            )
        else:
            raise ValidationError("A non-data artifact was reported as acquired data.")
        if len(api_cells) + len(bulk_cells) > max_observations:
            raise ValidationError(
                "The normalized selection exceeds processing.max_observations."
            )
    cells = list(api_cells.values()) + bulk_cells
    for cell in cells:
        key = cell["dataset"], cell["release_year"], cell["variable_id"]
        if key not in metadata:
            raise ValidationError(
                "A selected observation has no published variable metadata."
            )
        cell["metadata"] = metadata[key]
        cell["source_refs"].extend(meta_refs[key])
    return cells, dict(stats)
