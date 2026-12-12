"""How long each part of a launch takes (#1058).

``xefm.app`` imports this first, so the clock starts before its own imports;
``main()`` and ``XeFMApp.run()`` mark the end of each phase, and the first
idle turn of the event loop - the window is up and drawn - writes them all on
one ``Startup`` line in the log, at debug level (not shown by default):

    Startup: import 0.30s, env 0.05s, config 0.07s, backend 0.41s, app 0.08s,
    first render 0.02s, ready 0.11s, total 1.04s

What runs before Python reaches ``xefm.app`` (the interpreter itself, a bundle
launcher) is not counted.

Set ``XEFM_STARTUP_PROFILE`` to a file path to profile the same span with
cProfile (the main thread only) and write the stats there, for
``python -m pstats`` or snakeviz.
"""

import os
import time

_t0 = time.perf_counter()
_last = _t0
_phases: list[tuple[str, float]] = []
_reported = False

_profile_path = os.environ.get("XEFM_STARTUP_PROFILE")
_profiler = None
if _profile_path:
    import cProfile
    _profiler = cProfile.Profile()
    _profiler.enable()


def mark(phase: str) -> None:
    """End ``phase`` now. Marks after the report are ignored, so code that
    also runs later (a second ``XeFMApp`` in a test) does not grow the list."""
    global _last
    if _reported:
        return
    now = time.perf_counter()
    _phases.append((phase, now - _last))
    _last = now


def summary() -> str:
    parts = [f"{name} {seconds:.2f}s" for name, seconds in _phases]
    parts.append(f"total {_last - _t0:.2f}s")
    return "Startup: " + ", ".join(parts)


def report(logger) -> None:
    """Mark ``ready``, log the summary once, and write the profile if one was
    asked for. Later calls do nothing."""
    global _reported, _profiler
    if _reported:
        return
    mark("ready")
    _reported = True
    logger.debug(summary())
    if _profiler is not None:
        _profiler.disable()
        try:
            _profiler.dump_stats(_profile_path)
            logger.info(f"Startup profile written to {_profile_path}")
        except OSError as e:
            logger.error(f"Could not write the startup profile to {_profile_path}: {e}")
        _profiler = None
