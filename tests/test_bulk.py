"""Test official table identification, parsing, and geographic filtering."""

from pathlib import Path

import pytest

from census_etl.bulk import (
    api_column,
    delimited_rows,
    describe_table,
    geography_from_geoid,
    matches_selection,
    parse_labels,
)
from census_etl.errors import ValidationError


@pytest.mark.parametrize("period", [1, 5])
def test_table_urls_preserve_exact_period_vintage_and_metadata_endpoints(period):
    url = f"https://www2.census.gov/programs-surveys/acs/summary_file/2024/table-based-SF/data/{period}YRData/acsdt{period}y2024-b01003.dat"
    description = describe_table(url)
    assert description["dataset"] == f"acs/acs{period}"
    assert description["release_year"] == 2024
    assert description["table"] == "B01003"
    assert (
        description["metadata_url"]
        == f"https://api.census.gov/data/2024/acs/acs{period}/groups/B01003.json"
    )
    assert description["labels_url"].endswith(f"Geos2024{period}YR.txt")


@pytest.mark.parametrize(
    "url",
    [
        "https://untrusted.invalid/acsdt1y2024-b01003.dat",
        "https://www2.census.gov/programs-surveys/acs/summary_file/2024/table-based-SF/data/5YRData/acsdt1y2024-b01003.dat",
        "https://www2.census.gov/programs-surveys/acs/summary_file/2023/table-based-SF/data/1YRData/acsdt1y2024-b01003.dat",
        "https://www2.census.gov/programs-surveys/acs/summary_file/2024/table-based-SF/data/1YRData/acsdt1y2024-b01003.zip",
        "https://www2.census.gov/example.csv",
    ],
)
def test_unrecognized_urls_are_not_guessed_to_be_supported_acs_tables(url):
    assert describe_table(url) is None


def test_pipe_parser_preserves_bom_leading_zeroes_empty_and_whitespace_scalars():
    header, reader = delimited_rows(
        b'\xef\xbb\xbfGEO_ID|E|M|NOTE\r\n1600000US0100124|0012||" a|b "\r\n'
    )
    assert header == ["GEO_ID", "E", "M", "NOTE"]
    assert list(reader) == [["1600000US0100124", "0012", "", " a|b "]]


@pytest.mark.parametrize("body", [b"", b"A|A\n", b"A|\n", b"\xff\n", b'"unclosed'])
def test_invalid_headers_and_encodings_fail(body):
    with pytest.raises(ValidationError):
        delimited_rows(body)


def test_label_parser_keeps_exact_names_and_accepts_identical_duplicates():
    body = b"GEO_ID|NAME\n1600000US0100124|Example municipality\n1600000US0100124|Example municipality\n"
    assert parse_labels(body) == {"1600000US0100124": "Example municipality"}


@pytest.mark.parametrize(
    "body",
    [
        b"GEO_ID|other\n1600000US0100124|X\n",
        b"GEO_ID|NAME\n1600000US0100124|X|extra\n",
        b"GEO_ID|NAME\n1600000US0100124|X\n1600000US0100124|Y\n",
        b'GEO_ID|NAME\n1600000US0100124|"unclosed',
    ],
)
def test_label_parser_rejects_incomplete_or_conflicting_names(body):
    with pytest.raises(ValidationError):
        parse_labels(body)


@pytest.mark.parametrize(
    "source,level,state,code,county",
    [
        ("0100000US", "us", None, "1", None),
        ("0400000US01", "state", "01", "01", None),
        ("0500000US01003", "county", "01", "003", None),
        ("0600000US0900100100", "county subdivision", "09", "00100", "001"),
        ("1600000US0100124", "place", "01", "00124", None),
    ],
)
def test_total_component_identifiers_keep_required_fips_components(
    source, level, state, code, county
):
    geography = geography_from_geoid(source, "Published label")
    assert geography == {
        "level": level,
        "state": state,
        "code": code,
        "county": county,
        "name": "Published label",
        "source_geoid": source,
    }


@pytest.mark.parametrize(
    "source", ["01000A0US", "040C201US46", "0400089US01", "5000000US01ZZ", "0200000US1"]
)
def test_valid_unsupported_components_and_levels_are_skipped(source):
    assert geography_from_geoid(source) is None


@pytest.mark.parametrize(
    "source",
    [
        None,
        123,
        "bad",
        "16000US0100124",
        "1600000US010124",
        "0400000USZZ",
        "0100000US1",
    ],
)
def test_malformed_supported_identifiers_fail_instead_of_losing_zeroes(source):
    with pytest.raises(ValidationError):
        geography_from_geoid(source)


def test_selection_filters_level_state_code_and_parent_county():
    geography = geography_from_geoid("0600000US0900100100")
    assert matches_selection(geography, [])
    assert matches_selection(
        geography,
        [{"level": "county subdivision", "state": "09", "county": "001", "code": "*"}],
    )
    assert not matches_selection(
        geography,
        [{"level": "county subdivision", "state": "09", "county": "003", "code": "*"}],
    )
    assert not matches_selection(
        geography, [{"level": "place", "state": "09", "code": "00100"}]
    )
    assert not matches_selection(
        geography, [{"level": "county subdivision", "state": "08", "code": "00100"}]
    )


@pytest.mark.parametrize(
    "bulk,table,api",
    [
        ("B01003_E001", "B01003", "B01003_001E"),
        ("B01001A_M001", "B01001A", "B01001A_001M"),
        ("C15002_E003", "C15002", "C15002_003E"),
    ],
)
def test_bulk_columns_convert_to_exact_api_companion_identifiers(bulk, table, api):
    assert api_column(bulk, table) == api


@pytest.mark.parametrize(
    "column", ["B01003_001E", "B01003_EA001", "B01003_E1", "B19013_E001", "unknown"]
)
def test_columns_outside_the_declared_table_format_fail(column):
    with pytest.raises(ValidationError):
        api_column(column, "B01003")


def test_every_identifier_in_the_official_bundled_file_can_be_classified():
    path = Path(__file__).parents[1] / "examples/official/acsdt1y2024-b01003.dat"
    _, reader = delimited_rows(path.read_bytes())
    supported, skipped = 0, 0
    for row in reader:
        if geography_from_geoid(row[0]) is None:
            skipped += 1
        else:
            supported += 1
    assert supported > 1000
    assert skipped > 1000
