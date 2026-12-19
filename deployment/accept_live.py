"""Start an explicitly requested live acceptance run from a local launcher.

This helper prompts for the configuration path and lets the main CLI collect
the API key through its hidden prompt. It never stores credentials or registers
an unattended job. Invoke it with the project's private Python environment.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    """Collect local paths and launch the scoped live acceptance command.

    Args:
        argv: Optional arguments for a configuration and acceptance directory.

    Returns:
        The acceptance command's exit code, or 130 when a prompt is interrupted.
    """
    from census_etl.cli import main as census_main

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, help="Configuration to verify live.")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("output/acceptance-live"),
        help="Dedicated acceptance directory, separate from operational output.",
    )
    args = parser.parse_args(argv)
    project_root = Path(__file__).resolve().parents[1]
    print("CensusETL M3 - live acceptance")
    print("This command contacts the configured official Census sources.")
    print("Results are written to a separate acceptance directory.")
    print("Use an activated API key for API datasets; public bulk files need no key.")
    try:
        config = args.config
        if config is None:
            default = (
                "config.local.toml"
                if (project_root / "config.local.toml").exists()
                else "config.toml"
            )
            answer = input(f"Configuration path [{default}]: ").strip()
            config = Path(answer or default)
        if not config.is_absolute():
            config = project_root / config
        output = (
            args.output if args.output.is_absolute() else project_root / args.output
        )
        return census_main(
            [
                "accept",
                "--config",
                str(config.resolve()),
                "--output",
                str(output.resolve()),
                "--live",
                "--prompt-key",
            ]
        )
    except (KeyboardInterrupt, EOFError):
        print("Live acceptance was stopped before completion.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
