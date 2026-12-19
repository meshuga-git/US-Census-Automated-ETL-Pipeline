# Work with analytical snapshots

M3 publishes a complete selected snapshot in DuckDB, Apache Parquet, and CSV.
The application verifies every observation value across all three formats
before making the snapshot current. It retains prior generations and records
semantic revisions in the DuckDB database.

Use the `run` command to acquire and transform data, or use `transform` to
process an existing complete acquisition. See [QUICK-START.md](QUICK-START.md)
for commands that use the packaged Python 3.11 launchers.

## Find the current files

Read `analytics/current.json` in the configured output directory. The pointer
identifies one generation manifest and its SHA-256 checksum. The generation
manifest lists relative file paths, checksums, byte counts, row counts,
transformation fingerprint, evidence type, and change counts. Relative paths
allow you to move the complete output directory without editing manifests.

Each `analytics/generations/<generation_id>/` directory contains these files:

| File | Contents |
| --- | --- |
| `census.duckdb` | Current observations, accumulated revision history, successful ETL runs, and warehouse metadata |
| `observations.parquet` | All current observations with explicit string, integer, Boolean, and decimal types |
| `observations.csv` | The same observations with a header and explicit null convention |
| `schema.json` | Ordered field names, SQL types, identity rules, decimal precision, and CSV import options |
| `quality.json` | Normalization diagnostics and inserted, updated, deleted, and unchanged counts |
| `source-manifest.json` | The complete acquisition manifest used for this transformation |
| `manifest.json` | Publication metadata and checksums for the other six files |

The `Warehouse.current()` Python method returns the generation manifest as a
dictionary. It adds `generation_dir` and `manifest_path`, and resolves the
`files` mapping to absolute paths. The file keys are `database`, `parquet`,
`csv`, `quality`, `schema`, and `source_manifest`. Before the first publication,
the method returns `None`.

Keep the whole acquisition output when archiving or transferring a result.
Generation manifests preserve acquisition references; the corresponding raw
objects and run manifests remain elsewhere in the output directory.

## Understand snapshot and revision behavior

The current `observations` table represents the complete selection in the
source manifest. It does not accumulate every selection previously requested
in that output directory. For example, publishing a selection for two places
after a selection for three places removes the omitted place's observations
from the current table and records deletion events. Use separate output
directories for independent selections that need independent current views.

The observation identity combines dataset, release year, geography level,
GEOID, and variable ID. A different reporting vintage or dataset is a
different observation. A stable GEOID across releases does not establish
constant geographic boundaries.

The warehouse classifies each publication relative to the previous current
snapshot:

| Change | Current table | Revision history |
| --- | --- | --- |
| Inserted | Adds an identity absent from the previous snapshot | Appends the new row with `change_type = 'inserted'` |
| Updated | Replaces an existing identity whose semantic hash changed | Appends the new version with `change_type = 'updated'`; earlier versions remain |
| Deleted | Removes an identity absent from the incoming complete selection | Appends its last known row with `change_type = 'deleted'` |
| Unchanged | Keeps the incoming content and latest provenance | Does not append a semantic revision |

Revision numbers start at 1 and increase independently for each identity.
An identity that returns after deletion receives another inserted event at
the next revision number. A deletion event indicates removal from the selected
snapshot. It does not establish that the Census Bureau retracted that value.

The semantic hash includes normalized values, statuses, original scalar text,
annotations, published labels, and geographic reference fields. It excludes
retrieval references, source methods, and the source-specific GEO_ID spelling.
Refreshing provenance can therefore create a new generation while leaving
semantic revisions unchanged. The original generation files preserve earlier
provenance.

Reusing the current transformation fingerprint returns the same generation
with receipt status `unchanged`. The application first verifies the existing
artifacts and compares the incoming semantic row digest. It does not create
another ETL run or duplicate history. Reusing a fingerprint for different
semantic content fails validation. A fingerprint that appeared only in an
older generation can create a new generation because the current snapshot
has changed since that earlier publication.

Synthetic and live data require separate output directories. The warehouse
rejects rows with conflicting evidence types and rejects a publication that
changes an existing output's evidence type.

## Query the local database

Use the CLI for read-only queries over published tables:

```bash
census-etl query --output output/sample --sql "SELECT geography_name, geoid, variable_id, estimate, moe, estimate_status FROM observations ORDER BY geography_name, variable_id"
```

The database exposes four tables:

| Table | Purpose |
| --- | --- |
| `observations` | The current selected snapshot; primary key `observation_id` |
| `observation_history` | Semantic versions and deletion events; primary key `(observation_id, revision)` |
| `etl_runs` | One row for each successfully published generation |
| `warehouse_metadata` | Schema version, application version, evidence type, current generation, and fingerprint |

Each history row contains all observation columns plus `revision`,
`change_type`, `generation_id`, and `changed_at`. Timestamps record processing
time in UTC; they do not substitute for Census reporting periods or source
revision dates. The application records an observed source change when the
new data is processed; it does not infer an unpublished official revision
timestamp.

The query interface accepts exactly one statement that DuckDB parses as
`SELECT`, including a `WITH` common table expression. It opens the database
read-only, disables external access and extension installation/loading, and
rejects external readers and dynamic SQL functions. `COPY`, `ATTACH`, `PRAGMA`,
write statements, and multiple statements fail validation. Use
[sql/examples.sql](../sql/examples.sql) for individual query examples. Execute
each statement separately.

