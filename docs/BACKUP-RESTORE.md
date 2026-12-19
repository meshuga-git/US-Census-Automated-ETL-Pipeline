# Back up and restore Census outputs

Use a verified backup to preserve an existing CensusETL output and restore it
to a new directory. Backup and restore run offline on Python 3.11. They do not
require an API key, a contractor account, or a separate service.

## Before you begin

Install the project and activate its virtual environment. The examples use
`python -m census_etl`. On Windows, you can use
`.\.venv\Scripts\python.exe -m census_etl` without activating the environment.

Choose an existing output directory containing `.census-etl-archive.json` and
its raw archive. A normal acquisition, the bundled official sample, or the
synthetic demonstration creates this marker. A failed acquisition can be backed
up if its saved raw records are internally valid. Analytics are optional for a
raw-only archive; when a current analytical generation exists, it must pass
verification.

Keep backup files outside the source output directory. Choose a new filename
for each backup and a new directory for each restore. An existing destination,
including an empty directory, is rejected.

Use a local destination filesystem that supports hard links when creating a
backup. Publication uses an atomic hard link to avoid replacing a backup that
another process creates at the same time. Windows NTFS supports hard links
within a volume; see Microsoft's [hard-link documentation][hard-links]. Support
for every filesystem and network mount is not claimed. If your backup device
uses FAT, exFAT, or a network share, create the ZIP on the local project disk,
copy the completed ZIP to that device under a new filename, and inspect the
copied file. The ZIP format does not require hard links for reading or restoring.

## Create and check a backup

1. Finish any acquisition or job using the source output. CensusETL refuses a
   backup while another process holds the output's writer lock.
2. Create the backup using a new filename:

   ```shell
   python -m census_etl backup --output output/census --destination backups/census-001.zip
   ```

3. Save the returned JSON receipt with your operational records. A successful
   receipt has `status: "created"`, a backup ID, the file count, uncompressed
   payload size, ZIP size, ZIP SHA-256, and source validation results.
4. Inspect the completed ZIP, including after copying it to another device:

   ```shell
   python -m census_etl inspect-backup --backup backups/census-001.zip
   ```

Inspection reads every declared file and checks ZIP structure, relative names,
exact membership, byte lengths, and SHA-256 values. It does not extract files,
open the contained DuckDB database, or modify the backup. A successful
inspection has `status: "verified"` and includes the complete manifest.

Inspection establishes container and byte integrity. Restoration also validates
the Census raw archive and the available current analytical generation. If you
need a recovery rehearsal, complete the restore procedure below.

## Restore into a new output directory

1. Choose a destination that does not exist:

   ```shell
   python -m census_etl restore --backup backups/census-001.zip --destination output/census-restored
   ```

2. Check that the receipt has `status: "restored"` and the expected backup ID,
   evidence type, and generation ID. Restore verifies the file manifest, raw
   retrieval records and objects, and current analytical files before publishing
   the destination directory.
3. Check the restored output through the normal application interface:

   ```shell
   python -m census_etl status --output output/census-restored
   python -m census_etl audit --output output/census-restored
   python -m census_etl query --output output/census-restored --sql "SELECT count(*) AS observations FROM observations"
   ```

   The audit and query examples require a published analytical generation.
   A raw-only restore remains suitable for subsequent ETL processing.
4. To continue acquisition into the restored output, update the `output_dir`
   in your working configuration to the new location before running a job.
   Archived configurations retain their original bytes and paths as provenance.

The original output and ZIP remain available. Restore does not switch an active
configuration, replace an existing output, merge directories, or delete previous
backups.

## What the snapshot preserves

The snapshot includes every regular file in the source output, except the
transient root `.census-etl.lock`. This includes the raw object store, latest
request pointers, retrieval history, run manifests, all analytical generations,
current-generation pointer, CSV and Parquet exports, DuckDB files, job receipts,
archive markers, and any additional regular files saved under the output.

Relative paths and exact file bytes survive restoration. The evidence type
(`live` or `synthetic`) and current generation ID are retained and checked.
Previous analytical generations are preserved byte for byte; semantic
validation is performed for the current analytical generation. The raw archive
check covers its stored retrieval history and referenced objects.

Snapshots do not preserve empty directories, filesystem owners, access-control
lists, timestamps, permissions, or hard-link relationships. Symbolic links,
Windows reparse points, sockets, and other special files are rejected. Keep
unrelated files outside a Census output directory if they should not be included.

## Format and limits

