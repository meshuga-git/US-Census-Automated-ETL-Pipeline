"""Exercise the complete ETL with separate synthetic and authentic examples."""

from __future__ import annotations

import hashlib
import json
from importlib.resources import files
from pathlib import Path
from typing import Any

from census_etl.config import load_config
from census_etl.demo import FixtureClient, demo_config
from census_etl.errors import AcquisitionError, ArchiveError
from census_etl.etl import run_etl
from census_etl.files import write_json
from census_etl.http import HttpResponse, canonical_url
from census_etl.pipeline import verify_archive

_SAMPLE_URL = (
    "https://www2.census.gov/programs-surveys/acs/summary_file/"
    "2024/table-based-SF/data/1YRData/acsdt1y2024-b01003.dat"
)


class BundledClient:
    """Replay verified original Census bytes without accessing a network.

    Attributes:
        source_mode: Identifies a bundled official replay in run provenance.
        calls: Public source URLs requested by this replay.
    """

    source_mode = "bundled_official"

    def __init__(self) -> None:
        """Load provenance for the authentic source files shipped in the package."""
        self.root = files("census_etl").joinpath("resources", "official")
        try:
            provenance = json.loads(self.root.joinpath("PROVENANCE.json").read_bytes())
            self.records = {
                record["source_url"]: record for record in provenance["files"]
            }
        except (OSError, ValueError, KeyError, TypeError):
            raise ArchiveError(
                "Bundled source provenance is absent or unreadable."
            ) from None
        self.calls: list[str] = []

    def get(
        self, url: str, params: dict[str, str] | None = None, authenticate: bool = False
    ) -> HttpResponse:
        """Return a hash-verified original response with its original timestamp.

        Args:
            url: Expected official URL represented by a bundled file.
            params: Optional request parameters; unsupported requests fail.
            authenticate: Interface flag. Authentication is never performed.

        Returns:
            Original bytes and preserved retrieval metadata.

        Raises:
            AcquisitionError: The request is not part of the bundled example.
            ArchiveError: A bundled file is absent or fails its checksum.
        """
        public_url = canonical_url(url, params)
        if authenticate or public_url not in self.records:
            raise AcquisitionError(
                "No bundled official file matches this request. No network request was made."
            )
        record = self.records[public_url]
        try:
            body = self.root.joinpath(record["filename"]).read_bytes()
        except OSError:
            raise ArchiveError("A bundled official source file is missing.") from None
        if (
            len(body) != record["byte_count"]
            or hashlib.sha256(body).hexdigest() != record["sha256"]
        ):
            raise ArchiveError(
                "A bundled official source file failed its checksum check."
            )
        self.calls.append(public_url)
        return HttpResponse(
            body=body,
            headers=record["response_headers"],
            status=200,
            url=public_url,
            attempts=1,
            fetched_at=record["retrieved_at_utc"],
        )


def sample_config(output_dir: Path) -> str:
    """Return a real population example for three named municipalities.

    Args:
        output_dir: Absolute output directory for this official-source example.

    Returns:
        TOML selecting the 2024 ACS 1-year population estimate and margin of
        error for Alameda, Los Angeles, and Houston.
    """
    return f'''# Original Census bytes are replayed locally by the sample command.
schema_version = 1
[project]
name = "bundled-official-population-sample"
output_dir = {json.dumps(str(output_dir.resolve()), ensure_ascii=False)}
[[bulk_files]]
name = "2024 ACS 1-year population"
url = "{_SAMPLE_URL}"
format = "acs_table"
variables = ["B01003_001E"]
[[geographies]]
level = "place"
state = "06"
code = "00562"
[[geographies]]
level = "place"
state = "06"
code = "44000"
[[geographies]]
level = "place"
state = "48"
code = "35000"
'''


