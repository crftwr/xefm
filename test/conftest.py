"""Fixtures shared by the whole test suite.

Run with: python -m pytest test/ -v
"""

import os
import shutil
import sys
import tempfile

import pytest

_saved_home_env = {}
_fake_home = None


# --- A Windows guest's worker dumps (#1056) ----------------------------------
# quality-loop's Windows launcher points sys.stdout and sys.stderr at the log,
# not the process's own standard handles: an xdist worker's stderr is the
# console window on the guest's desktop, which nobody reads. faulthandler's
# dump a second before pytest-timeout kills a test (faulthandler_timeout in
# pytest.ini), and its report of a fatal error, went there, and the log said
# only "node down: Not properly terminated". So in a Windows guest each
# worker points faulthandler's file at one of its own, and when a worker goes
# down the controller prints that file's tail into the log. Only
# faulthandler's fd moves: fd 2, which the tests' child processes inherit,
# stays as it was. XEFM_TEST_WORKER_DUMPS=1 turns it on anywhere.
_WORKER_DUMPS_DIR = "XEFM_TEST_WORKER_DUMPS_DIR"
_WORKER_DUMPS_LINES = 2000      # of a dead worker's dump; past that its head and tail


def _worker_dumps_wanted() -> bool:
    return bool(os.environ.get("XEFM_TEST_WORKER_DUMPS")) or (
        sys.platform == "win32" and bool(os.environ.get("QUALITY_LOOP_IN_GUEST")))


if _worker_dumps_wanted() and os.environ.get("PYTEST_XDIST_WORKER") is None:
    # The controller, before it starts the workers: they inherit the folder.
    os.environ.setdefault(_WORKER_DUMPS_DIR, tempfile.mkdtemp(prefix="xefm-worker-dumps-"))


def pytest_sessionstart(session):
    """A worker: faulthandler's fd (pytest's copy of stderr, which its plugin
    made in pytest_configure) now writes to a file of this worker's own."""
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    directory = os.environ.get(_WORKER_DUMPS_DIR)
    if worker is None or not directory or not _worker_dumps_wanted():
        return
    try:
        from _pytest.faulthandler import fault_handler_stderr_fd_key
    except ImportError:
        return
    fd = session.config.stash.get(fault_handler_stderr_fd_key, None)
    if fd is None:
        return
    path = os.path.join(directory, f"{worker}-{os.getpid()}.txt")
    with open(path, "w", encoding="utf-8") as out:
        out.write(f"faulthandler of {worker} (pid {os.getpid()})\n")
        out.flush()
        os.dup2(out.fileno(), fd)