The Python `Warehouse.query(sql, limit=1000)` result contains `columns`,
`rows`, `row_count`, and `truncated`. Decimal results remain Python `Decimal`
objects so the caller can serialize them without a floating-point conversion.
The limit accepts integers from 1 to 100,000 and caps returned rows. It does
not impose a query timeout or cap the amount of scanning or computation.
The query connection uses two threads and a 512 MB DuckDB memory setting.
This interface is for local trusted analysis; it is not a multiuser SQL
service or a security boundary for hostile workloads.

## Import CSV without changing values

Parquet and DuckDB preserve field types directly. CSV requires the companion
schema and these conventions:

- The file uses UTF-8, a comma delimiter, and a header in canonical column order.
- Every non-null value is quoted, including numbers, Booleans, and empty strings.
- A bare `\N` field represents SQL null.
- A quoted `"\N"` field represents the literal two-character string `\N`.
- A quoted `""` field represents an empty string.
- Embedded quotes are doubled. Quoted fields can contain commas or newlines.

Import the file with explicit column types, `nullstr = '\N'`, and
`allow_quoted_nulls = false`. See [sql/import_csv.sql](../sql/import_csv.sql)
for the complete DuckDB import query. Replace its example path and run it
in a separate DuckDB connection. The application's restricted query command
deliberately does not read arbitrary external files.

Keep FIPS components, GEOIDs, and variable IDs as strings. Automatic CSV type
inference can turn `06` into `6` or `00100` into `100`. Estimate, MOE,
confidence level, and bound values use `DECIMAL(38,9)`, which allows up to
29 integer digits and 9 fractional digits. The warehouse rejects nonfinite
decimals, excess fractional precision, and values outside that range.
It does not silently round them. Spreadsheets and import tools that use
binary floating-point values can still change precision; use the typed
formats or the supplied CSV import schema for exact analysis.

## Verify a publication

Run verification after copying an output directory or before relying on an
archived result:

```bash
census-etl verify-analytics --output output/sample
```

Verification checks the current pointer and generation-manifest checksum,
then checks each artifact's size and SHA-256. It validates the database and
export schemas, row counts, unique identities, every field in both directions
across all three formats, semantic row hashes, the snapshot digest, and the
database's generation/fingerprint metadata.

A successful report contains `status = 'verified'`, the generation ID,
row count, `verified_files = 6`, and `formats_equal = true`. Checksums detect
accidental changes; they are not a digital signature or independent proof
that Census source values are correct. Source accuracy also depends on the
acquisition and normalization checks described in
[VERIFICATION.md](VERIFICATION.md).

## Recover from a failed publication

Publication uses the following sequence while the application holds the
output writer lock:

1. Validate complete acquisition status, row types, identities, hashes, and evidence type.
2. Verify the current generation, if one exists.
3. Create a new staging directory and write explicitly typed Parquet.
4. Copy the prior closed database, or create the first database.
5. Apply the complete snapshot, history events, and ETL run in one transaction.
6. Close the database, export CSV, and write quality, schema, and source metadata.
7. Verify all formats, compute checksums, and write the generation manifest.
8. Rename the complete staging directory to its generation directory.
9. Atomically replace `analytics/current.json` to select the generation.

A failure before the pointer replacement leaves the previous generation
selected and usable. The process removes its incomplete staging directory
when it can. Terminating the process or losing power can leave an unused
staging directory. A failure after the generation rename but before pointer
replacement can leave a complete, unselected generation. Neither case makes
that generation current.

After confirming that no writer is running, inspect the failure log and fix
the underlying input, disk-space, or permission problem. Rerun the same
command. Do not edit a published database or CSV file in place. If verification
finds corruption, preserve the affected output for diagnosis and rebuild
into a separate output directory from verified raw data or a fresh
acquisition. Do not bypass integrity checks by editing checksums.

Atomic renames require a local filesystem with the expected replacement
semantics. This release does not promise recovery from a filesystem that
loses acknowledged writes or reliable operation on a network share or an
actively synchronized output folder. The test suite injects export and
pointer-publication failures; it does not simulate power-loss storage behavior.

## Maintain schema and storage

The shared schema version is 1. The application derives SQL and Parquet types
from `census_etl.schema.SQL_TYPES`. The reference DDL is in
[sql/schema.sql](../sql/schema.sql); it matches the runtime tables. Keep it in
sync when changing the shared schema.

M3 retains every completed generation and copies the full database for each
new generation. Storage therefore grows with both the number of generations
and their accumulated history. This release does not implement automatic
retention, compaction, database schema migration, or partitioned national-scale
processing. Review storage needs before scheduling frequent refreshes. For a
schema change, preserve the existing output and rebuild in a new directory,
or implement and test an explicit migration before changing production files.

The normalized rows are materialized in memory before publication. The initial
scope is selected municipalities and reporting periods. A substantially larger
selection requires measured memory and disk capacity and may warrant a
partitioned ingestion design.

## Reference APIs

The implementation uses these documented DuckDB features:

- [CSV import options](https://duckdb.org/docs/current/data/csv/overview)
- [COPY export options](https://duckdb.org/docs/current/sql/statements/copy)
- [DuckDB configuration](https://duckdb.org/docs/current/configuration/overview)
- [Securing DuckDB](https://duckdb.org/docs/current/operations_manual/securing_duckdb/overview)

The automated tests exercise the pinned runtime dependencies recorded in
[DEPENDENCIES.md](DEPENDENCIES.md), including exact CSV/Parquet round trips,
query restrictions, history behavior, integrity checks, and publication failure
recovery.
