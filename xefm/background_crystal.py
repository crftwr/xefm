"""The Crystal background scene: a macro study of a xenolith — craggy black basalt
with a cluster of small cyan crystals grown out of it.

XeFM takes its name from *xenolith*, a fragment of foreign rock caught in magma,
and this is the brand's signature scene. The camera drifts a few centimetres off
the rock, never showing the whole object: twelve hexagonal crystals lean out of
the basalt, glass and rock blended where they meet, a mossy chlorite coat
creeping up from each base, glassy grains in the rock and green inclusions in
the glass. The lighting is a studio's: a warm key softbox that slowly swings, a
cyan rim strip, a dark reflective floor. The glass refracts (IOR 1.55), absorbs
toward cyan with path length, clouds slightly, disperses on the way out, and
casts cyan-tinted shadows.

**A baked volume makes it affordable.** The full-detail rock (ridged crests,
cellular cracks, vesicle pits) and the crystal distances are baked into a
176 x 64 x 144 half-float 3D target when the background is set (a PuiKit
``once`` pass of ``puikit_bg_bake`` in this source), together with
the crystal interior's inclusion and milkiness fields. Marching then costs one
texel fetch per step instead of several noise octaves; normals are still taken
from the exact field, so no voxel ever shows.

**Stateless.** Camera, target and key light are closed forms of time (slow,
incommensurate sines — the orbit never visibly repeats); the crystal layout is
a set of constant arrays computed here, in Python, from the prototype's own
formulas. The prototype's autofocus read the centre ray back to the CPU every
frame and smoothed it; here the lens pulls focus to the depth at the middle of
the frame instead (``background_lens.Look.dof``), which needs no state.

**Colour.** The rim light, the glass's absorption, its internal glow and
milkiness and the tint of its shadows all follow the theme's ``ink``; with the
brand cyan (88, 199, 222) they are exactly the prototype's. The basalt, the
chlorite and the studio are fixed.

**One source.** The scene is GLSL alone; PuiKit translates it for Metal and
Direct3D (``xefm.background_lens``, "One source"). The volume is reached
through the ``VOL_*`` macros, which the handheld versions
(``xefm.background_mobile``) build on.
"""

from __future__ import annotations

import math
from dataclasses import replace

from puikit.background import Pass, Target

from .background_lens import Look, lens_shader

#: Options a theme's ``animation`` dict may carry for this scene.
OPTIONS = ("exposure", "brightness", "focus")

DEFAULT_BRIGHTNESS = 0.5

#: Fraction of native resolution: the depth of field blurs most of the frame
#: anyway, and the scene is the dearest XeFM draws (about 14 ms a frame for a
#: 1440 x 900 render on an M5; see doc/dev/BLOCKS_CRYSTAL_IMPLEMENTATION.md).
RESOLUTION_SCALE = 0.45

#: It is the dearest scene XeFM draws, and its camera drifts slowly enough that
#: 30 frames a second look the same as 60 (PuiKit's ``Shader.frame_rate``).
FRAME_RATE = 30.0

#: The baked volume's size in texels, over the box RB_MIN .. RB_MIN + RB_SIZE.
VOLUME_SIZE = (176, 64, 144)


def _fract(x: float) -> float:
    return x - math.floor(x)


def _js_hash33(v):
    """The prototype's JavaScript hash33 — not the same function as its GLSL one."""
    x, y, z = _fract(v[0] * 0.1031), _fract(v[1] * 0.1030), _fract(v[2] * 0.0973)
    d = x * (y + 33.33) + y * (x + 33.33) + z * (z + 33.33)
    x, y, z = x + d, y + d, z + d
    return (_fract((x + y) * z), _fract((x + x) * y), _fract((y + x) * x))


def crystal_layout():
    """The twelve crystals: (base point + bounding radius, world-to-local rows,
    (prism radius, prism height, termination height)) — the prototype's
    ``crystalLayout()``: a golden-angle spiral over the rock top, each crystal
    leaning outward and spun."""
    def rot2(ang, a, b):
        c, s = math.cos(ang), math.sin(ang)
        return c * a + s * b, -s * a + c * b

    out = []
    for i in range(12):
        h = _js_hash33((i * 3.1, i * 7.7, 1.3))
        a = i * 2.39996 + h[0] * 0.6
        f = 0.12 + 0.62 * math.sqrt((i + 0.5) / 12)
        sc = (0.45 + 0.55 * h[1]) * (1 - 0.45 * f)
        r, hh, tip = 0.055 * sc, 0.17 * sc, 0.07 * sc
        lean = -(0.25 + 0.6 * f + (h[2] - 0.5) * 0.4)
        spin = h[0] * 6.2831
        pos = (0.9 * f * math.cos(a), 0.2 + 0.36 * math.sqrt(max(1 - f * f, 0)) - 0.03,
               0.7 * f * math.sin(a), hh + tip + r + 0.06)

        def T(v):
            x, y, z = v
            x, z = rot2(a, x, z)
            x, y = rot2(lean, x, y)
            x, z = rot2(spin, x, z)
            return (x, y, z)

        cols = [T((1, 0, 0)), T((0, 1, 0)), T((0, 0, 1))]
        rows = [tuple(cols[c][r_] for c in range(3)) for r_ in range(3)]
        out.append((pos, rows, (r, hh, tip)))
    return out


def _vec(values) -> str:
    return ", ".join(f"{v:.6f}" for v in values)


