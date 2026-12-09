"""Shared storage on Android (#1155): without All files access an empty pane
there says why, a tap on it explains and offers the setting, and the panes
read their folders again once access is given."""

import os
import tempfile

import pytest
from puikit import Panel
from puikit.backends.memory_backend import MemoryBackend

from xefm import android_storage
from xefm.app import XeFMApp
from xefm.file_list_manager import FileListManager
from xefm.file_pane import FilePane
from xefm.path import Path


class _Config:
    SHOW_HIDDEN_FILES = True
    DATE_FORMAT = "short"
    SEPARATE_EXTENSIONS = True
    MAX_EXTENSION_LENGTH = 5
    DEFAULT_SORT_MODE = "filename"


def test_shared_storage_is_told_by_its_path():
    assert android_storage.is_shared("/storage/emulated/0/Download")
    assert android_storage.is_shared("/storage/1234-ABCD")
    assert android_storage.is_shared("/sdcard")
    assert android_storage.is_shared("/sdcard/DCIM")
    assert not android_storage.is_shared("/data/user/0/dev.xefm.pocket/files")
    assert not android_storage.is_shared("/sdcardx")
    assert not android_storage.is_shared("/storagex/a")


def test_off_android_the_question_is_not_asked():
    assert android_storage.all_files_access() is None


def test_an_empty_pane_says_what_the_app_knows_instead_of_empty():
    tmp = os.path.realpath(tempfile.mkdtemp())
    flm = FileListManager(_Config())
    data = {"path": Path(tmp), "focused_index": 0, "selected_files": set(),
            "filter_pattern": "", "sort_mode": "filename", "sort_reverse": False,
            "layout": None}
    flm.apply_listing(data, flm.compute_listing(Path(tmp)))
    asked = []

    def notice(path):
        asked.append(path)
        return "No access - tap to allow"

    view = FilePane(data, config=_Config(), empty_notice=notice)
    drawn = []
    view._draw_message = lambda ctx, msg, *a: drawn.append(msg)
    panel = Panel(MemoryBackend(width=60, height=12))
    panel.add(view, x=0, y=0, w=60, h=12)
    panel.render()
    assert asked == [tmp]
    assert drawn == ["No access - tap to allow"]
    view.empty_notice = lambda path: None
    drawn.clear()
    panel = Panel(MemoryBackend(width=60, height=12))
    panel.add(view, x=0, y=0, w=60, h=12)
    panel.render()
    assert drawn == ["(empty)"]
    os.rmdir(tmp)


class _App:
    """The parts of XeFMApp the storage check reaches."""
    _STORAGE_RECHECK = XeFMApp._STORAGE_RECHECK

    def __init__(self):
        self.later, self.explained, self.relisted = [], 0, 0
        self.panel = self

    def call_later(self, delay, fn):
        self.later.append((delay, fn))

    def render(self):
        pass

    def _explain_storage_access(self):
        self.explained += 1

    def _relist_both(self):
        self.relisted += 1

    _check_storage_access = XeFMApp._check_storage_access
    _storage_notice = XeFMApp._storage_notice


@pytest.fixture
def access(monkeypatch):
    state = {"value": False}
    monkeypatch.setattr(android_storage, "all_files_access", lambda: state["value"])
    return state


def test_without_access_launch_explains_and_keeps_watching(access):
    app = _App()
    assert app._check_storage_access(at_launch=True) is True
    assert app.explained == 1
    assert len(app.later) == 1
    assert app._storage_notice("/storage/emulated/0/Download")
    assert app._storage_notice("/data/user/0/dev.xefm.pocket/files") is None
    # Still refused: look again later, without a second dialog.
    app.later.pop()[1]()
    assert app.explained == 1 and len(app.later) == 1 and app.relisted == 0
    # Given in the setting: the panes read again, and the watch ends.
    access["value"] = True
    app.later.pop()[1]()
    assert app.relisted == 1 and app.later == []
    assert app._storage_notice("/storage/emulated/0/Download") is None


def test_with_access_or_off_android_nothing_happens(access):
    for value in (True, None):
        access["value"] = value
        app = _App()
        assert app._check_storage_access(at_launch=True) is False
        assert app.explained == 0 and app.later == [] and app.relisted == 0
        assert app._storage_notice("/storage/emulated/0") is None
