"""What each platform draws for a scene with no experiment file (#1138)."""

import unittest
from unittest import mock

from puikit.background import Shader

from xefm import background_experiment as bx
from xefm import background_mobile as bm
from xefm.background_shaders import SHADER_KINDS


def _apply(kind, platform):
    with mock.patch.object(bx, "_table", lambda: {}), \
            mock.patch.object(bx.sys, "platform", platform):
        return bx.apply(kind, SHADER_KINDS[kind])


def _instances(fields):
    return max(p.instances for p in fields["passes"] if p.vertex)


class Defaults(unittest.TestCase):

    def test_desktop_draws_the_line_scenes_as_geometry(self):
        for kind in ("starfield", "hologram", "wave"):
            for platform in ("darwin", "win32"):
                fields = _apply(kind, platform)
                self.assertTrue(any(p.vertex for p in fields["passes"]), (kind, platform))
                self.assertEqual(fields["source"], "")
                self.assertIsNone(fields["source_hlsl"])
                # The scene's own tuning stays; Pocket's frame rate does not come along.
                for key in ("frame_rate", "resolution_scale", "idle"):
                    self.assertEqual(fields.get(key), SHADER_KINDS[kind].get(key), (kind, key))

    def test_the_desktop_versions_cover_a_window_twice_as_wide(self):
        self.assertEqual(_instances(_apply("hologram", "darwin")),
                         2 * _instances(_apply("hologram", "android")))
        desk = sum(p.vertices for p in _apply("wave", "darwin")["passes"] if p.vertex)
        pocket = sum(p.vertices for p in _apply("wave", "android")["passes"] if p.vertex)
        self.assertGreater(desk, 1.6 * pocket)

    def test_the_look_changing_versions_stay_on_pocket(self):
        for kind in ("earth", "crystal", "blocks", "pelagic", "rain"):
            self.assertIs(_apply(kind, "darwin"), SHADER_KINDS[kind], kind)
        self.assertNotEqual(_apply("crystal", "android")["passes"],
                            SHADER_KINDS["crystal"]["passes"])

    def test_pocket_keeps_its_own_sizes_and_frame_rate(self):
        fields = _apply("hologram", "android")
        self.assertEqual(_instances(fields), bm.HG_LAYERS * bm.HG_NX * bm.HG_NY)
        self.assertEqual(fields["frame_rate"], bx.POCKET_FRAME_RATE)

    def test_every_default_has_a_program_for_metal_and_direct3d(self):
        for table, platform in ((bx.DEFAULTS, "darwin"), (bx.POCKET_DEFAULTS, "android")):
            for kind in table:
                shader = Shader(**_apply(kind, platform))
                self.assertNotIn("#error", shader.program, kind)
                for entry, source in shader.hlsl_sources().items():
                    self.assertNotIn("#error", source, f"{kind}: {entry}")
