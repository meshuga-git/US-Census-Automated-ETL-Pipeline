"""Exercise verified backups, safe restoration, and failed-publication recovery."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import stat
import zipfile
from functools import partial
from pathlib import Path

import pytest

import census_etl.backup as backup_module
from census_etl.backup import backup_output, inspect_backup, restore_backup
from census_etl.config import load_config
from census_etl.demo import FixtureClient, demo_config
from census_etl.errors import ArchiveError, CensusETLError, ValidationError
from census_etl.files import output_lock
from census_etl.m2_demo import run_demo_etl, run_sample
from census_etl.pipeline import Pipeline, verify_archive
from census_etl.warehouse import Warehouse


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def blocked(*args, **kwargs):
        pytest.fail("Backup and restoration must remain offline.")

    monkeypatch.setattr(socket, "create_connection", blocked)


@pytest.fixture(scope="module")
def official_source(tmp_path_factory):
    output = tmp_path_factory.mktemp("backup-official-source") / "output"
    run_sample(output)
    return output


def _tree(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file() and path.name != ".census-etl.lock"
    }


def _document(payload: dict[str, bytes], **changes) -> dict:
    records = [
        {
            "path": path,
            "byte_count": len(body),
            "sha256": hashlib.sha256(body).hexdigest(),
        }
        for path, body in payload.items()
    ]
    return {
        "kind": "census-etl-backup",
        "backup_schema_version": 1,
        "backup_id": "a" * 32,
        "evidence_type": "synthetic",
        "current_generation_id": None,
        "file_count": len(records),
        "total_bytes": sum(item["byte_count"] for item in records),
        "files": records,
        **changes,
    }


def _zip(
    path: Path, payload: dict[str, bytes] | None = None, *, document=None, extra=None
) -> Path:
    payload = payload or {
        ".census-etl-archive.json": b'{"schema_version":1,"evidence_type":"synthetic"}',
        "data.txt": b"Census test payload\n",
    }
    if document is None:
        document = _document(payload)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, body in payload.items():
            archive.writestr("data/" + name, body)
        archive.writestr("BACKUP-MANIFEST.json", json.dumps(document))
        for name, body in extra or []:
            archive.writestr(name, body)
    return path


def test_official_backup_restore_preserves_every_file_and_is_portable(
    official_source, tmp_path
):
    before = _tree(official_source)
    destination = tmp_path / "Backup אב 🏙.zip"
    receipt = backup_output(official_source, destination)
    assert receipt["status"] == "created"
    assert receipt["evidence_type"] == "live"
    assert receipt["analytical_integrity"]["row_count"] == 3
    assert (
        receipt["backup_sha256"] == hashlib.sha256(destination.read_bytes()).hexdigest()
    )
    inspection = inspect_backup(destination)
    assert inspection["status"] == "verified"
    assert inspection["file_count"] == len(before)
    assert inspection["total_bytes"] == sum(len(body) for body in before.values())
    assert all(
        item["path"] != ".census-etl.lock" for item in inspection["manifest"]["files"]
    )

    restored = tmp_path / "Restored output אב 🏙"
    result = restore_backup(destination, restored)
    assert result["status"] == "restored"
    assert result["backup_id"] == receipt["backup_id"]
    assert result["current_generation_id"] == receipt["current_generation_id"]
    assert result["analytical_integrity"]["formats_equal"]
    assert _tree(restored) == before == _tree(official_source)
    assert Warehouse(restored).query("SELECT count(*) FROM observations")["rows"] == [
        [3]
    ]
    assert not list(tmp_path.glob(".census-*"))


def test_synthetic_history_failed_runs_and_user_job_files_survive_restore(tmp_path):
    output = tmp_path / "synthetic"
    run_demo_etl(output)
    (output / "jobs").mkdir()
    (output / "jobs" / "job.json").write_text('{"status":"failed","reason":"test"}')
    receipt = backup_output(output, tmp_path / "synthetic.zip")
    restored = tmp_path / "restored"
    restore_backup(tmp_path / "synthetic.zip", restored)
    assert receipt["evidence_type"] == "synthetic"
    assert _tree(output) == _tree(restored)
    assert len(list((restored / "analytics/generations").iterdir())) == 2
    assert Warehouse(restored).query("SELECT count(*) FROM observation_history")[
        "rows"
    ] == [[48]]
    assert any(
        json.loads(p.read_bytes())["status"] == "failed"
        for p in (restored / "runs").glob("*.json")
    )
    assert (restored / ".synthetic-demo").exists()


def test_raw_only_complete_or_failed_acquisition_can_be_restored(tmp_path):
    output = tmp_path / "raw-only"
    configuration = tmp_path / "config.toml"
    configuration.write_text(demo_config(output))
    settings = load_config(configuration)
    result = Pipeline(
        settings, FixtureClient(fail_data=True), evidence_type="synthetic"
    ).run()
    assert result["status"] == "failed"
    receipt = backup_output(output, tmp_path / "raw.zip")
    assert receipt["current_generation_id"] is None
    assert receipt["analytical_integrity"] is None
    restored = restore_backup(tmp_path / "raw.zip", tmp_path / "restored")
    assert restored["analytical_integrity"] is None
    assert verify_archive(tmp_path / "restored")["status"] == "verified"


def test_backup_requires_census_output_marker(tmp_path):
    unrelated = tmp_path / "unrelated"
    unrelated.mkdir()
    (unrelated / "private.txt").write_text("Unrelated file")
    with pytest.raises(ArchiveError, match="archive marker"):
        backup_output(unrelated, tmp_path / "unrelated.zip")
    assert not (tmp_path / "unrelated.zip").exists()


@pytest.mark.parametrize("kind", ["file", "directory"])
def test_existing_backup_destination_is_not_changed(official_source, tmp_path, kind):
    destination = tmp_path / "existing.zip"
    if kind == "file":
        destination.write_bytes(b"existing backup")
    else:
        destination.mkdir()
        (destination / "keep.txt").write_bytes(b"existing directory")
    with pytest.raises(ArchiveError, match="already exists"):
        backup_output(official_source, destination)
    assert (
        destination.read_bytes() == b"existing backup"
        if kind == "file"
        else (destination / "keep.txt").read_bytes() == b"existing directory"
    )


@pytest.mark.parametrize("kind", ["empty_directory", "populated_directory", "file"])
def test_restore_never_accepts_an_existing_destination(tmp_path, kind):
    source = _zip(tmp_path / "source.zip")
    destination = tmp_path / "existing"
    if kind == "file":
        destination.write_bytes(b"keep")
    else:
        destination.mkdir()
        if kind == "populated_directory":
            (destination / "keep.txt").write_bytes(b"keep")
    with pytest.raises(ArchiveError, match="already exists"):
        restore_backup(source, destination)
    assert destination.exists()
    if kind == "file":
        assert destination.read_bytes() == b"keep"
    elif kind == "populated_directory":
        assert (destination / "keep.txt").read_bytes() == b"keep"


def test_backup_inside_source_tree_is_rejected_before_creating_parents(official_source):
    destination = official_source / "nested" / "snapshot.zip"
    with pytest.raises(ValidationError, match="outside"):
        backup_output(official_source, destination)
    assert not destination.parent.exists()


def test_active_output_writer_prevents_backup(official_source, tmp_path):
    with output_lock(official_source):
        with pytest.raises(ArchiveError, match="locked"):
            backup_output(official_source, tmp_path / "snapshot.zip")
    assert not (tmp_path / "snapshot.zip").exists()
    assert not list(tmp_path.glob(".census-*"))


@pytest.mark.parametrize(
    "location",
    [
        "source_file",
        "source_directory",
        "source_parent",
        "destination_parent",
        "backup_input",
    ],
)
def test_symlinks_are_rejected_without_following_them(
    official_source, tmp_path, location
):
    if not hasattr(os, "symlink"):
        pytest.skip("Symbolic links unavailable")
    source = tmp_path / "source"
    shutil.copytree(official_source, source)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_bytes(b"untouched")
    try:
        if location == "source_file":
            (source / "linked").symlink_to(outside / "keep")
            action = partial(backup_output, source, tmp_path / "snapshot.zip")
        elif location == "source_directory":
            (source / "linked").symlink_to(outside, target_is_directory=True)
            action = partial(backup_output, source, tmp_path / "snapshot.zip")
        elif location == "source_parent":
            link = tmp_path / "linked"
            link.symlink_to(source, target_is_directory=True)
            action = partial(backup_output, link, tmp_path / "snapshot.zip")
        elif location == "destination_parent":
            link = tmp_path / "linked"
            link.symlink_to(outside, target_is_directory=True)
            action = partial(backup_output, source, link / "snapshot.zip")
        else:
            backup = _zip(outside / "source.zip")
            link = tmp_path / "linked.zip"
            link.symlink_to(backup)
            action = partial(inspect_backup, link)
    except OSError:
        pytest.skip("Symbolic link creation requires unavailable platform privileges")
    with pytest.raises(ValidationError, match="links|reparse"):
        action()
    assert (outside / "keep").read_bytes() == b"untouched"
    assert not (outside / "snapshot.zip").exists()


def test_backup_rejects_special_files(official_source, tmp_path):
    if not hasattr(os, "mkfifo"):
        pytest.skip("FIFO entries unavailable on this platform")
    source = tmp_path / "source"
    shutil.copytree(official_source, source)
    os.mkfifo(source / "pipe")
    with pytest.raises(ValidationError, match="regular files"):
        backup_output(source, tmp_path / "snapshot.zip")


@pytest.mark.parametrize("limit", [0, -1, True, 1.5, "1000"])
@pytest.mark.parametrize("operation", ["inspect", "restore", "backup"])
def test_byte_bound_must_be_a_positive_integer(
    official_source, tmp_path, limit, operation
):
    source = _zip(tmp_path / "source.zip")
    with pytest.raises(ValidationError, match="positive integer"):
        if operation == "inspect":
            inspect_backup(source, max_bytes=limit)
        elif operation == "restore":
            restore_backup(source, tmp_path / "restored", max_bytes=limit)
        else:
            backup_output(official_source, tmp_path / "snapshot.zip", max_bytes=limit)


def test_byte_limits_prevent_backup_and_restore_publication(official_source, tmp_path):
    with pytest.raises(ValidationError, match="limit"):
        backup_output(official_source, tmp_path / "snapshot.zip", max_bytes=10)
    source = _zip(tmp_path / "source.zip")
    with pytest.raises(ValidationError, match="limit"):
        restore_backup(source, tmp_path / "restored", max_bytes=1)
    assert not (tmp_path / "snapshot.zip").exists()
    assert not (tmp_path / "restored").exists()
    assert not list(tmp_path.glob(".census-*"))


def test_file_count_limit_is_enforced(official_source, tmp_path, monkeypatch):
    monkeypatch.setattr(backup_module, "MAX_FILES", 1)
    with pytest.raises(ValidationError, match="limit"):
        backup_output(official_source, tmp_path / "snapshot.zip")
    source = _zip(tmp_path / "source.zip")
    with pytest.raises(ValidationError, match="too many"):
        inspect_backup(source)


@pytest.mark.parametrize(
    "name",
    [
        "../outside",
        "/absolute",
        "C:/outside",
        "a\\outside",
        "a//b",
        "a/./b",
        "a/../b",
        "CON.txt",
        "x/NUL",
        "COM1.data",
        "x/LPT9",
        "name.",
        "name ",
        "x:stream",
        "bad?file",
        "a\x01b",
        ".census-etl.lock",
    ],
)
def test_unsafe_payload_paths_never_escape_restoration(tmp_path, name):
    payload = {".census-etl-archive.json": b"{}", name: b"unsafe"}
    source = _zip(tmp_path / "source.zip", payload)
    with pytest.raises(CensusETLError):
        restore_backup(source, tmp_path / "restored")
    assert not (tmp_path / "restored").exists()
    assert not (tmp_path / "outside").exists()
    assert not list(tmp_path.glob(".census-*"))


@pytest.mark.parametrize(
    "names",
    [
        ("Case.txt", "case.txt"),
        ("One/a.txt", "one/b.txt"),
        ("café/a", "café/b"),
        ("folder", "folder/file"),
    ],
)
def test_case_unicode_and_file_directory_collisions_are_rejected(tmp_path, names):
    payload = {".census-etl-archive.json": b"{}", **{name: b"value" for name in names}}
    source = _zip(tmp_path / "source.zip", payload)
    with pytest.raises(ValidationError, match="collid|collis|directory"):
        inspect_backup(source)


def test_duplicate_zip_member_is_rejected(tmp_path):
    with pytest.warns(UserWarning, match="Duplicate"):
        source = _zip(tmp_path / "source.zip", extra=[("data/data.txt", b"different")])
    with pytest.raises(ValidationError, match="duplicate"):
        inspect_backup(source)


@pytest.mark.parametrize(
    "extra",
    [[("unexpected.txt", b"x")], [("data/unlisted.txt", b"x")], [("folder/", b"")]],
)
def test_unexpected_entries_are_rejected(tmp_path, extra):
    source = _zip(tmp_path / "source.zip", extra=extra)
    with pytest.raises(ValidationError):
        inspect_backup(source)


def test_missing_declared_entry_is_rejected(tmp_path):
    actual = {".census-etl-archive.json": b"{}"}
    document = _document({**actual, "missing.txt": b"missing"})
    source = _zip(tmp_path / "source.zip", actual, document=document)
    with pytest.raises(ValidationError, match="match exactly"):
        inspect_backup(source)


@pytest.mark.parametrize(
    "mutation",
    [
        "hash",
        "size",
        "total",
        "count",
        "version",
        "bool_version",
        "bool_size",
        "missing_marker",
        "unknown_fields",
        "nonlist",
        "bad_generation_id",
    ],
)
def test_malformed_manifest_or_hash_mismatch_is_rejected(tmp_path, mutation):
    payload = {".census-etl-archive.json": b"{}", "data.txt": b"payload"}
    document = _document(payload)
    if mutation == "hash":
        document["files"][1]["sha256"] = "0" * 64
    elif mutation == "size":
        document["files"][1]["byte_count"] += 1
        document["total_bytes"] += 1
    elif mutation == "total":
        document["total_bytes"] = 1
    elif mutation == "count":
        document["file_count"] += 1
    elif mutation == "version":
        document["backup_schema_version"] = 2
    elif mutation == "bool_version":
        document["backup_schema_version"] = True
    elif mutation == "bool_size":
        document["files"][1]["byte_count"] = True
    elif mutation == "missing_marker":
        document = _document({"data.txt": b"payload"})
    elif mutation == "unknown_fields":
        document["files"][1]["link_target"] = "/outside"
    elif mutation == "bad_generation_id":
        document["current_generation_id"] = "../../outside"
    else:
        document["files"] = {}
    source = _zip(tmp_path / "source.zip", payload, document=document)
    with pytest.raises(CensusETLError):
        restore_backup(source, tmp_path / "restored")
    assert not (tmp_path / "restored").exists()
    assert not list(tmp_path.glob(".census-*"))


def test_symbolic_link_zip_metadata_is_rejected(tmp_path):
    source = _zip(tmp_path / "source.zip")
    with zipfile.ZipFile(source, "a") as archive:
        item = zipfile.ZipInfo("data/link")
        item.create_system = 3
        item.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(item, "../../outside")
    with pytest.raises(ValidationError, match="links"):
        inspect_backup(source)


def test_nul_filename_truncation_is_rejected(tmp_path):
    source = _zip(tmp_path / "source.zip")
    body = source.read_bytes().replace(b"data/data.txt", b"data/d\x00ta.txt")
    source.write_bytes(body)
    with pytest.raises(ValidationError, match="invalid"):
        inspect_backup(source)


@pytest.mark.parametrize("body", [b"not a ZIP", b"PK\x03\x04truncated", b""])
def test_corrupt_or_truncated_zip_never_publishes(tmp_path, body):
    source = tmp_path / "source.zip"
    source.write_bytes(body)
    with pytest.raises(CensusETLError):
        restore_backup(source, tmp_path / "restored")
    assert not (tmp_path / "restored").exists()


@pytest.mark.parametrize("operation", ["inspect", "restore"])
def test_invalid_deflate_stream_fails_with_an_actionable_error(tmp_path, operation):
    source = _zip(tmp_path / "source.zip")
    with zipfile.ZipFile(source) as archive:
        offset = archive.getinfo("data/data.txt").header_offset
    body = bytearray(source.read_bytes())
    name_length = int.from_bytes(body[offset + 26 : offset + 28], "little")
    extra_length = int.from_bytes(body[offset + 28 : offset + 30], "little")
    start = offset + 30 + name_length + extra_length
    body[start] = 7  # BTYPE=3 is a reserved, invalid DEFLATE block type.
    source.write_bytes(body)
    with pytest.raises(ArchiveError, match="corrupt"):
        if operation == "inspect":
            inspect_backup(source)
        else:
            restore_backup(source, tmp_path / "restored")
    assert not (tmp_path / "restored").exists()
    assert not list(tmp_path.glob(".census-*"))


def test_inspection_is_read_only_and_does_not_claim_semantic_restore_validity(tmp_path):
    source = _zip(tmp_path / "source.zip")
    before = _tree(tmp_path)
    assert inspect_backup(source)["status"] == "verified"
    assert _tree(tmp_path) == before
    with pytest.raises(ArchiveError, match="raw retrieval"):
        restore_backup(source, tmp_path / "restored")
    assert not (tmp_path / "restored").exists()


def test_corrupt_raw_source_prevents_backup(official_source, tmp_path):
    output = tmp_path / "copy"
    shutil.copytree(official_source, output)
    path = next((output / "raw/objects").rglob("*.bin"))
    path.write_bytes(path.read_bytes() + b"corruption")
    with pytest.raises(ArchiveError):
        backup_output(output, tmp_path / "snapshot.zip")
    assert not (tmp_path / "snapshot.zip").exists()
    assert not list(tmp_path.glob(".census-*"))


def test_corrupt_current_export_prevents_backup(official_source, tmp_path):
    output = tmp_path / "copy"
    shutil.copytree(official_source, output)
    current = Warehouse(output).current()
    Path(current["files"]["csv"]).write_bytes(b"corruption")
    with pytest.raises(ArchiveError, match="integrity"):
        backup_output(output, tmp_path / "snapshot.zip")
    assert not (tmp_path / "snapshot.zip").exists()


def test_backup_publication_race_preserves_competing_file(
    official_source, tmp_path, monkeypatch
):
    destination = tmp_path / "snapshot.zip"
    link = os.link

    def competing_publication(source, target):
        Path(target).write_bytes(b"competing backup")
        return link(source, target)

    monkeypatch.setattr(backup_module.os, "link", competing_publication)
    with pytest.raises(ArchiveError, match="already exists"):
        backup_output(official_source, destination)
    assert destination.read_bytes() == b"competing backup"
    assert not list(tmp_path.glob(".census-*"))


def test_unsupported_hard_links_leave_no_backup_file(
    official_source, tmp_path, monkeypatch
):
    def unsupported(*args, **kwargs):
        raise OSError("Filesystem does not support hard links")

    monkeypatch.setattr(backup_module.os, "link", unsupported)
    with pytest.raises(ArchiveError, match="hard links"):
        backup_output(official_source, tmp_path / "snapshot.zip")
    assert not (tmp_path / "snapshot.zip").exists()
    assert not list(tmp_path.glob(".census-*"))


def test_restore_destination_appearing_during_validation_is_preserved(
    official_source, tmp_path, monkeypatch
):
    backup_output(official_source, tmp_path / "snapshot.zip")
    destination = tmp_path / "restored"
    original = backup_module._verify_output

    def verify_then_compete(root):
        result = original(root)
        destination.mkdir()
        (destination / "keep.txt").write_bytes(b"another actor")
        return result

    monkeypatch.setattr(backup_module, "_verify_output", verify_then_compete)
    with pytest.raises(ArchiveError, match="appeared"):
        restore_backup(tmp_path / "snapshot.zip", destination)
    assert _tree(destination) == {"keep.txt": b"another actor"}
    assert not list(tmp_path.glob(".census-*"))


@pytest.mark.parametrize(
    "failure", [OSError("simulated rename failure"), KeyboardInterrupt()]
)
def test_failed_restore_publication_removes_only_staging(
    official_source, tmp_path, monkeypatch, failure
):
    backup_output(official_source, tmp_path / "snapshot.zip")

    def fail(*args, **kwargs):
        raise failure

    monkeypatch.setattr(backup_module.os, "rename", fail)
    expected = (
        KeyboardInterrupt if isinstance(failure, KeyboardInterrupt) else ArchiveError
    )
    with pytest.raises(expected):
        restore_backup(tmp_path / "snapshot.zip", tmp_path / "restored")
    assert not (tmp_path / "restored").exists()
    assert not list(tmp_path.glob(".census-*"))
    assert inspect_backup(tmp_path / "snapshot.zip")["status"] == "verified"


def test_interrupted_backup_does_not_publish_or_leave_owned_locks(
    official_source, tmp_path, monkeypatch
):
    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(backup_module, "_read_backup", interrupt)
    with pytest.raises(KeyboardInterrupt):
        backup_output(official_source, tmp_path / "snapshot.zip")
    assert not (tmp_path / "snapshot.zip").exists()
    assert not list(tmp_path.glob(".census-*"))
    assert not (official_source / ".census-etl.lock").exists()


def test_cleanup_keeps_a_competing_replacement(tmp_path):
    path = tmp_path / "owned"
    path.write_bytes(b"owned")
    identity = backup_module._identity(path)
    path.rename(tmp_path / "original-moved")
    path.write_bytes(b"replacement")
    backup_module._remove_owned(path, identity)
    assert path.read_bytes() == b"replacement"
    directory = tmp_path / "owned-dir"
    directory.mkdir()
    identity = backup_module._identity(directory)
    directory.rename(tmp_path / "original-dir-moved")
    directory.mkdir()
    (directory / "keep").write_bytes(b"replacement")
    backup_module._remove_owned(directory, identity, directory=True)
    assert (directory / "keep").read_bytes() == b"replacement"


@pytest.mark.parametrize("failure", [OSError("disk full"), KeyboardInterrupt()])
def test_failure_while_writing_reservation_removes_owned_lock(
    official_source, tmp_path, monkeypatch, failure
):
    def fail(*args, **kwargs):
        raise failure

    monkeypatch.setattr(backup_module.json, "dump", fail)
    expected = (
        KeyboardInterrupt if isinstance(failure, KeyboardInterrupt) else ArchiveError
    )
    with pytest.raises(expected):
        backup_output(official_source, tmp_path / "snapshot.zip")
    assert not (tmp_path / "snapshot.zip").exists()
    assert not list(tmp_path.glob(".census-*"))
    assert not (official_source / ".census-etl.lock").exists()
