"""Verify scoped acceptance, isolated workspaces, and honest evidence gates."""

from __future__ import annotations

import json
import platform
import socket
from dataclasses import replace
from pathlib import Path
from urllib.parse import quote, quote_plus

import pytest

from census_etl import acceptance
from census_etl.config import load_config
from census_etl.demo import FixtureClient, demo_config
from census_etl.errors import AcquisitionError, ArchiveError, ConfigurationError
from census_etl.files import utc_now, write_json
from census_etl.m2_demo import BundledClient, sample_config


def _deny_network(*args, **kwargs):
    raise AssertionError("An offline acceptance check attempted networking.")


def _config(tmp_path, *, bulk=False):
    path = tmp_path / "client.toml"
    generator = sample_config if bulk else demo_config
    path.write_text(generator(tmp_path / "production"), encoding="utf-8")
    return path


def _saved(directory):
    return json.loads((directory / "acceptance-report.json").read_bytes())


@pytest.fixture
def fast_offline(monkeypatch):
    """Keep branch tests fast; the separate integration test executes real checks."""
    real_audit = acceptance.audit_output
    monkeypatch.setattr(acceptance, "_runtime", lambda: {"status": "ready"})
    monkeypatch.setattr(
        acceptance, "run_demo_etl", lambda path: {"status": "passed", "row_count": 24}
    )
    monkeypatch.setattr(
        acceptance,
        "_official_sample",
        lambda path: {"status": "passed", "row_count": 3},
    )
    monkeypatch.setattr(
        acceptance, "_recovery", lambda directory, source: {"status": "passed"}
    )

    def audit(path, **kwargs):
        if Path(path).name == "live":
            return real_audit(path, **kwargs)
        return {"status": "verified", "network_requests": 0}

    monkeypatch.setattr(acceptance, "audit_output", audit)


