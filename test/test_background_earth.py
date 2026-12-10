"""The Earth background scene: its options, its assets, and what it draws.

The scene-wide promises every background makes (compiles, animates, freezes at
speed 0, vanishes at zero fade) are in test_background_shaders.py, which covers
``earth`` with the rest. These are the ones only this scene makes — it is a
picture, built from textures and a lens, driven by time alone.

Run with: python -m pytest test/test_background_earth.py -v
"""

import re
import unittest
from dataclasses import replace

import pytest

from puikit import _platform_image
from puikit.background import Scene, Shader
from puikit.backends._metal import HAVE_METAL, MetalBackground

from xefm import app as xefm_app
from xefm import background_earth as earth
from xefm.background_lens import Look
from xefm.background_shaders import SCENE_OPTIONS, SHADER_KINDS

metal_only = pytest.mark.skipif(not HAVE_METAL, reason="Metal unavailable")

_BACKDROP = (6, 10, 20)


def _capped(lens, level=earth.DEFAULT_BRIGHTNESS):
    """A preset as the scene uses it: under its brightness ceiling."""
    return replace(lens, level=level)


def _consts(source):
    return dict(re.findall(r"(?:constant|static const|const)\s+(?:int|float)\s+(\w+)\s*=\s*([^;]+);",
                           source))


