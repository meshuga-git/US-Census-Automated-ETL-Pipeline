"""Verify M2 extraction settings and publication safety controls."""

from __future__ import annotations

import pytest

from census_etl.config import load_config
from census_etl.errors import ConfigurationError

TABLE_URL = (
    "https://www2.census.gov/programs-surveys/acs/summary_file/2024/data/"
    "1_year_seq_by_state/All_Geographies_Not_Tracts_Block_Groups/"
    "acsdt1y2024-b01003.dat"
)
LABELS_URL = (
    "https://www2.census.gov/programs-surveys/acs/summary_file/2024/data/"
    "1_year_seq_by_state/Geography_Labels.csv"
)
BASE_CONFIG = f'''schema_version = 1

[project]
name = "M2 configuration tests"
output_dir = "output"

[[bulk_files]]
name = "official-population-table"
url = "{TABLE_URL}"
reporting_period = "2024"
format = "acs_table"
variables = ["B01003_001E"]
geography_labels_url = "{LABELS_URL}"
'''


def _load(tmp_path, config=BASE_CONFIG):
    """Load one isolated configuration without touching the network."""
    path = tmp_path / "config.toml"
    path.write_text(config, encoding="utf-8")
    return load_config(path)


def test_bulk_extraction_preserves_the_selected_source_and_variable(tmp_path):
    """Keep source selection explicit and independent of API datasets."""
    settings = _load(tmp_path)

    assert settings.datasets == ()
    assert settings.bulk_files[0].format == "acs_table"
    assert settings.bulk_files[0].variables == ("B01003_001E",)
    assert settings.bulk_files[0].url == TABLE_URL
    assert settings.bulk_files[0].geography_labels_url == LABELS_URL
    assert settings.public_dict()["bulk_files"][0]["reporting_period"] == "2024"
    assert not settings.output_dir.exists()


def test_empty_snapshot_requires_an_explicit_processing_opt_in(tmp_path):
    """Protect the current database from an accidentally empty selection."""
    defaults = _load(tmp_path)
    configured = _load(
        tmp_path,
        BASE_CONFIG
        + "\n[processing]\nmax_observations = 1200\nallow_empty_snapshot = true\n",
    )

    assert defaults.allow_empty_snapshot is False
    assert defaults.max_observations == 1_000_000
    assert configured.allow_empty_snapshot is True
    assert configured.max_observations == 1200


@pytest.mark.parametrize(
    "processing",
    [
        "max_observations = 0",
        "max_observations = 10000001",
        "max_observations = true",
        "max_observations = 1200.0",
        'allow_empty_snapshot = "true"',
        "allow_empty_snapshot = 1",
        "allow_empty = true",
    ],
)
def test_invalid_processing_controls_fail_before_acquisition(tmp_path, processing):
    """Reject malformed limits and misspelled empty-publication settings."""
    with pytest.raises(ConfigurationError):
        _load(tmp_path, BASE_CONFIG + "\n[processing]\n" + processing + "\n")

    assert not (tmp_path / "output").exists()


@pytest.mark.parametrize(
    ("original", "replacement"),
    [
        ('format = "acs_table"', 'format = "csv"'),
        ('format = "acs_table"', "format = true"),
        ('variables = ["B01003_001E"]', 'variables = ["B01003_001M"]'),
        ('variables = ["B01003_001E"]', 'variables = ["P1_001N"]'),
        ('variables = ["B01003_001E"]', 'variables = ["B01003_001E", "B01003_001E"]'),
        ('variables = ["B01003_001E"]', 'variables = "B01003_001E"'),
        ('variables = ["B01003_001E"]', "variables = [true]"),
    ],
)
def test_bulk_extraction_rejects_unsupported_selection(tmp_path, original, replacement):
    """Require the documented ACS estimate identifiers and adapter name."""
    with pytest.raises(ConfigurationError):
        _load(tmp_path, BASE_CONFIG.replace(original, replacement))


@pytest.mark.parametrize(
    "url",
    [
        "https://example.org/labels.csv",
        "http://www2.census.gov/labels.csv",
        "https://www2.census.gov.evil.example/labels.csv",
        "https://www2.census.gov:443/labels.csv",
        "https://user@www2.census.gov/labels.csv",
        "https://www2.census.gov/labels.csv?key=unexpected",
        "https://www2.census.gov/labels.csv#fragment",
    ],
)
def test_geography_sidecar_uses_the_same_authorized_source_policy(tmp_path, url):
    """Prevent sidecar metadata from bypassing the bulk source restrictions."""
    with pytest.raises(ConfigurationError):
        _load(tmp_path, BASE_CONFIG.replace(LABELS_URL, url))


def test_a_missing_sidecar_remains_explicitly_absent(tmp_path):
    """Allow GEOID-only sources without inventing geography names."""
    settings = _load(
        tmp_path, BASE_CONFIG.replace(f'geography_labels_url = "{LABELS_URL}"\n', "")
    )

    assert settings.bulk_files[0].geography_labels_url is None
