"""Exercise M2 through its public command-line interface without networking."""

from __future__ import annotations

import io
import json
import os
import socket
import subprocess
import sys
from contextlib import redirect_stdout
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest

from census_etl import cli


def _deny_connection(*args, **kwargs):
    """Reject an accidental external request from an offline CLI workflow."""
    raise AssertionError("M2 CLI integration tests must remain offline.")


@pytest.fixture(autouse=True)
def prevent_external_connections(monkeypatch):
    """Block network connections while each integration test runs."""
    monkeypatch.setattr(socket, "create_connection", _deny_connection)


@pytest.fixture(scope="module")
def official_output(tmp_path_factory):
    """Publish the bundled official sample once through the actual CLI."""
    output = tmp_path_factory.mktemp("official CLI sample")
    captured = io.StringIO()
    with patch.object(socket, "create_connection", _deny_connection):
        with redirect_stdout(captured):
            result = cli.main(["sample", "--output", str(output)])
    assert result == 0, captured.getvalue()
    return output


def _query(output: Path, sql: str, capsys):
    """Run a public read-only query and decode its printed JSON."""
    assert cli.main(["query", "--output", str(output), "--sql", sql]) == 0
    result = capsys.readouterr()
    return json.loads(result.out)


def test_doctor_reports_both_installed_m2_runtimes(capsys):
    """Make the environment check identify the delivered dependency versions."""
    assert cli.main(["doctor"]) == 0

    report = json.loads(capsys.readouterr().out)
    serialized = json.dumps(report).lower()
    assert report["status"] == "ready"
    assert report["primary_test_target"] == "Python 3.11"
    assert "duckdb" in serialized and "2.0.1" in serialized
    assert "polars" in serialized and "2.2.0" in serialized
    assert "standard library only" not in serialized


def test_official_sample_preserves_known_published_municipal_values(
    official_output, capsys
):
    """Compare CLI results with independent values in the saved Census table."""
    result = _query(
        official_output,
        "SELECT geoid, dataset, release_year, estimate, moe, raw_estimate, "
        "raw_moe, evidence_type FROM observations "
        "WHERE geoid IN ('0644000', '4835000') ORDER BY geoid",
        capsys,
    )

    assert result["columns"] == [
        "geoid",
        "dataset",
        "release_year",
        "estimate",
        "moe",
        "raw_estimate",
        "raw_moe",
        "evidence_type",
    ]
    rows = {row[0]: row for row in result["rows"]}
    assert set(rows) == {"0644000", "4835000"}
    expected = {"0644000": ("3878718", "69"), "4835000": ("2387910", "2025")}
    for geoid, (estimate, moe) in expected.items():
        row = rows[geoid]
        assert row[1:3] == ["acs/acs1", 2024]
        assert Decimal(row[3]) == Decimal(estimate)
        assert Decimal(row[4]) == Decimal(moe)
        assert row[5:] == [estimate, moe, "live"]


def test_query_keeps_all_decimal_digits_in_json(official_output, capsys):
    """Avoid silently rounding analytical values through JSON floating point."""
    number = "12345678901234567890123456789.123456789"
    result = _query(
        official_output,
        f"SELECT CAST('{number}' AS DECIMAL(38,9)) AS exact_value",
        capsys,
    )

    assert result["columns"] == ["exact_value"]
    assert result["rows"] == [[number]]


def test_query_serializes_binary_identifiers_and_time_values(official_output, capsys):
    """Return explicit text for supported SQL values that have no JSON scalar."""
    identifier = "12345678-1234-5678-1234-567812345678"
    result = _query(
        official_output,
        "SELECT from_hex('00ff') AS payload, "
        f"UUID '{identifier}' AS identifier, "
        "TIME '12:34:56.123456' AS at_time, "
        "INTERVAL '2 days 3 microseconds' AS elapsed",
        capsys,
    )

    assert result["rows"] == [
        ["0x00ff", identifier, "12:34:56.123456", "2 days, 0:00:00.000003"]
    ]


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 'NaN'::DOUBLE AS unsupported",
        "SELECT MAP([DATE '2024-01-01'], [1]) AS unsupported",
    ],
)
def test_query_explains_values_that_json_cannot_represent(official_output, capsys, sql):
    """Reject invalid JSON output with a practical cast-or-replace instruction."""
    assert cli.main(["query", "--output", str(official_output), "--sql", sql]) == 2

    result = capsys.readouterr()
    assert result.out == ""
    assert "JSON cannot represent" in result.err
    assert "VARCHAR" in result.err
    assert "Traceback" not in result.err


