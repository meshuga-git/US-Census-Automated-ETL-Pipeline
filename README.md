# CensusETL M3

Acquire, standardize, audit, and maintain historical U.S. Census data locally
with **Python 3.11**, DuckDB, Parquet, and CSV. Version **1.0.0** delivers data acquisition, analytical pipeline, acceptance reports, source replay audits, verified backup and restore, and unattended job tools. The application
uses your configuration, local storage, and Census credentials.

Start with [Quick start](docs/QUICK-START.md). On Windows, extract the complete
ZIP, run `SETUP-WINDOWS.bat`, and run `CHECK-KIT.bat`. Setup uses your existing
64-bit Python 3.11 and installs pinned packages into the project's `.venv`.
Setup needs package access or a prepared wheel directory. CHECK then runs the
acceptance suite offline and saves a report. Open `START-WINDOWS.bat` for the
interactive menu.

## Run local acceptance

After setup, run this command from the extracted project directory:

```powershell
.\.venv\Scripts\python.exe -m census_etl accept --output output/acceptance
```

On Linux or macOS, replace `.\.venv\Scripts\python.exe` with
`.venv/bin/python`. The command checks the environment, synthetic ETL updates
and failures, authentic bundled population data, source-to-output audits, and
backup and restore. It writes `acceptance-report.json` and
`acceptance-report.md` in the selected acceptance directory. Each attempt has
its own subdirectory so results can be inspected and retained.

A passing offline report establishes the checks that ran. Authenticated API
access, your exact live selection, target-platform execution, repository
handover, and client sign-off have separate status fields. Read
[Acceptance](docs/ACCEPTANCE.md) and the measured
[Verification report](docs/VERIFICATION.md).

## Inspect authentic data

The delivered `examples/processed` archive contains **52 official observations**
for Houston and Los Angeles, covering 2023 and 2024 and all six requested
subject areas. Its original downloads and two analytical generations are
included. Audit it and query its current snapshot:

```powershell
.\.venv\Scripts\python.exe -m census_etl audit --output examples/processed
.\.venv\Scripts\python.exe -m census_etl query --output examples/processed --sql "SELECT release_year, geography_name, variable_id, estimate, moe FROM observations ORDER BY release_year, geoid, variable_id"
```

The audit verifies the archive and exports, replays the current generation's
pinned source manifest, and compares all 43 observation columns. It does not
contact Census or change the selected generation. The successful audit proves
that the saved output agrees with the archived inputs and current processing
rules; it does not establish statistical comparability across vintages.

For a smaller example, run `sample --output output/official-sample`. It replays
original 2024 ACS 1-year population files for Alameda, Los Angeles, and Houston
without networking. Provenance labels this transport as `bundled_official`.
The separate `demo-etl --output output/synthetic-etl` command uses explicitly
synthetic values to demonstrate revisions and failure handling.

## Review the delivered features

| Capability | Version 1.0.0 behavior |
| --- | --- |
| Sources | Official Census API and configured official bulk downloads, with bounded requests and original-byte archives |
| Historical products | ACS 1-year and 5-year detailed tables; Decennial SF1, DHC, and PL, subject to published release metadata |
| Bulk processing | Modern ACS table-based `.dat` files with matching variable and geography metadata |
| Geography | Places, states, counties, and county subdivisions; string FIPS components and canonical Census GEOIDs |
| Topics | Population, households, income, age, education, and housing; configurable published fields and groups |
| Values and provenance | A 43-column schema, exact `DECIMAL(38,9)` values, source periods, MOEs, annotations, and source references |
| Quality | Explicit missing/suppressed/qualified statuses; identical duplicate merging and conflicting duplicate rejection |
| Updates and history | Complete selected snapshots, cached acquisitions, explicit refresh, and retained raw and observation revisions |
| Analytical outputs | Verified DuckDB, Parquet, and CSV files published together as an immutable generation |
| Audit | Complete source replay and field comparison, with original provenance and quality validation |
| Acceptance | Persisted reports for offline checks and optional isolated live checks; explicit external acceptance states |
| Operations | Noninteractive `job`, read-only `status`, refresh-enabled scheduler examples, and meaningful process exit codes |
| Recovery | Manifested ZIP backup, inspection, and verified restore to a new directory |
| Documentation | Task-oriented installation, configuration, maintenance, and handover guides |


Legacy bulk sequence files, boundary harmonization, derived rates, aggregate
MOEs, and inflation conversion require additional agreed implementation rules.

## Acquire your selected data

The public population example works without a Census API key:

```powershell
.\.venv\Scripts\python.exe -m census_etl run --config examples/bulk.toml
.\.venv\Scripts\python.exe -m census_etl audit --output output/bulk
```

For six topics across two years, use `examples/bulk-six-topics.toml`. This
selection downloads 24 source tables and filters to 13 observations per city
and year. Review the configured sources, geographies, and download limits.

