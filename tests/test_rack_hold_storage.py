"""R2. Distinguish an unsent refusal from an entry that needs physical review."""

import errno
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from RackTransfer import RackHold


def hold(tmp_path):
    return RackHold(SimpleNamespace(metadata_root=tmp_path))


HEAD = SimpleNamespace(printer_head_id="Water-1")


@pytest.mark.parametrize("where", ["create", "sync"])
def test_unsent_storage_failure_never_creates_an_irrecoverable_hold(tmp_path, monkeypatch, where):
    h = hold(tmp_path)
    with monkeypatch.context() as override:
        def full(*args, **kwargs):
            raise OSError(errno.ENOSPC, "test full disk")

        if where == "create":
            override.setattr(Path, "open", full)
        else:
            override.setattr(os, "fsync", full)
        with pytest.raises(OSError):
            h.reserve(0, HEAD, 17)
    assert h.token is None and not h.path.exists()
    assert hold(tmp_path).token is None
    h.reserve(0, HEAD, 19)  # a new request, never an automatic retry
    assert hold(tmp_path).token == h.token


def test_competing_creation_reads_winner_and_never_replaces_it(tmp_path):
    first, second = hold(tmp_path), hold(tmp_path)
    first.reserve(0, HEAD, 17)
    with pytest.raises(OSError):
        second.reserve(1, HEAD, 19)
    assert first.path.read_bytes() == second.token == first.token
    assert json.loads(second.token)["slot"] == 1


def test_directory_sync_failure_after_publication_keeps_review(tmp_path, monkeypatch):
    h = hold(tmp_path)
    with monkeypatch.context() as override:
        def fail():
            raise OSError(errno.EIO, "directory sync")
        override.setattr(h, "_sync_directory", fail)
        with pytest.raises(OSError):
            h.reserve(0, HEAD, 17)
    assert h.token and h.token == hold(tmp_path).token
    h.verify(h.token)
    with pytest.raises(ValueError):
        h.reserve(0, HEAD, 17)


@pytest.mark.parametrize("bad", [b"", b"{"])
def test_already_damaged_evidence_is_never_replaced(tmp_path, bad):
    path = tmp_path / "rack-transfer.pending"
    path.write_bytes(bad)
    with pytest.raises(ValueError):
        hold(tmp_path).reserve(0, HEAD, 17)
    assert path.read_bytes() == bad


def test_unreadable_prior_record_is_still_a_hold(tmp_path, monkeypatch):
    h = hold(tmp_path)
    h.reserve(0, HEAD, 17)

    def unavailable(*args):
        raise PermissionError("test unreadable")

    with monkeypatch.context() as override:
        override.setattr(Path, "read_bytes", unavailable)
        reopened = hold(tmp_path)
        assert reopened.token is not None
        with pytest.raises(ValueError):
            h.release(h.token)
    assert hold(tmp_path).token == h.token


def test_non_file_at_record_path_blocks_transfer(tmp_path):
    (tmp_path / "rack-transfer.pending").mkdir()
    with pytest.raises(ValueError):
        hold(tmp_path).reserve(0, HEAD, 17)


def test_posix_publication_order_and_failed_exclusive_link(tmp_path, monkeypatch):
    """Exercise both decisions with a deterministic link service on Windows."""
    calls = []
    h, loser = hold(tmp_path), hold(tmp_path)

    def link(stage, final):
        calls.append("link")
        assert final == h.path
        data = stage.read_bytes()
        assert json.loads(data)["head"] == HEAD.printer_head_id
        with final.open("xb") as f:
            f.write(data)

    def sync_dir():
        calls.append("dir")
        assert h.path.is_file() and not list(tmp_path.glob("*.tmp"))

    monkeypatch.setattr("RackTransfer.os", SimpleNamespace(
        name="posix", fsync=lambda fd: calls.append("file"), link=link))
    monkeypatch.setattr(h, "_sync_directory", sync_dir)
    h.reserve(0, HEAD, 17)
    assert calls == ["file", "link", "dir"]
    with pytest.raises(FileExistsError):
        loser.reserve(1, HEAD, 19)
    assert calls == ["file", "link", "dir", "file", "link"]
    assert loser.token == h.token == h.path.read_bytes()
    assert not list(tmp_path.glob("*.tmp"))