def test_offline_acceptance_runs_sources_revisions_recovery_and_audits_without_network(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(socket, "create_connection", _deny_network)
    destination = tmp_path / "acceptance"

    report = acceptance.run_acceptance(destination)

    assert report["status"] == "passed"
    assert report["scope"] == "offline"
    assert report["platform"] == platform.system()
    assert report["python"] == platform.python_version()
    assert report["failed_checks"] == []
    assert report["checks"]["synthetic_etl"]["result"]["row_count"] == 24
    assert report["checks"]["synthetic_audit"]["result"]["scalar_comparisons"] == 1032
    assert (
        report["checks"]["official_sample"]["result"]["known_source_scalars_compared"]
        == 6
    )
    official = report["checks"]["official_audit"]["result"]
    assert official["observations_compared"] == 3
    assert official["source_mode"] == "bundled_official"
    assert official["network_requests"] == 0
    recovery = report["checks"]["recovery"]["result"]
    assert recovery["backup"]["status"] == "created"
    assert recovery["inspection"]["status"] == "verified"
    assert recovery["restoration"]["status"] == "restored"
    assert recovery["audit"]["generation_id"] == official["generation_id"]
    assert recovery["audit"]["observations_compared"] == 3
    assert report["checks"]["configuration"]["status"] == "not_requested"
    assert report["checks"]["live_selection"]["status"] == "not_run"
    assert report["external_gates"]["authenticated_api_data"]["status"] == "not_run"
    assert report["external_gates"]["client_sign_off"]["status"] == "not_run"
    assert report["external_gates"]["client_git_delivery"]["status"] == "not_run"
    expected_windows = "passed" if platform.system() == "Windows" else "not_run"
    assert report["external_gates"]["windows_execution"]["status"] == expected_windows
    assert "api_key_present" not in report["checks"]["runtime"]["result"]
    assert _saved(destination) == report
    attempt = Path(report["paths"]["attempt_dir"])
    assert _saved(attempt) == report
    assert (attempt / "acceptance-report.md").read_text() == (
        destination / "acceptance-report.md"
    ).read_text()
    assert not (destination / ".census-etl.lock").exists()


def test_rerun_preserves_earlier_attempt_and_unrelated_files(tmp_path, fast_offline):
    first = acceptance.run_acceptance(tmp_path)
    first_path = Path(first["paths"]["attempt_dir"])
    preserved = (first_path / "acceptance-report.json").read_bytes()
    (tmp_path / "operator-notes.txt").write_text("Keep my review notes.")

    second = acceptance.run_acceptance(tmp_path)

    assert first["attempt_id"] != second["attempt_id"]
    assert len(list((tmp_path / "attempts").iterdir())) == 2
    assert (first_path / "acceptance-report.json").read_bytes() == preserved
    assert (tmp_path / "operator-notes.txt").read_text() == "Keep my review notes."
    assert _saved(tmp_path) == second


def test_populated_arbitrary_directory_is_never_claimed(tmp_path):
    original = tmp_path / "client-data.csv"
    original.write_bytes(b"client,original\n")
    with pytest.raises(ArchiveError, match="empty acceptance directory"):
        acceptance.run_acceptance(tmp_path)
    assert list(tmp_path.iterdir()) == [original]
    assert original.read_bytes() == b"client,original\n"


@pytest.mark.parametrize("marker", ["not JSON", "{}", '{"schema_version": 2}'])
def test_invalid_existing_marker_is_rejected_without_replacing_it(tmp_path, marker):
    path = tmp_path / ".census-etl-acceptance.json"
    path.write_text(marker)
    with pytest.raises(ArchiveError, match="marker is invalid"):
        acceptance.run_acceptance(tmp_path)
    assert path.read_text() == marker


@pytest.mark.parametrize(
    "name", ["attempts", "acceptance-report.json", "acceptance-report.md"]
)
def test_existing_report_symlinks_are_rejected(tmp_path, name):
    root = tmp_path / "acceptance"
    root.mkdir()
    write_json(root / ".census-etl-acceptance.json", acceptance._MARKER_VALUE)
    outside = tmp_path / "preserve.txt"
    outside.write_text("Preserve external content.")
    try:
        (root / name).symlink_to(outside)
    except OSError:
        pytest.skip("Creating a test symlink is unavailable in this environment.")
    with pytest.raises(ArchiveError, match="symbolic links"):
        acceptance.run_acceptance(root)
    assert outside.read_text() == "Preserve external content."


def test_configuration_check_does_not_touch_client_output(tmp_path, fast_offline):
    config = _config(tmp_path)
    production = tmp_path / "production"
    production.mkdir()
    (production / "preserve.txt").write_text("Client data")

    report = acceptance.run_acceptance(tmp_path / "acceptance", config_path=config)

    assert report["status"] == "passed"
    assert report["checks"]["configuration"]["status"] == "passed"
    assert report["checks"]["configuration"]["result"]["output_dir"] == str(production)
    assert list(production.iterdir()) == [production / "preserve.txt"]
    assert (production / "preserve.txt").read_text() == "Client data"
    assert report["checks"]["live_selection"]["status"] == "not_run"


def test_invalid_configuration_produces_a_saved_failed_report(tmp_path, fast_offline):
    config = tmp_path / "invalid.toml"
    config.write_text("This is not TOML!")
    report = acceptance.run_acceptance(tmp_path / "acceptance", config_path=config)
    assert report["status"] == "failed"
    assert report["failed_checks"] == ["configuration"]
    assert _saved(tmp_path / "acceptance") == report
    assert "failed" in (tmp_path / "acceptance" / "acceptance-report.md").read_text()


def test_live_request_without_configuration_is_saved_as_failed(tmp_path, fast_offline):
    report = acceptance.run_acceptance(tmp_path, live=True)
    assert report["status"] == "failed"
    assert report["checks"]["configuration"]["status"] == "failed"
    assert report["checks"]["live_selection"]["status"] == "not_run"
    assert report["external_gates"]["authenticated_api_data"]["status"] == "not_run"
    assert _saved(tmp_path) == report


def test_missing_live_api_key_fails_before_constructing_a_network_client(
    tmp_path, monkeypatch, fast_offline
):
    config = _config(tmp_path)
    monkeypatch.delenv("CENSUS_API_KEY", raising=False)
    monkeypatch.setattr(acceptance, "make_client", _deny_network)
    monkeypatch.setattr(socket, "create_connection", _deny_network)

    report = acceptance.run_acceptance(
        tmp_path / "acceptance", config_path=config, live=True
    )

    assert report["status"] == "failed"
    assert report["failed_checks"] == ["live_selection"]
    error = report["checks"]["live_selection"]["error"]
    assert "activated Census key" in error
    assert "No live request was made" in error
    assert report["external_gates"]["authenticated_api_data"]["status"] == "failed"
    assert not (tmp_path / "production").exists()
    assert not (Path(report["paths"]["attempt_dir"]) / "live").exists()
    assert _saved(tmp_path / "acceptance") == report


def test_supplied_credentials_are_redacted_from_expected_failures(
    tmp_path, monkeypatch, fast_offline
):
    secret = "private+key/ value&=123"

    def failure(directory):
        raise AcquisitionError(
            f"Failed {secret} / {quote(secret, safe='')} / {quote_plus(secret)}"
        )

    monkeypatch.setattr(acceptance, "run_demo_etl", failure)
    report = acceptance.run_acceptance(tmp_path, api_key=secret)
    assert report["status"] == "failed"
    assert "[redacted]" in report["checks"]["synthetic_etl"]["error"]
    for path in tmp_path.rglob("*"):
        if path.is_file():
            payload = path.read_bytes()
            for variant in [secret, quote(secret, safe=""), quote_plus(secret)]:
                assert variant.encode() not in payload


def test_unexpected_exception_does_not_expose_arbitrary_exception_text(
    tmp_path, monkeypatch, fast_offline
):
    def failure(directory):
        raise RuntimeError("Potentially confidential untrusted exception details")

    monkeypatch.setattr(acceptance, "run_demo_etl", failure)
    report = acceptance.run_acceptance(tmp_path)
    error = report["checks"]["synthetic_etl"]["error"]
    assert "RuntimeError" in error
    assert "confidential" not in json.dumps(report)


class SimulatedNetworkApi(FixtureClient):
    """Exercise the live gate with a mocked transport, never real API evidence."""

    source_mode = "network"

    def __init__(self):
        super().__init__()
        self.authentication_flags = []

    def get(self, url, params=None, authenticate=False):
        self.authentication_flags.append((url, authenticate))
        return super().get(url, params, authenticate)


@pytest.mark.parametrize("credential_source", ["argument", "environment"])
def test_live_gate_requires_fresh_statistical_responses_and_isolates_output(
    tmp_path, monkeypatch, fast_offline, credential_source
):
    config = _config(tmp_path)
    secret = "test-fixture-key-never-a-real-census-key"
    client = SimulatedNetworkApi()
    settings_seen = []

    def factory(settings, key):
        assert key == secret
        settings_seen.append(settings)
        return client

    monkeypatch.setattr(acceptance, "make_client", factory)
    monkeypatch.setattr(socket, "create_connection", _deny_network)
    if credential_source == "environment":
        monkeypatch.setenv("CENSUS_API_KEY", secret)
        key = None
    else:
        key = secret
    report = acceptance.run_acceptance(
        tmp_path / "acceptance", config_path=config, live=True, api_key=key
    )

    assert report["status"] == "passed"
    assert report["scope"] == "offline_and_requested_live_selection"
    selected = report["checks"]["live_selection"]["result"]
    assert selected["row_count"] == 24
    assert selected["fresh_statistical_api_responses"] == 4
    assert selected["cache_reused"] is False
    assert selected["audit"]["observations_compared"] == 24
    assert sum(flag for _, flag in client.authentication_flags) == 4
    assert report["external_gates"]["authenticated_api_data"]["status"] == "passed"
    assert settings_seen[0].output_dir == Path(report["paths"]["attempt_dir"]) / "live"
    assert not (tmp_path / "production").exists()
    for path in (tmp_path / "acceptance").rglob("*.json"):
        assert secret.encode() not in path.read_bytes()


class SimulatedNetworkBulk(BundledClient):
    """Test bulk network-gate behavior using local bytes and a mocked transport."""

    source_mode = "network"

    def get(self, url, params=None, authenticate=False):
        response = super().get(url, params, authenticate)
        return replace(response, fetched_at=utc_now())


def test_live_bulk_selection_does_not_claim_authenticated_api_access(
    tmp_path, monkeypatch, fast_offline
):
    config = _config(tmp_path, bulk=True)
    monkeypatch.delenv("CENSUS_API_KEY", raising=False)
    monkeypatch.setattr(
        acceptance, "make_client", lambda settings, key: SimulatedNetworkBulk()
    )
    report = acceptance.run_acceptance(
        tmp_path / "acceptance", config_path=config, live=True
    )
    assert report["status"] == "passed"
    selected = report["checks"]["live_selection"]["result"]
    assert selected["row_count"] == 3
    assert selected["fresh_bulk_responses"] == 1
    assert selected["fresh_statistical_api_responses"] == 0
    assert selected["authenticated_api_data_tested"] is False
    assert (
        report["external_gates"]["authenticated_api_data"]["status"] == "not_requested"
    )


def test_live_acceptance_holds_one_lock_across_acquisition_and_audit(
    tmp_path, monkeypatch, fast_offline
):
    config = _config(tmp_path)
    original_run = acceptance.run_etl
    original_audit = acceptance.audit_output
    phases = []

    def run(settings, client, **options):
        assert options["acquire_lock"] is False
        assert (settings.output_dir / ".census-etl.lock").exists()
        phases.append("acquisition")
        return original_run(settings, client, **options)

    def audit(directory, **options):
        if Path(directory).name != "live":
            return original_audit(directory, **options)
        assert options["acquire_lock"] is False
        assert (directory / ".census-etl.lock").exists()
        phases.append("audit")
        competing = replace(load_config(config), output_dir=directory)
        with pytest.raises(ArchiveError, match="locked"):
            original_run(competing, SimulatedNetworkApi(), refresh=True)
        return original_audit(directory, **options)

    monkeypatch.setattr(acceptance, "run_etl", run)
    monkeypatch.setattr(acceptance, "audit_output", audit)
    monkeypatch.setattr(
        acceptance, "make_client", lambda settings, key: SimulatedNetworkApi()
    )
    report = acceptance.run_acceptance(
        tmp_path / "acceptance", config_path=config, live=True, api_key="fixture-key"
    )
    assert report["status"] == "passed"
    assert phases == ["acquisition", "audit"]
    selected = report["checks"]["live_selection"]["result"]
    assert selected["generation_id"] == selected["audit"]["generation_id"]
    assert not (Path(selected["output_dir"]) / ".census-etl.lock").exists()


def test_live_acceptance_rejects_a_mismatched_audit_generation(
    tmp_path, monkeypatch, fast_offline
):
    config = _config(tmp_path)
    original_audit = acceptance.audit_output

    def audit(directory, **options):
        result = original_audit(directory, **options)
        if Path(directory).name == "live":
            result["generation_id"] = "f" * 32
        return result

    monkeypatch.setattr(acceptance, "audit_output", audit)
    monkeypatch.setattr(
        acceptance, "make_client", lambda settings, key: SimulatedNetworkApi()
    )
    report = acceptance.run_acceptance(
        tmp_path / "acceptance", config_path=config, live=True, api_key="fixture-key"
    )
    assert report["status"] == "failed"
    assert "audited generation differs" in report["checks"]["live_selection"]["error"]
    assert report["external_gates"]["authenticated_api_data"]["status"] == "failed"


@pytest.mark.parametrize("defect", ["cached", "source_mode", "refresh"])
def test_live_gate_rejects_replayed_or_cached_acquisition_evidence(
    tmp_path, monkeypatch, fast_offline, defect
):
    config = _config(tmp_path)
    original = acceptance.run_etl

    def changed_evidence(*args, **kwargs):
        result = original(*args, **kwargs)
        path = Path(result["acquisition_manifest"])
        manifest = json.loads(path.read_bytes())
        if defect == "cached":
            manifest["artifacts"][0]["cached"] = True
        elif defect == "source_mode":
            manifest["source_mode"] = "bundled_official"
        else:
            manifest["refresh"] = False
        write_json(path, manifest)
        return result

    monkeypatch.setattr(acceptance, "run_etl", changed_evidence)
    monkeypatch.setattr(
        acceptance, "make_client", lambda settings, key: SimulatedNetworkApi()
    )
    report = acceptance.run_acceptance(
        tmp_path / "acceptance", config_path=config, live=True, api_key="fixture-key"
    )
    assert report["status"] == "failed"
    assert report["checks"]["live_selection"]["status"] == "failed"
    assert report["external_gates"]["authenticated_api_data"]["status"] == "failed"
    assert _saved(tmp_path / "acceptance") == report


def test_failed_live_acquisition_preserves_failure_report(
    tmp_path, monkeypatch, fast_offline
):
    config = _config(tmp_path)
    client = SimulatedNetworkApi()
    client.fail_data = True
    monkeypatch.setattr(
        acceptance,
        "make_client",
        lambda settings, key: client,
    )
    report = acceptance.run_acceptance(
        tmp_path / "acceptance", config_path=config, live=True, api_key="fixture-key"
    )
    assert report["status"] == "failed"
    assert report["checks"]["live_selection"]["status"] == "failed"
    assert "did not complete" in report["checks"]["live_selection"]["error"]
    assert list((Path(report["paths"]["attempt_dir"]) / "live" / "runs").glob("*.json"))
    assert _saved(tmp_path / "acceptance") == report


def test_interrupt_saves_evidence_and_releases_the_acceptance_lock(
    tmp_path, monkeypatch, fast_offline
):
    def interrupt(directory):
        raise KeyboardInterrupt

    monkeypatch.setattr(acceptance, "run_demo_etl", interrupt)
    with pytest.raises(KeyboardInterrupt):
        acceptance.run_acceptance(tmp_path)
    report = _saved(tmp_path)
    assert report["status"] == "interrupted"
    assert report["finished_at_utc"] is not None
    assert report["checks"]["runtime"]["status"] == "passed"
    assert report["checks"]["synthetic_etl"]["status"] == "interrupted"
    assert not (tmp_path / ".census-etl.lock").exists()


@pytest.mark.parametrize("options", [{"live": "yes"}, {"live": 1}, {"api_key": 123}])
def test_invalid_options_fail_before_creating_an_output(tmp_path, options):
    destination = tmp_path / "absent"
    with pytest.raises(ConfigurationError, match="Boolean"):
        acceptance.run_acceptance(destination, **options)
    assert not destination.exists()


def test_live_helper_requires_a_key_even_when_called_directly(tmp_path):
    settings = load_config(_config(tmp_path))
    with pytest.raises(ConfigurationError, match="activated Census key"):
        acceptance._live_selection(settings, tmp_path / "live", None)


def test_a_failed_check_result_cannot_be_recorded_as_passed(
    tmp_path, monkeypatch, fast_offline
):
    monkeypatch.setattr(acceptance, "run_demo_etl", lambda path: {"status": "failed"})
    report = acceptance.run_acceptance(tmp_path)
    assert report["status"] == "failed"
    assert report["checks"]["synthetic_etl"]["status"] == "failed"
