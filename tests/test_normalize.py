"""Test statistical qualifications, identifiers, exact numbers, and provenance."""

import copy
import json
from decimal import Decimal

import pytest

from census_etl.errors import ValidationError
from census_etl.normalize import normalize_cell, normalize_cells
from census_etl.schema import COLUMNS, record_hash


def _cell(**changes):
    """Build a synthetic source cell whose leading zeroes are significant."""
    cell = {
        "dataset": "acs/acs5",
        "release_year": 2023,
        "geography": {
            "level": "place",
            "state": "01",
            "code": "00124",
            "name": "Synthetic municipality",
        },
        "variable_id": "B01003_001E",
        "raw_estimate": "1234",
        "raw_moe": "56",
        "estimate_annotation": None,
        "moe_annotation": None,
        "metadata": {
            "label": "Estimate!!Total:",
            "concept": "TOTAL POPULATION",
            "group": "B01003",
            "universe": "Total population",
        },
        "source_refs": [
            {
                "kind": "data",
                "sha256": "a" * 64,
                "retrieved_at": "2024-01-01T00:00:00Z",
                "url": "https://api.census.gov/data/2023/acs/acs5?get=B01003_001E&for=place%3A00124&in=state%3A01",
            }
        ],
    }
    cell.update(changes)
    return cell


def test_complete_record_preserves_components_and_reporting_period():
    row = normalize_cell(_cell(), "synthetic")
    assert list(row) == COLUMNS
    assert row["estimate"] == Decimal("1234.000000000")
    assert row["moe"] == Decimal("56")
    assert row["moe_confidence_level"] == Decimal("0.90")
    assert row["estimate_status"] == row["moe_status"] == "valid"
    assert row["period_start_year"] == 2019
    assert row["period_end_year"] == row["release_year"] == 2023
    assert row["period_kind"] == "acs_5_year"
    assert row["reference_date"] is None
    assert row["geoid"] == "0100124"
    assert row["census_geoid"] == "1600000US0100124"
    assert row["state_fips"] == "01" and row["place_fips"] == "00124"
    assert row["county_fips"] is None
    assert row["geography_reference_year"] == 2023
    assert row["boundary_harmonized"] is False
    assert row["source_methods"] == "api"
    assert row["record_hash"] == record_hash(row)


@pytest.mark.parametrize(
    ("role", "sentinel", "status"),
    [
        ("estimate", "-666666666", "not_computable"),
        ("estimate", "-999999999", "suppressed"),
        ("moe", "-999999999", "suppressed"),
        ("estimate", "-888888888", "not_applicable_or_unavailable"),
        ("moe", "-888888888", "not_applicable_or_unavailable"),
        ("moe", "-222222222", "not_computable"),
        ("moe", "-333333333", "open_ended_median"),
        ("moe", "-555555555", "controlled"),
    ],
)
@pytest.mark.parametrize("suffix", ["", ".0", ".00"])
def test_all_documented_sentinels_are_null_with_distinct_statuses(
    role, sentinel, status, suffix
):
    raw = sentinel + suffix
    row = normalize_cell(_cell(**{f"raw_{role}": raw}), "synthetic")
    assert row[role] is None
    assert row[f"{role}_status"] == status
    assert row[f"raw_{role}"] == raw
    assert row["moe_confidence_level"] == Decimal("0.9")


@pytest.mark.parametrize(
    ("role", "annotation", "status"),
    [
        ("estimate", "-", "not_computable"),
        ("estimate", "N", "suppressed"),
        ("estimate", "(X)", "not_applicable_or_unavailable"),
        ("moe", "N", "suppressed"),
        ("moe", "(X)", "not_applicable_or_unavailable"),
        ("moe", "**", "not_computable"),
        ("moe", "***", "open_ended_median"),
        ("moe", "*****", "controlled"),
    ],
)
def test_annotations_take_precedence_over_numeric_fields(role, annotation, status):
    row = normalize_cell(_cell(**{f"{role}_annotation": annotation}), "synthetic")
    assert row[role] is None
    assert row[f"{role}_status"] == status
    assert row[f"{role}_annotation"] == annotation
    assert row[f"raw_{role}"] == ("1234" if role == "estimate" else "56")


