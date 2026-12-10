"""XeFM's picture scenes as PuiKit render graphs (``puikit.gpu.graph``,
``Scene(graph=)``): one GLSL source, run on every backend from the same
SPIR-V - Metal, Direct3D 11, WebGL2 and XeFM Pocket's GL ES 3.

A scene here is a chain of fullscreen passes, each a function of the source
(``vec4 entry(vec4 pos)``, ``pos.xy`` the pixel's centre, row 0 at the top)
writing one target, as the scenes were written for PuiKit's ``Shader``. What
a pass reads is declared, not implied:

- **One uniform block per pass** (:data:`PRELUDE`, binding 0): the frame's
  built-ins - ``time``, ``resolution``, the seeds, ``pixel_scale`` - the
  pass's own ``pass_params``, and the size and slice of the target it writes
  (``pass_target``). PuiKit fills it each frame from the graph's description;
  nothing else is passed.
- **Textures at the bindings the source names** (``layout(binding = N)``):
  the scene's images and the targets of the passes before.
- **The picture premultiplied, on the screen.** PuiKit's composite puts it
  over the theme's backdrop, times the scene's opacity and idle fade.

:func:`build` turns the description (:class:`Step` per pass, the targets and
images) into the ``RenderGraph``.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from puikit import gpu
from puikit.gpu import ColorTarget
from puikit.gpu import graph as g

#: Ahead of a scene's source: GLSL 450 and the pass block. ``PUIKIT_LOOP``
#: and the like are the loop hints the scenes' sources carry (empty here: the
#: compilers SPIRV-Cross writes for decide).
PRELUDE = """#version 450
#define XEFM_GRAPH 1
#define PUIKIT_LOOP
#define PUIKIT_UNROLL
#define PUIKIT_BRANCH
layout(std140, set = 0, binding = 0) uniform XefmPass {
    vec4 pass_params;      // the pass's own four values (Step.params)
    vec2 resolution;       // the frame drawn, in pixels
    float time;            // seconds of the scene's clock
    float seed;            // the scene's seeds (PuiKit's SceneSeed)
    vec3 xefm_target;      // the target written: width, height, depth
    float xefm_slice;      // ... and the slice of a 3D one
    float seed_prev;
    float seed_mix;
    float pixel_scale;     // render pixels per point
    float opacity;         // 1: PuiKit's composite applies the scene's opacity
};
#define pass_target vec4(xefm_target, xefm_slice)
"""

#: After the source: the fragment stage's main, calling the pass's entry
#: (``XEFM_ENTRY``, defined per pipeline).
FRAGMENT_MAIN = """
layout(location = 0) out vec4 xefm_color;
void main() { xefm_color = XEFM_ENTRY(vec4(gl_FragCoord.xy, gl_FragCoord.z, 1.0)); }
"""

#: Every pass's vertex stage: one triangle over the target.
VERTEX = """#version 450
void main() {
    vec2 p = vec2(float((gl_VertexIndex << 1) & 2), float(gl_VertexIndex & 2));
    gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}
