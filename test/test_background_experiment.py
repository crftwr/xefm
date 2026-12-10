"""What each platform draws for a scene with no experiment file (#1138)."""

import unittest
from unittest import mock

from puikit.background import Shader

from xefm import background_experiment as bx
from xefm import background_mobile as bm
from xefm.background_shaders import SCENE_OPTIONS, SHADER_KINDS, is_graph


def _apply(kind, platform):
    with mock.patch.object(bx, "_table", lambda: {}), \
            mock.patch.object(bx.sys, "platform", platform):
        return bx.apply(kind, SHADER_KINDS[kind], SCENE_OPTIONS.get(kind, ((), None))[1])


def _geometry(fields):
    """The draws of the graph's geometry pipelines (a vertex stage of their
    own), as (vertices, instances)."""
    graph = fields["graph"]
    vertex = {p.name for p in graph.pipelines
              if (p.vertex_defines or {}).get("PUIKIT_VERTEX_STAGE")}
    return [(d.count, d.instances) for p in graph.passes for d in p.draws
            if d.pipeline in vertex]


def _instances(fields):
    return max(n for _, n in _geometry(fields))


def _sources(fields):
    return [(p.source, p.fragment_source) for p in fields["graph"].pipelines]


class Defaults(unittest.TestCase):

    def test_desktop_draws_the_line_scenes_as_geometry(self):
        for kind in ("starfield", "hologram", "wave"):
            for platform in ("darwin", "win32"):
                fields = _apply(kind, platform)
                self.assertTrue(is_graph(fields), (kind, platform))
                self.assertTrue(_geometry(fields), (kind, platform))
                # The scene's own tuning stays; Pocket's frame rate does not come along.
                for key in ("frame_rate", "resolution_scale", "idle"):
                    self.assertEqual(fields.get(key), SHADER_KINDS[kind].get(key), (kind, key))

    def test_the_desktop_versions_cover_a_window_twice_as_wide(self):
        self.assertEqual(_instances(_apply("hologram", "darwin")),
                         2 * _instances(_apply("hologram", "android")))
        desk = sum(v for v, _ in _geometry(_apply("wave", "darwin")))
        pocket = sum(v for v, _ in _geometry(_apply("wave", "android")))
        self.assertGreater(desk, 1.6 * pocket)

    def test_the_look_changing_versions_stay_on_pocket(self):
        for kind in ("earth", "blocks", "rain"):
            self.assertIs(_apply(kind, "darwin"), SHADER_KINDS[kind], kind)
        for kind in ("crystal", "pelagic"):
            self.assertNotEqual(_sources(_apply(kind, "android")),
                                _sources(SHADER_KINDS[kind]), kind)

    def test_crystal_has_a_desktop_version_of_its_own(self):
        desk, pocket = _apply("crystal", "darwin"), _apply("crystal", "android")
        self.assertTrue(_geometry(desk))
        self.assertNotEqual(_sources(desk), _sources(pocket))
        self.assertNotEqual(_sources(desk), _sources(SHADER_KINDS["crystal"]))
        # The scene's own frame rate on the desktop, Pocket's on Pocket.
        self.assertEqual(desk.get("frame_rate"), SHADER_KINDS["crystal"].get("frame_rate"))
        self.assertEqual(pocket["frame_rate"], bx.POCKET_FRAME_RATE)

    def test_pelagic_is_its_geometry_version_everywhere(self):
        desk, pocket = _apply("pelagic", "darwin"), _apply("pelagic", "android")
        for fields in (desk, pocket):
            self.assertTrue(_geometry(fields))
            self.assertEqual(fields["graph"].opacity, "scene")
        self.assertEqual(desk["frame_rate"], SHADER_KINDS["pelagic"]["frame_rate"])

        def noise_baked(fields):
            return any(p.label == "pelagic_bake_noise" for p in fields["graph"].passes)
        # Only XeFM Pocket bakes the value noise (its tile repeats).
        self.assertFalse(noise_baked(desk))
        self.assertTrue(noise_baked(pocket))

    def test_pocket_keeps_its_own_sizes_and_frame_rate(self):
        fields = _apply("hologram", "android")
        self.assertEqual(_instances(fields), bm.HG_LAYERS * bm.HG_NX * bm.HG_NY)
        self.assertEqual(fields["frame_rate"], bx.POCKET_FRAME_RATE)

    def test_a_geometry_version_is_built_with_the_theme_s_options(self):
        with mock.patch.object(bx, "_table", lambda: {}):
            plain = bx.apply("crystal", SHADER_KINDS["crystal"], pocket=True)
            bright = bx.apply("crystal", SHADER_KINDS["crystal"], pocket=True,
                              options={"exposure": 2.5})
        self.assertNotEqual(_sources(plain), _sources(bright))

    def test_crystal_s_geometry_versions_take_the_theme_s_lens(self):
        def consts(options, pocket):
            with mock.patch.object(bx, "_table", lambda: {}):
                fields = bx.apply("crystal", SHADER_KINDS["crystal"], pocket=pocket,
                                  options=options)
            src = fields["graph"].pipelines[-1].fragment_source
            return [line for line in src.splitlines()
                    if line.startswith(("const float ML_LEVEL", "const float ML_DOF"))]
        for pocket in (False, True):
            self.assertEqual(consts({"brightness": 0.8, "focus": 0.0}, pocket),
                             ["const float ML_LEVEL = 0.8;", "const float ML_DOF = 0.0;"])
            self.assertEqual(consts({}, pocket),
                             ["const float ML_LEVEL = 0.5;", "const float ML_DOF = 0.014;"])

    def test_the_bundle_holds_each_platform_s_version_once(self):
        from xefm.background_graph import bundled_graphs
        names = [n for n, _ in bundled_graphs()]
        self.assertEqual(len(names), len(set(names)))
        for name in ("crystal (Pocket)", "pelagic (Pocket)", "earth (Pocket)",
                     "hologram", "hologram (Pocket)", "starfield", "wave"):
            self.assertIn(name, names)

    def test_pocket_earth_is_its_graph_rebuilt_with_the_mono_bloom(self):
        fields = _apply("earth", "android")
        self.assertTrue(is_graph(fields))
        self.assertEqual(fields["frame_rate"], bx.POCKET_FRAME_RATE)
        sources = {p.fragment_source for p in fields["graph"].pipelines}
        self.assertTrue(all("#define XEFM_LENS_MONO_BLOOM 1" in s for s in sources))
        self.assertFalse(any("XEFM_LENS_MONO_BLOOM 1" in p.fragment_source
                             for p in SHADER_KINDS["earth"]["graph"].pipelines))

    def test_every_default_has_a_program_for_metal_and_direct3d(self):
        for table, platform in ((bx.DEFAULTS, "darwin"), (bx.POCKET_DEFAULTS, "android")):
            for kind in table:
                fields = _apply(kind, platform)
                if is_graph(fields):    # one GLSL source, compiled per backend
                    continue
                shader = Shader(**fields)
                self.assertNotIn("#error", shader.program, kind)
                for entry, source in shader.hlsl_sources().items():
                    self.assertNotIn("#error", source, f"{kind}: {entry}")
