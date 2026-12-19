"""Exercise configuration validation through the public loading interface."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from census_etl.config import default_config, load_config
from census_etl.errors import ConfigurationError

BASE_CONFIG = """schema_version = 1

[project]
name = "independent-validation"
output_dir = "output"

[api]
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
years = [2023]
variables = ["B01003_001E"]
include_moe = true
include_annotations = true

[[geographies]]
level = "place"
state = "06"
code = "00562"
name = "Example place"
"""


def _write_config(directory: Path, content: str = BASE_CONFIG) -> Path:
    """Write a configuration to a temporary test directory."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "config.toml"
    path.write_text(content, encoding="utf-8")
    return path


def test_fips_preserves_zeroes_and_uses_config_relative_output(tmp_path, monkeypatch):
    """Resolve paths beside the config and preserve geographic identifiers."""
    configuration_directory = tmp_path / "a directory with spaces"
    path = _write_config(configuration_directory)
    monkeypatch.chdir(tmp_path)

    settings = load_config(path)

    assert settings.config_path == path.resolve()
    assert settings.output_dir == configuration_directory / "output"
    assert settings.geographies[0].state == "06"
    assert settings.geographies[0].code == "00562"
    assert settings.geographies[0].predicates() == {
        "for": "place:00562",
        "in": "state:06",
    }


def test_public_snapshot_does_not_read_environment_key(tmp_path, monkeypatch):
    """Retain only the name of the key variable in a configuration snapshot."""
    secret = "a-secret-that-must-not-be-in-a-snapshot"
    monkeypatch.setenv("CENSUS_API_KEY", secret)
    settings = load_config(_write_config(tmp_path))

    snapshot = json.dumps(settings.public_dict())

    assert "CENSUS_API_KEY" in snapshot
    assert secret not in snapshot


def test_absolute_output_directory_is_not_rebased(tmp_path):
    """Respect an absolute configured output directory."""
    output = tmp_path / "independent-archive"
    literal = json.dumps(str(output))
    config = BASE_CONFIG.replace('output_dir = "output"', f"output_dir = {literal}")

    assert load_config(_write_config(tmp_path, config)).output_dir == output.resolve()


def test_default_configuration_is_loadable(tmp_path):
    """Keep the generated starter configuration consistent with the loader."""
    settings = load_config(_write_config(tmp_path, default_config()))

    assert settings.datasets
    assert settings.geographies
    assert settings.key_env == "CENSUS_API_KEY"


@pytest.mark.parametrize(
    ("original", "replacement"),
    [
        ('state = "06"', "state = 6"),
        ('state = "06"', 'state = "6"'),
        ('state = "06"', 'state = "006"'),
        ('state = "06"', 'state = "٠٦"'),
        ('state = "06"', 'state = "*"'),
        ('state = "06"', 'state = " 06"'),
        ('code = "00562"', "code = 562"),
        ('code = "00562"', 'code = "562"'),
        ('code = "00562"', 'code = "000562"'),
        ('code = "00562"', 'code = "00A62"'),
        ('code = "00562"', 'code = "0056٢"'),
        ('level = "place"', 'level = "zip"'),
        ('level = "place"', "level = true"),
        ('code = "00562"', 'code = "00562"\ncounty = "001"'),
    ],
)
def test_rejects_invalid_geography_identifiers(tmp_path, original, replacement):
    """Reject geography input that would lose identity or form a bad predicate."""
    config = BASE_CONFIG.replace(original, replacement)

    with pytest.raises(ConfigurationError):
        load_config(_write_config(tmp_path, config))


