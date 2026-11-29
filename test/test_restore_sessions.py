"""Session tabs reopened at the next start (RESTORE_SESSIONS): what is saved
at exit, what comes back, and that nothing starts before its tab is shown.

The app's methods against a PuiKit Panel on the memory backend with stand-in
session views, as test_terminal_sessions and test_window_tabs do."""

import os
from types import SimpleNamespace

from xefm.app import XeFMApp
from xefm.terminal import TerminalView
from xefm.terminal_sessions import (AGENT, PROGRAM, SHELL, ClosedAgent, Session,
                                    saved_tabs, tab_state)

from test_terminal_sessions import _app, _View
from test_window_tabs import _agent_session, _State


def _restore_app(monkeypatch, **kw):
    app = _app(monkeypatch, **kw)
    app.state_manager = _State()
    for name in ("_save_session_tabs", "_restore_session_tabs"):
        setattr(app, name, getattr(XeFMApp, name).__get__(app))
    return app


# --- what a tab is saved as -------------------------------------------------------------

def test_a_running_shell_is_saved_as_the_folder_it_is_in_now(tmp_path):
    view = _View()
    # What a shell's OSC 7 sends: file://host/ and the path, / separated (on
    # Windows that reads file://localhost/C:/Users/...).
    view.pwd = "file://localhost/" + tmp_path.as_posix().lstrip("/")
    shell = Session(view=view, kind=SHELL, name="zsh", cwd="/start")
    saved = tab_state(shell)
    assert saved["kind"] == SHELL
    assert os.path.normcase(os.path.normpath(saved["cwd"])) == \
        os.path.normcase(os.path.normpath(str(tmp_path)))
    # A chosen name goes with it; a shell over ssh keeps where it started.
    named = Session(view=_View(), kind=SHELL, name="build", cwd="/start", named=True)
    named.view.pwd = "file://some-other-machine.example/home/me"
    assert tab_state(named) == {"kind": SHELL, "cwd": "/start", "name": "build"}


def test_an_exited_shell_and_a_terminal_program_are_not_saved():
    assert tab_state(Session(view=_View(exited=1), kind=SHELL, name="zsh", cwd="/")) is None
    # An editor run again would edit a copy gone with its on_done.
    editor = Session(view=_View(shell=False), kind=PROGRAM, name="vim", cwd="/")
    assert tab_state(editor) is None


def test_a_drawn_agent_is_saved_as_its_conversation(monkeypatch):
    app = _app(monkeypatch)
    agent = _agent_session(app, cwd="/w", sid="s-1")
    agent.title = "Fix the bug"
    entry = tab_state(agent)
    assert entry["kind"] == AGENT
    assert (entry["agent"], entry["cwd"], entry["session_id"], entry["title"]) == (
        "Claude Code", "/w", "s-1", "Fix the bug")
    # One that never had a turn has nothing to go back to.
    assert tab_state(_agent_session(app, sid="s-2", said="")) is None


def test_saved_tabs_read_back_in_order_and_skip_what_does_not_read():
    raw = [{"kind": SHELL, "cwd": "/a"},
           {"kind": AGENT, "agent": "Codex", "cwd": "/w", "session_id": "t-1",
            "title": "Notes", "closed_at": 1.0},
           {"kind": SHELL, "cwd": "/b", "name": "build"},
           {"kind": PROGRAM, "cwd": "/c"}, {"kind": SHELL}, "junk"]
    tabs = saved_tabs(raw)
    assert [t[0] for t in tabs] == [SHELL, AGENT, SHELL]
    assert tabs[0] == (SHELL, "/a", "") and tabs[2] == (SHELL, "/b", "build")
    assert tabs[1][1].session_id == "t-1"
    assert saved_tabs(None) == [] and saved_tabs({"kind": SHELL}) == []


def test_a_shell_not_started_yet_is_not_busy():
    # A restored tab not shown yet: quitting asks nothing for it.
    view = SimpleNamespace(running=True, started=False, shell=True, idle_at_prompt=False)
    assert TerminalView.busy.fget(view) is False
    view.started = True
    assert TerminalView.busy.fget(view) is True


# --- saved at exit, reopened at start ---------------------------------------------------

def test_the_tabs_are_saved_in_tab_order_without_the_programs(monkeypatch, tmp_path):
    app = _restore_app(monkeypatch)
    app.config.RESTORE_SESSIONS = True
    app.new_shell()
    app._start_session(["vim", "a.txt"], cwd="/tmp", env={}, name="vim", shell=False)
    _agent_session(app, sid="s-1")
    app._save_session_tabs()
    saved = app.state_manager.values["sessions.tabs"]
    assert [e["kind"] for e in saved] == [SHELL, AGENT]
    assert saved[0]["cwd"] == "/tmp" and saved[1]["session_id"] == "s-1"


