# Configuration reference

M3 uses TOML, which Python 3.11 reads through its standard library. Create a
configuration with `init`, then edit the file or use the interactive menu.
The configuration contains geographic and source selections, not an API key.

Run these commands with the project's Python executable:

```sh
python -m census_etl validate --config config.toml
python -m census_etl plan --config config.toml
```

`validate` checks file structure and local settings without network access.
`plan` also checks the official catalog and source metadata and writes the
resolved requests to a run manifest. It does not download the selected
statistical responses or configured bulk files.

## Configure the project

The root must contain `schema_version = 1`. Unknown options are errors so that
a misspelled setting cannot silently change the acquisition.

```toml
schema_version = 1

[project]
name = "municipal-census"
output_dir = "output"
```

| Option | Type | Default | Meaning |
| --- | --- | --- | --- |
| `schema_version` | Integer | Required | Configuration version. M3 retains configuration version `1`. |
| `project.name` | String | `"municipal-census"` | Label recorded in the run configuration. |
| `project.output_dir` | String | `"output"` | Archive destination. Relative paths resolve from the configuration file's directory. |

The output path can be absolute. On Windows, use a TOML literal string such as
`'C:\CensusData\output'` or use forward slashes. A configuration beside
`C:\CensusETL\config.toml` with `output_dir = "output"` writes to
`C:\CensusETL\output`, regardless of the shell's current directory.

## Configure network requests

```toml
[api]
key_env = "CENSUS_API_KEY"
timeout_seconds = 30
max_attempts = 3
backoff_seconds = 1
max_response_bytes = 67108864

[acquisition]
max_data_requests = 1000
allow_empty = false
```

| Option | Default | Accepted values | Meaning |
| --- | ---: | --- | --- |
| `api.key_env` | `"CENSUS_API_KEY"` | Environment variable name | Where to read your activated Census API key. This is a variable name, never the key itself. |
| `api.timeout_seconds` | `30` | Number from 1 through 300 | Socket timeout for a network operation; not a deadline for the whole run. |
| `api.max_attempts` | `3` | Integer from 1 through 6 | Attempts per request, including the first attempt. |
| `api.backoff_seconds` | `1` | Number from 0 through 30 | Initial exponential retry delay. Individual delays are capped at 30 seconds. |
| `api.max_response_bytes` | `67108864` | Integer from 1,024 through 536,870,912 | Maximum body size for one response. The default is 64 MiB; the largest configurable value is 512 MiB. |
| `acquisition.max_data_requests` | `1000` | Integer from 1 through 100,000 | Limit on planned statistical API queries. It excludes metadata requests, bulk files, and retries. |
| `acquisition.allow_empty` | `false` | Boolean | Whether to accept a valid zero-row API response with a recorded warning. |

The HTTP client retries temporary network failures and HTTP 429, 500, 502,
503, and 504 responses. It also uses a bounded `Retry-After` delay when the
server supplies one. Authentication errors and invalid source content require
correction; they are not converted into successful empty results.

Bodies are buffered in memory before they are validated and archived.
`max_response_bytes` limits a response's bytes, not total memory use. JSON
decoding and other copies can consume additional memory. The standalone
`discover` command uses its own transport defaults because it does not load a
configuration file.

## Select datasets and reporting periods

Add one `[[datasets]]` table per product. Combine that product's years and
variables in one table; repeated product identifiers are rejected.

```toml
[[datasets]]
dataset = "acs/acs5"
years = [2021, 2023]
variables = ["B01003_001E", "B19013_001E", "B25001_001E"]
include_moe = true
include_annotations = true
```

| Option | Default | Meaning |
| --- | --- | --- |
| `dataset` | Required | One of `acs/acs1`, `acs/acs5`, `dec/sf1`, `dec/dhc`, or `dec/pl`. |
| `years` | `"latest"` | Unique integer years, `"latest"`, or `"all"`. Integer inputs must be between 1990 and 2100; a year must also exist in the official catalog. |
| `variables` | Product and vintage defaults when both selections are omitted | Explicit variable identifiers. Names are checked against the chosen release's metadata. |
| `groups` | Empty | Whole detailed-table groups to expand using the release's metadata. |
| `include_moe` | `true` | Add published ACS margins of error for selected estimates. |
| `include_annotations` | `true` | Add published ACS estimate/MOE annotations and relevant Decennial count or errata annotations. |