@pytest.mark.parametrize(
    ("geography", "expected"),
    [
        (
            'level = "place"\nstate = "06"\ncode = "*"',
            {"for": "place:*", "in": "state:06"},
        ),
        (
            'level = "county"\nstate = "06"\ncode = "001"',
            {"for": "county:001", "in": "state:06"},
        ),
        (
            'level = "state"\nstate = "06"',
            {"for": "state:06"},
        ),
        (
            'level = "county subdivision"\nstate = "09"\ncounty = "001"\ncode = "00010"',
            {"for": "county subdivision:00010", "in": "state:09 county:001"},
        ),
    ],
)
def test_supported_geography_predicates(tmp_path, geography, expected):
    """Produce Census hierarchy predicates for each supported geographic level."""
    config = BASE_CONFIG.split("[[geographies]]")[0] + "[[geographies]]\n" + geography

    assert (
        load_config(_write_config(tmp_path, config)).geographies[0].predicates()
        == expected
    )


@pytest.mark.parametrize(
    "geography",
    [
        'level = "state"\nstate = "06"\ncode = "48"',
        'level = "county subdivision"\nstate = "09"\ncode = "00010"',
        'level = "county subdivision"\nstate = "09"\ncounty = "1"\ncode = "00010"',
    ],
)
def test_rejects_inconsistent_geography_parents(tmp_path, geography):
    """Require matching state identity and the county for subdivisions."""
    config = BASE_CONFIG.split("[[geographies]]")[0] + "[[geographies]]\n" + geography

    with pytest.raises(ConfigurationError):
        load_config(_write_config(tmp_path, config))


@pytest.mark.parametrize(
    ("year_value", "expected"),
    [
        ("[2023, 2019, 2021]", (2019, 2021, 2023)),
        ('"latest"', "latest"),
        ('"all"', "all"),
    ],
)
def test_supported_year_selection(tmp_path, year_value, expected):
    """Normalize explicit order while retaining dynamic release selectors."""
    config = BASE_CONFIG.replace("years = [2023]", f"years = {year_value}")

    assert load_config(_write_config(tmp_path, config)).datasets[0].years == expected


@pytest.mark.parametrize(
    "year_value",
    [
        "[]",
        "[2023, 2023]",
        '["2023"]',
        "[true]",
        "[2023.0]",
        "[1989]",
        "[2101]",
        '"newest"',
        "2023",
    ],
)
def test_rejects_invalid_year_selection(tmp_path, year_value):
    """Require nonempty unique integers or an explicitly supported selector."""
    config = BASE_CONFIG.replace("years = [2023]", f"years = {year_value}")

    with pytest.raises(ConfigurationError):
        load_config(_write_config(tmp_path, config))


@pytest.mark.parametrize(
    ("original", "replacement"),
    [
        ("schema_version = 1", "schema_version = true"),
        ("schema_version = 1", "schema_version = 2"),
        ("max_attempts = 3", "max_attempts = true"),
        ("max_attempts = 3", "max_attempts = 0"),
        ("max_attempts = 3", "max_attempts = 7"),
        ("max_attempts = 3", "max_attempts = 3.0"),
        ("timeout_seconds = 30", "timeout_seconds = 0"),
        ("timeout_seconds = 30", "timeout_seconds = inf"),
        ("timeout_seconds = 30", "timeout_seconds = nan"),
        ("backoff_seconds = 1", "backoff_seconds = -1"),
        ("max_response_bytes = 67108864", "max_response_bytes = 512"),
        ("max_data_requests = 1000", "max_data_requests = false"),
        ("max_data_requests = 1000", "max_data_requests = 0"),
        ("allow_empty = false", 'allow_empty = "false"'),
        ("include_moe = true", "include_moe = 1"),
        ("include_annotations = true", 'include_annotations = "yes"'),
        ('key_env = "CENSUS_API_KEY"', 'key_env = "key=value"'),
        ('name = "independent-validation"', 'name = ""'),
    ],
)
def test_rejects_unsafe_resource_limits_and_option_types(
    tmp_path, original, replacement
):
    """Reject Boolean coercion, invalid limits, and unsupported scalar types."""
    config = BASE_CONFIG.replace(original, replacement)

    with pytest.raises(ConfigurationError):
        load_config(_write_config(tmp_path, config))


