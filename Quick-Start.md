# Quick start

Use CensusETL M3 (version 1.0.0) to acquire Census source data, standardize
observations, and publish a local DuckDB database with Parquet and CSV exports.
Python 3.11 is the primary test target. You can use your existing Python 3.11
installation. M3 adds source reconstruction audits, acceptance reports, verified
backups, restore, and noninteractive jobs.

## Run the kit on Windows

1. Extract the entire ZIP to a writable folder, such as
   `C:\Users\YourName\Documents\CensusETL`. Do not run files from inside the ZIP.
2. Open `SETUP-WINDOWS.bat`. Setup creates a private `.venv` directory and installs
   the pinned DuckDB and Polars runtime packages. This step needs package download
   access unless you provide local wheels. It does not change your system Python.
3. Open `CHECK-KIT.bat`. The check runs the offline acceptance suite. It tests a
   synthetic ETL workflow and the bundled official Census sample, then rebuilds
   their current observations from the archived sources for comparison. Read
   `output/acceptance/acceptance-report.md`. Every attempt keeps its own evidence.
   This step requires no API key and makes no network requests after setup.
4. Open `START-WINDOWS.bat`. Use the menu to create a configuration, inspect the
   acquisition plan, and run the complete ETL. Follow the prompts for geographic
   codes and reporting years. Enter FIPS codes as zero-padded strings, such as
   `06` for California.
5. For live API queries, enter your own activated Census API key when prompted.
   The hidden prompt keeps the key in the running process. The program does not
   save the key in the configuration or archive.
6. Review the command's summary and verification results. Inspect the selected
   generation's CSV, Parquet, database, schema, and quality report.

If Windows cannot find your installed Python, follow the full-path instructions
in [Installation](INSTALLATION.md). You do not need to install Python 3.12.

The acceptance report describes the checks that ran on that computer. A passed
offline scope does not approve the client's selected data or record contractual
sign-off. The report keeps authenticated API, Windows execution, client sign-off,
and client Git delivery as separate gates. See [Acceptance](ACCEPTANCE.md).

## Check your configuration and live access

Create and review `config.local.toml` using the menu or the commands below. Then
open `ACCEPT-LIVE-WINDOWS.bat` when you are ready to contact Census sources. The
launcher asks for your configuration path and an activated Census API key through
a hidden prompt. It runs acceptance in `output/acceptance-live`, separate from
the production output directory in the configuration.

For an explicit command-line run, use:

```powershell
.\.venv\Scripts\python.exe -m census_etl accept --output output/acceptance-live --config config.local.toml --live --prompt-key
```

Live acceptance requests fresh data for the complete configured selection. Start
with the intended municipalities, products, and years so that its result answers
the actual acceptance question. A bulk-only configuration does not need an API
key; leave the hidden prompt blank. It also cannot prove authenticated API
access. Review the generated Markdown report and every reported gate.

For a local configuration check with the offline tests, omit `--live` and
`--prompt-key`:

```powershell
.\.venv\Scripts\python.exe -m census_etl accept --output output/acceptance --config config.local.toml
```

## Try the data processing offline

Open PowerShell in the extracted project directory. Run the synthetic
end-to-end demonstration:

```powershell
.\.venv\Scripts\python.exe -m census_etl demo-etl --output output/demo-etl
.\.venv\Scripts\python.exe -m census_etl verify-analytics --output output/demo-etl
```

The demonstration checks acquisition, normalization, publication, repeated
processing, a simulated revision, and recovery from a failed acquisition. It
publishes 24 observations. Its values are synthetic test data.

To process the bundled official Census source files without a key or network
connection, run:

```powershell
.\.venv\Scripts\python.exe -m census_etl sample --output output/official-sample
.\.venv\Scripts\python.exe -m census_etl verify-analytics --output output/official-sample
```

The sample produces three 2024 ACS 1-year population observations: Alameda,
Los Angeles, and Houston, with their margins of error. It uses the same processing
pipeline and preserves the saved sources identified in its provenance manifest.
It does not replace live verification of your chosen municipalities, products, and years.
Keep synthetic, bundled sample, and live work in separate output directories.

## Create a configuration

The supplied `config.toml` is a starter example. To create your own configuration
interactively without overwriting that file, run:

```powershell
.\.venv\Scripts\python.exe -m census_etl init --config config.local.toml
.\.venv\Scripts\python.exe -m census_etl validate --config config.local.toml
```

To create the default configuration without prompts, add `--defaults` to `init`.
The command refuses to overwrite an existing file. See
[Configuration](CONFIGURATION.md) for products, geographic levels, variable
selection, historical years, and bulk source settings.

Inspect the acquisition plan before downloading statistical responses:

```powershell
.\.venv\Scripts\python.exe -m census_etl plan --config config.local.toml
```

Planning can download public Census metadata. It does not download the planned
statistical response bodies. Local `validate` does not contact the network.

## Get a Census API key

