"""Trash on Android's shared storage: the volume's root, not /storage/emulated."""

import sys

import pytest

from xefm import trash

# Android's paths are POSIX paths; the code runs only there (and these tests
# on any POSIX host), never on Windows, where realpath gives C:\storage\...
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Android paths are POSIX")


def test_the_volume_of_a_shared_storage_path():
    v = trash._android_volume
    assert v("/storage/emulated/0/Pictures/beach.jpg") == "/storage/emulated/0"
    assert v("/storage/emulated/10/Download/a") == "/storage/emulated/10"
    assert v("/storage/1234-ABCD/DCIM/x.jpg") == "/storage/1234-ABCD"
    assert v("/data/user/0/app/files/a") is None


def test_on_android_the_mount_point_is_the_volume(monkeypatch):
    monkeypatch.setattr(trash.sys, "platform", "android")
    assert trash._mount_point("/storage/emulated/0/Pictures/beach.jpg") == "/storage/emulated/0"
