"""The camera look the picture scenes are filmed through: bloom, flare, film, a
CRT tube — over the scene alone, under the UI.

A scene that uses it renders **linear HDR** radiance into a half-float target
(values far above 1 are the point: a sun is thousands of times brighter than
the ground), and the passes here tone-map it, apply gamma, grade it and mix it
over the ``backdrop`` by ``opacity``. They are ordinary PuiKit passes
(``Shader.targets`` / ``Shader.passes``) over this module's shader source,
appended to the scene's: PuiKit allocates the targets and runs the passes on
every backend, and knows nothing of what they compute.

The chain, per frame::

    scene ─▶ down0 ─▶ down1 ─▶ … ─▶ down5            13-tap downsample
                                      │              (soft threshold on the
           up0 ◀─ up1 ◀─ … ◀──── up4 ◀┘               first level)
            │      tent upsample, added onto the matching down level
            │
           streak (down1, 4 ping-pong passes; left out when no look has one)
            │
    scene + bloom(up0) + streak ─▶ composite ─▶ screen

The composite does everything that is not a blur — depth of field, distortion,
aberration, ghosts, colour matrix, tone map, gamma, grade, vignette, masks,
scanlines, grain, letterbox, dither, the brightness ceiling, and the final mix
over the backdrop — so every look a :class:`Look` describes costs the same.

**Looks are data in the shader.** The looks a theme cycles through are baked
into the source as a table, and each pass picks the look from ``time`` and the
``seed`` uniforms: one look per ``period`` seconds, chosen by
``xefm_slot_hash(slot, seed) % count``, blended into the next over its last
``transition`` seconds, and from the old seed's look into the new one's while
``seed_mix`` rises. A scene can take over the shape of either blend by
defining ``XEFM_LENS_WEIGHT(slot, seed, x)`` (the weight of the next slot's look
at progress ``x`` through the transition), ``XEFM_LENS_RESEED_WEIGHT(mix)`` or
``XEFM_LENS_SLOT(slot, seed)`` (the slot whose look a slot shows, for a scene
that spans several) as macros in its source -- the Earth scene does, to change the look while the
picture is dark. ``XEFM_LENS_OPACITY(opacity)`` is how much of the finished
picture covers the backdrop (default: the ``opacity`` uniform, which the idle
fade scales); a scene that answers the fade itself, inside the picture, defines
it as ``1.0`` -- the Pelagic scene does, fading only its jellyfish and surface. A scene that moves between compositions hashes the same
slot (:data:`SLOT_HASH_GLSL`) with the bits the look did not use, so its camera
and its look change together — and the whole picture stays a function of its
uniforms, which a backend that advances it on its own requires.

**One source.** The lens and the scenes filmed through it are GLSL alone
(:func:`lens_shader` returns ``source_glsl`` and no MSL or HLSL); PuiKit
translates it for Metal and Direct3D (#1138). Every read samples with an
explicit level 0 (``textureLod``): the targets have no mips, and an
implicit-derivative sample inside the ghost loop is an error once it is HLSL.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Any, Mapping

from puikit.background import Pass, Target

#: Pyramid depth. Six halvings take a 1080-line target to a 17-line top level —
#: wide enough that the sun's bloom reaches across the frame.
LEVELS = 6

#: Steps of the streak's ping-pong passes, in texels of its quarter-size source.
STREAK_STEPS = (1.0, 3.0, 9.0, 27.0)

#: A streak weaker than this is not drawn; a cycle whose looks all stay below
#: it leaves the streak passes out.
STREAK_EPSILON = 0.003

#: float4 rows a look takes in the shader's table (see ``_look_rows``).
LOOK_ROWS = 12

#: The scene pass's entry and the target it renders its HDR into.
SCENE_ENTRY = "puikit_bg_fragment"
SCENE_TARGET = "scene"


def _floats(value, n: int, default: float) -> "tuple[float, ...]":
    """``value`` as exactly ``n`` floats, padding with ``default``."""
    out = [float(v) for v in tuple(value)[:n]]
    return tuple(out + [default] * (n - len(out)))


@dataclass(frozen=True)
class Look:
    """One camera look. Every field is a parameter of the composite (or the
    threshold of the first downsample), so a look is pure data.

    Fields (``0`` = off unless noted):
      bloom            Glow from everything above ``threshold``.
      threshold        Scene radiance above which light blooms (default 1.6).
      halation         Red-orange fringe around highlights, as film shows.
      streak           Anamorphic horizontal streak through bright points.
      streak_tint      RGB of the streak.
      ghosts           Lens-flare ghosts and halo mirrored through the centre.
      aberration       Radial chromatic aberration.
      distortion       Barrel distortion (``1.4`` is a fisheye).
      color_matrix     Nine floats, row-major: ``out.r = m[0]*r + m[1]*g +
                       m[2]*b`` and so on, applied before tone mapping. ``None``
                       is the identity.
      gain             Linear multiplier before tone mapping (default 1).
      saturation       ``1`` is unchanged, ``0`` is monochrome in ``mono_tint``.
      mono_tint        RGB a desaturated image is tinted toward.
      shadow_tint / highlight_tint
                       RGB split-tone multipliers for the darks and lights.
      contrast         ``1`` is unchanged.
      vignette         Edge darkening (default 0.15).
      curvature        Rounded CRT corners.
      scope            A single round eyepiece mask.
      scanlines        CRT scanlines and an aperture grille.
      grain            Film grain, strongest in the mid-tones.
      letterbox        Bars that crop the frame to 2.39:1.
      level            The brightest the look may be, 0..1, as a multiplier on
                       its final display colour: ``0.5`` keeps every pixel at or
                       below half white, whatever the scene, exposure and grade
                       did. For a background that text sits on.
      dof              Depth of field: the largest blur radius, as a fraction
                       of the frame's height. The scene then writes its
                       **inverse** depth, ``1 / distance`` along the view ray
                       (``0`` for nothing hit), into alpha — inverse because the
                       blur size is linear in it, so filtering blends blur sizes
                       across a silhouette instead of inventing a depth there.
                       Focus is pulled to what the middle of the frame is
                       looking at, from a few taps there.
      focus_range      How quickly the blur grows away from the focus distance:
                       the circle of confusion is ``|depth - focus| / depth *
                       focus_range``, clamped to 1.
    """

    bloom: float = 0.3
    threshold: float = 1.6
    halation: float = 0.0
    streak: float = 0.0
    streak_tint: "tuple[float, float, float]" = (0.45, 0.7, 1.3)
    ghosts: float = 0.0
    aberration: float = 0.0
    distortion: float = 0.0
    color_matrix: "tuple[float, ...] | None" = None
    gain: float = 1.0
    saturation: float = 1.0
    mono_tint: "tuple[float, float, float]" = (1.0, 1.0, 1.0)
    shadow_tint: "tuple[float, float, float]" = (1.0, 1.0, 1.0)
    highlight_tint: "tuple[float, float, float]" = (1.0, 1.0, 1.0)
    contrast: float = 1.0
    vignette: float = 0.15
    curvature: float = 0.0
    scope: float = 0.0
    scanlines: float = 0.0
    grain: float = 0.0
    letterbox: float = 0.0
    level: float = 1.0
    dof: float = 0.0
    focus_range: float = 2.6

    def __post_init__(self) -> None:
        for name in ("streak_tint", "mono_tint", "shadow_tint", "highlight_tint"):
            object.__setattr__(self, name, _floats(getattr(self, name), 3, 1.0))
        if self.color_matrix is not None:
            object.__setattr__(self, "color_matrix", _floats(self.color_matrix, 9, 0.0))
        # A threshold at or below zero would bloom the whole frame, black included.
        object.__setattr__(self, "threshold", max(0.05, float(self.threshold)))
        object.__setattr__(self, "level", min(1.0, max(0.0, float(self.level))))
        object.__setattr__(self, "dof", min(0.1, max(0.0, float(self.dof))))

    @property
    def matrix_rows(self) -> "tuple[tuple[float, float, float], ...]":
        """The colour matrix as three rows, the identity when unset."""
        m = self.color_matrix or (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)
        return (m[0:3], m[3:6], m[6:9])


LOOK_FIELDS = tuple(f.name for f in fields(Look))


def _look_rows(look: Look) -> "list[tuple[float, float, float, float]]":
    """A look as the shader's :data:`LOOK_ROWS` float4 rows — the layout the
    ``LensLook`` struct below reads."""
    m = look.matrix_rows
    return [
        (look.aberration, look.distortion, look.bloom, look.streak),
        (look.ghosts, look.saturation, look.contrast, look.grain),
        (look.vignette, look.scanlines, look.curvature, look.letterbox),
        (look.halation, look.gain, look.scope, look.level),
        (*look.mono_tint, 0.0),
        (*look.shadow_tint, 0.0),
        (*look.highlight_tint, 0.0),
        (*look.streak_tint, 0.0),
        (*m[0], 0.0), (*m[1], 0.0), (*m[2], 0.0),
        (look.dof, look.focus_range, look.threshold, 0.0),
    ]


def slot_hash(slot: int, seed: float) -> int:
    """``xefm_slot_hash`` in Python: the same 32-bit result for the same slot
    and seed, so a test can say which look the shader picks."""
    m = 0xFFFFFFFF
    x = (int(slot) * 0x9E3779B9 + int(seed)) & m
    x ^= x >> 16
    x = (x * 0x7FEB352D) & m
    x ^= x >> 15
    x = (x * 0x846CA68B) & m
    x ^= x >> 16
    return x


def look_at(looks: "tuple[Look, ...]", period: float, transition: float, time: float,
            seed: float) -> "tuple[float, ...]":
    """What the shader's ``lens_at`` returns, flattened: the rows of the look at
    ``time`` (for tests and documentation — the GPU is what draws)."""
    rows = [sum(map(tuple, _look_rows(l)), ()) for l in looks]
    if len(looks) == 1:
        return rows[0]
    import math
    k = math.floor(time / period)
    a = rows[slot_hash(k, seed) % len(looks)]
    b = rows[slot_hash(k + 1, seed) % len(looks)]
    into, start = time - k * period, period - transition
    if into <= start or transition <= 0.0:
        return a
    x = min(1.0, (into - start) / transition)
    w = x * x * (3.0 - 2.0 * x)
    return tuple(p + (q - p) * w for p, q in zip(a, b))


#: Helpers the picture scenes share: ``pow`` that broadcasts a scalar exponent
#: over a vector (GLSL's does not, and a built-in cannot be overloaded),
#: ``saturate`` and a truncating ``fmod``. First in every lens scene's source.
HELPERS_GLSL = """
float puikit_pow(float x, float y) { return pow(x, y); }
vec2 puikit_pow(vec2 x, vec2 y) { return pow(x, y); }
vec2 puikit_pow(vec2 x, float y) { return pow(x, vec2(y)); }
vec3 puikit_pow(vec3 x, vec3 y) { return pow(x, y); }
vec3 puikit_pow(vec3 x, float y) { return pow(x, vec3(y)); }
vec4 puikit_pow(vec4 x, vec4 y) { return pow(x, y); }
vec4 puikit_pow(vec4 x, float y) { return pow(x, vec4(y)); }
float saturate(float x) { return clamp(x, 0.0, 1.0); }
vec2 saturate(vec2 x) { return clamp(x, 0.0, 1.0); }
vec3 saturate(vec3 x) { return clamp(x, 0.0, 1.0); }
vec4 saturate(vec4 x) { return clamp(x, 0.0, 1.0); }
float fmod(float a, float b) { return a - b * trunc(a / b); }
vec2 fmod(vec2 a, vec2 b) { return a - b * trunc(a / b); }
vec3 fmod(vec3 a, vec3 b) { return a - b * trunc(a / b); }
vec4 fmod(vec4 a, vec4 b) { return a - b * trunc(a / b); }
"""

#: The slot hash, for a scene that picks its composition per slot as the look
#: is picked (see the module docstring). Prepended by :func:`lens_shader` ahead of the
#: scene's source, so the scene can call it.
SLOT_HASH_GLSL = """
uint xefm_slot_hash(int slot, float seed) {
    uint x = uint(slot) * 0x9E3779B9u + uint(seed);
    x ^= x >> 16; x *= 0x7FEB352Du; x ^= x >> 15; x *= 0x846CA68Bu; x ^= x >> 16;
    return x;
}
"""


#: The lens passes' inputs and output for a ``Shader`` (PuiKit's pass form):
#: the inputs by slot name, their sizes from ``pass_inputs``, and the finished
#: picture mixed over the backdrop by ``a`` here. A scene run as a render graph
#: takes :data:`LENS_INPUTS_GRAPH` instead (``xefm.background_graph``).
LENS_INPUTS_SHADER = """
uniform sampler2D puikit_s0_lens_t0;
uniform sampler2D puikit_s1_lens_t1;
uniform sampler2D puikit_s2_lens_t2;
#ifdef XEFM_GRAPH
// Passes of a Shader's form made a render graph (background_graph.graph_from_fields).
vec4 lens_input0() { return vec4(vec2(textureSize(puikit_s0_lens_t0, 0)), 1.0, 1.0); }
vec4 lens_input1() { return vec4(vec2(textureSize(puikit_s1_lens_t1, 0)), 1.0, 1.0); }
vec4 lens_input2() { return vec4(vec2(textureSize(puikit_s2_lens_t2, 0)), 1.0, 1.0); }
vec4 lens_out(vec3 col, float a) { return vec4(col * a, a); }
vec2 lens_fit(int slot, vec2 uv) { return uv; }   // whole inputs, clamped at their edges
#else
vec4 lens_input0() { return pass_inputs[0]; }
vec4 lens_input1() { return pass_inputs[1]; }
vec4 lens_input2() { return pass_inputs[2]; }
vec4 lens_out(vec3 col, float a) { return vec4(mix(backdrop.rgb, col, a), 1.0); }
#endif
"""

#: The most looks a render graph's table holds (``LensLooks``): every preset
#: and a few more. A longer cycle keeps its first ones.
LENS_MAX_LOOKS = 16

#: The binding of the look table in a render graph: a uniform buffer, data the
#: theme's ``lens`` and ``brightness`` options make, so one source serves them
#: all (a shader bundle holds it once).
LENS_LOOKS_BINDING = 12

#: The table and the cycle in a render graph: what :func:`_constants` bakes
#: into a ``Shader``'s source, read from :data:`LENS_LOOKS_BINDING` instead.
def _looks_graph(period: float, transition: float) -> str:
    rows = LENS_MAX_LOOKS * LOOK_ROWS
    return (f"layout(std140, set = 0, binding = {LENS_LOOKS_BINDING}) uniform LensLooks {{\n"
            f"    int LENS_LOOK_COUNT;\n    vec4 LENS_LOOKS[{rows}];\n}};\n"
            f"const float LENS_PERIOD = {float(period)!r};\n"
            f"const float LENS_TRANSITION = {float(transition)!r};\n")


def looks_buffer(looks: "tuple[Look, ...]") -> bytes:
    """``looks`` as the ``LensLooks`` block's bytes (std140: the count, then
    the rows from offset 16)."""
    import struct
    looks = tuple(looks)[:LENS_MAX_LOOKS]
    rows = [r for look in looks for r in _look_rows(look)]
    rows += [(0.0, 0.0, 0.0, 0.0)] * (LENS_MAX_LOOKS * LOOK_ROWS - len(rows))
    return (struct.pack("<i12x", len(looks))
            + b"".join(struct.pack("<4f", *map(float, r)) for r in rows))


#: The bindings of the lens inputs in a render graph: above any a scene's own
#: passes use (1..12; 0 is the pass block), within the 16 texture units every
#: GL ES 3 GPU has.
LENS_BINDINGS = (13, 14, 15)

#: The same for a render graph: the inputs at :data:`LENS_BINDINGS`, their
#: sizes from the textures themselves (a graph's screen-sized targets are the
#: size the frame draws, all of them in use), and the picture premultiplied by
#: ``a``, which PuiKit's composite mixes over the backdrop (times the scene's
#: opacity and idle fade).
LENS_INPUTS_GRAPH = f"""
layout(set = 0, binding = {LENS_BINDINGS[0]}) uniform sampler2D puikit_s0_lens_t0;
layout(set = 0, binding = {LENS_BINDINGS[1]}) uniform sampler2D puikit_s1_lens_t1;
layout(set = 0, binding = {LENS_BINDINGS[2]}) uniform sampler2D puikit_s2_lens_t2;
vec4 lens_input0() {{ return vec4(vec2(textureSize(puikit_s0_lens_t0, 0)), 1.0, 1.0); }}
vec4 lens_input1() {{ return vec4(vec2(textureSize(puikit_s1_lens_t1, 0)), 1.0, 1.0); }}
vec4 lens_input2() {{ return vec4(vec2(textureSize(puikit_s2_lens_t2, 0)), 1.0, 1.0); }}
vec4 lens_out(vec3 col, float a) {{ return vec4(col * a, a); }}
"""


def _table(looks: "tuple[Look, ...]") -> str:
    rows = [r for look in looks for r in _look_rows(look)]
    body = ",\n    ".join("vec4(" + ", ".join(repr(float(v)) for v in r) + ")" for r in rows)
    return f"const vec4 LENS_LOOKS[{len(rows)}] = vec4[{len(rows)}](\n    {body});\n"


def _constants(looks, period, transition) -> str:
    return (f"const int   LENS_LOOK_COUNT = {len(looks)};\n"
            f"const float LENS_PERIOD = {float(period)!r};\n"
            f"const float LENS_TRANSITION = {float(transition)!r};\n"
            + _table(looks))


#: The passes. ``XEFM_LENS_MONO_BLOOM``, defined ahead of it, reads the bloom
#: once instead of three times for its colour fringe.
LENS_GLSL = r"""
// --- the lens (xefm.background_lens) -----------------------------------------
#ifndef XEFM_LENS_SLOT
#define XEFM_LENS_SLOT(k, seed) (k)   // the slot whose look slot k shows
#endif
#ifndef XEFM_LENS_OPACITY
#define XEFM_LENS_OPACITY(o) (o)      // how much of the picture covers the backdrop
#endif
struct LensLook { vec4 r[12]; };
// r[0] aberration, distortion, bloom, streak   r[1] ghosts, saturation, contrast, grain
// r[2] vignette, scanlines, curvature, letterbox   r[3] halation, gain, scope, level
// r[4] mono  r[5] shadow  r[6] high  r[7] streak tint  r[8..10] colour matrix
// r[11] dof, focus_range, threshold, -

