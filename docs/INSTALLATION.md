# Installation

## Requirements

Use a supported 64-bit Python 3.11 installation with the standard library's
`venv` and `ensurepip` modules. Python 3.11 is the project's baseline; there is no
Python 3.12 requirement. The package accepts Python 3.11 or newer, subject to
compatible wheels and target-platform testing. M3 (version 1.0.0) keeps M2's
pinned DuckDB and Polars packages in `requirements-runtime.txt`; Polars includes
its compatibility runtime. No database server, compiler, Docker installation,
cloud account, or AI service is required.

Setup installs binary wheels into a private `.venv` directory. This step requires
package download access unless you provide a compatible local wheelhouse.
Subsequent offline demonstrations, saved-data transformations, database queries,
and verification do not require a network connection. Live acquisition requires
access to the configured Census sources. API statistical queries also require
your own activated Census API key.

The installer registers the local `src` directory through a
`census_etl_local.pth` file. It does not create a global `census-etl` command. Run
the application with the included launchers or `python -m census_etl` using the
virtual environment's Python executable.

## Select an existing Python installation

On Windows, open `SETUP-WINDOWS.bat`. The launcher checks `py -3.11` first, then
`python`, then `py -3`. Each candidate must be Python 3.11 or newer. If automatic
detection fails, open PowerShell in the extracted project directory and run the
installer with your Python's full path:

```powershell
& 'C:\Path\To\Python311\python.exe' scripts/setup.py
```

Replace the example path with the executable on your computer. To inspect
installations known to the Windows Python launcher, run:

```powershell
py --list-paths
```

On Linux or macOS, run `sh setup.sh`. To select an interpreter directly, run:

```sh
/path/to/python3.11 scripts/setup.py
```

Setup uses the selected interpreter to create `.venv`. Subsequent launchers use
that environment consistently. Activation is optional because the commands
refer to the environment's Python executable explicitly. Virtual environments
are specific to their computer and interpreter. Do not copy `.venv` to another
computer; run setup on that computer instead.

Rerunning setup reuses an existing valid environment. To change its Python
version, remove only `.venv`, then run setup with the intended interpreter.
Keep your configuration and output directory. Check the reported Python version
before running the suite.

## Install from local wheels

Prepare a wheelhouse on a connected computer with the same operating system,
processor architecture, and Python version as the target computer. From the
project directory on that computer, run:

```powershell
py -3.11 -m pip download --only-binary=:all: -r requirements-runtime.txt --dest wheels
```

Copy the project and the `wheels` directory to the target computer. Run:

```powershell
py -3.11 scripts/setup.py --wheelhouse wheels
```

You can also pass `--wheelhouse wheels` to `SETUP-WINDOWS.bat` or `sh setup.sh`.
The installer uses `--no-index` for this mode. Python's `ensurepip` support is
still required to bootstrap pip if pip is absent from the private environment.
The wheelhouse must contain every required wheel. Wheels built for another
operating system or architecture cannot be used interchangeably.

Setup checks runtime imports and the application environment before reporting
success. If installation fails, M3 is not ready. Correct the package access,
Python installation, or wheelhouse problem and rerun setup. Do not bypass the
failure by treating an existing `.venv` directory as a completed installation.

## Verify installation

On Windows, run `CHECK-KIT.bat`. On Linux or macOS, run `sh check-kit.sh`.
The check calls `python -m census_etl accept --output output/acceptance` using the
private environment. Each attempt has its own directory and retains earlier
results. The offline checks cover:

1. Python and the pinned runtime imports.
2. A synthetic end-to-end ETL workflow, repeated processing, a revision, and
   preservation of the current generation after an acquisition failure.
3. Reconstruction of the synthetic current observations from archived inputs.
4. Processing the original bundled Census sample and checking known values.
5. Reconstruction of the official sample from its original archived inputs and
   verification of its analytical outputs.
6. Verified backup, inspection, restoration into a new folder, and an audit of
   the restored official sample.

The launcher stops if a command fails and returns a nonzero exit code. Windows
launchers pause so you can read the result. These checks run offline after
setup. Read `output/acceptance/acceptance-report.md` and its JSON companion for
the actual outcomes and source counts. An unrelated existing directory cannot
be reused as an acceptance workspace.

