# Handover

This guide transfers CensusETL M3 (version 1.0.0) to the client's own computer
and Git repository. The application is standalone: source code, dependency
pins, configuration, raw evidence, exports, and operational controls are local.
It does not require a contractor account, contractor server, or AI service at
runtime.

The delivery is a source release with reproducible technical evidence. Client
acceptance still requires the agreed municipalities, products, reporting periods,
operating system, and live source access to be exercised on the target computer.
Technical reports do not constitute a client's contractual signature.

## Locate the deliverables

| Requested deliverable | Location or procedure |
| --- | --- |
| Complete Python source | `src/census_etl/`, `scripts/`, and `deployment/`. |
| Automated acquisition and processing | `run` for interactive use and `job` for unattended acquisition, publication, and audit. |
| Schema and data dictionary | `sql/schema.sql`, `docs/DATA-DICTIONARY.md`, and generated `schema.json`. |
| Configurable geography and historical periods | `config.toml`, example configurations, `init`, and `docs/CONFIGURATION.md`. |
| Representative processed data | `examples/processed/` and the bundled authentic `sample` command; synthetic data is labeled separately. |
| Automated tests | `tests/`, `requirements-dev.txt`, and the release test report. |
| Installation and configuration instructions | `docs/QUICK-START.md`, `docs/INSTALLATION.md`, and `docs/CONFIGURATION.md`. |
| Source and dependency inventory | `docs/DATA-SOURCES.md`, `docs/DEPENDENCIES.md`, provenance manifests, and requirements files. |
| Known limitations | `docs/LIMITATIONS.md` and the acceptance report's unperformed gates. |
| Maintenance instructions | `docs/MAINTENANCE.md`, `docs/SCHEDULING.md`, and this guide. |

Use the release inventory to confirm exact filenames. Review licenses and
third-party notices before redistributing the code or binary packages. The
client supplies any required API key and controls local credentials, data paths,
backups, and schedules. No undisclosed paid service is part of the runtime.

## Record the deployment selection

Keep a review record outside the example configuration. Record the following
values without putting an API key in the record:

| Item | Record |
| --- | --- |
| Release | M3, application version 1.0.0, source archive hash or Git commit. |
| Target computer | Operating system, architecture, Python version, and private environment path. |
| Selection | Dataset products, release years or discovery policy, variables, municipalities, and other geographic levels. |
| Configuration | Reviewed configuration filename and its version or checksum. |
| Data | Output directory, expected reporting periods, and representative values to inspect. |
| Access | Owner and name of the key environment variable; omit its value. |
| Scheduling | Account, task name, chosen local time and time zone, refresh policy, and log destination. |
| Recovery | Backup location, retention policy, restore test date, and responsible owner. |
| Acceptance | Offline and live report locations, reviewer, outstanding gates, and the client's separate decision. |

Do not interpret a passed fixture check as coverage of every possible Census
dataset. In particular, changes in table definitions, geographic boundaries,
periods, and availability require review for the selected historical range.

## Accept the installation on the target computer

1. Extract the complete source release into a new writable directory. Verify
   the supplied archive hash or file inventory using the release instructions.
2. Run `SETUP-WINDOWS.bat` or `sh setup.sh` with Python 3.11. Check that the private
   environment uses the intended interpreter and pinned runtime versions.
3. Run `CHECK-KIT.bat` or `sh check-kit.sh`. Save
   `output/acceptance/acceptance-report.json` and its Markdown companion. Inspect
   every check and the report's platform; do not substitute a Linux result for
   execution on the client's Windows computer.
4. Create and validate `config.local.toml`. Review the acquisition plan and
   record the agreed selection. Avoid putting unrelated projects in one output
   directory because each complete selection becomes its current snapshot.
5. Run `ACCEPT-LIVE-WINDOWS.bat` or `sh accept-live.sh` explicitly. Use your own
   activated key for API datasets. Review the separate live acceptance report.
   A bulk-only run cannot close the authenticated API gate.
6. Run a production acquisition and `audit --output OUTPUT_DIRECTORY`. Query
   representative municipalities, periods, estimates, and margins of error.
   Compare them with the archived source bytes and agreed acceptance examples.
7. Create and inspect a backup. Restore it to a new folder, then audit and query
   the restored data. Save the receipts and retain the original output.
8. If recurring operation is required, run a manual `job --refresh` under the
   intended account. Review the schedule preview, install the task yourself,
   and verify one task started by that scheduler. See [Scheduling](SCHEDULING.md).
9. Deliver and verify the source in the client's Git repository. Record the
   commit and any separate client approval after all agreed checks are reviewed.

The automated report explicitly separates authenticated API data, Windows
execution, client sign-off, and client Git delivery. Some checks can be
`not_run` or `not_requested` while the requested offline scope passes. A required
failed or unperformed client gate remains open until the corresponding work is
completed.

## Deliver into client-controlled Git

No client remote URL or repository access was supplied for this delivery. The
release must not claim that a push occurred. The following procedure is for the
client or an explicitly authorized maintainer to run after reviewing the files.

For a new empty client repository, start in the extracted source directory:

```sh
git init
git add .
git status --short
git diff --cached --stat
```

Inspect the staged files before committing. The release's `.gitignore` excludes
the private environment, generated output, local key files, and
`config.local.toml`; it cannot detect arbitrary secrets in renamed files. Keep
credentials out of all source and generated evidence. Do not add backups of
private client output unless the client has decided to version those data.

After review, commit and connect the actual client-owned remote:

```sh
git commit -m "Deliver CensusETL M3 1.0.0"
git branch -M main
git remote add origin CLIENT_REPOSITORY_URL
git push -u origin main
```

Replace `CLIENT_REPOSITORY_URL` with the real remote. Use the repository's required
branch and review workflow instead if it already exists. Do not overwrite its
history or use a force push to make the example commands fit. For an existing
repository, copy the release into a reviewed branch and follow the client's
normal pull-request process.

Verify the remote commit through the client's Git host. Then clone the repository
into a separate directory on the target machine, run setup and offline acceptance,
and confirm that the checkout contains the required resources and launchers. This
tests that handover works from the client repository instead of relying on files
that were only present in the development workspace. Record that commit in the
deployment selection and the client's acceptance record.

## Disclose development tools and remaining gates

ChatGPT assisted with implementation, documentation, and automated verification
for this release. No AI account or AI API is required to install or run the
delivered application. Runtime and development dependencies are enumerated in
the source inventory and pinned requirements. AI assistance is not evidence that
an independent human contractor performed the work personally; any proposal or
contract must describe the actual delivery arrangement accurately.

The release test report records checks actually executed in the development
environment. The presence of Windows launchers, a PowerShell template, a live
acceptance command, or Git instructions does not prove that those external
actions were performed. Complete target-platform execution, authenticated API
acceptance, schedule installation, client-repository delivery, and client sign-off
only when the corresponding evidence is available.

For M2 data migration and rollback, follow [Maintenance](MAINTENANCE.md). For
future code changes, keep Google-style Python docstrings and task-oriented prose,
run the applicable automated checks, and update the limitations and dependency
inventory when behavior or third-party requirements change.