@pytest.mark.parametrize(
    ("annotation", "bound", "direction"),
    [
        ("250,000+", "250000", "lower"),
        ("2,500-", "2500", "upper"),
        ("$250,000+", "250000", "lower"),
    ],
)
@pytest.mark.parametrize("as_annotation", [True, False])
def test_bounded_medians_are_bounds_and_never_ordinary_estimates(
    annotation, bound, direction, as_annotation
):
    changes = {"variable_id": "B19013_001E", "raw_estimate": "250001"}
    changes["estimate_annotation" if as_annotation else "raw_estimate"] = annotation
    row = normalize_cell(_cell(**changes), "synthetic")
    assert row["estimate"] is None
    assert row["estimate_status"] == "bounded"
    assert row["bound_value"] == Decimal(bound)
    assert row["bound_direction"] == direction
    assert row["unit"] == "USD"
    assert row["dollar_basis_year"] == 2023


@pytest.mark.parametrize(
    "raw_moe,moe_annotation",
    [("-333333333", None), ("-333333333.00", ""), ("7", "***")],
)
@pytest.mark.parametrize("estimate_annotation", [None, ""])
def test_open_ended_moe_qualifies_a_numeric_median_when_its_bound_is_unavailable(
    raw_moe, moe_annotation, estimate_annotation
):
    row = normalize_cell(
        _cell(
            variable_id="B19013_001E",
            raw_estimate="250001",
            raw_moe=raw_moe,
            estimate_annotation=estimate_annotation,
            moe_annotation=moe_annotation,
        ),
        "synthetic",
    )
    assert row["estimate"] is None and row["estimate_status"] == "open_ended_median"
    assert row["moe"] is None and row["moe_status"] == "open_ended_median"
    assert row["raw_estimate"] == "250001" and row["raw_moe"] == raw_moe
    assert row["bound_value"] is None and row["bound_direction"] is None
    assert "estimate_bound_unavailable" in json.loads(row["quality_flags_json"])


@pytest.mark.parametrize(
    "annotation,direction", [("250,000+", "lower"), ("250,000-", "upper")]
)
def test_open_ended_moe_retains_a_known_annotated_bound(annotation, direction):
    row = normalize_cell(
        _cell(
            variable_id="B19013_001E",
            raw_estimate="250001",
            raw_moe="-333333333",
            estimate_annotation=annotation,
        ),
        "synthetic",
    )
    assert row["estimate"] is None and row["estimate_status"] == "bounded"
    assert row["bound_value"] == Decimal("250000")
    assert row["bound_direction"] == direction
    assert "estimate_bound_unavailable" not in json.loads(row["quality_flags_json"])


@pytest.mark.parametrize(
    "raw_moe", ["7", "-222222222", "-555555555", "-888888888", "-999999999", None]
)
def test_other_moe_statuses_do_not_invent_an_open_ended_median(raw_moe):
    row = normalize_cell(
        _cell(variable_id="B19013_001E", raw_estimate="50000", raw_moe=raw_moe),
        "synthetic",
    )
    assert row["estimate"] == Decimal("50000")
    assert row["estimate_status"] == "valid"
    assert row["bound_value"] is None and row["bound_direction"] is None
    assert "estimate_bound_unavailable" not in json.loads(row["quality_flags_json"])


@pytest.mark.parametrize("role", ["estimate", "moe"])
def test_unknown_annotation_does_not_publish_an_ordinary_number(role):
    row = normalize_cell(
        _cell(**{f"{role}_annotation": "unrecognized source footnote"}), "synthetic"
    )
    assert row[role] is None
    assert row[f"{role}_status"] == "annotated_uninterpreted"
    assert f"{role}_annotation_uninterpreted" in json.loads(row["quality_flags_json"])


@pytest.mark.parametrize("raw", [None, "", " ", "null"])
def test_published_missing_is_distinct_from_omitted_and_zero(raw):
    missing = normalize_cell(_cell(raw_moe=raw), "synthetic")
    cell = _cell()
    del cell["raw_moe"]
    omitted = normalize_cell(cell, "synthetic")
    zero = normalize_cell(_cell(raw_moe="0", raw_estimate="0"), "synthetic")
    assert missing["moe"] is None and missing["moe_status"] == "missing"
    assert missing["raw_moe"] == raw
    assert omitted["moe"] is None and omitted["moe_status"] == "not_provided"
    assert zero["moe"] == 0 and zero["moe_status"] == "valid"
    assert zero["estimate"] == 0 and zero["estimate_status"] == "valid"