Each ZIP contains one root `BACKUP-MANIFEST.json` and regular files under
`data/`. The manifest records the backup format version, application version,
creation time, backup ID, evidence type, current generation ID, validation
receipts, and each file's relative path, byte length, and SHA-256. The manifest
format version is independent of the observation schema version.

| Limit | Default or supported value |
| --- | --- |
| Total uncompressed payload | 4 GiB, excluding the separately bounded manifest |
| Payload file count | 100,000 |
| Manifest size | 32 MiB |
| File-name component length | At most 255 UTF-8 bytes |
| ZIP compression | Stored or DEFLATE; backups use DEFLATE |
| ZIP64 | Supported |
| Encryption | Not supported |

The byte limit bounds extraction before publication. Set a larger positive
integer explicitly for an output that exceeds 4 GiB, using the same allowance
for backup, inspection, and restoration:

```shell
python -m census_etl backup --output output/census --destination backups/census-large.zip --max-bytes 8589934592
python -m census_etl inspect-backup --backup backups/census-large.zip --max-bytes 8589934592
python -m census_etl restore --backup backups/census-large.zip --destination output/census-large-restored --max-bytes 8589934592
```

Provide free disk space for the complete staged ZIP or the uncompressed restored
output. A restore stages files under the destination's parent directory so
publication stays on that filesystem. File-count and manifest limits are fixed
in this release. Long complete paths remain subject to the destination operating
system's configuration and filesystem limits.

The implementation rejects absolute paths, traversal components, backslashes in
ZIP member names, drive paths, invalid Windows names, duplicate entries, case
and Unicode-normalization collisions, file/directory collisions, and ZIP links.
It also rejects unlisted or missing members, size or hash mismatches, unsupported
compression, and corrupt ZIP streams. Portable naming follows the relevant
Windows [file-naming constraints][file-names]. ZIP handling uses Python's
standard-library [`zipfile` module][zipfile].

## Failure handling and concurrent access

Backup holds the source output lock while checking and copying files. It also
reserves the destination with a sibling `.census-destination-*.lock` file. Restore
uses the same destination-reservation mechanism and extracts into a private
`.census-restore-*` directory.

Before publication, errors and normal interruption remove the operation's own
temporary files and reservation. Cleanup checks filesystem identity so it does
not delete an entry that another actor replaced. A failed backup leaves the
source usable. A failed restore leaves the ZIP and existing outputs usable.
Parent directories created for the requested destination may remain empty.

Destination reservation serializes cooperating CensusETL commands. Run backup
and restore in directories controlled by the operator, and keep unrelated
programs from modifying those directories during an operation. Filesystem
checks are not a security boundary against a process that can continually
replace parent directories or race the final restore rename. The code checks
for an existing restore destination before publication; it does not provide a
portable operating-system transaction against noncooperating directory writers.

A forced process kill or power failure can leave a lock or staging entry. Check
that the recorded process has stopped and no acquisition, backup, or restore is
running before removing that abandoned lock or staging entry manually. The
application does not remove another process's lock automatically. Re-run
inspection after an interrupted file transfer or storage failure.

If backup creation reports that hard links are unavailable, keep the source as
it is and choose a supported local destination. Then copy and inspect the
completed ZIP as described above. The application does not fall back to a
publication method that can overwrite an existing backup.

## Integrity and maintenance

SHA-256 detects changed bytes relative to the manifest. It does not authenticate
the person who created a ZIP: an actor who changes both a file and the manifest
can recompute the hash. Store backup receipts separately if you need to compare
the complete ZIP hash after transfer. Only restore backups from a trusted source;
restoration opens the included analytical database during validation.

This release does not encrypt backups, sign them, schedule them automatically,
or apply a retention policy. Keep at least one independently stored verified
copy according to your own recovery requirements. Avoid placing secrets or
unrelated private files inside an output directory. Normal CensusETL operation
does not save the Census API key in output artifacts.

Use `python -m pytest tests/test_backup.py` for the focused recovery tests. They
cover an authentic official sample, synthetic revision history and failed runs,
raw-only recovery, exact byte preservation, corrupt ZIPs, path attacks, limits,
locking, publication failures, interruption, and competing destinations. The
M3 offline acceptance command also exercises an official sample backup and
restore. Native Windows execution remains a client acceptance check; these
tests were developed and run with Python 3.11 on Linux.

[hard-links]: https://learn.microsoft.com/en-us/windows/win32/fileio/hard-links-and-junctions
[file-names]: https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file
[zipfile]: https://docs.python.org/3.11/library/zipfile.html
