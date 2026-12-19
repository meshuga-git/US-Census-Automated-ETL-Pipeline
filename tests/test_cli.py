"""Verify command-line behavior, interactive setup, and credential handling."""

from __future__ import annotations

import json
import socket

import pytest

from census_etl import cli
from census_etl.config import default_config, load_config
from census_etl.errors import AcquisitionError


@pytest.fixture(autouse=True)
def prevent_external_connections(monkeypatch):
    """Fail if a CLI unit test accidentally attempts a live connection."""

    def reject_connection(*args, **kwargs):
        raise AssertionError("CLI tests must not contact the network.")

    monkeypatch.setattr(socket, "create_connection", reject_connection)


@pytest.fixture
def configured_file(tmp_path):
    """Provide an isolated, valid configuration for CLI tests."""
    path = tmp_path / "config.toml"
    path.write_text(default_config(), encoding="utf-8")
    return path


def _answers(monkeypatch, values):
    """Replace interactive input with a finite sequence of user responses."""
    answers = iter(values)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))


def test_doctor_reports_runtime_without_revealing_key(monkeypatch, capsys):
    """Expose key presence without including its value in the health report."""
    secret = "private-census-key-do-not-print"
    monkeypatch.setenv("CENSUS_API_KEY", secret)

    assert cli.main(["doctor"]) == 0

    output = capsys.readouterr()
    report = json.loads(output.out)
    assert report["status"] == "ready"
    assert report["api_key_present"] is True
    assert report["primary_test_target"] == "Python 3.11"
    assert secret not in output.out + output.err


def test_init_defaults_creates_valid_configuration_without_prompt(
    tmp_path, monkeypatch, capsys
):
    """Provide a scriptable first-run path with no interactive input."""
    path = tmp_path / "new folder" / "config.toml"
    monkeypatch.setattr(
        "builtins.input", lambda prompt: pytest.fail("Unexpected prompt")
    )

    assert cli.main(["init", "--defaults", "--config", str(path)]) == 0

    assert load_config(path).datasets
    assert "Created" in capsys.readouterr().out


def test_init_preserves_an_existing_file(tmp_path, capsys):
    """Refuse to overwrite a configuration or any existing user file."""
    path = tmp_path / "config.toml"
    original = b"This is an existing file; keep every byte.\n"
    path.write_bytes(original)

    assert cli.main(["init", "--defaults", "--config", str(path)]) == 2

    assert path.read_bytes() == original
    assert "already exists" in capsys.readouterr().err


def test_init_interactively_preserves_quotes_unicode_and_fips(tmp_path, monkeypatch):
    """Create valid TOML from user labels, paths, years, and leading-zero codes."""
    path = tmp_path / "config.toml"
    _answers(
        monkeypatch,
        [
            'A "quoted" municipal project \u05d0',
            "archive with spaces",
            "acs/acs5",
            "2021-2023",
            "06:00562",
        ],
    )

    assert cli.main(["init", "--config", str(path)]) == 0

    settings = load_config(path)
    assert settings.project_name == 'A "quoted" municipal project \u05d0'
    assert settings.output_dir == tmp_path / "archive with spaces"
    assert settings.datasets[0].years == (2021, 2022, 2023)
    assert settings.geographies[0].state == "06"
    assert settings.geographies[0].code == "00562"


def test_init_supports_unicode_outside_basic_multilingual_plane(tmp_path, monkeypatch):
    """Keep valid Unicode labels and directory names valid in generated TOML."""
    path = tmp_path / "config.toml"
    _answers(monkeypatch, ["City 🏙", "output 🏙", "acs/acs5", "2023", "06:00562"])

    assert cli.main(["init", "--config", str(path)]) == 0

    assert load_config(path).project_name == "City 🏙"


@pytest.mark.parametrize("years", ["latest", "all", "2000,2010"])
def test_init_accepts_supported_release_selectors(tmp_path, monkeypatch, years):
    """Accept explicit years and dynamic selectors through the setup prompts."""
    path = tmp_path / "config.toml"
    _answers(monkeypatch, ["test", "output", "dec/sf1", years, "06:00562"])

    assert cli.main(["init", "--config", str(path)]) == 0

    assert load_config(path).datasets[0].years == (
        (2000, 2010) if "," in years else years
    )


