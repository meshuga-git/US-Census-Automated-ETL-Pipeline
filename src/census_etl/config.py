"""Load strict, portable acquisition configuration from TOML files."""

from __future__ import annotations

import math
import re
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from census_etl.errors import ConfigurationError

SUPPORTED_DATASETS = {"acs/acs5", "acs/acs1", "dec/sf1", "dec/dhc", "dec/pl"}
GEOGRAPHY_WIDTHS = {"place": 5, "county": 3, "state": 2, "county subdivision": 5}


@dataclass(frozen=True)
class Geography:
    """Define a Census geography without losing leading zeroes.

    Attributes:
        level: Census predicate name, such as ``place``.
        state: Two-digit state FIPS code.
        code: Geography code of the correct width, or ``*``.
        name: User label for logs; the Census response remains authoritative.
        county: Three-digit parent county for county subdivisions.
    """

    level: str
    state: str
    code: str
    name: str = ""
    county: str | None = None

    def predicates(self) -> dict[str, str]:
        """Return API predicates that preserve the configured FIPS strings."""
        result = {"for": f"{self.level}:{self.code}"}
        if self.level != "state":
            result["in"] = f"state:{self.state}"
            if self.county is not None:
                result["in"] += f" county:{self.county}"
        return result


@dataclass(frozen=True)
class Dataset:
    """Describe one product and its requested source variables.

    Attributes:
        dataset: Exact Census product path.
        years: Explicit release years, ``latest``, or ``all``.
        variables: Explicit Census variable names.
        groups: Full table groups to expand from release metadata.
        include_moe: Add available ACS margins of error.
        include_annotations: Add available ACS estimate and MOE annotations.
    """

    dataset: str
    years: tuple[int, ...] | str
    variables: tuple[str, ...]
    groups: tuple[str, ...] = ()
    include_moe: bool = True
    include_annotations: bool = True


@dataclass(frozen=True)
class BulkFile:
    """Describe an authorized bulk file whose original bytes are preserved.

    Attributes:
        name: Short source label.
        url: HTTPS file URL on ``www2.census.gov``.
        sha256: Optional expected content hash.
        reporting_period: User-supplied source period label.
        format: Auto-detected ACS table, explicit ACS table, or raw-only source.
        variables: API-style estimate fields to retain from the bulk table.
        geography_labels_url: Optional official geography-name sidecar URL.
    """

    name: str
    url: str
    sha256: str | None = None
    reporting_period: str = ""
    format: str = "auto"
    variables: tuple[str, ...] = ()
    geography_labels_url: str | None = None


@dataclass(frozen=True)
class Settings:
    """Hold validated application settings.

    Attributes:
        config_path: Absolute source configuration path.
        project_name: Human-readable project identifier.
        output_dir: Absolute archive directory.
        datasets: API source selections.
        geographies: Geographic predicates shared by API sources.
        bulk_files: Explicit official bulk files.
        key_env: Environment variable containing the client's API key.
        timeout_seconds: Timeout for each HTTP operation.
        max_attempts: Maximum attempts per HTTP request, including the first.
        backoff_seconds: Initial retry delay.
        max_response_bytes: Per-response memory and download bound.
        max_data_requests: Upper bound for planned statistical queries.
        allow_empty: Accept empty API responses with a recorded warning.
        max_observations: Maximum normalized observations before publication.
        allow_empty_snapshot: Permit an explicitly empty analytical snapshot.
    """

    config_path: Path
    project_name: str
    output_dir: Path
    datasets: tuple[Dataset, ...]
    geographies: tuple[Geography, ...]
    bulk_files: tuple[BulkFile, ...]
    key_env: str = "CENSUS_API_KEY"
    timeout_seconds: float = 30.0
    max_attempts: int = 3
    backoff_seconds: float = 1.0
    max_response_bytes: int = 64 * 1024 * 1024
    max_data_requests: int = 1000
    allow_empty: bool = False
    max_observations: int = 1000000
    allow_empty_snapshot: bool = False

    def public_dict(self) -> dict[str, Any]:
        """Return a JSON-compatible snapshot containing no authentication value."""
        result = asdict(self)
        result["config_path"] = str(self.config_path)
        result["output_dir"] = str(self.output_dir)
        return result