@pytest.mark.parametrize(
    "header",
    ["", "[project]", "[api]", "[acquisition]", "[[datasets]]", "[[geographies]]"],
)
def test_rejects_unknown_options_at_every_configuration_level(tmp_path, header):
    """Surface misspelled settings instead of silently ignoring them."""
    if header:
        config = BASE_CONFIG.replace(header, header + '\nmisspelled_option = "value"')
    else:
        config = 'misspelled_option = "value"\n' + BASE_CONFIG

    with pytest.raises(ConfigurationError, match="Unknown option"):
        load_config(_write_config(tmp_path, config))


@pytest.mark.parametrize(
    ("original", "replacement"),
    [
        ('dataset = "acs/acs5"', 'dataset = "acs/unknown"'),
        ('variables = ["B01003_001E"]', "variables = []"),
        ('variables = ["B01003_001E"]', 'variables = ["B01003_001E", "B01003_001E"]'),
        ('variables = ["B01003_001E"]', 'variables = ["NAME&key=example"]'),
        ('variables = ["B01003_001E"]', 'variables = ["group(B01003)"]'),
        ('variables = ["B01003_001E"]', 'variables = "B01003_001E"'),
        ('variables = ["B01003_001E"]', 'groups = ["B01003", "B01003"]'),
    ],
)
def test_rejects_invalid_source_and_variable_selection(tmp_path, original, replacement):
    """Validate names as identifiers and reject empty or duplicate selections."""
    config = BASE_CONFIG.replace(original, replacement)

    with pytest.raises(ConfigurationError):
        load_config(_write_config(tmp_path, config))


def test_group_only_selection_does_not_add_default_variables(tmp_path):
    """Keep full-table requests distinct from the starter indicator list."""
    config = BASE_CONFIG.replace('variables = ["B01003_001E"]', 'groups = ["B01001"]')
    dataset = load_config(_write_config(tmp_path, config)).datasets[0]

    assert dataset.groups == ("B01001",)
    assert dataset.variables == ()


def test_rejects_duplicate_geographies_even_with_different_labels(tmp_path):
    """Detect duplicate predicates independently of the user's display label."""
    duplicate = BASE_CONFIG.split("[[geographies]]")[1].replace(
        "Example place", "Another label"
    )
    config = BASE_CONFIG + "\n[[geographies]]\n" + duplicate

    with pytest.raises(ConfigurationError, match="Duplicate geographic"):
        load_config(_write_config(tmp_path, config))


def test_rejects_duplicate_dataset_entries(tmp_path):
    """Require one consolidated selection for each dataset product."""
    config = BASE_CONFIG + '\n[[datasets]]\ndataset = "acs/acs5"\nyears = [2021]\n'

    with pytest.raises(ConfigurationError, match="Configure each dataset once"):
        load_config(_write_config(tmp_path, config))


def test_api_selection_requires_a_geography(tmp_path):
    """Prevent unconstrained API acquisition when no geography is supplied."""
    config = BASE_CONFIG.split("[[geographies]]")[0]

    with pytest.raises(ConfigurationError, match="at least one geography"):
        load_config(_write_config(tmp_path, config))


def test_configuration_requires_a_source(tmp_path):
    """Reject a configuration that cannot acquire anything."""
    with pytest.raises(ConfigurationError, match="at least one dataset or bulk"):
        load_config(_write_config(tmp_path, "schema_version = 1\n"))


def _bulk_config(url: str, extra: str = "") -> str:
    """Create a bulk-only configuration without requiring API geography."""
    return (
        "schema_version = 1\n[[bulk_files]]\n"
        + "url = "
        + json.dumps(url)
        + "\n"
        + extra
    )


def test_bulk_only_config_preserves_provenance_and_normalizes_hash(tmp_path):
    """Accept a named official source with an expected hash and period label."""
    url = "https://www2.census.gov/programs-surveys/acs/summary_file/example.txt"
    content = _bulk_config(
        url, 'sha256 = "' + "AB" * 32 + '"\nreporting_period = "2020-2024"\n'
    )
    settings = load_config(_write_config(tmp_path, content))

    assert settings.datasets == ()
    assert settings.geographies == ()
    assert settings.bulk_files[0].name == "example.txt"
    assert settings.bulk_files[0].url == url
    assert settings.bulk_files[0].sha256 == "ab" * 32
    assert settings.bulk_files[0].reporting_period == "2020-2024"