The main `config.toml` selects Houston and Los Angeles from the 2023 ACS 5-year
API release, whose reporting period is 2019–2023. For this API configuration:

```powershell
.\.venv\Scripts\python.exe -m census_etl plan --config config.toml
.\.venv\Scripts\python.exe -m census_etl run --config config.toml --prompt-key
```

Use your own activated key from the
[Census registration page](https://api.census.gov/data/key_signup.html).
The hidden prompt does not save it. For unattended runs, supply the environment
variable named by `api.key_env`. Keep credentials out of configuration and Git.

To check your configuration in an isolated acceptance output, use:

```powershell
.\.venv\Scripts\python.exe -m census_etl accept --output output/client-acceptance --config config.toml --live --prompt-key
```

Live acceptance explicitly refreshes selected sources. It does not redirect
or overwrite your configured operational output. Omit `--prompt-key` for
bulk-only settings or when the configured environment already supplies the key.
Use `examples/historical.toml` to review older product and variable selections.

## Run and monitor updates

```powershell
.\.venv\Scripts\python.exe -m census_etl job --config config.toml --refresh
.\.venv\Scripts\python.exe -m census_etl status --output output
.\.venv\Scripts\python.exe -m census_etl audit --output output
```

`job` holds one writer lock through acquisition, publication, audit, and report
completion. It saves its outcome under `jobs/` and returns exit code 0 only
when the acquisition, transformation, and audit succeed. It never prompts for
input. A failed acquisition leaves the previous generation selected. If the
post-publication audit fails, the job is marked failed and the published
generation remains available for investigation; the tool does not silently
roll it back.

Use `--refresh` to check current source bytes. Otherwise, cached resources are
reused, apart from API catalog discovery. The provided scheduler examples pass
`--refresh`; no schedule is installed automatically. See
[Scheduling](docs/SCHEDULING.md) for Windows Task Scheduler and cron.

The current snapshot represents the **complete configuration for that run**.
Include every period, geography, and field you want to retain in that table.
Removing a selection records deletions from current observations while keeping
history. Identical input fingerprints reuse the existing generation.

## Back up and restore an output

```powershell
.\.venv\Scripts\python.exe -m census_etl backup --output output --destination backups/census-2026-12-19.zip
.\.venv\Scripts\python.exe -m census_etl inspect-backup --backup backups/census-2026-12-19.zip
.\.venv\Scripts\python.exe -m census_etl restore --backup backups/census-2026-12-19.zip --destination restored-census
.\.venv\Scripts\python.exe -m census_etl audit --output restored-census
```

Choose a new ZIP path and a new restore directory. Backup retains source
objects, retrieval history, manifests, analytical generations, and job reports.
It excludes the transient writer lock. Creation requires a local filesystem
that supports hard links; create the ZIP locally before copying it to a device
that does not. The default limit is 4 GiB of uncompressed files and can be
adjusted with `--max-bytes`. Read [Backup and restore](docs/BACKUP-RESTORE.md)
for validation, disk-space requirements, and recovery procedures.

## Run the automated tests

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
```

The default suite is offline and needs no Census key. Python 3.11 is the primary
tested runtime. Exact measured results and platform
boundaries are in [Verification](docs/VERIFICATION.md).

## Read the documentation

| Document | Purpose |
| --- | --- |
| [Quick start](docs/QUICK-START.md) | Install, check, and open the kit |
| [Installation](docs/INSTALLATION.md) | Prerequisites, offline wheels, and troubleshooting |
| [Configuration](docs/CONFIGURATION.md) | Supported settings and complete-snapshot semantics |
| [Data dictionary](docs/DATA-DICTIONARY.md) | Sources, observations, operational records, and reports |
| [Normalization](docs/NORMALIZATION.md) | All observation columns, value statuses, units, and periods |
| [Warehouse operations](docs/WAREHOUSE.md) | Queries, exports, publication, and revision history |
| [Acceptance](docs/ACCEPTANCE.md) | Executable checks and external acceptance states |
| [Backup and restore](docs/BACKUP-RESTORE.md) | Create, inspect, and recover archives |
| [Scheduling](docs/SCHEDULING.md) | Client-owned unattended refresh jobs |
| [Maintenance](docs/MAINTENANCE.md) | Refresh, upgrade, diagnose, and recover |
| [Handover](docs/HANDOVER.md) | Selection review, target-PC checks, and client Git transfer |
| [Data sources](docs/DATA-SOURCES.md) | Official interfaces and source qualifications |
| [Dependencies](docs/DEPENDENCIES.md) | Versions, licenses, services, and AI assistance |
| [Limitations](docs/LIMITATIONS.md) | Statistical, operational, and verification boundaries |
| [Development](docs/DEVELOPMENT.md) | Architecture, Google style, extension, and build instructions |
