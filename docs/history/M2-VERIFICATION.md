# M2 verification report

**Project:** CensusETL M2, version 0.2.0  
**Verification date:** December 19, 2026  
**Primary runtime:** CPython 3.11.18, Linux  
**Documentation:** Google-style Python docstrings and task-oriented developer documentation

## Delivery result

M2 is implemented and tested. It adds source-to-observation assembly,
statistical normalization, canonical geographic identifiers, exact numeric
storage, incremental snapshot comparison, revision history, DuckDB, Parquet,
CSV, quality reports, read-only SQL, and complete analytical publication to
the M1 acquisition module.

The final automated suite passed **656 tests**, with **0 failures and 0 skipped
tests**, in **28.69 seconds**. Measured statement coverage is **89.90%**:
**2,297 of 2,555 executable statements**. Coverage's rounded console display is
90%; the exact fraction is recorded here. Coverage is a code-execution measure,
not an estimate of statistical accuracy or a guarantee for untested inputs.

The live public bulk ETL produced **52 authentic observations** for Houston and
Los Angeles across **2023 and 2024**. All **104 estimate/MOE scalars** matched the
original downloaded fields. The three analytical formats contained equal
values and types. No Census API key was provided, so this report does not claim
live authenticated statistical API verification.

## Review the checks

| Check | Result | Evidence or qualification |
| --- | --- | --- |
| Full offline automated suite | 656 passed | `docs/evidence/m2-pytest.xml` |
| Statement coverage | 89.90%, 2,297/2,555 | `docs/evidence/m2-coverage.json` |
| Ruff lint | Passed | Google docstring convention, syntax/import checks |
| Ruff formatting | Passed | All project Python files |
| Runtime dependency consistency | Passed | Pinned DuckDB 2.0.1 and Polars 2.2.0 runtimes |
| Conventional wheel build and installation | Passed | Fresh Python 3.11 environment; isolated mode; authentic sample runs with sockets blocked |
| Fresh Python 3.11 installation | Passed on Linux | Private environment; spaces, Hebrew, and emoji in the source path |
| Offline CHECK launcher | Passed | Socket connections blocked, no API key; synthetic and official samples verified |
| Interactive launcher | Passed on Linux | Menu opens and exits successfully |
| Unavailable dependency wheels | Correct failure | Missing/empty wheelhouse produces nonzero exit and no false ready status |
| Public live bulk acquisition and ETL | Passed | 24 statistical tables with matching metadata and labels |
| Direct original-source comparisons | 104/104 exact matches | 52 estimates and 52 MOEs |
| Live incremental extension | Passed | Initial 26 records; next run inserts 26 and retains 26 unchanged |
| Live repeated execution | Passed | Reuses current generation with no duplicate rows |
| Saved representative archive | Verified | 50 original objects, 50 request/history records, 4 acquisition manifests |
| Saved analytical snapshot | Verified | 52 observations; six artifact hashes; equal DuckDB/Parquet/CSV values |
| Authenticated live Census API data | Not performed | An activated client key was not supplied |
| Windows/macOS execution | Not performed | Launchers and three-platform Python 3.11 CI are included; execution evidence is Linux only |
| Client repository publication | Not performed | No client-controlled Git remote or access was supplied |

## Exercise the actual processing layers

Tests run the public commands and core implementation. They are not limited to
mocking a successful ETL result. Coverage includes:

- Strict configuration, official URL restrictions, release metadata, variable
  expansion, request batching, and geographic identifiers.
- Retryable failures, timeout and response bounds, malformed content,
  credential redaction, archive corruption, and cache behavior.
- API estimate/MOE/annotation assembly across batches and overlapping requests.
- Modern ACS bulk headers, original blank scalars, geographic labels,
  unsupported components, per-table selection completeness, and processing limits.
- All six documented ACS special values, historical decimal spellings,
  annotation precedence, omitted versus null values, exact decimals, and bounds.
- The open-ended median case where the MOE signals an open interval but no
  estimate annotation supplies a direction. The ordinary numeric estimate is
  null, its status is explicit, raw values remain, and no bound is invented.
- Leading-zero FIPS, canonical and original GEOIDs, period distinctions,
  reviewed units, unknown units, and conservative uninterpreted annotations.
- Identical duplicates with merged provenance and rejected conflicting values.
- Complete-run selection, explicit incomplete-run rejection, empty-snapshot
  opt-in, inserted/updated/deleted/reinserted history, and unchanged fingerprints.
- Exact CSV, Parquet, and DuckDB round trips, including 38-digit decimals,
  nulls, empty strings, literal backslash-N, quotes, and newlines.
- All six analytical artifact hashes, corrupted output detection, and failed
  CSV/pointer publication leaving the preceding generation usable.
- An existing reader continuing to access an immutable generation while a new
  generation is published.
- Read-only SQL, blocked writes/external readers, bounded returned rows, exact
  JSON decimal output, and actionable missing-dependency errors.
- Authentic bundled replay remaining independent of a changed cached revision.

## Verify historical processing