def _layout_constants() -> str:
    layout = crystal_layout()
    pos = ",\n    ".join(f"vec4({_vec(p)})" for p, _, _ in layout)
    rows = [",\n    ".join(f"vec3({_vec(rws[k])})" for _, rws, _ in layout) for k in range(3)]
    size = ",\n    ".join(f"vec3({_vec(s)})" for _, _, s in layout)
    return (f"const vec4 CRY_POS[12] = vec4[12](\n    {pos});\n"
            f"const vec3 CRY_R0[12] = vec3[12](\n    {rows[0]});\n"
            f"const vec3 CRY_R1[12] = vec3[12](\n    {rows[1]});\n"
            f"const vec3 CRY_R2[12] = vec3[12](\n    {rows[2]});\n"
            f"const vec3 CRY_SIZE[12] = vec3[12](\n    {size});\n")


_OPTIONS = """
// --- per-theme options (baked by xefm.background_crystal.crystal_shader) -----
const float EXPOSURE = {exposure};
uniform sampler3D puikit_s0_vol;
#define VOL_PARAMS float vol_unused
#define VOL_ARGS 0.0
#define VOL_SAMPLE(uvw) textureLod(puikit_s0_vol, (uvw), float(0))
"""

#: The options in a render graph: a parameter in a block at binding 11, so the
#: source is the same whatever a theme sets; the volume at binding 1.
_OPTIONS_GRAPH = """
// --- per-theme options (xefm.background_crystal.crystal_graph's parameters) --
layout(std140, set = 0, binding = 11) uniform CrystalOptions {
    float EXPOSURE;
};
layout(set = 0, binding = 1) uniform sampler3D puikit_s0_vol;
#define VOL_PARAMS float vol_unused
#define VOL_ARGS 0.0
#define VOL_SAMPLE(uvw) textureLod(puikit_s0_vol, (uvw), float(0))
"""