These checks are separate from the automated development suite and live source
acceptance. Run `ACCEPT-LIVE-WINDOWS.bat` or `sh accept-live.sh` explicitly for
the latter. The live launcher asks for your configuration and an API key; it
does not save the key. Live acceptance isolates its data from the configuration's
production output. Nothing in setup or `CHECK-KIT` installs a schedule, pushes
Git commits, or records client sign-off. See [Acceptance](ACCEPTANCE.md) and
[Handover](HANDOVER.md).

## Upgrade an M2 installation

Extract M3 into a new directory, run its setup, and run its offline check. Keep
the M2 release and its output unchanged while testing. Copy the intended local
configuration into M3, then validate it. M3 retains configuration and observation
schema version 1 and uses the same pinned runtime dependencies.

Use M3's `backup` command against the existing M2 output, then restore that
verified archive into a new directory and audit it before switching the
configuration's output path. A restore target must not already exist. See the
exact commands and rollback steps in [Maintenance](MAINTENANCE.md). Recreate
`.venv` with M3 setup instead of copying M2's environment.

## Install the development tools

The runtime installer does not install test or development tools. To install the
pinned development requirements and run the suite on Windows, use:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
```

On Linux or macOS, use:

```sh
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
```

The default suite uses local fixtures and temporary directories. It does not
need your API key. To collect a coverage report, run the environment's Python
with `-m pytest --cov=census_etl --cov-report=term-missing`.

Installing development tools needs package access unless you prepare matching
local wheels. If `ensurepip` is unavailable, install the distributor's required
`venv` and `ensurepip` support, then rerun setup. If the distributor deliberately
omits `ensurepip`, use its supported method to provide pip inside the project's
`.venv`. Installing pip only in the system Python does not populate that private
environment.

For a conventional editable package installation in another Python 3.11
environment, run:

```sh
python -m pip install -e .
```

This command can download runtime and build dependencies. Use the pinned
requirements when reproducing the delivered environment.

## Troubleshoot common issues

| Message or symptom | Action |
| --- | --- |
| Python 3.11 or newer was not found | Run the installer with your Python executable's full path. |
| The source package or runtime requirements are missing | Extract the entire ZIP. Keep `src`, `scripts`, requirements, and the launchers together. |
| The existing `.venv` is incomplete | Delete only `.venv`, then rerun setup. Keep your configuration and output directory. |
| No compatible wheel was found | Check the Python version, operating system, architecture, and package source. A wheelhouse must match the target computer. |
| `ensurepip` is unavailable | Install the distributor's `venv`/`ensurepip` support, or provide pip inside the private `.venv` using its supported procedure. Then rerun setup. |
| DuckDB or Polars cannot be imported | Rerun setup and inspect its first failure. Use the private environment's Python, not a different interpreter. |
| The application cannot be imported after moving it | Rerun setup. The local environment records the absolute source path. |
| The API key is missing or rejected | Activate your own key and enter it through the menu or `--prompt-key`, or set `CENSUS_API_KEY` in the launcher's terminal. |
| A key set in PowerShell is not visible to a double-clicked launcher | Start the launcher from that PowerShell session, or use the hidden key prompt. |
| TLS certificate validation fails | Check your operating system's certificate trust and network proxy settings. Keep certificate verification enabled. |
| A request fails after retries | Review the run result, check Census availability and your network, then rerun the command. |
| An archive or analytical checksum fails | Preserve the affected files for diagnosis. Restore a complete backup or acquire data into a new output directory. |
| Analytical output still shows an older generation | Review the latest run's failure. An incomplete acquisition or failed publication cannot replace the current generation. |
| A spreadsheet removes leading zeroes from geographic codes | Import FIPS and GEOID columns as text, or use the typed Parquet file. |
| The console window closes immediately | Run the launcher from an existing terminal to inspect the error. Use the supplied `.bat` launcher rather than opening a Python file. |

## Understand platform verification

The Python source is intended for Windows, Linux, and macOS. A launcher's
presence does not imply that it was executed on every platform. Consult the
release test report for the exact Python version, operating system, tests, and
live requests verified for this deliverable.
