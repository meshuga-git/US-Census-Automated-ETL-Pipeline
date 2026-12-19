# Known limitations

M3 provides a complete local ETL for its documented source interfaces. Use this
page to decide whether a new selection needs configuration, a reviewed semantic
mapping, an adapter, or a separate statistical analysis.

## Source and product coverage

Supported API products are ACS 1-year and 5-year detailed tables and Decennial
SF1, DHC, and PL datasets. Exact releases and variables must exist in the
published catalog and metadata. Profile, subject, microdata, experimental,
time-series, and other products are not automatically interchangeable with
these interfaces.

The bulk adapter reads modern ACS table-based pipe-delimited `.dat` files and
the matching metadata and geographic labels. It does not read legacy ACS
sequence files, ZIP archives, arbitrary CSV schemas, or Decennial bulk formats.
Use API acquisition for supported older products. An unsupported file can be
archived through `fetch`; `run` requires a supported adapter or an explicit
ancillary `format = "raw"` setting.

Default geography label URLs follow the recognized table's product and vintage.
For an explicit `geography_labels_url` override, the user must verify that
correspondence. The application checks the official host and label schema,
but a generic label file does not supply enough information to prove its
product and vintage automatically.

Each configured geography must appear in every selected bulk table. Table
availability can differ within one release. In the delivery checks, Alameda's
2023 population row existed, but its B15003 educational-attainment row was
absent. The application rejected that incomplete selection and reported the
affected table and geography. The supplied six-topic example uses Houston and
Los Angeles, whose selected rows were verified. This is a source-availability
restriction, not a substitute value or a zero count.

## Statistical interpretation

Published observations retain their exact products, variables, and reporting
periods. ACS 5-year values are period estimates. Decennial values have a
different statistical basis. The application does not combine overlapping
periods, compute significance tests, aggregate MOEs, derive rates, harmonize
historical variables, or adjust dollar values for inflation.

Reviewed topic/unit mappings cover the supplied default tables and basic
Decennial totals. Additional published numeric fields can be processed, but
unreviewed units remain `unknown` with a quality flag. Source metadata that does
not publish a universe leaves `universe` null; the application does not invent
one from a table title.

ACS special values and annotations have explicit statuses. Unknown annotations,
including uninterpreted Decennial errata, do not become ordinary valid values.
The raw field remains available for review. Bulk files can omit annotations
available from the API. M3 preserves only information actually supplied and
flags ambiguous open-ended median results; it does not invent a bound direction.

The schema stores numeric values exactly as `DECIMAL(38,9)`: up to 29 integer
digits and 9 fractional digits. Values that cannot fit exactly are rejected.
This is suitable for the reviewed statistical observations; arbitrary future
numeric interfaces may require a versioned schema change.

## Geographic coverage and comparability

API configuration supports place, state, county, and county subdivision. A
municipality name is a descriptive configuration label, not a FIPS lookup.
Different municipal structures can require different geographic levels.

Bulk processing supports those total-component levels and the national total.
Other summary levels and geographic components are counted as unsupported and
excluded. An explicit configured supported geography that is absent is an
error. Inspect adapter counts when processing a whole file without filters.

FIPS components and GEOIDs remain strings. A shared code across vintages does
not prove unchanged boundaries, a shared legal entity, or comparable coverage.
`geography_reference_year` is the source dataset vintage; it is not a verified
legal boundary effective date. `boundary_harmonized` is false. There is no
spatial crosswalk, geometry processing, or population allocation between
historical boundaries.

## Incremental semantics

The current snapshot is the complete selection for one successful run. Include
all years, places, and fields you want in that snapshot. Removing a selection
records deletions from the current table while retaining history and old
generations. Unchanged source fingerprints reuse the current generation.

The API catalog is refreshed for every API acquisition or plan. Other resources
are cached indefinitely until `--refresh`. Cached data proves the preserved
bytes are intact; it does not prove the official source is unchanged today.
No schedule is registered automatically. M3 includes client-managed Windows
Task Scheduler and cron examples that run `job --refresh`. There is no HTTP
conditional-request optimization or external change-data-capture service.

Source revision counters describe locally observed byte changes. Observation
revisions describe normalized content changes. They cannot reconstruct source
versions never retrieved, establish an official Census revision identifier,
or distinguish every methodological revision automatically. Available source
headers and variable metadata remain in the archive.

## Resources and storage

