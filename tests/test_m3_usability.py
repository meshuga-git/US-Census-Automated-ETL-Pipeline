"""Exercise M3's client handover commands and launcher boundaries offline."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import pytest

from census_etl import cli
from census_etl.m2_demo import sample_config

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _deny_connection(*args, **kwargs):
    raise AssertionError("M3 usability checks must not contact the network.")


@pytest.fixture(autouse=True)
def offline_only(monkeypatch):
    monkeypatch.setattr(socket, "create_connection", _deny_connection)


@pytest.fixture(scope="module")
def published_sample(tmp_path_factory):
    directory = tmp_path_factory.mktemp("M3 client data ü") / "official sample"
    with patch.object(socket, "create_connection", _deny_connection):
        with redirect_stdout(io.StringIO()):
            assert cli.main(["sample", "--output", str(directory)]) == 0
    return directory


def _command(arguments, capsys):
    assert cli.main(arguments) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    return json.loads(captured.out)


def _load_live_helper():
    spec = importlib.util.spec_from_file_location(
        "m3_live_launcher", PROJECT_ROOT / "deployment" / "accept_live.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_offline_acceptance_preserves_client_output_and_reports_unperformed_gates(
    tmp_path, monkeypatch, capsys
):
    production = tmp_path / "client data ירושלים"
    production.mkdir()
    sentinel = production / "keep.txt"
    sentinel.write_bytes(b"Existing client content must remain unchanged.\n")
    config = tmp_path / "client selection ü.toml"
    config.write_text(sample_config(production), encoding="utf-8")
    acceptance = tmp_path / "acceptance reports ü"

    def no_prompt(*args, **kwargs):
        raise AssertionError("Offline acceptance must not ask for a credential.")

    monkeypatch.setattr(cli.getpass, "getpass", no_prompt)
    report = _command(
        [
            "accept",
            "--output",
            str(acceptance),
            "--config",
            str(config),
        ],
        capsys,
    )

    assert report["status"] == "passed"
    assert report["scope"] == "offline"
    assert report["checks"]["configuration"]["status"] == "passed"
    assert report["checks"]["official_sample"]["status"] == "passed"
    assert report["checks"]["official_audit"]["result"]["observations_compared"] == 3
    assert report["checks"]["synthetic_audit"]["result"]["observations_compared"] == 24
    assert report["checks"]["live_selection"]["status"] == "not_run"
    for gate in ["authenticated_api_data", "client_sign_off", "client_git_delivery"]:
        assert report["external_gates"][gate]["status"] == "not_run"
    assert list(production.iterdir()) == [sentinel]
    assert sentinel.read_bytes() == b"Existing client content must remain unchanged.\n"
    assert json.loads((acceptance / "acceptance-report.json").read_bytes()) == report
    markdown = (acceptance / "acceptance-report.md").read_text(encoding="utf-8")
    assert "not_run" in markdown and "authenticated_api_data" in markdown
    assert Path(report["paths"]["attempt_dir"]).is_dir()


def test_audit_and_status_are_read_only_cli_operations(published_sample, capsys):
    pointer = published_sample / "analytics" / "current.json"
    before = pointer.read_bytes()
    audit = _command(["audit", "--output", str(published_sample)], capsys)
    status = _command(["status", "--output", str(published_sample)], capsys)

    assert audit["status"] == "verified"
    assert audit["source_reconstruction_equal"] is True
    assert audit["observations_compared"] == 3
    assert audit["network_requests"] == 0
    assert status["status"] == "available"
    assert status["current"]["generation_id"] == audit["generation_id"]
    assert status["latest_job"] is None
    assert status["writer_lock_present"] is False
    assert pointer.read_bytes() == before
    assert not (published_sample / ".census-etl.lock").exists()


def test_cli_backup_restore_and_audit_preserve_values_and_existing_target(
    published_sample, tmp_path, capsys
):
    backup = tmp_path / "client backups ü" / "before update.zip"
    restored = tmp_path / "restored data ירושלים"
    receipt = _command(
        [
            "backup",
            "--output",
            str(published_sample),
            "--destination",
            str(backup),
        ],
        capsys,
    )
    inspected = _command(["inspect-backup", "--backup", str(backup)], capsys)
    assert inspected["backup_id"] == receipt["backup_id"]
    assert inspected["file_count"] == receipt["file_count"]
    recovery = _command(
        ["restore", "--backup", str(backup), "--destination", str(restored)], capsys
    )
    assert recovery["status"] == "restored"
    assert recovery["backup_id"] == receipt["backup_id"]
    audit = _command(["audit", "--output", str(restored)], capsys)
    assert audit["observations_compared"] == 3
    assert audit["source_reconstruction_equal"] is True
    for path in published_sample.rglob("*"):
        if path.is_file():
            assert (restored / path.relative_to(published_sample)).read_bytes() == (
                path.read_bytes()
            )
    pointer = restored / "analytics" / "current.json"
    previous = pointer.read_bytes()
    assert (
        cli.main(["restore", "--backup", str(backup), "--destination", str(restored)])
        == 2
    )
    rejected = capsys.readouterr()
    assert "already exists" in rejected.err
    assert pointer.read_bytes() == previous


@pytest.mark.parametrize("exit_code", [0, 2])
def test_live_helper_forwards_literal_prompted_paths_and_cli_exit_status(
    tmp_path, monkeypatch, exit_code
):
    helper = _load_live_helper()
    selection = tmp_path / "client config ü & $(false).toml"
    output = tmp_path / "live acceptance ירושלים"
    calls = []
    monkeypatch.setattr("builtins.input", lambda prompt: str(selection))

    def capture(arguments):
        calls.append(arguments)
        return exit_code

    monkeypatch.setattr(cli, "main", capture)
    assert helper.main(["--output", str(output)]) == exit_code
    assert calls == [
        [
            "accept",
            "--config",
            str(selection.resolve()),
            "--output",
            str(output.resolve()),
            "--live",
            "--prompt-key",
        ]
    ]
    assert not selection.exists()
    assert not output.exists()


def test_live_helper_interrupt_does_not_begin_acceptance(monkeypatch, capsys):
    helper = _load_live_helper()

    def interrupted(prompt):
        raise EOFError

    def forbidden(arguments):
        raise AssertionError("Interrupted selection must not start acceptance.")

    monkeypatch.setattr("builtins.input", interrupted)
    monkeypatch.setattr(cli, "main", forbidden)
    assert helper.main([]) == 130
    assert "stopped" in capsys.readouterr().err


@pytest.mark.skipif(
    os.name == "nt", reason="This test executes the POSIX shell helper."
)
@pytest.mark.parametrize("exit_code", [0, 23])
def test_posix_job_wrapper_preserves_paths_working_directory_and_exit_status(
    tmp_path, exit_code
):
    project = tmp_path / "Census project ü & special"
    deployment = project / "deployment"
    deployment.mkdir(parents=True)
    shutil.copy2(PROJECT_ROOT / "deployment" / "run-job.sh", deployment)
    executable = project / ".venv" / "bin" / "python"
    executable.parent.mkdir(parents=True)
    probe = (
        "import json, os, sys; "
        "print(json.dumps({'arguments': sys.argv[1:], 'cwd': os.getcwd()})); "
        f"raise SystemExit({exit_code})"
    )
    executable.write_text(
        f'#!/bin/sh\nexec {shlex.quote(sys.executable)} -c {shlex.quote(probe)} "$@"\n',
        encoding="utf-8",
    )
    executable.chmod(0o700)
    config = project / "configuration ירושלים $(false).toml"
    result = subprocess.run(
        ["sh", str(deployment / "run-job.sh"), str(config), "--refresh"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == exit_code
    assert result.stderr == ""
    captured = json.loads(result.stdout)
    assert captured["cwd"] == str(project)
    assert captured["arguments"] == [
        "-m",
        "census_etl",
        "job",
        "--config",
        str(config),
        "--refresh",
    ]
