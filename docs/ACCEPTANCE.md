# Run technical acceptance

Use M3 acceptance to check installation, repeatable ETL, original bundled
Census values, source reconstruction, and backup recovery on your machine.
The default command runs without networking. It writes machine-readable JSON
and a Markdown report, including any failed checks.

Python 3.11 is the primary supported test target. Run the commands below from
the extracted project after completing [INSTALLATION.md](INSTALLATION.md).
Use the project's installed environment for `python`.

## Run the offline checks

Choose an empty directory dedicated to acceptance, then run:

```bash
python -m census_etl accept --output output/acceptance
```

The command returns exit code `0` when every requested technical check passes
and `2` when a check fails. Review these files:

- `output/acceptance/acceptance-report.json` contains the latest complete report.
- `output/acceptance/acceptance-report.md` presents the same result for review.
- `output/acceptance/attempts/<attempt_id>/` preserves this attempt's reports,
  synthetic output, original-data sample, backup, and restored sample.

The acceptance marker identifies a directory reserved for these checks.
Rerunning the command there creates a new attempt and updates the two latest
reports. Earlier attempts remain available. The application refuses a
populated directory without its valid acceptance marker and refuses symbolic
links at its report and attempt paths. Do not select your production output
as the acceptance destination.

An interruption records `status = "interrupted"` when the process can handle
the interrupt and save its report. A forced termination or storage failure
can leave the latest saved checkpoint with `status = "running"`. Such a
checkpoint is incomplete evidence. A failed directory-safety or lock check
occurs before the application can safely create an acceptance report; use the
CLI error to choose a valid destination or resolve the active writer.

## Understand the offline checks

| Check | Executed behavior | Evidence in the report |
| --- | --- | --- |
| `runtime` | Load the tested Python, DuckDB, and Polars environment and exercise local operations | Actual runtime versions, operating system, executable, and TLS runtime |
| `synthetic_etl` | Acquire and publish 24 fixture observations; repeat an unchanged selection; process changed values; preserve the current generation after a simulated acquisition failure | Initial, repeat, revision, and failure run identifiers; observation and change counts |
| `synthetic_audit` | Reconstruct all current fixture observations from their archived sources | 24 observations, 43 columns per observation, and 1,032 exact field comparisons |
| `official_sample` | Process the bundled original 2024 ACS 1-year population table and compare known estimates and margins of error | Three municipalities and six known source scalars |
| `official_audit` | Reconstruct the original-data sample and verify its provenance and exports | Three observations, 129 exact field comparisons, source references, and integrity results |
| `recovery` | Create and inspect a backup, restore it to a new directory, and audit the restored output | Backup identifier, file counts, integrity receipts, preserved generation identifier, and restored observation count |

The bundled population check expects these original source values:

| Municipality | GEOID | Estimate | Margin of error |
| --- | --- | ---: | ---: |
| Alameda, California | `0600562` | 78,807 | 46 |
| Los Angeles, California | `0644000` | 3,878,718 | 69 |
| Houston, Texas | `4835000` | 2,387,910 | 2,025 |

The bundled files and their original URLs, retrieval timestamps, and hashes
are documented in
[PROVENANCE.json](../src/census_etl/resources/official/PROVENANCE.json). Replaying
these bytes checks original published data without making a new request. In
the existing schema, `evidence_type = "live"` identifies actual source data;
`source_mode = "bundled_official"` identifies this offline replay. Inspect both
fields when interpreting evidence.

Synthetic values exercise the application and are labeled `synthetic`. They
do not establish the accuracy of a Census measurement or availability of a
client's requested municipality, year, or table. The known-value sample is
limited to its three places, one release, and one population variable.

## Validate your selection locally

Add a client configuration to check its syntax and supported local options:

```bash
python -m census_etl accept --output output/acceptance --config config.toml
```

This adds the `configuration` result and a public configuration snapshot to
the report. It does not request the selected sources or create the configured
production output. A valid configuration does not prove that a table exists
for every selected place and historical year. Use the explicit live check to
test current source availability.

## Check fresh live sources

For an API selection, use an activated Census key through the hidden prompt:

```bash
python -m census_etl accept --output output/acceptance --config config.toml --live --prompt-key
```

Alternatively, supply the key in the environment variable named by the
configuration's `key_env` setting and omit `--prompt-key`. The default name is
`CENSUS_API_KEY`. The application receives the key in memory, excludes it from
source records and reports, and redacts supplied credential values from
reported errors. Do not put a key in a command-line argument, source file, or
Git commit.

The live procedure performs the offline checks, then replaces the configured
output path with `attempts/<attempt_id>/live`. It forces fresh requests with
`refresh=True`, requires complete acquisition, rejects cached-response or
bundled-replay evidence, and audits the newly published output. The production
output named in your configuration is not acquired into or modified.
One writer lock covers acquisition, freshness validation, and reconstruction.
The audit must identify the same generation that this live selection published.

