# Development

## Architecture

The source is a local Python 3.11 package. M3 retains M1 acquisition and M2
normalization and publication, then adds operational and acceptance tools.
The CLI loads validated settings, discovers source availability, resolves
requests, and archives original bytes. A separate transformation reads a
complete acquisition manifest and publishes an analytical generation.

Keep acquisition, interpretation, and storage separate. This separation allows
you to transform a verified archive without network access and test data
semantics independently of live service availability.

| Module | Responsibility |
| --- | --- |
| `config.py` | Parse strict TOML, preserve FIPS strings, validate resource bounds |
| `catalog.py` | Discover releases, select vintage-specific defaults, expand published companion variables |
| `http.py` | Official HTTPS requests, key handling, retries, and response bounds |
| `archive.py` | Content objects, request identities, history, and local byte revisions |
| `files.py` | Atomic manifest publication and output locking |
| `pipeline.py` | Metadata planning, response validation, acquisition, and integrity verification |
| `bulk.py` | Supported official ACS table URLs, field conventions, and geographic labels |
| `adapters.py` | Assemble source cells from accepted API batches and table-based ACS bulk files |
| `schema.py` | Versioned columns, SQL/Polars types, semantic hashes, and export dictionary |
| `normalize.py` | Exact decimals, identifiers, periods, statuses, units, duplicate checks, and provenance |
| `warehouse.py` | Transactional observations/history, atomic generations, export validation, and restricted SQL |
| `etl.py` | Complete-run selection, input fingerprints, transformation journals, and end-to-end orchestration |
| `audit.py` | Complete archived-source replay, provenance validation, and 43-column comparison |
| `acceptance.py` | Isolated offline/live checks, progress/failure reports, and external acceptance states |
| `backup.py` | Verified ZIP snapshots, safe member validation, and staged restoration |
| `jobs.py` | End-to-end operational jobs, checkpoints, and read-only status summaries |
| `demo.py` | Deterministic synthetic transport and M1 acquisition checks |
| `m2_demo.py` | M3 synthetic ETL and bundled official-sample workflows |
| `cli.py` | Scriptable commands, configuration wizard, and local menu |

`Pipeline` accepts a transport object with the `HttpClient.get` interface. Tests
use this dependency boundary to exercise the same orchestration without Census
availability, a key, or network traffic. The HTTP client's opener and sleep
functions are also replaceable in tests, so retry timing and malformed
responses can be evaluated deterministically.

## Set up a development environment

Use Python 3.11 and the pinned requirements. M3 requires native DuckDB and
Polars wheels; setup needs package access or a compatible local wheelhouse.
The project installer creates `.venv`, bootstraps `pip` when necessary,
registers the source tree, installs runtime requirements, and checks imports:

```sh
python scripts/setup.py
```

For development, install `requirements-dev.txt` with the `.venv` interpreter:

```sh
.venv/bin/python -m pip install -r requirements-dev.txt
```

On Windows, use `.venv\Scripts\python.exe` in place of `.venv/bin/python`.
The remaining commands in this document use `python` to mean the interpreter
in your selected environment. See [DEPENDENCIES.md](DEPENDENCIES.md) for the
runtime and development inventory. Setup success requires dependency imports;
registering the source directory alone does not make M3 ready.

## Preserve module contracts

`assemble_cells(Archive(output_dir), manifest)` accepts a complete stored
acquisition manifest and returns source cells and adapter counts. Each cell
identifies its product, vintage, geography, variable, original estimate/MOE
strings, annotation strings, field-presence flags, source metadata, and
credential-free source references. The adapter must verify raw bytes and
reject incomplete coverage or conflicting provenance before normalization.

`normalize_cells(cells, evidence_type)` returns unique normalized rows and
quality diagnostics. Every row contains all `schema.COLUMNS` keys. Estimates,
MOEs, confidence levels, and bounds are `Decimal` values or null; geographic
identifiers stay strings. `record_hash` excludes retrieval provenance and is
stable when storage adds decimal padding. See
[NORMALIZATION.md](NORMALIZATION.md) for statistical interpretation rules.