const float LENS_FOCUS_SPREAD = 0.012;   // the autofocus taps' distance from the middle

LensLook lens_entry(int i) {
    LensLook l;
    PUIKIT_UNROLL for (int j = 0; j < 12; j++) l.r[j] = LENS_LOOKS[i * 12 + j];
    return l;
}

LensLook lens_mix(LensLook a, LensLook b, float w) {
    LensLook l;
    PUIKIT_UNROLL for (int j = 0; j < 12; j++) l.r[j] = mix(a.r[j], b.r[j], w);
    return l;
}

// The look at time t for one seed: one per period, blended into the next over
// the period's last LENS_TRANSITION seconds.
LensLook lens_at(float t, float sd) {
    if (LENS_LOOK_COUNT == 1) return lens_entry(0);
    int k = int(floor(t / LENS_PERIOD));
    LensLook a = lens_entry(int(xefm_slot_hash(XEFM_LENS_SLOT(k, sd), sd)
                                % uint(LENS_LOOK_COUNT)));
    float into = t - float(k) * LENS_PERIOD;
    float start = LENS_PERIOD - LENS_TRANSITION;
    if (into <= start || LENS_TRANSITION <= 0.0) return a;
    LensLook b = lens_entry(int(xefm_slot_hash(XEFM_LENS_SLOT(k + 1, sd), sd)
                                % uint(LENS_LOOK_COUNT)));
    float x = min(1.0, (into - start) / LENS_TRANSITION);
#ifdef XEFM_LENS_WEIGHT
    return lens_mix(a, b, XEFM_LENS_WEIGHT(k, sd, x));
#else
    return lens_mix(a, b, x * x * (3.0 - 2.0 * x));
#endif
}

