"""A copy whose data arrived is a copy even when its metadata cannot follow
(Android's shared storage answers xattr calls with ENOTCONN, #1059)."""

import errno
import shutil

from xefm import file_operations
from xefm.path import Path


def _refuse(*_args, **_kwargs):
    raise OSError(errno.ENOTCONN, "Transport endpoint is not connected")


def test_copy_metadata_logs_instead_of_raising(tmp_path, monkeypatch):
    src, dest = tmp_path / "a.txt", tmp_path / "b.txt"
    src.write_text("x")
    dest.write_text("x")
    monkeypatch.setattr(shutil, "copystat", _refuse)
    file_operations.copy_metadata(src, dest)      # no exception


def test_a_local_copy_survives_a_metadata_refusal(tmp_path, monkeypatch):
    src, dest = tmp_path / "a.txt", tmp_path / "sub" / "b.txt"
    src.write_text("hello")
    monkeypatch.setattr(shutil, "copystat", _refuse)
    assert Path(str(src))._copy_to(Path(str(dest)))
    assert dest.read_text() == "hello"