@pytest.mark.parametrize("years", ["2024-2020", "1990-2102", "last year", "2023,2023"])
def test_init_rejects_invalid_years_without_leaving_config(
    tmp_path, monkeypatch, years
):
    """Leave no unusable configuration after invalid interactive year input."""
    path = tmp_path / "config.toml"
    _answers(monkeypatch, ["test", "output", "acs/acs5", years, "06:00562"])

    assert cli.main(["init", "--config", str(path)]) == 2

    assert not path.exists()


@pytest.mark.parametrize("locations", ["06/00562", "6:00562", "06:00562,06:00562"])
def test_init_rejects_invalid_locations_without_leaving_config(
    tmp_path, monkeypatch, locations
):
    """Prevent partially valid setup files after malformed geographic input."""
    path = tmp_path / "config.toml"
    _answers(monkeypatch, ["test", "output", "acs/acs5", "2023", locations])

    assert cli.main(["init", "--config", str(path)]) == 2

    assert not path.exists()


def test_init_rejects_unlisted_product(tmp_path, monkeypatch):
    """Keep interactive setup within the supported dataset adapters."""
    path = tmp_path / "config.toml"
    _answers(monkeypatch, ["test", "output", "unlisted/product"])

    assert cli.main(["init", "--config", str(path)]) == 2

    assert not path.exists()


def test_validate_is_offline_and_does_not_create_archive(configured_file, capsys):
    """Separate local configuration checks from acquisition work."""
    settings = load_config(configured_file)

    assert cli.main(["validate", "--config", str(configured_file)]) == 0

    assert json.loads(capsys.readouterr().out)["status"] == "valid"
    assert not settings.output_dir.exists()


def test_offline_demo_accepts_unicode_directory(tmp_path, capsys):
    """Exercise TOML generation and archive creation in a Unicode directory."""
    output_dir = tmp_path / "A synthetic demo 🏙"

    assert cli.main(["demo", "--output", str(output_dir)]) == 0

    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "passed"
    assert result["evidence_type"] == "synthetic"
    assert result["second_run_data_network_calls"] == 0
    assert (output_dir / "demo-result.json").is_file()


def test_missing_config_returns_an_actionable_error(tmp_path, capsys):
    """Report an expected input failure with exit status two."""
    assert cli.main(["validate", "--config", str(tmp_path / "missing.toml")]) == 2

    output = capsys.readouterr()
    assert "Cannot read configuration" in output.err
    assert "Traceback" not in output.err


def test_discover_passes_product_and_absolute_output(tmp_path, monkeypatch, capsys):
    """Expose only the release list while preserving discovery arguments."""
    captured = {}

    def fake_discover(output_dir, dataset):
        captured.update(output_dir=output_dir, dataset=dataset)
        return {"releases": [{"year": 2023, "dataset": "acs/acs5"}]}

    monkeypatch.setattr(cli, "discover", fake_discover)
    monkeypatch.chdir(tmp_path)

    assert cli.main(["discover", "--dataset", "acs/acs5", "--output", "archive"]) == 0

    assert captured == {"output_dir": tmp_path / "archive", "dataset": "acs/acs5"}
    assert json.loads(capsys.readouterr().out) == [
        {"year": 2023, "dataset": "acs/acs5"}
    ]


def test_unknown_command_has_usage_error(capsys):
    """Return argparse's documented usage error for an unknown command."""
    with pytest.raises(SystemExit) as result:
        cli.main(["unknown-command"])

    assert result.value.code == 2
    assert "usage:" in capsys.readouterr().err


def test_version_command_exits_successfully(capsys):
    """Expose the delivered package version without loading configuration."""
    with pytest.raises(SystemExit) as result:
        cli.main(["--version"])

    assert result.value.code == 0
    assert "CensusETL" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("error", "expected_code", "expected_text"),
    [
        (
            AcquisitionError("Expected acquisition failure"),
            2,
            "Expected acquisition failure",
        ),
        (
            OSError("private local details"),
            1,
            "A local file could not be read or written",
        ),
        (KeyboardInterrupt(), 130, "Stopped"),
        (EOFError(), 130, "Stopped"),
    ],
)
def test_command_failures_have_controlled_exit_status(
    monkeypatch, capsys, tmp_path, error, expected_code, expected_text
):
    """Convert expected failures and interruptions into stable CLI results."""

    def fail_demo(output_dir):
        raise error

    monkeypatch.setattr(cli, "run_demo", fail_demo)

    assert cli.main(["demo", "--output", str(tmp_path)]) == expected_code

    output = capsys.readouterr()
    assert expected_text in output.err
    assert "Traceback" not in output.err
    assert "private local details" not in output.err


