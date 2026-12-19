# Data dictionary

M3 stores original Census responses, retrieval provenance, acquisition results,
standardized observations, analytical history, and quality diagnostics. This
dictionary describes the persisted interfaces. The full field-by-field
observation dictionary is in [Normalization](NORMALIZATION.md#use-the-schema-dictionary).
Each analytical generation also includes a machine-readable `schema.json`.

All JSON documents use UTF-8. Application timestamps use ISO 8601 with an
explicit UTC offset; source response headers retain their original formatting.
Hashes are lowercase hexadecimal SHA-256 values. Geographic components remain
strings.

## Locate archive files

Paths in this table are relative to the configured output directory.

| Path | Contents | Update behavior |
| --- | --- | --- |
| `raw/objects/<prefix>/<sha256>.bin` | Original response bytes; `<prefix>` is the first two hash characters. | Identical bytes share one object. Published objects are not edited. |
| `raw/history/<request_id>/<event_id>.json` | Provenance for one successful source retrieval or bundled replay. | A new history entry is written for each successful transport response, including unchanged refreshed responses. Cache reuse does not add an event. |
| `raw/requests/<request_id>.json` | Latest retrieval record for one canonical request. | Atomically replaced when the request is retrieved again. |
| `runs/<run_id>.json` | Configuration, resolved plan, artifacts, results, and errors for one invocation. | Atomically checkpointed during the run and finalized at completion. |
| `logs/<run_id>.jsonl` | Structured events, one JSON object per line. | Appended during the run. |
| `discovery.json` | Catalog reference and discovered release list from the standalone discovery command. | Replaced on the next successful discovery command. |
| `.census-etl-archive.json` | Archive schema version and `live` or `synthetic` evidence type. | Created when the output directory is first bound to one evidence type; prevents mixing live and synthetic archives. |
| `.census-etl.lock` | Active writer PID and start time. | Exists while the process holds the output lock. |
| `transformations/<attempt_id>.json` | ETL inputs, status, generation, counts, and controlled failures. | Checkpointed before processing and finalized after publication or a handled failure. |
| `analytics/current.json` | Current generation identifier and the generation manifest's relative path/hash. | Replaced only after the completed generation passes verification. |
| `analytics/generations/<id>/` | Database, exports, quality, schema, source manifest, and file hashes. | Immutable after successful publication. Previous generations remain available. |

The `.bin` extension is a storage convention. A raw API object still contains
the original JSON bytes, and a bulk text file still contains its original text.
Use the retrieval record's `kind`, `source_url`, and `response_headers` to
identify the object.

The archive type marker contains `schema_version: 1` and `evidence_type`.
Keep this hidden file with the archive when moving or backing it up. Do not
change its evidence type to reuse a demonstration directory for live sources;
use a separate output directory. The demonstration also uses a
`.synthetic-demo` marker to identify its output location.

## Read a retrieval record

The same record shape appears in the history directory, the latest-request
directory, and the run's artifact entries.

| Field | Type | Meaning |
| --- | --- | --- |
| `schema_version` | Integer | Raw record format version; currently `1`. |
| `event_id` | String | Unique identifier for one successful retrieval or replay event. |
| `request_id` | String | SHA-256 of the canonical source URL, excluding authentication query fields. |
| `source_url` | String | Canonical originating request URL with sorted query parameters and without the API key. |
| `sha256` | String | Hash of the original response body bytes. |
| `byte_count` | Integer | Length of the original response body. |
| `fetched_at` | String | Original UTC source retrieval time. Bundled replay preserves the recorded original time. |
| `object_path` | String | Relative path to the raw object under this output directory. |
| `kind` | String | Resource type: `catalog`, `geography_metadata`, `variable_metadata`, `bulk_geography_metadata`, `data`, or `bulk`. |
| `context` | Object | Source-selection details and the evidence label described below. |
| `response_headers` | Object | Available headers selected from `content-type`, `content-length`, `etag`, `last-modified`, and `date`. Header names are lowercase. |
| `status` | Integer | Successful transport status code. Bundled replay reports `200` without making an HTTP request. |
| `attempts` | Integer | Transport-reported attempt count. Bundled replay reports `1` without a network attempt. |
| `revision` | Integer | Locally observed byte-version counter for this canonical request; starts at `1`. |
| `previous_sha256` | String or null | Hash preceding the latest observed change. Null when no previous changed version exists. |

The canonical URL normalizes parameter ordering, not every possible semantic
equivalence between queries. A differently ordered `get` variable list can
create a different request identity even if it returns equivalent observations.

`revision` increases when a newly retrieved body differs from the preceding
body for the same request. Refreshing unchanged bytes creates a retrieval event
but retains the revision number. If a source returns an older body again after
an intervening change, it creates another local revision while reusing the
existing content object.

These are **local byte revisions**, not official Census revision identifiers.
Differences can reflect formatting or metadata rather than statistical changes.
The optional source `etag` and `last-modified` headers are preserved as supplied;
the application does not interpret them as official revision numbers.

### Read the context object

| Field | Present for | Meaning |
| --- | --- | --- |
| `evidence_type` | Every pipeline artifact | `live` for authentic official bytes, including bundled replay; `synthetic` for fixtures. |
| `source_mode` | Artifacts since M2 | `network`, `bundled_official`, or `synthetic`. A cached artifact retains its original retrieval mode. |
| `dataset` | API and recognized bulk metadata/data | Exact product identifier, such as `acs/acs5`. |
| `release_year` | API and recognized bulk metadata/data | Published vintage selected from the catalog or recognized bulk URL. |
| `group` | Group-specific variable metadata | Requested detailed-table group. |
| `title` | API data | Dataset title taken from the discovery catalog. |
| `period_start_year` | API data | `release_year - 4` for ACS 5-year data; otherwise the selected year. |
| `period_end_year` | API data | Selected release year. |
| `geography` | API data | Configured selection, with `level`, `state`, `code`, `name`, and optional `county`. |
| `variable_batch` | API data | One-based batch number within the selected variables for a release. |
| `name` | Bulk | Configured source label. |
| `reporting_period` | Bulk | User-supplied period label; not inferred from file contents. |
| `format`, `table`, `variables` | Recognized bulk | Adapter format, source table, and selected API-style estimate fields. |
| `geography_labels_url` | Recognized bulk | Archived official geographic-name source. |

A metadata record can be reused by several runs. Its context describes the
retrieval that produced that record. Each run separately preserves its own
configuration and request plan.

## Read a run manifest

| Field | Type | Meaning |
| --- | --- | --- |
| `schema_version` | Integer | Run manifest format version; currently `1`. |
| `application_version` | String | CensusETL version that created the run. |
| `run_id` | String | Unique run identifier used in filenames. |
| `started_at` | String | UTC start time. |
| `finished_at` | String or null | UTC completion or interruption time; null while active. |
| `status` | String | Run outcome described below. |
| `mode` | String | `plan` or `fetch`. |
| `evidence_type` | String | `live` or `synthetic`. |
| `source_mode` | String, since M2 | The invocation's transport mode: `network`, `bundled_official`, or `synthetic`. Read each artifact's mode and `cached` flag for actual source retrieval details. |
| `configuration` | Object | Validated configuration snapshot with absolute paths and no API-key value. |
| `refresh` | Boolean | Whether cached release metadata and selected responses were bypassed. |
| `plan` | Array, when planning succeeds | Resolved source requests. |
| `planned_data_requests` | Integer, when planning succeeds | Number of statistical API batches. |
| `planned_bulk_files` | Integer, when planning succeeds | Number of configured bulk downloads. |
| `artifacts` | Array | Successfully obtained or reused resources with their retrieval records. |
| `results` | Array | Selected data or bulk requests that passed acquisition validation. |
| `warnings` | Array of strings | Accepted conditions requiring attention, such as missing optional companions. |
| `errors` | Array of objects | Failure messages, with a source URL for request-specific failures. |

The `configuration` snapshot contains the environment variable **name** in
`key_env`; it does not contain its value. Absolute local paths are included for
reproducibility and can reveal local directory names if you share a manifest.

### Interpret the run status

| Status | Meaning |
| --- | --- |
| `running` | Execution has started and has not finalized. A forcibly terminated process can leave this status behind. |
| `planned` | Release and metadata planning succeeded. The selected statistical responses and bulk files were not acquired. |
| `complete` | All planned acquisitions passed the acquisition checks. |
| `partial` | At least one selected acquisition succeeded and at least one failed. |
| `failed` | Planning failed or no selected acquisition succeeded. |
| `interrupted` | The process handled a keyboard interruption and wrote a checkpoint. |

A completed run with accepted empty responses can still contain zero-row
results when `allow_empty = true`. Read its warnings and validation summaries.
`complete` describes acquisition checks. A separate successful transformation
and analytical generation verify normalization and export consistency. Neither
status establishes comparability between different statistical products or
geographic boundaries.

### Read a planned request

Every plan entry contains `kind`, `url`, `params`, and `context`.

- For API data, `variables` lists that batch's requested fields and `geography`
  contains its configured geographic selection. `params` contains `get`, `for`,
  and any `in` predicate. `NAME` is included in each batch.
- For bulk files, `expected_sha256` contains the optional pinned hash or null.
  `params` is empty. The whole configured source file is selected.

The plan is resolved before statistical acquisition begins. If planning fails,
the `plan` and count fields can be absent while `artifacts` still contains
successfully acquired catalog or metadata responses.

### Read artifacts and results

An artifact contains `record`, a full retrieval record, and `cached`, a Boolean
that indicates whether this invocation reused its bytes. Cache reuse does not
add a new network-retrieval history entry. The run still records that reuse.
Each artifact also preserves `selection_context`, which records this invocation's source selection.
Processing uses it for current bulk variable selections while preserving the
original cached retrieval's context. Changing a cached file's selected variables
therefore changes the analytical selection without changing its raw bytes.

Each successful result contains:

| Field | Type | Meaning |
| --- | --- | --- |
| `status` | String | `acquired`, including accepted cached responses. Check the associated artifact's `cached` field for network provenance. |
| `kind` | String | `data` or `bulk`. |
| `request_id` | String | Request whose object supplied this result. |
| `sha256` | String | Accepted object's content hash. |
| `validation` | Object or null | API shape summary, or null for a bulk file that passed its basic checks. |

API validation summaries contain `row_count`, `headers`, and `empty`. Rows are
not repeated in the manifest; they remain in the raw object. Batch geographic
identities are checked during acquisition but are not stored as an additional
analytical table.

An artifact can be present without a successful result if a later check, such
as consistency between variable batches, rejects that acquisition. Use the
run's status, results, and errors together.

## Read logs and discovery output

Each event in `logs/<run_id>.jsonl` contains `time` and `event`. Current events
are `run_started`, `acquired`, `cache_hit`, `request_failed`, and `run_finished`.
Event-specific fields can include `mode`, `kind`, `source_url`, `sha256`,
`byte_count`, `message`, or `status`. Successful response records include their
attempt count; the logger does not create a separate entry for every retry.

The standalone `discovery.json` contains `catalog`, a retrieval record, and
`releases`, an array of objects with `year`, `dataset`, `title`, and `base_url`.
It is separate from a plan/fetch run manifest.

## Interpret raw source values

API responses use a header row followed by data rows. Published values are
preserved as strings or JSON nulls. Geographic fields such as `state`, `place`,
and `county` retain their leading zeroes. A `GEO_ID` column is retained when
requested or supplied by the source. M3 separately builds canonical FIPS/GEOID
columns from validated components; it does not harmonize historical boundaries.

Margins of error, annotations, and special numeric codes remain unchanged in
the raw archive and in the analytical `raw_*` columns. Qualified values are
represented by explicit statuses and nullable numeric fields. See
[Normalization](NORMALIZATION.md) for every status and field rule.

## Read analytical tables

| Table | Key | Contents |
| --- | --- | --- |
| `observations` | `observation_id` | The current complete selected snapshot, with the same 43 columns as CSV and Parquet. |
| `observation_history` | `(observation_id, revision)` | Observation values plus local revision, change type, generation, and timestamp. New or changed content adds a history row; removals add a deletion row containing the prior values. |
| `etl_runs` | `generation_id` | Published generation, input fingerprint, source run, timestamp, row/change counts, and previous generation. An unchanged replay does not add a publication row. |
| `warehouse_metadata` | `key` | Schema version, application version, current generation/fingerprint, and evidence type. |

`observation_id` is a deterministic SHA-256 of product, release, geographic
level, canonical GEOID, and variable. The `record_hash` is a deterministic hash
of the normalized semantic fields. Source references, source acquisition
method, and original optional `source_geoid` do not affect that semantic hash;
source changes are additionally tracked in generation fingerprints.

`observation_history.revision` is a local observation-content revision. It is
distinct from a raw retrieval's byte revision. Neither is an official Census
revision number. The application preserves available official response headers
and metadata without inventing an official revision identifier.

Read [Normalization](NORMALIZATION.md) for the 43 column definitions and
[Warehouse operations](WAREHOUSE.md) for full SQL examples. `sql/schema.sql`
provides a readable schema reference. `sql/import_csv.sql` demonstrates lossless
CSV import with explicit identifier and numeric types.

## Read generation and transformation records

| Generation field | Meaning |
| --- | --- |
| `generation_id`, `previous_generation_id` | Current publication identity and its predecessor. |
| `source_run_id` | Complete acquisition used for this publication. |
| `fingerprint` | Hash of transformation version, schema, semantic observations, and relevant source identities/content. |
| `row_count`, `row_digest` | Current observation count and ordered semantic-content digest. |
| `changes` | Counts of inserted, updated, deleted, and unchanged observations. |
| `files` | Relative paths to the six published data/metadata files. CLI receipts resolve these to absolute paths. |
| `hashes` | SHA-256 and byte count for each published file. |

An ETL journal records `attempt_id`, source run, evidence/mode, start/end time,
status, and—after success—fingerprint, generation, row count, and changes.
Statuses are `running`, `published`, `unchanged`, `failed`, or `interrupted`.
Handled failures include a controlled error message. A forced process kill can
leave a journal marked `running`; verify the current pointer before recovery.

## Interpret quality counts

`quality.json` combines normalization results, adapter counts, acquisition
warnings, and publication changes. Counts use explicit populations: source
cells before duplicate collapse, unique output observations, and each status's
observation count. Read the file's denominator fields when comparing rates.
Missing, suppressed, or qualified values remain records with statuses; they
are not automatically dropped or replaced with zero.

Adapter counts distinguish selected source rows, filtered geographies,
unsupported bulk components/levels, repeated source fields, empty responses,
and ancillary raw-only files. A missing configured bulk geography is an error,
not a filtered-row count. A source scalar repeated across overlapping requests
is not itself an extra output observation.

CSV reserves an unquoted `\N` for null and quotes every nonnull value. An empty
string remains `""`, and a literal backslash-N string remains `"\N"`. Preserve
these distinctions with the explicit schema; ordinary type inference cannot
guarantee a lossless import.


## Read M3 operational records

The new records leave the 43 observation columns and schema version 1 unchanged.
All timestamps below use UTC. Application version identifies the code release;
it is separate from each record format's schema or report version.

| Path or report | Fields and meaning |
| --- | --- |
| `jobs/<job_id>.json` | `schema_version`, `application_version`, `job_id`, `started_at`, `finished_at`, `status`, `evidence_type`, project/configuration/output paths, `refresh`, and `report_path`; successful work also includes `etl` and `audit` receipts |
| `jobs/latest.json` | Completed `job_id`, relative `report_path`, report `sha256`, and schema version; published only after the job's final checkpoint |
| `status` response | Check time, application/output/evidence identity, `writer_lock_present`, current generation, acquisition count/latest acquisition, and latest completed job |
| `audit` response | Current generation and source run, source/archive/export verification, number of compared observations/columns/scalars, source references, and quality/provenance checks |
| Acceptance directory | `.census-etl-acceptance.json` marker, latest `acceptance-report.json` and `.md`, and `attempts/<id>/` containing each isolated check's data and report |
| Acceptance JSON | `report_version`, application/attempt identity, start/end UTC, overall status, scope, actual platform/Python, per-check results, `external_gates`, `requirement_evidence`, report paths, and failed check names |
| Backup ZIP | `BACKUP-MANIFEST.json` plus relative output file paths; manifest includes format/application identity, evidence type, current generation when present, creation time, per-file byte counts/SHA-256 values, file count, and total bytes |

A job starts as `running` and ends as `passed`, `failed`, or `interrupted` when
handled. A hard process termination can leave `running`. The latest-job pointer
selects a completed report and is validated against its saved hash. It does not
select or roll back an analytical generation. Acquisition and transformation
retain their own status vocabularies and journals.

Acceptance check statuses include `passed`, `failed`, `interrupted`, `not_run`,
and `not_requested`, according to the executed path. A failed prerequisite
leaves dependent checks explicitly unperformed. Overall `passed` applies to the
requested technical checks; it does not turn an external `not_run` gate into a
pass. The authenticated API gate requires fresh statistical API responses.
Bulk-only live acceptance leaves that gate unrequested. Platform fields state
where the process actually executed, and client repository delivery/sign-off
are never inferred by the software.

See [Acceptance](ACCEPTANCE.md), [Scheduling](SCHEDULING.md), and
[Backup and restore](BACKUP-RESTORE.md) for commands, exit codes, and failure
procedures. Absolute historical paths in reports are provenance, not portable
instructions to locate data after a move; current generation pointers and
backup members use relative paths.