// ... and eased from the old seed's look into the new one's after a reseed.
LensLook lens_look() {
    LensLook now = lens_at(time, seed);
    if (seed_mix >= 1.0) return now;
#ifdef XEFM_LENS_RESEED_WEIGHT
    return lens_mix(lens_at(time, seed_prev), now, XEFM_LENS_RESEED_WEIGHT(seed_mix));
#else
    return lens_mix(lens_at(time, seed_prev), now, seed_mix);
#endif
}

// Input slot i's coordinates: a backend may draw only part of a drawable-sized
// target (PassUniforms.inputs[i].w, the fraction in use; 0 or 1 = all of it),
// so 0..1 maps onto that part, kept half a texel inside it.
vec2 lens_fit_in(vec4 in_i, vec2 uv) {
    float s = in_i.w > 0.0 ? in_i.w : 1.0;
    vec2 h = 0.5 / max(in_i.xy, vec2(1.0, 1.0));
    return clamp(uv, h, 1.0 - h) * s;
}
// One per slot, each naming only its own input: a pass binds what it reads.
vec2 lens_fit0(vec2 uv) { return lens_fit_in(lens_input0(), uv); }
vec2 lens_fit1(vec2 uv) { return lens_fit_in(lens_input1(), uv); }
vec2 lens_fit2(vec2 uv) { return lens_fit_in(lens_input2(), uv); }