CRYSTAL_BODY = """
// --- tunables ---------------------------------------------------------------
const float PI       = 3.14159265;
const vec3 KEY_COL = vec3(2.4, 2.28, 2.112);           // (1, 0.95, 0.88) * 2.4
const vec3 RIM_DIR = vec3(0.809846, 0.314940, -0.494906);
const vec3 BOUND_C = vec3(0.0, 0.82, 0.0);
const float BOUND_R  = 1.25;
const vec3 RB_MIN  = vec3(-1.15, -0.05, -0.95);       // the baked volume's box
const vec3 RB_SIZE = vec3(2.3, 0.85, 1.9);
const float IOR      = 1.55;
const int   MARCH_STEPS = 240;
const float START    = 24.0;                             // the prototype's opening second
// The tint the colours below were tuned for, and how each follows it: with the
// brand cyan they reproduce the prototype exactly.
const vec3 INK_REF = vec3(0.345098, 0.780392, 0.870588);
const vec3 ABSORB_K  = vec3(6.580, 6.450, 7.912);     // per unit -ln(tint)
const vec3 SCATTER_K = vec3(0.2318, 0.4357, 0.4595);
const vec3 SHADOW_K  = vec3(0.9273, 1.1533, 1.1486);
const vec3 MILK_K    = vec3(1.5938, 0.9995, 0.9649);

// Termination face normals: every crystal shares the same tip-to-radius ratio.
const vec3 PYR[6] = vec3[6](vec3(0.78633, 0.61782, 0.0), vec3(0.39316, 0.61782, 0.68098),
    vec3(-0.39316, 0.61782, 0.68098), vec3(-0.78633, 0.61782, 0.0),
    vec3(-0.39316, 0.61782, -0.68098), vec3(0.39316, 0.61782, -0.68098));

// @LAYOUT@

// What shading needs that is not geometry: the key light (it swings with time)
// and the colours that follow the theme's ink.
struct Look {
    vec3 key; vec3 rim; vec3 absorb; vec3 scatter; vec3 shadow; vec3 milk;
    vec3 cam; float px; float time; vec2 frag;
};

float hash13(vec3 p) {
    p = fract(p * 0.1031);
    p += dot(p, p.zyx + 31.32);
    return fract((p.x + p.y) * p.z);
}

vec3 hash33(vec3 p) {
    p = fract(p * vec3(0.1031, 0.1030, 0.0973));
    p += dot(p, p.yxz + 33.33);
    return fract((p.xxy + p.yxx) * p.zyx);
}

float vnoise(vec3 p) {
    vec3 i = floor(p), f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    return mix(mix(mix(hash13(i), hash13(i + vec3(1, 0, 0)), f.x),
                   mix(hash13(i + vec3(0, 1, 0)), hash13(i + vec3(1, 1, 0)), f.x), f.y),
               mix(mix(hash13(i + vec3(0, 0, 1)), hash13(i + vec3(1, 0, 1)), f.x),
                   mix(hash13(i + vec3(0, 1, 1)), hash13(i + vec3(1, 1, 1)), f.x), f.y), f.z);
}

float fbmN(vec3 p, int oct) {
    float a = 0.5, s = 0.0;
    for (int i = 0; i < 5; i++) {
        if (i >= oct) break;
        s += a * vnoise(p);
        p = p * 2.03 + vec3(1.7, 9.2, 3.1);
        a *= 0.5;
    }
    return s;
}

// Cellular noise: x = distance to the nearest cell point, y = the gap to the
// second (0 on a grain boundary), z = the cell's id.
vec3 voronoi(vec3 x) {
    vec3 i = floor(x), f = fract(x);
    float d1 = 8.0, d2 = 8.0, id = 0.0;
    for (int k = -1; k <= 1; k++) {
        for (int j = -1; j <= 1; j++) {
            for (int m = -1; m <= 1; m++) {
                vec3 g = vec3(float(m), float(j), float(k));
                vec3 r = g + hash33(i + g) - f;
                float d = dot(r, r);
                if (d < d1) { d2 = d1; d1 = d; id = hash13(i + g + 7.0); }
                else if (d < d2) { d2 = d; }
            }
        }
    }
    return vec3(sqrt(d1), sqrt(d2) - sqrt(d1), id);
}

float smin(float a, float b, float k) {
    float h = clamp(0.5 + 0.5 * (b - a) / k, 0.0, 1.0);
    return mix(b, a, h) - k * h * (1.0 - h);
}

float sdEllipsoid(vec3 p, vec3 r) {
    float k0 = length(p / r);
    float k1 = length(p / (r * r));
    return k0 * (k0 - 1.0) / k1;
}

// --- the crystals: hexagonal prisms with six-faced terminations --------------

float sdCrystal(vec3 p, vec3 sz) {
    float d = max(-p.y - 0.35, abs(p.x) - sz.x);
    d = max(d, abs(0.5 * p.x + 0.8660254 * p.z) - sz.x);
    d = max(d, abs(-0.5 * p.x + 0.8660254 * p.z) - sz.x);
    vec3 q = p - vec3(0.0, sz.y + sz.z, 0.0);
    for (int i = 0; i < 6; i++) d = max(d, dot(q, PYR[i]));
    return d;
}

float crystals(vec3 p) {
    // The cluster sits in a shell over the rock top; well clear of it, skip the loop.
    float shell = sdEllipsoid(p - vec3(0.0, 0.2, 0.0), vec3(1.15, 0.62, 0.95));
    if (shell > 0.05) return shell * 0.8;
    float d = 1e3;
    for (int i = 0; i < 12; i++) {
        vec4 b = CRY_POS[i];
        vec3 rel = p - b.xyz;
        float bd = length(rel) - b.w;
        if (bd > 0.05) { d = min(d, bd); continue; }
        vec3 lp = vec3(dot(CRY_R0[i], rel), dot(CRY_R1[i], rel), dot(CRY_R2[i], rel));
        d = min(d, sdCrystal(lp, CRY_SIZE[i]));
    }
    return d;
}

// --- the basalt ----------------------------------------------------------------

float ridged(vec3 p, int oct) {
    float a = 0.5, s = 0.0;
    for (int i = 0; i < 4; i++) {
        if (i >= oct) break;
        float n = 1.0 - abs(2.0 * vnoise(p) - 1.0);
        s += a * n * n;
        p = p * 2.07 + vec3(3.1, 1.7, 5.3);
        a *= 0.5;
    }
    return s;
}

// Crests and gullies, cracks between angular blocks, blocks at slightly
// different heights (zero at the cracks, so no step), fine grain, vesicle pits.
float rockRelief(vec3 p) {
    float off = -(ridged(p * 8.0, 3) - 0.45) * 0.07;
    vec3 v = voronoi(p * 14.0);
    off += (1.0 - smoothstep(0.0, 0.12, v.y)) * 0.013;
    off -= (v.z - 0.5) * 0.012 * smoothstep(0.0, 0.15, v.y);
    off -= (ridged(p * 40.0, 2) - 0.45) * 0.014;
    off += smoothstep(0.6, 0.9, vnoise(p * 26.0)) * 0.02;
    return off;
}

float rockBase(vec3 p, int oct) {
    float d = sdEllipsoid(p - vec3(0.0, 0.20, 0.0), vec3(0.9, 0.36, 0.7));
    if (d < 0.3) {
        d += (fbmN(p * 2.6, oct) - 0.5) * 0.22;
        // Faded in rather than switched on, so the field has no seam to trip on.
        if (oct >= 5 && d < 0.14) d += rockRelief(p) * (1.0 - smoothstep(0.06, 0.14, d));
    }
    return max(d, -p.y);
}

// --- the baked volume -----------------------------------------------------------

float rockTex(vec3 p, VOL_PARAMS) {
    float coarse = sdEllipsoid(p - vec3(0.0, 0.20, 0.0), vec3(0.9, 0.36, 0.7));
    if (coarse > 0.2) return (coarse - 0.17) * 0.9;
    return VOL_SAMPLE(clamp((p - RB_MIN) / RB_SIZE, 0.0, 1.0)).r * 0.42;
}

// The crystal distance is baked too, as an accelerator: while it says the nearest
// crystal is more than a few millimetres away, step by it; close in, switch to
// the exact faceted distance so the facets stay sharp.
float cryField(vec3 p, int oct, VOL_PARAMS) {
    if (oct < 6) {
        vec3 uvw = (p - RB_MIN) / RB_SIZE;
        // Componentwise, not all(uvw > 0.0): GLSL ES has no scalar-vector compare
        if (min(uvw.x, min(uvw.y, uvw.z)) > 0.0 && max(uvw.x, max(uvw.y, uvw.z)) < 1.0) {
            float v = VOL_SAMPLE(uvw).g;
            if (v > 0.04) return v - 0.02;
        }
    }
    return crystals(p);
}

// Rock distance, scaled to a safe step. oct 6 evaluates the full noise: normals
// come from the true surface, never from the voxel grid.
float rockField(vec3 p, int oct, VOL_PARAMS) {
    if (oct < 6) return rockTex(p, VOL_ARGS);
    return rockBase(p, 5) * 0.42;
}

float scene_map(vec3 p, int oct, VOL_PARAMS) {
    return smin(rockField(p, oct, VOL_ARGS), cryField(p, oct, VOL_ARGS), 0.03);
}

vec3 calcNormal(vec3 p, VOL_PARAMS) {
    const vec2 e = vec2(1.0, -1.0) * 0.0008;
    return normalize(e.xyy * scene_map(p + e.xyy, 6, VOL_ARGS) + e.yyx * scene_map(p + e.yyx, 6, VOL_ARGS)
                   + e.yxy * scene_map(p + e.yxy, 6, VOL_ARGS) + e.xxx * scene_map(p + e.xxx, 6, VOL_ARGS));
}

// A cheaper normal for secondary hits, seen in the floor or through glass.
vec3 calcNormalFast(vec3 p, VOL_PARAMS) {
    const vec2 e = vec2(1.0, -1.0) * 0.004;
    return normalize(e.xyy * scene_map(p + e.xyy, 4, VOL_ARGS) + e.yyx * scene_map(p + e.yyx, 4, VOL_ARGS)
                   + e.yxy * scene_map(p + e.yxy, 4, VOL_ARGS) + e.xxx * scene_map(p + e.xxx, 4, VOL_ARGS));
}

vec3 cryNormal(vec3 p) {
    const vec2 e = vec2(1.0, -1.0) * 0.0008;
    return normalize(e.xyy * crystals(p + e.xyy) + e.yyx * crystals(p + e.yyx)
                   + e.yxy * crystals(p + e.yxy) + e.xxx * crystals(p + e.xxx));
}

vec2 boundHit(vec3 ro, vec3 rd) {
    vec3 oc = ro - BOUND_C;
    float b = dot(oc, rd);
    float c = dot(oc, oc) - BOUND_R * BOUND_R;
    float h = b * b - c;
    if (h < 0.0) return vec2(-1.0, -1.0);
    float s = sqrt(h);
    return vec2(max(-b - s, 0.0), -b + s);
}

float march(vec3 ro, vec3 rd, int steps, int oct, VOL_PARAMS) {
    vec2 bh = boundHit(ro, rd);
    if (bh.y < 0.0) return -1.0;
    float t = bh.x;
    PUIKIT_LOOP for (int i = 0; i < MARCH_STEPS; i++) {
        if (i >= steps) break;
        float h = scene_map(ro + rd * t, oct, VOL_ARGS);
        if (h < 0.00025 + 0.0003 * t) return t;
        t += h * 0.9;
        if (t > bh.y) break;
    }
    return -1.0;
}

// --- the studio: key softbox (it swings), cyan rim strip, overhead fill -------

float softbox(vec3 d, vec3 axis, vec2 size, float soft) {
    float c = dot(d, axis);
    if (c <= 0.0) return 0.0;
    vec3 t = normalize(cross(axis, vec3(0.0, 1.0, 0.0)));
    vec3 b = cross(t, axis);
    vec2 uv = abs(vec2(dot(d, t), dot(d, b)) / c);
    vec2 m = 1.0 - smoothstep(size - soft, size + soft, uv);
    return m.x * m.y;
}

vec3 env(vec3 d, float rough, Look L) {
    float s = 0.01 + rough * 0.6;
    float spread = 1.0 / (1.0 + rough * 2.5);
    vec3 c = mix(vec3(0.004, 0.005, 0.006), vec3(0.028, 0.033, 0.037), smoothstep(-0.1, 0.9, d.y));
    if (d.y < -0.02) c = vec3(0.006, 0.007, 0.008);
    c += KEY_COL * 2.4 * spread * softbox(d, L.key, vec2(0.32, 0.22), s);
    c += L.rim * 3.0 * spread * softbox(d, RIM_DIR, vec2(0.05, 0.6), s);
    c += vec3(0.45, 0.5, 0.55) * 0.12 * spread
       * softbox(d, normalize(vec3(0.02, 1.0, -0.2)), vec2(0.35, 0.35), s);
    return c;
}

// --- materials -----------------------------------------------------------------

vec3 basaltRough(vec3 q) {
    float g = fbmN(q * 7.0, 3);
    vec3 a = vec3(0.026, 0.028, 0.03) * (0.7 + 0.6 * g);
    a *= 1.0 - 0.6 * smoothstep(0.76, 0.82, vnoise(q * 34.0));                          // vesicles
    a = mix(a, vec3(0.22, 0.23, 0.23), smoothstep(0.92, 0.96, vnoise(q * 90.0)) * 0.4); // phenocrysts
    a = mix(a, a * vec3(1.35, 1.05, 0.8), smoothstep(0.5, 0.8, vnoise(q * 3.0)) * 0.5); // weathering
    return a;
}

// x = how glassy (1 crystal, 0 basalt), y = how much of the glass is coated.
vec2 glassMix(vec3 q, VOL_PARAMS) {
    float r = rockTex(q, VOL_ARGS) / 0.42 * 0.75, c = crystals(q);
    float m = smoothstep(-0.06, 0.06, r - c);
    float grains = smoothstep(0.78, 0.86, vnoise(q * 13.0)) * smoothstep(0.25, 0.0, c);
    m = max(m, grains);
    float coat = smoothstep(0.35, 0.8, fbmN(q * 16.0, 3) + (0.05 - max(r, 0.0)) * 7.0);
    return vec2(clamp(m, 0.0, 1.0), coat);
}

vec3 chlorite(vec3 q) {
    return mix(vec3(0.018, 0.034, 0.02), vec3(0.05, 0.075, 0.035), fbmN(q * 30.0, 3))
         * (0.7 + 0.6 * vnoise(q * 120.0));
}

// Light toward the key: soft shadows, tinted (not blocked) where it passes
// through a crystal. The start is jittered per pixel to break up banding.
vec3 lightTransmit(vec3 ro, vec3 rd, Look L, VOL_PARAMS) {
    if (boundHit(ro, rd).y < 0.0) return vec3(1.0, 1.0, 1.0);
    float sr = 1.0, sc = 1.0;
    float t = 0.03 + 0.03 * hash13(vec3(L.frag, L.time));
    PUIKIT_LOOP for (int i = 0; i < 40; i++) {
        vec3 p = ro + rd * t;
        float hr = rockTex(p, VOL_ARGS);
        float hc = cryField(p, 4, VOL_ARGS);
        sr = min(sr, 9.0 * hr / t);
        sc = min(sc, 9.0 * hc / t);
        t += clamp(min(hr, hc), 0.015, 0.2);
        if (sr < 0.002 || t > 4.0) break;
    }
    sr = clamp(sr, 0.0, 1.0);
    sc = clamp(sc, 0.0, 1.0);
    return vec3(sr, sr, sr) * mix(L.shadow, vec3(1.0, 1.0, 1.0), sc);
}

float calcAO(vec3 p, vec3 n, VOL_PARAMS) {
    float o = 0.0, s = 1.0;
    for (int i = 0; i < 5; i++) {
        float h = 0.01 + 0.06 * float(i);
        // The first taps see the baked full detail, the surface's own, or AO
        // reads as stripes; the outer ones only need the shape.
        float d = scene_map(p + n * h, i < 2 ? 5 : 2, VOL_ARGS);
        o += (h - d) * s;
        s *= 0.7;
    }
    return clamp(1.0 - 2.2 * o, 0.0, 1.0);
}

// Surface shading. The shadow toward the key (tr) and the occlusion (ao) are
// computed once per pixel, at whatever the primary ray hit, and handed in: they
// are the dear loops, and the rock, the coat and the floor all share them.
vec3 shadeSurf(vec3 p, vec3 n, vec3 rd, vec3 alb, float rough, float F0,
                               vec3 tr, float ao, Look L) {
    float dif = max(dot(n, L.key), 0.0);
    float rim = max(dot(n, RIM_DIR), 0.0);
    float nv = max(dot(n, -rd), 0.0);
    float fr = F0 + (max(1.0 - rough, F0) - F0) * puikit_pow(1.0 - nv, 5.0);
    vec3 col = alb * (KEY_COL * dif * tr + L.rim * rim * 0.45 + env(n, 1.0, L) * 0.25 * ao);
    vec3 h = normalize(L.key - rd);
    float nh = max(dot(n, h), 0.0);
    float a = max(rough * rough, 0.002), a2 = a * a;
    float dd = nh * nh * (a2 - 1.0) + 1.0;
    col += KEY_COL * tr * (a2 / (PI * dd * dd)) * fr * dif * 0.25 * smoothstep(0.1, 0.3, rough);
    col += env(reflect(rd, n), rough, L) * fr * ao * mix(vec3(1.0, 1.0, 1.0), tr, 0.5) * mix(1.0, 0.2, rough);
    return col;
}

vec3 glassGrain(vec3 n, vec3 rd, Look L) {
    float F = 0.05 + 0.95 * puikit_pow(1.0 - max(dot(n, -rd), 0.0), 5.0);
    float lit = 0.3 + 0.7 * max(dot(n, L.key), 0.0);
    vec3 body = vec3(0.02, 0.09, 0.11) * lit + L.scatter * 0.6 * 0.22 * lit;
    return mix(body, env(reflect(rd, n), 0.03, L), F);
}

// Secondary hits (the floor's reflection, the view through a crystal): no
// shadows, no occlusion, no recursion.
vec3 surfaceSimple(vec3 p, vec3 n, vec3 rd, Look L, VOL_PARAMS) {
    vec2 g = glassMix(p, VOL_ARGS);
    vec3 glass = mix(glassGrain(n, rd, L),
                       shadeSurf(p, n, rd, chlorite(p), 0.4, 0.04, vec3(1.0, 1.0, 1.0), 1.0, L), g.y);
    return mix(shadeSurf(p, n, rd, basaltRough(p), 0.62, 0.04, vec3(1.0, 1.0, 1.0), 1.0, L), glass, g.x);
}

// The floor's own light, without its reflection (which is fetched with the
// other secondary rays, see the fragment).
vec3 floorBase(vec3 P, vec3 tr, float ao, Look L) {
    vec3 alb = vec3(0.022, 0.025, 0.028) * (0.85 + 0.3 * vnoise(P * 60.0));
    return alb * (KEY_COL * L.key.y * tr + env(vec3(0.0, 1.0, 0.0), 1.0, L) * 0.8 * ao);
}

// A crystal's light, split in two: what the glass gives itself (reflection,
// inclusions, glow, milkiness) and how much of whatever lies behind it reaches
// the eye, with the ray that goes to fetch it. The fetch is done by the caller,
// once per pixel, together with the floor's reflection.
struct Glass {
    vec3 col; vec3 w;          // own light; the weight of what lies behind
    vec3 o; vec3 d;            // the ray out of the crystal
    vec3 rdi; vec3 ne;         // for dispersion where it leaves into the studio
    float fetch;                   // 1 when there is something behind to fetch
};

Glass shadeCrystal(vec3 p, vec3 n, vec3 rd, Look L, VOL_PARAMS) {
    float nv = max(dot(n, -rd), 0.0);
    float F = 0.05 + 0.95 * puikit_pow(1.0 - nv, 5.0);
    vec3 refl = env(reflect(rd, n), 0.015, L);
    vec3 rdi = refract(rd, n, 1.0 / IOR);
    float t = 0.004, milk = 0.0;
    vec3 q = p;
    // Green chlorite inclusions suspended in the glass, front to back.
    vec3 incCol = vec3(0.0, 0.0, 0.0);
    float incA = 0.0;
    float lit0 = 0.35 + 0.65 * max(dot(n, L.key), 0.0);
    PUIKIT_LOOP for (int i = 0; i < 36; i++) {
        q = p + rdi * t;
        float d = -crystals(q);
        float dt = clamp(d, 0.003, 0.012);
        vec2 ci = VOL_SAMPLE(clamp((q - RB_MIN) / RB_SIZE, 0.0, 1.0)).ba;
        float dens = smoothstep(0.6, 0.74, ci.x);
        if (dens > 0.0) {
            vec3 c = mix(vec3(0.05, 0.10, 0.05), vec3(0.12, 0.16, 0.08), ci.y) * KEY_COL * lit0;
            float a = 1.0 - exp(-dens * dt * 80.0);
            vec3 absorbed = exp(-t * L.absorb);
            incCol += (1.0 - incA) * a * c * absorbed;
            incA += (1.0 - incA) * a;
        }
        milk += dt * 4.0 * (0.4 + 0.6 * ci.y);
        if (d < 0.0015 || incA > 0.97) break;
        t += dt;
    }
    Glass g;
    g.fetch = 0.0;
    g.o = q;
    g.d = vec3(0.0, 1.0, 0.0);
    g.rdi = rdi;
    g.ne = n;
    vec3 behind = vec3(0.0, 0.0, 0.0);
    if (incA <= 0.97) {
        vec3 ne = cryNormal(q);
        vec3 dG = refract(rdi, -ne, IOR);
        if (dot(dG, dG) < 1e-4) {
            behind = env(reflect(rdi, -ne), 0.04, L) * 0.9;           // total internal reflection
        } else {
            g.fetch = 1.0;
            g.o = q + dG * 0.01;
            g.d = dG;
            g.ne = ne;
        }
    }
    vec3 trans = (1.0 - incA) * exp(-t * L.absorb);
    float lit = 0.25 + 0.75 * max(dot(n, L.key), 0.0);
    vec3 own = incCol + trans * behind + L.scatter * 0.32 * lit * (1.0 - exp(-t * 6.5));
    vec3 milkCol = L.milk * (0.10 + 0.45 * lit);
    float mk = 1.0 - exp(-milk);
    g.col = mix(mix(own, milkCol, mk), refl, F);
    g.w = trans * (1.0 - mk) * (1.0 - F);
    return g;
}

// Fine grit as a normal map, each scale fading out once its grains are smaller
// than about a pixel at this distance, so it never shimmers. w = the height.
float grit(vec3 q, float f1, float f2) {
    return 0.55 * f1 * vnoise(q * 160.0) + 0.3 * f2 * vnoise(q * 420.0)
         + 0.15 * f1 * (1.0 - abs(2.0 * vnoise(q * 90.0) - 1.0));
}

vec4 gritNormal(vec3 p, vec3 n, Look L) {
    float px = length(p - L.cam) * L.px;                      // world size of one pixel here
    float f1 = 1.0 - smoothstep(0.25, 0.6, px * 160.0);
    float f2 = 1.0 - smoothstep(0.25, 0.6, px * 420.0);
    float h = grit(p, f1, f2);
    if (f1 <= 0.0) return vec4(n, h);
    const float e = 0.0006;
    const vec2 k = vec2(1.0, -1.0) * e;
    vec3 g = (k.xyy * grit(p + k.xyy, f1, f2) + k.yyx * grit(p + k.yyx, f1, f2)
              + k.yxy * grit(p + k.yxy, f1, f2) + k.xxx * grit(p + k.xxx, f1, f2)) / (4.0 * e * e);
    return vec4(normalize(n - 0.0036 * (g - n * dot(g, n))), h);
}

vec3 shadeBasalt(vec3 p, vec3 n, vec3 rd, vec3 tr, float ao, Look L) {
    vec4 gn = gritNormal(p, n, L);
    vec3 alb = basaltRough(p) * (0.6 + 0.8 * gn.w);
    return shadeSurf(p, gn.xyz, rd, alb, 0.58, 0.04, tr, ao, L);
}

// The volume: x rock distance, y crystal distance (both clamped to +-0.4),
// z the inclusion field, w the milkiness noise.
vec4 puikit_bg_bake(vec4 pos) {
    vec3 uvw = vec3(pos.xy / pass_target.xy, (pass_target.w + 0.5) / pass_target.z);
    vec3 bp = RB_MIN + uvw * RB_SIZE;
    vec2 d = clamp(vec2(rockBase(bp, 5), crystals(bp)), -0.4, 0.4);
    return vec4(d, clamp(fbmN(bp * 20.0 + 2.0, 3) + 0.04, 0.0, 1.0), vnoise(bp * 40.0));
}

vec4 puikit_bg_fragment(vec4 pos) {
    float s = time + START;
    // The camera hovers low over the rock top and aims just above it, so a few
    // crystals stand in frame against the rock rather than filling it.
    float th = 0.9 + s * 0.045, R = 1.0 + 0.12 * sin(s * 0.07);
    vec3 ro = vec3(R * cos(th), 0.55 + 0.16 * sin(s * 0.043), R * 0.8 * sin(th));
    float pt = th + 0.45 * sin(s * 0.05), f = 0.38 + 0.2 * sin(s * 0.041);
    vec3 tgt = vec3(0.9 * f * cos(pt), 0.2 + 0.36 * sqrt(1.0 - f * f) + 0.05, 0.7 * f * sin(pt));
    float focal = 2.2;
    float A = 2.25 + 0.55 * sin(s * 0.1);

    vec3 tint = ink.rgb;
    Look L;
    L.key = normalize(vec3(cos(A) * 0.85, 0.85, sin(A) * 0.85));
    L.rim = tint * 1.5;
    L.absorb = -log(max(tint, vec3(0.02, 0.02, 0.02))) * ABSORB_K;
    L.scatter = tint * SCATTER_K;
    L.shadow = min(tint * SHADOW_K, vec3(1.0, 1.0, 1.0));
    L.milk = tint * MILK_K;
    L.cam = ro;
    L.px = 1.0 / (focal * resolution.y);
    L.time = s;
    L.frag = pos.xy;

    vec2 uv = vec2(pos.x - 0.5 * resolution.x, 0.5 * resolution.y - pos.y) / resolution.y;
    vec3 ww = normalize(tgt - ro), uu = normalize(cross(ww, vec3(0.0, 1.0, 0.0))), vv = cross(uu, ww);
    vec3 rd = normalize(uv.x * uu + uv.y * vv + focal * ww);

    vec3 bg = vec3(0.006, 0.007, 0.008) + vec3(0.024, 0.029, 0.033) * smoothstep(-0.2, 0.6, rd.y);
    vec3 col = bg;
    float depth = 30.0;
    // What the primary ray found: 1 the specimen, 2 the floor, 0 the studio.
    int kind = 0;
    vec3 P = ro, N = vec3(0.0, 1.0, 0.0);
    float hit = march(ro, rd, MARCH_STEPS, 5, VOL_ARGS);
    if (hit > 0.0) {
        // Settle onto the surface: an overshoot into steep relief would leave the
        // point inside the rock, where its own shadow reads as contour stripes.
        for (int k = 0; k < 6; k++) hit += scene_map(ro + rd * hit, 5, VOL_ARGS) * 0.6;
        P = ro + rd * hit;
        N = calcNormal(P, VOL_ARGS);
        kind = 1;
        depth = hit;
    } else if (rd.y < 0.0) {
        depth = -ro.y / rd.y;
        P = ro + rd * depth;
        kind = 2;
    }

    // Shadow and occlusion, once, at whatever was hit.
    vec3 tr = vec3(1.0, 1.0, 1.0);
    float ao = 1.0;
    if (kind != 0) {
        tr = lightTransmit(P + N * (kind == 1 ? 0.02 : 0.002), L.key, L, VOL_ARGS);
        if (kind == 1 || length(P.xz) < 1.8) ao = calcAO(P, N, VOL_ARGS);
    }

    // At most one secondary ray per pixel -- through a crystal, or the floor's
    // reflection -- fetched below, with its weight in the final colour.
    vec3 sw = vec3(0.0, 0.0, 0.0), so = P, sd = N, srdi = rd, sne = N;
    int smode = 0;
    if (kind == 1) {
        vec2 g = glassMix(P, VOL_ARGS);
        vec3 rockC = vec3(0.0, 0.0, 0.0), clearC = vec3(0.0, 0.0, 0.0), coatC = vec3(0.0, 0.0, 0.0);
        if (g.x < 0.99) rockC = shadeBasalt(P, N, rd, tr, ao, L);
        if (g.x > 0.01) {
            if (g.y < 0.99) {
                if (crystals(P) < 0.03) {
                    Glass gl = shadeCrystal(P, N, rd, L, VOL_ARGS);
                    clearC = gl.col;
                    if (gl.fetch > 0.5) {
                        sw = gl.w * (1.0 - g.y) * g.x;
                        so = gl.o;
                        sd = gl.d;
                        srdi = gl.rdi;
                        sne = gl.ne;
                        smode = 1;
                    }
                } else {
                    clearC = glassGrain(N, rd, L);
                }
            }
            if (g.y > 0.01) coatC = shadeSurf(P, N, rd, chlorite(P), 0.4, 0.04, tr, ao, L);
        }
        col = mix(rockC, mix(clearC, coatC, g.y), g.x);
    } else if (kind == 2) {
        float fade = exp(-dot(P.xz, P.xz) * 0.10);
        float fr = 0.03 + 0.97 * puikit_pow(1.0 - max(dot(N, -rd), 0.0), 5.0);
        col = mix(bg, floorBase(P, tr, ao, L), fade);
        sw = vec3(1.0, 1.0, 1.0) * (fade * fr * 0.85);
        so = P + N * 0.003;
        sd = reflect(rd, N);
        smode = 2;
    }
    if (smode != 0) {
        float h = march(so, sd, smode == 2 ? 70 : 40, smode == 2 ? 3 : 2, VOL_ARGS);
        vec3 behind;
        if (h > 0.0) {
            vec3 s2 = so + sd * h;
            behind = surfaceSimple(s2, calcNormalFast(s2, VOL_ARGS), sd, L, VOL_ARGS)
                   * (smode == 2 ? exp(-h * 1.8) : 1.0);
        } else if (smode == 2) {
            behind = env(sd, 0.35, L) * 0.4;
        } else if (sd.y < 0.0) {
            vec3 q = so - sd * 0.01;
            behind = floorBase(q + sd * (-q.y / sd.y), vec3(1.0, 1.0, 1.0), 1.0, L);
        } else {
            // Dispersion as the light leaves the glass into the studio.
            vec3 dR = refract(srdi, -sne, 1.53), dB = refract(srdi, -sne, 1.575);
            behind = vec3(env(dR, 0.02, L).r, env(sd, 0.02, L).g, env(dB, 0.02, L).b);
        }
        col += sw * behind;
    }
    // Linear HDR; inverse depth in alpha for the lens's depth of field.
    return vec4(max(col * EXPOSURE, 0.0), 1.0 / depth);
}
"""


