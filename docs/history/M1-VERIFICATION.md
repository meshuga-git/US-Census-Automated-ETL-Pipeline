# M1 verification report

**Project:** CensusETL M1, version 0.1.0  
**Delivery date:** December 19, 2026  
**Primary runtime:** CPython 3.11.18 on Linux, x86-64

## Result

The M1 source acquisition and raw archive application is implemented. The
automated suite passes, the offline workflow completes and reuses its cache,
and live public Census discovery, historical metadata planning, and official
bulk acquisition succeed.

**263 automated tests passed. Statement coverage was 90.50%: 1,162 of 1,284
executable statements.** Coverage is a source execution measurement; it is not
a statistical accuracy estimate or proof that no defects remain.

No client Census API key was available. A successful live authenticated
statistical API query remains unverified. Windows and macOS launchers are
included, but those operating systems were not available for execution here.

## Acceptance evidence

| M1 requirement | Evidence | Result |
| --- | --- | --- |
| Python 3.11 compatibility | Full automated suite and installed application run on 3.11.18 | Passed |
| Configurable sources and geography | Strict TOML tests, local wizard tests, relative paths, FIPS string checks | Passed |
| Official source discovery | Live Census catalog download and metadata-driven release selection | Passed |
| Default API request plan | 2023 ACS 5-year, Houston and Los Angeles, 13 selected observations plus available MOEs/annotations | Passed; 4 planned statistical batches |
| Historical API request plan | ACS 2009, 2014, 2019, 2023; SF1 2000, 2010; DHC 2020; two places | Passed; 14 planned statistical batches |
| Statistical API orchestration | Injected responses through the real pipeline and CLI, including batching and geographic checks | Passed offline |
| Live authenticated statistical query | Requires the client's activated key | Not executed |
| Official bulk file acquisition | Real ACS 2024 1-year population table fetched through the application | Passed |
| Raw provenance and integrity | Original bytes, SHA-256, history, latest pointers, and manifest references | Passed |
| Repeat execution and source changes | Cache reuse, explicit refresh, local revisions, original object retention | Passed |
| Failure recovery | Partial run, interrupted run, retries, corruption, missing references, and locking | Passed |
| Offline installation | Python 3.11 virtual environment, no runtime package downloads | Passed on Linux |
| Installation paths | Repeated setup, spaces, and Unicode path tests | Passed on Linux |
| Google-style documentation checks | Ruff with Google docstring convention and formatting checks | Passed |
| Windows and macOS execution | Launchers and optional hosted test workflow provided | Not executed here |
| Client-controlled remote Git repository | Repository-ready source; no remote URL/access supplied | No remote modified |

## Automated test coverage

| Area | Representative cases |
| --- | --- |
| Configuration | Unknown keys; wrong TOML types; missing source selections; invalid UTF-8; invalid FIPS width; Unicode digits; leading zeroes; Boolean/number confusion; nonfinite and oversized limits; invalid URLs; duplicate selections; output path resolution |
| Catalog and variable metadata | Exact dataset/year selection; latest/all; unavailable releases; 2020 ACS 1-year gap; historical Decennial variable names; historical education table transitions; explicit and declared companion fields |
| HTTP transport | Transient status retries; 429 Retry-After bounds; missing keys; HTML key-error pages with HTTP 200; certificate failures; truncated bodies; size limits; unsafe redirects; credential redaction |
| Raw archive | Original-byte preservation; content deduplication; local revisions; bad hashes; invalid paths; missing objects; failed atomic update |
| Acquisition planning | No statistical downloads during planning; complete-table batching; at most 50 requested fields; metadata availability; request limits; period labels |
| Response validation | Malformed JSON and rows; missing fields; duplicate headers and geographic rows; wrong FIPS values or width; empty-response policy; inconsistent variable batches |
| Run recovery | Partial failure; all requests failed; retry after partial completion; keyboard interruption; checkpoint retention; lock release |
| Offline demonstration | Two releases and two places; zero network access; repeated cache reuse; archive integrity; separation from live outputs |
| CLI and local setup | Configuration creation; no overwrite; hidden key input; exit codes; menu recovery; spaces and Unicode in paths |

The tests use fake transport responses intentionally. None sends a request to a
live API or embeds a working API key. Live evidence is recorded separately.

### Measured statement coverage

| Module | Executed statements | Total statements | Coverage |
| --- | ---: | ---: | ---: |
| `archive.py` | 124 | 151 | 82.12% |
| `catalog.py` | 156 | 165 | 94.55% |
| `cli.py` | 159 | 173 | 91.91% |
| `config.py` | 179 | 181 | 98.90% |
| `demo.py` | 77 | 81 | 95.06% |
| `files.py` | 37 | 42 | 88.10% |
| `http.py` | 143 | 165 | 86.67% |
| `pipeline.py` | 281 | 317 | 88.64% |

