"""What Android has no way to do is greyed in the menu and left out of the
help and the palette, instead of failing when chosen (#1155)."""

import sys

from xefm import app as app_module, open_with
from xefm.app import XeFMApp


def test_android_has_no_file_manager_to_reveal_in(monkeypatch):
    monkeypatch.setattr(sys, "platform", "android")
    assert app_module._has_os_file_manager() is False


def test_android_lists_no_os_apps_for_open_with(monkeypatch):
    monkeypatch.setattr(sys, "platform", "android")
    assert open_with.os_apps_available(True) is False
    assert open_with.os_apps_available(False) is False


def test_the_platforms_features_are_gated_like_the_menu(monkeypatch):
    gated = XeFMApp._BACKEND_GATED
    for name in ("reveal_in_os", "index_search", "connect_server"):
        assert name in gated
    monkeypatch.setattr(app_module, "_has_os_file_manager", lambda: False)
    monkeypatch.setattr(app_module, "_has_network_mount", lambda: False)
    monkeypatch.setattr(app_module.os_index, "engine", lambda: None)
    for name in ("reveal_in_os", "index_search", "connect_server"):
        assert gated[name](None) is False


def test_reveal_says_why_when_there_is_nothing_to_show_it_in(monkeypatch, tmp_path):
    target = tmp_path / "a.txt"
    target.write_text("x")
    monkeypatch.setattr(app_module, "_has_os_file_manager", lambda: False)
    ran = []
    monkeypatch.setattr(app_module.subprocess, "run", lambda *a, **k: ran.append(a))

    class _App:
        warned = []

        def _focused_entry(self):
            from xefm.path import Path
            return Path(str(target))

        def log_warning(self, text):
            self.warned.append(str(text))

    stub = _App()
    XeFMApp.reveal_in_os(stub)
    assert ran == []
    assert stub.warned and "a.txt" in stub.warned[0]