vec3 lens_tap0(vec2 uv) { return textureLod(puikit_s0_lens_t0, lens_fit0(uv), float(0)).rgb; }
vec3 lens_tap1(vec2 uv) { return textureLod(puikit_s1_lens_t1, lens_fit1(uv), float(0)).rgb; }
vec3 lens_tap2(vec2 uv) { return textureLod(puikit_s2_lens_t2, lens_fit2(uv), float(0)).rgb; }

// 13-tap downsample (Jimenez 2014). The first level (params.x) also clamps and
// soft-thresholds, so only what is genuinely bright feeds the bloom.
vec4 lens_down(vec4 pos) {
    vec2 tx = 1.0 / lens_input0().xy;
    vec2 uv = pos.xy / pass_target.xy;
    vec3 r = lens_tap0(uv) * 0.125
        + (lens_tap0(uv + vec2(-2, 2) * tx) + lens_tap0(uv + vec2(2, 2) * tx)
         + lens_tap0(uv + vec2(-2, -2) * tx) + lens_tap0(uv + vec2(2, -2) * tx)) * 0.03125
        + (lens_tap0(uv + vec2(0, 2) * tx) + lens_tap0(uv + vec2(-2, 0) * tx)
         + lens_tap0(uv + vec2(2, 0) * tx) + lens_tap0(uv + vec2(0, -2) * tx)) * 0.0625
        + (lens_tap0(uv + vec2(-1, 1) * tx) + lens_tap0(uv + vec2(1, 1) * tx)
         + lens_tap0(uv + vec2(-1, -1) * tx) + lens_tap0(uv + vec2(1, -1) * tx)) * 0.125;
    if (pass_params.x > 0.5) {
        float threshold = lens_look().r[11].z;
        r = min(r, vec3(24.0, 24.0, 24.0));
        float br = max(r.r, max(r.g, r.b));
        float knee = threshold * 0.6;
        float soft = clamp(br - threshold + knee, 0.0, 2.0 * knee);
        soft = soft * soft / (4.0 * knee + 1e-4);
        r *= max(soft, br - threshold) / max(br, 1e-4);
    }
    return vec4(r, 1.0);
}