The small package initializer and exception module are fully covered. The
`__main__.py` entry point was exercised by the real installation/demo commands
outside the in-process coverage run. It remains counted as uncovered in the
reported overall measurement; no statements were excluded to raise the result.

## Live source checks

### Default municipality plan

The application downloaded the official catalog and 2023 ACS 5-year geography
and variable metadata. It validated all 13 requested observations, added the
published MOE and annotation fields, and split the two-place selection into
four requests that respect the Census 50-variable limit.

The run finished with `status: planned`, zero errors, and zero warnings. It
did not download the selected municipality observations. Its recorded run ID is
`4d7f097c63e14b968ce54495cc1049ae`.

### Historical plan and corrected table transition

An initial historical plan exposed an unavailable B15003 education table in
the 2009 ACS 5-year product. The pipeline failed visibly instead of replacing
the source or silently skipping the data. The implementation and example were
corrected against official metadata.

Built-in defaults now use B15002 for ACS 1-year 2005–2007 and ACS 5-year
2009–2011. Later defaults use B15003. The B15002 selection preserves the total
population aged 25 and over, male bachelor's-degree count, and female
bachelor's-degree count as separate source observations. It does not calculate
a combined total or margin of error.

The revised historical example validates eight ACS source cells per release,
using B15002 consistently across its four ACS vintages, plus population and
housing source variables for the Decennial products. The plan finished with
14 statistical batches, zero errors, and zero warnings. Its recorded run ID is
`2e76ae22eee4466c91d1211d2f9c02c1`.

The official metadata check verifies that the selected source variables and
geographic hierarchy are published. A successful authenticated query is still
needed to establish that a particular selected area has observations in each
release. Identical FIPS codes do not establish unchanged boundaries.

### Official bulk acquisition

The application fetched this source file:

[ACS 2024 1-year total population table](https://www2.census.gov/programs-surveys/acs/summary_file/2024/table-based-SF/data/1YRData/acsdt1y2024-b01003.dat)

The run finished with `status: complete` and archive verification succeeded.
The file has **240,811 bytes** and SHA-256:

```text
3f04d8c2ad77dab54085f014b795c33c19463eede4539e110247bb329d1025fd
```

Its recorded run ID is `850dfc281de74aab9e2c1dc55cd98588`. The bundled official
sample is the original downloaded file. M1 does not parse or filter this file
into municipal analytical records.

### API authentication behavior

A development probe without a key returned HTTP 200 with an HTML page titled
“Missing Key.” Tests verify that the authenticated client rejects HTML key-error
responses rather than archiving them as data. The source requirement is
documented in the [Census API query limits](https://www.census.gov/data/developers/guidance/api-user-guide.Query_Limits.html).

The application does not use a contractor key. Enter your own activated key
locally with `fetch --prompt-key` or the interactive menu.

## Installation and package checks

The actual POSIX setup script created a local virtual environment using
Python 3.11.18 and registered the source without downloading runtime packages.
The CHECK launcher completed the demo and archive verification. START displayed
the interactive menu and exited successfully. Repeated setup and paths with
spaces were also exercised. A real offline run succeeded in a path containing
spaces and a non-BMP Unicode character.

The source supports standard Python package builds. The release process also
checks the source ZIP by extracting it to a fresh directory, installing it with
the included setup script, and running its offline check. The final release
evidence records this check separately from the development workspace.

## Reproduce the checks

After running setup, install optional test tools and run:

```powershell
.\.venv\Scripts\python.exe -m ensurepip --upgrade
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q --cov=census_etl --cov-report=term-missing
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m census_etl demo --output output/demo
.\.venv\Scripts\python.exe -m census_etl plan --config examples/historical.toml
.\.venv\Scripts\python.exe -m census_etl fetch --config examples/bulk.toml
.\.venv\Scripts\python.exe -m census_etl verify --output output/bulk
```

Pytest, Ruff, the demo, and archive verification use local files or offline
fixtures. Installing development tools, planning historical sources, and
acquiring bulk files require network access. Live statistical acquisition
additionally requires your activated key:

```powershell
.\.venv\Scripts\python.exe -m census_etl fetch --config config.toml --prompt-key
.\.venv\Scripts\python.exe -m census_etl verify --output output
```

## Remaining acceptance work

1. Execute the Windows launchers on the user's Windows/Python 3.11 computer.
2. Execute at least one authenticated statistical query using the user's key.
3. Confirm the client's municipalities, exact source variables, historical
   coverage, and technical interface before final contract acceptance.
4. Implement M2's standardized data model, transformations, DuckDB, and exports.

These qualifications are explicit. M1 has not been represented as the complete
three-milestone ETL project.
