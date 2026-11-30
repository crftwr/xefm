"""How XeFM tells one way of running from another (doc/dev/RUNTIME_AXES_SYSTEM.md):
in_terminal(), and the TEXT_EDITOR / TEXT_DIFF defaults chosen by what is
installed rather than by platform."""

import shutil

import pytest

from xefm import backend_detector, external_programs, user_api


@pytest.fixture
def installed(monkeypatch):
    """Pretend only these programs are on PATH."""
    found = set()
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: f"/bin/{name}" if name in found else None)
    return found


def _mode(monkeypatch, terminal):
    monkeypatch.setattr(external_programs, "in_terminal", lambda: terminal)


def test_in_terminal_is_the_opposite_of_is_desktop_mode(monkeypatch):
    monkeypatch.setattr(backend_detector, "_cached_backend", True)
    assert backend_detector.in_terminal() is False
    monkeypatch.setattr(backend_detector, "_cached_backend", False)
    assert backend_detector.in_terminal() is True
    assert user_api.in_terminal() is True


def test_the_terminal_edits_in_vim(monkeypatch, installed):
    _mode(monkeypatch, True)
    installed.update({"code", "micro"})
    assert external_programs.default_text_editor() == "vim"
    assert external_programs.default_text_diff() == "vimdiff"


def test_the_window_edits_in_vs_code_where_it_is(monkeypatch, installed):
    _mode(monkeypatch, False)
    installed.update({"code", "vim", "vimdiff"})
    assert external_programs.default_text_editor() == "code"
    assert external_programs.default_text_diff() == ["code", "--diff"]


def test_without_vs_code_a_terminal_editor_runs_in_a_session(monkeypatch, installed):
    """Android, or a desktop without VS Code's command: micro first (no modes;
    XeFM Pocket bundles it), then vim, then vi."""
    _mode(monkeypatch, False)
    installed.update({"vim", "micro", "vimdiff"})
    assert external_programs.default_text_editor() == {"command": "micro", "terminal": True}
    installed.discard("micro")
    assert external_programs.default_text_editor() == {"command": "vim", "terminal": True}
    assert external_programs.default_text_diff() == {"command": "vimdiff", "terminal": True}


def test_with_nothing_installed_code_is_named(monkeypatch, installed):
    """So the first Edit says what is missing, as before."""
    _mode(monkeypatch, False)
    assert external_programs.default_text_editor() == "code"
    assert external_programs.default_text_diff() == ["code", "--diff"]


def test_xefm_itself_no_longer_asks_is_desktop_mode():
    """XeFM asks in_terminal(), a capability, or for a program; is_desktop_mode
    is kept for config.py and extensions only (it is stable API)."""
    import pathlib
    root = pathlib.Path(external_programs.__file__).parent
    callers = [str(p.relative_to(root)) for p in root.rglob("*.py")
               if "is_desktop_mode()" in p.read_text(encoding="utf-8")
               and p.name not in ("backend_detector.py",)]
    assert callers == []