// 3x3 tent upsample of the coarser level, added onto this level's downsample.
vec4 lens_up(vec4 pos) {
    vec2 tx = 1.0 / lens_input0().xy;
    vec2 uv = pos.xy / pass_target.xy;
    vec3 t = lens_tap0(uv + vec2(-1, -1) * tx) + lens_tap0(uv + vec2(1, -1) * tx)
             + lens_tap0(uv + vec2(-1, 1) * tx) + lens_tap0(uv + vec2(1, 1) * tx)
             + 2.0 * (lens_tap0(uv + vec2(0, -1) * tx) + lens_tap0(uv + vec2(0, 1) * tx)
                    + lens_tap0(uv + vec2(-1, 0) * tx) + lens_tap0(uv + vec2(1, 0) * tx))
             + 4.0 * lens_tap0(uv);
    return vec4(textureLod(puikit_s1_lens_t1, lens_fit1(uv), float(0)).rgb + t / 16.0, 1.0);
}

// One horizontal pass of the anamorphic streak; run with growing steps (params.x).
vec4 lens_streak(vec4 pos) {
    vec2 uv = pos.xy / pass_target.xy;
    vec2 dir = vec2(pass_params.x / pass_target.x, 0.0);
    vec3 c = lens_tap0(uv) * 0.30;
    c += (lens_tap0(uv + dir) + lens_tap0(uv - dir)) * 0.22;
    c += (lens_tap0(uv + dir * 2.0) + lens_tap0(uv - dir * 2.0)) * 0.09;
    c += (lens_tap0(uv + dir * 3.0) + lens_tap0(uv - dir * 3.0)) * 0.025;
    return vec4(c, 1.0);
}

float lens_hash12(vec2 p) {
    vec3 p3 = fract(vec3(p.xyx) * 0.1031);
    p3 += dot(p3, p3.yzx + 33.33);
    return fract((p3.x + p3.y) * p3.z);
}

float lens_in_frame(vec2 uv) {
    vec2 e = min(uv, 1.0 - uv);
    return step(0.0, min(e.x, e.y));
}

