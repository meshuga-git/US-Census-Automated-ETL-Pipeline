# Maintenance

## Preserve a reproducible run

Keep the source release, configuration, and complete output directory together.
The raw archive contains source bytes, retrieval references, timestamps,
checksums, and acquisition manifests. Analytical generations contain current
observations, observation history, export files, schema information, and quality
results. Copying only a database or raw object loses part of that context.

Do not put your Census API key in Git, examples, run notes, or support messages.
The application reads it from the environment variable named by `key_env`
(`CENSUS_API_KEY` by default) or a hidden interactive prompt.
Use your own or your client's activated key.

In this guide, `python` means the project environment's Python executable:
`.venv/bin/python` on Linux or macOS, or `.\.venv\Scripts\python.exe` on Windows.
Substitute your configured output directory when it differs from `output`.

## Acquire another reporting period

1. Discover the published releases for your dataset:

   ```sh
   python -m census_etl discover --dataset acs/acs5 --output output
   ```

2. Update the years, products, geographic selection, or variables in your
   configuration. See [Configuration](CONFIGURATION.md) for supported settings.
3. Validate the configuration and inspect the request plan:

   ```sh
   python -m census_etl validate --config config.local.toml
   python -m census_etl plan --config config.local.toml
   ```

4. Acquire and publish the data, then reconstruct and audit the current snapshot:

   ```sh
   python -m census_etl run --config config.local.toml --prompt-key
   python -m census_etl audit --output output
   ```

These examples use the personal `config.local.toml` created in the quickstart.
If you use the supplied starter configuration, substitute `config.toml`. For
unattended operation, provide the key through the configured environment variable
and run `job --config config.local.toml --refresh`. The job performs acquisition,
publication, and source reconstruction audit while holding one output lock, then
writes its result under `output/jobs/`. See [Scheduling](SCHEDULING.md) to review
and install an operating-system schedule under your own account.

A configured year does not make a release available. CensusETL validates the
requested product and year against available source metadata. It preserves the
source product, release vintage, and reporting period instead of treating
incompatible datasets as interchangeable.

## Understand incremental behavior

A complete acquisition manifest defines one selected observation snapshot.
Publication compares that snapshot with the previous current observations and
classifies inserted, updated, deleted, and unchanged records. Removing a
municipality, variable, or year from your selection removes its observations
from the current table. Previous observations remain available in history.
Use separate output directories for independent selections that should not
replace each other.

Reprocessing the same current input fingerprint reuses the existing analytical
generation. A changed source selection or source contents can create a new
generation. The pipeline publishes a completed generation before atomically
updating `analytics/current.json`. A failed transformation or publication leaves
the previous current generation available.

A normal acquisition reuses cached responses. To retrieve source responses again
and check for changes, run:

```sh
python -m census_etl run --config config.local.toml --refresh --prompt-key
```

Source-byte changes and standardized observation changes are different events.
A refreshed response can differ without changing a statistical value. Review
retrieval provenance, the ETL audit table, and observation history together.
The application does not invent an official Census revision identifier when the
source does not provide one.

## Transform saved sources offline

To process the latest complete acquisition without network access, run:

```sh
python -m census_etl transform --output output
python -m census_etl audit --output output
```

For a specific complete acquisition, use its run identifier:

```sh
python -m census_etl transform --output output --run-id RUN_ID
```

Replace `RUN_ID` with an identifier from a saved acquisition manifest. An
incomplete acquisition cannot be published as a complete analytical snapshot.
Correct the acquisition failure and rerun `run` or `fetch` first.

Do not run simultaneous writers against the same output directory. If a writer
lock remains after a process crash, confirm that no writer is running before
following the reported recovery instructions. Preserve failed-run evidence until
you understand the failure.

## Review data quality

Read each generation's `quality.json`, schema, and source manifest. Check both
estimate and margin-of-error statuses before calculating summaries. A missing,
suppressed, controlled, bounded, or unrecognized value must not be treated as an
ordinary numeric estimate. The pipeline retains raw values and annotations for
inspection and distinguishes absent companions from published nulls.

Use a local query to inspect the current status distribution:

```sh
python -m census_etl query --output output --sql "SELECT dataset, release_year, estimate_status, count(*) AS observations FROM observations GROUP BY dataset, release_year, estimate_status ORDER BY dataset, release_year, estimate_status"
```

Consult [Data dictionary](DATA-DICTIONARY.md) for field definitions and status
semantics. The application does not automatically adjust historic dollar values
for inflation or reconcile geographic boundaries across vintages. The same
GEOID in two releases does not guarantee unchanged boundaries.

## Review an unattended job

Run `status` to inspect the current generation, latest acquisition, latest
completed job, and lock state without starting an acquisition:

```sh
python -m census_etl status --output output
```

Each job saves `jobs/JOB_ID.json`. The verified `jobs/latest.json` pointer identifies
the most recently completed job. Use the recorded status, error, source run,
publication, and audit together. An older successful generation can remain
available after a failed new job. A saved generation therefore does not, by
itself, prove that the latest scheduled attempt passed.

Acquisition or transformation failures preserve the previous current generation.
An audit runs after a successful publication. If that audit fails, the job is
marked failed and retains its evidence, but it does not roll back the generation
that was just published. Stop downstream use of that result, inspect the failure,
and restore a verified backup into a new directory or reacquire as appropriate.

