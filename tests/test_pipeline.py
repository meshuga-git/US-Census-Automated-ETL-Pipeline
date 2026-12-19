"""Exercise source planning, checkpointing, and raw acquisition end to end."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from census_etl import demo as demo_module
from census_etl.archive import Archive
from census_etl.catalog import CATALOG_URL
from census_etl.config import BulkFile, Dataset, Geography, Settings, load_config
from census_etl.demo import FixtureClient, demo_config
from census_etl.errors import AcquisitionError, ArchiveError, ValidationError
from census_etl.files import output_lock
from census_etl.http import HttpResponse
from census_etl.pipeline import (
    Pipeline,
    parse_geographies,
    validate_bulk,
    validate_data,
    validate_geography,
    verify_archive,
)


def settings_for(directory: Path) -> Settings:
    """Load a complete synthetic configuration into an isolated directory.

    Args:
        directory: Temporary test directory.

    Returns:
        Settings that use a separate output subdirectory.
    """
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "fixture-config.toml"
    path.write_text(demo_config(directory / "output"), encoding="utf-8")
    return load_config(path)


class MutatingClient(FixtureClient):
    """Apply controlled source changes after generating valid fixture bytes."""

    def __init__(
        self,
        mutation: Callable[[str, dict[str, str] | None, HttpResponse], HttpResponse],
    ) -> None:
        """Initialize a response mutation for one failure scenario.

        Args:
            mutation: Function that may replace a response or raise an error.
        """
        super().__init__()
        self.mutation = mutation

    def get(
        self,
        url: str,
        params: dict[str, str] | None = None,
        authenticate: bool = False,
    ) -> HttpResponse:
        """Return a fixture response after applying the test mutation.

        Args:
            url: Requested interface URL.
            params: API query parameters.
            authenticate: Compatibility flag with no authentication side effect.

        Returns:
            A possibly modified response.
        """
        response = super().get(url, params, authenticate)
        return self.mutation(url, params, response)


def change_payload(response: HttpResponse, payload: Any) -> HttpResponse:
    """Replace a fixture body while retaining safe response metadata.

    Args:
        response: Existing response fixture.
        payload: JSON-compatible replacement payload.

    Returns:
        A new response with replacement JSON bytes.
    """
    return replace(response, body=(json.dumps(payload) + "\n").encode())


def test_same_configuration_reuses_verified_data_cache(tmp_path: Path) -> None:
    """Refresh catalog discovery while reusing unchanged selected observations."""
    settings = settings_for(tmp_path)
    first_client = FixtureClient()
    first = Pipeline(settings, first_client, evidence_type="synthetic").run()
    second_client = FixtureClient()
    second = Pipeline(settings, second_client, evidence_type="synthetic").run()

    assert first["status"] == second["status"] == "complete"
    assert len(first["results"]) == len(second["results"]) == 4
    assert second_client.calls == [CATALOG_URL]
    assert [result["sha256"] for result in first["results"]] == [
        result["sha256"] for result in second["results"]
    ]
    data_records = [
        item for item in second["artifacts"] if item["record"]["kind"] == "data"
    ]
    assert len(data_records) == 4
    assert all(item["cached"] for item in data_records)
    assert verify_archive(settings.output_dir)["status"] == "verified"


def test_refresh_records_new_content_and_preserves_prior_bytes(tmp_path: Path) -> None:
    """Use explicit refresh to detect revisions without replacing old objects."""
    settings = settings_for(tmp_path)
    first = Pipeline(settings, FixtureClient(), evidence_type="synthetic").run()
    second = Pipeline(
        settings, FixtureClient(revision=1), refresh=True, evidence_type="synthetic"
    ).run()
    old = next(
        item["record"]
        for item in first["artifacts"]
        if item["record"]["kind"] == "data"
    )
    new = next(
        item["record"]
        for item in second["artifacts"]
        if item["record"]["kind"] == "data"
    )

    assert second["status"] == "complete"
    assert old["sha256"] != new["sha256"]
    assert new["revision"] == old["revision"] + 1
    assert new["previous_sha256"] == old["sha256"]
    archive = Archive(settings.output_dir)
    assert archive.read(old) != archive.read(new)
    assert verify_archive(settings.output_dir)["status"] == "verified"


def test_plan_only_archives_metadata_without_acquiring_statistics(
    tmp_path: Path,
) -> None:
    """Produce an actionable request plan without downloading selected values."""
    settings = settings_for(tmp_path)
    client = FixtureClient()
    result = Pipeline(settings, client, evidence_type="synthetic").run(plan_only=True)

    assert result["status"] == "planned"
    assert result["planned_data_requests"] == 4
    assert result["results"] == []
    assert not any("get=" in url for url in client.calls)
    assert {item["record"]["kind"] for item in result["artifacts"]} == {
        "catalog",
        "geography_metadata",
        "variable_metadata",
    }


def test_plan_preserves_moe_annotations_and_reporting_periods(tmp_path: Path) -> None:
    """Carry published companions and ACS period labels into each request."""
    result = Pipeline(
        settings_for(tmp_path), FixtureClient(), evidence_type="synthetic"
    ).run(plan_only=True)

    first = result["plan"][0]
    assert set(["B01003_001E", "B01003_001M", "B01003_001EA", "B01003_001MA"]).issubset(
        first["variables"]
    )
    assert first["context"]["release_year"] == 2022
    assert first["context"]["period_start_year"] == 2018
    assert first["context"]["period_end_year"] == 2022


def test_full_table_is_split_into_queries_with_at_most_fifty_variables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Acquire all table variables once while respecting the API query limit."""
    variables = [f"B01001_{number:03}E" for number in range(1, 27)]
    monkeypatch.setattr(demo_module, "DEMO_VARIABLES", variables)
    settings = settings_for(tmp_path)
    settings = replace(
        settings,
        datasets=(Dataset("acs/acs5", (2023,), (), ("B01001",)),),
        geographies=(settings.geographies[0],),
    )
    result = Pipeline(settings, FixtureClient(), evidence_type="synthetic").run()

    assert result["status"] == "complete"
    assert len(result["plan"]) == 3
    batches = [request["variables"] for request in result["plan"]]
    assert all(batch[0] == "NAME" and len(batch) <= 50 for batch in batches)
    selected = [
        variable for batch in batches for variable in batch if variable != "NAME"
    ]
    expected = {
        variable[:-1] + suffix
        for variable in variables
        for suffix in ["E", "M", "EA", "MA"]
    }
    assert set(selected) == expected
    assert len(selected) == len(set(selected))