class Options(unittest.TestCase):

    def test_defaults_pick_shots_and_lenses_at_random(self):
        fields = earth.earth_shader()
        consts = _consts(fields["source_glsl"])
        self.assertEqual(consts["SHOT"].strip(), "-1")
        self.assertEqual(earth.earth_looks(), tuple(map(_capped, earth.LENSES.values())))
        self.assertEqual(int(consts["LENS_COUNT"]), len(earth.LENSES))
        self.assertEqual(int(consts["LENS_LOOK_COUNT"]), len(earth.LENSES))
        # The camera and the look change together.
        self.assertEqual(float(consts["SHOT_SECONDS"]), float(consts["LENS_PERIOD"]))
        self.assertEqual(float(consts["TRANSITION"]), float(consts["LENS_TRANSITION"]))
        self.assertEqual(fields["idle"], "freeze")
        self.assertEqual(fields["textures"], earth.TEXTURES)

    def test_there_are_hundreds_of_scenes(self):
        variants = int(_consts(earth.EARTH_BODY)["VARIANTS"])
        self.assertEqual(variants, earth.VARIANTS)
        self.assertGreaterEqual(len(earth.SHOTS) * variants * len(earth.LENSES), 300)

    def test_a_named_shot_is_held(self):
        for name in earth.SHOTS:
            consts = _consts(earth.earth_shader(shot=name)["source_glsl"])
            self.assertEqual(consts["SHOT"].strip(), str(earth.SHOT_COLUMNS[name]), name)

    def test_an_unknown_shot_cycles(self):
        self.assertEqual(_consts(earth.earth_shader(shot="moon")["source_glsl"])["SHOT"].strip(), "-1")

    def test_lens_by_name_by_dict_by_list_and_fallback(self):
        self.assertEqual(earth.earth_looks("Film"), (_capped(earth.LENSES["film"]),))
        self.assertEqual(_consts(earth.earth_shader(lens="Film")["source_glsl"])["LENS_COUNT"].strip(),
                         "1")
        (tuned,) = earth.earth_looks({"preset": "film", "grain": 0.0})
        self.assertEqual(tuned.grain, 0.0)
        self.assertEqual(tuned.halation, earth.LENSES["film"].halation)
        self.assertEqual(earth.earth_looks(["film", "nope", "crt"]),
                         (_capped(earth.LENSES["film"]), _capped(earth.LENSES["crt"])))
        some = earth.earth_shader(lens=["film", "nope", "crt"])
        self.assertEqual(_consts(some["source_glsl"])["LENS_COUNT"].strip(), "2")
        # The scene cannot be shown without a lens, so nothing bad leaves it lensless.
        for bad in ("no-such-lens", {"no_such_field": 1}, 42, []):
            looks = earth.earth_looks(bad)
            self.assertTrue(looks and all(isinstance(l, Look) for l in looks), bad)

    def test_the_replaced_looks_names_open_their_replacements(self):
        # cyanotype and night-vision were dropped (one colour flattened the
        # Earth); a theme naming one gets the look that replaced it.
        self.assertEqual(earth.earth_looks("cyanotype"), (_capped(earth.LENSES["duotone"]),))
        self.assertEqual(earth.earth_looks(" Night-Vision "), (_capped(earth.LENSES["bleach"]),))
        (tuned,) = earth.earth_looks({"preset": "night-vision", "grain": 0.0})
        self.assertEqual((tuned.grain, tuned.saturation), (0.0, earth.LENSES["bleach"].saturation))
        self.assertFalse(set(earth.LENS_ALIASES) & set(earth.LENSES))   # not in "auto"

    def test_numbers_are_clamped_and_bad_ones_default(self):
        consts = _consts(earth.earth_shader(clouds=99, exposure="bright")["source_glsl"])
        self.assertEqual(float(consts["CLOUD_H"]), 8.0)
        self.assertEqual(float(consts["EXPOSURE"]), earth.DEFAULT_EXPOSURE)

    def test_brightness_is_the_ceiling_of_every_look(self):
        self.assertEqual({l.level for l in earth.earth_looks()}, {earth.DEFAULT_BRIGHTNESS})
        self.assertEqual(earth.earth_looks("film", brightness=0.8)[0].level, 0.8)
        self.assertEqual(earth.earth_looks("film", brightness=7)[0].level, 1.0)

    def test_one_source_for_every_backend(self):
        # GLSL alone: PuiKit translates it for Metal and Direct3D.
        fields = earth.earth_shader(shot="rise", clouds=1.5, exposure=0.7)
        self.assertEqual(fields["source"], "")
        self.assertIsNone(fields.get("source_hlsl"))
        consts = _consts(fields["source_glsl"])
        self.assertEqual(float(consts["CLOUD_H"]), 1.5)
        self.assertEqual(float(consts["EXPOSURE"]), 0.7)

    def test_the_frame_passes_feed_the_slots_the_scene_reads(self):
        # The scene pass reads the textures, then what the passes ahead of it
        # computed, at the slots its source names (puikit_s<slot>_<name>).
        fields = earth.earth_shader()
        scene = next(p for p in fields["passes"] if p.entry == "puikit_bg_fragment")
        names = dict((int(k), v) for k, v in
                     re.findall(r"uniform sampler2D puikit_s(\d+)_(\w+);", earth.EARTH_INPUTS_SHADER))
        self.assertEqual(names, dict(enumerate(scene.inputs)))
        targets = {t.name for t in fields["targets"]}
        for p in fields["passes"]:
            if p.output and p.output in names.values():
                self.assertIn(p.output, targets)

    def test_every_shot_name_has_a_table_column(self):
        # One column per one-slot scene, two (a half each) per two-slot scene.
        lon = re.search(r"SHOT_LON\[(\d+)\]", earth.EARTH_BODY)
        self.assertEqual(int(lon.group(1)), earth.REGULAR_SHOTS + 2 * earth.LONG_SHOTS)
        consts = _consts(earth.EARTH_BODY)
        self.assertEqual(int(consts["REGULAR_SHOTS"]), earth.REGULAR_SHOTS)
        self.assertEqual(int(consts["LONG_SHOTS"]), earth.LONG_SHOTS)
        part = re.search(r"SHOT_PART\[\d+\]\s*=\s*int\[\d+\]\(([^)]*)\)", earth.EARTH_BODY)
        parts = [int(v) for v in part.group(1).split(",")]
        self.assertEqual(parts, [0] * earth.REGULAR_SHOTS + [1, 2] * earth.LONG_SHOTS)

    def test_a_two_slot_scene_takes_an_even_slot_and_the_next(self):
        firsts = {earth.SHOT_COLUMNS[n] for n in earth.SHOTS[earth.REGULAR_SHOTS:]}
        seen = 0
        for seed in range(300):
            for slot in range(-4, 12):
                col, var = earth.scene_at(slot, seed, 10)
                if col in firsts:
                    seen += 1
                    self.assertEqual(slot % 2, 0)
                    self.assertEqual(earth.scene_at(slot + 1, seed, 10), (col + 1, var))
                elif col >= earth.REGULAR_SHOTS:
                    self.assertEqual(earth.scene_at(slot - 1, seed, 10), (col - 1, var))
        self.assertGreater(seen, 100)