def _table(value: Any, allowed: set[str], location: str) -> dict[str, Any]:
    """Validate a table and reject unknown options."""
    if not isinstance(value, dict):
        raise ConfigurationError(f"{location} must be a TOML table.")
    unknown = set(value) - allowed
    if unknown:
        raise ConfigurationError(
            f"Unknown option in {location}: {', '.join(sorted(unknown))}."
        )
    return value


def _text(value: Any, location: str, *, empty: bool = False) -> str:
    """Require a plain string without control characters."""
    if not isinstance(value, str) or (not empty and not value.strip()):
        raise ConfigurationError(f"{location} must be a quoted, nonempty string.")
    if any(ord(char) < 32 for char in value):
        raise ConfigurationError(f"{location} must not contain control characters.")
    return value


def _number(
    value: Any, location: str, low: float, high: float, *, integer: bool = False
):
    """Require a finite number within inclusive limits."""
    expected = (int,) if integer else (int, float)
    if (
        type(value) not in expected
        or not low <= value <= high
        or not math.isfinite(value)
    ):
        kind = "integer" if integer else "number"
        raise ConfigurationError(
            f"{location} must be a {kind} from {low:g} to {high:g}."
        )
    return value


def _boolean(value: Any, location: str) -> bool:
    """Require a TOML Boolean instead of accepting truthy strings."""
    if type(value) is not bool:
        raise ConfigurationError(f"{location} must be true or false.")
    return value


def _list(value: Any, location: str) -> list:
    """Require a TOML array."""
    if not isinstance(value, list):
        raise ConfigurationError(f"{location} must be an array.")
    return value


def _codes(value: Any, width: int, location: str, *, wildcard: bool = False) -> str:
    """Require exact-width ASCII FIPS strings to preserve zeroes."""
    value = _text(value, location)
    if wildcard and value == "*":
        return value
    if not re.fullmatch(rf"[0-9]{{{width}}}", value):
        raise ConfigurationError(f"{location} must contain {width} digits in quotes.")
    return value


def _geography(item: dict[str, Any]) -> Geography:
    """Parse one geography with its required parent identifiers."""
    item = _table(item, {"level", "state", "code", "name", "county"}, "geographies")
    level = item.get("level", "place")
    if not isinstance(level, str) or level not in GEOGRAPHY_WIDTHS:
        raise ConfigurationError(
            f"Supported geography levels: {', '.join(GEOGRAPHY_WIDTHS)}."
        )
    state = _codes(item.get("state"), 2, "geographies.state")
    code = _codes(
        item.get("code", state if level == "state" else None),
        GEOGRAPHY_WIDTHS[level],
        "geographies.code",
        wildcard=level != "state",
    )
    if level == "state" and code != state:
        raise ConfigurationError("For a state geography, code must equal state.")
    county = item.get("county")
    if level == "county subdivision":
        county = _codes(county, 3, "geographies.county")
    elif county is not None:
        raise ConfigurationError("Specify county only for a county subdivision.")
    return Geography(
        level, state, code, _text(item.get("name", ""), "name", empty=True), county
    )


def _dataset(item: dict[str, Any]) -> Dataset:
    """Parse a product, release selection, and variable list."""
    item = _table(
        item,
        {
            "dataset",
            "years",
            "variables",
            "groups",
            "include_moe",
            "include_annotations",
        },
        "datasets",
    )
    dataset = item.get("dataset")
    if not isinstance(dataset, str) or dataset not in SUPPORTED_DATASETS:
        raise ConfigurationError(
            f"Supported datasets: {', '.join(sorted(SUPPORTED_DATASETS))}."
        )
    years = item.get("years", "latest")
    if isinstance(years, str):
        if years not in {"latest", "all"}:
            raise ConfigurationError(
                'datasets.years must be an integer array, "latest", or "all".'
            )
    else:
        years = _list(years, "datasets.years")
        if not years or len(years) != len(set(map(str, years))):
            raise ConfigurationError(
                "datasets.years must be nonempty and contain no duplicates."
            )
        years = tuple(
            sorted(_number(y, "year", 1990, 2100, integer=True) for y in years)
        )
    groups = _list(item.get("groups", []), "datasets.groups")
    variables = _list(item.get("variables", []), "datasets.variables")
    for field, values in (("variables", variables), ("groups", groups)):
        for value in values:
            if not isinstance(value, str) or not re.fullmatch(
                r"[A-Za-z][A-Za-z0-9_]*", value
            ):
                raise ConfigurationError(
                    f"datasets.{field} contains an invalid identifier."
                )
        if len(values) != len(set(values)):
            raise ConfigurationError(
                f"datasets.{field} contains duplicate identifiers."
            )
    if not variables and not groups and ("variables" in item or "groups" in item):
        raise ConfigurationError("Each dataset must select variables or groups.")
    return Dataset(
        dataset,
        years,
        tuple(variables),
        tuple(groups),
        _boolean(item.get("include_moe", True), "include_moe"),
        _boolean(item.get("include_annotations", True), "include_annotations"),
    )