def test_mismatched_geographies_between_variable_batches_fail_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Refuse to present different wildcard row sets as one complete selection."""
    variables = [f"B01001_{number:03}E" for number in range(1, 16)]
    monkeypatch.setattr(demo_module, "DEMO_VARIABLES", variables)
    settings = replace(
        settings_for(tmp_path),
        datasets=(Dataset("acs/acs5", (2023,), tuple(variables)),),
        geographies=(Geography("place", "48", "*"),),
    )
    data_calls = 0

    def change_geography(url, params, response):
        """Return different valid place codes in successive variable batches."""
        nonlocal data_calls
        if params and "get" in params:
            payload = json.loads(response.body)
            index = payload[0].index("place")
            payload[1][index] = "35000" if data_calls == 0 else "00100"
            data_calls += 1
            return change_payload(response, payload)
        return response

    result = Pipeline(
        settings, MutatingClient(change_geography), evidence_type="synthetic"
    ).run()

    assert result["status"] == "partial"
    assert len(result["results"]) == 1
    assert any(
        "differ between variable batches" in error["message"]
        for error in result["errors"]
    )


def test_unavailable_release_fails_before_any_statistical_query(tmp_path: Path) -> None:
    """Do not substitute a nearby vintage when an explicit release is missing."""
    settings = settings_for(tmp_path)
    settings = replace(
        settings, datasets=(replace(settings.datasets[0], years=(2024,)),)
    )
    client = FixtureClient()
    result = Pipeline(settings, client, evidence_type="synthetic").run()

    assert result["status"] == "failed"
    assert client.calls == [CATALOG_URL]
    assert "2024" in result["errors"][0]["message"]


def test_missing_selected_variable_fails_before_statistical_query(
    tmp_path: Path,
) -> None:
    """Require explicit source variables to exist in each release's metadata."""
    settings = settings_for(tmp_path)

    def remove_estimate(url, params, response):
        """Remove one requested estimate from otherwise valid metadata."""
        if url.endswith("/groups/B01003.json"):
            payload = json.loads(response.body)
            del payload["variables"]["B01003_001E"]
            return change_payload(response, payload)
        return response

    client = MutatingClient(remove_estimate)
    result = Pipeline(settings, client, evidence_type="synthetic").run()

    assert result["status"] == "failed"
    assert not any("get=" in url for url in client.calls)
    assert "B01003_001E" in result["errors"][0]["message"]


