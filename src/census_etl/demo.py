"""Exercise the real pipeline with clearly labeled synthetic Census fixtures.

No observations in this module are official Census measurements. Official-host
URLs identify the interface being simulated, not the origin of fixture values.
The fixture transport never performs a network operation.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from census_etl.catalog import CATALOG_URL
from census_etl.config import load_config
from census_etl.errors import AcquisitionError, ArchiveError
from census_etl.files import utc_now, write_json
from census_etl.http import HttpResponse, canonical_url
from census_etl.pipeline import Pipeline, verify_archive

DEMO_VARIABLES = [
    "B01003_001E",
    "B11001_001E",
    "B19013_001E",
    "B01002_001E",
    "B15003_022E",
    "B25001_001E",
]


class FixtureClient:
    """Provide deterministic fake API responses for offline verification.

    Attributes:
        calls: Public URLs requested during this fixture run.
        revision: Synthetic value offset for revision tests.
        fail_data: Whether to simulate a data request failure.
    """

    def __init__(self, revision: int = 0, fail_data: bool = False) -> None:
        """Initialize an isolated synthetic transport.

        Args:
            revision: Value offset that simulates a changed source response.
            fail_data: Whether to fail every statistical request.
        """
        self.calls: list[str] = []
        self.revision = revision
        self.fail_data = fail_data

    def get(
        self, url: str, params: dict[str, str] | None = None, authenticate: bool = False
    ) -> HttpResponse:
        """Return synthetic interface-compatible bytes without networking.

        Args:
            url: Simulated official API URL.
            params: Census request parameters.
            authenticate: Interface compatibility flag; no credential is used.

        Returns:
            A response labeled by the calling pipeline as synthetic.

        Raises:
            AcquisitionError: A failure was requested or the fixture is absent.
        """
        public_url = canonical_url(url, params)
        self.calls.append(public_url)
        path = urlsplit(url).path
        if url == CATALOG_URL:
            payload: Any = {
                "dataset": [
                    {
                        "c_vintage": year,
                        "c_dataset": ["acs", "acs5"],
                        "title": f"Synthetic ACS fixture {year}",
                    }
                    for year in [2022, 2023]
                ]
            }
        elif path.endswith("/geography.json"):
            payload = {
                "fips": [
                    {"name": "place", "requires": ["state"]},
                    {"name": "state", "requires": []},
                    {"name": "county", "requires": ["state"]},
                ]
            }
        elif "/groups/" in path:
            group = path.rsplit("/", 1)[-1].removesuffix(".json")
            variables = {"NAME": {"label": "Synthetic geography name", "group": "N/A"}}
            for estimate in DEMO_VARIABLES:
                if estimate.split("_")[0] == group:
                    stem = estimate[:-1]
                    for suffix in ["E", "M", "EA", "MA"]:
                        variables[stem + suffix] = {
                            "label": "Synthetic fixture only",
                            "group": group,
                            "predicateType": "string"
                            if suffix.endswith("A")
                            else "int",
                        }
            payload = {"variables": variables}
        elif params and "get" in params:
            if self.fail_data:
                raise AcquisitionError("Simulated network failure for an offline test.")
            year = int(re.search(r"/data/(\d{4})/", path).group(1))
            geography, code = params["for"].split(":")
            state = params.get("in", "state:48").split(":")[1]
            if geography == "state":
                state = code
            headers = params["get"].split(",")
            values = []
            for name in headers:
                if name == "NAME":
                    values.append(f"Synthetic fixture {state}-{code}")
                elif name.endswith("A"):
                    values.append(None)
                elif name.endswith("M"):
                    values.append("7")
                else:
                    values.append(str(1000 + year + self.revision))
            headers += ["state"] + ([geography] if geography != "state" else [])
            values += [state] + ([code] if geography != "state" else [])
            payload = [headers, values]
        else:
            raise AcquisitionError("No synthetic fixture exists for this request.")
        return HttpResponse(
            body=(json.dumps(payload, sort_keys=True) + "\n").encode(),
            headers={"content-type": "application/json"},
            status=200,
            url=public_url,
            attempts=1,
            fetched_at=utc_now(),
        )


def demo_config(output_dir: Path) -> str:
    """Return configuration for the synthetic two-place, two-release example.

    Args:
        output_dir: Absolute destination used by the demonstration.

    Returns:
        TOML text that labels the project as synthetic.
    """
    return f"""# Synthetic fixtures only. This configuration contains no official observations.
schema_version = 1
[project]
name = "synthetic-offline-demo"
output_dir = {json.dumps(str(output_dir.resolve()), ensure_ascii=False)}
[[datasets]]
dataset = "acs/acs5"
years = [2022, 2023]
variables = {json.dumps(DEMO_VARIABLES)}
[[geographies]]
level = "place"
state = "48"
code = "35000"
name = "Synthetic Houston interface fixture"
[[geographies]]
level = "place"
state = "06"
code = "44000"
name = "Synthetic Los Angeles interface fixture"
"""


def run_demo(output_dir: Path) -> dict[str, Any]:
    """Run synthetic acquisition twice and prove verified cache reuse.

    Args:
        output_dir: Dedicated synthetic destination, separate from live output.

    Returns:
        Demo result containing two manifests, integrity counts, and cache proof.

    Raises:
        ArchiveError: The destination contains live data or a demo check fails.
    """
    output_dir = output_dir.resolve()
    marker = output_dir / ".synthetic-demo"
    if not marker.exists() and any(
        (output_dir / part).exists() for part in ["raw", "runs"]
    ):
        raise ArchiveError("Choose a separate empty directory for synthetic demo data.")
    output_dir.mkdir(parents=True, exist_ok=True)
    marker.write_text(
        "Synthetic fixtures; never treat these values as official data.\n",
        encoding="utf-8",
    )
    config_path = output_dir / "demo-config.toml"
    config_path.write_text(demo_config(output_dir), encoding="utf-8")
    settings = load_config(config_path)
    first = Pipeline(settings, FixtureClient(), evidence_type="synthetic").run()
    second_client = FixtureClient()
    second = Pipeline(settings, second_client, evidence_type="synthetic").run()
    if first["status"] != "complete" or second["status"] != "complete":
        raise ArchiveError(
            "The offline pipeline did not complete. Inspect its run manifests."
        )
    second_data_calls = sum("get=" in url for url in second_client.calls)
    if second_data_calls:
        raise ArchiveError(
            "The repeated demo unexpectedly acquired data instead of reusing its cache."
        )
    result = {
        "evidence_type": "synthetic",
        "status": "passed",
        "message": "Synthetic interface fixtures only; no official statistical observations.",
        "first_run_id": first["run_id"],
        "second_run_id": second["run_id"],
        "data_requests_per_run": first["planned_data_requests"],
        "second_run_data_network_calls": second_data_calls,
        "integrity": verify_archive(output_dir),
    }
    write_json(output_dir / "demo-result.json", result)
    return result
