"""The Activity screen (LOG_PLACEMENT, xefm/activity_view.py): the background
tasks and the log on a tab of the window pinned beside the file manager's; and
the SSH actions that took the control panel's Hosts page's place."""

import os
import types

import pytest
from puikit import Event, EventType

from xefm import activity_view
from xefm.screens import ACTIVITY, FILES


@pytest.mark.parametrize("setting, panel_open, expected", [
    ("auto", True, True),
    ("auto", False, False),
    ("tab", False, True),
    ("pane", True, False),
])
def test_wanted_follows_log_placement(setting, panel_open, expected):
    config = types.SimpleNamespace(LOG_PLACEMENT=setting)
    assert activity_view.wanted(config, panel_open) is expected


def test_wanted_defaults_to_auto():
    assert not activity_view.wanted(types.SimpleNamespace(), False)
    assert activity_view.wanted(types.SimpleNamespace(), True)


@pytest.fixture
def app(tmp_path):
    from puikit.backends import create_backend
    from xefm import app as xefm_app
    from xefm.state_manager import XeFMStateManager
    root = os.path.realpath(str(tmp_path))
    for name in ("a.txt", "b.txt", "c.txt"):
        open(os.path.join(root, name), "w").close()
    backend = create_backend("memory")
    backend.open()
    a = xefm_app.XeFMApp(backend, root, root, left_provided=True, right_provided=True,
                         state_manager=XeFMStateManager(db_path=os.path.join(root, "state.db")))
    a.file_monitor.stop_monitoring()
    a.file_monitor.enabled = False
    a._settle_listings()
    yield a
    backend.close()


@pytest.fixture
def placement(app, monkeypatch):
    """Set LOG_PLACEMENT (the config object outlives a test: patched, not set)."""
    def place(setting="tab"):
        monkeypatch.setattr(app.config, "LOG_PLACEMENT", setting, raising=False)
        app._sync_activity_screen()
        return app._screens.activity
    return place


def _key(name, *mods):
    return Event(type=EventType.KEY, key=name, modifiers=frozenset(mods))


def _layout_widgets(app):
    """Every widget the main window's layout places, splitters' panes too."""
    found = []

    def walk(node):
        items = getattr(node, "items", None)
        if items is not None:            # a split: its items' contents
            for item in items:
                walk(item.content)
            return
        found.append(node)
        for side in ("first", "second"):  # a splitter's panes
            child = getattr(node, side, None)
            if child is not None:
                walk(child)
    walk(app.panel._layout)
    return found


def test_without_a_control_panel_the_log_stays_under_the_panes(app):
    assert app._screens.activity is None
    assert [s.kind for s in app._screens.tabs()] == [FILES]
    assert app.log in _layout_widgets(app)


def test_tab_puts_the_activity_tab_beside_the_files_tab(app, placement):
    activity = placement()
    assert activity is not None and activity.kind == ACTIVITY
    assert app._screens.tabs()[:2] == [app._screens.files, activity]
    chips, current = app._window_tabs()
    assert chips[1].label == "Activity" and not chips[1].closable
    assert current == 0
    # The panes have the window to themselves while the files are on.
    assert app.log not in _layout_widgets(app)


def test_the_activity_tab_stays_where_it_is(app, placement, monkeypatch):
    activity = placement()
    session_screen = types.SimpleNamespace(session=object(), closing=False)
    app._screens._tabs.append(session_screen)
    assert not app._screens.move_tab(activity, 2)
    assert not app._screens.move_tab(session_screen, 1)     # nothing goes before it
    assert app._screens.pinned() == 2
    with pytest.raises(ValueError):
        app._screens.remove(activity)


def test_showing_the_activity_screen_swaps_the_panes_for_the_log(app, placement):
    activity = placement()
    app._show_screen(activity)
    widgets = _layout_widgets(app)
    assert app.log in widgets and app.activity_tasks in widgets
    assert app.pane_splitter not in widgets
    app._show_screen(app._screens.files)
    widgets = _layout_widgets(app)
    assert app.pane_splitter in widgets and app.log not in widgets


def test_the_activity_screen_is_filled_with_the_page_surface(app, placement):
    """The tasks and the log sit on the theme's page colour, as the panes do:
    a split's own hints reach no slot, so unfilled they were black, and a
    light theme's dark ink on them unreadable (Segment LCD on Pocket)."""
    app._show_screen(placement())
    page = app.panel.theme.surface_bg("content")
    fills = []
    real = app.backend.fill_rect

    def record(x, y, w, h, style, *args, **kwargs):
        fills.append(style.bg)
        return real(x, y, w, h, style, *args, **kwargs)

    app.backend.fill_rect = record
    try:
        app.panel.render()
    finally:
        app.backend.fill_rect = real
    assert fills.count(page) >= 2      # the task rows and the log


