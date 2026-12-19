"""Discover supported Census releases and validate variable metadata.

The catalog supplies availability. Dataset URLs are constructed from supported
identifiers rather than copied from remote catalog URLs. This module does not
make network requests or assume that a release exists because its year passed.
"""

from __future__ import annotations

import json
import re
from typing import Any

from census_etl.errors import ConfigurationError, ValidationError

CATALOG_URL = "https://api.census.gov/data.json"
SUPPORTED_DATASETS = (
    "acs/acs1",
    "acs/acs5",
    "dec/sf1",
    "dec/dhc",
    "dec/pl",
)

# These are initial observations, not a historical harmonization crosswalk.
ACS_DEFAULT_VARIABLES = (
    "B01003_001E",
    "B11001_001E",
    "B19013_001E",
    "B19001_001E",
    "B01001_001E",
    "B01002_001E",
    "B15003_001E",
    "B15003_022E",
    "B25001_001E",
    "B25002_002E",
    "B25003_002E",
    "B25064_001E",
    "B25077_001E",
)
DEFAULT_VARIABLES = {
    "acs/acs1": ACS_DEFAULT_VARIABLES,
    "acs/acs5": ACS_DEFAULT_VARIABLES,
    "dec/sf1": ("P001001", "H001001"),
    "dec/dhc": ("P1_001N", "H1_001N"),
    "dec/pl": ("P1_001N", "H1_001N"),
}
_ACS_ESTIMATE = re.compile(r"^[BC][0-9]{5}[A-Z]?_[0-9]{3}E$")
_ACS_MARGIN = re.compile(r"^[BC][0-9]{5}[A-Z]?_[0-9]{3}M$")
_DECENNIAL_COUNT = re.compile(r"^[PH][0-9]+[A-Z]?_[0-9]{3}N$")
_B15003_FIRST_YEAR = {"acs/acs1": 2008, "acs/acs5": 2012}


def default_variables(dataset: str, year: int) -> list[str]:
    """Return representative observations with the release's naming convention.

    Args:
        dataset: Supported product identifier.
        year: Discovered release vintage.

    Returns:
        Initial variable names suitable for that product and vintage. Before
        B15003 was available, education selections use B15002's total and
        separate male/female bachelor's-degree counts. These are source
        observations, not a harmonized or summed measure. The 2000
        redistricting file has a population-only default.

    Raises:
        ConfigurationError: The product is not supported.
    """
    if dataset not in DEFAULT_VARIABLES:
        raise ConfigurationError(f"Unsupported dataset: {dataset}.")
    if dataset == "dec/pl" and year == 2000:
        return ["PL001001"]
    if dataset == "dec/pl" and year == 2010:
        return ["P001001", "H001001"]
    if dataset in _B15003_FIRST_YEAR and year < _B15003_FIRST_YEAR[dataset]:
        replacements = {
            "B15003_001E": ["B15002_001E"],
            "B15003_022E": ["B15002_015E", "B15002_032E"],
        }
        return [
            replacement
            for variable in DEFAULT_VARIABLES[dataset]
            for replacement in replacements.get(variable, [variable])
        ]
    return list(DEFAULT_VARIABLES[dataset])


def _decode_object(body: bytes, description: str) -> dict[str, Any]:
    """Decode one JSON object without including remote content in errors.

    Args:
        body: Original UTF-8 response body.
        description: Public description used in validation errors.

    Returns:
        The decoded JSON object.

    Raises:
        ValidationError: The body is not a UTF-8 JSON object.
    """
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValidationError(f"{description} is not valid JSON.") from exc
    if not isinstance(payload, dict):
        raise ValidationError(f"{description} must be a JSON object.")
    return payload