def test_turned_off_nothing_is_saved_or_reopened(monkeypatch):
    app = _restore_app(monkeypatch)
    app.config.RESTORE_SESSIONS = False
    app.new_shell()
    app._save_session_tabs()
    assert app.state_manager.values["sessions.tabs"] == []
    app.state_manager.values["sessions.tabs"] = [{"kind": SHELL, "cwd": "/tmp"}]
    app._restore_session_tabs()
    assert len(app._sessions) == 1  # only the shell made above


def test_a_shell_comes_back_hidden_and_starts_when_shown(monkeypatch, tmp_path):
    app = _restore_app(monkeypatch)
    started = []

    def make(argv, *, cwd, env, label, shell):
        view = _View(shell=shell)
        view.argv, view.cwd = argv, cwd
        view.start = lambda panel: started.append(view)
        app.made.append(view)
        return view
    app._make_session_view = make
    gone = str(tmp_path / "gone")
    app.state_manager.values["sessions.tabs"] = [
        {"kind": SHELL, "cwd": str(tmp_path), "name": "build"},
        {"kind": SHELL, "cwd": gone}]
    app._restore_session_tabs()
    first, second = list(app._sessions)
    assert (first.cwd, first.name, first.named) == (str(tmp_path), "build", True)
    assert second.cwd == os.path.expanduser("~")  # its folder is gone
    assert started == []  # nothing runs until its tab is shown
    assert app._screens.current is app._screens.files
    assert [s.session for s in app._screens.tabs()[1:]] == [first, second]
    assert app.logged[-1] == "Reopened 2 session tabs from the last run"


def test_shells_need_the_desktop_apps_terminal(monkeypatch, tmp_path):
    app = _restore_app(monkeypatch, desktop=False)
    app.state_manager.values["sessions.tabs"] = [{"kind": SHELL, "cwd": str(tmp_path)}]
    app._restore_session_tabs()
    assert len(app._sessions) == 0


def test_an_agent_comes_back_on_its_conversation_and_leaves_the_closed_list(monkeypatch):
    from xefm import agents
    app = _restore_app(monkeypatch)
    entry = {"name": "Claude Code", "command": ["claude"]}
    monkeypatch.setattr(agents, "turned_off", lambda c: False)
    monkeypatch.setattr(agents, "available", lambda c: [entry])
    monkeypatch.setattr(agents, "drawn", lambda e: True)
    state = {"agent": "Claude Code", "cwd": "/w", "session_id": "s-1",
             "title": "Fix the bug", "closed_at": 1.0}
    # Quitting kept it as closed too: reopened as a tab, it is not both.
    app.state_manager.values["agents.closed"] = [dict(state)]
    app.state_manager.values["sessions.tabs"] = [
        {"kind": AGENT, **state},
        {"kind": AGENT, **state, "agent": "Gone", "session_id": "s-2"}]
    calls = []

    def start(e, prompt=None, resume=None, lazy=False):
        calls.append((e["name"], resume.session_id, lazy))
        app._sessions.add(Session(view=_View(), kind=AGENT, name=e["name"], cwd=resume.cwd))
    app._start_agent = start
    app._restore_session_tabs()
    assert calls == [("Claude Code", "s-1", True)]  # "Gone" is no AGENTS entry now
    assert app._closed_agents() == []


def test_a_restored_agent_starts_on_first_show_and_is_kept_if_closed_unseen(monkeypatch):
    app = _restore_app(monkeypatch)
    record = ClosedAgent("Claude Code", "/w", "s-1", "Fix the bug", 1.0)
    session = _agent_session(app, sid="", said="")
    session.restore_record = record
    begun = []
    session.pending_start = lambda: begun.append(session)
    # Saved as the conversation it goes back to, though it has none yet.
    assert tab_state(session)["session_id"] == "s-1"
    app._show_screen(session.screen)
    assert begun == [session] and session.pending_start is None
    app._show_screen(app._screens.files)
    app._show_screen(session.screen)
    assert begun == [session]  # once
    # One closed before it was ever shown goes back to the closed list.
    other = _agent_session(app, sid="", said="")
    other.restore_record = ClosedAgent("Claude Code", "/w", "s-7", "Notes", 1.0)
    app._close_session(other)
    assert [r.session_id for r in app._closed_agents()] == ["s-7"]