def test_metadata_network_failure_is_checkpointed_as_failed(tmp_path: Path) -> None:
    """Retain acquired provenance and release the lock after metadata failure."""
    settings = settings_for(tmp_path)

    def fail_metadata(url, params, response):
        """Simulate failure after the catalog was saved."""
        if url.endswith("/geography.json"):
            raise AcquisitionError("Simulated metadata failure.")
        return response

    result = Pipeline(
        settings, MutatingClient(fail_metadata), evidence_type="synthetic"
    ).run()
    saved = json.loads(
        (settings.output_dir / "runs" / f"{result['run_id']}.json").read_text()
    )

    assert result["status"] == saved["status"] == "failed"
    assert len(result["artifacts"]) == 1
    assert not (settings.output_dir / ".census-etl.lock").exists()


def test_request_budget_is_checked_before_statistics_are_downloaded(
    tmp_path: Path,
) -> None:
    """Fail a plan that exceeds the user's configured data request bound."""
    settings = replace(settings_for(tmp_path), max_data_requests=1)
    client = FixtureClient()
    result = Pipeline(settings, client, evidence_type="synthetic").run()

    assert result["status"] == "failed"
    assert "max_data_requests" in result["errors"][0]["message"]
    assert not any("get=" in url for url in client.calls)


def test_one_failed_request_produces_partial_status_and_preserves_successes(
    tmp_path: Path,
) -> None:
    """Continue independent acquisitions while reporting incomplete coverage."""
    settings = settings_for(tmp_path)
    failed = False

    def fail_one(url, params, response):
        """Fail exactly one statistical request."""
        nonlocal failed
        if params and "get" in params and not failed:
            failed = True
            raise AcquisitionError("Simulated single-request failure.")
        return response

    result = Pipeline(
        settings, MutatingClient(fail_one), evidence_type="synthetic"
    ).run()
    assert result["status"] == "partial"
    assert len(result["results"]) == 3
    assert len(result["errors"]) == 1

    retry_client = FixtureClient()
    retry = Pipeline(settings, retry_client, evidence_type="synthetic").run()
    assert retry["status"] == "complete"
    assert sum("get=" in url for url in retry_client.calls) == 1
    assert len(retry["results"]) == 4


def test_all_failed_statistical_requests_produce_failed_status(tmp_path: Path) -> None:
    """Distinguish metadata acquisition from a complete statistical acquisition."""
    result = Pipeline(
        settings_for(tmp_path), FixtureClient(fail_data=True), evidence_type="synthetic"
    ).run()
    assert result["status"] == "failed"
    assert result["results"] == []
    assert len(result["errors"]) == 4
    assert all(item["record"]["kind"] != "data" for item in result["artifacts"])


def test_keyboard_interrupt_saves_checkpoint_and_releases_writer_lock(
    tmp_path: Path,
) -> None:
    """Retain completed requests when the user interrupts the next download."""
    settings = settings_for(tmp_path)
    data_calls = 0

    def interrupt_second(url, params, response):
        """Interrupt only after one statistical response has been archived."""
        nonlocal data_calls
        if params and "get" in params:
            data_calls += 1
            if data_calls == 2:
                raise KeyboardInterrupt
        return response

    pipeline = Pipeline(
        settings, MutatingClient(interrupt_second), evidence_type="synthetic"
    )
    with pytest.raises(KeyboardInterrupt):
        pipeline.run()
    checkpoint = json.loads(pipeline.manifest_path.read_text())

    assert checkpoint["status"] == "interrupted"
    assert len(checkpoint["results"]) == 1
    assert checkpoint["finished_at"]
    assert not (settings.output_dir / ".census-etl.lock").exists()

    client = FixtureClient()
    resumed = Pipeline(settings, client, evidence_type="synthetic").run()
    assert resumed["status"] == "complete"
    assert sum("get=" in url for url in client.calls) == 3


def test_active_writer_lock_prevents_second_pipeline(tmp_path: Path) -> None:
    """Refuse concurrent writes without calling the source client."""
    settings = settings_for(tmp_path)
    client = FixtureClient()
    with output_lock(settings.output_dir):
        with pytest.raises(ArchiveError, match="locked"):
            Pipeline(settings, client, evidence_type="synthetic").run()
    assert client.calls == []