def test_query_write_failure_preserves_the_published_generation(
    official_output, capsys
):
    """Keep a rejected CLI write from altering the verified database."""
    pointer = official_output / "analytics" / "current.json"
    original = pointer.read_bytes()

    assert (
        cli.main(
            [
                "query",
                "--output",
                str(official_output),
                "--sql",
                "DELETE FROM observations",
            ]
        )
        == 2
    )

    result = capsys.readouterr()
    assert "Error:" in result.err
    assert "Traceback" not in result.err
    assert pointer.read_bytes() == original
    assert cli.main(["verify-analytics", "--output", str(official_output)]) == 0
    verified = json.loads(capsys.readouterr().out)
    assert verified["status"] == "verified"
    assert verified["formats_equal"] is True


@pytest.mark.parametrize("select_run", [False, True])
def test_transform_reuses_the_current_complete_sample(
    official_output, capsys, select_run
):
    """Reprocess saved data without multiplying generations or observations."""
    pointer_path = official_output / "analytics" / "current.json"
    original = pointer_path.read_bytes()
    pointer = json.loads(original)
    manifest = json.loads((official_output / pointer["manifest_path"]).read_bytes())
    generation_directory = official_output / "analytics" / "generations"
    generations = {path.name for path in generation_directory.iterdir()}
    arguments = ["transform", "--output", str(official_output)]
    if select_run:
        arguments += ["--run-id", manifest["source_run_id"]]

    assert cli.main(arguments) == 0

    capsys.readouterr()
    assert pointer_path.read_bytes() == original
    assert {path.name for path in generation_directory.iterdir()} == generations
    assert cli.main(["verify-analytics", "--output", str(official_output)]) == 0
    assert json.loads(capsys.readouterr().out)["formats_equal"] is True


@pytest.mark.parametrize(
    "arguments",
    [
        ["verify-analytics"],
        ["transform"],
        ["query", "--sql", "SELECT count(*) FROM observations"],
    ],
)
def test_missing_analytical_output_has_a_controlled_cli_error(
    tmp_path, capsys, arguments
):
    """Explain missing input without creating a misleading current snapshot."""
    output = tmp_path / "no acquisition exists"

    assert cli.main(arguments + ["--output", str(output)]) == 2

    result = capsys.readouterr()
    assert "Error:" in result.err
    assert "Traceback" not in result.err
    assert not (output / "analytics" / "current.json").exists()


def test_demo_etl_accepts_unicode_paths_and_verifies_without_network(tmp_path, capsys):
    """Exercise the synthetic full workflow through its user-facing commands."""
    output = tmp_path / "A synthetic ETL אב 🏙"

    assert cli.main(["demo-etl", "--output", str(output)]) == 0

    demonstration = json.loads(capsys.readouterr().out)
    assert demonstration["status"] == "passed"
    assert demonstration["evidence_type"] == "synthetic"
    assert cli.main(["verify-analytics", "--output", str(output)]) == 0
    verification = json.loads(capsys.readouterr().out)
    assert verification["status"] == "verified"
    assert verification["formats_equal"] is True


@pytest.mark.parametrize(
    "arguments",
    [
        ["doctor"],
        ["sample"],
        ["query", "--sql", "SELECT 1"],
    ],
)
def test_missing_runtime_packages_give_setup_guidance(tmp_path, arguments):
    """Start Python without site packages and verify actionable M2 failures."""
    package_root = Path(__file__).resolve().parents[1] / "src"
    result = subprocess.run(
        [sys.executable, "-S", "-m", "census_etl", *arguments],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(package_root)},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 2
    assert "SETUP" in result.stderr
    assert "Traceback" not in result.stderr
    assert not (tmp_path / "output" / "analytics" / "current.json").exists()


def test_sample_replays_original_bytes_even_if_cached_source_has_changed(
    tmp_path, capsys
):
    """Keep the authentic bundled example independent of another cached revision."""
    from census_etl.archive import Archive
    from census_etl.files import utc_now
    from census_etl.http import HttpResponse

    output = tmp_path / "sample with revised cache"
    assert cli.main(["sample", "--output", str(output)]) == 0
    original_result = json.loads(capsys.readouterr().out)
    original_generation = original_result["publication"]["generation_id"]
    archive = Archive(output)
    url = (
        "https://www2.census.gov/programs-surveys/acs/summary_file/"
        "2024/table-based-SF/data/1YRData/acsdt1y2024-b01003.dat"
    )
    record = archive.lookup(url)
    body = archive.read(record)
    marker = b"1600000US0644000|3878718|69"
    assert marker in body
    changed = body.replace(marker, b"1600000US0644000|3878719|69", 1)
    archive.store(
        HttpResponse(
            body=changed,
            headers={},
            status=200,
            url=url,
            attempts=1,
            fetched_at=utc_now(),
        ),
        "bulk",
        record["context"],
    )
    assert archive.read(archive.lookup(url)) != body

    assert cli.main(["sample", "--output", str(output)]) == 0
    repeated = json.loads(capsys.readouterr().out)
    assert repeated["publication"]["status"] == "unchanged"
    assert repeated["publication"]["generation_id"] == original_generation
    assert archive.read(archive.lookup(url)) == body
