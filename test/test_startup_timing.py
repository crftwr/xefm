"""The startup timing line and profile (#1058).

Run with: python -m pytest test/test_startup_timing.py -v
"""

import importlib
import logging
import pstats

import pytest

from xefm import startup_timing


@pytest.fixture
def timing(monkeypatch):
    """A fresh copy of the module, so the clock and the phases start empty."""
    def fresh(profile=None):
        if profile is None:
            monkeypatch.delenv("XEFM_STARTUP_PROFILE", raising=False)
        else:
            monkeypatch.setenv("XEFM_STARTUP_PROFILE", str(profile))
        return importlib.reload(startup_timing)
    yield fresh
    monkeypatch.delenv("XEFM_STARTUP_PROFILE", raising=False)
    importlib.reload(startup_timing)


class _Lines(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


def _logger():
    logger = logging.getLogger("test_startup_timing")
    handler = _Lines()
    logger.handlers[:] = [handler]
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    return logger, handler


def test_report_names_each_phase_and_the_total(timing):
    st = timing()
    st.mark("import")
    st.mark("config")
    logger, out = _logger()
    st.report(logger)
    (line,) = out.lines
    assert line.startswith("Startup: import ")
    names = [part.rsplit(" ", 1)[0] for part in line[len("Startup: "):].split(", ")]
    assert names == ["import", "config", "ready", "total"]
    seconds = [float(part.rsplit(" ", 1)[1].rstrip("s"))
               for part in line[len("Startup: "):].split(", ")]
    assert seconds[-1] >= max(seconds[:-1])


def test_report_happens_once_and_later_marks_are_ignored(timing):
    st = timing()
    logger, out = _logger()
    st.report(logger)
    st.mark("app")
    st.report(logger)
    assert len(out.lines) == 1
    assert "app" not in st.summary()


def test_profile_is_written_when_asked_for(timing, tmp_path):
    path = tmp_path / "startup.prof"
    st = timing(profile=path)
    sum(range(1000))
    logger, out = _logger()
    st.report(logger)
    assert path.is_file()
    pstats.Stats(str(path))
    assert any(str(path) in line for line in out.lines)


def test_no_profile_without_the_variable(timing):
    st = timing()
    assert st._profiler is None