@pytest.mark.parametrize(
    "body", [b"", b"[]", b'[["NAME","B01003_001E","state","place"]]']
)
def test_empty_data_requires_explicit_acceptance(body: bytes) -> None:
    """Reject absent observations by default and label intentionally accepted empties."""
    geography = Geography("place", "48", "35000")
    with pytest.raises(ValidationError, match="No data"):
        validate_data(body, ["NAME", "B01003_001E"], geography)
    result = validate_data(body, ["NAME", "B01003_001E"], geography, allow_empty=True)
    assert result["empty"] is True
    assert result["row_count"] == 0


@pytest.mark.parametrize(
    "payload",
    [
        {"error": "unexpected interface"},
        [["NAME", "B01003_001E", "state", "place", "place"]],
        [["NAME", "state", "place"], ["Example", "48", "35000"]],
        [["NAME", "B01003_001E", "state", "place"], ["Example", "1", "48"]],
        [["NAME", "B01003_001E", "state", "place"], ["Example", 1, "48", "35000"]],
        [["NAME", "B01003_001E", "state", "place"], ["Example", "1", "06", "35000"]],
        [["NAME", "B01003_001E", "state", "place"], ["Example", "1", "48", "00100"]],
        [
            ["NAME", "B01003_001E", "state", "place"],
            ["Example", "1", "48", "35000"],
            ["Example", "1", "48", "35000"],
        ],
    ],
)
def test_invalid_source_rows_are_rejected(payload: Any) -> None:
    """Detect malformed rows, duplicates, and unexpected geographic identities."""
    with pytest.raises(ValidationError):
        validate_data(
            json.dumps(payload).encode(),
            ["NAME", "B01003_001E"],
            Geography("place", "48", "35000"),
        )


def test_non_json_response_is_a_controlled_validation_error() -> None:
    """Avoid treating HTML or plain-text server errors as acquired data."""
    with pytest.raises(ValidationError, match="not JSON"):
        validate_data(
            b"<html>error</html>", ["NAME"], Geography("place", "48", "35000")
        )


def test_suppression_and_annotation_values_are_preserved_as_raw_data() -> None:
    """Validate the interface without interpreting or replacing published codes."""
    body = b'[["NAME","B01003_001E","B01003_001EA","state","place"],["Example","-999999999","N","48","35000"]]'
    result = validate_data(
        body, ["NAME", "B01003_001E", "B01003_001EA"], Geography("place", "48", "35000")
    )
    assert result["row_count"] == 1
    assert json.loads(body)[1][1:3] == ["-999999999", "N"]


def test_wildcard_geography_codes_must_keep_their_full_width() -> None:
    """Reject source identifiers whose missing leading zeroes make them ambiguous."""
    body = b'[["NAME","B01003_001E","state","place"],["Example","1","48","1"]]'
    with pytest.raises(ValidationError, match="geographic identifier"):
        validate_data(body, ["NAME", "B01003_001E"], Geography("place", "48", "*"))


def test_malformed_geography_metadata_has_a_validation_error() -> None:
    """Contain malformed upstream parent definitions before planning requests."""
    with pytest.raises(ValidationError):
        definitions = parse_geographies(b'{"fips":[{"name":"place","requires":[{}]}]}')
        validate_geography(Geography("place", "48", "35000"), definitions)


def test_geography_parent_hierarchy_must_be_available() -> None:
    """Require the selected geographic hierarchy to exist in source metadata."""
    definitions = parse_geographies(
        b'{"fips":[{"name":"county subdivision","requires":["state","county"]}]}'
    )
    validate_geography(
        Geography("county subdivision", "09", "00010", county="001"), definitions
    )
    with pytest.raises(ValidationError):
        validate_geography(Geography("place", "09", "00010"), definitions)


@pytest.mark.parametrize("remove", [False, True])
def test_verify_archive_rejects_corrupt_or_missing_objects(
    tmp_path: Path, remove: bool
) -> None:
    """Check historical content bytes rather than relying on run success labels."""
    settings = settings_for(tmp_path)
    manifest = Pipeline(settings, FixtureClient(), evidence_type="synthetic").run()
    record = manifest["artifacts"][0]["record"]
    path = settings.output_dir / record["object_path"]
    if remove:
        path.unlink()
    else:
        path.write_bytes(b"corrupted")
    with pytest.raises(ArchiveError):
        verify_archive(settings.output_dir)


