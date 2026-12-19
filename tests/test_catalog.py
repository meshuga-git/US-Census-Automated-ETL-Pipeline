"""Test release discovery, historical availability, and companion variables."""

import json
from pathlib import Path

import pytest

from census_etl.catalog import (
    available_years,
    default_variables,
    expand_variables,
    find_release,
    parse_catalog,
    parse_group,
    resolve_years,
    variable_group,
)
from census_etl.errors import ConfigurationError, ValidationError


def _catalog_bytes():
    """Build a synthetic catalog with deliberate unsupported products."""
    return json.dumps(
        {
            "dataset": [
                {
                    "c_dataset": ["acs", "acs5"],
                    "c_vintage": 2023,
                    "title": "Synthetic 2023 fixture",
                    "distribution": [{"accessURL": "https://untrusted.invalid/"}],
                },
                {"c_dataset": ["acs", "acs5"], "c_vintage": 2009},
                {"c_dataset": ["acs", "acs5", "profile"], "c_vintage": 2024},
                {"c_dataset": ["dec", "sf1"], "c_vintage": 2010},
                {"c_dataset": ["acs", "acs1"], "c_vintage": 2019},
                {"c_dataset": ["acs", "acs1"], "c_vintage": 2021},
                {"c_dataset": ["acs", "acs5"], "c_vintage": 2023},
                {"c_dataset": ["timeseries", "test"]},
            ]
        }
    ).encode()


def test_catalog_exact_product_matching_and_trusted_urls():
    """Ignore descendants and remote URL fields while preserving exact vintages."""
    releases = parse_catalog(_catalog_bytes())
    assert available_years(releases, "acs/acs5") == [2009, 2023]
    record = find_release(releases, "acs/acs5", 2023)
    assert record["base_url"] == "https://api.census.gov/data/2023/acs/acs5"
    assert record["title"] == "Synthetic 2023 fixture"
    assert len(releases) == 5


@pytest.mark.parametrize(
    "body",
    [
        b"<html>Missing Key</html>",
        b"[]",
        b'{"dataset": {}}',
        b'{"dataset": []}',
        b'{"dataset": [42]}',
        b'{"dataset": [{"c_dataset":["acs","acs5"],"c_vintage":true}]}',
        b'{"dataset": [{"c_dataset":["acs","acs5"],"c_vintage":"2023"}]}',
    ],
)
def test_catalog_rejects_malformed_content(body):
    """Fail clearly for malformed or unusable catalog bodies."""
    with pytest.raises(ValidationError):
        parse_catalog(body)


def test_catalog_resolves_latest_all_and_explicit_years():
    """Resolve selections from discovered releases rather than the clock."""
    releases = parse_catalog(_catalog_bytes())
    assert resolve_years(releases, "acs/acs5", "latest") == [2023]
    assert resolve_years(releases, "acs/acs5", "all") == [2009, 2023]
    assert resolve_years(releases, "acs/acs5", [2023, 2009]) == [2009, 2023]


@pytest.mark.parametrize("years", [[2024], [], [True], [2023, 2023], "next", "2023"])
def test_catalog_does_not_substitute_invalid_year_selections(years):
    """Reject unavailable, duplicated, and malformed year selections."""
    releases = parse_catalog(_catalog_bytes())
    with pytest.raises(ConfigurationError):
        resolve_years(releases, "acs/acs5", years)


def test_catalog_explains_standard_2020_acs1_gap():
    """Explain the documented missing release without importing experimental data."""
    with pytest.raises(ConfigurationError, match="not released"):
        find_release(parse_catalog(_catalog_bytes()), "acs/acs1", 2020)


def test_catalog_rejects_unknown_products_and_empty_discovered_product():
    """Reject arbitrary API paths and unavailable known families."""
    catalog = parse_catalog(_catalog_bytes())
    with pytest.raises(ConfigurationError, match="Unsupported dataset"):
        available_years(catalog, "acs/acs5/../../private")
    with pytest.raises(ConfigurationError, match="No releases"):
        resolve_years(catalog, "dec/dhc", "latest")


def test_companion_variables_preserve_order_and_do_not_duplicate():
    """Include the estimate, MOE, and available annotations once."""
    metadata = {
        name: {}
        for name in ["B01003_001E", "B01003_001M", "B01003_001EA", "B01003_001MA"]
    }
    expanded, warnings = expand_variables(["B01003_001E", "B01003_001M"], metadata)
    assert expanded == ["B01003_001E", "B01003_001M", "B01003_001EA", "B01003_001MA"]
    assert warnings == []


def test_absent_optional_companions_are_not_requested():
    """Warn about unavailable historical metadata instead of inventing fields."""
    variables, warnings = expand_variables(["B01003_001E"], {"B01003_001E": {}})
    assert variables == ["B01003_001E"]
    assert len(warnings) == 3
    with pytest.raises(ConfigurationError, match="absent"):
        expand_variables(["B01003_001M"], {"B01003_001E": {}})


def test_disabled_companions_do_not_create_warnings():
    """Honor the configuration when callers explicitly disable companion fields."""
    assert expand_variables(["B01003_001E"], {"B01003_001E": {}}, False, False) == (
        ["B01003_001E"],
        [],
    )


def test_explicit_margin_preserves_its_annotation():
    """Include the MA field when a caller requests only the corresponding MOE."""
    assert expand_variables(
        ["B01003_001M"], {"B01003_001M": {}, "B01003_001MA": {}}
    ) == (["B01003_001M", "B01003_001MA"], [])