def parse_catalog(body: bytes) -> list[dict[str, Any]]:
    """Parse available annual releases for the supported dataset families.

    Aggregate products outside the supported scope and time-series products are
    ignored. Supported releases with malformed years are rejected. Repeated
    entries for the same product and year are collapsed deterministically.

    Args:
        body: The original response from the Census discovery catalog.

    Returns:
        Release dictionaries with ``year``, ``dataset``, ``title``, and
        ``base_url`` fields, ordered by dataset and year.

    Raises:
        ValidationError: The catalog structure is invalid or contains no
            supported annual releases.
    """
    payload = _decode_object(body, "Census catalog")
    records = payload.get("dataset")
    if not isinstance(records, list):
        raise ValidationError("Census catalog must contain a dataset list.")
    releases: dict[tuple[str, int], dict[str, Any]] = {}
    for item in records:
        if not isinstance(item, dict):
            raise ValidationError("Census catalog contains a non-object entry.")
        parts = item.get("c_dataset")
        if not isinstance(parts, list) or not all(
            isinstance(part, str) for part in parts
        ):
            continue
        dataset = "/".join(parts)
        if dataset not in SUPPORTED_DATASETS:
            continue
        year = item.get("c_vintage")
        if not isinstance(year, int) or isinstance(year, bool):
            raise ValidationError("A supported Census release has no integer vintage.")
        if not 1900 <= year <= 2199:
            raise ValidationError("A supported Census release has an invalid vintage.")
        title = item.get("title")
        if not isinstance(title, str) or not title.strip():
            title = dataset
        release = {
            "year": year,
            "dataset": dataset,
            "title": title,
            "base_url": f"https://api.census.gov/data/{year}/{dataset}",
        }
        releases.setdefault((dataset, year), release)
    if not releases:
        raise ValidationError("Census catalog contains no supported annual releases.")
    return [releases[key] for key in sorted(releases)]


def available_years(catalog: list[dict[str, Any]], dataset: str) -> list[int]:
    """Return the discovered years for one supported dataset.

    Args:
        catalog: Release records returned by ``parse_catalog``.
        dataset: Supported product identifier, such as ``acs/acs5``.

    Returns:
        Unique available years in ascending order.

    Raises:
        ConfigurationError: The dataset is outside the supported product scope.
    """
    if dataset not in SUPPORTED_DATASETS:
        raise ConfigurationError(f"Unsupported dataset: {dataset}.")
    return sorted({item["year"] for item in catalog if item["dataset"] == dataset})


def find_release(
    catalog: list[dict[str, Any]], dataset: str, year: int
) -> dict[str, Any]:
    """Find an exact product and vintage without substituting another release.

    Args:
        catalog: Release records returned by ``parse_catalog``.
        dataset: Supported product identifier.
        year: Requested reporting-period end year.

    Returns:
        A copy of the matching release record.

    Raises:
        ConfigurationError: The product or year is invalid or unavailable.
    """
    years = available_years(catalog, dataset)
    if not isinstance(year, int) or isinstance(year, bool):
        raise ConfigurationError("Release year must be an integer.")
    for item in catalog:
        if item["dataset"] == dataset and item["year"] == year:
            return dict(item)
    extra = ""
    if dataset == "acs/acs1" and year == 2020:
        extra = " Standard 2020 ACS 1-year estimates were not released."
    found = ", ".join(str(value) for value in years) or "none"
    raise ConfigurationError(
        f"No discovered release for {dataset} in {year}.{extra} "
        f"Available years: {found}."
    )


def resolve_years(
    catalog: list[dict[str, Any]], dataset: str, years: list[int] | str
) -> list[int]:
    """Resolve explicit years, ``latest``, or ``all`` against the catalog.

    ``latest`` and ``all`` are evaluated from the fetched or cached catalog.
    They do not predict releases and are not fixed across subsequent refreshes.

    Args:
        catalog: Release records returned by ``parse_catalog``.
        dataset: Supported product identifier.
        years: Nonempty list of unique integer years, ``latest``, or ``all``.

    Returns:
        Requested available years in ascending order.

    Raises:
        ConfigurationError: The selection is invalid or a year is unavailable.
    """
    found = available_years(catalog, dataset)
    if isinstance(years, str):
        if years not in {"latest", "all"}:
            raise ConfigurationError(
                "Years must be an integer list, 'latest', or 'all'."
            )
        if not found:
            raise ConfigurationError(f"No releases were discovered for {dataset}.")
        return [found[-1]] if years == "latest" else found
    if not isinstance(years, list) or not years:
        raise ConfigurationError("Years must be a nonempty integer list.")
    if any(not isinstance(year, int) or isinstance(year, bool) for year in years):
        raise ConfigurationError("Every release year must be an integer.")
    if len(set(years)) != len(years):
        raise ConfigurationError("Release years must not contain duplicates.")
    for year in years:
        find_release(catalog, dataset, year)
    return sorted(years)


def parse_group(body: bytes) -> dict[str, dict[str, Any]]:
    """Parse a Census group or dataset variable-metadata response.

    Args:
        body: Original JSON body containing a ``variables`` object.

    Returns:
        Variable names mapped to their original metadata dictionaries.

    Raises:
        ValidationError: The response or a variable entry has an invalid shape.
    """
    payload = _decode_object(body, "Census variable metadata")
    variables = payload.get("variables")
    if not isinstance(variables, dict) or not variables:
        raise ValidationError("Census variable metadata must contain variables.")
    if any(
        not isinstance(name, str) or not isinstance(value, dict)
        for name, value in variables.items()
    ):
        raise ValidationError("Census variable metadata contains an invalid entry.")
    return variables