@pytest.mark.parametrize("record_type", ["latest", "history"])
def test_verify_archive_rejects_missing_referenced_records(
    tmp_path: Path, record_type: str
) -> None:
    """Detect incomplete provenance metadata even when the raw object survives."""
    settings = settings_for(tmp_path)
    manifest = Pipeline(settings, FixtureClient(), evidence_type="synthetic").run()
    record = manifest["artifacts"][0]["record"]
    if record_type == "latest":
        path = settings.output_dir / "raw" / "requests" / f"{record['request_id']}.json"
    else:
        path = (
            settings.output_dir
            / "raw"
            / "history"
            / record["request_id"]
            / f"{record['event_id']}.json"
        )
    path.unlink()
    with pytest.raises(ArchiveError):
        verify_archive(settings.output_dir)


def test_bulk_only_acquisition_needs_neither_catalog_nor_api_key(
    tmp_path: Path,
) -> None:
    """Archive configured official file bytes and verify their expected checksum."""
    data = b"GEO_ID|NAME\n0400000US48|Texas\n"
    url = "https://www2.census.gov/synthetic-interface-fixture.txt"
    settings = replace(
        settings_for(tmp_path),
        datasets=(),
        geographies=(),
        bulk_files=(
            BulkFile("fixture", url, hashlib.sha256(data).hexdigest(), "synthetic"),
        ),
    )

    class BulkClient:
        """Return one bulk fixture and reject accidental API requests."""

        def get(self, requested, params=None, authenticate=False):
            """Return the selected binary fixture without authenticating."""
            assert requested == url
            assert not authenticate
            return HttpResponse(
                data,
                {"content-type": "text/plain"},
                200,
                url,
                1,
                "2026-12-19T00:00:00+00:00",
            )

    result = Pipeline(settings, BulkClient(), evidence_type="synthetic").run()
    assert result["status"] == "complete"
    assert result["planned_data_requests"] == 0
    assert result["planned_bulk_files"] == 1
    assert len(result["artifacts"]) == 1
    assert Archive(settings.output_dir).read(result["artifacts"][0]["record"]) == data


@pytest.mark.parametrize(
    "body", [b"", b"<!doctype html><html>Not found</html>", b"<html>Error</html>"]
)
def test_bulk_empty_or_html_downloads_are_rejected(body: bytes) -> None:
    """Reject pages that cannot be the requested bulk data file."""
    with pytest.raises(ValidationError):
        validate_bulk(body)


def test_bulk_checksum_mismatch_is_rejected() -> None:
    """Refuse a changed bulk file when an explicit expected hash is supplied."""
    with pytest.raises(ValidationError, match="SHA-256"):
        validate_bulk(b"modified-content", "0" * 64)


@pytest.mark.parametrize(
    ("scenario", "expected_code"),
    [("complete", 0), ("partial", 2), ("failed", 2), ("interrupted", 130)],
)
def test_fetch_cli_exit_status_matches_actual_acquisition_outcome(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    scenario: str,
    expected_code: int,
) -> None:
    """Expose incomplete or interrupted acquisitions as nonzero process exits."""
    from census_etl import cli

    settings = settings_for(tmp_path)
    data_calls = 0

    def controlled_failure(url, params, response):
        """Apply the selected failure after genuine planning and validation."""
        nonlocal data_calls
        if params and "get" in params:
            data_calls += 1
            if scenario == "failed" or (scenario == "partial" and data_calls == 1):
                raise AcquisitionError("Synthetic failure for CLI integration.")
            if scenario == "interrupted" and data_calls == 2:
                raise KeyboardInterrupt
        return response

    client = MutatingClient(controlled_failure)
    monkeypatch.setattr(cli, "make_client", lambda *args, **kwargs: client)
    # The source is substituted only in this temporary test. No command here
    # uses a real API key or stores observations outside pytest's directory.
    code = cli.main(["fetch", "--config", str(settings.config_path)])
    captured = capsys.readouterr()
    assert code == expected_code
    manifests = list((settings.output_dir / "runs").glob("*.json"))
    assert len(manifests) == 1
    manifest = json.loads(manifests[0].read_text())
    assert manifest["status"] == scenario
    if scenario == "interrupted":
        assert "Stopped" in captured.err
        assert len(manifest["results"]) == 1
    else:
        summary = json.loads(captured.out)
        assert summary["status"] == scenario
        assert summary["completed_source_requests"] == len(manifest["results"])
    assert not (settings.output_dir / ".census-etl.lock").exists()
