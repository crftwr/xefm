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


def test_on_android_files_open_and_edit_in_android_apps(app, monkeypatch, tmp_path):
    opened = []
    monkeypatch.setattr(platform, "system", lambda: "Android")
    monkeypatch.setattr(app.panel, "open_url", lambda url: opened.append(url) or True)
    monkeypatch.setattr(app.config, "TEXT_EDITOR", None, raising=False)
    from xefm.path import Path
    f = os.path.join(os.path.realpath(str(tmp_path)), "a.txt")
    open(f, "w").close()
    app._open_with_system([Path(f)])
    app._edit_entries([Path(f)])
    assert opened == [f, f]