Request a free key through the
[Census API key registration page](https://api.census.gov/data/key_signup.html).
Complete the activation steps in the Census Bureau's email. The
[Census API user guide](https://www.census.gov/data/developers/guidance/api-user-guide.API_Key.html)
describes registration and activation. Use your own or your client's key.

For an interactive run, use `--prompt-key`. For unattended work, set
`CENSUS_API_KEY` in the environment of the process that launches CensusETL and
omit that flag. Do not put credentials in configuration files or Git.

## Acquire and publish your selected data

Run the complete acquisition and ETL, then reconstruct the published observations
from the raw archive to audit their values and source references:

```powershell
.\.venv\Scripts\python.exe -m census_etl run --config config.local.toml --prompt-key
.\.venv\Scripts\python.exe -m census_etl audit --output output
.\.venv\Scripts\python.exe -m census_etl status --output output
```

These examples assume the configuration's output directory is `output`. Replace
that path if you chose another directory. If you use the starter configuration,
replace `config.local.toml` with `config.toml`.

Each publication represents the complete source selection in its acquisition
manifest. It does not accumulate every query ever made in that directory. If you
remove a geographic area or year from the selection, the next successful
publication removes those observations from the current table and retains the
previous values in history. Use separate output directories for independent
projects.

An incomplete acquisition cannot replace the current analytical generation.
Review the reported error, correct the configuration or connection problem, and
rerun the command.

For unattended operation, provide the configured key environment variable and
use `job`. This command acquires, publishes, audits, and saves one operational
report without prompting. `--refresh` requests source responses again to detect
revisions:

```powershell
.\.venv\Scripts\python.exe -m census_etl job --config config.local.toml --refresh
```

The job report is saved under `output/jobs/`. Review [Scheduling](SCHEDULING.md)
before installing a user-owned schedule. Setup and acceptance do not install one.

The audit occurs after publication. If it fails, the job fails but does not
automatically roll back the published generation. Inspect its evidence before
using the data downstream. See [Maintenance](MAINTENANCE.md) for recovery.

## Query the local database

Use the `observations` relation for the current standardized observations:

```powershell
.\.venv\Scripts\python.exe -m census_etl query --output output --sql "SELECT geography_name, geoid, variable_id, estimate, moe, estimate_status FROM observations ORDER BY geoid, variable_id LIMIT 20"
```

Count observations by estimate status:

```powershell
.\.venv\Scripts\python.exe -m census_etl query --output output --sql "SELECT estimate_status, count(*) AS observations FROM observations GROUP BY estimate_status ORDER BY estimate_status"
```

The query command accepts one read-only `SELECT` or `WITH` query and limits its
returned rows. It disables external access and rejects writes, external file reads, extension
loading, and multiple statements. Use the saved exports for analysis in other
tools. See [Warehouse](WAREHOUSE.md) for detailed query and export behavior.
Read [Data dictionary](DATA-DICTIONARY.md) before comparing products or
interpreting missing estimates and margins of error.

Query output is JSON. These conversions preserve values that JSON cannot express
as native scalar types:

| SQL result type | JSON representation |
| --- | --- |
| Decimal | A string containing all decimal digits. |
| Date, time, or timestamp | An ISO-formatted string. |
| UUID | A canonical identifier string. |
| Binary value | A hexadecimal string prefixed with `0x`. |
| Interval | Duration text, such as `2 days, 0:00:00.000003`. |
| Null | JSON `null`. |

If a query produces another unsupported value or a nonfinite number, the command
reports an error. Cast the relevant expression to `VARCHAR` or replace the
nonfinite value before running it again.

## Reprocess saved data and check for revisions

Transform the latest complete acquisition without making network requests:

```powershell
.\.venv\Scripts\python.exe -m census_etl transform --output output
```

To transform a specific complete acquisition, add `--run-id` followed by the run
identifier from its acquisition manifest. Repeating the same complete source
selection reuses its analytical generation when it matches the current input
fingerprint.

A normal `run` reuses cached source responses. To request the source responses
again and compare their current contents, run:

```powershell
.\.venv\Scripts\python.exe -m census_etl run --config config.local.toml --refresh --prompt-key
```

A refresh can publish a new generation when its inputs change. The database
retains observation history and reports inserted, changed, removed, and
unchanged observations. Local change detection does not create an official
Census revision identifier when the source does not publish one.

## Find the output files

The command's receipt reports the active generation and its artifact paths.
`analytics/current.json` identifies the current complete generation. Keep the
whole output directory when backing up or moving a project.

| File | Purpose |
| --- | --- |
| `census.duckdb` | Current observations, observation history, and ETL audit tables. |
| `observations.parquet` | Typed current observations for analytical tools. |
| `observations.csv` | Current observations in an interoperable text format. |
| `schema.json` | Column names, types, schema version, and CSV import conventions. |
| `quality.json` | Normalization and data quality results. |
| `source-manifest.json` | Input provenance and the acquisition selection. |
| `manifest.json` | Publication metadata and artifact integrity information. |

FIPS codes and GEOIDs are strings. Import those CSV columns as text to preserve
leading zeroes. The CSV format uses an unquoted `\N` for null and quotes nonnull
values; use the supplied schema when loading the CSV back into an analytical
tool. A blank source string and a null remain distinct.

## Back up and test recovery

Create a new backup outside the output directory, inspect it, and restore it to
a new folder:

```powershell
.\.venv\Scripts\python.exe -m census_etl backup --output output --destination backups/before-update.zip
.\.venv\Scripts\python.exe -m census_etl inspect-backup --backup backups/before-update.zip
.\.venv\Scripts\python.exe -m census_etl restore --backup backups/before-update.zip --destination restored-output
.\.venv\Scripts\python.exe -m census_etl audit --output restored-output
```

Existing backup files and restore directories are refused. Keep source code and
configuration separately if they live outside the backed-up output. See
[Maintenance](MAINTENANCE.md) for filesystem requirements, size limits, and M2
upgrade instructions.

## Use Linux or macOS

Run these commands from the extracted directory:

```sh
sh setup.sh
sh check-kit.sh
sh start.sh
```

Run `sh accept-live.sh` separately when you are ready to perform live acceptance.

For the command examples above, replace `.\.venv\Scripts\python.exe` with
`.venv/bin/python`. You do not need to activate the virtual environment.

See [Installation](INSTALLATION.md) for offline package setup, development tests,
and troubleshooting. See [Maintenance](MAINTENANCE.md) for updates, backups,
recovery, and upgrade instructions. See [Handover](HANDOVER.md) for the target
computer acceptance checklist and delivery into your own Git repository.
