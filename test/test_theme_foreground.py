"""A theme's scene over the UI (foreground_animation) and each scene's share of
the GPU (animation_budget, foreground_animation_budget)."""
import pytest

from puikit import Shader
from puikit.backends._metal import HAVE_METAL, MetalBackground

from xefm import app as xefm_app
from xefm.background_shaders import FOREGROUND_KINDS, SHADER_KINDS

INK = (200, 224, 245)


def _theme(**kw):
    return xefm_app._theme((20, 24, 40), INK, (120, 120, 140), (90, 160, 255),
                           (30, 34, 50), (60, 80, 120), **kw)


def test_a_foreground_name_resolves_to_a_shader_in_the_theme_ink():
    t = _theme(foreground_animation="jellyfish")
    fg = t.extras["foreground"]
    assert isinstance(fg, Shader) and fg.ink == INK
    assert fg.source_glsl == FOREGROUND_KINDS["jellyfish"]["source_glsl"]


def test_a_params_dict_carries_speed_opacity_and_colour():
    fg = _theme(foreground_animation={"type": "jellyfish", "speed": 2.0, "opacity": 0.5,
                                      "color": (1, 2, 3)}).extras["foreground"]
    assert (fg.speed, fg.opacity, fg.ink) == (2.0, 0.5, (1, 2, 3))


@pytest.mark.parametrize("value", ["starfield", "no-such", 42, {"speed": 1}, None, ""])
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
    t = _theme(foreground_animation="jellyfish", foreground_animation_budget=0.4)
    app._apply_foreground(t)
    app._apply_scene_budget(t)
    plain = _theme()
    app._apply_foreground(plain)
    app._apply_scene_budget(plain)
    assert app.backend.calls == [("fg", t.extras["foreground"]), ("budget", 0.25, 0.4),
                                 ("fg", None), ("budget", 0.25, 0.25)]


# --- the scenes themselves ------------------------------------------------------

metal_only = pytest.mark.skipif(not HAVE_METAL, reason="Metal unavailable")


@metal_only
@pytest.mark.parametrize("kind", sorted(FOREGROUND_KINDS))
def test_a_foreground_scene_leaves_most_of_the_window_clear(kind):
    r = MetalBackground()
    r.transparent = True
    assert r.set_shader(Shader(ink=INK, **FOREGROUND_KINDS[kind])), r.error
    covered = []
    for t in range(0, 200, 10):
        px = MetalBackground.texture_pixels(r.render_to_texture(320, 200, float(t)))
        alphas = px[3::4]
        covered.append(sum(1 for a in alphas if a) / len(alphas))
        assert max(alphas) <= 160, f"{kind} covers the UI too strongly at t={t}"
    assert max(covered) > 0.005, f"{kind} never draws anything"
    assert max(covered) < 0.15, f"{kind} covers too much of the window"


@metal_only
@pytest.mark.parametrize("kind", sorted(FOREGROUND_KINDS))
def test_a_foreground_scene_is_premultiplied(kind):
    r = MetalBackground()
    r.transparent = True
    assert r.set_shader(Shader(ink=INK, **FOREGROUND_KINDS[kind]))
    px = MetalBackground.texture_pixels(r.render_to_texture(320, 200, 147.0))
    for i in range(0, len(px), 4):
        b, g, rr, a = px[i], px[i + 1], px[i + 2], px[i + 3]
        assert max(b, g, rr) <= a + 1           # no colour where nothing covers


# Compiling HLSL with a cold cache runs past the 10 s default in a Windows
# guest, as it does for the backgrounds (test_background_shaders).
@pytest.mark.timeout(240)
def test_a_foreground_scene_compiles_as_hlsl():
    import sys
    if sys.platform != "win32":
        pytest.skip("Windows only")
    from puikit.backends._d3d_shader import HAVE_D3D_SHADER, D3DShaderBackground
    if not HAVE_D3D_SHADER:
        pytest.skip("D3D unavailable")
    for kind, fields in FOREGROUND_KINDS.items():
        r = D3DShaderBackground()
        r.transparent = True
        try:
            assert r.set_shader(Shader(ink=INK, **fields)), f"{kind}: {r.error}"
            px = r.render_pixels(320, 200, 147.0)
            assert px is not None and max(px[3::4]) > 0, f"{kind} drew nothing"
        finally:
            r.close()