#: The lens: a macro's depth of field, bloom on the glints, vignette, fine grain.
LENS = Look(bloom=1.4, threshold=0.75, vignette=0.32, grain=0.06, dof=0.014,
            focus_range=2.6)


def _clamped(value, default: float, lo: float, hi: float) -> float:
    try:
        v = float(default if value is None else value)
    except (TypeError, ValueError):
        v = default
    return min(hi, max(lo, v))


def crystal_look(brightness=None, focus=None) -> Look:
    """:data:`LENS` with a theme's ``brightness`` ceiling (0..1, default 0.5) and
    ``focus`` (the depth of field's strength, 0..2, 0 off)."""
    return replace(LENS, level=_clamped(brightness, DEFAULT_BRIGHTNESS, 0.0, 1.0),
                   dof=LENS.dof * _clamped(focus, 1.0, 0.0, 2.0))


def crystal_shader(exposure=None, brightness=None, focus=None) -> dict:
    """The ``Shader`` fields for the Crystal scene with a theme's options applied:
    ``exposure`` (0.1..4, 1.25 as tuned), ``brightness`` (the picture's ceiling,
    0..1, default 0.5) and ``focus`` (how strong the depth of field is, 0..2, 1
    as tuned; 0 turns it off). Bad values fall back to the defaults."""
    options = dict(exposure=repr(_clamped(exposure, 1.25, 0.1, 4.0)))
    return {
        **lens_shader(
            _OPTIONS.format(**options) + CRYSTAL_BODY.replace("// @LAYOUT@", _layout_constants()),
            crystal_look(brightness, focus), scene_inputs=("rock",),
            scene_targets=(Target("rock", size=VOLUME_SIZE),),
            scene_once=(Pass("puikit_bg_bake", "rock", once=True),)),
        # No pixel_density, unlike Earth and Blocks: held at Retina's 0.9 pixels
        # per point on a standard display it rendered 1296 x 810 for a 1440 x
        # 900 window, 33 ms a frame on the VM it was measured in, its whole
        # 30 fps budget; the depth of field blurs most of the frame anyway.
        "resolution_scale": RESOLUTION_SCALE,
        "frame_rate": FRAME_RATE,
        "idle": "freeze",
    }