@pytest.mark.parametrize(
    "changes",
    [
        {"raw_estimate": "-222222222"},
        {"raw_estimate": "-555555555"},
        {"raw_estimate": "-333333333.00"},
        {"raw_moe": "-666666666"},
        {"estimate_annotation": "*****"},
        {"moe_annotation": "-"},
        {"raw_moe": "-1"},
        {"moe_present": 1},
        {"estimate_present": False},
    ],
)
def test_invalid_sentinel_roles_margins_and_presence_fail(changes):
    with pytest.raises(ValidationError):
        normalize_cell(_cell(**changes), "synthetic")


@pytest.mark.parametrize(
    "raw",
    [
        "NaN",
        "sNaN",
        "Infinity",
        "-inf",
        "1e1000000",
        "1e-1000000",
        "1.0000000001",
        "100000000000000000000000000000",
        "1_000",
        "1,000",
        "3/4",
        "1.2.3",
        "∞",
    ],
)
def test_nonfinite_malformed_overflow_and_precision_loss_fail(raw):
    with pytest.raises(ValidationError, match="No rounding"):
        normalize_cell(_cell(variable_id="B19013_001E", raw_estimate=raw), "synthetic")


@pytest.mark.parametrize("raw", [1, 1.5, True, [], {}])
def test_source_scalars_must_not_arrive_as_lossy_python_numbers(raw):
    with pytest.raises(ValidationError, match="original string"):
        normalize_cell(_cell(raw_estimate=raw), "synthetic")


def test_decimal_precision_and_signed_zero_are_preserved_without_float_conversion():
    raw = "99999999999999999999999999999.123456789"
    row = normalize_cell(
        _cell(variable_id="B19013_001E", raw_estimate=raw), "synthetic"
    )
    assert row["estimate"] == Decimal(raw)
    assert row["estimate"].as_tuple().exponent == -9
    small = normalize_cell(
        _cell(variable_id="B01002_001E", raw_estimate="37.123456789"), "synthetic"
    )
    assert small["estimate"] == Decimal("37.123456789")
    zero = normalize_cell(_cell(raw_estimate="-0.000000000"), "synthetic")
    assert not zero["estimate"].is_signed()
    assert zero["raw_estimate"] == "-0.000000000"


@pytest.mark.parametrize("raw", ["-1", "3.5"])
def test_known_counts_reject_negative_and_fractional_values(raw):
    with pytest.raises(ValidationError, match="nonnegative integer"):
        normalize_cell(_cell(raw_estimate=raw), "synthetic")


def test_negative_income_is_not_misclassified_as_a_generic_missing_sentinel():
    row = normalize_cell(
        _cell(variable_id="B19013_001E", raw_estimate="-1"), "synthetic"
    )
    assert row["estimate"] == Decimal("-1")
    assert row["estimate_status"] == "valid"


@pytest.mark.parametrize(
    ("geography", "geoid", "summary"),
    [
        ({"level": "us", "code": "1"}, "1", "010"),
        ({"level": "state", "state": "01", "code": "01"}, "01", "040"),
        ({"level": "county", "state": "01", "code": "003"}, "01003", "050"),
        ({"level": "place", "state": "01", "code": "00124"}, "0100124", "160"),
        (
            {
                "level": "county subdivision",
                "state": "09",
                "county": "001",
                "code": "00100",
            },
            "0900100100",
            "060",
        ),
    ],
)
def test_geographic_identifiers_remain_strings_with_the_correct_components(
    geography, geoid, summary
):
    row = normalize_cell(_cell(geography=geography), "synthetic")
    assert row["geoid"] == geoid
    assert row["summary_level"] == summary
    assert row["census_geoid"] == summary + "0000US" + (
        "" if geography["level"] == "us" else geoid
    )