The process exits with zero for a passed job and a nonzero status for failure.
Keep scheduler history and any redirected standard error: configuration or lock
failures can occur before a job journal is created. A process forcibly killed by
the operating system can leave a `running` journal and a writer lock. Confirm
that no writer remains before following the lock recovery instructions. Do not
delete a lock to make overlapping jobs run.

## Back up and restore

Run the M3 backup command against a complete output directory. It takes the
writer lock, verifies the raw archive and published analytics, and creates a ZIP
with a size and SHA-256 inventory. The destination must be a new file outside
the source output tree. Choose a local filesystem that supports hard links for
atomic backup publication:

```sh
python -m census_etl backup --output output --destination backups/census-before-update.zip
python -m census_etl inspect-backup --backup backups/census-before-update.zip
```

Use a new name for each backup. The commands do not overwrite an existing backup.
`inspect-backup` checks its member paths, inventory, lengths, and hashes without
extracting it. Hashes establish consistency with the included manifest; they are
not a digital signature that establishes who supplied an untrusted archive.

Restore into a new directory, then audit the reconstructed observations:

```sh
python -m census_etl restore --backup backups/census-before-update.zip --destination restored-output
python -m census_etl audit --output restored-output
python -m census_etl status --output restored-output
```

The restore command refuses existing files and directories, including an empty
directory. It validates in a staging directory before publishing the restored
output. Select the restored path in your configuration only after the restore
and audit pass. Keep the old output available for comparison or rollback.

The ZIP includes the complete output, including raw objects, retrieval records,
acquisition manifests, analytical generations, project markers, and operational
reports. It excludes the active writer lock. Back up source code, dependency
pins, and your configuration separately if they live outside the output. The
command does not know about files outside its selected output tree and does not
redact arbitrary user files placed inside it. Never store credentials there.
Recreate `.venv` with setup instead of backing it up.

The default backup and restore limit is 4 GiB of uncompressed payload. For a
larger trusted archive, supply a reviewed byte limit with `--max-bytes`; use the
same suitable bound for inspection and restore. Ensure adequate free space for
the ZIP, staging output, and retained current data. Unsafe member paths, links,
case-colliding names, damaged bytes, and unsupported file types are rejected.

Do not edit published generations in place or manually change the current
pointer. Restore a known-good complete backup or reacquire into a separate
directory when integrity checks fail. Preserve the affected archive while
investigating a discrepancy.

M3 does not automatically prune source objects, retrieval records, job reports,
acceptance attempts, or analytical generations. Establish a retention policy.
Do not independently delete files that manifests still reference. Back up the
whole archive before any manual cleanup, and verify retained outputs afterward.

## Upgrade M2 to M3

M3 keeps the configuration and observation schema at version 1 and retains M2's
runtime pins. Test the actual M2 output that you intend to carry forward. Use
these steps before changing a production workflow:

1. Pause the existing user-owned schedule and wait for its current job to finish.
2. Extract M3 to a new project directory. Run setup and `CHECK-KIT.bat` or
   `sh check-kit.sh`. Keep the M2 source and output available.
3. Copy the local configuration into M3. Validate it with `validate --config`
   before fetching anything. Do not copy a virtual environment.
4. Use M3's Python to back up the M2 output into a new ZIP outside that output.
   Inspect the ZIP, then restore it to a new M3 output directory. The preceding
   commands accept absolute paths, including paths containing spaces when quoted.
5. Audit the restored output and query representative estimates, margins of
   error, geographic identifiers, and historical rows. Compare them with M2.
6. Set the copied configuration's `project.output_dir` to the restored directory.
   Validate it, then run the separate live acceptance against the intended source
   selection. Live acceptance uses its own isolated output.
7. Run one manual `job --config config.local.toml --refresh` using the same
   account and key environment intended for scheduling. Review its saved result.
8. Review the new schedule definition and install it only when these checks pass.
   Keep the old schedule disabled, so the two releases cannot write concurrently.

For rollback, stop the M3 schedule and retain its output for diagnosis. Point the
old workflow at the preserved M2 output and verify it before resuming the old
schedule. Do not replace the preserved M2 archive with a partially tested copy.

## Maintain future releases

Test a new source release in a separate project directory. Run setup to create
its private environment, install the pinned development requirements, run the
automated suite, and run the offline installation check. Use a copy of a real
archive when testing compatibility before changing a production workflow.

Update runtime and development requirement pins deliberately. Retest with
Python 3.11 and the intended operating system and architecture. DuckDB database
compatibility and Polars export behavior require verification when upgrading
those dependencies. Keep the previous source release and a complete backup until
the new release is verified.

Document any schema migration before applying it. Include its effects on
record identity, semantic hashes, historical records, and export consumers.
M3 does not include an automatic schema migration implementation. A future schema
change requires a documented migration or rebuilding from preserved sources in
a separate output directory. See [Warehouse](WAREHOUSE.md) for the current
schema compatibility checks.
Follow the [Google developer documentation style guide](https://developers.google.com/style)
for project prose and the
[Google Python style guide](https://google.github.io/styleguide/pyguide.html#38-comments-and-docstrings)
for Python docstrings.
