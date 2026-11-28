"""Waiting on FileMonitorManager in tests by condition, not by a fixed sleep.

A fixed sleep holds on an idle machine and fails under the parallel suite
(#1020): a watcher's start-up events arrive late, a coalesce timer fires after
the window the test allowed, and the next assertion sees them.

Timeouts stay well under pytest's 10 s per test (pytest.ini), so a test that
waits out both still fails on its own assertion, not on the kill.
"""

import queue
import time


def _timers_pending(manager) -> bool:
    return any(t is not None and t.is_alive() for t in manager.coalesce_timers.values())


def settle(manager, reload_queue, quiet: float = 0.5, timeout: float = 3.0) -> list:
    """Let start-up and re-point events run out, then drain the queue.

    Waits for the monitor worker to finish its jobs, then until no reload has
    been posted and no coalesce timer has been pending for ``quiet`` seconds.
    Returns what was drained.
    """
    manager.wait_for_idle(timeout)
    drained = []
    deadline = time.monotonic() + timeout
    quiet_since = time.monotonic()
    while time.monotonic() < deadline:
        try:
            drained.append(reload_queue.get(timeout=0.05))
            quiet_since = time.monotonic()
            continue
        except queue.Empty:
            pass
        if _timers_pending(manager):
            quiet_since = time.monotonic()
        elif time.monotonic() - quiet_since >= quiet:
            break
    return drained


def collect(reload_queue, expected, timeout: float = 3.0, linger: float = 0.0) -> list:
    """Reloads posted until every pane in ``expected`` is among them, or until
    ``timeout``; then ``linger`` seconds more, to catch one that should not come."""
    expected = set(expected)
    got = []
    deadline = time.monotonic() + timeout
    while not expected <= set(got) and time.monotonic() < deadline:
        try:
            got.append(reload_queue.get(timeout=0.05))
        except queue.Empty:
            pass
    end = time.monotonic() + linger
    while time.monotonic() < end:
        try:
            got.append(reload_queue.get(timeout=0.05))
        except queue.Empty:
            pass
    return got