@pytest.mark.parametrize("source", ["16000US0100124", "1600000US0100124"])
def test_short_and_long_published_geoids_retain_original_representation(source):
    cell = _cell()
    cell["geography"]["source_geoid"] = source
    row = normalize_cell(cell, "synthetic")
    assert row["source_geoid"] == source
    assert row["census_geoid"] == "1600000US0100124"


@pytest.mark.parametrize(
    "changes",
    [
        {"state": "1"},
        {"state": 1},
        {"code": "124"},
        {"code": 124},
        {"code": "００１２４"},
        {"source_geoid": "1600000US0200124"},
        {"source_geoid": "0500000US0100124"},
        {"source_geoid": "1600001US0100124"},
        {"level": []},
    ],
)
def test_geography_conflicts_fail_without_guessing_or_losing_zeroes(changes):
    cell = _cell()
    cell["geography"].update(changes)
    with pytest.raises(ValidationError):
        normalize_cell(cell, "synthetic")


@pytest.mark.parametrize(
    ("variable", "topic", "unit", "dollars"),
    [
        ("B11001_001E", "households", "households", None),
        ("B19001_002E", "income", "households", None),
        ("B19013_001E", "income", "USD", 2023),
        ("B01001_001E", "age", "persons", None),
        ("B01002_001E", "age", "years", None),
        ("B15002_015E", "education", "persons", None),
        ("B15003_022E", "education", "persons", None),
        ("B25001_001E", "housing", "housing_units", None),
        ("B25003_001E", "housing", "occupied_housing_units", None),
        ("B25064_001E", "housing", "USD", 2023),
        ("B25077_001E", "housing", "USD", None),
        ("B99999_001E", "other", "unknown", None),
    ],
)
def test_known_units_distinguish_counts_from_money_and_leave_unknowns_unassigned(
    variable, topic, unit, dollars
):
    row = normalize_cell(_cell(variable_id=variable), "synthetic")
    assert (row["topic"], row["unit"], row["dollar_basis_year"]) == (
        topic,
        unit,
        dollars,
    )
    assert ("unit_unknown" in json.loads(row["quality_flags_json"])) == (
        unit == "unknown"
    )


@pytest.mark.parametrize(
    ("dataset", "year", "variable", "table", "unit"),
    [
        ("dec/sf1", 2000, "P001001", "P001", "persons"),
        ("dec/sf1", 2010, "P001001", "P1", "persons"),
        ("dec/pl", 2000, "PL001001", "PL001", "persons"),
        ("dec/pl", 2020, "P1_001N", "P1", "persons"),
        ("dec/dhc", 2020, "H1_001N", "H1", "housing_units"),
        ("dec/sf1", 2010, "P013001", "P13", "unknown"),
    ],
)
def test_decennial_counts_preserve_product_names_and_do_not_acquire_sampling_moes(
    dataset, year, variable, table, unit
):
    row = normalize_cell(
        _cell(dataset=dataset, release_year=year, variable_id=variable, raw_moe=None),
        "synthetic",
    )
    assert row["table_id"] == table
    assert row["unit"] == unit
    assert row["moe"] is None and row["moe_status"] == "not_applicable"
    assert row["moe_confidence_level"] is None
    assert row["period_start_year"] == row["period_end_year"] == year
    assert row["reference_date"] == f"{year}-04-01"
    assert row["period_kind"] == "decennial"


def test_decennial_errata_remain_explicitly_uninterpreted():
    row = normalize_cell(
        _cell(
            dataset="dec/sf1",
            release_year=2010,
            variable_id="P001001",
            raw_moe=None,
            estimate_annotation="source erratum",
        ),
        "synthetic",
    )
    assert row["estimate"] is None
    assert row["estimate_status"] == "annotated_uninterpreted"
    assert row["raw_estimate"] == "1234"


def test_different_vintages_and_products_keep_distinct_observation_ids():
    rows, _ = normalize_cells(
        [_cell(), _cell(release_year=2022), _cell(dataset="acs/acs1")], "synthetic"
    )
    assert len({row["observation_id"] for row in rows}) == 3
    assert len({row["geoid"] for row in rows}) == 1
    one_year = next(row for row in rows if row["dataset"] == "acs/acs1")
    assert one_year["period_start_year"] == one_year["period_end_year"] == 2023
    assert one_year["period_kind"] == "acs_1_year"