@pytest.hookimpl(optionalhook=True)    # an xdist hook: a run without xdist has no spec
def pytest_testnodedown(node, error):
    """The controller: print a dead worker's faulthandler output into the log."""
    directory = os.environ.get(_WORKER_DUMPS_DIR)
    if not error or not directory or not os.path.isdir(directory):
        return
    worker = node.gateway.id
    files = sorted((os.path.join(directory, n) for n in os.listdir(directory)
                    if n.startswith(f"{worker}-")), key=os.path.getmtime)
    if not files:
        return
    with open(files[-1], encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
    # Newest thread first: the main thread, the test's, comes last. A suite's
    # leftover threads can make it long; then keep the head and the tail.
    if len(lines) > _WORKER_DUMPS_LINES:
        head = _WORKER_DUMPS_LINES // 4
        shown = (lines[:head] + [f"... {len(lines) - _WORKER_DUMPS_LINES} lines left out ..."]
                 + lines[-(_WORKER_DUMPS_LINES - head):])
    else:
        shown = lines
    report = node.config.pluginmanager.get_plugin("terminalreporter")
    write = report.write_line if report is not None else print
    write(f"---------- faulthandler of {worker}, which went down ({len(lines)} lines) "
          f"----------")
    for line in shown:
        write(line)
    write(f"---------- end of {worker}'s faulthandler ----------")


def pytest_addoption(parser):
    parser.addoption("--agent-cli", action="store_true", default=False,
                     help="run the AI agents' real CLIs, downloaded (test_agent_cli.py); "
                          "in a guest")
    parser.addoption("--codex-windows-sandbox", default="unelevated",
                     help="Codex's Windows sandbox for --agent-cli: unelevated (needs "
                          "nothing set up), elevated")
    parser.addoption("--codex-setup-by-hand", action="store_true", default=False,
                     help="a person at the guest's screen answers the UAC prompts of "
                          "Codex's elevated sandbox setup (test_agent_cli.py)")


def pytest_configure(config):
    """Point the home directory at an empty temporary one for the whole run
    (#808), so no test reads the runner's own ``~/.xefm/config.py``.

    Its ``MENUS``, ``FILTERS`` and status-bar items would otherwise be live
    while a test runs, and ``make tag`` fails on a configured machine while
    passing on a bare one. Set here rather than in a fixture so it is already
    in place for anything that reads the home at collection time. ``realpath``
    because macOS hands out ``/var/...``, a symlink to ``/private/var/...``.
    A test that needs a home of its own still sets ``HOME`` itself."""
    global _fake_home
    _fake_home = os.path.realpath(tempfile.mkdtemp(prefix="xefm-test-home-"))
    for name in ("HOME", "USERPROFILE"):
        _saved_home_env[name] = os.environ.get(name)
        os.environ[name] = _fake_home
    # The freedesktop trash follows XDG_DATA_HOME before HOME: a runner that
    # sets it would have a delete in a test land in its own trash (#843).
    _saved_home_env["XDG_DATA_HOME"] = os.environ.get("XDG_DATA_HOME")
    os.environ["XDG_DATA_HOME"] = os.path.join(_fake_home, ".local", "share")
    # LANGUAGE defaults to 'auto' (#882): on a runner whose OS is in Japanese
    # every app a test builds would come up in Japanese. The OS is asked
    # nothing; a test of the detection itself patches what it needs.
    from xefm import i18n
    i18n.real_system_language = i18n.system_language
    i18n.system_language = lambda: i18n.SOURCE


def pytest_unconfigure(config):
    for name, value in _saved_home_env.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    if _fake_home is not None:
        shutil.rmtree(_fake_home, ignore_errors=True)


@pytest.fixture(autouse=True)
def restore_ssl():
    """Undo ``truststore.inject_into_ssl()`` after a test that ran the real
    ``xefm.app.main()`` (#676). The injection replaces ``ssl.SSLContext`` for
    the whole process, so without this every later test in the same worker —
    the S3 ones first — would build its contexts through the OS verifier."""
    yield
    import sys
    truststore = sys.modules.get("truststore")
    if truststore is not None and hasattr(truststore, "extract_from_ssl"):
        truststore.extract_from_ssl()


@pytest.fixture(autouse=True)
def close_state_databases():
    """Close every state database a test opened. A StateManager keeps its
    SQLite connection (three file descriptors) for its life, and the
    managers a test's XeFMApp leaves behind live until a GC pass: a worker
    went past 1024 descriptors, where select() refuses one. The connections
    are closed too: on the free-threaded build one a dropped manager held in
    another thread was still open when its directory was deleted.

    A database also closes before a test deletes it or the directory it is
    in (a TemporaryDirectory's cleanup, a tearDown's rmtree): Windows
    refuses to delete a file that is open. XeFM itself never deletes its
    state database; only tests do."""
    import weakref
    from xefm import state_manager
    opened = weakref.WeakSet()
    real_open = state_manager.StateManager._open
    real_rmtree, real_remove, real_unlink = shutil.rmtree, os.remove, os.unlink

    connections = []   # (path, connection): a dropped manager's may outlive it

    def recording_open(self):
        opened.add(self)
        conn = real_open(self)
        connections.append((str(self.db_path), conn))
        return conn

    def under(db, top):
        db = os.path.normcase(os.path.abspath(db))
        return db == top or db.startswith(top.rstrip(os.sep) + os.sep)

    def close_under(path):
        try:
            top = os.path.normcase(os.path.abspath(os.fspath(path)))
        except TypeError:
            return
        for manager in list(opened):
            if under(str(manager.db_path), top):
                manager.close()
        for db, conn in connections:
            if under(db, top):
                conn.close()

    def rmtree(path, *args, **kwargs):
        close_under(path)
        return real_rmtree(path, *args, **kwargs)

    def remove(path, *args, **kwargs):
        close_under(path)
        return real_remove(path, *args, **kwargs)

    def unlink(path, *args, **kwargs):
        close_under(path)
        return real_unlink(path, *args, **kwargs)

    state_manager.StateManager._open = recording_open
    shutil.rmtree, os.remove, os.unlink = rmtree, remove, unlink
    try:
        yield
    finally:
        shutil.rmtree, os.remove, os.unlink = real_rmtree, real_remove, real_unlink
        state_manager.StateManager._open = real_open
        for manager in list(opened):
            manager.close()
        for _db, conn in connections:
            conn.close()


@pytest.fixture(autouse=True)
def reset_s3_clients():
    """Hand every test a clean S3 client registry.

    ``xefm.s3`` shares one boto3 client per region for the life of the process
    (issue #418) — which is exactly wrong between tests: without this, the first
    test to stub ``boto3.client`` would have its stub handed to every test that
    ran after it. Cleared on the way in as well as out, so a test that leaves one
    behind (or a stray import at collection time) can't reach the next one."""
    try:
        from xefm.s3 import clear_s3_clients
    except ImportError:  # boto3 not installed: nothing caches a client
        yield
        return
    clear_s3_clients()
    yield
    clear_s3_clients()


@pytest.fixture(autouse=True)
def drop_user_config_entries():
    """Leave no config-defined entry behind for the next test.

    A test that builds an ``XeFMApp`` loads ``~/.xefm/config.py`` (the
    temporary home's, see ``pytest_configure``, which a test may write), and
    its ``ACTIONS``, ``EVENT_HOOKS``, ``SORT_KEYS``, ``FILTERS``,
    ``IMAGE_DECODERS``, ``PATH_SCHEMES`` and ``LEXERS`` land in process-wide
    registries. Left there, they reach every later test in the process, which
    then passes or fails depending on which test happened to run first. Dropped the way a config
    reload drops them (``user_api._process_user_entries``)."""
    yield
    from xefm import (actions, filters, image_decoders, lexer_registry,
                      path_schemes, sort_keys)
    from xefm.user_api import hooks
    actions.registry.unregister_source("user")
    hooks.clear()
    sort_keys.clear()
    filters.clear()
    image_decoders.clear()
    path_schemes.unregister_source("user")
    lexer_registry.clear()


@pytest.fixture(autouse=True)
def no_real_trash(monkeypatch):
    """Keep every test away from the developer's own Trash / Recycle Bin.

    ``delete_files`` sends to the system's trash, and on macOS and Windows
    that is the user's real one, not a temp directory. A test that wants the
    trash path patches ``xefm.trash.send`` itself (or drives the freedesktop
    code with its own ``XDG_DATA_HOME``); anything else reaching the real
    platform call fails loudly instead of leaving files in the user's Trash."""
    from xefm import trash

    def refuse(path):
        raise AssertionError(f"a test reached the real {trash.NAME}: {path}")

    monkeypatch.setattr(trash, "_trash_macos", refuse)
    monkeypatch.setattr(trash, "_trash_windows", refuse)


@pytest.fixture(autouse=True)
def test_loggers_start_clean():
    """The logging tests name their loggers ``Test*`` and each builds its own
    LogManager, which attaches its handlers to the process-wide logger of
    that name, never takes them off, and makes it non-propagating - and
    pytest attaches its own capture handlers to every non-propagating logger
    for each phase of a test. A test that counted the handlers then saw what
    an earlier test in the same worker had left (8, not 2, in a 1.17.0rc2
    release-test), so each test ends with those loggers back as new."""
    yield
    import logging
    for name, logger in list(logging.Logger.manager.loggerDict.items()):
        if name.startswith("Test") and isinstance(logger, logging.Logger):
            logger.handlers.clear()
            logger.propagate = True
            logger.setLevel(logging.NOTSET)


@pytest.fixture(autouse=True)
def no_configured_runner():
    """A test app registers its launcher for the viewers' TEXT_DIFF
    (``external_programs.set_configured_runner``); the next test - a viewer
    built alone - must not reach an app that is gone."""
    yield
    from xefm import external_programs
    external_programs.set_configured_runner(None)


@pytest.fixture(autouse=True)
def no_embedded_terminal(monkeypatch):
    """Tests run as if libghostty-vt were absent: XeFM's own terminal is
    unavailable, so the desktop app has nowhere to run terminal programs.

    Whether the library is there depends on the machine - a development
    checkout fetches it into puikit/_bin/, the VMs have none - so a test that
    did not say which it expects would pass on one and fail on the other. A
    test of the embedded terminal stubs its view, or undoes this with
    ``monkeypatch.setattr(xefm.terminal, "_terminal_available", ...)``."""
    from xefm import terminal
    if terminal._terminal_available is not None:
        monkeypatch.setattr(terminal, "_terminal_available",
                            lambda: "libghostty-vt is not used in tests")
