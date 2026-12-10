"""Every background drawn as a render graph draws what its Shader drew (route
A): the same frame, at the same time and seed and in the theme's colours, for
each scene and for the geometry versions each platform draws by default.

The Shader each scene was written as (``LEGACY_KINDS``) is drawn by PuiKit's
offscreen Metal path and the graph by ``puikit.gpu.graph.render`` on the same
device, so these skip where Metal is unavailable.
"""

import unittest

import pytest

from puikit.background import Shader
from puikit.backends._metal import HAVE_METAL, MetalBackground

from xefm import background_crystal as crystal
from xefm import background_pelagic as pelagic
from xefm.background_graph import graph_from_fields, theme_params
from xefm.background_mobile import VARIANTS
from xefm.background_shaders import LEGACY_KINDS, SHADER_KINDS

metal_only = pytest.mark.skipif(not HAVE_METAL, reason="Metal unavailable")

W, H = 96, 60
INK, BACKDROP = (99, 214, 255), (10, 22, 38)

#: A channel may differ by this much (rounding: the graph composites a
#: premultiplied frame over the backdrop, the Shader blends in the shader) ...
TOLERANCE = 3
#: ... and this share of the pixels by more (a sparkle on a sample's edge).
OUTLIERS = 0.01


def _graph_frame(dev, graph, t, seed):
    from puikit.gpu import graph as g
    runner = g.GraphRunner(graph, g.ParamState(graph.params,
                                               theme_params(graph, INK, BACKDROP)))
    px = dev.read_texture(g.render(dev, graph, W, H, time=t, seed=seed, runner=runner,
                                   scale=2.0))
    out = bytearray()
    for i in range(0, len(px), 4):      # premultiplied, over the backdrop
        a = px[i + 3] / 255
        out += bytes(min(255, round(BACKDROP[k] * (1 - a) + px[i + k])) for k in range(3))
    return bytes(out)


def _shader_frame(fields, t, seed):
    fields = {k: v for k, v in fields.items() if k != "frame_rate"}
    r = MetalBackground()
    if not r.set_shader(Shader(ink=INK, backdrop=BACKDROP, **fields)):
        raise AssertionError(r.error)
    bgra = MetalBackground.texture_pixels(r.render_to_texture(W, H, t, 1.0, seed=seed,
                                                              pixel_scale=2.0))
    return bytes(b for i in range(0, len(bgra), 4) for b in (bgra[i + 2], bgra[i + 1], bgra[i]))


def _variant(kind, name, **options):
    fields = VARIANTS[kind][name](LEGACY_KINDS[kind], **options)
    return {**fields, "source": "", "source_hlsl": None}


@metal_only
class GraphParity(unittest.TestCase):

    def setUp(self):
        from puikit import gpu
        try:
            self.dev = gpu.Device()
        except gpu.GpuError as e:
            self.skipTest(f"no GPU device: {e}")

    def _check(self, name, legacy, graph, times=((20.0, 123.0), (61.0, 7.0))):
        for t, seed in times:
            with self.subTest(scene=name, t=t):
                a = _shader_frame(legacy, t, seed)
                b = _graph_frame(self.dev, graph, t, seed)
                d = [abs(x - y) for x, y in zip(a, b)]
                off = sum(1 for i in range(0, len(d), 3) if max(d[i:i + 3]) > TOLERANCE)
                self.assertLessEqual(off, OUTLIERS * W * H, f"{name}: max {max(d)}")

    @pytest.mark.timeout(60)
    def test_the_line_scenes(self):
        for kind in ("wave", "rain", "starfield", "grid", "constellation", "datastream",
                     "hologram"):
            self._check(kind, LEGACY_KINDS[kind], SHADER_KINDS[kind]["graph"])

    @pytest.mark.timeout(60)
    def test_the_geometry_versions(self):
        # What the desktop draws (DEFAULTS) and what XeFM Pocket does.
        for kind, options in (("starfield", {}), ("hologram", {}), ("wave", {}),
                              ("hologram", {"aspect_max": 4.0}),
                              ("wave", {"aspect_max": 4.0})):
            legacy = _variant(kind, "mesh", **options)
            self._check(f"{kind} mesh {options}", legacy, graph_from_fields(legacy, kind))

    @pytest.mark.timeout(60)
    def test_crystal(self):
        self._check("crystal", LEGACY_KINDS["crystal"], SHADER_KINDS["crystal"]["graph"])
        options = {"exposure": 1.6, "brightness": 0.7, "focus": 0.5}
        self._check("crystal*", crystal.crystal_shader(**options),
                    crystal.crystal_graph(**options), times=((40.0, 9.0),))
        for name in ("meshlite", "desktop"):
            legacy = _variant("crystal", name)
            self._check(f"crystal {name}", legacy, graph_from_fields(legacy, "crystal"))

    @pytest.mark.timeout(60)
    def test_pelagic(self):
        times = ((20.0, 123.0), (95.0, 7.0))
        for options in ({}, {"jellyfish": 2, "exposure": 1.6, "brightness": 0.9}):
            self._check(f"pelagic {options}", pelagic.pelagic_shader(**options, mesh=False),
                        pelagic.pelagic_graph(**options), times)
        self._check("pelagic mesh", pelagic.pelagic_shader(mesh=True),
                    pelagic.pelagic_scene(mesh=True)["graph"], times)


if __name__ == "__main__":
    unittest.main()