def expand_variables(
    requested: list[str],
    metadata: dict[str, dict[str, Any]],
    include_moe: bool = True,
    include_annotations: bool = True,
) -> tuple[list[str], list[str]]:
    """Validate variables and include published ACS margins and annotations.

    Companion fields are selected from actual release metadata, never assumed
    to exist. An absent companion produces a warning. An explicitly requested
    missing variable is an error. Decennial count variables have no ACS-style
    margin of error. Their published count annotations are included when
    requested.

    Args:
        requested: Ordered, nonempty variable names, excluding geography codes.
        metadata: Combined metadata for the requested variables and groups.
        include_moe: Add a published ``M`` field for an ACS estimate.
        include_annotations: Add published ``EA`` and, when its margin is
            selected, ``MA`` fields.

    Returns:
        A pair containing unique variable names in stable order and explicit
        warnings about missing companion fields.

    Raises:
        ConfigurationError: A requested variable is invalid or unavailable.
    """
    if not requested or any(not isinstance(name, str) for name in requested):
        raise ConfigurationError("Variables must be a nonempty list of names.")
    available = set(metadata)
    for details in metadata.values():
        attributes = details.get("attributes", "")
        if isinstance(attributes, str):
            available.update(
                name.strip()
                for name in attributes.split(",")
                if re.fullmatch(r"[A-Z][A-Z0-9_]*", name.strip())
            )
    missing = [name for name in requested if name not in available]
    if missing:
        raise ConfigurationError(
            "Variables absent from this release: " + ", ".join(missing) + "."
        )
    expanded: list[str] = []
    warnings: list[str] = []
    for name in requested:
        if name not in expanded:
            expanded.append(name)
        if include_annotations and name + "ERR" in available:
            if name + "ERR" not in expanded:
                expanded.append(name + "ERR")
        if _DECENNIAL_COUNT.fullmatch(name):
            if include_annotations:
                companion = name + "A"
                if companion in available:
                    if companion not in expanded:
                        expanded.append(companion)
                else:
                    warnings.append(
                        f"Companion variable {companion} is unavailable in this release."
                    )
            continue
        if _ACS_MARGIN.fullmatch(name):
            if include_annotations:
                companion = name + "A"
                if companion in available:
                    if companion not in expanded:
                        expanded.append(companion)
                else:
                    warning = f"Companion variable {companion} is unavailable in this release."
                    if warning not in warnings:
                        warnings.append(warning)
            continue
        if not _ACS_ESTIMATE.fullmatch(name):
            continue
        stem = name[:-1]
        companions = []
        if include_moe:
            companions.append(stem + "M")
        if include_annotations:
            companions.append(stem + "EA")
            if include_moe or stem + "M" in requested:
                companions.append(stem + "MA")
        for companion in companions:
            if companion in available:
                if companion not in expanded:
                    expanded.append(companion)
            elif (
                f"Companion variable {companion} is unavailable in this release."
                not in warnings
            ):
                warnings.append(
                    f"Companion variable {companion} is unavailable in this release."
                )
    return expanded, warnings


def variable_group(
    variable: str, dataset: str | None = None, year: int | None = None
) -> str:
    """Infer a detailed-table group from a supported variable identifier.

    ACS and 2020 Decennial names use an underscore delimiter. Summary File 1
    names use a table identifier followed by a three-digit line number. For
    the 2010 Summary File 1 and redistricting releases, zero padding in the
    variable's table prefix is removed from the group identifier.

    Args:
        variable: A detailed-table variable, such as ``B01003_001E`` or
            ``P001001``.
        dataset: Optional product identifier for legacy group conventions.
        year: Optional release vintage for legacy group conventions.

    Returns:
        The group identifier used by ``groups/<group>.json``.

    Raises:
        ConfigurationError: The identifier has no supported group form.
    """
    if re.fullmatch(r"[A-Z][A-Z0-9]*_[0-9]{3}(?:E|M|EA|MA|N|NA)", variable):
        return variable.split("_", 1)[0]
    if re.fullmatch(r"[PH](?:CT|L)?[0-9]{3}[A-Z]?[0-9]{3}(?:ERR)?", variable):
        plain = variable.removesuffix("ERR")
        group = plain[:-3]
        if dataset in {"dec/sf1", "dec/pl"} and year == 2010:
            group = re.sub(r"([0-9]+)", lambda match: str(int(match[0])), group)
        return group
    raise ConfigurationError(f"Cannot infer a detailed-table group for {variable}.")
