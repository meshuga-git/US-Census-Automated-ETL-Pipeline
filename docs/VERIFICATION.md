# M3 verification report

**Project:** CensusETL M3, version 1.0.0  
**Verification date:** December 19, 2026  
**Primary runtime:** CPython 3.11.18, Linux  
**Documentation:** Google-style Python docstrings and task-oriented developer documentation

## Delivery result

M3 is implemented and tested. The release includes M1 acquisition and M2
normalization and analytical storage. It adds source-to-output audit, structured
acceptance reports, verified backup and restore, noninteractive jobs, operational
status, client-owned scheduling examples, and maintenance and handover guides.
The configuration and observation schemas remain at version 1, so an existing
M2 output does not require a schema migration.

The final automated suite passed **838 tests**, with **0 failures, 0 errors,
and 0 skipped tests**, in **93.85 seconds**. Statement coverage is **90.11%**:
**3,072 of 3,409 executable statements**, or 90.11440305074802% before rounding.
The console rounds this to 90%. Coverage measures code execution during tests;
it is not a statistical accuracy score or a guarantee about untested sources.

The public live bulk check produced **52 authentic observations** from
**24 source tables**, covering Houston and Los Angeles in **2023 and 2024**.
All **104 estimate/MOE scalars** matched the downloaded source fields exactly.
The final audit compared **2,236 fields** (52 observations × 43 columns),
verified **208 observation source references**, and confirmed source
fingerprints, publication metadata, quality counts, and all output formats.

A separate final-code live acceptance run passed with **3 new source requests**
and **3 population observations** for Alameda, Los Angeles, and Houston.
The isolated installed wheel also passed acceptance with network connections
blocked. No activated Census API key was supplied, so authenticated statistical
API execution remains an explicit client acceptance step. Windows/macOS,
PowerShell task registration, client Git publication, and client sign-off were
not performed here.

## Review the measured checks

| Check | Result | Evidence or qualification |
| --- | --- | --- |
| Full automated suite | 838 passed; no failures/errors/skips | `docs/evidence/m3-pytest.xml` |
| Statement coverage | 90.11%, 3,072/3,409 statements | `docs/evidence/m3-coverage.json` |
| Ruff lint and format | Passed | Google docstring convention and formatting; 47 source/test/helper Python files |
| Development dependency consistency | Passed | `uv pip check` on the Python 3.11 environment |
| Fresh project setup | Passed on Linux | Private Python 3.11 environment; path contains spaces and Hebrew |
| Offline CHECK and menu | Passed | Sockets blocked; CHECK exit 0; menu opens and exits 0 |
| Live launcher cancellation | Passed | Exit 130 at the local prompt; no live request |
| Conventional wheel build | Passed | `census_etl-1.0.0-py3-none-any.whl`, built with the declared package metadata |
| Isolated wheel installation | Passed | New Python 3.11 environment; package imported from site-packages under Python isolated mode |
| Installed wheel offline acceptance | Passed | Zero attempted socket connections; synthetic/official checks and recovery completed |
| Public six-topic acquisition | Passed | 72 fresh source acquisitions, including 24 table downloads; no cache reuse |
| Independent numeric comparison | 104/104 exact | Python CSV parsing of original source fields, compared with raw strings and exact decimals |
| Final-code six-topic audit | Passed | 52 × 43 field comparisons and 208 references; all current export values agree |
| Final-code integrated live acceptance | Passed | Three fresh requests; three authentic population rows; publication/audit generation identities agree |
| M2 output under M3 | Passed | Original 52-row archive audited; original files remained unchanged |
| M3 job over the M2 copy | Passed | Existing generation reused; zero network requests; job and status records agree |
| Full archive backup/restore | Passed | 184 files, 36,889,206 uncompressed bytes; all restored file hashes equal the source copy |
| Restored-source audit | Passed | 2,236 field comparisons, same selected generation, complete provenance checks |
| Authenticated statistical API | Not performed | Requires an activated client key and the intended selection |
| Windows/macOS and PowerShell | Not performed | Launchers and CI matrix are supplied; Linux is the executed platform |
| Client repository and contractual sign-off | Not performed | No client remote/access or signed acceptance was supplied |

Read [Milestones](MILESTONES.md) for requirements coverage and
[Handover](HANDOVER.md) for the checks that require the client's environment.

## Verify the new operational behavior

The full suite includes 65 audit/acceptance cases, 90 backup cases, 19 job/status
cases, and 8 deployment usability cases, alongside the 656 inherited tests.
These counts describe groups inside the final 838-test suite; the focused runs
are not added to that total.