// Depth of field: the scene carries its *inverse* depth in alpha. The circle of
// confusion, |1 - focus / depth| * range, is linear in 1 / depth, so a bilinear
// tap blends blur sizes across a silhouette rather than inventing a depth there
// (which can land on the focus distance and draw the edge's stair steps sharp).
// Focus is what the middle of the frame is looking at -- the centre tap and four
// close round it, averaged as 1/depth so a near subject wins over the distance
// behind it. Close, because a macro's depth of field is shallow enough that a
// tap landing on the rock behind the subject would pull focus off it; spread a
// little, so focus moves across a short band rather than jumping as an edge
// crosses the middle. Each pixel gathers a golden-angle disc sized by its circle
// of confusion. A tap counts only if its own blur disc reaches this pixel, so
// sharp detail never smears over a blurred background.
vec3 lens_dof_encode(vec3 x) {
    return puikit_pow(x / (1.0 + max(x, 0.0)), 1.0 / 2.2);
}

vec3 lens_dof_decode(vec3 m) {
    vec3 y = min(puikit_pow(m, 2.2), vec3(0.999, 0.999, 0.999));
    return y / (1.0 - y);
}

vec3 lens_depth_of_field(vec2 uv, vec2 px, float dof, float range) {
    float asp = resolution.x / resolution.y;
    float inv = 0.0, wsum = 0.0;
    PUIKIT_UNROLL for (int i = 0; i < 5; i++) {
        float a = float(i) * 1.5708;
        vec2 o = i == 0 ? vec2(0.0, 0.0) : vec2(cos(a) / asp, sin(a)) * LENS_FOCUS_SPREAD;
        float w = i == 0 ? 2.0 : 1.0;
        inv += w * textureLod(puikit_s0_lens_t0, lens_fit0(vec2(0.5, 0.5) + o), float(0)).a;
        wsum += w;
    }
    float focus = wsum / max(inv, 1e-4);
    float maxr = dof * resolution.y;
    vec4 c0 = textureLod(puikit_s0_lens_t0, lens_fit0(uv), float(0));
    float r0 = clamp(abs(1.0 - focus * c0.a) * range, 0.0, 1.0) * maxr;
    // The taps are averaged in a squashed, gamma-encoded space -- (x / (1 + x))
    // ^ (1/2.2) -- and the mean expanded again. This gather runs on HDR, and a
    // hairline glint many times white would otherwise land in some pixels' taps
    // and not their neighbours', breaking a clean edge into teeth. Squashed, no
    // tap weighs more than white; encoded, the dark around it is not so dark
    // that one glint doubles it -- as if the blur ran on the finished picture,
    // without losing the HDR the tone map comes after.
    vec3 acc = lens_dof_encode(c0.rgb);
    float tot = 1.0;
    float rot = lens_hash12(px) * 6.2831;
    PUIKIT_LOOP for (int j = 1; j < 40; j++) {
        float fi = float(j);
        float rr = sqrt(fi / 40.0) * r0;
        float a = fi * 2.39996 + rot;
        vec4 s = textureLod(puikit_s0_lens_t0, lens_fit0(uv + vec2(cos(a), sin(a)) * rr / resolution), float(0));
        float rs = clamp(abs(1.0 - focus * s.a) * range, 0.0, 1.0) * maxr;
        float w = clamp(rs - rr + 1.0, 0.0, 1.0);
        acc += lens_dof_encode(s.rgb) * w;
        tot += w;
    }
    return lens_dof_decode(acc / tot);
}

