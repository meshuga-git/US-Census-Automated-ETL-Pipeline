"""Creates a project-local environment and installs CensusETL M3 dependencies.

This installer adds the source tree to the virtual environment with a ``.pth``
file and installs the pinned runtime wheels into that environment. Network
access is required unless a compatible wheelhouse is provided. The installer
does not require administrator access or change the system Python. Run it again
after moving the project directory.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import venv
from pathlib import Path

MINIMUM_VERSION = (3, 11)


def run_command(arguments: list[str], *, capture: bool = False) -> str:
    """Runs a command and returns captured standard output when requested.

    Args:
        arguments: Executable and arguments, passed without a command shell.
        capture: Whether to capture standard output instead of displaying it.

    Returns:
        Captured standard output, or an empty string when capture is false.

    Raises:
        subprocess.CalledProcessError: The command exits with a nonzero status.
        OSError: The executable cannot be started.
    """
    result = subprocess.run(
        arguments,
        check=True,
        text=True,
        stdout=subprocess.PIPE if capture else None,
    )
    return result.stdout.strip() if capture else ""


def configure_environment(project_root: Path) -> Path:
    """Creates the virtual environment and registers the project's source tree.

    Args:
        project_root: Extracted project directory containing ``src/census_etl``.

    Returns:
        Path to the virtual environment's Python executable.

    Raises:
        RuntimeError: Python is too old or the package layout is incomplete.
        OSError: An environment or configuration file cannot be written.
        subprocess.CalledProcessError: The environment cannot run Python.
    """
    if sys.version_info < MINIMUM_VERSION:
        raise RuntimeError("Python 3.11 or newer is required.")

    source_root = project_root / "src"
    if not (source_root / "census_etl" / "__init__.py").is_file():
        raise RuntimeError(
            "The source package is missing. Extract the entire ZIP before setup."
        )

    environment = project_root / ".venv"
    executable = environment / (
        "Scripts/python.exe" if os.name == "nt" else "bin/python"
    )
    if environment.exists() and not executable.is_file():
        raise RuntimeError(
            "The existing .venv is incomplete or belongs to another operating "
            "system. Delete only the .venv directory, then run setup again."
        )
    if not executable.is_file():
        print("Creating .venv without downloading packages...", flush=True)
        # POSIX symlinks preserve the standard-library location of relocatable
        # interpreters installed through tools such as uv.
        venv.EnvBuilder(with_pip=False, symlinks=os.name != "nt").create(environment)

    run_command(
        [
            str(executable),
            "-c",
            "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)",
        ]
    )
    site_directory = Path(
        run_command(
            [
                str(executable),
                "-c",
                "import sysconfig; print(sysconfig.get_path('purelib'))",
            ],
            capture=True,
        )
    )
    site_directory.mkdir(parents=True, exist_ok=True)
    # Python 3.11 reads .pth files with the locale encoding on Windows. An
    # ASCII Python string literal preserves non-ASCII installation paths there.
    source_literal = ascii(str(source_root.resolve()))
    (site_directory / "census_etl_local.pth").write_text(
        f"import sys; sys.path.insert(0, {source_literal})\n", encoding="ascii"
    )
    return executable


def install_runtime(
    executable: Path, project_root: Path, wheelhouse: Path | None = None
) -> None:
    """Installs the pinned runtime packages into the private environment.

    Args:
        executable: Python executable inside the project's virtual environment.
        project_root: Directory containing ``requirements-runtime.txt``.
        wheelhouse: Optional directory of compatible local dependency wheels.

    Raises:
        RuntimeError: Requirements or a specified wheelhouse are missing.
        OSError: A command cannot be started.
        subprocess.CalledProcessError: Bootstrapping, installation, or imports fail.
    """
    requirements = project_root / "requirements-runtime.txt"
    if not requirements.is_file():
        raise RuntimeError(
            "requirements-runtime.txt is missing. Extract the complete M3 package."
        )
    if wheelhouse is not None and not wheelhouse.is_dir():
        raise RuntimeError("The selected wheelhouse directory does not exist.")

    has_pip = run_command(
        [
            str(executable),
            "-c",
            "import importlib.util; print(int(importlib.util.find_spec('pip') is not None))",
        ],
        capture=True,
    )
    if has_pip != "1":
        print("Preparing pip in the private environment...", flush=True)
        run_command([str(executable), "-m", "ensurepip", "--upgrade"])

    command = [
        str(executable),
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--only-binary=:all:",
        "--requirement",
        str(requirements),
    ]
    if wheelhouse is not None:
        command.extend(["--no-index", "--find-links", str(wheelhouse.resolve())])
        print(
            "Installing pinned runtime wheels from the local wheelhouse...", flush=True
        )
    else:
        print(
            "Installing pinned runtime wheels; package access may be required...",
            flush=True,
        )
    run_command(command)
    run_command(
        [
            str(executable),
            "-c",
            "import duckdb, polars; print('DuckDB', duckdb.__version__, '| Polars', polars.__version__)",
        ]
    )


def main(argv: list[str] | None = None) -> int:
    """Installs the local package, checks its dependencies, and reports the result.

    Args:
        argv: Optional command arguments. Defaults to the process arguments.

    Returns:
        Zero on success, or one if installation or the environment check fails.
    """
    parser = argparse.ArgumentParser(description="Install CensusETL M3 locally.")
    parser.add_argument(
        "--wheelhouse",
        type=Path,
        help="Install offline from compatible local runtime wheels.",
    )
    arguments = parser.parse_args(argv)
    project_root = Path(__file__).resolve().parents[1]
    try:
        if arguments.wheelhouse is not None and not arguments.wheelhouse.is_dir():
            raise RuntimeError("The selected wheelhouse directory does not exist.")
        executable = configure_environment(project_root)
        install_runtime(executable, project_root, arguments.wheelhouse)
        print(f"Checking the environment with {executable}", flush=True)
        run_command([str(executable), "-m", "census_etl", "doctor"])
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"Setup failed: {error}", file=sys.stderr)
        print(
            "M3 is not ready. Check package access and Python's ensurepip support, "
            "or use --wheelhouse with compatible wheels. Then run setup again.",
            file=sys.stderr,
        )
        return 1

    print("\nSetup completed. Your system Python was not changed.")
    print("Next: run CHECK-KIT.bat on Windows or sh check-kit.sh on Linux/macOS.")
    print("Then run START-WINDOWS.bat or sh start.sh for the interactive menu.")
    print("See docs/QUICK-START.md for configuration and live data access.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
