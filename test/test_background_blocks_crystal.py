"""The Blocks and Crystal background scenes: their options, the closed forms
that keep them stateless, and what they draw.

The promises every background makes (compiles, animates, freezes at speed 0,
vanishes at zero fade, follows the ink) are in test_background_shaders.py.

Run with: python -m pytest test/test_background_blocks_crystal.py -v
"""

import math
import re
import unittest

import pytest

from puikit.background import Pass, Scene, Shader, Target
from puikit.backends._metal import HAVE_METAL, MetalBackground

from xefm import app as xefm_app
from xefm import background_blocks as blocks
from xefm import background_crystal as crystal

metal_only = pytest.mark.skipif(not HAVE_METAL, reason="Metal unavailable")


def _consts(source):
    return dict(re.findall(r"const\s+(?:int|float)\s+(\w+)\s*=\s*([^;]+);",
                           source))


class BlocksMotion(unittest.TestCase):
    """The prototype integrated each column's speed every frame. The port
    replaces that with closed forms; these check they integrate what they say."""

    @staticmethod
    def _surge_integral(t, a, b):
        # The shader's surge_integral, in Python.
        psi = 0.5 * (a * t + b - 0.5 * math.pi)
        f = (924 * psi + 792 * math.sin(2 * psi) + 247.5 * math.sin(4 * psi)
             + 73.3333 * math.sin(6 * psi) + 16.5 * math.sin(8 * psi) + 2.4 * math.sin(10 * psi)
             + 0.166667 * math.sin(12 * psi))
        return f / 4096 * 2 / a

    def test_the_surge_integral_integrates_s_to_the_sixth(self):
        for a, b in ((0.05, 0.3), (0.12, 4.0), (0.17, 2.2)):
            for t in (0.0, 13.0, 77.7, 400.0):
                h = 1e-3
                speed = (self._surge_integral(t + h, a, b) - self._surge_integral(t - h, a, b)) / (2 * h)
                s = 0.5 + 0.5 * math.sin(a * t + b)
                self.assertAlmostEqual(speed, s ** 6, places=4)

    def test_columns_are_mostly_slow_with_occasional_surges(self):
        # The motion crftwr asked for: speed = SLOW + SURGE s^6 is near its floor
        # most of the time and well above it only briefly.
        body = _consts(blocks.BLOCKS_BODY)
        slow, surge = float(body["SLOW"]), float(body["SURGE"])
        speeds = [slow + surge * (0.5 + 0.5 * math.sin(0.1 * t)) ** 6 for t in range(0, 6283)]
        quick = sum(1 for v in speeds if v > 0.5 * (slow + surge)) / len(speeds)
        self.assertLess(quick, 0.25)
        self.assertGreater(max(speeds), 10 * min(speeds))

    def test_the_swell_integrates_its_rate(self):
        def swell(t):
            s2 = 0.375 * t - 0.5 * math.cos(0.07 * t) / 0.07 - 0.125 * math.sin(0.14 * t) / 0.14
            return 0.3 * (0.35 * t + 1.3 * s2)
        for t in (0.0, 30.0, 100.0):
            h = 1e-3
            rate = (swell(t + h) - swell(t - h)) / (2 * h)
            want = 0.3 * (0.35 + 1.3 * (0.5 + 0.5 * math.sin(0.07 * t)) ** 2)
            self.assertAlmostEqual(rate, want, places=5)