The application buffers each response and assembles the selected observations
in memory. The per-response byte limit and per-selection observation limit are
bounds, not memory guarantees. JSON decoding, label dictionaries, sorting,
provenance strings, Polars frames, and verification can require several times
the raw input size. Nationwide multi-year workloads were not performance tested.

Some five-year geography label files exceed the default 64 MiB response limit.
Raise the limit deliberately or use small API selections. The exact setting
is documented in [Configuration](CONFIGURATION.md).

Every changed generation stores a full database copy and complete current
exports. There is no automatic retention policy, compaction, or schema migration.
Keep enough free disk space for the previous generation, staged database, and
new outputs. Publication assumes a local filesystem supporting atomic rename;
network filesystems and concurrent direct writes from other programs are outside
the tested operating model. The application uses one writer per output folder.

A forced process kill can leave a stale lock, unfinished journal, staging files,
or a completed but unselected generation. The last valid current pointer
remains authoritative. See [Maintenance](MAINTENANCE.md) before removing a lock.
A failure writing the final attempt journal after successful pointer publication
can report an error even though the new generation is usable; check and verify
the current pointer when diagnosing a disk error.

## Queries and exports

The CLI accepts one read-only SQL statement and disables external access.
The query row limit bounds returned rows, not query time or intermediate memory.
The tool is intended for trusted local analytical use. It is not a hosted
multiuser service or a sandbox for adversarial compute workloads.

CSV has no native types. Use the supplied explicit schema and null convention
to preserve zero-padded FIPS, decimals, nulls, empty strings, and literal
backslash-N values. Spreadsheet software can infer destructive types; prefer
Parquet or DuckDB for exact analytical exchange.

## Verification boundaries

The offline suite exercises the actual pipeline with labeled fixtures and
original bundled source files. Public live bulk ETL was checked against original
source fields. No activated Census API key was provided, so authenticated live
statistical queries remain a client acceptance step. The tests do not validate
all possible source releases, variables, or geographies.

This delivery was executed on Linux with CPython 3.11.18. Windows launchers,
Windows Python 3.11 paths, and a three-platform CI workflow are included. The
installer was tested in a path containing spaces and Hebrew characters on Linux.
That is not a claim of Windows or macOS execution. The client should run the
included checks on the target computer before operational use.

M3 provides commands and reports for client-specific acceptance, plus
maintenance, scheduling, and handover procedures. The complete client Statement
of Work, final selection, activated API key, and Git remote were not provided.
A repository-ready source archive is supplied; no client remote was changed.
A passed technical check is not a contractual client sign-off.


## Audit and job scope

Source reconstruction compares the archived selection with the current output
using the installed processing rules. It is stronger than checking file hashes
alone, but it is not an independent statistical algorithm or a remote freshness
check. An audit can fail after a future semantic software change until an
explicitly reviewed re-transformation is performed. M3 keeps M2's schema and
normalization fingerprint compatible.

`status` reports the latest completed job and current generation. It does not
run the complete source audit. A process killed without exception handling can
leave a running job report and stale writer lock. Read the job journals and
maintenance procedure before clearing a lock.

A job audits after publication. If that audit fails, its exit code and report
indicate failure; the tool does not automatically roll back the current pointer.
The failed generation remains available for investigation. Before operational
use, inspect the report and either resolve the issue or restore a verified
backup into a new directory.

## Backup scope

Backup is a snapshot of the selected output directory. It includes regular
files, raw history, analytical generations, and operational reports. It captures every regular file inside that directory, including any unrelated
files or credentials placed there. Keep credentials out of the output. It does
not capture project source, configuration, installed packages, scheduler files,
or other files located outside the selected output, and it does not export
environment variables. Retain the source release and configuration separately.

The ZIP is not encrypted or digitally signed. SHA-256 checks detect changed
files, but someone who controls the ZIP can also rewrite its manifest. Keep
backup storage under your control. Raw-only archives can be backed up when
internally valid; only archives with a current analytical generation receive
analytical verification during backup. Restore revalidates current outputs;
run `audit` afterward for source reconstruction. Older retained generations
are preserved byte-for-byte, but only the current generation receives full
analytical revalidation.

Backup publication requires hard-link support on the destination filesystem.
Create the ZIP on an ordinary local Linux filesystem or NTFS volume before
copying it to a device without this capability. Restore paths must be new and
must not contain symlink or reparse-point components. The default total
uncompressed-byte limit is 4 GiB; at most 100,000 payload files are accepted.
Disk capacity must also accommodate staging, the source, and the finished ZIP.
The tool has no destructive automatic pruning or retention policy.