The historical integration test executes acquisition, normalization,
publication, queries, and export verification with **41 distinct observations**.
It covers SF1 2000/2010, DHC 2020, and ACS 5-year 2009. All statistical values in
that test are explicitly synthetic. The historical B15002 metadata is an
original bundled Census response.

The ACS selection requests all 35 B15002 estimates across three batches,
including a split estimate/MOE pair. It verifies the 2005–2009 reporting period,
separate male and female bachelor's-degree counts, suppression, string FIPS,
metadata preservation, and cached idempotency. The six Decennial observations
retain their separate product/vintage identities and receive no invented MOEs.

This verifies the implemented historical interface behavior. It does not
replace a live authenticated check of the client's exact historical selection.

## Verify authentic public data

The live run uses the configuration in `examples/bulk-six-topics.toml` and the
opt-in script `scripts/verify_live_m2.py`. It acquires these tables for each of
2023 and 2024: B01003, B11001, B19013, B19001, B01001, B01002, B15003, B25001,
B25002, B25003, B25064, and B25077. The sources are the official ACS 1-year
table-based Summary Files and their matched metadata.

The current snapshot contains 13 fields for each municipality/year combination.
The two B15003 fields are the total population aged 25 and over and the
bachelor's-degree category; they are separate published observations. Source
categories and labels are retained rather than relabeled as harmonized measures.

The verification independently parses the downloaded tables with Python's CSV
reader and compares every selected estimate and margin with the normalized
raw and exact decimal columns. It then verifies all analytical formats.
`docs/evidence/m2-live-bulk.json` contains the source URLs, hashes, timestamps,
run identifiers, generation receipts, change counts, and comparisons.

An earlier attempt included Alameda's 2023 B15003 row. The population table
contained Alameda, but that detailed education table did not. Processing failed
before publication. The final six-topic example uses Houston and Los Angeles.
The failed attempt remains in the representative archive's journal as evidence
of the completeness gate. The separate population sample includes Alameda,
whose B01003 observation is available.

The complete verified output is included under `examples/processed`, with
original source bytes and both successful analytical generations. It is
portable: use its relative current pointer after extracting the source ZIP.
Historical configuration snapshots retain their original absolute execution
paths as provenance.

## Verify installation and offline operation

A separate Python 3.11.18 environment was created in a directory containing
spaces, Hebrew characters, and an emoji. Setup bootstrapped pip, installed all
pinned runtime packages, registered the source path, and returned success only
after the M2 doctor passed. Development requirements also installed successfully.

With Python socket connections blocked and no Census key, `check-kit.sh`
completed the 24-observation synthetic ETL and the three-observation authentic
bundled sample. Both outputs passed analytical verification. The synthetic
workflow proved unchanged-generation reuse, 24 revised observations, and
preservation of the successful generation after an acquisition failure.
The interactive launcher opened and exited successfully.

The clean environment passed 168 targeted CLI/configuration tests during its
installation check. The final 656-test suite was subsequently run against the
completed source in the development environment. These are separate measured
checks; the targeted count is not added to the full-suite count.

`docs/evidence/m2-usability.json` records the installation and launcher results.
Windows batch files retain CRLF line endings and the POSIX scripts passed shell
syntax checks. Windows and macOS were not executed in this environment.

A conventional wheel was built and installed in another fresh Python 3.11
environment. Python isolated mode loaded the module from that environment's
site-packages, independently of the source checkout. With socket connections
blocked, the installed wheel passed doctor, processed the authentic bundled
sample, and verified all three analytical formats. This confirms that the
sample resources are included in the wheel. The report is
`docs/evidence/m2-wheel.json`.

## Reproduce the checks

After setup, use the project Python executable. On Windows this is
`.\.venv\Scripts\python.exe`; on Linux/macOS it is `.venv/bin/python`.

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q --cov=census_etl --cov-report=term-missing
python -m ruff check .
python -m ruff format --check .
python -m census_etl demo-etl --output output/acceptance-synthetic
python -m census_etl sample --output output/acceptance-official
python -m census_etl verify --output examples/processed
python -m census_etl verify-analytics --output examples/processed
```

For an opt-in live public bulk check, use a new output directory:

```sh
python scripts/verify_live_m2.py --output output/live-verification --report output/live-verification-report.json
```

That script assumes the supplied two-city, two-year example and checks the
initial load, extension, unchanged repeat, and all 104 original-source scalars.
It needs network access but no Census key. Run `--refresh` through the normal
CLI when you want to check current official bytes in an existing output.

## Interpret acceptance limits

This delivery demonstrates the implemented M2 behavior for its tested source
interfaces and selections. It does not establish universal coverage of Census
products, nationwide performance, geographic boundary comparability, or
unpublished source revisions. Runtime dependencies are pinned and disclosed.
AI assistance was used for code, documentation, and tests; there is no AI
service dependency at runtime.

M3 still requires the client's final source/area/year choices, authenticated
live API acceptance, target-machine execution, and agreed Git handover. Read
`docs/LIMITATIONS.md` and `docs/MILESTONES.md` for the complete boundaries.