The generated starter configuration explicitly selects the 2023 ACS 5-year
release. Its reporting period is 2019–2023. This explicit starter is different
from the parser's `"latest"` default when you omit `years`.

`latest` selects the greatest vintage currently listed for that exact product.
`all` selects every discovered vintage for that product. The catalog is fetched
at the beginning of every API plan and acquisition. Later `latest` or `all`
runs can therefore select newly published releases.

To acquire complete age and household-income distributions, use groups:

```toml
[[datasets]]
dataset = "acs/acs5"
years = [2023]
groups = ["B01001", "B19001"]
include_moe = true
include_annotations = true
```

You can combine `variables` and `groups`. The application removes overlapping
variable names and divides the selection into batches of up to 49 variables
plus `NAME`. Duplicate names within a single configured array are rejected.
If you explicitly set both selection arrays to empty, validation fails.
Omit both options to use the small built-in defaults for that product and
vintage.

The built-in education default uses B15002 before ACS 1-year vintage 2008 or
ACS 5-year vintage 2012, when B15003 was unavailable. It acquires the total
population aged 25 and over and separate male/female bachelor's-degree counts.
Later defaults select B15003's total and bachelor's-degree count. These remain
different source variables; the application does not combine them into a
harmonized measure. See [historical education sources](DATA-SOURCES.md#use-historical-education-tables).

An explicitly configured B15003 selection for all historical years fails on
vintages without that table. Use the vintage-aware defaults, explicitly select
an available historical table, or keep separate configurations for differing
source selections. The generated 2023 starter's explicit B15003 selection is
appropriate to its specified year.

When `include_moe` or `include_annotations` is false, it stops automatic
addition of the associated fields. It does not remove fields that you explicitly
listed in `variables`.

For Decennial coverage, one configuration can contain:

```toml
[[datasets]]
dataset = "dec/sf1"
years = [2000, 2010]

[[datasets]]
dataset = "dec/dhc"
years = [2020]
```

Omitting variables here uses population and housing totals. The optional
`dec/pl` defaults are vintage-aware: population only in 2000, and population
plus housing in 2010 and 2020. Explicit variable and group selections must use
each release's names. For example, a 2010 SF1 group can be `P1` even though
its count variable is `P001001`.

## Select geographic areas

Each `[[geographies]]` entry applies to every configured API dataset and year.
FIPS components must be quoted, zero-padded ASCII strings. The optional `name`
is a label for your configuration; source names remain authoritative.

```toml
[[geographies]]
level = "place"
state = "06"
code = "44000"
name = "Los Angeles"
```

| Level | Required fields | `code` width | Example predicate |
| --- | --- | ---: | --- |
| `place` | `state`, `code` | 5 | `for=place:44000&in=state:06` |
| `county` | `state`, `code` | 3 | `for=county:037&in=state:06` |
| `state` | `state`; `code` can be omitted | 2 | `for=state:06` |
| `county subdivision` | `state`, `county`, `code` | 5 | `for=county subdivision:<code>&in=state:<state> county:<county>` |

`level` defaults to `place`. State codes have two digits, and a county parent
has three. For `state`, an explicitly provided `code` must equal `state`.
For a county subdivision, the parent county is required. Other levels must
not include a `county` field.

Use `code = "*"` to request all published places, counties, or county
subdivisions within the configured parent area. State selection does not accept
a wildcard. A wildcard returns whatever the release publishes; it does not
guarantee every local government has observations in every product.

At least one geography is required when you configure an API dataset. Exactly
repeated geography selections are rejected. Overlapping selections, such as
all places in a state and one named place in the same state, can still acquire
overlapping source observations. The raw requests remain separate. M3 merges
identical repeated observations and retains their provenance; conflicting
values fail processing.

The planner validates the geographic hierarchy against the release metadata.
Actual code availability is confirmed by the data response. The application
does not resolve a municipality name to a FIPS code or infer historical boundary
changes.

## Add an official bulk file

Every bulk acquisition preserves the entire specified file. For a supported
ACS table-based file, M3 applies the configured `[[geographies]]` selections
during normalization. With no geographic selections, it processes the supported
total-component geographies in that table, including the national total.

```toml
[[bulk_files]]
name = "ACS 2024 1-year population"
url = "https://www2.census.gov/programs-surveys/acs/summary_file/2024/table-based-SF/data/1YRData/acsdt1y2024-b01003.dat"
reporting_period = "2024 ACS 1-year"
format = "acs_table"
variables = ["B01003_001E"]
# Optional: pin an expected source snapshot.
sha256 = "3f04d8c2ad77dab54085f014b795c33c19463eede4539e110247bb329d1025fd"
```

| Option | Default | Meaning |
| --- | --- | --- |
| `url` | Required | HTTPS file URL on exactly `www2.census.gov`, without a query, fragment, or directory-only path. |
| `name` | Last URL path component | Human-readable source label. |
| `reporting_period` | Empty string | Your descriptive label. For recognized ACS tables, the authoritative product and vintage come from the structured official URL; this label cannot override them. |
| `sha256` | Omitted | Optional expected 64-character SHA-256 digest. A mismatch fails validation. |
| `format` | `"auto"` | `auto` recognizes supported ACS table URLs; `acs_table` requires that format; `raw` archives an ancillary file without converting it into observations. |
| `variables` | All estimate fields in the table | Unique API-style estimate identifiers, such as `B01003_001E`. Corresponding MOEs are included when present in the file. Every selected variable must belong to the source table. |
| `geography_labels_url` | Official label URL derived from the table URL | Optional explicit HTTPS file on `www2.census.gov` containing the pipe-delimited `GEO_ID` and `NAME` fields. It must correspond to the selected product and vintage. |

At least one API dataset or bulk file is required. A bulk-only configuration
does not need geographies or an API key. Duplicate bulk URLs are rejected.
A pinned hash intentionally rejects a subsequently changed official file;
review that change before updating the expected hash.

Supported URLs have this structure:

```text
https://www2.census.gov/programs-surveys/acs/summary_file/<year>/table-based-SF/data/<1-or-5>YRData/acsdt<1-or-5>y<year>-<table>.dat
```

The planner acquires the matching official group metadata and geography label
file. These files are archived and included in observation provenance. It
validates every requested estimate identifier before acquiring the data table.
The default label URL is derived from the recognized table's product and
vintage. If you override `geography_labels_url`, verify that the file describes
the intended product and vintage yourself. The application validates its
official host and required columns; it cannot establish a generic override's
vintage from its contents.
An unrecognized file is still available through acquisition-only `fetch`, but
`run` rejects unsupported transformation unless you explicitly mark the file
as `raw`. A raw-only configuration produces no observations and requires the
empty-snapshot opt-in to publish an analytical snapshot.

Each configured geography must exist in every selected bulk table. A missing
geography fails processing with the affected table and selection. Availability
can differ between detailed tables even within the same release. Use separate
configurations if the intended selections differ by table or vintage.

The 2024 ACS 5-year geography label file exceeds the default 64 MiB response
limit. For this source, set `api.max_response_bytes = 134217728` (128 MiB) or
another justified bound. The file is buffered and decoded in memory; the body
limit is not a limit on total process memory. Prefer API acquisition for a few
small 5-year geography selections when a key is available.

## Bound normalization and empty snapshots

```toml
[processing]
max_observations = 1000000
allow_empty_snapshot = false
```

| Option | Default | Accepted values | Meaning |
| --- | ---: | --- | --- |
| `processing.max_observations` | `1000000` | Integer from 1 through 10,000,000 | Limit on assembled source observation cells before duplicate collapse. The adapter stops construction before exceeding it. |
| `processing.allow_empty_snapshot` | `false` | Boolean | Explicitly allow a complete acquisition to replace the current snapshot with zero observations. Existing rows become deletions in retained history. |

`acquisition.allow_empty` allows a published zero-row API response; it does not
automatically authorize an empty analytical snapshot. The two options protect
different stages. Neither option converts a failed request, an unsupported
bulk format, or a missing configured bulk geography into a successful result.

The current snapshot contains the complete configuration's selection. Include
all desired years and geographies in an incremental update. A configuration
with only the newest year replaces the current selection with that year and
retains older observations in history and previous generations.

## Control cached acquisitions

By default, release metadata, data responses, and bulk files can be reused
from the archive after integrity checks. API catalog discovery always runs
again. Use `run --refresh` or `fetch --refresh` to retrieve current bytes for all configured
resources and detect locally observed changes.

The cache has no time-to-live and does not use conditional HTTP requests.
A cached success is evidence that the preserved response passed validation,
not evidence that the source is unchanged today. See
[Data dictionary](DATA-DICTIONARY.md) for the recorded provenance and
[Limitations](LIMITATIONS.md) for the supported processing scope.
