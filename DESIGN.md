# CensusETL architecture

Version 1.0.0 targets Python 3.11. The application combines a local raw archive
with immutable analytical generations to support reproducible acquisition,
exact normalization, and safe incremental publication.

## Follow the processing flow

1. Read strict TOML settings and preserve geographic codes as strings.
2. Resolve published products, vintages, variable definitions, and geographies.
3. Reuse verified source bytes or retrieve and validate new responses.
4. Finalize a complete acquisition manifest. Partial acquisitions stop here.
5. Assemble API batches or selected bulk rows into source observations.
6. Normalize identifiers, periods, values, qualifications, and provenance.
7. Compare the complete selection with the current analytical generation.
8. Stage a database transaction, Parquet, CSV, quality results, and schema.
9. Verify all formats and file hashes, then publish one current pointer.
10. For an operational job, replay the selected source manifest, compare every
    observation field, and finalize the persisted job report.

## Use the module boundaries

| Module | Responsibility |
| --- | --- |
| `config.py` | Strict settings, geographic strings, resource bounds |
| `catalog.py` | Release discovery, metadata, vintage-specific defaults |
| `http.py` | Official HTTPS transport, credentials, retries, response bounds |
| `archive.py` | Original content objects and retrieval history |
| `pipeline.py` | Acquisition plans, validation, manifests, raw verification |
| `bulk.py` | ACS table identity, headers, geographic names, GEO_ID parsing |
| `adapters.py` | Complete-manifest checks and source observation assembly |
| `normalize.py` | Statistical values, statuses, periods, identifiers, duplicates |
| `schema.py` | Shared 43-column schema and semantic content hashes |
| `warehouse.py` | Transactional history, publication, queries, verification |
| `etl.py` | Complete-run selection, normalization, fingerprints, journals |
| `audit.py` | Verify the archive and current generation, then reconstruct and compare every observation column |
| `acceptance.py` | Isolated acceptance attempts, explicit check statuses, and JSON/Markdown reports |
| `backup.py` | Manifested ZIP snapshots, bounded inspection, and verified restore into a new directory |
| `jobs.py` | Noninteractive acquisition/publication/audit jobs and read-only operational status |
| `files.py` | Atomic JSON writes and the output writer lock |
| `demo.py`, `m2_demo.py` | Synthetic fixtures and authentic bundled replay |
| `cli.py` | Commands, interactive configuration, menu, controlled errors |

## Preserve exact values and identities

The observation key is `(dataset, release_year, geography_level, geoid,
variable_id)`. Identifiers remain strings. Estimates, MOEs, bounds, and
confidence levels use `DECIMAL(38,9)`. Source values remain strings beside
normalized values. Overflow or excess precision fails validation; the
implementation does not silently round.

The semantic hash excludes retrieval timestamps and source reference lists.
The input fingerprint also includes relevant raw source and metadata hashes.
Changed source bytes can therefore create a generation without claiming that
every statistical observation changed.

## Publish a complete snapshot

Each generation contains the current selected observations and retained
database history. Updates classify inserted, updated, deleted, and unchanged
identities. The snapshot is the run's complete selection; it is not an implicit
union of all prior configurations.

The writer holds one output lock across acquisition and transformation. An
operational job retains that same lock through its audit and report completion.
Audit and backup independently acquire the same lock when invoked directly.
The warehouse stages a copy of the previous immutable
database, applies the snapshot in a transaction, writes exports, and compares
every value and type across DuckDB, Parquet, and CSV. It renames the completed
generation and atomically replaces `analytics/current.json` last. A failure
before the pointer update leaves the preceding generation selected. A forced
termination can leave a stale lock or an unselected staging/orphan generation;
maintenance instructions explain recovery.

This design favors reviewable municipal datasets over storage efficiency for
nationwide warehouse workloads. Published generations are retained in full.

## Separate publication from its audit result

Publication verifies exports before changing the current pointer. The subsequent
job audit also rebuilds observations from original sources, verifies the pinned
manifest against its original acquisition record, and compares all 43 columns.
A post-publication audit failure marks the job failed. It does not automatically
roll back the already published generation. Operators can inspect its receipt,
verify the source archive, and restore a previously verified backup if needed.

An audit does not fetch new source data or create a new generation. It validates
consistency and reproducibility under the current normalizer. It is not a
second independent statistical implementation, an official Census certification,
or proof that preserved source bytes are still current on the remote server.

## Preserve recovery and acceptance evidence

Backups list every included regular file with its size and SHA-256. Creation
verifies the raw archive and current analytical generation while holding the
writer lock. Restore validates paths, declared limits, member hashes, archive
integrity, and the current analytical generation in a private staging directory,
then publishes to a new destination. It never overwrites an existing output.
Hash manifests detect accidental changes; they do not provide signed authenticity
against an attacker who replaces both files and manifests.

Acceptance uses a marked directory and unique attempt subdirectories. Offline
checks run synthetic updates/failures and authentic bundled data. Optional live
acceptance uses a separate output and forces new source requests. A successful
bulk run cannot satisfy the authenticated statistical API gate. Windows, client
repository delivery, and client sign-off remain separate recorded gates.

M3 keeps schema version 1 and the normalization fingerprint version `m2.1`.
Application version 1.0.0 therefore does not force a new generation for unchanged
M2 data. New job and acceptance records do not alter the observation schema.

## Control external access

The HTTP transport accepts supported official HTTPS hosts and removes
credentials from persisted URLs. Statistical API queries use the client's
activated key. Bulk files and public metadata do not use that credential.

The CLI SQL interface accepts one read query and disables DuckDB external
access. The application is a local single-user tool, not a multiuser SQL
service. Client code opening DuckDB directly controls its own permissions.

## Keep evidence explicit

`evidence_type` separates authentic official data (`live`) from synthetic
fixtures. `source_mode` distinguishes `network`, `bundled_official`, and
`synthetic` acquisition. Bundled replay retains original retrieval times and
hashes; it does not claim a new live request. Reports distinguish fixture
tests, original-source comparisons, public network checks, and authenticated
API queries.

Read [Normalization](docs/NORMALIZATION.md),
[Warehouse operations](docs/WAREHOUSE.md), and
[Limitations](docs/LIMITATIONS.md) for the implementation contracts.