Audit tests exercise actual source reconstruction, exact decimals, all 43
columns, source references, archived manifests, normalized quality counts,
input fingerprints, publication metadata, and database revision information.
They reject altered exports even when their file checksums have been resealed,
incorrect provenance, missing raw objects, modified quality or database
metadata, and mismatched generation identities. A 2,003-observation case crosses
both the normal interactive query limit and the audit's row-batch boundary.
The audit processes every selected row.

Acceptance tests cover isolated repeat attempts, protection of the client's
configured output, failed and interrupted reports, explicit external gates,
missing API keys, credential redaction, and rejection of cached evidence for a
requested live check. A regression verifies the writer lock spans live
acquisition, freshness validation, and audit. A passing live report must refer
to the same generation it actually audited.

Backup tests cover valid analytical and raw-only archives, original file
preservation, interrupted writes, file changes during creation, corrupt or
truncated ZIPs, bad hashes and declared sizes, missing/unexpected members,
malformed compressed streams, path traversal, duplicate/case-colliding names,
Windows-reserved names, symlinks, limits, and existing destinations. Publication
and restoration reject overwrites, and tested failure paths clean up only their
own staging or reserved files.

Job tests cover successful publication and audit, unchanged reuse, revisions,
failed acquisition, post-publication audit failure, interrupt checkpoints,
credential-safe unexpected errors, writer contention, and corrupt status
pointers. The job holds one output lock through acquisition, publication,
audit, and report finalization. If the final audit fails, the job is failed;
it does not automatically roll back an already selected generation.

The usability suite executes the real CLI for acceptance, audit, status,
backup, inspection, restore, and restored audit. It checks paths with spaces
and Unicode, refusal of an existing restore target, preservation of configured
client output, live-launcher cancellation and arguments, and POSIX job-wrapper
exit propagation.

## Verify official data and historical coverage

The six-topic live check uses `examples/bulk-six-topics.toml`. For each of
2023 and 2024, it retrieves B01003, B11001, B19013, B19001, B01001, B01002,
B15003, B25001, B25002, B25003, B25064, and B25077. The configuration selects
13 observations per municipality and year. Matching variable metadata and
geographic labels accompany every table.

The fresh acquisition made 72 requests: 24 table downloads and 48 metadata or
label acquisitions. Some metadata resources have the same content across these
requests, so the archive contains 50 unique original objects and 72 retrieval
records. The run used no cached responses. Public bulk downloads and metadata
required no activated statistical API key.

The independent comparison reads the archived tables with Python's
`csv.DictReader` and compares each selected estimate and MOE with both the
preserved raw string and the exact normalized `Decimal`. It does not obtain its
expected values from the normalizer. The final-code audit then independently
replays the saved acquisition through the application and verifies all fields,
references, quality information, fingerprints, and formats. Its purpose is
reproducibility and consistency; it is not a separate statistical estimator.

The large live acquisition ran while final audit refinements were being
reviewed. Its saved sources were subsequently audited with the final code,
and all 104 source comparisons passed. A separate final-code integrated live
acceptance run used the smaller three-city population configuration. This
avoided repeating all 72 requests while still exercising the completed live
acceptance path with fresh responses and its spanning writer lock.

Evidence is retained in `m3-live-bulk.json`, `m3-live-acceptance.json`, and
`m3-final-live-acceptance.json` under `docs/evidence`. The last report corresponds
to the final-code three-city run. Reports retain original timestamps, run IDs,
source URLs, hashes, and explicit API/platform/handover gates.

The inherited historical integration test still runs the actual ETL with
41 distinct synthetic observations across ACS 5-year 2009, SF1 2000/2010, and
DHC 2020. It uses authentic historical B15002 metadata, tests three API batches,
a split estimate/MOE pair, the 2005–2009 reporting period, suppression, string
FIPS, and distinct Decennial observations without invented MOEs. These fixtures
verify historical interface behavior. They do not establish live authenticated
coverage for every historical release or the client's exact variables.

## Verify M2 upgrade and recovery

The source release includes the complete M2 representative archive under
`examples/processed`. It contains 52 official observations, 50 original objects,
50 retrieval records, four acquisition manifests, and two analytical generations.
The first successful snapshot has 26 observations for 2023. The second adds
26 for 2024. A recorded failed attempt remains as evidence of rejecting an
unavailable table/geography selection before publication.

The M3 upgrade check first audited the original archive and saved its file
hashes. It copied the archive into a path containing spaces and Hebrew, then
ran an M3 job with network access explicitly rejected by its injected transport.
The job reused the existing current generation and passed its audit. The saved
job and read-only status response selected the same completed operation.