"""

#: How images are read: repeating round the globe (u), clamped at the poles
#: (v), from mipmaps - PuiKit's ``ShaderTexture`` defaults.
IMAGE_SAMPLER = g.Sampler("xefm_image", "linear",
                          ("repeat", "clamp-to-edge", "clamp-to-edge"), "linear")
#: How targets are read: linear, clamped, one level.
TARGET_SAMPLER = g.Sampler("xefm_target", "linear", "clamp-to-edge")

#: The format of an HDR target, and what a GL ES client that cannot render to
#: half floats draws instead (clipped, as the ``Shader`` scenes were there).
HDR = "rgba16float"
HDR_FALLBACK = "rgba8unorm"


@dataclass(frozen=True)
class Step:
    """One pass: ``entry`` (a function of the source) writes ``target``
    (``g.SCREEN`` for the picture), reading ``inputs`` with ``params`` as
    ``pass_params``. ``inputs`` is ``{binding: image or target name}``, or a
    tuple of names read at the source's ``puikit_s<N>_`` samplers (the N-th
    name at every sampler of slot N; :func:`build` gives them bindings).
    ``when``: every ``"frame"``, or ``"once"`` (a bake; a 3D target's runs
    once per slice).

    With ``vertex`` set the pass draws geometry: ``vertices`` x ``instances``
    vertices of ``primitive``, placed by the source's
    ``vec4 <vertex>(int vertex_id, int instance_id)`` (GL's clip space: y up
    to the target's last row, depth -w..w, as the scenes were written) and
    shaded by ``entry``, blended over what the target holds by ``blend``
    (``replace``, ``over``, ``add``, ``max``, ``add_max``) - drawn over it
    unless ``clear``. ``depth`` tests and writes the target's depth buffer.
    The vertex stage is compiled with ``PUIKIT_VERTEX_STAGE`` defined, the
    fragment stage of a geometry pass with ``PUIKIT_MESH``."""

    entry: str
    target: str
    inputs: Any = field(default_factory=dict)
    params: tuple = ()
    when: str = "frame"
    vertex: str = ""
    vertices: int = 3
    instances: int = 1
    primitive: str = "triangles"
    blend: str = "replace"
    depth: bool = False
    clear: bool = False


#: The theme's colours, for a scene that follows them: a block at binding 10
#: the graph's ``ink`` and ``backdrop`` parameters feed (:func:`theme_params`).
THEME_BINDING = 10
THEME_GLSL = """
layout(std140, set = 0, binding = 10) uniform XefmTheme {
    vec4 ink;        // the theme's foreground, 0..1 (what a Shader's ink was)
    vec4 backdrop;   // the theme's background
};
"""

#: Every scene's helpers: the picture's premultiplied output.
HELPERS_GLSL = """
vec4 xefm_premul(vec3 rgb, float a) { return vec4(rgb * a, a); }
"""

#: Ahead of a geometry pass's vertex stage source.
VERTEX_STAGE_MAIN = """
void main() {
    vec4 p = XEFM_VERTEX(gl_VertexIndex, gl_InstanceIndex);
    // The scenes place their geometry in GL's clip space; PuiKit's is Metal's
    // and Direct3D's (y down the rows, depth 0..w), which it maps for GL.
    gl_Position = vec4(p.x, -p.y, 0.5 * (p.z + p.w), p.w);
}
"""

_TOPOLOGY = {"triangles": "triangle-list", "triangle_strip": "triangle-strip",
             "lines": "line-list", "line_strip": "line-strip", "points": "point-list"}
_BLENDS = {
    "replace": None,
    "over": ColorTarget("", gpu.Blend(gpu.BlendComponent("add", "one", "one-minus-src-alpha"),
                                        gpu.BlendComponent("add", "zero", "one"))).blend,
    "add": ColorTarget("", gpu.Blend(gpu.BlendComponent("add", "one", "one"),
                                       gpu.BlendComponent("add", "zero", "one"))).blend,
    "max": ColorTarget("", gpu.BLEND_MAX).blend,
    "add_max": ColorTarget("", gpu.Blend(gpu.BlendComponent("add", "one", "one"),
                                           gpu.BlendComponent("max", "one", "one"))).blend,
}

#: The binding of each sampler slot (``puikit_s<N>_``): clear of the pass
#: block (0), the theme (10), a scene's options (11) and the lens (12-15),
#: within the 16 texture units Metal's samplers and every GL ES 3 GPU have.
_SLOT_BINDINGS = (1, 2, 3, 4, 5, 6, 7, 8, 9)

_SAMPLER_DECL = re.compile(r"^(\s*)uniform\s+(sampler2D|sampler3D)\s+(puikit_s(\d+)_\w+)\s*;",
                           re.M)
_VARYING_DECL = re.compile(r"(?<![\w)])\b(in|out)\s+(vec[234]|float|int|ivec[234])\s+(\w+)\s*;")


def _bind_samplers(source: str) -> "tuple[str, dict[int, list[int]]]":
    """``source`` with a binding on each sampler it declares bare
    (``uniform sampler2D puikit_s<N>_<name>;``): slot N's, which the samplers
    of that slot share as a ``Shader``'s passes shared its register - a pass
    reads one of them - and the bindings of each slot."""
    slots: "dict[int, list[int]]" = {}

    def bind(m: "re.Match") -> str:
        slot = int(m.group(4))
        if slot >= len(_SLOT_BINDINGS):
            raise ValueError(f"sampler slot {slot} out of range ({m.group(3)})")
        slots[slot] = [_SLOT_BINDINGS[slot]]
        return (f"{m.group(1)}layout(set = 0, binding = {_SLOT_BINDINGS[slot]}) "
                f"uniform {m.group(2)} {m.group(3)};")

    return _SAMPLER_DECL.sub(bind, source), slots


def _locate_varyings(source: str) -> str:
    """``source`` with a location on each bare ``in`` / ``out`` declaration,
    the same for the same name in both stages."""
    where: "dict[str, int]" = {}

    def locate(m: "re.Match") -> str:
        loc = where.setdefault(m.group(3), len(where))
        flat = "flat " if m.group(2).startswith(("int", "ivec")) else ""
        return f"layout(location = {loc}) {flat}{m.group(1)} {m.group(2)} {m.group(3)};"

    return _VARYING_DECL.sub(locate, source)


def _block(params: tuple, opacity: Any = 1.0) -> g.Block:
    values = tuple(float(v) for v in params)[:4]
    return g.Block({
        "pass_params": values + (0.0,) * (4 - len(values)),
        "resolution": g.RESOLUTION, "time": g.TIME, "seed": g.SEED,
        "xefm_target": g.TARGET_SIZE, "xefm_slice": g.SLICE,
        "seed_prev": g.SEED_PREV, "seed_mix": g.SEED_MIX,
        "pixel_scale": g.PIXEL_SCALE, "opacity": opacity,
    })


#: The parameters a graph may declare for the theme's colours, each a ``vec4``
#: of 0..1 sRGB values - what a ``Shader`` gets as its ``ink`` and ``backdrop``
#: uniforms, so a scene moved to a graph shades as it did.
THEME_PARAMS = ("ink", "backdrop")


def theme_params(graph: g.RenderGraph, ink, backdrop) -> dict:
    """The first values of the theme parameters ``graph`` declares
    (:data:`THEME_PARAMS`), from the theme's foreground (``ink``) and
    ``backdrop`` as RGB(A) 0-255; one that is ``None`` keeps its default."""
    colors = {"ink": ink, "backdrop": backdrop}
    out = {}
    for p in graph.params:
        c = colors.get(p.name)
        if c is not None and p.type == "vec4":
            c = tuple(c)
            out[p.name] = tuple(v / 255 for v in c[:3]) + ((c[3] / 255) if len(c) > 3 else 1.0,)
    return out


def theme_graph_params(ink=(200, 224, 245), backdrop=(16, 30, 50)) -> tuple:
    """The theme parameters (``ink``, ``backdrop``: ``vec4``, 0..1) with
    defaults from RGB 0-255."""
    return (g.Param("ink", "vec4", tuple(c / 255 for c in ink) + (1.0,)),
            g.Param("backdrop", "vec4", tuple(c / 255 for c in backdrop) + (1.0,)))


def build(source: str, steps: "list[Step]", *, targets: "tuple[g.Target, ...]" = (),
          images: "tuple[g.Image, ...]" = (), label: str = "",
          params: "tuple[g.Param, ...]" = (), buffers: "tuple[g.Buffer, ...]" = (),
          shared: "Mapping[int, Any] | None" = None, theme: bool = False,
          opacity: str = "composite") -> g.RenderGraph:
    """The render graph of a scene: ``source`` (GLSL after :data:`PRELUDE`,
    defining every step's entry), its ``steps`` in order, the ``targets`` they
    write (the screen aside) and the ``images`` they read. ``shared`` are
    bindings every pass is given (a ``g.Block`` or a buffer's name), for the
    scene's options and tables; a pipeline that reads none of one is not
    bound to it. ``theme``: the scene reads the theme's colours
    (:data:`THEME_GLSL`), and the graph takes ``ink`` and ``backdrop``
    parameters unless ``params`` has them. ``params`` and ``buffers`` are the
    graph's. A target named in a depth step gets a depth buffer beside it.
    ``opacity``: ``"composite"`` (PuiKit puts the picture over the backdrop
    times the scene's opacity and idle fade; the source's ``opacity`` is 1)
    or ``"scene"`` (the source reads them as ``opacity`` and answers them in
    its picture, which goes over the backdrop whole)."""
    params = tuple(params)
    shared = dict(shared or {})
    head = PRELUDE
    if theme:
        head += THEME_GLSL
        have = {p.name for p in params}
        params += tuple(p for p in theme_graph_params() if p.name not in have)
        shared[THEME_BINDING] = g.Block({"ink": g.param("ink"), "backdrop": g.param("backdrop")})
    body, slots = _bind_samplers(source)
    body = _locate_varyings(head + HELPERS_GLSL + body)
    fragment = body + FRAGMENT_MAIN
    vertex_src = body + VERTEX_STAGE_MAIN
    by_name = {t.name: t for t in targets}
    image_names = {i.name for i in images}
    depth_of = {s.target for s in steps if s.depth}
    extra = tuple(g.Target(f"{n}__depth", format="depth32float", size=by_name[n].size,
                           scale=by_name[n].scale) for n in sorted(depth_of))
    pipelines: "dict[tuple, g.Pipeline]" = {}
    passes = []
    for s in steps:
        fmt = g.SCREEN_FORMAT if s.target == g.SCREEN else by_name[s.target].format
        key = (s.entry, s.vertex, fmt, s.blend, s.primitive, s.depth)
        if key not in pipelines:
            name = "@".join(filter(None, (s.entry, s.vertex, fmt, s.blend != "replace"
                                          and s.blend, s.depth and "depth")))
            defines = {"XEFM_ENTRY": s.entry, f"PUIKIT_PASS_{s.entry}": 1}
            if s.vertex:
                pipelines[key] = g.Pipeline(
                    name, vertex_src, fragment_source=fragment,
                    vertex_defines={"XEFM_VERTEX": s.vertex, "PUIKIT_VERTEX_STAGE": 1,
                                    f"PUIKIT_PASS_{s.entry}": 1},
                    fragment_defines={**defines, "PUIKIT_MESH": 1},
                    targets=(ColorTarget(fmt, _BLENDS[s.blend]),),
                    primitive=gpu.Primitive(_TOPOLOGY[s.primitive]),
                    depth_stencil=gpu.DepthStencil() if s.depth else None)
            else:
                pipelines[key] = g.Pipeline(name, VERTEX, fragment_source=fragment,
                                            fragment_defines=defines,
                                            targets=(ColorTarget(fmt),))
        bindings: "dict[int, Any]" = {
            **shared, 0: _block(s.params, g.OPACITY if opacity == "scene" else 1.0)}
        inputs = s.inputs
        if not isinstance(inputs, Mapping):
            inputs = {b: n for i, n in enumerate(inputs) for b in slots.get(i, ())}
        for binding, name in inputs.items():
            sampler = IMAGE_SAMPLER if name in image_names else TARGET_SAMPLER
            bindings[binding] = (name, sampler.name)
        size = None if s.target == g.SCREEN else by_name[s.target].size
        is_3d = isinstance(size, tuple) and len(size) == 3
        load = "load" if (s.vertex and not s.clear) else "clear"
        passes.append(g.Pass(
            color=[g.Color(s.target, load=load)], when=s.when, label=s.entry, slices=is_3d,
            depth=(g.Depth(f"{s.target}__depth", load="clear" if s.clear else "load")
                   if s.depth else None),
            draws=[g.Draw(pipelines[key].name, count=s.vertices if s.vertex else 3,
                          instances=s.instances if s.vertex else 1, bindings=bindings)]))
    return g.RenderGraph(params=list(params), textures=[*images, *targets, *extra],
                         buffers=list(buffers),
                         samplers=[IMAGE_SAMPLER, TARGET_SAMPLER],
                         pipelines=list(pipelines.values()), passes=passes, label=label,
                         opacity=opacity)


def target(name: str, *, scale: float = 1.0, size=None, format: str = "rgba16f") -> g.Target:
    """A target as the scenes describe them (``format`` ``rgba16f``, half
    floats, which a GL ES client that cannot render to them draws clipped, or
    ``rgba8``)."""
    if format == "rgba8":
        return g.Target(name, format="rgba8unorm", size=size or g.SCREEN, scale=scale)
    return g.Target(name, format=HDR, size=size or g.SCREEN, scale=scale, fallback=HDR_FALLBACK)


#: A single-pass scene's entry, as the line scenes write it.
_SIMPLE_ENTRY = "vec4 puikit_bg_fragment(vec2 pos) {"
#: ... and the end of each: the picture mixed over the backdrop by its cover.
_SIMPLE_OUT = re.compile(r"rgb = mix\(backdrop\.rgb, rgb, ([^;]+)\);\s*return vec4\(rgb, 1\.0\);")


def picture_source(glsl: str) -> str:
    """A line scene's source (a ``Shader``'s single pass) as a render graph's:
    its entry taking ``vec4 pos`` and returning the picture premultiplied, for
    PuiKit's composite to put over the backdrop."""
    assert glsl.count(_SIMPLE_ENTRY) == 1, "not a single-pass scene"
    out, n = _SIMPLE_OUT.subn(r"return xefm_premul(rgb, \1);", glsl)
    assert n >= 1, "the scene's output is not the backdrop mix"
    return out.replace(_SIMPLE_ENTRY, "vec4 puikit_bg_fragment(vec4 xefm_pos) {\n"
                                      "    vec2 pos = xefm_pos.xy;")


def picture_graph(glsl: str, label: str) -> g.RenderGraph:
    """A single-pass line scene as a render graph: one pass to the screen,
    in the theme's colours."""
    return build(picture_source(glsl), [Step("puikit_bg_fragment", g.SCREEN)],
                 label=label, theme=True)


def graph_from_fields(fields: dict, label: str, *, theme: bool = True,
                      opacity: str = "composite") -> g.RenderGraph:
    """A scene written as passes over one GLSL source (``source_glsl``,
    ``targets``, ``passes``: the descriptions the geometry versions in
    ``xefm.background_mobile`` build) as a render graph: each pass a
    :class:`Step`, each target a :func:`target`, the screen pass's output
    premultiplied. The source tells the graph from the ``Shader`` it was
    written for by ``XEFM_GRAPH``. A ``points`` pass is drawn as quads, six
    vertices a point, since Direct3D 11 has no point size: its vertex stage
    gets ``XEFM_QUAD_POINTS`` and places each corner itself."""
    source = _SIMPLE_OUT.sub(r"return xefm_premul(rgb, \1);", fields["source_glsl"])
    steps = []
    for p in fields["passes"]:
        points = p.vertex and p.primitive == "points"
        steps.append(Step(p.entry, p.output or g.SCREEN, tuple(p.inputs), tuple(p.params),
                          "once" if p.once else "frame", vertex=p.vertex,
                          vertices=p.vertices * (6 if points else 1), instances=p.instances,
                          primitive="triangles" if points else p.primitive, blend=p.blend,
                          depth=p.depth, clear=p.clear))
    if any(p.vertex and p.primitive == "points" for p in fields["passes"]):
        source = "#ifdef PUIKIT_VERTEX_STAGE\n#define XEFM_QUAD_POINTS 1\n#endif\n" + source
    targets = tuple(target(t.name, scale=t.scale, size=t.size, format=t.format)
                    for t in fields.get("targets", ()))
    return build(source, steps, targets=targets, label=label, theme=theme, opacity=opacity)


# --- the precompiled bundle ----------------------------------------------------------

#: The graph scenes compiled for every target (tools/make_shader_bundle.py), for
#: machines with no shader tools: XeFM Pocket, a packaged Windows app.
BUNDLE = str(Path(__file__).resolve().parent / "assets" / "shaders" / "bundle.zip")


def bundled_graphs() -> "list[tuple[str, g.RenderGraph]]":
    """Every graph a platform draws with no experiment file: each graph scene
    in SHADER_KINDS as the desktop draws it (``DEFAULTS``: the geometry
    versions) and as XeFM Pocket does (``POCKET_DEFAULTS``), each once. What
    the bundle must hold."""
    from xefm.background_experiment import apply
    from xefm.background_shaders import SCENE_OPTIONS, SHADER_KINDS, is_graph
    out, seen = [], set()
    for kind, fields in SHADER_KINDS.items():
        if not is_graph(fields):
            continue
        builder = SCENE_OPTIONS.get(kind, ((), None))[1]
        for pocket, name in ((False, kind), (True, f"{kind} (Pocket)")):
            graph = apply(kind, fields, builder, pocket=pocket, file=False)["graph"]
            key = repr([(p.source, p.fragment_source, p.vertex_defines, p.fragment_defines)
                        for p in graph.pipelines])
            if key not in seen:
                seen.add(key)
                out.append((name, graph))
    return out


def missing_stages(path: str, targets: "tuple[str, ...]") -> "list[str]":
    """What the bundle at ``path`` lacks of :func:`bundled_graphs` written for
    ``targets`` - each as ``"<scene>: <pipeline> <stage>"`` - or the reason it
    cannot be read; empty when it serves them all. For the builds that ship
    one (a Windows package's comes from the GitHub Release) and the tests."""
    import json
    import zipfile

    from puikit import shaderc
    try:
        with zipfile.ZipFile(path) as z:
            index = json.loads(z.read("index.json"))
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as e:
        return [f"{path}: not a shader bundle ({e})"]
    if index.get("format") != shaderc.FORMAT:
        return [f"{path}: format {index.get('format')!r}, this PuiKit reads {shaderc.FORMAT}"]
    stages = index.get("stages", {})
    out = []
    for kind, graph in bundled_graphs():
        for p in graph.pipelines:
            for stage, source, defines in (
                    ("vertex", p.source, p.vertex_defines),
                    ("fragment", p.fragment_source or p.source, p.fragment_defines)):
                held = stages.get(shaderc.bundle_key(source, stage, defines))
                if held is None or not set(targets) <= set(held["targets"]):
                    out.append(f"{kind}: {p.name} {stage}")
    return out


_loaded: "int | None" = None


def load_bundle() -> int:
    """Use the bundle if it ships (a source checkout may not have made one: there
    the shader tools compile at run time), once a process - before the first
    graph scene reaches a backend. Returns how many stages it held."""
    global _loaded
    if _loaded is None:
        _loaded = 0
        if os.path.exists(BUNDLE):
            from puikit import shaderc
            _loaded = shaderc.add_bundle(BUNDLE)
    return _loaded