class Options(unittest.TestCase):

    def test_blocks_options_are_baked_and_clamped(self):
        fields = blocks.blocks_shader(leaks=9, motion=-1, camera="fast")
        consts = _consts(fields["source_glsl"])
        self.assertEqual(float(consts["LEAK_RATE"]), 3.0)
        self.assertEqual(float(consts["BOB"]), 0.0)
        self.assertEqual(float(consts["CAM_SPEED"]), 1.0)
        self.assertEqual(blocks.blocks_look().level, blocks.DEFAULT_BRIGHTNESS)
        self.assertEqual(blocks.blocks_look(brightness=0.7).level, 0.7)
        self.assertEqual(fields["idle"], "freeze")

    def test_crystal_brings_its_volume_lens_and_frame_rate(self):
        fields = crystal.crystal_shader(brightness=0.8, focus=0)
        self.assertIn(Target("rock", size=crystal.VOLUME_SIZE), fields["targets"])
        self.assertEqual(fields["passes"][0], Pass("puikit_bg_bake", "rock", once=True))
        self.assertEqual(fields["passes"][1].inputs, ("rock",))
        look = crystal.crystal_look(brightness=0.8, focus=0)
        self.assertEqual((look.level, look.dof), (0.8, 0.0))      # focus 0 turns it off
        self.assertGreater(crystal.crystal_look().dof, 0.0)
        self.assertEqual(fields["frame_rate"], crystal.FRAME_RATE)
        self.assertIn("puikit_bg_bake", fields["source_glsl"])

    def test_one_source_for_every_backend(self):
        # GLSL alone: PuiKit translates it for Metal and Direct3D.
        for fields in (blocks.blocks_shader(), crystal.crystal_shader()):
            self.assertEqual(fields["source"], "")
            self.assertIsNone(fields.get("source_hlsl"))
        self.assertEqual(crystal.crystal_shader()["source_glsl"].count("const vec4 CRY_POS[12]"), 1)

    def test_the_blocks_frame_passes_feed_the_slots_the_scene_reads(self):
        fields = blocks.blocks_shader()
        scene = next(p for p in fields["passes"] if p.entry == "puikit_bg_fragment")
        names = dict((int(k), v) for k, v in
                     re.findall(r"uniform sampler2D puikit_s(\d+)_(\w+);", blocks.BLOCKS_BODY))
        self.assertEqual(names, dict(enumerate(scene.inputs)))
        self.assertEqual({t.name for t in fields["targets"]} & set(names.values()), set(names.values()))

    def test_the_crystal_layout_is_twelve_leaning_crystals(self):
        layout = crystal.crystal_layout()
        self.assertEqual(len(layout), 12)
        for pos, rows, size in layout:
            # World-to-local is a rotation: orthonormal rows.
            for i in range(3):
                for j in range(3):
                    d = sum(rows[i][k] * rows[j][k] for k in range(3))
                    self.assertAlmostEqual(d, 1.0 if i == j else 0.0, places=6)
            self.assertGreater(pos[1], 0.0)                          # on the rock top
            self.assertLess(size[0], 0.06)                           # small: the approved size

    def test_the_themes_are_built_in(self):
        themes = dict(xefm_app.THEMES)
        bg = themes["Crystal"].extras["background"]
        self.assertIsInstance(bg, Scene)
        # Its desktop version draws its own lens (xefm.background_mobile).
        self.assertEqual(bg.graph.passes[-1].label, "ml_final")
        # Each is a render graph; the theme's colours reach it as parameters.
        bg = themes["Blocks"].extras["background"]
        self.assertIsInstance(bg, Scene)
        self.assertEqual(bg.graph.passes[-1].label, "lens_composite")
        self.assertEqual(bg.params["ink"], (99 / 255, 214 / 255, 1.0, 1.0))
        self.assertEqual(bg.params["backdrop"], (10 / 255, 22 / 255, 38 / 255, 1.0))

    def test_blocks_options_are_graph_parameters_and_clamped(self):
        graph = blocks.blocks_graph(leaks=9, motion=-1, camera="fast", brightness=0.7)
        defaults = {p.name: p.default for p in graph.params}
        self.assertEqual((defaults["leaks"], defaults["motion"], defaults["camera"]),
                         (3.0, 0.0, 1.0))
        self.assertEqual(set(defaults) & {"ink", "backdrop"}, {"ink", "backdrop"})
        # The source is the same whatever a theme sets: one bundle serves them all.
        self.assertEqual({p.fragment_source for p in graph.pipelines},
                         {p.fragment_source for p in blocks.blocks_graph().pipelines})
        fields = blocks.blocks_scene()
        self.assertEqual((fields["idle"], fields["resolution_scale"]),
                         ("freeze", blocks.RESOLUTION_SCALE))