@pytest.mark.parametrize(
    "url",
    [
        "http://www2.census.gov/data.txt",
        "https://api.census.gov/data.txt",
        "https://www2.census.gov.evil.example/data.txt",
        "https://www2.census.gov@evil.example/data.txt",
        "https://person:password@www2.census.gov/data.txt",
        "https://www2.census.gov:444/data.txt",
        "https://www2.census.gov",
        "https://www2.census.gov/folder/",
        "https://www2.census.gov/data.txt?key=example",
        "https://www2.census.gov/data.txt#fragment",
        "file:///tmp/data.txt",
    ],
)
def test_bulk_urls_are_explicit_credential_free_official_files(tmp_path, url):
    """Reject unsupported hosts, schemes, credentials, directories, and queries."""
    with pytest.raises(ConfigurationError):
        load_config(_write_config(tmp_path, _bulk_config(url)))


@pytest.mark.parametrize("checksum", ['"abc"', '"' + "z" * 64 + '"', "123"])
def test_rejects_invalid_bulk_checksums(tmp_path, checksum):
    """Require a complete SHA-256 hexadecimal string when a hash is supplied."""
    config = _bulk_config("https://www2.census.gov/data.txt", f"sha256 = {checksum}\n")

    with pytest.raises(ConfigurationError, match="sha256"):
        load_config(_write_config(tmp_path, config))


def test_rejects_duplicate_bulk_urls(tmp_path):
    """Prevent duplicate downloads even if display labels differ."""
    url = "https://www2.census.gov/data.txt"
    config = (
        _bulk_config(url) + '\n[[bulk_files]]\nname = "second"\nurl = "' + url + '"\n'
    )

    with pytest.raises(ConfigurationError, match="Duplicate bulk"):
        load_config(_write_config(tmp_path, config))


def test_rejects_unknown_bulk_options(tmp_path):
    """Reject silent mistakes in the bulk-file configuration."""
    config = _bulk_config("https://www2.census.gov/data.txt", "checksum = 'example'\n")

    with pytest.raises(ConfigurationError, match="Unknown option"):
        load_config(_write_config(tmp_path, config))


@pytest.mark.parametrize(
    "content", ["schema_version = [\n", "schema_version = 1\nschema_version = 1\n"]
)
def test_invalid_toml_has_a_configuration_error(tmp_path, content):
    """Return an actionable application error for malformed TOML."""
    with pytest.raises(ConfigurationError, match="Cannot read configuration"):
        load_config(_write_config(tmp_path, content))


def test_missing_configuration_has_a_configuration_error(tmp_path):
    """Handle a missing file without exposing an uncaught operating-system error."""
    with pytest.raises(ConfigurationError, match="Cannot read configuration"):
        load_config(tmp_path / "missing.toml")


def test_non_utf8_configuration_has_a_configuration_error(tmp_path):
    """Return a controlled configuration error for an incorrectly encoded file."""
    path = tmp_path / "config.toml"
    path.write_bytes(b"schema_version = 1\n# \xff\xfe\n")

    with pytest.raises(ConfigurationError):
        load_config(path)


def test_malformed_bulk_url_has_a_configuration_error(tmp_path):
    """Contain URL parser errors from malformed user input."""
    config = _bulk_config("https://[www2.census.gov/data.txt")

    with pytest.raises(ConfigurationError):
        load_config(_write_config(tmp_path, config))


def test_oversized_integer_has_a_configuration_error(tmp_path):
    """Reject an oversized integer without overflowing a float conversion."""
    config = BASE_CONFIG.replace(
        "timeout_seconds = 30", "timeout_seconds = " + "9" * 400
    )

    with pytest.raises(ConfigurationError):
        load_config(_write_config(tmp_path, config))
