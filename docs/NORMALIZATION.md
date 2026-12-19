# Normalize and interpret Census observations

M3 converts each requested source estimate or count into one observation. Each
observation keeps its original scalar values, annotations, metadata, and source
references alongside typed values. This document explains how to use those
records without losing their statistical qualifications.

## Identify an observation

The observation key consists of these fields:

1. `dataset`: The exact Census product, such as `acs/acs5` or `dec/pl`.
2. `release_year`: The dataset vintage in the Census API path.
3. `geography_level`: The geographic entity type.
4. `geoid`: The string identifier constructed from geographic components.
5. `variable_id`: The source estimate or count variable.

`observation_id` is the SHA-256 digest of that ordered key. ACS one-year and
five-year observations have different identities even when the year, geography,
and variable match. A different vintage also produces a different identity.

`release_year` names the Census dataset vintage. It is not the year in which the
application downloaded the data, and it is not necessarily the calendar year in
which Census published the release. The source references preserve acquisition
information separately.

## Read estimates and margins of error

Use `estimate_status` and `moe_status` before using either numeric column. A null
numeric value can have several meanings. The application does not collapse
those meanings into a generic missing-value code.

| Source value or annotation | Applicable field | Status | Numeric output |
| --- | --- | --- | --- |
| Finite ordinary number | Estimate or MOE | `valid` | Exact decimal |
| Source null, empty string, or `null` scalar | Estimate or MOE | `missing` | Null |
| Field omitted from the source selection | Estimate or MOE | `not_provided` | Null |
| `-666666666` or `-` | ACS estimate | `not_computable` | Null |
| `-999999999` or `N` | ACS estimate or MOE | `suppressed` | Null |
| `-888888888` or `(X)` | ACS estimate or MOE | `not_applicable_or_unavailable` | Null |
| `-222222222` or `**` | ACS MOE | `not_computable` | Null |
| `-333333333` or `***` | ACS MOE | `open_ended_median` | Null |
| Numeric median whose MOE identifies an open-ended interval, without an available bound annotation | ACS estimate | `open_ended_median` | Null; bound fields remain null |
| `-555555555` or `*****` | ACS MOE | `controlled` | Null |
| Median with a trailing `+` or `-` | ACS estimate | `bounded` | Null; use the bound fields |
| Nonempty annotation without a supported interpretation | Estimate or MOE | `annotated_uninterpreted` | Null |
| Decennial count without a sampling MOE | MOE | `not_applicable` | Null |