An API selection without a key fails the `live_selection` check before
constructing a network client. The report explains how to supply a key and
records the authenticated API gate as failed. Network errors, unavailable
selections, incomplete acquisition, and failed reconstruction also fail the
requested live check and retain its evidence.

A bulk-only configuration can run with `--live` without a Census API key.
Successful public bulk retrieval does not establish authenticated API access.
The API gate remains `not_requested` for that selection. API response counts
in the report count successful statistical requests, which can each contain
multiple observations.

## Interpret the overall result and external gates

The report's `status` summarizes its requested technical scope. An offline
result of `passed` means that the offline checks passed on the recorded
runtime. It does not complete unexecuted external acceptance requirements.
The JSON report includes `requirement_evidence`, which maps implemented
requirements to their corresponding check names and results.

| External gate | When it can pass | Meaning when it has not passed |
| --- | --- | --- |
| `authenticated_api_data` | A requested live API selection uses a supplied key and obtains fresh statistical responses that pass reconstruction | `not_run` for offline acceptance; `not_requested` for bulk-only live acceptance; `failed` for a requested API selection that does not complete |
| `windows_execution` | The complete technical acceptance attempt actually executes on Windows and its requested checks pass | A Linux or macOS run records `not_run`; mocked Windows branches in tests do not establish Windows execution |
| `client_sign_off` | Recorded separately through the client's agreed acceptance process | This tool always records `not_run`; executing software is not contractual sign-off |
| `client_git_delivery` | Verified separately in the client's repository workflow | This tool always records `not_run`; it does not push code or inspect a remote repository |

Review the actual `platform`, `python`, `scope`, and per-check status before
using a report as evidence. Failed prerequisites leave dependent checks
`not_run`. Keep the report from the target machine alongside the client's
selection, the test-suite results, and the agreed requirements.

## Audit an existing output

Use an audit when you need to prove that the current analytical snapshot can
be reproduced from its own archived sources:

```bash
python -m census_etl audit --output examples/processed
```

The delivered M2 representative archive remains compatible with M3. It
contains 52 current observations, so its audit compares 2,236 scalar fields.
The audit records the current application version and generation identifier;
it does not rewrite the historical generation's application version.

An audit performs the following checks while holding the output writer lock:

1. Verify the raw archive, source history, analytical artifacts, and archive
   evidence marker.
2. Match the current generation's source manifest to its original acquisition
   record and require compatible complete selection evidence.
3. Reassemble and normalize the complete selected data from the original
   archived source bytes.
4. Validate every normalized source reference against the source manifest.
5. Compare every field of every current observation against the saved DuckDB
   snapshot, preserving decimal values, nulls, geographic strings, source
   references, labels, annotations, and reporting metadata.
6. Reproduce the saved normalization and source-adapter counts, source/content
   fingerprint, and quality provenance. Match the database's publication and
   current-generation revision counts to its generation receipt.

The audit reads the entire current snapshot in batches. The interactive SQL
query's default row limit and maximum return limit do not limit this check.
Database, Parquet, and CSV verification also compares all three formats.
An audit fails if required raw bytes are missing or corrupt, an observation
is lost or altered, quality counts disagree, provenance changes, or the
source evidence cannot be reproduced with the current normalization rules.

The audit makes no network request and publishes no generation. Its transient
writer lock prevents a cooperating writer from replacing the current selection
during reconstruction. For a programmatic caller that already owns that lock,
`audit_output(path, acquire_lock=False)` avoids a nested lock. Keep the outer
lock for the entire call.

Reconstruction checks consistency with archived source evidence using this
application. It does not independently recompute Census statistics, infer
unpublished revisions, prove geographic boundary equivalence across years,
or establish that a retrieved source was the newest available release.
Checksums detect changes; they are not signatures from the Census Bureau.

## Run the regression suite

From the installed development environment, run:

```bash
python -m pytest
python -m ruff check .
python -m ruff format --check .
```

For the audit and acceptance regression cases alone, run:

```bash
python -m pytest tests/test_audit.py tests/test_acceptance.py
```

These tests include corrupt or missing sources, altered but internally
consistent exports, incompatible provenance, more than 2,000 observations,
isolated reruns, failed and interrupted reports, missing credentials,
credential redaction, and rejection of cached live evidence. Tests that
simulate a network transport remain fixture tests. They do not produce proof
of authenticated Census access or execution on another operating system.

Archive the successful attempt before deleting older acceptance directories.
Each attempt is self-contained and can consume disk space because it retains
raw sources, multiple synthetic generations, a backup, and a restored copy.
Acceptance performs no automatic retention or deletion. See
[BACKUP-RESTORE.md](BACKUP-RESTORE.md) for backup and recovery commands,
[MAINTENANCE.md](MAINTENANCE.md) for ongoing operation, and
[LIMITATIONS.md](LIMITATIONS.md) for the supported analytical scope.
