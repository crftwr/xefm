"""Stopping a watcher whose watchdog thread will not stop does not hang.

watchdog's Observer.stop() joins its emitter threads with no timeout, and on
Windows an emitter can stay blocked in ReadDirectoryChangesW - stop() never
returned, and the test teardown that called it (and in the app, closing a
pane or quitting) hung; in the 1.18.0 release test that killed qa-win's
xdist workers. FileMonitorObserver.stop() now gives watchdog's stop
STOP_TIMEOUT on a thread of its own and goes on without it."""

import threading
import time

from xefm import file_monitor_observer as fmo


class _StuckObserver:
    """An observer whose stop() blocks until released, like a stuck emitter."""

    def __init__(self):
        self.release = threading.Event()
        self.stop_called = threading.Event()

    def stop(self):
        self.stop_called.set()
        self.release.wait()

    def join(self, timeout=None):
        pass

    def is_alive(self):
        return not self.release.is_set()


def test_a_stuck_watchdog_stop_does_not_hang_the_caller(tmp_path, monkeypatch):
    monkeypatch.setattr(fmo, "STOP_TIMEOUT", 0.2)
    watcher = fmo.FileMonitorObserver(tmp_path, lambda *a: None, fmo.getLogger("FileMonitor"))
    stuck = _StuckObserver()
    watcher.observer = stuck
    started = time.monotonic()
    watcher.stop()
    took = time.monotonic() - started
    try:
        assert stuck.stop_called.is_set()
        assert took < 2.0, f"stop() took {took:.1f} s"
        # The watcher lets go of it all the same, so a later start is clean.
        assert watcher.observer is None
        assert watcher.get_monitoring_mode() == "disabled"
    finally:
        stuck.release.set()


def test_a_watchdog_stop_that_returns_is_joined_as_before(tmp_path):
    watcher = fmo.FileMonitorObserver(tmp_path, lambda *a: None, fmo.getLogger("FileMonitor"))
    stuck = _StuckObserver()
    stuck.release.set()
    watcher.observer = stuck
    watcher.stop()
    assert stuck.stop_called.is_set()
    assert watcher.observer is None