def test_menu_recovers_from_an_unknown_choice_and_exits(monkeypatch, capsys):
    """Keep the interactive session usable after an unrecognized response."""
    _answers(monkeypatch, ["unexpected", "8", "0"])

    assert cli.main(["menu"]) == 0

    output = capsys.readouterr()
    assert "Choose a listed number" in output.out
    assert '"status": "ready"' in output.out


def test_menu_recovers_from_invalid_configuration(monkeypatch, capsys, tmp_path):
    """Continue the menu after a user-selected file cannot be opened."""
    _answers(monkeypatch, ["3", str(tmp_path / "missing.toml"), "0"])

    assert cli.main(["menu"]) == 0

    assert "Cannot read configuration" in capsys.readouterr().err


def _stub_pipeline(monkeypatch):
    """Capture command inputs without involving live transport or archive files."""
    captured = {}

    def fake_client(settings, key=None):
        captured["key"] = key
        return object()

    class StubPipeline:
        """Return a minimal successful result for interactive command tests."""

        def __init__(self, settings, client, refresh=False):
            captured["settings"] = settings
            captured["refresh"] = refresh

        def run(self, plan_only=False):
            captured["plan_only"] = plan_only
            return {
                "status": "planned" if plan_only else "complete",
                "mode": "plan" if plan_only else "fetch",
                "evidence_type": "test-stub",
                "run_id": "a-test-run",
                "results": [],
                "artifacts": [],
                "warnings": [],
                "errors": [],
            }

    monkeypatch.setattr(cli, "make_client", fake_client)
    monkeypatch.setattr(cli, "Pipeline", StubPipeline)
    return captured


def test_menu_uses_hidden_key_prompt_without_persisting_value(
    monkeypatch, capsys, configured_file
):
    """Pass a prompted credential to the client without printing or saving it."""
    secret = "prompted-private-key-do-not-save"
    prompts = []
    captured = _stub_pipeline(monkeypatch)
    monkeypatch.delenv("CENSUS_API_KEY", raising=False)

    def hidden_prompt(prompt):
        prompts.append(prompt)
        return secret

    monkeypatch.setattr(cli.getpass, "getpass", hidden_prompt)
    _answers(monkeypatch, ["6", str(configured_file), "yes", "0"])

    assert cli.main(["menu"]) == 0

    assert len(prompts) == 1
    assert "hidden" in prompts[0]
    assert captured["key"] == secret
    assert captured["refresh"] is True
    assert captured["plan_only"] is False
    output = capsys.readouterr()
    assert secret not in output.out + output.err
    assert secret not in configured_file.read_text(encoding="utf-8")


def test_menu_does_not_prompt_when_key_environment_is_set(monkeypatch, configured_file):
    """Respect a credential already provided through the configured environment."""
    _stub_pipeline(monkeypatch)
    monkeypatch.setenv("CENSUS_API_KEY", "already-configured")
    monkeypatch.setattr(
        cli.getpass, "getpass", lambda prompt: pytest.fail("Unexpected key prompt")
    )
    _answers(monkeypatch, ["6", str(configured_file), "no", "0"])

    assert cli.main(["menu"]) == 0


def test_plan_does_not_prompt_for_credentials(monkeypatch, configured_file):
    """Keep metadata-only planning independent of interactive authentication."""
    captured = _stub_pipeline(monkeypatch)
    monkeypatch.delenv("CENSUS_API_KEY", raising=False)
    monkeypatch.setattr(
        cli.getpass, "getpass", lambda prompt: pytest.fail("Unexpected key prompt")
    )

    assert cli.main(["plan", "--config", str(configured_file), "--refresh"]) == 0

    assert captured["plan_only"] is True
    assert captured["refresh"] is True
    assert captured["key"] is None


def test_fetch_prompt_key_flag_uses_hidden_input(monkeypatch, capsys, configured_file):
    """Support hidden credentials for scripted command selection."""
    captured = _stub_pipeline(monkeypatch)
    secret = "hidden-command-key"
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: secret)

    assert cli.main(["fetch", "--config", str(configured_file), "--prompt-key"]) == 0

    assert captured["key"] == secret
    output = capsys.readouterr()
    assert secret not in output.out + output.err