The verified backup of that upgraded copy contained 184 files and 36,889,206
uncompressed bytes. It was inspected, restored into a separate new Unicode
path, and audited. Every restored file hash matched the upgraded source copy,
and the generation identifier stayed unchanged. The original supplied example
also retained every original file hash. The evidence is
`docs/evidence/m3-upgrade-recovery.json`.

This check validates compatibility and exact-file recovery for the supplied
archive. It does not replace a backup and audit of a different client output.
No automatic pruning or database migration was introduced.

## Verify installation and packaging

A new Python 3.11.18 private environment was created through `scripts/setup.py`
in a project path containing spaces and Hebrew characters. Setup installed the
pinned native runtime wheels and registered the source path. CHECK completed
offline acceptance with sockets blocked, including synthetic updates, the
original three-city sample, source audits, and backup/restore. The menu opened
and exited successfully. `docs/evidence/m3-usability.json` records the actual
source snapshot used for that installation check and its exit codes.

The final application wheel was then built and installed in another new
Python 3.11 environment. Python isolated mode imported `census_etl` from that
environment's site-packages, outside the source checkout. With socket
connections blocked, its doctor and complete offline acceptance returned 0.
No network connection was attempted. The installed package contains the
original Census sample resources and all new operational modules. Dependency
consistency passed for CensusETL 1.0.0, DuckDB 2.0.1, Polars 2.2.0, and both
pinned Polars runtimes. Evidence is `docs/evidence/m3-wheel.json` and the copied
`m3-offline-acceptance.json`/`.md` reports.

Windows batch files retain CRLF line endings. POSIX scripts passed syntax
checks. The PowerShell helper was reviewed against Microsoft's documented task
action interface. No PowerShell interpreter or Windows runtime was available,
so task registration and target-computer execution remain unperformed. The
GitHub Actions matrix is configured for Python 3.11 on Linux, Windows, and
macOS; it has not been run in a client repository.

The source ZIP includes a per-file SHA-256 manifest, original source data,
processed examples, current documentation, tests, launchers, and deployment
helpers. The companion `.sha256` file identifies the final ZIP. Package-level
checks are recorded in `docs/evidence/m3-release-check.json`. Build caches,
private environments, transient locks, and test-generated outputs are excluded.

## Reproduce the checks

After setup, use the private environment's Python. On Windows, use
`.\.venv\Scripts\python.exe`; on Linux/macOS, use `.venv/bin/python`.
The examples below use `python` to mean that selected executable.

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q --cov=census_etl --cov-report=term-missing
python -m ruff check .
python -m ruff format --check .
python -m census_etl accept --output output/local-acceptance
python -m census_etl audit --output examples/processed
```

For explicit live public-bulk acceptance:

```sh
python -m census_etl accept --config examples/bulk.toml --live --output output/live-population-acceptance
python -m census_etl accept --config examples/bulk-six-topics.toml --live --output output/live-six-topic-acceptance
```

For client API acceptance, review `config.local.toml`, then use the hidden
prompt locally or supply the configured environment variable:

```sh
python -m census_etl accept --config config.local.toml --live --prompt-key --output output/client-acceptance
```

For operational updates and recovery:

```sh
python -m census_etl job --config config.local.toml --refresh
python -m census_etl status --output output
python -m census_etl backup --output output --destination backups/client-snapshot.zip
python -m census_etl inspect-backup --backup backups/client-snapshot.zip
python -m census_etl restore --backup backups/client-snapshot.zip --destination restored-output
python -m census_etl audit --output restored-output
```

Adjust `--output` to the actual configured operational directory. Use new backup
and restore paths. Run [Handover](HANDOVER.md) on the intended machine, retain
the reports, and record the client repository commit and actual acceptance.

## Understand the remaining boundaries

No result here establishes that all historical fields are comparable across
products, changing boundaries, or ACS periods. The application preserves those
distinctions and known qualifications. It does not harmonize municipal
boundaries, infer missing statistical values, aggregate MOEs, or adjust
historical income for inflation.

No activated client key, exact final selection, Windows computer, client Git
remote, or contractual sign-off was supplied. The package contains executable
checks and handover procedures for them. A report records an unexecuted gate as
`not_run` or `not_requested`; it does not infer success from a different check.
See [Limitations](LIMITATIONS.md), [Acceptance](ACCEPTANCE.md), and
[Data sources](DATA-SOURCES.md) for the complete qualifications.