def _bulk(item: dict[str, Any]) -> BulkFile:
    """Parse a single explicit official bulk file URL."""
    item = _table(
        item,
        {
            "name",
            "url",
            "sha256",
            "reporting_period",
            "format",
            "variables",
            "geography_labels_url",
        },
        "bulk_files",
    )
    url = _text(item.get("url"), "bulk_files.url")
    try:
        parts = urlsplit(url)
    except ValueError:
        raise ConfigurationError(
            "bulk_files.url must be a valid official HTTPS URL."
        ) from None
    if (
        any(char.isspace() or ord(char) > 127 for char in url)
        or parts.scheme != "https"
        or parts.netloc != "www2.census.gov"
        or not parts.path
        or parts.path.endswith("/")
        or parts.query
        or parts.fragment
    ):
        raise ConfigurationError(
            "Bulk URLs must name an HTTPS file on www2.census.gov without query parameters."
        )
    checksum = item.get("sha256")
    if checksum is not None and (
        not isinstance(checksum, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", checksum)
    ):
        raise ConfigurationError(
            "bulk_files.sha256 must be a 64-digit hexadecimal hash."
        )
    format_name = item.get("format", "auto")
    if not isinstance(format_name, str) or format_name not in {
        "auto",
        "acs_table",
        "raw",
    }:
        raise ConfigurationError("bulk_files.format must be auto, acs_table, or raw.")
    variables = _list(item.get("variables", []), "bulk_files.variables")
    if any(
        not isinstance(value, str)
        or not re.fullmatch(r"[BC][0-9]{5}[A-Z]?_[0-9]{3}E", value)
        for value in variables
    ):
        raise ConfigurationError(
            "Bulk variables must be ACS estimate identifiers such as B01003_001E."
        )
    if len(set(variables)) != len(variables):
        raise ConfigurationError(
            "Bulk variable selections must not contain duplicates."
        )
    labels_url = item.get("geography_labels_url")
    if labels_url is not None:
        labels_url = _bulk({"url": labels_url, "format": "raw"}).url
    return BulkFile(
        _text(item.get("name", Path(parts.path).name), "bulk_files.name"),
        url,
        checksum.lower() if checksum else None,
        _text(
            item.get("reporting_period", ""), "bulk_files.reporting_period", empty=True
        ),
        format_name,
        tuple(variables),
        labels_url,
    )


def load_config(path: str | Path) -> Settings:
    """Read and validate a configuration without making network requests.

    Args:
        path: TOML file path. Relative outputs resolve beside this file.

    Returns:
        Validated immutable settings.

    Raises:
        ConfigurationError: The file cannot be read or an option is invalid.
    """
    path = Path(path).expanduser().resolve()
    try:
        with path.open("rb") as stream:
            data = tomllib.load(stream)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigurationError(
            f"Cannot read configuration {path.name}: {exc}"
        ) from None
    data = _table(
        data,
        {
            "schema_version",
            "project",
            "api",
            "acquisition",
            "datasets",
            "geographies",
            "bulk_files",
            "processing",
        },
        "root",
    )
    if type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ConfigurationError("schema_version must be 1.")
    project = _table(data.get("project", {}), {"name", "output_dir"}, "project")
    api = _table(
        data.get("api", {}),
        {
            "key_env",
            "timeout_seconds",
            "max_attempts",
            "backoff_seconds",
            "max_response_bytes",
        },
        "api",
    )
    acquisition = _table(
        data.get("acquisition", {}), {"max_data_requests", "allow_empty"}, "acquisition"
    )
    processing = _table(
        data.get("processing", {}),
        {"max_observations", "allow_empty_snapshot"},
        "processing",
    )
    datasets = tuple(_dataset(d) for d in _list(data.get("datasets", []), "datasets"))
    geographies = tuple(
        _geography(g) for g in _list(data.get("geographies", []), "geographies")
    )
    bulk = tuple(_bulk(b) for b in _list(data.get("bulk_files", []), "bulk_files"))
    if not datasets and not bulk:
        raise ConfigurationError("Configure at least one dataset or bulk file.")
    if datasets and not geographies:
        raise ConfigurationError("Configure at least one geography for API data.")
    if len({d.dataset for d in datasets}) != len(datasets):
        raise ConfigurationError(
            "Configure each dataset once and combine its years and variables."
        )
    signatures = [tuple(g.predicates().items()) for g in geographies]
    if len(set(signatures)) != len(signatures):
        raise ConfigurationError("Duplicate geographic selections are not allowed.")
    if len({b.url for b in bulk}) != len(bulk):
        raise ConfigurationError("Duplicate bulk file URLs are not allowed.")
    output = Path(
        _text(project.get("output_dir", "output"), "project.output_dir")
    ).expanduser()
    if not output.is_absolute():
        output = path.parent / output
    key_env = _text(api.get("key_env", "CENSUS_API_KEY"), "api.key_env")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key_env):
        raise ConfigurationError(
            "api.key_env must be an environment variable name, not a key value."
        )
    return Settings(
        path,
        _text(project.get("name", "municipal-census"), "project.name"),
        output.resolve(),
        datasets,
        geographies,
        bulk,
        key_env,
        float(_number(api.get("timeout_seconds", 30), "timeout_seconds", 1, 300)),
        _number(api.get("max_attempts", 3), "max_attempts", 1, 6, integer=True),
        float(_number(api.get("backoff_seconds", 1), "backoff_seconds", 0, 30)),
        _number(
            api.get("max_response_bytes", 64 * 1024 * 1024),
            "max_response_bytes",
            1024,
            512 * 1024 * 1024,
            integer=True,
        ),
        _number(
            acquisition.get("max_data_requests", 1000),
            "max_data_requests",
            1,
            100000,
            integer=True,
        ),
        _boolean(acquisition.get("allow_empty", False), "allow_empty"),
        _number(
            processing.get("max_observations", 1000000),
            "max_observations",
            1,
            10000000,
            integer=True,
        ),
        _boolean(processing.get("allow_empty_snapshot", False), "allow_empty_snapshot"),
    )


