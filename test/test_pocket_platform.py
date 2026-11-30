"""XeFM on a platform with its own services (Android, XeFM Pocket): jobs keep
the app alive out of sight and announce their end; files open and edit in the
platform's apps."""

import os
import platform
from types import SimpleNamespace

import pytest



@pytest.fixture
def app(tmp_path):
    from puikit.backends import create_backend
    from xefm import app as xefm_app
    from xefm.state_manager import XeFMStateManager
    root = os.path.realpath(str(tmp_path))
    backend = create_backend("memory")
    backend.open()
    a = xefm_app.XeFMApp(backend, root, root, left_provided=True, right_provided=True,
                         state_manager=XeFMStateManager(db_path=os.path.join(root, "state.db")))
    a.file_monitor.stop_monitoring()
    a.file_monitor.enabled = False
    a._settle_listings()
    yield a
    backend.close()


def test_a_job_keeps_the_app_alive_and_announces_its_end_while_hidden(app, monkeypatch):
    calls = []
    backend = app.backend
    monkeypatch.setattr(backend, "begin_background_work",
                        lambda label="": calls.append(("begin", label)) or 7, raising=False)
    monkeypatch.setattr(backend, "end_background_work",
                        lambda token: calls.append(("end", token)), raising=False)
    monkeypatch.setattr(backend, "post_notification",
                        lambda title, text="", on_click=None: calls.append(("notify", title, text)),
                        raising=False)
    from xefm.task import TaskStatus
    task = SimpleNamespace(id=1, title="Copying… ", status=TaskStatus.DONE)
    app._on_task_event("started", task)
    backend.hide_main_window()
    app._on_task_event("finished", task)
    assert calls == [("begin", "Copying"), ("end", 7), ("notify", "Copying", "Done")]


def test_no_notification_while_the_window_shows(app, monkeypatch):
    posted = []
    monkeypatch.setattr(app.backend, "post_notification",
                        lambda *a, **k: posted.append(a), raising=False)
    task = SimpleNamespace(id=2, title="Copying", status=None)
    app._on_task_event("started", task)
    app._on_task_event("finished", task)
    assert posted == []


def test_without_xdg_open_files_open_through_the_backend(app, monkeypatch, tmp_path):
    """Android has no xdg-open: the backend's open_url hands the file to
    another app. So does a Linux server, whose terminal backend copies the
    path instead."""
    import shutil
    opened = []
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    real_which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: None if name == "xdg-open" else real_which(name, *a, **k))
    monkeypatch.setattr(app.panel, "open_url", lambda url: opened.append(url) or True)
    from xefm.path import Path
    f = os.path.join(os.path.realpath(str(tmp_path)), "a.txt")
    open(f, "w").close()
    app._open_with_system([Path(f)])
    assert opened == [f]


def test_the_bundled_micro_is_the_default_editor_where_vs_code_is_not(monkeypatch):
    """Android ships no text editor and no VS Code; XeFM Pocket bundles micro,
    which default_text_editor() finds like any installed program - no
    platform check."""
    import shutil
    from xefm import external_programs
    monkeypatch.setattr(external_programs, "in_terminal", lambda: False)
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: "/data/bin/micro" if name == "micro" else None)
    assert external_programs.default_text_editor() == {"command": "micro", "terminal": True}
