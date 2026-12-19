# Data sources

This document identifies the official sources used by M3. The source review
and the bundled official samples were retrieved on December 19, 2026.

M3 preserves original source bytes and metadata, and creates a separate
standardized analytical representation. Special values have explicit statuses;
source values remain available beside normalized numbers. Historical boundary
alignment, derived statistics, and cross-release measure harmonization require
separate statistical rules and are outside this implementation.

## Discover releases

The application reads the [Census API discovery catalog](https://api.census.gov/data.json).
It matches `c_dataset` exactly and uses `c_vintage` as the reporting-period end
year. For example, `acs/acs5` excludes the separate profile, subject, and
microdata products beneath that path.

Explicit years give reproducible release selections. The `latest` and `all`
options resolve against the catalog retrieved for the run. They do not predict
when another release will be published. Every API plan or acquisition fetches
the catalog again, including runs that reuse cached statistical responses.
This keeps discovery current and means an ordinary cached API run still needs
network access. The offline demonstration uses a separate synthetic catalog.

| Dataset identifier | Source product | Historical conventions |
| --- | --- | --- |
| `acs/acs5` | ACS 5-year detailed tables | The first release ends in 2009 and represents 2005–2009. |
| `acs/acs1` | ACS 1-year detailed tables | Releases begin in 2005. Standard 2020 estimates are unavailable. Geographic coverage is more limited than ACS 5-year coverage. |
| `dec/sf1` | Decennial Summary File 1 | Supports the 2000 and 2010 products discovered in the catalog. |
| `dec/dhc` | Decennial Demographic and Housing Characteristics File | The supported product is the 2020 DHC release. |
| `dec/pl` | Decennial redistricting data | Variable names differ between the 2000, 2010, and 2020 releases. |

Official product inventories:

- [ACS 5-year API datasets](https://www.census.gov/data/developers/data-sets/acs-5year.html)
- [ACS 1-year API datasets](https://www.census.gov/data/developers/data-sets/acs-1year.html)
- [Decennial Census API datasets](https://www.census.gov/data/developers/data-sets/decennial-census.html)

## Authenticate data queries

The [Census API query limits](https://www.census.gov/data/developers/guidance/api-user-guide.Query_Limits.html)
require an API key for data queries and limit an ordinary query to 50 requested
variables. The application splits larger selections into requests that respect
that limit. Geography fields returned automatically by the API are separate
from the requested variable list.

Obtain and activate your own free key through the
[Census API key registration page](https://api.census.gov/data/key_signup.html).
The application receives the key from the configured environment variable.
The default variable is `CENSUS_API_KEY`. Do not put a key in a source URL or
commit it to Git.

During this delivery, catalog and metadata requests succeeded without a key.
An unauthenticated statistical query returned an HTTP 200 HTML page titled
**Missing Key**, rather than a statistical JSON array. HTTP success alone is
therefore not sufficient validation of a data response.

The live statistical API test requires the client's activated key. No key was
supplied for this delivery, so authenticated statistical responses were not
verified against the live API. Public bulk files were downloaded and processed
end to end, including direct source comparisons for all 52 selected observations
in the two-year, six-topic example. See [Verification](VERIFICATION.md).

## Preserve variable definitions and annotations

Each supported release exposes its variables and geography metadata:

```text
https://api.census.gov/data/{year}/{dataset}/variables.json
https://api.census.gov/data/{year}/{dataset}/groups/{group}.json
https://api.census.gov/data/{year}/{dataset}/geography.json
```

The exact release metadata determines which variables can be requested. Names,
labels, universes, groups, and annotations can change between releases.

For ACS detailed-table estimates, a name ending in `E` identifies an estimate.
Its related `M`, `EA`, and `MA` fields represent the margin of error, estimate
annotation, and margin annotation. The application adds available companion
fields when the relevant configuration options are enabled. Missing optional
companions produce warnings. Missing explicitly requested fields cause a
configuration error.

The top-level variable metadata can declare a companion in an `attributes`
string without including a separate dictionary for that companion. Group
metadata commonly includes the separate dictionaries. The application honors
both representations. For example, the 2010 Summary File 1 metadata declares
`P001001ERR`, an errata field, as an attribute of `P001001`; the 2020 DHC
metadata declares `P1_001NA` as an attribute of `P1_001N`.

Official examples verified for this implementation:

- [2024 ACS population group metadata](https://api.census.gov/data/2024/acs/acs5/groups/B01003.json)
- [2010 Summary File 1 population group metadata](https://api.census.gov/data/2010/dec/sf1/groups/P1.json)
- [2020 DHC variable metadata](https://api.census.gov/data/2020/dec/dhc/variables.json)

### Select topics

The starter configuration selects representative variables across the six
requested topics. Selecting a total from a distribution table does not acquire
that table's whole distribution. Select the whole group when you need every
published category.

| Topic | Representative groups | Example use |
| --- | --- | --- |
| Population | `B01003` | Total population estimate. |
| Households | `B11001` | Household total or household composition. |
| Income | `B19013`, `B19001` | Median household income or income distribution. |
| Age | `B01002`, `B01001` | Median age or population by sex and age. |
| Education | `B15003`; historical `B15002` | Educational attainment for the population aged 25 and over. `B15002` separates attainment categories by sex. |
| Housing | `B25001`, `B25002`, `B25003`, `B25064`, `B25077` | Units, occupancy, tenure, gross rent, and owner-occupied home value. |

Use the release's labels and universes when interpreting these observations.
The configured topic names are not a guarantee that two releases have identical
definitions. Available groups can be checked in the
[2024 ACS 5-year group inventory](https://api.census.gov/data/2024/acs/acs5/groups.html).

### Use historical education tables

The education default changes with the source vintage. B15003 first appears
in the 2008 ACS 1-year product and the 2012 ACS 5-year product. It is absent
from the earlier products. The [2012 ACS 5-year table changes](https://www.census.gov/programs-surveys/acs/technical-documentation/table-and-geography-changes/2012/5-year.html)
explicitly identify that introduction. The
[2007 ACS 1-year groups](https://api.census.gov/data/2007/acs/acs1/groups.json)
and [2008 ACS 1-year groups](https://api.census.gov/data/2008/acs/acs1/groups.json)
show the corresponding 1-year transition.

For those earlier releases, the built-in defaults select:

| Variable | Published observation |
| --- | --- |
| `B15002_001E` | Total population aged 25 and over in the table's universe. |
| `B15002_015E` | Male population aged 25 and over whose educational attainment is a bachelor's degree. |
| `B15002_032E` | Female population aged 25 and over whose educational attainment is a bachelor's degree. |

These definitions were checked against
[2005 ACS 1-year metadata](https://api.census.gov/data/2005/acs/acs1/groups/B15002.json)
and [2009 ACS 5-year metadata](https://api.census.gov/data/2009/acs/acs5/groups/B15002.json),
as well as the 2012 and 2024 ACS 5-year metadata. The source categories mean
a bachelor's degree as the reported attainment level, not a bachelor's degree
or higher.

M3 preserves the male and female counts as separate source variables. It does
not add them, calculate a combined margin of error, rename them as B15003, or
certify a harmonized historical series. Later defaults use `B15003_001E`
and `B15003_022E`. Explicit variable selections are never silently replaced;
requesting B15003 for an unavailable vintage fails source validation.

## Acquire official bulk files

The application downloads configured HTTPS files from `www2.census.gov` and
preserves their original bytes, source URLs, and SHA-256 hashes. M3 transforms
modern ACS table-based `.dat` files. Legacy sequence files and Decennial bulk
formats need separate adapters; use the supported API products for those
historical selections. Ancillary files can be explicitly marked `format="raw"`.

The [ACS Summary File documentation](https://www.census.gov/programs-surveys/acs/data/summary-file.html)
describes the table-based files and the accompanying table and geography labels.
The sequence-based format is documented separately for data years 2005–2021.
The formats are different source interfaces; one parser should not be assumed
to handle both.

The bundled official data sample is the full 2024 ACS 1-year population table:

[acsdt1y2024-b01003.dat](https://www2.census.gov/programs-surveys/acs/summary_file/2024/table-based-SF/data/1YRData/acsdt1y2024-b01003.dat)

This pipe-delimited source file contains `GEO_ID`, `B01003_E001`, and
`B01003_M001`. It includes more geographic areas than a selected municipality
configuration. M3 archives the whole file and filters its selected total-component
geographic rows during transformation. It maps `B01003_E001` to API-style
`B01003_001E` and associates the matching margin of error.

The exact downloaded sample is 240,811 bytes. Its SHA-256 hash is
`3f04d8c2ad77dab54085f014b795c33c19463eede4539e110247bb329d1025fd`.
The accompanying provenance file records the source, retrieval timestamp,
and available response headers. A later official replacement can have a
different hash; this hash identifies the bundled snapshot.

The offline `sample` command also uses the matching
[2024 ACS 1-year B01003 metadata](https://api.census.gov/data/2024/acs/acs1/groups/B01003.json)
and [2024 ACS 1-year geographic labels](https://www2.census.gov/programs-surveys/acs/summary_file/2024/table-based-SF/documentation/Geos20241YR.txt).
These are product-matched inputs. The separate bundled ACS 5-year metadata is
retained as historical acquisition evidence and is not substituted for the
1-year sample's definition.

`examples/bulk-six-topics.toml` selects 12 source tables in each of 2023 and
2024: B01003, B11001, B19013, B19001, B01001, B01002, B15003, B25001, B25002,
B25003, B25064, and B25077. It produces 13 observations for each city/year
because B15003 supplies both its universe total and bachelor's-degree count.
The table labels define the meaning of each observation; selecting a total
does not claim that a whole distribution has been acquired into the output.

## Interpret statistical qualifications

The implementation follows the Census Bureau's
[ACS estimate and annotation guidance](https://www.census.gov/data/developers/data-sets/acs-1year/notes-on-acs-estimate-and-annotation-values.html).
It distinguishes unavailable, suppressed, not computable, controlled, and
open-ended results. It retains special source strings and avoids substituting
ordinary zeroes for missing values. Unknown annotations are preserved and
flagged rather than guessed. See [Normalization](NORMALIZATION.md) for the
mapping and confidence convention.

Bulk table files can contain fewer annotation fields than the API interface.
M3 preserves the information actually present. It does not infer an unknown
bound direction or missing annotation from a numeric value alone. A nonempty
Decennial errata annotation is retained as uninterpreted unless a reviewed
mapping exists.

## Interpret periods and geography

An ACS 5-year vintage represents five years of collected observations. It is
not a single-year count. ACS 1-year and 5-year estimates have different periods
and coverage. Decennial counts have a different statistical basis.

The Census Bureau recommends comparing nonoverlapping ACS 5-year periods and
provides [comparison guidance](https://www.census.gov/programs-surveys/acs/guidance/comparing-acs-data.html).
The [2020 ACS release guidance](https://www.census.gov/programs-surveys/acs/data/experimental-data.html)
explains why the standard 2020 ACS 1-year estimates were replaced by
experimental products. The application does not substitute experimental estimates.

FIPS codes remain strings so leading zeroes are preserved. A Census place is
not necessarily an incorporated municipality. Some local governments are
represented by county subdivisions. Source vintages and returned names must
be retained when studying changing boundaries. M3 does not treat a shared
GEOID as proof of constant boundaries or compute a historical crosswalk.

## Separate official samples from test fixtures

`examples/official/` contains actual bytes retrieved from the Census Bureau.
`PROVENANCE.json` supplies a hash for each file. Historical education metadata
documents vintage-specific variable selection. The three files used by `sample`
also reside under `src/census_etl/resources/official` so they remain available
in an installed wheel. The copies have identical bytes and provenance.

The archive evidence label `live` means authentic official data. Read
`source_mode` to distinguish a new `network` acquisition from
`bundled_official` replay. A replay retains the original source retrieval
timestamp. It does not assert that the source is unchanged on the replay date.

Offline workflow fixtures elsewhere in the package are synthetic and are
labeled as such. They exercise repeatable acquisition and failure behavior;
their values must not be presented as official municipal statistics.