def crystal_graph(exposure=None, brightness=None, focus=None):
    """The Crystal scene with a theme's options applied, as a render graph
    (``Scene(graph=)``, every backend from one source): the passes of
    :func:`crystal_shader` - the volume baked once, slice by slice, then the
    scene filmed through the lens. ``exposure`` is the graph's parameter,
    ``brightness`` and ``focus`` its look table, and the glass follows the
    theme's ink, so the source is the same for every theme."""
    from puikit.gpu import graph as g

    from .background_graph import HDR, HDR_FALLBACK, Step
    from .background_lens import lens_graph

    params = (g.Param("exposure", "float", _clamped(exposure, 1.25, 0.1, 4.0),
                      min=0.1, max=4.0),)
    rock = g.Target("rock", format=HDR, size=VOLUME_SIZE, fallback=HDR_FALLBACK)
    return lens_graph(_OPTIONS_GRAPH + CRYSTAL_BODY.replace("// @LAYOUT@", _layout_constants()),
                      crystal_look(brightness, focus), scene_inputs={1: "rock"},
                      scene_targets=(rock,),
                      scene_steps=(Step("puikit_bg_bake", "rock", when="once"),),
                      label="Crystal", params=params,
                      shared={11: g.Block({"EXPOSURE": g.param("exposure")})}, theme=True)


def crystal_scene(exposure=None, brightness=None, focus=None) -> dict:
    """The ``Scene`` fields for the Crystal scene with a theme's options
    applied: :func:`crystal_graph`'s render graph, at the scale and frame rate
    :func:`crystal_shader` draws at, frozen when the app idles."""
    return {"graph": crystal_graph(exposure, brightness, focus),
            "resolution_scale": RESOLUTION_SCALE, "frame_rate": FRAME_RATE, "idle": "freeze"}