`Warehouse(output_dir).publish(rows, quality, source_manifest, fingerprint)`
accepts a complete selected snapshot. The caller must hold the output writer
lock. The warehouse compares the incoming identities and semantic hashes with
the previous snapshot, retains history, verifies all three formats, and replaces
the current pointer only after the generation is complete. The class also
exposes `current()`, `verify()`, and `query(sql, limit=1000)`. See
[WAREHOUSE.md](WAREHOUSE.md) for receipts, table names, atomicity, and restrictions.

`run_etl(settings, client, refresh, evidence_type)` acquires then transforms only
a complete run. `transform(output_dir, run_id)` can replay a complete acquisition
offline. Its fingerprint includes the schema/transform versions, normalized
content, and relevant source hashes while excluding retrieval timestamps and
unrelated catalog changes. An identical current fingerprint reuses a verified
generation. Synthetic and live evidence must remain in separate outputs.

`run_etl` holds one output lock across acquisition and transformation. Its
internal calls pass `acquire_lock=False` because that caller already owns the
lock. Use the same convention only when your outer operation holds the lock;
otherwise, retain the public default. `run_job(settings, refresh=True)` owns the
lock across acquisition, transformation, source reconstruction, and its final
report. `audit_output(output_dir)` acquires the lock when called on its own.

The new interfaces are `audit_output(output_dir)`,
`run_acceptance(output_dir, config_path=None, live=False, api_key=None)`,
`backup_output(output_dir, destination)`, `inspect_backup(backup_path)`,
`restore_backup(backup_path, destination)`, `run_job(settings)`, and
`output_status(output_dir)`. Read their Google-style docstrings for keyword-only
arguments, report fields, limits, and failure behavior. Acceptance and job
functions report handled check failures; the CLI returns a nonzero exit code.
Backup and audit reject invalid inputs through the shared error hierarchy.

## Apply Google style