def run_sample(output_dir: Path) -> dict[str, Any]:
    """Process authentic bundled Census data through the complete ETL offline.

    Args:
        output_dir: Dedicated output directory for the bundled official sample.

    Returns:
        A successful ETL receipt and archive/analytical integrity results.

    Raises:
        ArchiveError: The source replay or analytical checks do not complete.
    """
    from census_etl.warehouse import Warehouse

    output_dir = output_dir.expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    config_path = output_dir / "sample-config.toml"
    config_path.write_text(sample_config(output_dir), encoding="utf-8")
    result = run_etl(load_config(config_path), BundledClient(), refresh=True)
    if result["status"] != "complete":
        raise ArchiveError(
            "The bundled official sample failed. Inspect the acquisition manifest."
        )
    if result["publication"]["row_count"] != 3:
        raise ArchiveError(
            "The bundled official sample did not produce its three expected observations."
        )
    result.update(
        message="Original Census observations replayed from bundled files; no network or API key used.",
        archive_integrity=verify_archive(output_dir),
        analytical_integrity=Warehouse(output_dir).verify(),
    )
    write_json(output_dir / "sample-result.json", result)
    return result


def run_demo_etl(output_dir: Path) -> dict[str, Any]:
    """Verify synthetic acquisition, publication, reuse, revisions, and failure.

    Args:
        output_dir: Dedicated synthetic destination. Existing demo generations
            remain in history; each invocation verifies a fresh revision cycle.

    Returns:
        Check outcomes and current output paths for 24 synthetic observations.

    Raises:
        ArchiveError: A demo invariant fails or official data occupies the output.
    """
    from census_etl.warehouse import Warehouse

    output_dir = output_dir.expanduser().resolve()
    marker = output_dir / ".synthetic-demo"
    if not marker.exists() and any(
        (output_dir / part).exists() for part in ["raw", "runs", "analytics"]
    ):
        raise ArchiveError("Choose a separate empty directory for synthetic demo data.")
    output_dir.mkdir(parents=True, exist_ok=True)
    marker.write_text(
        "Synthetic fixtures; never present these as official observations.\n",
        encoding="utf-8",
    )
    config_path = output_dir / "demo-config.toml"
    config_path.write_text(demo_config(output_dir), encoding="utf-8")
    settings = load_config(config_path)
    first = run_etl(settings, FixtureClient(), refresh=True, evidence_type="synthetic")
    second_client = FixtureClient()
    second = run_etl(settings, second_client, evidence_type="synthetic")
    revised = run_etl(
        settings, FixtureClient(revision=1), refresh=True, evidence_type="synthetic"
    )
    for result in [first, second, revised]:
        if result["status"] != "complete" or result["publication"]["row_count"] != 24:
            raise ArchiveError(
                "The synthetic ETL did not produce its 24 expected observations."
            )
    if (
        second["publication"]["status"] != "unchanged"
        or first["publication"]["generation_id"]
        != second["publication"]["generation_id"]
        or any("get=" in url for url in second_client.calls)
    ):
        raise ArchiveError(
            "The synthetic ETL did not reuse the complete unchanged snapshot."
        )
    if revised["publication"]["changes"] != {
        "inserted": 0,
        "updated": 24,
        "deleted": 0,
        "unchanged": 0,
    }:
        raise ArchiveError(
            "The synthetic ETL revision did not update all 24 observations."
        )
    failed = run_etl(
        settings, FixtureClient(fail_data=True), refresh=True, evidence_type="synthetic"
    )
    warehouse = Warehouse(output_dir)
    current = warehouse.current()
    if (
        failed["status"] == "complete"
        or current is None
        or current["generation_id"] != revised["publication"]["generation_id"]
    ):
        raise ArchiveError(
            "A failed acquisition unexpectedly changed the analytical snapshot."
        )
    result = {
        "status": "passed",
        "evidence_type": "synthetic",
        "message": "Synthetic fixtures only; no official statistical observations or network requests.",
        "row_count": 24,
        "checks": {
            "initial_publication": True,
            "unchanged_snapshot_reused": True,
            "repeat_data_requests": 0,
            "revised_observations": 24,
            "failed_acquisition_kept_previous_generation": True,
        },
        "runs": {
            "initial": first["source_run_id"],
            "repeat": second["source_run_id"],
            "revision": revised["source_run_id"],
            "failure": failed["source_run_id"],
        },
        "publication": revised["publication"],
        "archive_integrity": verify_archive(output_dir),
        "analytical_integrity": warehouse.verify(),
    }
    write_json(output_dir / "demo-etl-result.json", result)
    return result