@metal_only
class Rendering(unittest.TestCase):

    def _frame(self, fields, t=20.0, ink=(99, 214, 255), backdrop=(10, 22, 38), w=160, h=100):
        r = MetalBackground()
        self.assertTrue(r.set_shader(Shader(ink=ink, backdrop=backdrop, **fields)), r.error)
        return MetalBackground.texture_pixels(r.render_to_texture(w, h, t))

    def test_both_scenes_draw_pictures_under_the_ceiling(self):
        for fields in (blocks.blocks_shader(), crystal.crystal_shader()):
            px = self._frame(fields)
            distinct = {bytes(px[i:i + 3]) for i in range(0, len(px), 4)}
            self.assertGreater(len(distinct), 200)
            self.assertLessEqual(max(px[i] for i in range(len(px)) if i % 4 != 3), 128)

    def test_the_crystal_glass_follows_the_ink(self):
        fields = crystal.crystal_shader(brightness=1.0)
        cyan = self._frame(fields, ink=(88, 199, 222), backdrop=(21, 24, 27))
        amber = self._frame(fields, ink=(222, 150, 60), backdrop=(21, 24, 27))
        self.assertNotEqual(bytes(cyan), bytes(amber))

    def test_the_crystal_depth_of_field_blurs(self):
        sharp = self._frame(crystal.crystal_shader(focus=0, brightness=1.0), w=200, h=125)
        soft = self._frame(crystal.crystal_shader(brightness=1.0), w=200, h=125)
        def detail(px, w=200):
            return sum(abs(px[i] - px[i + 4]) for i in range(0, len(px) - 4, 4) if (i // 4) % w != w - 1)
        self.assertGreater(detail(sharp), detail(soft) * 1.1)


@metal_only
class BlocksGraphParity(unittest.TestCase):
    """The render graph draws what the Shader draws: the same frame, option
    for option and in the theme's colours, at the same time and seed."""

    W, H = 160, 100
    INK, BACKDROP = (99, 214, 255), (10, 22, 38)

    def _graph_frame(self, graph, t, seed):
        from puikit import gpu
        from puikit.gpu import graph as g

        from xefm.background_graph import theme_params
        try:
            dev = gpu.Device()
        except gpu.GpuError as e:
            self.skipTest(f"no GPU device: {e}")
        runner = g.GraphRunner(graph, g.ParamState(
            graph.params, theme_params(graph, self.INK, self.BACKDROP)))
        px = dev.read_texture(g.render(dev, graph, self.W, self.H, time=t, seed=seed,
                                       runner=runner))
        out = bytearray()
        for i in range(0, len(px), 4):      # premultiplied, over the backdrop
            a = px[i + 3] / 255
            out += bytes(min(255, round(self.BACKDROP[k] * (1 - a) + px[i + k]))
                         for k in range(3))
        return out

    def _shader_frame(self, fields, t, seed):
        r = MetalBackground()
        self.assertTrue(r.set_shader(Shader(ink=self.INK, backdrop=self.BACKDROP, **fields)),
                        r.error)
        bgra = MetalBackground.texture_pixels(r.render_to_texture(self.W, self.H, t, 1.0,
                                                                  seed=seed))
        return bytes(b for i in range(0, len(bgra), 4)
                     for b in (bgra[i + 2], bgra[i + 1], bgra[i]))

    def test_the_graph_matches_the_shader(self):
        for options, t, seed in (({}, 20.0, 123.0),
                                 ({"leaks": 2, "leak_strength": 1.5, "motion": 0.5,
                                   "camera": 2, "exposure": 2, "brightness": 0.8}, 100.0, 7.0)):
            with self.subTest(options=options):
                a = self._shader_frame(blocks.blocks_shader(**options), t, seed)
                b = self._graph_frame(blocks.blocks_graph(**options), t, seed)
                self.assertLessEqual(max(abs(x - y) for x, y in zip(a, b)), 2)


if __name__ == "__main__":
    unittest.main()