Use the [Google Python style guide](https://google.github.io/styleguide/pyguide.html)
for Python documentation. Write a short summary sentence. For nontrivial
functions, describe arguments in `Args:`, return values in `Returns:`, yielded
values in `Yields:`, and expected failures in `Raises:`. Describe public
dataclass fields in `Attributes:`. Keep the summary style consistent within a
module and explain behavior rather than repeating its implementation.

Use the [Google developer documentation style guide](https://developers.google.com/style)
for user and maintenance documentation. Address the reader directly, use active
voice, use sentence case for headings, and use numbered steps for procedures.
State prerequisites before commands and keep examples runnable. Describe
synthetic tests, source metadata checks, and live statistical queries accurately.

The repository configures Ruff's Google docstring convention. Static checks do
not replace a review of document accuracy or usability.

```sh
python -m ruff check .
python -m ruff format --check .
python -m pytest -q
```

Use `python -m pytest --cov=census_etl --cov-report=term-missing` to inspect
statement coverage. Treat it as a test measurement, not an accuracy score.

## Run focused verification

The normal test suite uses synthetic fixtures and packaged source bytes. It
does not need a Census API key. Use focused tests while changing a layer, then
run the complete suite before delivery:

```sh
python -m pytest tests/test_normalize.py tests/test_schema.py
python -m pytest tests/test_warehouse.py tests/test_etl.py
python -m census_etl demo-etl --output output/development-demo
python -m census_etl sample --output output/development-sample
python -m census_etl verify-analytics --output output/development-sample
```

`demo-etl` uses synthetic values and checks repeated input and revisions.
`sample` uses the bundled original Census files and does not contact a server.
Keep the two output directories separate. The warehouse suite checks exact
CSV/Parquet/DuckDB values, null conventions, revisions/deletions, corrupted
artifacts, query restrictions, concurrent readers, and publication failures.

For an opt-in network check, the following script acquires the bounded official
bulk example, compares selected values directly with the downloaded fields,
extends a selection, and verifies repeat idempotence:

```sh
python scripts/verify_live_m2.py --output output/live-verification --report output/live-verification-report.json
```

The script's current expected counts are specific to
`examples/bulk-six-topics.toml`: 24 ACS tables, 2 municipalities, 2 vintages,
52 observations, and 104 estimate/MOE scalar comparisons. Changing that
configuration requires reviewing its assertions. The public bulk workflow
does not need a Census API key. This check does not establish authenticated
statistical API coverage, every historical release, or platform compatibility.
Use [VERIFICATION.md](VERIFICATION.md) for the evidence actually collected.

## Extend source selections

Add municipalities or release years through configuration. Add published cells
with `variables`, or acquire a complete detailed table with `groups`. The
planner automatically splits requests while retaining `NAME` in every batch.

For a new product family, update its supported identifier and release-specific
defaults, verify its catalog and metadata schema, and add meaningful tests.
Do not assume that a variable's name or statistical meaning stays constant
across products or years. Source defaults are selections, not an analytical
crosswalk.

Use separate configurations when historical releases need different explicit
variables or geographic codes. Review and test every added unit or annotation
mapping. Unknown units remain explicit, and unsupported annotations must not
become ordinary numeric estimates. Preserve raw values and metadata when
adding a normalized interpretation. Do not infer constant boundaries, adjust
inflation, or combine overlapping ACS periods implicitly.

Add a new bulk layout through a dedicated adapter after checking its official
format. M3's ACS table-based `.dat` adapter is not a generic reader for every
Census archive, sequence file, or Decennial bulk product.

## Preserve storage compatibility

Raw objects are immutable and referenced by SHA-256. A successful fetch writes
the object, a retrieval history record, and the latest-request pointer. A run
manifest records artifacts and checkpoints the acquisition result. Individual
files are published atomically; an acquisition run is not one multi-file
transaction. Analytics use immutable generations and a separate atomic current
pointer. Queries can keep reading the prior generation while a new generation
is staged.

Increase `schema_version` and document a migration before making an
incompatible archive, configuration, or analytical schema change. The shared
analytical schema is in `schema.py`; update its SQL reference and dictionary
together. M3 retains schema version 1 and the `m2.1` transform fingerprint. It
requires no schema migration from M2 and has no automatic retention policy. Preserve
old source objects, metadata, and generation manifests before a rebuild.
Keep API keys out of canonical URLs, exceptions, configuration snapshots, and
logs.

## Build a package

The source ZIP contains launchers, tests, examples, and documentation.
`pyproject.toml` also supports standard Python packaging:

```sh
python -m build
```

Run that command from an environment with the development requirements
installed. Build isolation can download its build requirements. To use the
already installed build tools, run `python -m build --no-isolation`.

The local installer registers the source folder in `.venv` with a `.pth` file
and uses `pip` to install runtime wheels. It does not build the application.
The application wheel installs the package and the `census-etl` console entry
point conventionally and declares the pinned direct runtime dependencies.

The official sample is package data under
`src/census_etl/resources/official/`. `pyproject.toml` includes those files in
the wheel. Preserve the original bytes and `PROVENANCE.json` when updating a
sample. A wheel check must run `python -m census_etl sample` from outside the
source directory in an isolated installation; a source-tree test alone does
not prove that package resources were included. The source ZIP also contains
tests, SQL examples, launchers, configuration examples, and user documentation.

## Transfer to the client's Git repository

The delivery is repository-ready. No client repository URL or access was
provided for this milestone, so no remote repository was modified.

1. Extract the package in a working directory.
2. Run the local checks and review the verification report.
3. Use the client's repository and its contribution procedure.
4. Add the source, tests, configuration examples, documentation, and launchers.
5. Keep `.venv`, generated `output`, credentials, and local configuration out of
   Git. The included `.gitignore` supplies those exclusions.
   Preserve `.gitattributes`: it disables line-ending conversion for original
   Census resources and the representative archive, whose exact bytes are
   identified by checksums. Windows checkout must not rewrite those files.
6. Commit and push through the client's authorized workflow.

An optional GitHub Actions workflow is configured for Python 3.11 on Linux,
Windows, and macOS. It installs development dependencies, runs the offline
suite and Ruff checks, runs the project installer, executes offline acceptance
including backup and restore, and audits the representative archive. The
workflow was not executed in a hosted repository during this delivery. A
configured Windows/macOS matrix is not evidence of completed platform tests.

AI assistance was used in code, documentation, and test development. The module
has no AI dependency at runtime. The client controls its source, configuration,
data, environment, and Census API key.