def test_keys_on_the_activity_screen_never_reach_the_panes(app, placement, monkeypatch):
    activity = placement()
    app._show_screen(activity)
    ran = []
    monkeypatch.setattr(app, "dispatch", lambda name: ran.append(name) or True)
    scrolled = []
    monkeypatch.setattr(app.log, "handle_event", lambda e: scrolled.append(e.key) or True)
    app.on_event(_key("down"))           # the file list's cursor_down: scrolls the log
    assert scrolled == ["down"] and ran == []
    keys = {"down": "cursor_down", "t": "command_palette"}
    monkeypatch.setattr(app.keys, "find_action_for_event",
                        lambda event, *a, **k: keys.get(event.key))
    app.on_event(_key("t", "ctrl"))      # an action that means something here: runs
    assert ran == ["command_palette"]
    app.on_event(_key("down"))           # one for the panes: the log's key instead
    assert ran == ["command_palette"] and scrolled == ["down", "down"]


def test_the_palette_over_the_activity_screen_offers_no_file_action(app, placement):
    activity = placement()
    app._show_screen(activity)
    surface = app._palette_surface()
    assert surface is app._activity_surface
    names = surface.palette_actions()
    assert "copy_log_all" in names and "next_screen" in names
    assert "copy_files" not in names and "delete_files" not in names
    assert "command_palette" in activity_view.ACTIONS


def test_the_menu_bar_greys_file_items_on_the_activity_screen(app, placement):
    activity = placement()
    presets = app._menu_presets()
    assert presets["files"]()
    app._show_screen(activity)
    assert not presets["files"]()


def test_an_error_out_of_view_marks_the_tab_until_it_is_seen(app, placement):
    from xefm.app import LOG_ERROR_SOURCE
    activity = placement()
    app._log_queue.put((LOG_ERROR_SOURCE, "12:00:00 [Test] ERROR: it broke"))
    app._drain_captured_output()
    assert app.activity_unread == 1 and "it broke" in app.status._text()
    assert app._window_tabs()[0][1].lead == "⚠"
    app._show_screen(activity)
    assert app.activity_unread == 0
    assert app._window_tabs()[0][1].lead == "≡"


def test_the_status_line_leaves_out_a_records_time(app, placement):
    from xefm.app import LOG_ERROR_SOURCE
    placement()
    app._log_queue.put((LOG_ERROR_SOURCE, "12:00:00 [Test] ERROR: it broke"))
    app._drain_captured_output()
    assert "[Test] ERROR: it broke" in app.status._text()
    assert "12:00:00" not in app.status._text()


def test_log_warning_and_log_error_flag_what_log_info_does_not(app, placement):
    placement()
    app.log_info("Copied 3 files")
    assert app.activity_unread == 0 and "Copied" not in app.status._text()
    app.log_warning("Cannot paste here")
    assert app.activity_unread == 1 and "Cannot paste here" in app.status._text()
    app.log_error("Failed to rename 'a'")
    assert app.activity_unread == 2 and "Failed to rename" in app.status._text()


def test_a_log_error_from_a_worker_thread_flags_once_drained(app, placement):
    import threading
    placement()
    worker = threading.Thread(target=lambda: app.log_error("Extraction failed: boom"))
    worker.start()
    worker.join()
    assert app.activity_unread == 0  # queued: the UI thread appends it
    app._drain_captured_output()
    assert app.activity_unread == 1 and "Extraction failed" in app.status._text()


def test_the_activity_mark_takes_the_worst_unseen_level(app, placement):
    from xefm.app import LOG_WARNING_SOURCE
    activity = placement()

    def mark_color():
        return app._window_tabs()[0][1].mark_color

    assert mark_color() is None
    app._log_queue.put((LOG_WARNING_SOURCE, "12:00:00 [Test] WARNING: degraded"))
    app._drain_captured_output()
    assert mark_color() == app._ALERT_COLORS["warning"]
    assert app._alert_color() == app._ALERT_COLORS["warning"]
    app.log_error("Failed to open a.txt")
    assert mark_color() == app._ALERT_COLORS["error"]
    app.log_warning("Cannot paste here")
    # A later warning neither lowers the tab's mark nor the error it holds...
    assert mark_color() == app._ALERT_COLORS["error"]
    # ...while the status line shows the latest alert in its own colour.
    assert app._alert_color() == app._ALERT_COLORS["warning"]
    app._show_screen(activity)
    assert app.activity_unread_level is None
    assert app._window_tabs()[0][1].mark_color is None