The six ACS special values follow the Census Bureau's
[estimate and annotation notes](https://www.census.gov/data/developers/data-sets/acs-1year/notes-on-acs-estimate-and-annotation-values.html).
Historical spellings such as `-666666666.0` and `-666666666.00` receive the same
status. The original spelling remains in the corresponding raw column. The
application rejects a documented special value used in the wrong field, such
as a controlled-MOE marker in an estimate.

When an annotation has content, it takes precedence over the numeric source
field. This follows the Census Bureau's
[variable and annotation guidance](https://www.census.gov/data/developers/data-sets/acs-1year/data-notes.html).
For example, a numeric source value with annotation `N` becomes a suppressed
observation. An unknown annotation remains visible in its original column and
adds an `estimate_annotation_uninterpreted` or `moe_annotation_uninterpreted`
quality flag. The application does not use the numeric source field as an
unqualified estimate in that case.

A controlled MOE remains null with status `controlled`; it is not replaced by
zero. A published numeric zero has status `valid`. These records therefore
remain distinguishable even if a later analysis deliberately treats a controlled
MOE as zero under the Census guidance.

The ACS confidence level is stored as the decimal `0.9`, meaning 90 percent.
This field describes the source's published MOE convention, including when an
individual MOE is missing or has a special status. It is null for Decennial
records. See the Census Bureau's
[ACS accuracy documentation](https://www2.census.gov/programs-surveys/acs/tech_docs/accuracy/ACS_Accuracy_of_Data_2023.pdf)
for the confidence-level convention and its interpretation.

### Use bounds separately

A median marked `250,000+` produces this representation:

```text
estimate = null
estimate_status = "bounded"
bound_value = 250000.000000000
bound_direction = "lower"
estimate_annotation = "250,000+"
```

The threshold describes the lower edge of the open-ended interval. A median
marked `2,500-` instead has `bound_value = 2500.000000000` and
`bound_direction = "upper"`. Neither threshold is an ordinary point estimate.
The application also recognizes those forms when they appear directly in the
raw scalar. It preserves the entire original string and does not derive a
point estimate or a confidence interval from a bound.

A bulk source can contain a numeric median and the MOE value `-333333333`
without an estimate annotation. That MOE identifies an open-ended median even
though the available fields do not establish the bound's direction or threshold.
M3 sets the ordinary estimate to null, uses `estimate_status = open_ended_median`,
and adds the `estimate_bound_unavailable` quality flag. It preserves the raw
numeric scalar and leaves `bound_value` and `bound_direction` null. An explicit
bound annotation retains the `bounded` interpretation described above. Other
MOE statuses do not by themselves reclassify a valid point estimate as a bound.

### Keep exact numbers

`estimate`, `moe`, `moe_confidence_level`, and `bound_value` use
`DECIMAL(38,9)`: up to 29 integer digits and nine fractional digits. Source
numbers never pass through a binary floating-point value during normalization.
Trailing zeroes can be added to meet the storage scale without changing the
number. The application rejects values that require rounding, exceed the
decimal range, or contain nonfinite or malformed numeric text.

Known count variables must contain nonnegative integers. Numeric MOEs must be
nonnegative. Negative income values are not treated as generic missing markers;
only the documented ACS special values receive special statuses.

## Preserve reporting periods and geography

| Product | Period fields | Reference date |
| --- | --- | --- |
| ACS one-year | Start and end are the dataset year; `period_kind = acs_1_year` | Null |
| ACS five-year | Start is dataset year minus four; end is dataset year; `period_kind = acs_5_year` | Null |
| Decennial | Start and end are the census year; `period_kind = decennial` | April 1 of that year |

ACS observations describe periods. The application does not label a five-year
estimate as a point-in-time observation. See the Census Bureau's
[period-estimate explanation](https://www.census.gov/newsroom/blogs/random-samplings/2022/03/period-estimates-american-community-survey.html)
for the distinction between ACS periods and Decennial reference dates.

Geographic identifiers remain strings throughout normalization and storage.
The normalizer accepts these component forms:

| Level | Required components | Example `geoid` | Summary level |
| --- | --- | --- | --- |
| United States, when supplied by an adapter | National code `1` | `1` | `010` |
| State | Two-digit state code | `01` | `040` |
| County | Two-digit state and three-digit county code | `01003` | `050` |
| County subdivision | State, county, and five-digit subdivision code | `0900100100` | `060` |
| Place | Two-digit state and five-digit place code | `0100124` | `160` |

Components must already have their required widths. The normalizer rejects
numeric components and missing zeroes instead of guessing their original form.
`census_geoid` uses a canonical long Census-style prefix, such as
`1600000US0100124`. `source_geoid` retains the original `GEO_ID` when the adapter
has one, including supported historical forms such as `16000US0100124`.
The application checks an available source identifier against the geographic
components. It rejects conflicting summary levels, components, and unsupported
geographic-component suffixes.

`geography_reference_year` records the dataset vintage. It does not establish
an exact boundary effective date. `boundary_harmonized` is always false in M3.
A municipality that has the same code in two releases may have changed its
boundaries or name. The application does not apply crosswalks, area-weighted
interpolation, or historical boundary reconstruction.

### Check availability for each detailed table

A municipality's appearance in the population table does not establish that it
appears in every selected detailed table. Check each source table for the
requested period and geography. M3 requires every configured bulk geographic
selection to match a row in each selected table. If a selection is absent, the
error identifies the dataset, year, table, geographic level, state, code, and
parent county. The transformation fails instead of silently publishing an
incomplete set of topics. Review that error and the original source before
changing the geographic or table selection.

## Read topics and units

The following reviewed table mappings cover the representative ACS selections.
The variable label, concept, and universe remain source metadata; the application
does not replace them with a common historical label.

| ACS table | Topic | Unit |
| --- | --- | --- |
| `B01003` | Population | Persons |
| `B11001` | Households | Households |
| `B19001` | Income distribution | Households |
| `B19013` | Median household income | USD |
| `B01001` | Age counts | Persons |
| `B01002` | Median age | Years |
| `B15002`, `B15003` | Education | Persons |
| `B25001`, `B25002` | Housing and occupancy | Housing units |
| `B25003` | Tenure | Occupied housing units |
| `B25064` | Median gross rent | USD |
| `B25077` | Median home value | USD |

These units follow the published table concepts and universes in the
[Census ACS detailed-table metadata](https://api.census.gov/data/2023/acs/acs5/groups.html).
For example, the cells in `B19001` count households in income intervals; the
cells are not dollar amounts merely because the table title mentions income.
The same caution applies to age distributions and housing statistics.

For Decennial data, the representative total-population variables `P001001`,
`P1_001N`, and `PL001001` use persons. Total-housing variables `H001001` and
`H1_001N` use housing units. Other variables remain `unit = unknown`,
`topic = other`, and carry a `unit_unknown` quality flag unless a reviewed mapping
exists. A `P` prefix alone does not establish a variable's unit. Nonempty
Decennial annotation or errata values remain explicitly uninterpreted.
This rule includes an `ERR` value of `0`: M3 retains it as source text and does
not assume that it means no erratum. Its associated point estimate stays null
until the annotation's meaning has been verified for that product and vintage.

`dollar_basis_year` is the reporting end year for the reviewed median household
income and median gross rent tables. It is null for counts and median age.
Median home value has unit USD but a null dollar basis year: Census does not
apply the same multiyear inflation adjustment to home value. The
[Census explanation of period estimates](https://www.census.gov/newsroom/blogs/random-samplings/2022/03/period-estimates-american-community-survey.html)
describes this exception. M3 performs no additional inflation adjustment and
does not make amounts from different dollar years directly comparable.

## Handle duplicates and revisions

Within a transformation, identical observation identities with identical content
collapse into one row. The row combines and deduplicates their source references
and records each acquisition method. If the same identity has conflicting
numeric values, statuses, annotations, raw values, or metadata, transformation
fails. The application does not silently choose the first or last record.

`record_hash` identifies an observation's normalized content. It includes the
original scalar and annotation text, statistical statuses, metadata, period,
geographic fields, and evidence classification. It excludes source references,
the acquisition method, the source-specific `GEO_ID` spelling, and the hash
itself. New retrieval timestamps therefore do not create an observation revision
by themselves. A changed raw spelling can create a revision even when its parsed
number is equal. Decimal padding added by storage does not change the hash.

The warehouse uses this content hash to compare a complete current selection
with the previous selection. See [WAREHOUSE.md](WAREHOUSE.md) for generation,
transaction, export, and revision-history behavior. A changed selection is not
equivalent to a revised Census value; use the generation manifests and source
references to distinguish those situations.

## Inspect quality results

`normalize_cells()` returns the ordered observations and a quality dictionary.
The quality dictionary includes:

- `input_cell_count`: The number of cells supplied by the source adapters.
- `observation_count`: The number of unique normalized observations.
- `duplicates_collapsed`: The number of additional identical cells removed.
- `estimate_status_counts` and `moe_status_counts`: Counts over unique observations.
- `quality_flag_counts`: Counts of each flag over unique observations.
- `status_count_denominator`: An explicit description of that denominator.
- `evidence_type`: `live` for official source bytes or `synthetic` for test fixtures.
- `numeric_precision`: The exact decimal storage policy.

The counts describe the selected observations. They do not estimate how many
unrequested Census cells or unsupported municipalities are missing. A published
null row, an omitted companion, a rejected malformed source, and an unrequested
variable are different conditions.

## Use the schema dictionary

`schema.json` records the schema version, ordered SQL types, primary key, and
identity fields for each publication. The following dictionary describes the
43 observation columns.

| Columns | Meaning |
| --- | --- |
| `observation_id` | SHA-256 observation identity |
| `record_hash` | SHA-256 normalized-content identity |
| `dataset`, `release_year` | Exact source product and dataset vintage |
| `period_start_year`, `period_end_year`, `period_kind` | Reporting period and type |
| `reference_date` | Decennial reference date as ISO text; null for ACS |
| `geography_level`, `summary_level` | Geographic entity type and Census summary level |
| `state_fips`, `county_fips`, `place_fips`, `county_subdivision_fips` | Applicable geographic component strings; other components are null |
| `geoid`, `census_geoid`, `source_geoid` | Component identifier, canonical long identifier, and original source identifier |
| `geography_name` | Source name when available |
| `geography_reference_year`, `boundary_harmonized` | Dataset geographic reference label and harmonization indicator |
| `variable_id`, `table_id` | Exact source variable and release-specific table group |
| `label`, `concept`, `universe` | Available source metadata; absent fields stay null |
| `topic`, `unit`, `dollar_basis_year` | Reviewed semantic mapping and applicable dollar basis |
| `estimate`, `moe`, `moe_confidence_level` | Exact numeric result, margin, and confidence convention |
| `estimate_status`, `moe_status` | Interpretation of each numeric result |
| `raw_estimate`, `raw_moe` | Original source scalar strings or null |
| `estimate_annotation`, `moe_annotation` | Original annotation strings or null |
| `bound_value`, `bound_direction` | Threshold and `lower` or `upper` for a bounded median |
| `quality_flags_json` | Sorted JSON array of interpretation flags |
| `source_refs_json` | Deduplicated JSON provenance references without authentication fields |
| `source_methods` | Comma-separated acquisition methods, such as `api,bulk` |
| `evidence_type` | Official-source or synthetic evidence classification |

## Extend a semantic mapping

To add a reviewed unit mapping, check the official table metadata for every
relevant vintage, update `_KNOWN_ACS` or `_semantics()` in `normalize.py`, and
add a test that distinguishes the new unit from related counts or amounts.
Preserve unknown units until the table's meaning is verified. To change an
exported field or type, update `schema.py`, review migration implications,
increment the schema version when appropriate, and test all three output
formats before publishing the change.

Run the focused checks from the project directory:

```bash
python -m pytest tests/test_normalize.py tests/test_schema.py
python -m ruff check src/census_etl/normalize.py src/census_etl/schema.py
```

Use the project's Python 3.11 environment with the M3 dependencies installed.
The tests include unknown annotations, bounded medians, exact large decimals,
all six ACS special values, duplicate conflicts, identifier widths, and Parquet
round trips. The broader project suite checks acquisition and publication.