vec4 lens_composite(vec4 pos) {
    const float PI = 3.14159265;
    LensLook L = lens_look();
    vec4 la = L.r[0], lb = L.r[1], lc = L.r[2], ld = L.r[3], le = L.r[11];
    vec2 uv = pos.xy / resolution;
    float asp = resolution.x / resolution.y;
    float ca = la.x, distort = la.y;
    vec2 c = (uv - 0.5) * vec2(asp, 1.0);
    float r2 = dot(c, c);
    // Barrel distortion, normalised so the middle of the top and bottom edges stays put.
    vec2 d = c * (1.0 + distort * r2) / (1.0 + distort * 0.25);
    vec2 uvG = d / vec2(asp, 1.0) + 0.5;
    vec2 uvR = (d * (1.0 + ca)) / vec2(asp, 1.0) + 0.5;
    vec2 uvB = (d * (1.0 - ca)) / vec2(asp, 1.0) + 0.5;

    vec3 col;
    if (le.x > 0.0) {
        col = lens_depth_of_field(uvG, pos.xy, le.x, le.y) * lens_in_frame(uvG);
    } else {
        col = vec3(lens_tap0(uvR).r * lens_in_frame(uvR), lens_tap0(uvG).g * lens_in_frame(uvG),
                     lens_tap0(uvB).b * lens_in_frame(uvB));
    }
#ifdef XEFM_LENS_MONO_BLOOM
    // The bloom read once, without its colour fringe (XeFM Pocket's Earth).
    vec3 bl = lens_tap1(uvG) * lens_in_frame(uvG);
#else
    vec3 bl = vec3(lens_tap1(uvR).r * lens_in_frame(uvR), lens_tap1(uvG).g * lens_in_frame(uvG),
                   lens_tap1(uvB).b * lens_in_frame(uvB));
#endif
    col += bl * la.z * 0.07;
    col += bl * vec3(1.0, 0.22, 0.06) * ld.x * 0.06;
    float streak_w = la.w > 0.003 ? la.w : 0.0;
    col += lens_tap2(uvG) * lens_in_frame(uvG) * L.r[7].rgb * streak_w * 0.6;

    // Ghosts and halo: mirrored, blurred copies of the bright parts through the centre.
    float ghosts = lb.x;
    if (ghosts > 0.001) {
        vec2 gv = vec2(0.5, 0.5) - uvG;
        vec3 g = vec3(0.0, 0.0, 0.0);
        PUIKIT_UNROLL for (int i = 1; i <= 5; i++) {
            float fi = float(i);
            vec2 suv = uvG + gv * (0.32 * fi + 0.18);
            float w = puikit_pow(max(1.0 - length(vec2(0.5, 0.5) - suv) / 0.75, 0.0), 6.0);
            vec3 tint = 0.62 + 0.38 * cos(6.2832 * (fi * 0.17 + vec3(0.0, 0.33, 0.67)));
            g += lens_tap1(suv) * lens_in_frame(suv) * tint * w * (0.9 / fi);
        }
        vec2 hv = normalize(gv * vec2(asp, 1.0) + 1e-5) / vec2(asp, 1.0) * 0.42;
        float hw = puikit_pow(max(1.0 - length(vec2(0.5, 0.5) - (uvG + hv)) / 0.75, 0.0), 4.0);
        g += vec3(lens_tap1(uvG + hv * 1.02).r, lens_tap1(uvG + hv).g,
                    lens_tap1(uvG + hv * 0.98).b) * hw * 0.22;
        col += g * ghosts * 0.12;
    }

    col = max(vec3(dot(L.r[8].xyz, col), dot(L.r[9].xyz, col), dot(L.r[10].xyz, col)), 0.0)
        * ld.y;
    // ACES-style tone map, then display gamma.
    col = saturate((col * (2.51 * col + 0.03)) / (col * (2.43 * col + 0.59) + 0.14));
    col = puikit_pow(col, 1.0 / 2.2);

    // Grade.
    float l = dot(col, vec3(0.2126, 0.7152, 0.0722));
    col = mix(l * L.r[4].rgb, col, lb.y);
    col *= mix(L.r[5].rgb, L.r[6].rgb, smoothstep(0.05, 0.75, l));
    col = saturate(mix(vec3(0.5, 0.5, 0.5), col, lb.z));

    // Vignette and optical masks.
    float rv = length(uv - 0.5) * 1.4142;
    col *= mix(1.0, smoothstep(1.2, 0.25, rv), lc.x);
    float cr = 0.05 * lc.z;  // CRT rounded corners
    vec2 q = abs(uvG - 0.5) - (0.5 - cr);
    float rr = length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - cr;
    col *= 1.0 - smoothstep(-0.004, 0.0, rr);
    float sc = length(c) - 0.47;  // a single round scope
    col *= mix(1.0, 1.0 - smoothstep(-0.03, 0.0, sc), ld.z);

    // CRT scanlines and aperture grille.
    float scan = lc.y;
    if (scan > 0.001) {
        float lines = resolution.y / max(2.0, resolution.y / 260.0);
        float sl = 0.62 + 0.38 * sin(uvG.y * lines * PI * 2.0);
        float m = fmod(floor(pos.x), 3.0);
        vec3 mk = m < 1.0 ? vec3(1.0, 0.72, 0.72)
                  : (m < 2.0 ? vec3(0.72, 1.0, 0.72) : vec3(0.72, 0.72, 1.0));
        col *= mix(vec3(1.0, 1.0, 1.0), sl * 1.3 * mk * 1.12, scan);
        col *= 1.0 - scan * 0.025 * sin(time * 50.0 + uvG.y * 8.0);
    }

    // Grain, strongest in the mid-tones.
    float n = lens_hash12(pos.xy + fract(time * 7.13) * vec2(431.0, 217.0)) - 0.5;
    col += n * lb.w * 0.22 * (0.35 + 2.6 * l * (1.0 - l));

    // Letterbox to 2.39:1.
    float vis = mix(1.0, min(1.0, asp / 2.39), lc.w);
    col *= 1.0 - smoothstep(vis * 0.5 - 0.001, vis * 0.5, abs(uv.y - 0.5));

    col += (lens_hash12(pos.xy + 17.0 * fract(time)) - 0.5) / 255.0;
    return lens_out(saturate(col) * ld.w, XEFM_LENS_OPACITY(opacity));
}
"""


def lens_shader(source: str, looks: "tuple[Look, ...] | Look",
                period: float = 40.0, transition: float = 9.0,
                scene_inputs: "tuple[str, ...]" = (), scene_targets: tuple = (),
                scene_once: tuple = ()) -> dict:
    """The ``Shader`` fields for a scene filmed through ``looks``.

    ``source`` (GLSL) defines the scene's ``puikit_bg_fragment``, which returns
    linear HDR (and, for depth of field, inverse depth in alpha); it may call
    ``xefm_slot_hash`` and the helpers in :data:`HELPERS_GLSL`. One look holds;
    several cycle, one per ``period`` seconds with a ``transition`` into the
    next (see the module docstring). ``scene_inputs`` are what the scene pass
    reads (texture and target names); ``scene_targets`` and ``scene_once`` add
    targets and passes ahead of it, for a scene that bakes or precomputes
    something."""
    looks = (looks,) if isinstance(looks, Look) else tuple(looks)
    targets = [*scene_targets, Target(SCENE_TARGET)]
    passes = [*scene_once, Pass(SCENE_ENTRY, SCENE_TARGET, inputs=scene_inputs)]
    src = SCENE_TARGET
    for i in range(LEVELS):
        name = f"down{i}"
        targets.append(Target(name, scale=0.5 ** (i + 1)))
        passes.append(Pass("lens_down", name, inputs=(src,), params=(1.0 if i == 0 else 0.0,)))
        src = name
    low = f"down{LEVELS - 1}"
    for i in range(LEVELS - 2, -1, -1):
        name = f"up{i}"
        targets.append(Target(name, scale=0.5 ** (i + 1)))
        passes.append(Pass("lens_up", name, inputs=(low, f"down{i}")))
        low = name
    # With no streak the composite still samples slot 2, at zero weight: bind a
    # target that has been written, not one holding whatever the GPU left there.
    streak = "down1"
    if any(l.streak > STREAK_EPSILON for l in looks):
        targets += [Target("streak0", scale=0.25), Target("streak1", scale=0.25)]
        src = "down1"
        for i, step in enumerate(STREAK_STEPS):
            dst = f"streak{i % 2}"
            passes.append(Pass("lens_streak", dst, inputs=(src,), params=(step,)))
            src = dst
        streak = src
    passes.append(Pass("lens_composite", None, inputs=(SCENE_TARGET, "up0", streak)))
    return {
        "source": "",
        "source_glsl": (HELPERS_GLSL + SLOT_HASH_GLSL + _constants(looks, period, transition)
                        + source + LENS_INPUTS_SHADER + LENS_GLSL),
        "targets": tuple(targets),
        "passes": tuple(passes),
    }


def lens_graph(source: str, looks: "tuple[Look, ...] | Look",
               period: float = 40.0, transition: float = 9.0, *,
               scene_inputs: "Mapping[int, str]" = (), scene_targets: tuple = (),
               scene_steps: tuple = (), images: tuple = (), label: str = "",
               params: tuple = (), shared: "Mapping[int, Any] | None" = None,
               theme: bool = False, opacity: str = "composite"):
    """The scene filmed through ``looks`` as a render graph
    (``xefm.background_graph``): what :func:`lens_shader` describes for a
    ``Shader``, pass for pass. ``source`` defines the scene's
    ``puikit_bg_fragment`` and declares its inputs at their bindings
    (``scene_inputs``: binding -> image or target name); ``scene_steps`` and
    ``scene_targets`` are the passes ahead of it and what they write;
    ``theme``: the scene reads the theme's colours (``background_graph.build``)."""
    from puikit.gpu import graph as g

    from .background_graph import HDR, HDR_FALLBACK, Step, build

    looks = (looks,) if isinstance(looks, Look) else tuple(looks)
    if len(looks) > LENS_MAX_LOOKS:
        looks = looks[:LENS_MAX_LOOKS]
    t0, t1, t2 = LENS_BINDINGS

    def hdr(name, scale):
        return g.Target(name, format=HDR, scale=scale, fallback=HDR_FALLBACK)

    targets = [*scene_targets, hdr(SCENE_TARGET, 1.0)]
    steps = [*scene_steps, Step(SCENE_ENTRY, SCENE_TARGET,
                                dict(scene_inputs) if isinstance(scene_inputs, Mapping)
                                else tuple(scene_inputs))]
    src = SCENE_TARGET
    for i in range(LEVELS):
        name = f"down{i}"
        targets.append(hdr(name, 0.5 ** (i + 1)))
        steps.append(Step("lens_down", name, {t0: src}, (1.0 if i == 0 else 0.0,)))
        src = name
    low = f"down{LEVELS - 1}"
    for i in range(LEVELS - 2, -1, -1):
        name = f"up{i}"
        targets.append(hdr(name, 0.5 ** (i + 1)))
        steps.append(Step("lens_up", name, {t0: low, t1: f"down{i}"}))
        low = name
    streak = "down1"
    if any(l.streak > STREAK_EPSILON for l in looks):
        targets += [hdr("streak0", 0.25), hdr("streak1", 0.25)]
        src = "down1"
        for i, step in enumerate(STREAK_STEPS):
            dst = f"streak{i % 2}"
            steps.append(Step("lens_streak", dst, {t0: src}, (step,)))
            src = dst
        streak = src
    steps.append(Step("lens_composite", g.SCREEN, {t0: SCENE_TARGET, t1: "up0", t2: streak}))
    full = (HELPERS_GLSL + SLOT_HASH_GLSL + _looks_graph(period, transition)
            + source + LENS_INPUTS_GRAPH + LENS_GLSL)
    table = g.Buffer("lens_looks", looks_buffer(looks), usage="uniform")
    return build(full, steps, targets=tuple(targets), images=tuple(images), label=label,
                 params=tuple(params), buffers=(table,), theme=theme, opacity=opacity,
                 shared={**(shared or {}), LENS_LOOKS_BINDING: table.name})