class ThemeResolution(unittest.TestCase):

    def _resolve(self, animation):
        return xefm_app._resolve_background(animation, None, color=(200, 200, 200),
                                            backdrop=_BACKDROP)

    def test_scene_options_reach_the_graph(self):
        bg = self._resolve({"type": "earth", "shot": "leo", "lens": "crt", "speed": 0.5})
        self.assertIsInstance(bg, Scene)
        self.assertEqual(bg.label, "earth")
        self.assertEqual(bg.speed, 0.5)
        self.assertEqual(bg.backdrop, _BACKDROP)
        defaults = {p.name: p.default for p in bg.graph.params}
        self.assertEqual(defaults["shot"], earth.SHOT_COLUMNS["leo"])
        # The lens is the look table's data, not the source's: one source for
        # every theme, so a shader bundle holds it once.
        built = earth.earth_graph(shot="leo", lens="crt")
        self.assertEqual([b.data for b in bg.graph.buffers], [b.data for b in built.buffers])
        plain = earth.earth_graph()
        self.assertEqual({p.fragment_source for p in bg.graph.pipelines},
                         {p.fragment_source for p in plain.pipelines})
        self.assertNotEqual(bg.graph.buffers[0].data, plain.buffers[0].data)

    def test_the_bare_name_uses_the_registry_defaults(self):
        bg = self._resolve("earth")
        built = SHADER_KINDS["earth"]
        self.assertIs(bg.graph, built["graph"])
        self.assertEqual(bg.resolution_scale, earth.RESOLUTION_SCALE)
        self.assertEqual(bg.idle, "freeze")

    def test_options_of_one_scene_do_not_leak_into_another(self):
        # ``lens`` means nothing to the wave; it is ignored, not an error.
        bg = self._resolve({"type": "wave", "lens": "crt"})
        self.assertEqual([p.fragment_source for p in bg.graph.pipelines],
                         [p.fragment_source for p in self._resolve("wave").graph.pipelines])
        self.assertEqual(SCENE_OPTIONS["earth"][0], earth.OPTIONS)

    def test_the_earth_theme_is_built_in(self):
        names = [name for name, _theme in xefm_app.THEMES]
        self.assertIn("Earth", names)
        theme = dict(xefm_app.THEMES)["Earth"]
        bg = theme.extras["background"]
        self.assertIsInstance(bg, Scene)
        self.assertTrue(bg.graph.passes)
        self.assertEqual(bg.backdrop, (6, 10, 20))     # mixed over the theme navy


class Assets(unittest.TestCase):

    def test_every_texture_ships_and_decodes(self):
        for tex in earth.TEXTURES:
            path = tex.path
            self.assertTrue(earth.Path(path).is_file(), path)
            if _platform_image.extensions():           # an OS decoder to ask
                raster = _platform_image.decode(path)
                self.assertIsNotNone(raster, path)
                self.assertEqual(raster.width, raster.height * 2, path)   # equirectangular

    def test_the_sources_are_credited(self):
        notes = (earth.ASSET_DIR / "SOURCES.md").read_text(encoding="utf-8")
        self.assertIn("NASA", notes)


