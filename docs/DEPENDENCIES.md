# Dependency inventory

## Runtime

CensusETL M3 targets Python 3.11 and retains the pinned DuckDB and Polars runtimes
used by M2. M3 adds no runtime dependency. Local verification uses CPython 3.11.18. Python 3.12 is not required.
The runtime pins are recorded in [requirements-runtime.txt](../requirements-runtime.txt)
and the direct package requirements are declared in
[pyproject.toml](../pyproject.toml).

| Distribution | Version | Purpose | Declared license | Official project |
| --- | --- | --- | --- | --- |
| `duckdb` | `2.0.1` | Local SQL, transactional history, CSV export, and cross-format validation | MIT | [DuckDB](https://duckdb.org/docs/) |
| `polars` | `2.2.0` | Explicitly typed frames and Parquet generation | MIT | [Polars](https://docs.pola.rs/) |
| `polars-runtime-32` | `2.2.0` | Native runtime required by the pinned Polars distribution | MIT | [Polars repository](https://github.com/pola-rs/polars) |
| `polars-runtime-compat` | `2.2.0` | Compatibility runtime selected by the `rtcompat` extra | MIT | [Polars repository](https://github.com/pola-rs/polars) |

The versions, Python requirements, dependency relationships, and licenses in
this table were checked against the installed distributions' metadata and
their `dist-info/licenses/LICENSE` files. DuckDB 2.0.1 declares Python
`>=3.11.0`; the three Polars distributions declare Python `>=3.11`. Polars 2.2.0
requires `polars-runtime-32==2.2.0` and adds
`polars-runtime-compat==2.2.0` when the `rtcompat` extra is selected. Both native
runtime distributions are therefore pinned and installed. The compatibility
runtime supports CPUs that lack features required by the default native build.

The application does not require Pandas, PyArrow, Requests, a database server,
or an AI service. Polars writes Parquet directly and DuckDB reads it directly.
The optional extras offered by those upstream projects are not all installed.
No dependency wheels or third-party source distributions are included in the
source delivery. If you redistribute installed dependencies or prepare a
wheelhouse, retain their license and notice files, including upstream notices
for bundled components.

Python is distributed under the
[Python Software Foundation license](https://docs.python.org/3/license.html).
Its TLS implementation uses the interpreter's OpenSSL build. Neither Python nor
OpenSSL is bundled in the source ZIP. Use your own supported installation.

The live data services are the official Census catalog/API and the official
Census bulk-download host. Statistical API access uses your own activated
Census API key. Supported public bulk files and the packaged official sample
do not require that key. Dependency installation uses your configured Python
package index or a local wheelhouse. No contractor-controlled service is involved.

## Install runtime dependencies

M3 setup requires `pip` to install the pinned runtime wheels. The setup script
creates a private `.venv`, bootstraps `pip` with your interpreter's `ensurepip`
when necessary, and installs the requirements with `--only-binary=:all:`.
It then imports DuckDB and Polars and runs the application environment check.
A failed installation does not report M3 as ready.

Use package-index access for the standard setup, or provide compatible local
wheels for an offline installation:

```sh
python scripts/setup.py
```

```sh
python scripts/setup.py --wheelhouse /path/to/wheelhouse
```

The wheelhouse must contain the pinned packages for your operating system,
Python version, and processor architecture. `pip` itself is supplied by your
Python installation's bootstrap mechanism; its version is not an application
runtime pin. The [pip project](https://pip.pypa.io/) declares MIT licensing.
See [INSTALLATION.md](INSTALLATION.md) for prerequisites and troubleshooting.

## Development tools

The versions below are pinned in
[requirements-dev.txt](../requirements-dev.txt), which also includes the M3
runtime requirements. All except the Windows-only Colorama dependency were
installed in the Linux development environment. These tools are optional for
running the application. Their wheels and source distributions are not bundled
in the source delivery.

| Package | Version | Purpose | Declared license | Official project |
| --- | --- | --- | --- | --- |
| pytest | 9.2.0 | Automated tests | MIT | [pytest](https://docs.pytest.org/) |
| pytest-cov | 7.1.0 | Coverage integration | MIT | [pytest-cov](https://pytest-cov.readthedocs.io/) |
| coverage | 7.18.0 | Statement coverage measurement | Apache-2.0 | [coverage.py](https://coverage.readthedocs.io/) |
| ruff | 0.17.8 | Static checks, Google docstring convention, formatting | MIT | [Ruff](https://docs.astral.sh/ruff/) |
| build | 1.6.1 | Standard Python package builds | MIT | [build](https://build.pypa.io/) |
| setuptools | 84.2.1 | Package build backend | MIT | [setuptools](https://setuptools.pypa.io/) |
| iniconfig | 2.3.1 | Pytest configuration dependency | MIT | [iniconfig](https://github.com/pytest-dev/iniconfig) |
| packaging | 26.4 | Package/version dependency | Apache-2.0 OR BSD-2-Clause | [packaging](https://packaging.pypa.io/) |
| pluggy | 1.7.0 | Pytest plug-in dependency | MIT | [pluggy](https://pluggy.readthedocs.io/) |
| Pygments | 2.21.0 | Pytest formatting dependency | BSD-2-Clause | [Pygments](https://pygments.org/) |
| pyproject-hooks | 1.3.3 | Build backend interface | MIT | [pyproject-hooks](https://pyproject-hooks.readthedocs.io/) |
| colorama | 0.4.6 | Windows test-output dependency | BSD-3-Clause | [colorama](https://github.com/tartley/colorama) |

Licenses for the packages installed during verification were read from their
installed distribution metadata or accompanying license files. Colorama is a
Windows-only marker and was not installed or executed in the Linux environment;
its [0.4.6 license text](https://github.com/tartley/colorama/blob/0.4.6/LICENSE.txt)
is the BSD three-clause license. Review each dependency's complete distributed
license text when redistributing it.

Install the development tools into your chosen development environment with
`python -m pip install -r requirements-dev.txt`. Installation requires package
access or a prepared local wheelhouse/cache. The runtime installation and the
development environment remain separate from your system Python.

## Optional hosted testing

The example GitHub Actions workflow uses
[actions/checkout v4](https://github.com/actions/checkout) and
[actions/setup-python v5](https://github.com/actions/setup-python). Both projects
declare MIT licensing. The workflow is configured for Python 3.11 on Linux,
Windows, and macOS and runs the offline tests, setup, acceptance (including backup and restore), and
an audit of the representative archive. It has not been executed in a hosted repository during this delivery.
Hosted testing is optional and uses the client's GitHub account settings and
runner allowance. The local application does not depend on that workflow.

## Source data and development assistance

Official data source URLs, product qualifications, and authentic sample
provenance are listed in [Data sources](DATA-SOURCES.md) and
`src/census_etl/resources/official/PROVENANCE.json`. The corresponding source
files are included as package data so the `sample` command also works from a
wheel installation. Original response bytes are preserved;
the application does not claim to own the underlying government data.

OpenAI ChatGPT was used for AI-assisted code, documentation, test development,
and review. The delivered code and tests can be inspected and run independently. No
proprietary AI model, API subscription, or contractor account is needed to use,
maintain, or rerun the delivered software. Confidentiality and source assignment
for a future client engagement remain matters for that engagement's agreement.