def test_decennial_annotations_without_acs_margins():
    """Preserve published NA fields without inventing an ACS margin of error."""
    assert expand_variables(["P1_001N"], {"P1_001N": {}, "P1_001NA": {}}) == (
        ["P1_001N", "P1_001NA"],
        [],
    )
    assert expand_variables(["P001001"], {"P001001": {}}) == (["P001001"], [])
    assert expand_variables(["P001001"], {"P001001": {}, "P001001ERR": {}}) == (
        ["P001001", "P001001ERR"],
        [],
    )


def test_release_specific_legacy_names():
    """Use the documented variable and group naming changes between decades."""
    assert default_variables("dec/pl", 2000) == ["PL001001"]
    assert default_variables("dec/pl", 2010) == ["P001001", "H001001"]
    assert default_variables("dec/pl", 2020) == ["P1_001N", "H1_001N"]
    assert variable_group("P001001", "dec/sf1", 2000) == "P001"
    assert variable_group("P001001", "dec/sf1", 2010) == "P1"
    assert variable_group("H001001ERR", "dec/sf1", 2010) == "H1"
    assert variable_group("PL001001", "dec/pl", 2000) == "PL001"


@pytest.mark.parametrize(
    ("dataset", "year", "early"),
    [
        ("acs/acs1", 2005, True),
        ("acs/acs1", 2007, True),
        ("acs/acs1", 2008, False),
        ("acs/acs5", 2009, True),
        ("acs/acs5", 2011, True),
        ("acs/acs5", 2012, False),
    ],
)
def test_historical_education_defaults_follow_table_availability(dataset, year, early):
    """Select published source cells without inventing a combined education total."""
    variables = default_variables(dataset, year)
    education = [name for name in variables if name.startswith("B15")]
    if early:
        assert education == ["B15002_001E", "B15002_015E", "B15002_032E"]
        assert not any(name.startswith("B15003") for name in variables)
    else:
        assert education == ["B15003_001E", "B15003_022E"]


def test_top_level_metadata_declares_companions_as_attributes():
    """Keep companion fields even when variables.json only lists their names."""
    assert expand_variables(["P001001"], {"P001001": {"attributes": "P001001ERR"}}) == (
        ["P001001", "P001001ERR"],
        [],
    )
    assert expand_variables(["P1_001N"], {"P1_001N": {"attributes": "P1_001NA"}}) == (
        ["P1_001N", "P1_001NA"],
        [],
    )
    assert expand_variables(
        ["B01003_001E"],
        {"B01003_001E": {"attributes": "B01003_001M,B01003_001EA,B01003_001MA"}},
    ) == (["B01003_001E", "B01003_001M", "B01003_001EA", "B01003_001MA"], [])


@pytest.mark.parametrize(
    "body",
    [b"null", b'{"variables": []}', b'{"variables": {}}', b'{"variables": {"a": 3}}'],
)
def test_group_rejects_malformed_metadata(body):
    """Require a populated variable-to-metadata mapping."""
    with pytest.raises(ValidationError):
        parse_group(body)


@pytest.mark.parametrize(
    ("name", "group"),
    [
        ("B01003_001E", "B01003"),
        ("B01001A_001MA", "B01001A"),
        ("P1_001NA", "P1"),
        ("P001001", "P001"),
    ],
)
def test_detailed_table_group_inference(name, group):
    """Infer ordinary detailed-table groups without accepting arbitrary paths."""
    assert variable_group(name) == group


def test_group_inference_rejects_names_without_table_group():
    """Require non-table fields to be handled explicitly by the caller."""
    with pytest.raises(ConfigurationError):
        variable_group("NAME")


def test_official_metadata_snapshot_has_published_population_companions():
    """Check helpers against an archived official group response."""
    path = (
        Path(__file__).parents[1]
        / "examples"
        / "official"
        / "acs2024-acs5-B01003-group.json"
    )
    metadata = parse_group(path.read_bytes())
    variables, warnings = expand_variables(["B01003_001E"], metadata)
    assert set(variables) == {
        "B01003_001E",
        "B01003_001M",
        "B01003_001EA",
        "B01003_001MA",
    }
    assert warnings == []
    assert metadata["B01003_001E"]["group"] == "B01003"


def test_official_historical_education_metadata_preserves_separate_counts():
    """Check legacy defaults against the authentic 2009 source table."""
    path = (
        Path(__file__).parents[1]
        / "examples"
        / "official"
        / "acs2009-acs5-B15002-group.json"
    )
    metadata = parse_group(path.read_bytes())
    selected = [
        name for name in default_variables("acs/acs5", 2009) if name.startswith("B15")
    ]
    assert selected == ["B15002_001E", "B15002_015E", "B15002_032E"]
    assert "25 YEARS AND OVER" in metadata["B15002_001E"]["concept"]
    assert metadata["B15002_015E"]["label"].endswith("Male!!Bachelor's degree")
    assert metadata["B15002_032E"]["label"].endswith("Female!!Bachelor's degree")
    expanded, warnings = expand_variables(selected, metadata)
    assert all(name in metadata for name in expanded)
    assert warnings == []
    with pytest.raises(ConfigurationError, match="absent"):
        expand_variables(["B15003_022E"], metadata)