def test_identical_duplicate_observations_merge_all_provenance_once():
    first, second = _cell(), _cell()
    second["source_refs"] = [
        {
            "kind": "bulk",
            "sha256": "b" * 64,
            "url": "https://www2.census.gov/example.csv",
        }
    ]
    second["geography"]["source_geoid"] = "16000US0100124"
    rows, quality = normalize_cells([second, first, copy.deepcopy(first)], "synthetic")
    assert len(rows) == 1
    assert len(json.loads(rows[0]["source_refs_json"])) == 2
    assert rows[0]["source_methods"] == "api,bulk"
    assert rows[0]["source_geoid"] == "16000US0100124"
    assert rows[0]["record_hash"] == record_hash(rows[0])
    assert quality["input_cell_count"] == 3
    assert quality["duplicates_collapsed"] == 2
    assert quality["observation_count"] == 1
    assert quality["estimate_status_counts"] == {"valid": 1}


@pytest.mark.parametrize(
    "change",
    [{"raw_estimate": "1235"}, {"raw_moe": "57"}, {"estimate_annotation": "N"}],
)
def test_conflicting_duplicates_fail_without_last_row_wins(change):
    with pytest.raises(ValidationError, match="Conflicting duplicate"):
        normalize_cells([_cell(), _cell(**change)], "synthetic")


def test_status_quality_counts_use_unique_observations_as_the_denominator():
    valid = _cell()
    suppressed = _cell(
        variable_id="B19013_001E", raw_estimate="-999999999", raw_moe=None
    )
    rows, quality = normalize_cells(
        [valid, suppressed, copy.deepcopy(suppressed)], "synthetic"
    )
    assert len(rows) == 2
    assert quality["estimate_status_counts"] == {"suppressed": 1, "valid": 1}
    assert quality["moe_status_counts"] == {"missing": 1, "valid": 1}
    assert quality["duplicates_collapsed"] == 1
    assert "unique observations" in quality["status_count_denominator"]


def test_source_urls_remove_api_keys_and_still_identify_the_request():
    cell = _cell()
    cell["source_refs"][0]["url"] += "&key=do-not-retain"
    row = normalize_cell(cell, "synthetic")
    assert "do-not-retain" not in row["source_refs_json"]
    assert "B01003_001E" in row["source_refs_json"]


@pytest.mark.parametrize(
    "refs",
    [
        None,
        [],
        ["url"],
        [{"api_key": "secret"}],
        [{"nested": {"TOKEN": "secret"}}],
        [{"kind": []}],
    ],
)
def test_missing_or_credential_containing_provenance_fails(refs):
    with pytest.raises(ValidationError):
        normalize_cell(_cell(source_refs=refs), "synthetic")


@pytest.mark.parametrize(
    "changes",
    [
        {"dataset": "unknown"},
        {"release_year": True},
        {"release_year": "2023"},
        {"variable_id": "NAME"},
        {"variable_id": "B01003_001M"},
        {"metadata": []},
        {"metadata": {"label": 1}},
        {"dataset": "dec/pl", "variable_id": "P1_001NA"},
        {"dataset": "dec/pl", "variable_id": "P1_001N"},
    ],
)
def test_malformed_identities_metadata_and_decennial_sampling_moes_fail(changes):
    with pytest.raises(ValidationError):
        normalize_cell(_cell(**changes), "synthetic")


def test_empty_input_has_explicit_zero_counts():
    rows, quality = normalize_cells([], "synthetic")
    assert rows == []
    assert quality["observation_count"] == quality["input_cell_count"] == 0
    assert quality["estimate_status_counts"] == quality["moe_status_counts"] == {}


def test_empty_input_still_requires_a_valid_evidence_classification():
    with pytest.raises(ValidationError, match="evidence"):
        normalize_cells([], "invalid")


def test_absent_field_cannot_silently_discard_a_published_annotation():
    with pytest.raises(ValidationError, match="source annotation"):
        normalize_cell(
            _cell(raw_moe=None, moe_present=False, moe_annotation="N"), "synthetic"
        )
