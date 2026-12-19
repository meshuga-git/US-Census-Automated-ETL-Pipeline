"""Identify and read official ACS table-based Summary File resources."""

from __future__ import annotations

import csv
import io
import re
from typing import Any

from census_etl.errors import ValidationError

_TABLE_URL = re.compile(
    r"^https://www2\.census\.gov/programs-surveys/acs/summary_file/"
    r"(?P<year>[0-9]{4})/table-based-SF/data/(?P<period>[15])YRData/"
    r"acsdt(?P=period)y(?P=year)-(?P<table>[bc][0-9]{5}[a-z]?)\.dat$",
    re.IGNORECASE,
)
_GEOGRAPHIES = {
    "010": ("us", 0),
    "040": ("state", 2),
    "050": ("county", 5),
    "060": ("county subdivision", 10),
    "160": ("place", 7),
}


def describe_table(url: str) -> dict[str, Any] | None:
    """Identify a supported official table URL without guessing its period.

    Args:
        url: Credential-free source URL.

    Returns:
        Product, release, table, metadata, and default label URLs, or None for
        a source outside the supported table-based format.
    """
    match = _TABLE_URL.fullmatch(url)
    if not match:
        return None
    year = int(match.group("year"))
    period = match.group("period")
    table = match.group("table").upper()
    dataset = "acs/acs" + period
    return {
        "dataset": dataset,
        "release_year": year,
        "table": table,
        "format": "acs_table",
        "metadata_url": f"https://api.census.gov/data/{year}/{dataset}/groups/{table}.json",
        "labels_url": (
            "https://www2.census.gov/programs-surveys/acs/summary_file/"
            f"{year}/table-based-SF/documentation/Geos{year}{period}YR.txt"
        ),
    }


def delimited_rows(body: bytes) -> tuple[list[str], Any]:
    """Read a strict pipe-delimited table while preserving source strings.

    Args:
        body: Original UTF-8 file bytes; a UTF-8 BOM is accepted.

    Returns:
        The header and an iterator of raw rows.

    Raises:
        ValidationError: The file encoding or header is invalid.
    """
    try:
        text = body.decode("utf-8-sig")
        reader = csv.reader(io.StringIO(text, newline=""), delimiter="|", strict=True)
        header = next(reader)
    except (UnicodeError, StopIteration, csv.Error):
        raise ValidationError(
            "The bulk source is not a valid UTF-8 pipe-delimited table."
        ) from None
    if (
        not header
        or any(not name for name in header)
        or len(header) != len(set(header))
    ):
        raise ValidationError(
            "The bulk source contains empty or duplicate header fields."
        )
    return header, reader


def parse_labels(body: bytes) -> dict[str, str]:
    """Read official geography names keyed by the original Census GEO_ID.

    Args:
        body: Original geography-label file bytes.

    Returns:
        A mapping from GEO_ID to the published name.

    Raises:
        ValidationError: Required fields or geographic labels are inconsistent.
    """
    header, reader = delimited_rows(body)
    if "GEO_ID" not in header or "NAME" not in header:
        raise ValidationError("The geography-label file must contain GEO_ID and NAME.")
    geo_index, name_index = header.index("GEO_ID"), header.index("NAME")
    names = {}
    try:
        for row in reader:
            if not row:
                continue
            if len(row) != len(header):
                raise ValidationError(
                    "A geography-label row has the wrong field count."
                )
            geoid, name = row[geo_index], row[name_index]
            if geoid in names and names[geoid] != name:
                raise ValidationError("A geography has conflicting published names.")
            names[geoid] = name
    except csv.Error:
        raise ValidationError(
            "The geography-label file contains malformed CSV quoting."
        ) from None
    return names


def geography_from_geoid(value: str, name: str | None = None) -> dict[str, Any] | None:
    """Parse an unmodified total-component geography supported by the bulk adapter.

    Args:
        value: Full Census GEO_ID, such as ``1600000US0644000``.
        name: Published geographic label when available.

    Returns:
        A geographic selection dictionary, or None for an unsupported summary
        level or geographic component. Malformed supported identifiers fail.

    Raises:
        ValidationError: A supported GEO_ID has an invalid length or code.
    """
    if not isinstance(value, str):
        raise ValidationError("A bulk GEO_ID must be an original string.")
    match = re.fullmatch(r"([0-9]{3})([0-9A-Z]{4})US([0-9A-Z]*)", value)
    if not match:
        raise ValidationError("A bulk GEO_ID has an invalid Census identifier format.")
    summary, component, code = match.groups()
    if summary not in _GEOGRAPHIES or component != "0000":
        return None
    level, width = _GEOGRAPHIES[summary]
    if (
        len(code) != width
        or (code and not code.isascii())
        or (code and not code.isdigit())
    ):
        raise ValidationError(
            "A bulk GEO_ID has an invalid length for its summary level."
        )
    if level == "us":
        return {
            "level": "us",
            "state": None,
            "code": "1",
            "county": None,
            "name": name,
            "source_geoid": value,
        }
    return {
        "level": level,
        "state": code[:2],
        "code": code[:2]
        if level == "state"
        else code[-3:]
        if level == "county"
        else code[-5:],
        "county": code[2:5] if level == "county subdivision" else None,
        "name": name,
        "source_geoid": value,
    }


def matches_selection(
    geography: dict[str, Any], selections: list[dict[str, Any]]
) -> bool:
    """Return whether a parsed geography belongs to an explicit selection.

    Args:
        geography: Parsed source identifiers.
        selections: M1 geographic selections; empty means all supported total
            component geographies in the table.

    Returns:
        Whether the source row is selected.
    """
    if not selections:
        return True
    return any(
        geography["level"] == item["level"]
        and geography["state"] == item.get("state")
        and (item["code"] == "*" or geography["code"] == item["code"])
        and (item.get("county") is None or geography["county"] == item["county"])
        for item in selections
    )


def api_column(column: str, table: str) -> str:
    """Convert a table-based field name to its exact API-style counterpart.

    Args:
        column: Bulk field such as ``B01003_E001``.
        table: Expected table identifier.

    Returns:
        API field such as ``B01003_001E``.

    Raises:
        ValidationError: A field does not belong to the expected table format.
    """
    match = re.fullmatch(r"([BC][0-9]{5}[A-Z]?)_([EM])([0-9]{3})", column)
    if not match or match.group(1) != table:
        raise ValidationError(f"Unsupported or inconsistent bulk field: {column}.")
    return f"{table}_{match.group(3)}{match.group(2)}"