def test_an_error_with_the_log_in_view_marks_nothing(app):
    from xefm.app import LOG_ERROR_SOURCE
    app._log_queue.put((LOG_ERROR_SOURCE, "12:00:00 [Test] ERROR: it broke"))
    app._drain_captured_output()
    assert app.activity_unread == 0 and "it broke" not in app.status._text()


def test_pane_takes_the_activity_tab_away_and_shows_the_files(app, placement):
    activity = placement()
    app._show_screen(activity)
    placement("pane")
    assert app._screens.activity is None
    assert app._screens.current is app._screens.files
    assert [s.kind for s in app._screens.tabs()] == [FILES]
    assert app.log in _layout_widgets(app)


# --- SSH (Tools menu) ------------------------------------------------------------

def test_ssh_session_picks_a_host_from_the_ssh_config(app, monkeypatch):
    from xefm import ssh_config
    monkeypatch.setattr(app, "_terminal_ready", lambda: True)
    monkeypatch.setattr(ssh_config.SSHConfigParser, "parse",
                        lambda self: {"nas": {}, "*": {}, "pi": {}})
    asked, opened = [], []
    monkeypatch.setattr(app._user_ctx, "choose",
                        lambda title, items, on_result: asked.append(list(items)) or on_result(1))
    monkeypatch.setattr(app, "open_ssh_session", opened.append)
    app.dispatch("ssh_session")
    assert asked == [["nas", "pi"]] and opened == ["pi"]


def test_ssh_session_says_so_when_there_are_no_hosts(app, monkeypatch):
    from xefm import ssh_config
    monkeypatch.setattr(app, "_terminal_ready", lambda: True)
    monkeypatch.setattr(ssh_config.SSHConfigParser, "parse", lambda self: {})
    logged, shown = [], []
    monkeypatch.setattr(app, "log_info", logged.append)
    import xefm.app as app_mod
    monkeypatch.setattr(app_mod, "show_markdown",
                        lambda panel, source, title: shown.append((str(title), source)))
    app.dispatch("ssh_session")
    assert logged == ["No hosts in ~/.ssh/config"]
    # The log may be out of sight (the Activity tab): a dialog says why, and
    # how to add a host.
    [(title, source)] = shown
    assert title == "No SSH Hosts"
    assert ".ssh/config" in source and "Host myserver" in source
    assert "SSH Session" in source and "…" not in source


def test_show_ssh_key_copies_the_public_key(app, monkeypatch, tmp_path):
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_ed25519.pub").write_text("ssh-ed25519 AAAA test\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))   # what expanduser reads on Windows
    copied = []
    monkeypatch.setattr(app.backend, "set_clipboard", copied.append, raising=False)
    app.dispatch("show_ssh_key")
    assert copied == ["ssh-ed25519 AAAA test"]
    assert app.panel.has_layers                  # the key, shown


def test_the_ssh_items_are_on_the_tools_menu(app, monkeypatch):
    from xefm import app as xefm_app
    # The desktop app's (the memory backend runs as a terminal's).
    monkeypatch.setattr(xefm_app, "in_terminal", lambda: False)
    tools = next(item for item in app._build_menu().items if str(item.label) == "Tools")
    labels = [str(getattr(i, "label", "")) for i in tools.submenu.items]
    advanced = next(i for i in tools.submenu.items if str(getattr(i, "label", "")) == "Advanced")
    assert "SSH Session…" in labels
    assert "SSH Public Key…" in [str(getattr(i, "label", "")) for i in advanced.submenu.items]


class _Tasks:
    def __init__(self, n):
        self._tasks = [types.SimpleNamespace(title="Copy", detail="", busy_label="busy")
                       for _ in range(n)]

    def background_tasks(self):
        return self._tasks


@pytest.mark.parametrize("ctx, pitch", [
    (types.SimpleNamespace(), 1.0),                                  # a character grid
    (types.SimpleNamespace(vector_shapes=True), 1.3),                 # a pointer
    (types.SimpleNamespace(vector_shapes=True, tap_height=2.4), 2.4),  # a finger
])
def test_task_rows_are_as_tall_as_a_finger_needs(ctx, pitch):
    """The rows are tapped on XeFM Pocket: a character row was too low (#1155)."""
    rows = activity_view.TaskRows(types.SimpleNamespace(tasks=_Tasks(2)))
    request = rows.measure(ctx, "y", 100.0)
    assert request.preferred == pytest.approx(2 * pitch)
