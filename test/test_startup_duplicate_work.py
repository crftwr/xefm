"""Work startup used to do twice is done once (#1058): the built-in themes,
the core's en.toml and the menu.

Run with: python -m pytest test/test_startup_duplicate_work.py -v
"""

import types
from unittest.mock import patch

from xefm import app as xefm_app
from xefm import i18n


# --- themes -------------------------------------------------------------------

def test_builtin_themes_are_the_ones_THEMES_holds():
    with patch.object(xefm_app, "_theme", side_effect=AssertionError("derived again")):
        themes = xefm_app._build_theme_list(types.SimpleNamespace(THEMES={}))
    assert [n for n, _ in themes] == [n for n, _ in xefm_app.THEMES]
    assert all(a is b for (_, a), (_, b) in zip(themes, xefm_app.THEMES))


def test_a_changed_or_new_theme_is_still_built():
    config = types.SimpleNamespace(THEMES={"Dark+": {"accent": (255, 0, 0)},
                                           "Mine": {"base": "Dark+", "accent": (0, 255, 0)}})
    themes = dict(xefm_app._build_theme_list(config))
    builtin = dict(xefm_app.THEMES)
    assert themes["Dark+"] != builtin["Dark+"]
    assert "Mine" in themes
    assert all(themes[n] is builtin[n] for n in builtin if n != "Dark+")


# --- en.toml ------------------------------------------------------------------

def test_the_core_english_is_parsed_once(monkeypatch):
    i18n.read_source.cache_clear()
    calls = []
    real = i18n.read_catalog
    monkeypatch.setattr(i18n, "read_catalog", lambda p: calls.append(p) or real(p))
    first = i18n.read_source(i18n.CORE_LOCALES)
    assert i18n.read_source(i18n.CORE_LOCALES) is first
    assert len(calls) == 1
    assert first["action"]


# --- menu ---------------------------------------------------------------------

def test_the_menu_is_built_once_at_startup(tmp_path):
    import os
    from puikit.backends import create_backend
    from xefm.state_manager import XeFMStateManager
    root = os.path.realpath(str(tmp_path))
    backend = create_backend("memory")
    backend.open()
    real = xefm_app.XeFMApp._build_menu
    calls = []

    def counting(self):
        calls.append(1)
        return real(self)

    try:
        with patch.object(xefm_app.XeFMApp, "_build_menu", counting):
            a = xefm_app.XeFMApp(backend, root, root, left_provided=True, right_provided=True,
                                 state_manager=XeFMStateManager(db_path=os.path.join(root, "s.db")))
        a.file_monitor.stop_monitoring()
        assert len(calls) == 1
        assert a.menu_bar.menu.items, "the menu is there once the app is built"
    finally:
        backend.close()