def default_config() -> str:
    """Return a small reproducible configuration suitable for a first live run."""
    return """# CensusETL M3 configuration. Use quoted FIPS codes to preserve zeroes.
schema_version = 1

[project]
name = "municipal-census"
output_dir = "output"

[api]
# Set this environment variable or use the local interactive menu.
key_env = "CENSUS_API_KEY"
timeout_seconds = 30
max_attempts = 3
backoff_seconds = 1
max_response_bytes = 67108864

[acquisition]
max_data_requests = 1000
allow_empty = false

[[datasets]]
dataset = "acs/acs5"
# This is the release end year: 2023 means the 2019-2023 period.
# Also supported: years = "latest", years = "all", or [2021, 2022, 2023].
years = [2023]
variables = ["B01003_001E", "B11001_001E", "B19013_001E", "B19001_001E",
             "B01001_001E", "B01002_001E", "B15003_001E", "B15003_022E",
             "B25001_001E", "B25002_002E", "B25003_002E", "B25064_001E",
             "B25077_001E"]
include_moe = true
include_annotations = true
# To acquire complete tables, replace variables with groups = ["B01001"].

[[geographies]]
level = "place"
state = "48"
code = "35000"
name = "Houston"

[[geographies]]
level = "place"
state = "06"
code = "44000"
name = "Los Angeles"
"""
