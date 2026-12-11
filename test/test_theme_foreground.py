"""A theme's scene over the UI (foreground_animation) and each scene's share of
the GPU (animation_budget, foreground_animation_budget)."""
import pytest

from puikit import Scene, Shader

from xefm import app as xefm_app
from xefm.background_shaders import FOREGROUND_KINDS, SHADER_KINDS

INK = (200, 224, 245)


def _theme(**kw):
    return xefm_app._theme((20, 24, 40), INK, (120, 120, 140), (90, 160, 255),
                           (30, 34, 50), (60, 80, 120), **kw)


#: A foreground scene as a theme may give one: a Shader of its own.
SCENE = Shader(source="", source_glsl="vec4 scene(vec2 uv) { return vec4(0.0); }", label="fg")


def test_none_is_built_in():
    # The jellyfish was a trial and went (2026-12-10).
    assert FOREGROUND_KINDS == {}


def test_a_shader_is_taken_as_it_is():
    assert _theme(foreground_animation=SCENE).extras["foreground"] is SCENE


def test_a_foreground_name_resolves_to_a_graph_scene(monkeypatch):
    # No scene is built in; one would be a render graph's Scene fields, as the
    # backgrounds are (a stand-in borrowed from them here).
    monkeypatch.setitem(FOREGROUND_KINDS, "trial", SHADER_KINDS["wave"])
    fg = _theme(foreground_animation={"type": "trial", "speed": 2.0, "opacity": 0.5}
                ).extras["foreground"]
    assert isinstance(fg, Scene) and fg.graph is SHADER_KINDS["wave"]["graph"]
    assert (fg.speed, fg.opacity, fg.label) == (2.0, 0.5, "foreground:trial")
    assert fg.params["ink"][:3] == tuple(c / 255 for c in INK)


def test_a_scene_is_taken_as_it_is():
    scene = Scene(graph=SHADER_KINDS["wave"]["graph"])
    assert _theme(foreground_animation=scene).extras["foreground"] is scene


@pytest.mark.parametrize("value", ["starfield", "jellyfish", "no-such", 42, {"speed": 1},
                                   {"type": "jellyfish"}, None, ""])
def test_anything_but_a_foreground_scene_gives_none(value):
    # A backdrop scene would paint the whole frame over the UI.
    assert "starfield" in SHADER_KINDS
    assert "foreground" not in _theme(foreground_animation=value).extras


def test_budgets_default_to_a_quarter_and_are_clamped():
    assert "scene_budget" not in _theme().extras
    assert _theme(animation_budget=0.1).extras["scene_budget"] == (0.1, 0.25)
    assert _theme(foreground_animation_budget=5).extras["scene_budget"] == (0.25, 1.0)
    assert _theme(animation_budget="x").extras["scene_budget"] == (0.25, 0.25)


def test_the_config_keys_reach_the_theme():
    m = xefm_app._THEME_OVERRIDE_MAP
    assert m["foreground"] == "fg"                       # the colour, as before
    for key in ("foreground_animation", "animation_budget", "foreground_animation_budget"):
        assert m[key] == key


class _Backend:
    def __init__(self):
        self.calls = []

    def set_foreground(self, scene):
        self.calls.append(("fg", scene))

    def set_scene_budget(self, background=0.25, foreground=0.25):
        self.calls.append(("budget", background, foreground))


def test_a_theme_switch_pushes_the_foreground_and_the_budgets():
    app = xefm_app.XeFMApp.__new__(xefm_app.XeFMApp)
    app.backend = _Backend()
    t = _theme(foreground_animation=SCENE, foreground_animation_budget=0.4)
    app._apply_foreground(t)
    app._apply_scene_budget(t)
    plain = _theme()
    app._apply_foreground(plain)
    app._apply_scene_budget(plain)
    assert app.backend.calls == [("fg", t.extras["foreground"]), ("budget", 0.25, 0.4),
                                 ("fg", None), ("budget", 0.25, 0.25)]