@metal_only
class Rendering(unittest.TestCase):

    def _frame(self, fields, elapsed=5.0, ink=(200, 224, 245), w=160, h=100, seed=0.0):
        r = MetalBackground()
        self.assertTrue(r.set_shader(Shader(ink=ink, backdrop=_BACKDROP, **fields)), r.error)
        return MetalBackground.texture_pixels(r.render_to_texture(w, h, elapsed, seed=seed))

    def test_the_scene_ignores_ink(self):
        # Physically coloured, by decision: the planet does not take the palette's hue.
        fields = earth.earth_shader(shot="day")
        self.assertEqual(bytes(self._frame(fields, ink=(200, 224, 245))),
                         bytes(self._frame(fields, ink=(51, 245, 121))))

    @staticmethod
    def _disc(px, w=160):
        """Centroid and area of the lit planet — the pixels well above the sky."""
        xs, ys = [], []
        for i in range(0, len(px), 4):
            if px[i] + px[i + 1] + px[i + 2] > 240:
                xs.append((i // 4) % w)
                ys.append((i // 4) // w)
        n = max(len(xs), 1)
        return sum(xs) / n, sum(ys) / n, len(xs)

    @staticmethod
    def _shot(slot, seed, lenses=len(earth.LENSES)):
        """The table column the scene picks for ``slot`` — see ``scene_of``."""
        return earth.scene_at(slot, seed, lenses)[0]

    def test_auto_moves_to_the_next_scene(self):
        # Pure function of time: one scene in a slot, another a period on.
        fields = earth.earth_shader(lens="clean")
        seed = next(s for s in range(5000)
                    if {self._shot(0, s, 1), self._shot(1, s, 1)} == {0, 2})   # day, crescent
        a = self._disc(self._frame(fields, 5.0, seed=seed))
        b = self._disc(self._frame(fields, 5.0 + earth.SHOT_SECONDS, seed=seed))
        self.assertGreater(abs(a[2] - b[2]), a[2] // 3 + b[2] // 3, "the scene did not change")

    def test_a_new_seed_is_a_new_scene(self):
        # What the backend's reseed on launch and on wake turns into: the same
        # moment of the clock shows a different scene.
        fields = earth.earth_shader(lens="clean")
        seed = next(s for s in range(1, 200) if self._shot(0, s, 1) != self._shot(0, 0, 1))
        self.assertNotEqual(self._disc(self._frame(fields, 5.0, seed=0.0)),
                            self._disc(self._frame(fields, 5.0, seed=seed)))

    def test_a_held_shot_drifts_slowly(self):
        # Every scene moves: a held shot keeps its subject, but over half a minute
        # the camera has visibly moved — slowly, nothing like a cut.
        fields = earth.earth_shader(shot="day", lens="clean")
        a = self._disc(self._frame(fields, 5.0))
        b = self._disc(self._frame(fields, 35.0))
        moved = abs(a[2] - b[2]) / a[2] + (abs(a[0] - b[0]) + abs(a[1] - b[1])) / 160
        self.assertGreater(moved, 0.05)
        self.assertLess(moved, 0.5)

    @staticmethod
    def _brightest(px):
        return max(max(px[i], px[i + 1], px[i + 2]) for i in range(0, len(px), 4))

    def test_a_far_move_dips_through_dark(self):
        # Day to crescent turns the sun more than two radians round the view:
        # flown in 18 s that whips the light across the planet, so the picture
        # fades out, cuts in the dark and fades in on the next scene instead.
        fields = earth.earth_shader(lens="clean")
        seed = next(s for s in range(5000)
                    if (self._shot(0, s, 1), self._shot(1, s, 1)) == (0, 2))   # day -> crescent
        hold = earth.SHOT_SECONDS - earth.TRANSITION
        self.assertGreater(self._brightest(self._frame(fields, hold + 1.0, seed=seed)), 40)
        self.assertLessEqual(self._brightest(self._frame(fields, hold + earth.TRANSITION / 2,
                                                         seed=seed)), 2)
        self.assertGreater(self._brightest(self._frame(fields, earth.SHOT_SECONDS - 1.0,
                                                       seed=seed)), 40)

    def test_a_close_move_is_flown(self):
        # A held shot moves back over its own drift: slow enough to fly, so the
        # picture never goes dark between its scenes.
        fields = earth.earth_shader(shot="day", lens="clean")
        hold = earth.SHOT_SECONDS - earth.TRANSITION
        for x in (0.25, 0.5, 0.75):
            px = self._frame(fields, hold + earth.TRANSITION * x)
            self.assertGreater(self._brightest(px), 40, x)

    def test_a_reseed_dips_instead_of_sweeping(self):
        # The old seed's scene fades out, the new one's fades in: no six-second
        # rush from one composition to another.
        fields = earth.earth_shader(lens="clean")
        r = MetalBackground()
        self.assertTrue(r.set_shader(Shader(ink=(200, 224, 245), backdrop=_BACKDROP, **fields)),
                        r.error)

        def frame(mix):
            return MetalBackground.texture_pixels(
                r.render_to_texture(160, 100, 5.0, seed=7.0, seed_prev=3.0, seed_mix=mix))

        self.assertEqual(bytes(frame(0.0)), bytes(self._frame(fields, 5.0, seed=3.0)))
        self.assertLessEqual(self._brightest(frame(0.5)), 2)
        self.assertEqual(bytes(frame(1.0)), bytes(self._frame(fields, 5.0, seed=7.0)))

    def test_no_pixel_passes_the_ceiling(self):
        # Whatever the shot and the look — the sunlit disc, the glint, the
        # duotone's contrast — file names never sit on more than 35% of white.
        for shot in ("day", "glint", "rise"):
            for lens in ("clean", "duotone", "flare"):
                px = self._frame(earth.earth_shader(shot=shot, lens=lens))
                brightest = max(max(px[i], px[i + 1], px[i + 2]) for i in range(0, len(px), 4))
                self.assertLessEqual(brightest, 90, (shot, lens))

    def test_exposure_scales_the_picture(self):
        dim = self._frame(earth.earth_shader(shot="day", exposure=0.3))
        bright = self._frame(earth.earth_shader(shot="day", exposure=2.0))
        self.assertGreater(sum(bright[0::4]), sum(dim[0::4]) * 1.3)


if __name__ == "__main__":
    unittest.main()


@metal_only
@pytest.mark.parametrize("name", earth.SHOTS)
def test_every_shot_draws_a_picture(name):
    # One test per shot, not one for all sixteen: each frame decodes the
    # textures and bakes afresh (about half a second in the macOS VM), and
    # sixteen in one test reached the 10 s timeout with the other guests busy
    # - pytest-timeout then killed the worker (1.17.0rc2 release-test).
    case = Rendering()
    px = case._frame(earth.earth_shader(shot=name))
    distinct = {bytes(px[i:i + 3]) for i in range(0, len(px), 4)}
    assert len(distinct) > 200, f"{name} drew a flat frame"


@metal_only
@pytest.mark.parametrize("name", earth.LENSES)
def test_every_lens_draws(name):
    # One test per lens, for the reason the shots have one each.
    px = Rendering()._frame(earth.earth_shader(shot="rise", lens=name))
    assert max(px[i] for i in range(0, len(px), 4)) > 40, name


@metal_only
class GraphParity(unittest.TestCase):
    """The render graph draws what the Shader draws: the same frame, option
    for option, at the same time and seed."""

    W, H = 160, 100

    def _graph_frame(self, graph, t, seed):
        from puikit import gpu
        from puikit.gpu import graph as g
        try:
            dev = gpu.Device()
        except gpu.GpuError as e:
            self.skipTest(f"no GPU device: {e}")
        runner = g.GraphRunner(graph, g.ParamState(graph.params, None))
        px = dev.read_texture(g.render(dev, graph, self.W, self.H, time=t, seed=seed,
                                       runner=runner))
        out = bytearray()
        for i in range(0, len(px), 4):      # premultiplied, over the backdrop
            a = px[i + 3] / 255
            out += bytes(min(255, round(_BACKDROP[k] * (1 - a) + px[i + k])) for k in range(3))
        return out

    def _shader_frame(self, fields, t, seed):
        r = MetalBackground()
        self.assertTrue(r.set_shader(Shader(backdrop=_BACKDROP, **fields)), r.error)
        bgra = MetalBackground.texture_pixels(r.render_to_texture(self.W, self.H, t, 1.0,
                                                                  seed=seed))
        return bytes(b for i in range(0, len(bgra), 4)
                     for b in (bgra[i + 2], bgra[i + 1], bgra[i]))

    def test_the_graph_matches_the_shader(self):
        for options, t, seed in (({}, 20.0, 123.0),
                                 ({"shot": "glint", "lens": "film", "clouds": 1,
                                   "exposure": 2, "brightness": 0.5}, 100.0, 7.0)):
            with self.subTest(options=options):
                a = self._shader_frame(earth.earth_shader(**options), t, seed)
                b = self._graph_frame(earth.earth_graph(**options), t, seed)
                self.assertLessEqual(max(abs(x - y) for x, y in zip(a, b)), 2)
