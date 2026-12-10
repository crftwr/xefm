"""Geometry versions of the line scenes, made for a handheld GPU (XeFM Pocket).

The starfield and the hologram find their objects per pixel: every pixel
runs every depth layer's cell lookup (10 and 12 layers) to learn which star
or panel could cover it, though only a few hundred stars and a few thousand
panels exist. Here each object is placed once, as geometry, from the same
hashes and closed forms of time, and its own pixels are shaded with the
scene's own code; the pixels it does not cover cost nothing.

Both draw into a target with ``max`` blending - the scenes combine their
layers with ``max`` - then a full-screen pass colours it (and, for the
hologram, adds the per-pixel fields that were already cheap: the
concentration lines, the ambient field and the fast lanes).

PuiKit's geometry passes (``Pass.vertex``, @preview) draw them on every
backend - GL ES, and Metal and Direct3D 11 translated (PuiKit 1.51.0). The
starfield's, hologram's and wave's look like their scenes and are drawn on
every platform; the rest, which change the look, on XeFM Pocket
(``xefm.background_experiment``'s ``DEFAULTS`` and ``POCKET_DEFAULTS``), or
on a test device by ``background_experiment.json``'s ``variant``.
"""

from __future__ import annotations

from puikit.background import Pass, Target

import math

from .background_shaders import HOLOGRAM_GLSL, STARFIELD_GLSL, WAVE_GLSL

_ENTRY = "vec4 puikit_bg_fragment(vec2 pos) {"

_COMMON = """
#define XEFM_RP (pixel_scale * 0.5)
#ifdef XEFM_GRAPH
// A render graph's input is the size of the target read, sampled clamped at
// its edges (xefm.background_graph).
vec2 xm_fit(int slot, vec2 pos) { return pos / pass_target.xy; }
#else
vec2 xm_fit(int slot, vec2 pos) {
    vec4 info = pass_inputs[slot];
    float s = info.w > 0.0 ? info.w : 1.0;
    vec2 h = 0.5 / max(info.xy, vec2(1.0));
    return clamp(pos / pass_target.xy, h, 1.0 - h) * s;
}
#endif
vec4 xm_clear(vec4 pos) { return vec4(0.0); }
#ifdef PUIKIT_VERTEX_STAGE
const vec4 XM_NOWHERE = vec4(0.0, 0.0, 2.0, 1.0);
out vec4 xv0; out vec4 xv1; out vec4 xv2;
// Quad corner of a vertex in a list of quads: (along 0/1, side -1/1).
void xm_corner(int vid, out int along, out float side) {
    int c = vid - (vid / 6) * 6;
    along = (c == 1 || c == 4 || c == 5) ? 1 : 0;
    side = (c == 2 || c == 3 || c == 5) ? 1.0 : -1.0;
}
#elif defined(PUIKIT_MESH)
in vec4 xv0; in vec4 xv1; in vec4 xv2;
#endif
"""


def _body(glsl: str) -> str:
    """A scene's GLSL up to its single-pass entry: its tunables and helpers."""
    assert _ENTRY in glsl
    return glsl.split(_ENTRY)[0]


# --- starfield ----------------------------------------------------------------------

STAR_CELLS = 6          # stars lie in [-1, 1]: cells -3..2 on each axis

_STARFIELD = r"""
uniform sampler2D puikit_s0_sf;

#ifdef PUIKIT_VERTEX_STAGE
// One star of one layer: the streak from its tail to its head, as a quad
// one dot radius wider all round, in Retina pixels from the centre.
vec4 sf_star_vs(int vid, int iid) {
    int i = iid / 36, c = iid - i * 36;
    vec2 cell = vec2(float(c - (c / 6) * 6 - 3), float(c / 6 - 3));
    float travel = fract(time * RATE + float(i) / float(LAYERS));
    float alpha = min(1.0, travel / FADE_IN);
    if (alpha <= 0.0) return XM_NOWHERE;
    float span = Z_FAR - Z_NEAR;
    float z = Z_FAR - travel * span;
    float zt = min(Z_FAR, z + TAIL);
    vec2 j = hash21(cell + vec2(float(i) * 17.0, float(i) * 31.0));
    vec2 star = (cell + j) / DENSITY;
    if (abs(star.x) > 1.0 || abs(star.y) > 1.0) return XM_NOWHERE;
    float rp = XEFM_RP;
    vec2 halfRes = pass_target.xy * 0.5 / rp;
    vec2 A = star * halfRes;
    float L = length(A);
    if (L < 1e-4) return XM_NOWHERE;
    vec2 dir = A / L, nrm = vec2(-dir.y, dir.x);
    float dotR = max(DOT_PX, 1.0 / rp);
    int along; float side;
    xm_corner(vid, along, side);
    vec2 p = (along == 1 ? dir * (L / z + dotR) : dir * (L / zt - dotR)) + nrm * side * dotR;
    float bright = 0.55 + 0.45 * hash11(cell.x * 73.0 + cell.y * 149.0 + float(i));
    xv0 = vec4(p, L / zt, L / z);
    xv1 = vec4(dir, alpha * bright, 1.0 - z / Z_FAR);
    return vec4(p * rp / (pass_target.xy * 0.5), 0.0, 1.0);
}
#endif

#ifdef PUIKIT_MESH
vec4 sf_star_fs(vec4 pos) {
    float rp = XEFM_RP;
    float dotR = max(DOT_PX, 1.0 / rp);
    float dotGain = DOT_PX / dotR;
    vec2 P = xv0.xy, dir = xv1.xy;
    float along = clamp(dot(P, dir), xv0.z, xv0.w);
    float d = length(P - dir * along);
    float q = max(0.0, 1.0 - d / dotR);
    float splat = q * q * dotGain;
    return vec4(splat * xv1.z, splat * xv1.w, 0.0, 0.0);
}
#endif

vec4 sf_composite(vec4 pos) {
    vec4 m = texture(puikit_s0_sf, xm_fit(0, pos.xy));
    vec3 rgb = mix(ink.rgb, vec3(1.0), clamp(m.g, 0.0, 1.0) * NEAR_GLOW);
    rgb = mix(backdrop.rgb, rgb, clamp(m.r, 0.0, 1.0) * opacity);
    return vec4(rgb, 1.0);
}
"""


def starfield_mesh(fields: dict) -> dict:
    """The starfield's fields with its stars as geometry."""
    return {**fields,
            "source_glsl": _COMMON + _body(STARFIELD_GLSL) + _STARFIELD,
            "targets": (Target("sf", format="rgba8"),),
            "passes": (Pass("xm_clear", "sf"),
                       Pass("sf_star_fs", "sf", vertex="sf_star_vs", vertices=6,
                            instances=10 * STAR_CELLS * STAR_CELLS, blend="max"),
                       Pass("sf_composite", None, inputs=("sf",)))}


# --- hologram -----------------------------------------------------------------------

HG_LAYERS = 12
HG_NX = 40              # cells across a plane at its farthest, for aspect 2
HG_NY = 22

_HOLOGRAM = r"""
uniform sampler2D puikit_s0_hg;
const int HG_NX = %(nx)d;
const int HG_NY = %(ny)d;

#ifdef PUIKIT_VERTEX_STAGE
// One cell of one plane: its panel, if it has one now, as a quad. Every test
// the per-pixel loop made is made here once per panel, with the same hashes.
vec4 hg_panel_vs(int vid, int iid) {
    int per = HG_NX * HG_NY;
    int i = iid / per, c = iid - i * per;
    int cyi = c / HG_NX, cxi = c - cyi * HG_NX;
    float t = time;
    float raw = t * RATE + float(i) / float(LAYERS);
    float travel = fract(raw);
    float cycle = pk_fmod(floor(raw), CYCLE_WRAP);
    float z = 1.0 / mix(1.0 / Z_FAR, 1.0 / Z_NEAR, travel);
    float alpha = min(1.0, travel / FADE_IN) * (1.0 - smoothstep(1.0 - FADE_OUT, 1.0, travel));
    if (alpha <= 0.002) return XM_NOWHERE;
    vec2 halfRes = pass_target.xy * 0.5;
    float aspect = halfRes.x / halfRes.y;
    vec2 cell = vec2(floor(-aspect * z * GRID) + float(cxi), floor(-z * GRID) + float(cyi));
    if (cell.x > aspect * z * GRID || cell.y > z * GRID) return XM_NOWHERE;
    vec3 lh = hash33(cell * 0.61 + vec2(float(i) * 3.0, 7.0));
    float lifeT = t * LIFE_RATE + lh.x * 11.0;
    float lifeGen = pk_fmod(floor(lifeT), CYCLE_WRAP);
    float lifePh = fract(lifeT);
    float life = smoothstep(0.0, LIFE_IN, lifePh) * (1.0 - smoothstep(1.0 - LIFE_OUT, 1.0, lifePh));
    if (life <= 0.002) return XM_NOWHERE;
    vec3 ph = hash33(cell + vec2(cycle * 13.0 + float(i) * 57.0 + lifeGen * 29.0,
                                 cycle * 7.0 - float(i) * 23.0 + lifeGen * 41.0));
    if (ph.x > PANEL_KEEP) return XM_NOWHERE;
    vec3 qh = hash33(cell * 1.37 + vec2(float(i) * 11.0, cycle * 3.0 + lifeGen * 17.0));
    float pw = PANEL_W_MIN + PANEL_W_RNG * ph.y;
    float panelH = PANEL_H_MIN + PANEL_H_RNG * ph.z;
    float pixCell = z * GRID / halfRes.y;
    float resolve = 1.0 - smoothstep(RESOLVE * 0.5, RESOLVE, (pixCell / panelH) * ROWS);
    if (resolve <= 0.0) return XM_NOWHERE;
    float depth = 1.0 - travel;
    float bright = (0.3 + 0.7 * ph.y) * alpha * life * resolve * mix(1.0, DEPTH_DIM, depth);
    int along; float side;
    xm_corner(vid, along, side);
    float lx = float(along), ly = side > 0.0 ? 1.0 : 0.0;
    vec2 f = vec2((1.0 - pw) * qh.x + lx * pw, (1.0 - panelH) * qh.y + ly * panelH);
    vec2 P = (cell + f) / GRID / z * halfRes.y;
    xv0 = vec4(lx, ly, pixCell, bright);
    xv1 = vec4(pw, panelH, qh.z, fract(qh.y * 11.7));
    xv2 = vec4(cell.x * 13.0 + float(i), cell.y * 29.0 + cycle + lifeGen * 7.0,
               fract(qh.x * 7.3) < FRAME_SHARE ? 1.0 : 0.0, z);
    return vec4(P / halfRes, 0.0, 1.0);
}
#endif

#ifdef PUIKIT_MESH
vec4 hg_panel_fs(vec4 pos) {
    float lx = clamp(xv0.x, 0.0, 1.0), ly = clamp(xv0.y, 0.0, 1.0);
    float pixCell = xv0.z, bright = xv0.w, pw = xv1.x, panelH = xv1.y;
    vec2 r = panel_content(lx, ly, pixCell, pw, panelH, xv2.xy, xv1.z, xv1.w, time);
    float a = r.x;
    if (xv2.z > 0.5) {
        float edge = min(min(lx, 1.0 - lx) * pw, min(ly, 1.0 - ly) * panelH) / pixCell;
        a = max(a, (1.0 - smoothstep(0.6, 1.6, edge)) * FRAME_ALPHA);
    }
    a *= bright;
    return vec4(a, r.y * bright, a * (1.0 - xv2.w / Z_FAR), 0.0);
}
#endif

vec4 hg_composite(vec4 pos) {
    vec4 m = texture(puikit_s0_hg, xm_fit(0, pos.xy));
    float lit = m.r, warm = m.g, hot = m.b;
    float rp = XEFM_RP;
    vec2 halfRes = pass_target.xy * 0.5;
    vec2 P = pos.xy - halfRes;
    float t = time;
%(rest)s
}
"""

_HG_REST_START = "    // --- concentration lines"


def _hologram_rest() -> str:
    """The per-pixel tail of the hologram's entry (concentration lines, the
    ambient and fast fields, the colour), as it stands in the scene."""
    entry = HOLOGRAM_GLSL.split(_ENTRY)[1]
    assert _HG_REST_START in entry
    tail = entry.split(_HG_REST_START)[1]
    return _HG_REST_START + tail.rsplit("}", 1)[0]


def hologram_mesh(fields: dict, aspect_max: float = 2.0) -> dict:
    """The hologram's fields with its panels as geometry. ``aspect_max``: the
    widest window whose planes it covers; a wider one loses its side panels."""
    nx = int(math.ceil(HG_NX * aspect_max / 2.0))
    src = _HOLOGRAM % dict(nx=nx, ny=HG_NY, rest=_hologram_rest())
    return {**fields,
            "source_glsl": _COMMON + _body(HOLOGRAM_GLSL) + src,
            "targets": (Target("hg", format="rgba8"),),
            "passes": (Pass("xm_clear", "hg"),
                       Pass("hg_panel_fs", "hg", vertex="hg_panel_vs", vertices=6,
                            instances=HG_LAYERS * nx * HG_NY, blend="max"),
                       Pass("hg_composite", None, inputs=("hg",)))}


# --- wave ---------------------------------------------------------------------------

#: The wave's octaves: (frequency factor, rotation rate, phase, weight).
WAVE_OCTAVES = ((1.00, 0.050, 0.0, 1.00), (1.70, -0.037, 2.1, 0.80), (2.60, 0.021, 4.7, 0.60))
WAVE_ASPECT_MAX = 2.2   # widest window the column count covers, by default

_WAVE = r"""
uniform sampler2D puikit_s0_wv;

#ifdef PUIKIT_VERTEX_STAGE
// One candidate dot of one slab and one octave: the cells along the line the
// slab's pixels sample (pass_params: octave, columns). A dot nearer that line
// than its radius is drawn, as a point covering where the slab would find it.
vec4 wv_dot_vs(int vid, int iid) {
#ifdef XEFM_QUAD_POINTS
    // Each point as a quad of its size (xefm.background_graph.graph_from_fields).
    int xm_along; float xm_side;
    xm_corner(vid, xm_along, xm_side);
    vid /= 6;
#endif
    gl_PointSize = 1.0;
    float t = time;
    int o = int(pass_params.x + 0.5), cols = int(pass_params.y + 0.5);
    int per = cols * 3;
    int i = vid / per, rem = vid - i * per, col = rem / 3, row = rem - (rem / 3) * 3 - 1;
    float freq = FREQ * pass_params.z;
    float ang = o == 0 ? 0.050 * t : (o == 1 ? -0.037 * t + 2.1 : 0.021 * t + 4.7);
    float fi = (float(i) + 0.5) / float(LAYERS);
    float z = 1.0 / mix(1.0 / Z_NEAR, 1.0 / Z_FAR, fi);
    vec2 res = pass_target.xy;
    float aspect = res.x / res.y;
    float W = 0.5 * aspect * z / FOCAL;
    float s = sin(ang), c = cos(ang);
    vec2 cell;
    if (abs(c) >= abs(s)) {
        float qa = freq * (-c * W - s * z), qb = freq * (c * W - s * z);
        float X = floor(min(qa, qb)) + float(col);
        if (X > max(qa, qb)) return XM_NOWHERE;
        float w = ((X + 0.5) / freq + s * z) / c;
        cell = vec2(X, floor(freq * (s * w + c * z)) + float(row));
    } else {
        float qa = freq * (-s * W + c * z), qb = freq * (s * W + c * z);
        float Y = floor(min(qa, qb)) + float(col);
        if (Y > max(qa, qb)) return XM_NOWHERE;
        float w = ((Y + 0.5) / freq - c * z) / s;
        cell = vec2(floor(freq * (c * w - s * z)) + float(row), Y);
    }
    vec3 rnd = hash33(cell);
    vec2 cq = (cell + vec2(0.5) + (rnd.xy - 0.5) * 0.62) / freq;
    float wc = dot(cq, vec2(c, s));
    float dperp = abs(dot(cq, vec2(-s, c)) - z) * freq;
    float lodPix = (z / FOCAL) / res.y;
    float r = max(DOT_FRAC, lodPix * freq);
    if (dperp >= r || abs(wc) > W + r / freq) return XM_NOWHERE;
    float h = surface(wc, z, t);
    float loft = rnd.z * rnd.z * rnd.z;
    float py = h + loft * SPRAY;
    vec2 uvc = vec2(wc * FOCAL / z / aspect + 0.5, HORIZON + (CAM_H - py) * FOCAL / z);
    float k = FOCAL / z * res.y;
    float hx = sqrt(max(r * r - dperp * dperp, 0.0)) / freq * k;
    float hy = r / freq * THICK * k;
    gl_PointSize = 2.0 * max(hx, hy) + 2.0;
    xv0 = vec4(cell, z, freq);
    xv1 = vec4(s, c, pass_params.w * (1.0 - 0.55 * fi), h);
#ifdef XEFM_QUAD_POINTS
    vec2 xm_q = vec2(float(xm_along) * 2.0 - 1.0, xm_side);
    return vec4(uvc * 2.0 - 1.0 + xm_q * gl_PointSize / res, 0.0, 1.0);
#else
    return vec4(uvc * 2.0 - 1.0, 0.0, 1.0);
#endif
}
#endif

#ifdef PUIKIT_MESH
// The scene's splat for this dot's cell, at this pixel.
vec4 wv_dot_fs(vec4 pos) {
    vec2 res = pass_target.xy;
    vec2 uv = pos.xy / res;
    float aspect = res.x / res.y;
    float z = xv0.z, freq = xv0.w, s = xv1.x, c = xv1.y, h = xv1.w;
    float wx = (uv.x - 0.5) * aspect * z / FOCAL;
    float py = CAM_H - (uv.y - HORIZON) * z / FOCAL;
    vec2 q = vec2(c * wx - s * z, s * wx + c * z) * freq;
    vec3 rnd = hash33(xv0.xy);
    vec2 center = vec2(0.5) + (rnd.xy - 0.5) * 0.62;
    float d = length(q - xv0.xy - center);
    float lodPix = (z / FOCAL) / res.y;
    float r = max(DOT_FRAC, lodPix * freq);
    float cov = max(0.0, 1.0 - d / r);
    cov = cov * cov * (DOT_FRAC / r);
    float rw = r / freq * THICK;
    float loft = rnd.z * rnd.z * rnd.z;
    float band = max(0.0, 1.0 - abs(py - h - loft * SPRAY) / rw);
    float bright = (0.55 + 0.45 * fract(rnd.z * 13.7)) * (1.0 - 0.7 * loft);
    return vec4(vec3(cov * band * band * bright * xv1.z), cov * band * (0.5 + 0.5 * h / 0.6));
}
#endif

vec4 wv_composite(vec4 pos) {
    vec4 m = texture(puikit_s0_wv, xm_fit(0, pos.xy));
    float density = 1.0 - exp(-m.r * GAIN);
    float crest = m.a * CREST_GAIN;
    vec2 uv = pos.xy / pass_target.xy;
    float t = time;
    vec3 violet = ink.rgb * vec3(1.00, 0.42, 1.30);
    vec3 cyan   = ink.rgb * vec3(0.34, 1.10, 1.18);
    float sweep = 0.5 + 0.5 * sin(uv.x * 3.1 + t * 0.25);
    vec3 tint = mix(violet, cyan, sweep);
    vec3 rgb = mix(tint, vec3(1.0), clamp(crest * 1.9, 0.0, 1.0) * 0.7);
    rgb = mix(backdrop.rgb, rgb, clamp(density, 0.0, 1.0) * opacity);
    return vec4(rgb, 1.0);
}
"""


def wave_mesh(fields: dict, crest_gain: float = 1.3,
              aspect_max: float = WAVE_ASPECT_MAX) -> dict:
    """The wave's fields with its particles as points. ``crest_gain``: the
    scene's crest is the sum of two octaves' coverage at a slab, here the
    largest single dot's, so it is scaled up to match. ``aspect_max``: the
    widest window the dots cover; a wider one loses its sides."""
    z_far, focal, freq = 5.2, 0.85, 24.0
    w_max = 0.5 * aspect_max * z_far / focal
    passes = [Pass("xm_clear", "wv")]
    for o, (f, _rate, _phase, weight) in enumerate(WAVE_OCTAVES):
        cols = int(math.ceil(2.0 * w_max * freq * f)) + 3
        passes.append(Pass("wv_dot_fs", "wv", vertex="wv_dot_vs", vertices=24 * cols * 3,
                           instances=1, primitive="points", blend="add_max",
                           params=(float(o), float(cols), f, weight)))
    passes.append(Pass("wv_composite", None, inputs=("wv",)))
    return {**fields,
            "source_glsl": (_COMMON + f"const float CREST_GAIN = {float(crest_gain)!r};\n"
                            + _body(WAVE_GLSL) + _WAVE),
            "targets": (Target("wv"),),
            "passes": tuple(passes)}


# --- shared ----------------------------------------------------------------------------

#: x cut to 11 significant bits - exactly a half, so a half-float target stores
#: it unrounded and x - xm_hi(x) carries the rest (see EARTH_BODY's camera).
_XM_HI = """
float xm_hi(float x) {
    float m = abs(x);
    if (m < 6.2e-5) return 0.0;
    float sc = exp2(10.0 - floor(log2(m)));
    return sign(x) * floor(m * sc) / sc;
}
"""


# --- crystal ---------------------------------------------------------------------------

#: Crystal's rock is static and seen from above, so its exact normal - four
#: evaluations of the full-detail noise per pixel, half the frame - and its
#: occlusion are baked once into a normal + AO map: the rock's surface seen
#: from the middle of the floor, in a frame scaled to the rock's shape, the
#: upper hemisphere laid onto a square by stereographic projection (the
#: steep sides near the floor get twice the texels of the top). A rock point
#: well clear of the crystals reads it; the crystals and their roots keep the
#: exact normal.
ROCK_MAP = 1536

_CRYSTAL_ROCK = r"""
uniform sampler2D puikit_s%(slot)d_xmrock;
const vec3 XM_RS = vec3(0.9, 0.56, 0.7);
vec2 xm_ruv(vec3 p) {
    vec3 q = normalize(p / XM_RS);
    return (q.xz / (1.0 + max(q.y, 0.0))) * 0.5 + 0.5;
}
vec4 xm_rock_bake(vec4 pos) {
    vec2 d = (pos.xy / pass_target.xy) * 2.0 - 1.0;
    float r2 = dot(d, d);
    vec3 q = vec3(2.0 * d.x, 1.0 - r2, 2.0 * d.y) / (1.0 + r2);
    if (q.y < 0.0) return vec4(0.0, 1.0, 0.0, 1.0);
    vec3 w = normalize(q * XM_RS);
    float t = 1.4;
    for (int i = 0; i < 40; i++) {
        float f = rockTex(w * t, VOL_ARGS);
        if (f < 0.003) break;
        t -= f * 0.9;
    }
    for (int i = 0; i < 6; i++) t -= rockBase(w * t, 5) * 0.42 * 0.9;
    vec3 p = w * max(t, 0.0);
    const vec2 e = vec2(1.0, -1.0) * 0.0008;
    vec3 n = normalize(e.xyy * rockBase(p + e.xyy, 5) + e.yyx * rockBase(p + e.yyx, 5)
                     + e.yxy * rockBase(p + e.yxy, 5) + e.xxx * rockBase(p + e.xxx, 5));
    return vec4(n, calcAO(p, n, VOL_ARGS));
}
"""

#: The depth of field gathered at half size: its 40 taps per pixel were a
#: quarter of the frame. The composite keeps the full-size picture where the
#: circle of confusion is under a pixel or two and takes the half-size gather
#: where it is wider - blurred there anyway.
_CRYSTAL_DOF = r"""
uniform sampler2D puikit_s3_xmdof;
vec4 xm_dof(vec4 pos) {
    LensLook L = lens_look();
    vec4 le = L.r[11];
    vec2 uv = pos.xy / pass_target.xy;
    return vec4(lens_depth_of_field(uv, uv * resolution, le.x, le.y), 1.0);
}
vec3 xm_dof_mix(vec2 uv, float dof, float range) {
    float asp = resolution.x / resolution.y;
    float inv = 0.0, wsum = 0.0;
    for (int i = 0; i < 5; i++) {
        float a = float(i) * 1.5708;
        vec2 o = i == 0 ? vec2(0.0) : vec2(cos(a) / asp, sin(a)) * LENS_FOCUS_SPREAD;
        float w = i == 0 ? 2.0 : 1.0;
        inv += w * textureLod(puikit_s0_lens_t0, lens_fit(0, vec2(0.5) + o), 0.0).a;
        wsum += w;
    }
    float focus = wsum / max(inv, 1e-4);
    vec4 c0 = textureLod(puikit_s0_lens_t0, lens_fit(0, uv), 0.0);
    float r0 = clamp(abs(1.0 - focus * c0.a) * range, 0.0, 1.0) * dof * resolution.y;
    vec3 blur = textureLod(puikit_s3_xmdof, lens_fit(3, uv), 0.0).rgb;
    return mix(c0.rgb, blur, smoothstep(1.5, 4.0, r0));
}
"""


def crystal_fast(fields: dict) -> dict:
    """Crystal with the rock's normal and occlusion from a baked map and the
    depth of field gathered at half size."""
    from dataclasses import replace

    glsl = fields["source_glsl"]
    passes = list(fields["passes"])
    at = next(i for i, p in enumerate(passes) if p.entry == "puikit_bg_fragment")
    slot = len(passes[at].inputs)
    entry = "vec4 puikit_bg_fragment("
    glsl = glsl.replace(entry, _CRYSTAL_ROCK % dict(slot=slot) + "\n" + entry, 1)
    subs = (
        ("    int kind = 0;", "    int kind = 0;\n    bool xm_rm = false; vec4 xm_m = vec4(0.0);"),
        ("        N = calcNormal(P, VOL_ARGS);",
         "        xm_rm = cryField(P, 5, VOL_ARGS) > 0.06;\n"
         f"        if (xm_rm) {{ xm_m = texture(puikit_s{slot}_xmrock, xm_ruv(P)); N = normalize(xm_m.xyz); }}\n"
         "        else N = calcNormal(P, VOL_ARGS);"),
        ("if (kind == 1 || length(P.xz) < 1.8) ao = calcAO(P, N, VOL_ARGS);",
         "if (kind == 1 && xm_rm) ao = xm_m.w;\n"
         "        else if (kind == 1 || length(P.xz) < 1.8) ao = calcAO(P, N, VOL_ARGS);"),
    )
    for old, new in subs:
        assert old in glsl, old[:40]
        glsl = glsl.replace(old, new, 1)
    comp = "vec4 lens_composite("
    dof_call = "col = lens_depth_of_field(uvG, pos.xy, le.x, le.y) * lens_in_frame(uvG);"
    assert comp in glsl and dof_call in glsl
    glsl = glsl.replace(comp, _CRYSTAL_DOF + "\n" + comp, 1)
    glsl = glsl.replace(dof_call, "col = xm_dof_mix(uvG, le.x, le.y) * lens_in_frame(uvG);", 1)
    head = passes[at].inputs
    passes[at] = replace(passes[at], inputs=(*head, "xmrock"))
    last_once = max(i for i, p in enumerate(passes) if p.once)
    passes.insert(last_once + 1, Pass("xm_rock_bake", "xmrock", inputs=head, once=True))
    ci = next(i for i, p in enumerate(passes) if p.entry == "lens_composite")
    comp_in = passes[ci].inputs
    assert len(comp_in) == 3
    passes[ci] = replace(passes[ci], inputs=(*comp_in, "xmdof"))
    passes.insert(ci, Pass("xm_dof", "xmdof", inputs=(comp_in[0],)))
    return {**fields, "source_glsl": glsl,
            "targets": (*fields["targets"], Target("xmrock", size=(ROCK_MAP, ROCK_MAP)),
                        Target("xmdof", scale=0.5)),
            "passes": tuple(passes)}


#: The rock's grit (three octaves of value noise, five times per pixel for its
#: gradient - 15 noise evaluations) from a 3D noise tile: the lattice values
#: baked once into a 65^3 target whose last layer repeats the first, read with
#: the smoothstep folded into the coordinate, so one trilinear fetch is the
#: same smooth value noise. The same statistics as the scene's hash noise, not
#: the same pattern - so only the grit reads it; the rock's shape keeps its own.
NOISE3_PERIOD = 64

_CRYSTAL_GRIT = r"""
uniform sampler3D puikit_s%(slot)d_xmn3;
vec4 xm_noise3_bake(vec4 pos) {
    vec3 i = vec3(floor(pos.xy), pass_target.w);
    return vec4(hash13(mod(i, %(p)d.0)), 0.0, 0.0, 1.0);
}
float xm_vnoise(vec3 p) {
    vec3 i = floor(p), f = fract(p);
    vec3 x = mod(i, %(p)d.0) + f * f * (3.0 - 2.0 * f);
    return textureLod(puikit_s%(slot)d_xmn3, (x + 0.5) / %(n)d.0, 0.0).r;
}
"""


def crystal_faster(fields: dict) -> dict:
    """:func:`crystal_fast` with the grit from a baked 3D noise tile."""
    from dataclasses import replace
    out = crystal_fast(fields)
    glsl = out["source_glsl"]
    passes = list(out["passes"])
    at = next(i for i, p in enumerate(passes) if p.entry == "puikit_bg_fragment")
    slot = len(passes[at].inputs)
    grit = "float grit(vec3 q, float f1, float f2) {"
    assert grit in glsl
    glsl = glsl.replace(grit, _CRYSTAL_GRIT % dict(slot=slot, p=NOISE3_PERIOD, n=NOISE3_PERIOD + 1)
                        + "\n" + grit, 1)
    i = glsl.index(grit)
    j = glsl.index("}", i)
    glsl = glsl[:i] + glsl[i:j].replace("vnoise(", "xm_vnoise(") + glsl[j:]
    passes[at] = replace(passes[at], inputs=(*passes[at].inputs, "xmn3"))
    passes.insert(0, Pass("xm_noise3_bake", "xmn3", once=True))
    n = NOISE3_PERIOD + 1
    return {**out, "source_glsl": glsl,
            "targets": (*out["targets"], Target("xmn3", size=(n, n, n))),
            "passes": tuple(passes)}


#: Crystal as geometry: the primary ray's 240-step march replaced by
#: rasterization into a G-buffer (the hit distance, high/low halves) with a
#: depth buffer (PuiKit's Target.depth / Pass.depth, @preview):
#: - the rock: a 256 x 256 grid over the stereographic square, each vertex
#:   placed on the surface the scene's march finds (the baked volume's),
#:   from a 257^2 radius map baked once;
#: - each crystal: a box round its bounding sphere, whose fragments sphere-
#:   trace that crystal's own exact distance from where the ray enters and
#:   write their depth (gl_FragDepth), so the rock and the crystals occlude
#:   each other.
#: The scene pass reads the distance and settles onto the blended surface as
#: before; the shading, the glass and the reflections are the scene's own.
ROCK_GRID = 256

_CRYSTAL_MESH = r"""
uniform sampler2D puikit_s%(sr)d_xmrrad;
uniform sampler2D puikit_s%(sg)d_xmgb;
#ifdef PUIKIT_VERTEX_STAGE
out vec4 cv0;
#elif defined(PUIKIT_MESH)
in vec4 cv0;
#endif
const float XM_ZN = 0.01, XM_ZF = 20.0, XM_FOCAL = 2.2;
void xm_ccam(out vec3 ro, out vec3 ww, out vec3 uu, out vec3 vv) {
    float s = time + START;
    float th = 0.9 + s * 0.045, R = 1.0 + 0.12 * sin(s * 0.07);
    ro = vec3(R * cos(th), 0.55 + 0.16 * sin(s * 0.043), R * 0.8 * sin(th));
    float pt = th + 0.45 * sin(s * 0.05), f = 0.38 + 0.2 * sin(s * 0.041);
    vec3 tgt = vec3(0.9 * f * cos(pt), 0.2 + 0.36 * sqrt(1.0 - f * f) + 0.05, 0.7 * f * sin(pt));
    ww = normalize(tgt - ro); uu = normalize(cross(ww, vec3(0.0, 1.0, 0.0))); vv = cross(uu, ww);
}
float xm_cdepth(float z) {
    return 0.5 * ((XM_ZF + XM_ZN) - 2.0 * XM_ZF * XM_ZN / max(z, XM_ZN)) / (XM_ZF - XM_ZN) + 0.5;
}
vec4 xm_rrad_bake(vec4 pos) {
    vec2 d = floor(pos.xy) / (pass_target.xy - 1.0) * 2.0 - 1.0;
    float r2 = dot(d, d);
    if (r2 > 1.0) d /= sqrt(r2);
    r2 = min(r2, 1.0);
    vec3 q = vec3(2.0 * d.x, 1.0 - r2, 2.0 * d.y) / (1.0 + r2);
    vec3 w = normalize(q * XM_RS);
    float t = 1.4;
    for (int i = 0; i < 64; i++) {
        float f = rockTex(w * t, VOL_ARGS);
        if (abs(f) < 0.0003) break;
        t -= f * 0.9;
    }
#ifdef XM_RRAD_DETAIL
    // Onto the full-detail surface: the volume's texels are coarser than a
    // fine grid, which then shows the rock's crests and blocks.
    for (int i = 0; i < 10; i++) t -= rockBase(w * t, 5) * 0.8;
#endif
    return vec4(max(t, 0.0), 0.0, 0.0, 1.0);
}
#ifdef PUIKIT_VERTEX_STAGE
vec4 xm_cclip(vec3 P) {
    vec3 ro, ww, uu, vv;
    xm_ccam(ro, ww, uu, vv);
    vec3 d = P - ro;
    float z = dot(d, ww);
    vec2 res = pass_target.xy;
    return vec4(2.0 * XM_FOCAL * dot(d, uu) * res.y / res.x, -2.0 * XM_FOCAL * dot(d, vv),
                ((XM_ZF + XM_ZN) * z - 2.0 * XM_ZF * XM_ZN) / (XM_ZF - XM_ZN), z);
}
void xm_qcorner(int vid, out int quad, out int a, out int b) {
    quad = vid / 6;
    int c = vid - quad * 6;
    a = (c == 1 || c == 4 || c == 5) ? 1 : 0;
    b = (c == 2 || c == 3 || c == 5) ? 1 : 0;
}
vec4 xm_rock_vs(int vid, int iid) {
    int quad, a, b;
    xm_qcorner(vid, quad, a, b);
    int G = %(grid)d;
    int qy = quad / G, qx = quad - qy * G;
    vec2 k = vec2(float(qx + a), float(qy + b));
    float t = texelFetch(puikit_s%(sr)d_xmrrad, ivec2(k), 0).r;
    vec2 d = k / float(G) * 2.0 - 1.0;
    float r2 = dot(d, d);
    if (r2 > 1.0) d /= sqrt(r2);
    r2 = min(r2, 1.0);
    vec3 q = vec3(2.0 * d.x, 1.0 - r2, 2.0 * d.y) / (1.0 + r2);
    vec3 P = normalize(q * XM_RS) * t;
    cv0 = vec4(P, 0.0);
    return xm_cclip(P);
}
vec4 xm_cry_vs(int vid, int iid) {
    vec4 b = CRY_POS[iid];
    float h = b.w + 0.05;
    int face = vid / 6, c = vid - face * 6;
    float u = (c == 1 || c == 4 || c == 5) ? 1.0 : -1.0;
    float v = (c == 2 || c == 3 || c == 5) ? 1.0 : -1.0;
    float sg = (face - (face / 2) * 2) == 0 ? -1.0 : 1.0;
    int ax = face / 2;
    vec3 l = ax == 0 ? vec3(sg, u, v) : (ax == 1 ? vec3(u, sg, v) : vec3(u, v, sg));
    cv0 = vec4(float(iid), 0.0, 0.0, 0.0);
    return xm_cclip(b.xyz + l * h);
}
#endif
#ifdef PUIKIT_MESH
vec3 xm_cray(vec2 pos, vec3 ro, vec3 ww, vec3 uu, vec3 vv) {
    vec2 res = pass_target.xy;
    vec2 uv = vec2(pos.x - 0.5 * res.x, 0.5 * res.y - pos.y) / res.y;
    return normalize(uv.x * uu + uv.y * vv + XM_FOCAL * ww);
}
vec4 xm_put(float t) { return vec4(xm_hi(t), t - xm_hi(t), 1.0, 1.0); }
vec4 xm_rock_fs(vec4 pos) {
    vec3 ro, ww, uu, vv;
    xm_ccam(ro, ww, uu, vv);
    // The depth written here, not the vertex stage's: on the Fire tablet's Mali
    // the clip z of this (very large) program came out wrong and the far
    // side of the rock won the depth test; the cube-and-torus test's small
    // program was right with the same formula.
    gl_FragDepth = xm_cdepth(dot(cv0.xyz - ro, ww));
    return xm_put(length(cv0.xyz - ro));
}
vec4 xm_cry_fs(vec4 pos) {
    vec3 ro, ww, uu, vv;
    xm_ccam(ro, ww, uu, vv);
    vec3 rd = xm_cray(pos.xy, ro, ww, uu, vv);
    int i = int(cv0.x + 0.5);
    vec4 b = CRY_POS[i];
    vec3 rel = ro - b.xyz;
    float bb = dot(rel, rd), cc = dot(rel, rel) - (b.w + 0.05) * (b.w + 0.05), hh = bb * bb - cc;
    if (hh < 0.0) discard;
    hh = sqrt(hh);
    float t = max(-bb - hh, 0.0), tmax = -bb + hh;
    vec3 lro = vec3(dot(CRY_R0[i], rel), dot(CRY_R1[i], rel), dot(CRY_R2[i], rel));
    vec3 lrd = vec3(dot(CRY_R0[i], rd), dot(CRY_R1[i], rd), dot(CRY_R2[i], rd));
    bool hit = false;
    for (int k = 0; k < 48; k++) {
        float d = sdCrystal(lro + lrd * t, CRY_SIZE[i]);
        if (d < 0.0002) { hit = true; break; }
        t += d;
        if (t > tmax) break;
    }
    if (!hit) discard;
    gl_FragDepth = xm_cdepth(t * dot(rd, ww));
    return xm_put(t);
}
#endif
float xm_gb(vec2 pos) {
    vec4 q = texelFetch(puikit_s%(sg)d_xmgb, ivec2(pos), 0);
    return q.z > 0.5 ? q.x + q.y : -1.0;
}
"""

_CRY_MARCH = "float hit = march(ro, rd, MARCH_STEPS, 5, VOL_ARGS);"


def crystal_mesh(fields: dict, grid: int = ROCK_GRID) -> dict:
    """:func:`crystal_faster` with the primary ray rasterized (see above)."""
    from dataclasses import replace
    out = crystal_faster(fields)
    glsl = out["source_glsl"]
    passes = list(out["passes"])
    at = next(i for i, p in enumerate(passes) if p.entry == "puikit_bg_fragment")
    sr = len(passes[at].inputs)
    sg = sr + 1
    entry = "vec4 puikit_bg_fragment("
    assert _CRY_MARCH in glsl and "float xm_hi(" in glsl or True
    hi = "" if "float xm_hi(" in glsl else _XM_HI
    glsl = glsl.replace(entry, hi + _CRYSTAL_MESH % dict(sr=sr, sg=sg, grid=grid)
                        + "\n" + entry, 1)
    assert _CRY_MARCH in glsl
    glsl = glsl.replace(_CRY_MARCH, "float hit = xm_gb(pos.xy);", 1)
    head = passes[at].inputs
    vol = head[0]
    passes[at] = replace(passes[at], inputs=(*head, "xmrrad", "xmgb"))
    gin = tuple(head) + ("xmrrad",)
    geo = [Pass("xm_rock_fs", "xmgb", inputs=gin, vertex="xm_rock_vs",
                vertices=grid * grid * 6, depth=True, clear=True),
           Pass("xm_cry_fs", "xmgb", inputs=gin, vertex="xm_cry_vs", vertices=36,
                instances=12, depth=True)]
    passes = passes[:at] + geo + passes[at:]
    last_once = max(i for i, p in enumerate(passes) if p.once)
    passes.insert(last_once + 1, Pass("xm_rrad_bake", "xmrrad", inputs=(vol,), once=True))
    n = grid + 1
    return {**out, "source_glsl": glsl,
            "targets": (*out["targets"], Target("xmrrad", size=(n, n)),
                        Target("xmgb", depth=True)),
            "passes": tuple(passes)}


# --- a test of the geometry pipeline ------------------------------------------------

#: A cube and a torus drawn as meshes into a G-buffer (distance, high/low, with
#: a depth buffer), then traced analytically per pixel and compared: grey
#: where they agree, red where the distances differ by more than 2 mm, green
#: where only the mesh is hit, blue where only the trace is. For checking the
#: geometry passes on a GPU (projection, depth test, G-buffer encoding and
#: fetch) apart from any scene.
_GEOTEST = r"""
#define XEFM_RP (pixel_scale * 0.5)
uniform sampler2D puikit_s0_tgb;
#ifdef PUIKIT_VERTEX_STAGE
out vec4 tv0;
#elif defined(PUIKIT_MESH)
in vec4 tv0;
#endif
const float TF = 1.8, TN = 0.01, TFAR = 20.0;
const vec3 CUBE_C = vec3(-0.8, 0.0, 0.0);
const float CUBE_H = 0.5;
const vec3 TOR_C = vec3(0.9, 0.0, 0.0);
const float TOR_R = 0.6, TOR_r = 0.25;
const int TU = 96, TV = 32;
void tcam(out vec3 ro, out vec3 ww, out vec3 uu, out vec3 vv) {
    float a = time * 0.3;
    ro = vec3(3.0 * cos(a), 0.6 + 0.9 * sin(time * 0.17), 3.0 * sin(a));
    ww = normalize(-ro); uu = normalize(cross(ww, vec3(0.0, 1.0, 0.0))); vv = cross(uu, ww);
}
float thi(float x) {
    float m = abs(x);
    if (m < 6.2e-5) return 0.0;
    float sc = exp2(10.0 - floor(log2(m)));
    return sign(x) * floor(m * sc) / sc;
}
#ifdef PUIKIT_VERTEX_STAGE
vec4 tclip(vec3 P) {
    vec3 ro, ww, uu, vv; tcam(ro, ww, uu, vv);
    vec3 d = P - ro; float z = dot(d, ww); vec2 res = pass_target.xy;
    return vec4(2.0 * TF * dot(d, uu) * res.y / res.x, -2.0 * TF * dot(d, vv),
                ((TFAR + TN) * z - 2.0 * TFAR * TN) / (TFAR - TN), z);
}
void tcorner(int vid, out int quad, out int a, out int b) {
    quad = vid / 6; int c = vid - quad * 6;
    a = (c == 1 || c == 4 || c == 5) ? 1 : 0;
    b = (c == 2 || c == 3 || c == 5) ? 1 : 0;
}
vec4 tcube_vs(int vid, int iid) {
    int quad, a, b; tcorner(vid, quad, a, b);
    int ax = quad / 2; float sg = (quad - ax * 2) == 0 ? -1.0 : 1.0;
    float u = a == 1 ? 1.0 : -1.0, v = b == 1 ? 1.0 : -1.0;
    vec3 l = ax == 0 ? vec3(sg, u, v) : (ax == 1 ? vec3(u, sg, v) : vec3(u, v, sg));
    vec3 P = CUBE_C + l * CUBE_H;
    tv0 = vec4(P, 1.0);
    return tclip(P);
}
vec4 ttorus_vs(int vid, int iid) {
    int quad, a, b; tcorner(vid, quad, a, b);
    int qv = quad / TU, qu = quad - qv * TU;
    float th = 6.2831853 * float(qu + a) / float(TU), ph = 6.2831853 * float(qv + b) / float(TV);
    vec3 P = TOR_C + vec3((TOR_R + TOR_r * cos(ph)) * cos(th), TOR_r * sin(ph), (TOR_R + TOR_r * cos(ph)) * sin(th));
    tv0 = vec4(P, 2.0);
    return tclip(P);
}
#endif
#ifdef PUIKIT_MESH
vec4 tgb_fs(vec4 pos) {
    vec3 ro, ww, uu, vv; tcam(ro, ww, uu, vv);
    float t = length(tv0.xyz - ro);
    return vec4(thi(t), t - thi(t), tv0.w, 1.0);
}
#endif
float tsd_torus(vec3 p) { p -= TOR_C; vec2 q = vec2(length(p.xz) - TOR_R, p.y); return length(q) - TOR_r; }
vec2 tbox(vec3 ro, vec3 rd) {
    vec3 m = 1.0 / rd, n = m * (ro - CUBE_C), k = abs(m) * CUBE_H;
    vec3 t1 = -n - k, t2 = -n + k;
    float tn = max(max(t1.x, t1.y), t1.z), tf = min(min(t2.x, t2.y), t2.z);
    return (tn > tf || tf < 0.0) ? vec2(-1.0) : vec2(tn, tf);
}
vec4 tcomp(vec4 pos) {
    vec3 ro, ww, uu, vv; tcam(ro, ww, uu, vv);
    vec2 res = pass_target.xy;
    vec2 uv = vec2(pos.x - 0.5 * res.x, 0.5 * res.y - pos.y) / res.y;
    vec3 rd = normalize(uv.x * uu + uv.y * vv + TF * ww);
    float tref = 1e9; float idr = 0.0;
    vec2 bx = tbox(ro, rd);
    if (bx.x > 0.0) { tref = bx.x; idr = 1.0; }
    float t = 0.5;
    for (int i = 0; i < 128; i++) {
        float d = tsd_torus(ro + rd * t);
        if (d < 1e-5) { if (t < tref) { tref = t; idr = 2.0; } break; }
        t += d; if (t > 10.0) break;
    }
    vec4 g = texelFetch(puikit_s0_tgb, ivec2(pos.xy), 0);
    bool gh = g.z > 0.5, rh = idr > 0.0;
    if (gh && rh) {
        float tg = g.x + g.y;
        if (abs(tg - tref) > 0.002) return vec4(1.0, 0.0, 0.0, 1.0);
        vec3 P = ro + rd * tref;
        vec3 n;
        if (idr < 1.5) { vec3 q = (P - CUBE_C) / CUBE_H; vec3 aq = abs(q);
            n = aq.x > aq.y && aq.x > aq.z ? vec3(sign(q.x), 0, 0) : (aq.y > aq.z ? vec3(0, sign(q.y), 0) : vec3(0, 0, sign(q.z))); }
        else { vec2 e = vec2(1e-4, 0.0); n = normalize(vec3(tsd_torus(P + e.xyy) - tsd_torus(P - e.xyy),
               tsd_torus(P + e.yxy) - tsd_torus(P - e.yxy), tsd_torus(P + e.yyx) - tsd_torus(P - e.yyx))); }
        float l = 0.25 + 0.7 * max(dot(n, normalize(vec3(0.5, 0.8, 0.3))), 0.0);
        return vec4(vec3(l), 1.0);
    }
    if (gh) return vec4(0.0, 1.0, 0.0, 1.0);
    if (rh) return vec4(0.0, 0.0, 1.0, 1.0);
    return vec4(0.05, 0.05, 0.07, 1.0);
}
"""


def geotest(fields: dict) -> dict:
    """Replace a scene with the geometry pipeline test (see above)."""
    return {**fields, "source_glsl": _GEOTEST,
            "targets": (Target("tgb", depth=True),),
            "passes": (Pass("tgb_fs", "tgb", vertex="tcube_vs", vertices=36, depth=True, clear=True),
                       Pass("tgb_fs", "tgb", vertex="ttorus_vs", vertices=96 * 32 * 6, depth=True),
                       Pass("tcomp", None, inputs=("tgb",))),
            "adaptive_scale": False}


#: Crystal's shadows from maps. The shadow toward the key light (the scene's
#: lightTransmit: a 40-step soft shadow through rock and crystals, the
#: crystals' tinted) depends on the surface point and the light alone, not on
#: the camera: it is computed per texel of the rock's surface map (the
#: stereographic square of the normal map, each texel's surface point baked
#: once) and of a map of the floor round the rock, every frame, with the
#: scene's own function; the scene reads them for the rock clear of the
#: crystals and for the floor, and keeps the per-pixel shadow for the
#: crystals themselves.
SHADOW_MAP = 512
FLOOR_SHADOW_MAP = 256
FLOOR_HALF = 1.8

_CRYSTAL_SHADOW = r"""
uniform sampler2D puikit_s3_xmsrad;
uniform sampler2D puikit_s3_xmsh;
uniform sampler2D puikit_s4_xmshf;
const float XM_FH = %(fh)r;
vec3 xm_rdir2(vec2 uv) {
    vec2 d = uv * 2.0 - 1.0;
    float r2 = dot(d, d);
    if (r2 > 1.0) { d /= sqrt(r2); r2 = 1.0; }
    vec3 q = vec3(2.0 * d.x, 1.0 - r2, 2.0 * d.y) / (1.0 + r2);
    return normalize(q * XM_RS);
}
// Each texel's surface point (its distance from the floor's centre), once.
vec4 xm_srad_bake(vec4 pos) {
    vec3 w = xm_rdir2(pos.xy / pass_target.xy);
    float t = 1.4;
    for (int i = 0; i < 40; i++) {
        float f = rockTex(w * t, VOL_ARGS);
        if (f < 0.003) break;
        t -= f * 0.9;
    }
    for (int i = 0; i < 6; i++) t -= rockBase(w * t, 5) * 0.42 * 0.9;
    return vec4(max(t, 0.0), 0.0, 0.0, 1.0);
}
Look xm_look(vec2 frag) {
    float s = time + START;
    float A = 2.25 + 0.55 * sin(s * 0.1);
    vec3 tint = ink.rgb;
    Look L;
    L.key = normalize(vec3(cos(A) * 0.85, 0.85, sin(A) * 0.85));
    L.rim = tint * 1.5;
    L.absorb = -log(max(tint, vec3(0.02))) * ABSORB_K;
    L.scatter = tint * SCATTER_K;
    L.shadow = min(tint * SHADOW_K, vec3(1.0));
    L.milk = tint * MILK_K;
    L.cam = vec3(0.0);
    L.px = 1.0 / (2.2 * resolution.y);
    L.time = s;
    L.frag = frag;
    return L;
}
vec4 xm_shadow_rock(vec4 pos) {
    vec2 uv = pos.xy / pass_target.xy;
    vec3 P = xm_rdir2(uv) * texture(puikit_s3_xmsrad, uv).r;
    vec3 N = normalize(texture(puikit_s1_xmrock, uv).xyz);
    Look L = xm_look(pos.xy);
    return vec4(lightTransmit(P + N * 0.02, L.key, L, VOL_ARGS), 1.0);
}
vec4 xm_shadow_floor(vec4 pos) {
    vec2 xz = (pos.xy / pass_target.xy * 2.0 - 1.0) * XM_FH;
    Look L = xm_look(pos.xy);
    return vec4(lightTransmit(vec3(xz.x, 0.002, xz.y), L.key, L, VOL_ARGS),
                length(xz) < 1.8 ? calcAO(vec3(xz.x, 0.0, xz.y), vec3(0.0, 1.0, 0.0), VOL_ARGS) : 1.0);
}
"""

_CRY_SHADOW_CALL = "        tr = lightTransmit(P + N * (kind == 1 ? 0.02 : 0.002), L.key, L, VOL_ARGS);"


def crystal_shadow(fields: dict) -> dict:
    """:func:`crystal_faster` with the rock's and the floor's shadows from
    per-frame maps (see above)."""
    from dataclasses import replace
    out = crystal_faster(fields)
    glsl = out["source_glsl"]
    passes = list(out["passes"])
    at = next(i for i, p in enumerate(passes) if p.entry == "puikit_bg_fragment")
    head = passes[at].inputs
    assert len(head) == 3            # rock, xmrock, xmn3
    entry = "vec4 puikit_bg_fragment("
    glsl = glsl.replace(entry, _CRYSTAL_SHADOW % dict(fh=FLOOR_HALF) + "\n" + entry, 1)
    assert _CRY_SHADOW_CALL in glsl
    glsl = glsl.replace(_CRY_SHADOW_CALL,
        "        if (kind == 1 && xm_rm) tr = texture(puikit_s3_xmsh, xm_ruv(P)).rgb;\n"
        "        else if (kind == 2 && max(abs(P.x), abs(P.z)) < XM_FH)\n"
        "            tr = texture(puikit_s4_xmshf, P.xz / (2.0 * XM_FH) + 0.5).rgb;\n"
        "        else tr = lightTransmit(P + N * (kind == 1 ? 0.02 : 0.002), L.key, L, VOL_ARGS);", 1)
    passes[at] = replace(passes[at], inputs=(*head, "xmsh", "xmshf"))
    maps = [Pass("xm_shadow_rock", "xmsh", inputs=(*head, "xmsrad")),
            Pass("xm_shadow_floor", "xmshf", inputs=head)]
    passes = passes[:at] + maps + passes[at:]
    last_once = max(i for i, p in enumerate(passes) if p.once)
    passes.insert(last_once + 1, Pass("xm_srad_bake", "xmsrad", inputs=(head[0],), once=True))
    return {**out, "source_glsl": glsl,
            "targets": (*out["targets"], Target("xmsrad", size=(SHADOW_MAP, SHADOW_MAP)),
                        Target("xmsh", size=(SHADOW_MAP, SHADOW_MAP)),
                        Target("xmshf", size=(FLOOR_SHADOW_MAP, FLOOR_SHADOW_MAP))),
            "passes": tuple(passes)}


#: Near the crystals, too. crystal_fast keeps the exact normal (the rock's
#: full noise and every crystal, four times) for any point within 6 cm of a
#: crystal, and the per-pixel occlusion and shadow with it - most of the
#: frame when the crystals fill it. Here a point takes the smooth union's
#: weight h between rock and crystal (the scene's smin, k = 0.03): its normal
#: is h * the rock's (from the map) + (1 - h) * the crystal's (the crystals'
#: own exact distance, no noise) - the union's gradient - and where the rock
#: dominates (h > 0.5) it reads the occlusion and shadow maps as well.
_NEAR_OLD = ("        xm_rm = cryField(P, 5, VOL_ARGS) > 0.06;\n"
             "        if (xm_rm) {{ xm_m = texture(puikit_s{slot}_xmrock, xm_ruv(P)); N = normalize(xm_m.xyz); }}\n"
             "        else N = calcNormal(P, VOL_ARGS);")
_NEAR_NEW = ("        float xa = rockTex(P, VOL_ARGS), xb = crystals(P);\n"
             "        float xh = clamp(0.5 + 0.5 * (xb - xa) / 0.03, 0.0, 1.0);\n"
             "        xm_m = texture(puikit_s{slot}_xmrock, xm_ruv(P));\n"
             "        xm_rm = xh > 0.5;\n"
             "        N = xh >= 1.0 ? normalize(xm_m.xyz)\n"
             "            : normalize(xh * normalize(xm_m.xyz) + (1.0 - xh) * cryNormal(P));")


def crystal_shadow2(fields: dict) -> dict:
    """:func:`crystal_shadow` with the maps used near the crystals as well."""
    out = crystal_shadow(fields)
    old, new = _NEAR_OLD.format(slot=1), _NEAR_NEW.format(slot=1)
    assert old in out["source_glsl"]
    return {**out, "source_glsl": out["source_glsl"].replace(old, new, 1)}


#: An experiment: Crystal as nothing but coarse geometry - the rock mesh (from
#: the baked radius map) lit with the baked normal and occlusion maps, the
#: crystals as plain hexagonal prisms with pointed tops, flat-shaded; no
#: march, no shadow, no glass, no grit, no lens. Not the scene's look: the
#: ceiling of what drawing precomputed meshes costs on a handheld GPU.
_MESHONLY = r"""
#ifdef PUIKIT_VERTEX_STAGE
out vec4 mv0; out vec4 mv1;
#elif defined(PUIKIT_MESH)
in vec4 mv0; in vec4 mv1;
#endif
uniform sampler2D puikit_s0_mo;
vec3 mo_key() {
    float s = time + START;
    float A = 2.25 + 0.55 * sin(s * 0.1);
    return normalize(vec3(cos(A) * 0.85, 0.85, sin(A) * 0.85));
}
#ifdef PUIKIT_VERTEX_STAGE
vec4 mo_rock_vs(int vid, int iid) {
    vec4 c = xm_rock_vs(vid, iid);
    mv0 = cv0;
    return c;
}
// A crystal: six side quads of the prism (36) and the six faces of its point (18).
vec4 mo_cry_vs(int vid, int iid) {
    vec3 sz = CRY_SIZE[iid];
    float R = sz.x / 0.8660254;
    vec3 lp;
    if (vid < 36) {
        int f = vid / 6, c = vid - f * 6;
        int k = f + ((c == 1 || c == 4 || c == 5) ? 1 : 0);
        float up = (c == 2 || c == 3 || c == 5) ? 1.0 : 0.0;
        float a = 0.5235988 + 1.0471976 * float(k);
        lp = vec3(R * cos(a), mix(-0.35, sz.y, up), R * sin(a));
    } else {
        int v = vid - 36, f = v / 3, c = v - f * 3;
        if (c == 2) lp = vec3(0.0, sz.y + sz.z, 0.0);
        else { float a = 0.5235988 + 1.0471976 * float(f + c); lp = vec3(R * cos(a), sz.y, R * sin(a)); }
    }
    vec3 P = CRY_POS[iid].xyz + lp.x * CRY_R0[iid] + lp.y * CRY_R1[iid] + lp.z * CRY_R2[iid];
    mv0 = vec4(P, 0.0);
    return xm_cclip(P);
}
#endif
#ifdef PUIKIT_MESH
vec4 mo_rock_fs(vec4 pos) {
    { vec3 r0, w0, u0, v0; xm_ccam(r0, w0, u0, v0); gl_FragDepth = xm_cdepth(dot(mv0.xyz - r0, w0)); }
    vec4 m = texture(puikit_s1_xmrock, xm_ruv(mv0.xyz));
    vec3 N = normalize(m.xyz);
    vec3 alb = vec3(0.10, 0.10, 0.095);
    vec3 c = alb * (0.25 + 2.2 * max(dot(N, mo_key()), 0.0)) * m.w;
    return vec4(c, 1.0);
}
vec4 mo_cry_fs(vec4 pos) {
    vec3 N = normalize(cross(dFdx(mv0.xyz), dFdy(mv0.xyz)));
    vec3 ro, ww, uu, vv;
    xm_ccam(ro, ww, uu, vv);
    if (dot(N, mv0.xyz - ro) > 0.0) N = -N;
    gl_FragDepth = xm_cdepth(dot(mv0.xyz - ro, ww));
    vec3 tint = ink.rgb;
    float l = 0.2 + 0.8 * max(dot(N, mo_key()), 0.0);
    return vec4(tint * 0.35 * l + vec3(0.02, 0.025, 0.03), 1.0);
}
#endif
vec4 mo_copy(vec4 pos) {
    vec4 c = texelFetch(puikit_s0_mo, ivec2(pos.xy), 0);
    vec3 bg = vec3(0.006, 0.007, 0.008);
    return vec4(pow(c.a > 0.5 ? c.rgb : bg, vec3(1.0 / 2.2)), 1.0);
}
"""


def crystal_meshonly(fields: dict) -> dict:
    """Crystal reduced to coarse meshes and baked maps (see above)."""
    out = crystal_mesh(fields)
    glsl = out["source_glsl"] + _MESHONLY
    once = [p for p in out["passes"] if p.once]
    keep = {"rock", "xmrock", "xmn3", "xmrrad"}
    targets = tuple(t for t in out["targets"] if t.name in keep) + (Target("mo", depth=True),)
    gin = ("rock", "xmrock", "xmn3", "xmrrad")
    passes = once + [
        Pass("mo_rock_fs", "mo", inputs=gin, vertex="mo_rock_vs",
             vertices=ROCK_GRID * ROCK_GRID * 6, depth=True, clear=True),
        Pass("mo_cry_fs", "mo", inputs=gin, vertex="mo_cry_vs", vertices=54,
             instances=12, depth=True),
        Pass("mo_copy", None, inputs=("mo",)),
    ]
    return {**out, "source_glsl": glsl, "targets": targets, "passes": tuple(passes)}


#: Crystal from meshes and maps, made to look like the scene (variant
#: "meshlook"): the meshes of "meshonly" shaded with the scene's own surface
#: functions and cheap stand-ins for what it marched:
#: - the rock and its chlorite coat with shadeBasalt / shadeSurf at the mesh
#:   point, the normal, occlusion and shadow read from maps; the shadow maps
#:   (rock and floor) refreshed an eighth a frame, in bands, since the key
#:   light swings slowly;
#: - the floor and the studio behind, analytic, with floorBase and its
#:   shadow map;
#: - each crystal as its true faceted solid (hexagonal prism, six-faced point
#:   over the faces), its glass from the exit distance found against its
#:   planes, four inclusion samples on the way, the absorption and milkiness
#:   of the scene, and the rock and floor behind read where the exit point
#:   lands on screen;
#: - the lens in two passes: a quarter-size blur that is both the depth of
#:   field (by the circle of confusion, focus at the middle) and the bloom,
#:   then tone map, vignette, grain and the brightness ceiling.
_MESHLOOK = r"""
uniform sampler2D puikit_s4_mlsh;
uniform sampler2D puikit_s5_mlshf;
uniform sampler2D puikit_s3_mlmo;
uniform sampler2D puikit_s3_mlbg;
uniform sampler2D puikit_s0_mlA;
uniform sampler2D puikit_s1_mlB;
uniform sampler2D puikit_s2_mlQ;
const float ML_LEVEL = %(level)r;
const float ML_DOF = %(dof)r;
#ifdef PUIKIT_VERTEX_STAGE
vec4 ml_rock_vs(int vid, int iid) {
    vec4 c = xm_rock_vs(vid, iid);
    mv0 = cv0;
    return c;
}
// The rock grid as one triangle strip, row by row, joined by two degenerate
// vertices: about a third of the list's vertex work.
vec4 ml_rock_strip_vs(int vid, int iid) {
    int G = %(grid)d;
    int S = 2 * (G + 1) + 2;
    int r = vid / S, i = vid - r * S;
    vec2 k;
    if (i < 2 * (G + 1)) k = vec2(float(i / 2), float(r + (i - (i / 2) * 2)));
    else if (i == 2 * (G + 1)) k = vec2(float(G), float(r + 1));
    else k = vec2(0.0, float(r + 1));
    float t = texelFetch(puikit_s3_xmrrad, ivec2(k), 0).r;
    vec2 d = k / float(G) * 2.0 - 1.0;
    float r2 = dot(d, d);
    if (r2 > 1.0) d /= sqrt(r2);
    r2 = min(r2, 1.0);
    vec3 q = vec3(2.0 * d.x, 1.0 - r2, 2.0 * d.y) / (1.0 + r2);
    vec3 P = normalize(q * XM_RS) * t;
    mv0 = vec4(P, 0.0);
    return xm_cclip(P);
}
// A band of a map, an eighth of it, the band moving on 24 times a second.
vec4 ml_band_vs(int vid, int iid) {
    float k = mod(floor(time * 24.0), 8.0);
    int c = vid - (vid / 6) * 6;
    float x = (c == 1 || c == 4 || c == 5) ? 1.0 : -1.0;
    float y = -1.0 + 0.25 * (k + ((c == 2 || c == 3 || c == 5) ? 1.0 : 0.0));
    return vec4(x, y, 0.5, 1.0);
}
vec4 ml_cry_vs(int vid, int iid) {
    vec3 sz = CRY_SIZE[iid];
    float R = sz.x / 0.8660254;
    float yb = sz.y + sz.z - 1.2722 * sz.x;
    vec3 lp, ln;
    if (vid < 36) {
        int f = vid / 6, c = vid - f * 6;
        int k = f + ((c == 1 || c == 4 || c == 5) ? 1 : 0);
        float up = (c == 2 || c == 3 || c == 5) ? 1.0 : 0.0;
        float a = 0.5235988 + 1.0471976 * float(k);
        lp = vec3(R * cos(a), mix(-0.35, yb, up), R * sin(a));
        float am = 1.0471976 * float(f + 1);
        ln = vec3(cos(am), 0.0, sin(am));
    } else {
        int v = vid - 36, f = v / 3, c = v - f * 3;
        if (c == 2) lp = vec3(0.0, sz.y + sz.z, 0.0);
        else { float a = 0.5235988 + 1.0471976 * float(f + c); lp = vec3(R * cos(a), yb, R * sin(a)); }
        float am = 1.0471976 * float(f + 1);
        ln = normalize(vec3(0.78633 * cos(am), 0.61782, 0.78633 * sin(am)));
    }
    vec3 P = CRY_POS[iid].xyz + lp.x * CRY_R0[iid] + lp.y * CRY_R1[iid] + lp.z * CRY_R2[iid];
    mv1 = vec4(ln.x * CRY_R0[iid] + ln.y * CRY_R1[iid] + ln.z * CRY_R2[iid], 0.0);
    mv0 = vec4(P, float(iid));
    return xm_cclip(P);
}
#endif
Look ml_look(vec2 frag, vec3 ro) {
    Look L = xm_look(frag);
    L.cam = ro;
    L.px = 1.0 / (2.2 * pass_target.y);
    return L;
}
vec2 ml_screen(vec3 P, vec3 ro, vec3 ww, vec3 uu, vec3 vv) {
    vec3 d = P - ro;
    vec2 uv = 2.2 * vec2(dot(d, uu), dot(d, vv)) / max(dot(d, ww), 1e-3);
    vec2 res = pass_target.xy;
    return vec2(uv.x * res.y + 0.5 * res.x, 0.5 * res.y - uv.y * res.y) / res;
}
#ifdef PUIKIT_MESH
// The rock's G-buffer: its distance (high/low halves), w = 0 marking "rock,
// unshaded". The shading runs once a pixel in ml_floor (deferred), since
// the dome's far side overdraws and gl_FragDepth defeats early depth tests.
vec4 ml_rock_gb(vec4 pos) {
    vec3 ro, ww, uu, vv;
    xm_ccam(ro, ww, uu, vv);
    gl_FragDepth = xm_cdepth(dot(mv0.xyz - ro, ww));
    float t = length(mv0.xyz - ro);
    return vec4(xm_hi(t), t - xm_hi(t), 1.0, 0.0);
}
#endif
// The rock's materials, baked once per texel of the surface map (they depend on
// the point alone): basaltRough + glassMix.x, chlorite + glassMix.y.
uniform sampler2D puikit_s6_mlma;
uniform sampler2D puikit_s7_mlmb;
vec3 ml_mat_point(vec2 uv) { return xm_rdir2(uv) * texture(puikit_s3_xmsrad, uv).r; }
vec4 ml_mat_a(vec4 pos) {
    vec3 P = ml_mat_point(pos.xy / pass_target.xy);
    return vec4(basaltRough(P), glassMix(P, VOL_ARGS).x);
}
vec4 ml_mat_b(vec4 pos) {
    vec3 P = ml_mat_point(pos.xy / pass_target.xy);
    return vec4(chlorite(P), glassMix(P, VOL_ARGS).y);
}
// The studio's light for rough surfaces (env at roughness 1.0, 0.58, 0.4),
// an equirectangular LUT per frame (the key light swings): rows of 64.
uniform sampler2D puikit_s0_mlenv;
const float ML_EW = 128.0;
vec4 ml_env_lut(vec4 pos) {
    int row = int(pos.y) / 64;
    float rough = row == 0 ? 1.0 : (row == 1 ? 0.58 : 0.4);
    float phi = floor(pos.x) / ML_EW * 6.2831853 - 3.1415927;
    float th = (pos.y - float(row) * 64.0) / 64.0 * 3.1415927;
    vec3 d = vec3(sin(th) * cos(phi), cos(th), sin(th) * sin(phi));
    return vec4(env(d, rough, xm_look(pos.xy)), 1.0);
}
vec3 ml_env(vec3 d, int row, sampler2D lut) {
    float u = (atan(d.z, d.x) + 3.1415927) / 6.2831853;
    float v = acos(clamp(d.y, -1.0, 1.0)) / 3.1415927;
    vec2 res = vec2(ML_EW + 1.0, 192.0);
    vec2 t = vec2(u * ML_EW + 0.5, float(row) * 64.0 + clamp(v * 64.0, 0.5, 63.5));
    return texture(lut, t / res).rgb;
}
// shadeSurf with the LUT for its two env() calls (``row`` for the roughness).
vec3 ml_shadeSurf(vec3 p, vec3 n, vec3 rd, vec3 alb, float rough, int row, float F0,
                  vec3 tr, float ao, Look L, sampler2D lut) {
    float dif = max(dot(n, L.key), 0.0);
    float rim = max(dot(n, RIM_DIR), 0.0);
    float nv = max(dot(n, -rd), 0.0);
    float fr = F0 + (max(1.0 - rough, F0) - F0) * pow(1.0 - nv, 5.0);
    vec3 col = alb * (KEY_COL * dif * tr + L.rim * rim * 0.45 + ml_env(n, 0, lut) * 0.25 * ao);
    vec3 h = normalize(L.key - rd);
    float nh = max(dot(n, h), 0.0);
    float a = max(rough * rough, 0.002), a2 = a * a;
    float dd = nh * nh * (a2 - 1.0) + 1.0;
    col += KEY_COL * tr * (a2 / (PI * dd * dd)) * fr * dif * 0.25 * smoothstep(0.1, 0.3, rough);
    col += ml_env(reflect(rd, n), row, lut) * fr * ao * mix(vec3(1.0), tr, 0.5) * mix(1.0, 0.2, rough);
    return col;
}
vec3 ml_dpx = vec3(0.0), ml_dpy = vec3(0.0);
// The grit's bump from screen-space derivatives of its height (one height,
// three noise reads) instead of five heights for a gradient (fifteen): the
// surface gradient of h (Mikkelsen's bump mapping without tangents), with
// the scene's own strength.
vec3 ml_grit_normal(vec3 N, vec3 dpx, vec3 dpy, float dhx, float dhy, float f1) {
    if (f1 <= 0.0) return N;
    vec3 r1 = cross(dpy, N), r2 = cross(N, dpx);
    float det = dot(dpx, r1);
    if (abs(det) < 1e-12) return N;
    vec3 grad = (dhx * r1 + dhy * r2) / det;
    grad = grad - N * dot(grad, N);
    float gl = length(grad);
    if (gl > 400.0) grad *= 400.0 / gl;          // a silhouette pixel's step is no slope
    return normalize(N - 0.0036 * grad);
}
vec3 ml_shade_rock(vec3 P, vec3 ro, vec2 frag, vec4 gd) {
    vec3 rd = normalize(P - ro);
    vec2 ru = xm_ruv(P);
    vec4 m = texture(puikit_s1_xmrock, ru);
    vec3 N = normalize(m.xyz);
    float ao = m.w;
    vec3 tr = texture(puikit_s4_mlsh, ru).rgb;
    Look L = ml_look(frag, ro);
    vec4 ma = texture(puikit_s6_mlma, ru), mb = texture(puikit_s7_mlmb, ru);
    vec2 g = vec2(ma.w, mb.w);
    vec3 rockC = vec3(0.0), clearC = vec3(0.0), coatC = vec3(0.0);
    if (g.x < 0.99) {
        vec3 gnn = ml_grit_normal(N, ml_dpx, ml_dpy, gd.y, gd.z, gd.w);
        rockC = ml_shadeSurf(P, gnn, rd, ma.rgb * (0.6 + 0.8 * gd.x), 0.58, 1, 0.04, tr, ao, L, puikit_s0_mlenv);
    }
    if (g.x > 0.01) {
        if (g.y < 0.99) clearC = glassGrain(N, rd, L);
        if (g.y > 0.01) coatC = ml_shadeSurf(P, N, rd, mb.rgb, 0.4, 2, 0.04, tr, ao, L, puikit_s0_mlenv);
    }
    return mix(rockC, mix(clearC, coatC, g.y), g.x);
}
#ifdef PUIKIT_MESH
vec4 ml_cry_fs(vec4 pos) {
    vec3 ro, ww, uu, vv;
    xm_ccam(ro, ww, uu, vv);
    vec3 p = mv0.xyz;
    int i = int(mv0.w + 0.5);
    vec3 rd = normalize(p - ro);
    vec3 n = normalize(mv1.xyz);
    if (dot(n, rd) > 0.0) discard;   // a back face of the convex crystal: always hidden
    gl_FragDepth = xm_cdepth(dot(p - ro, ww));
    Look L = ml_look(pos.xy, ro);
    float nv = max(dot(n, -rd), 0.0);
    float F = 0.05 + 0.95 * pow(1.0 - nv, 5.0);
    vec3 refl = env(reflect(rd, n), 0.015, L);
    vec3 rdi = refract(rd, n, 1.0 / IOR);
    // The exit, against the crystal's own planes (local frame).
    vec3 rel = p - CRY_POS[i].xyz;
    vec3 lp = vec3(dot(CRY_R0[i], rel), dot(CRY_R1[i], rel), dot(CRY_R2[i], rel));
    vec3 ld = vec3(dot(CRY_R0[i], rdi), dot(CRY_R1[i], rdi), dot(CRY_R2[i], rdi));
    vec3 sz = CRY_SIZE[i];
    float t = 2.0;
    vec3 ns[4];
    ns[0] = vec3(1.0, 0.0, 0.0); ns[1] = vec3(0.5, 0.0, 0.8660254); ns[2] = vec3(-0.5, 0.0, 0.8660254); ns[3] = vec3(0.0, -1.0, 0.0);
    for (int k = 0; k < 3; k++) {
        float dn = dot(ns[k], ld), pn = dot(ns[k], lp);
        if (abs(dn) > 1e-5) t = min(t, ((dn > 0.0 ? sz.x : -sz.x) - pn) / dn);
    }
    if (-ld.y > 1e-5) t = min(t, (0.35 + lp.y) / -ld.y);
    vec3 apex = vec3(0.0, sz.y + sz.z, 0.0);
    for (int k = 0; k < 6; k++) {
        float dn = dot(PYR[k], ld);
        if (dn > 1e-5) t = min(t, dot(PYR[k], apex - lp) / dn);
    }
    t = clamp(t, 0.004, 0.6);
    vec3 incCol = vec3(0.0); float incA = 0.0, ys = 0.0;
    float lit0 = 0.35 + 0.65 * max(dot(n, L.key), 0.0);
    for (int k = 0; k < 4; k++) {
        float tk = t * (float(k) + 0.5) / 4.0;
        vec3 q = p + rdi * tk;
        vec2 ci = VOL_SAMPLE(clamp((q - RB_MIN) / RB_SIZE, 0.0, 1.0)).ba;
        ys += ci.y * 0.25;
        float dens = smoothstep(0.6, 0.74, ci.x);
        if (dens > 0.0) {
            vec3 c = mix(vec3(0.05, 0.10, 0.05), vec3(0.12, 0.16, 0.08), ci.y) * KEY_COL * lit0;
            float a = 1.0 - exp(-dens * (t / 4.0) * 80.0);
            incCol += (1.0 - incA) * a * c * exp(-tk * L.absorb);
            incA += (1.0 - incA) * a;
        }
    }
    float milk = t * 4.0 * (0.4 + 0.6 * ys);
    vec3 trans = (1.0 - incA) * exp(-t * L.absorb);
    float lit = 0.25 + 0.75 * max(dot(n, L.key), 0.0);
    vec3 own = incCol + L.scatter * 0.32 * lit * (1.0 - exp(-t * 6.5));
    vec3 milkCol = L.milk * (0.10 + 0.45 * lit);
    float mk = 1.0 - exp(-milk);
    vec3 col = mix(mix(own, milkCol, mk), refl, F);
    // What lies behind, where the exit point lands on screen.
    vec2 buv = ml_screen(p + rdi * t, ro, ww, uu, vv);
#ifdef XEFM_GRAPH
    float bf = 1.0;   // a render graph's targets are in use whole
#else
    float bf = pass_inputs[3].w > 0.0 ? pass_inputs[3].w : 1.0;
#endif
    vec3 behind = texture(puikit_s3_mlbg, clamp(buv, 0.0, 1.0) * bf).rgb / EXPOSURE;
    col += trans * (1.0 - mk) * (1.0 - F) * behind;
    return vec4(max(col * EXPOSURE, 0.0), 1.0 / length(p - ro));
}
#endif
// The floor and the studio where no mesh was drawn; the rock shaded (deferred).
#ifndef PUIKIT_VERTEX_STAGE
vec4 ml_floor(vec4 pos) {
    vec4 m = texelFetch(puikit_s3_mlmo, ivec2(pos.xy), 0);
    vec3 ro, ww, uu, vv;
    xm_ccam(ro, ww, uu, vv);
    vec2 res = pass_target.xy;
    vec2 uv = vec2(pos.x - 0.5 * res.x, 0.5 * res.y - pos.y) / res.y;
    vec3 rd = normalize(uv.x * uu + uv.y * vv + 2.2 * ww);
    // The grit's height and its screen derivatives, taken by every pixel (uniform
    // control flow, as derivatives need) on whatever it sees.
    float tg = m.z > 0.5 ? m.x + m.y : (rd.y < 0.0 ? -ro.y / rd.y : 10.0);
    vec3 Pg = ro + rd * tg;
    float pxw = tg / (2.2 * res.y);
    float f1 = 1.0 - smoothstep(0.25, 0.6, pxw * 160.0);
    float f2 = 1.0 - smoothstep(0.25, 0.6, pxw * 420.0);
    float hg = grit(Pg, f1, f2);
    ml_dpx = dFdx(Pg); ml_dpy = dFdy(Pg);
    vec4 gd = vec4(hg, dFdx(hg), dFdy(hg), f1);
    if (m.z > 0.5) {
        float t = m.x + m.y;
        vec3 col = ml_shade_rock(ro + rd * t, ro, pos.xy, gd);
        return vec4(max(col * EXPOSURE, 0.0), 1.0 / t);
    }
    vec3 bg = vec3(0.006, 0.007, 0.008) + vec3(0.024, 0.029, 0.033) * smoothstep(-0.2, 0.6, rd.y);
    if (rd.y >= 0.0) return vec4(bg * EXPOSURE, 0.0);
    float depth = -ro.y / rd.y;
    vec3 P = ro + rd * depth;
    Look L = ml_look(pos.xy, ro);
    vec4 sf = max(abs(P.x), abs(P.z)) < XM_FH ? texture(puikit_s5_mlshf, P.xz / (2.0 * XM_FH) + 0.5) : vec4(1.0);
    vec3 tr = sf.rgb;
    float ao = sf.a;
    float fade = exp(-dot(P.xz, P.xz) * 0.10);
    vec3 col = mix(bg, floorBase(P, tr, ao, L), fade);
    return vec4(max(col * EXPOSURE, 0.0), 1.0 / depth);
}
#endif
vec4 ml_pick(vec2 uv) {
    // Nearest, not bilinear: the mesh target holds the rock's raw G-buffer
    // beside the crystals' colour, and blending the two at an edge drew a fringe.
    // The part of the targets in use (adaptive scale draws a fraction of them).
#ifdef XEFM_GRAPH
    ivec2 sz = textureSize(puikit_s0_mlA, 0);
#else
    ivec2 sz = ivec2(max(pass_inputs[0].xy, vec2(1.0)));
#endif
    ivec2 k = clamp(ivec2(uv * vec2(sz)), ivec2(0), sz - 1);
    vec4 a = texelFetch(puikit_s0_mlA, k, 0);
    return a.a > 0.0 ? a : texelFetch(puikit_s1_mlB, k, 0);   // a crystal, else the shaded rock / floor
}
// Quarter size: the blur the depth of field and the bloom both read.
vec4 ml_down(vec4 pos) {
    vec2 uv = pos.xy / pass_target.xy;
    vec2 tx = 1.0 / pass_target.xy;
    vec3 c = ml_pick(uv).rgb * 0.25
           + (ml_pick(uv + vec2(0.35, 0.35) * tx).rgb + ml_pick(uv + vec2(-0.35, 0.35) * tx).rgb
            + ml_pick(uv + vec2(0.35, -0.35) * tx).rgb + ml_pick(uv + vec2(-0.35, -0.35) * tx).rgb) * 0.1875;
    return vec4(min(c, vec3(24.0)), 1.0);
}
vec3 ml_q(vec2 uv) {
#ifdef XEFM_GRAPH
    float f = 1.0;
    vec2 h = 0.5 / vec2(textureSize(puikit_s2_mlQ, 0));
#else
    float f = pass_inputs[2].w > 0.0 ? pass_inputs[2].w : 1.0;
    vec2 h = 0.5 / max(pass_inputs[2].xy, vec2(1.0));
#endif
    return texture(puikit_s2_mlQ, clamp(uv, h, 1.0 - h) * f).rgb;
}
vec4 ml_final(vec4 pos) {
    vec2 res = pass_target.xy;
    vec2 uv = pos.xy / res;
    vec4 s = ml_pick(uv);
    float asp = res.x / res.y;
    float inv = 0.0, wsum = 0.0;
    for (int i = 0; i < 5; i++) {
        float a = float(i) * 1.5708;
        vec2 o = i == 0 ? vec2(0.0) : vec2(cos(a) / asp, sin(a)) * LENS_FOCUS_SPREAD;
        float w = i == 0 ? 2.0 : 1.0;
        inv += w * ml_pick(vec2(0.5) + o).a;
        wsum += w;
    }
    float focus = wsum / max(inv, 1e-4);
    float r = clamp(abs(1.0 - focus * s.a) * 2.6, 0.0, 1.0) * ML_DOF * res.y;
    vec2 qt = 4.0 / res;
    vec3 blur = (ml_q(uv) * 2.0 + ml_q(uv + vec2(qt.x, 0.0))
               + ml_q(uv - vec2(qt.x, 0.0)) + ml_q(uv + vec2(0.0, qt.y))
               + ml_q(uv - vec2(0.0, qt.y))) / 6.0;
    vec3 col = mix(s.rgb, blur, smoothstep(1.0, 6.0, r));
    // Bloom: what is genuinely bright in the blur, spread.
    vec3 wide = (ml_q(uv + 2.5 * qt) + ml_q(uv - 2.5 * qt)
               + ml_q(uv + vec2(2.5, -2.5) * qt) + ml_q(uv + vec2(-2.5, 2.5) * qt)) * 0.25;
    vec3 bl = max(wide - 0.75, 0.0) + max(blur - 0.75, 0.0);
    col += bl * 1.4 * 0.07;
    col = clamp((col * (2.51 * col + 0.03)) / (col * (2.43 * col + 0.59) + 0.14), 0.0, 1.0);
    col = pow(col, vec3(1.0 / 2.2));
    float rv = length(uv - 0.5) * 1.4142;
    col *= mix(1.0, smoothstep(1.2, 0.25, rv), 0.32);
    float l = dot(col, vec3(0.2126, 0.7152, 0.0722));
    float nz = lens_hash12(pos.xy + fract(time * 7.13) * vec2(431.0, 217.0)) - 0.5;
    col += nz * 0.06 * 0.22 * (0.35 + 2.6 * l * (1.0 - l));
#ifdef XEFM_GRAPH
    return vec4(clamp(col, 0.0, 1.0) * ML_LEVEL, 1.0);   // PuiKit's composite applies the opacity
#else
    return vec4(mix(backdrop.rgb, clamp(col, 0.0, 1.0) * ML_LEVEL, opacity), 1.0);
#endif
}
"""


MAT_MAP = 1024
MESHLOOK_GRID = 160


def crystal_meshlook(fields: dict, grid: int = MESHLOOK_GRID, brightness=None,
                     focus=None) -> dict:
    """Crystal from meshes and maps with the scene's look approximated (above);
    ``brightness`` and ``focus``: the theme's, as :func:`crystal_look` takes
    them (its lens is drawn here, not by the scene's)."""
    from .background_crystal import crystal_look
    look = crystal_look(brightness, focus)
    base = crystal_mesh(fields, grid)
    glsl = (base["source_glsl"] + _MESHONLY.split("uniform sampler2D puikit_s0_mo;")[0]
            + _CRYSTAL_SHADOW % dict(fh=FLOOR_HALF)
            + _MESHLOOK % dict(level=float(look.level), dof=float(look.dof), grid=grid))
    once = [p for p in base["passes"] if p.once]
    once.append(Pass("xm_srad_bake", "xmsrad", inputs=("rock",), once=True))
    once.append(Pass("ml_mat_a", "mlma", inputs=("rock", "xmrock", "xmn3", "xmsrad"), once=True))
    once.append(Pass("ml_mat_b", "mlmb", inputs=("rock", "xmrock", "xmn3", "xmsrad"), once=True))
    keep = {"rock", "xmrock", "xmn3", "xmrrad"}
    targets = tuple(t for t in base["targets"] if t.name in keep) + (
        Target("xmsrad", size=(SHADOW_MAP, SHADOW_MAP)),
        Target("xmsh", size=(SHADOW_MAP, SHADOW_MAP)),
        Target("xmshf", size=(FLOOR_SHADOW_MAP, FLOOR_SHADOW_MAP)),
        Target("mo", depth=True), Target("mobg"), Target("moq", scale=0.25),
        Target("mlma", size=(MAT_MAP, MAT_MAP)), Target("mlmb", size=(MAT_MAP, MAT_MAP)),
        Target("mlenv", size=(129, 192)))
    head = ("rock", "xmrock", "xmn3")
    passes = once + [
        Pass("xm_shadow_rock", "xmsh", inputs=(*head, "xmsrad"), vertex="ml_band_vs", vertices=6),
        Pass("xm_shadow_floor", "xmshf", inputs=head, vertex="ml_band_vs", vertices=6),
        Pass("ml_rock_gb", "mo", inputs=(*head, "xmrrad"), vertex="ml_rock_strip_vs",
             vertices=grid * (2 * (grid + 1) + 2) - 2, primitive="triangle_strip",
             depth=True, clear=True),
        Pass("ml_env_lut", "mlenv"),
        Pass("ml_floor", "mobg", inputs=("mlenv", "xmrock", "xmn3", "mo", "xmsh", "xmshf", "mlma", "mlmb")),
        Pass("ml_cry_fs", "mo", inputs=(*head, "mobg"), vertex="ml_cry_vs", vertices=54,
             instances=12, depth=True),
        Pass("ml_down", "moq", inputs=("mo", "mobg")),
        Pass("ml_final", None, inputs=("mo", "mobg", "moq")),
    ]
    return {**base, "source_glsl": glsl, "targets": targets, "passes": tuple(passes)}


#: "meshlite": meshlook from meshes and 2D maps alone - no 3D texture read per
#: pixel. The grit (a 3D noise tile, read at frequencies that miss every
#: cache) goes - the rock's relief is in the normal map, its colour in the
#: material map, its albedo modulation at the grit's mean - and the
#: crystals' inclusions (four reads of the volume) go, their milkiness at
#: the mean. Only the shadow maps' bands still read the volume.
_LITE_SUBS = (
    ("    float hg = grit(Pg, f1, f2);", "    float hg = 0.5; f1 = 0.0;"),
    ("        vec2 ci = VOL_SAMPLE(clamp((q - RB_MIN) / RB_SIZE, 0.0, 1.0)).ba;",
     "        vec2 ci = vec2(0.0, 0.5);"),
)


#: The grit back as a detail map: the scene's three octaves of value noise
#: (160, 420 and a ridged 90 a unit), baked once into a DETAIL_MAP square
#: that tiles (32, 80 and 18 cells across it), laid DETAIL_REPEAT times over
#: the rock's surface map (about 4.8 units across its middle) and read with
#: one wrapped bilinear fetch - where meshlite had dropped the grit for the
#: 3D noise's cache misses. The bump comes from its screen derivatives as
#: before, and fades with the pixel's footprint as the scene's does.
DETAIL_MAP = 512
DETAIL_REPEAT = 24.0

_DETAIL = r"""
uniform sampler2D puikit_s2_xmdet;
float xm_dcell(vec2 i, float n) { return hash13(vec3(mod(i, n), n)); }
float xm_dnoise(vec2 uv, float n) {
    vec2 x = uv * n, i = floor(x), f = fract(x);
    f = f * f * (3.0 - 2.0 * f);
    return mix(mix(xm_dcell(i, n), xm_dcell(i + vec2(1.0, 0.0), n), f.x),
               mix(xm_dcell(i + vec2(0.0, 1.0), n), xm_dcell(i + vec2(1.0, 1.0), n), f.x), f.y);
}
vec4 xm_detail_bake(vec4 pos) {
    vec2 uv = floor(pos.xy) / pass_target.xy;
    return vec4(xm_dnoise(uv, 80.0), xm_dnoise(uv, 32.0),
                1.0 - abs(2.0 * xm_dnoise(uv, 18.0) - 1.0), 1.0);
}
vec3 xm_detail(vec2 u) {
    vec2 x = u * %(n)d.0 - 0.5, f = fract(x);
    ivec2 i = ivec2(floor(x)), m = ivec2(%(n)d - 1);
    ivec2 a = i & m, b = (i + 1) & m;
    vec3 s00 = texelFetch(puikit_s2_xmdet, ivec2(a.x, a.y), 0).rgb;
    vec3 s10 = texelFetch(puikit_s2_xmdet, ivec2(b.x, a.y), 0).rgb;
    vec3 s01 = texelFetch(puikit_s2_xmdet, ivec2(a.x, b.y), 0).rgb;
    vec3 s11 = texelFetch(puikit_s2_xmdet, ivec2(b.x, b.y), 0).rgb;
    return mix(mix(s00, s10, f.x), mix(s01, s11, f.x), f.y);
}
"""


def crystal_meshlite(fields: dict, grid: int = MESHLOOK_GRID, detail: bool = True,
                     brightness=None, focus=None) -> dict:
    """meshlook from meshes and 2D maps alone (above); ``detail``: the grit
    from a tiling 2D detail map (:data:`DETAIL_MAP`)."""
    from dataclasses import replace
    out = crystal_meshlook(fields, grid, brightness, focus)
    glsl = out["source_glsl"]
    subs = list(_LITE_SUBS)
    if detail:
        subs[0] = (subs[0][0],
                   "    vec3 xm_d = xm_detail(xm_ruv(Pg) * %r);\n"
                   "    float hg = 0.55 * f1 * xm_d.g + 0.3 * f2 * xm_d.r + 0.15 * f1 * xm_d.b;"
                   % DETAIL_REPEAT)
    for old, new in subs:
        # The last occurrence: meshlook's own code follows the scene's.
        i = glsl.rfind(old)
        assert i >= 0, old[:40]
        glsl = glsl[:i] + new + glsl[i + len(old):]
    if not detail:
        return {**out, "source_glsl": glsl}
    floor = "vec4 ml_floor(vec4 pos) {"
    i = glsl.rfind(floor)
    # Ahead of ml_floor, inside its #ifndef: hash13 and xm_ruv come before it.
    glsl = glsl[:i] + _DETAIL % dict(n=DETAIL_MAP) + glsl[i:]
    passes = list(out["passes"])
    fi = next(k for k, p in enumerate(passes) if p.entry == "ml_floor")
    ins = list(passes[fi].inputs)
    # The 3D noise's slot: ml_floor reads it no more without the grit.
    assert ins[2] == "xmn3"
    ins[2] = "xmdet"
    passes[fi] = replace(passes[fi], inputs=tuple(ins))
    last_once = max(k for k, p in enumerate(passes) if p.once)
    passes.insert(last_once + 1, Pass("xm_detail_bake", "xmdet", once=True))
    return {**out, "source_glsl": glsl, "passes": tuple(passes),
            "targets": (*out["targets"], Target("xmdet", size=(DETAIL_MAP, DETAIL_MAP),
                                                format="rgba8"))}


#: "meshlite8": meshlite with the shaded image and the quarter-size blur in
#: 8-bit targets - half the bandwidth of the full-screen passes, which were
#: what was left. Colour is stored as c / (1 + c) (HDR squashed into 0..1,
#: decoded where read), the inverse depth the depth of field reads as
#: 1 / (1 + depth).
_LITE8_SUBS = (
    # ml_floor's three returns (rock, studio, floor)
    ("        return vec4(max(col * EXPOSURE, 0.0), 1.0 / t);\n    }",
     "        return ml_enc(max(col * EXPOSURE, 0.0), t);\n    }"),
    ("    if (rd.y >= 0.0) return vec4(bg * EXPOSURE, 0.0);",
     "    if (rd.y >= 0.0) return vec4(ml_sq(bg * EXPOSURE), 0.0);"),
    ("    vec3 col = mix(bg, floorBase(P, tr, ao, L), fade);\n    return vec4(max(col * EXPOSURE, 0.0), 1.0 / depth);",
     "    vec3 col = mix(bg, floorBase(P, tr, ao, L), fade);\n    return ml_enc(max(col * EXPOSURE, 0.0), depth);"),
    # readers of mobg / moq
    ("    return a.a > 0.0 ? a : texelFetch(puikit_s1_mlB, k, 0);   // a crystal, else the shaded rock / floor",
     "    return a.a > 0.0 ? a : ml_dec(texelFetch(puikit_s1_mlB, k, 0));   // a crystal, else the shaded rock / floor"),
    ("    vec3 behind = texture(puikit_s3_mlbg, clamp(buv, 0.0, 1.0) * bf).rgb / EXPOSURE;",
     "    vec3 behind = ml_unsq(texture(puikit_s3_mlbg, clamp(buv, 0.0, 1.0) * bf).rgb) / EXPOSURE;"),
    ("    return vec4(min(c, vec3(24.0)), 1.0);", "    return vec4(ml_sq(min(c, vec3(24.0))), 1.0);"),
)
_LITE8_CODEC = """
vec3 ml_sq(vec3 c) { return c / (1.0 + c); }
vec3 ml_unsq(vec3 s) { s = min(s, vec3(0.996)); return s / (1.0 - s); }
vec4 ml_enc(vec3 c, float depth) { return vec4(ml_sq(c), 1.0 / (1.0 + depth)); }
vec4 ml_dec(vec4 e) { return vec4(ml_unsq(e.rgb), e.a > 0.0 ? e.a / max(1.0 - e.a, 1e-3) : 0.0); }
#define ML_Q(uv) ml_unsq(texture(puikit_s2_mlQ, uv).rgb)
"""


def crystal_meshlite8(fields: dict, grid: int = MESHLOOK_GRID, brightness=None,
                      focus=None) -> dict:
    out = crystal_meshlite(fields, grid, brightness=brightness, focus=focus)
    glsl = out["source_glsl"]
    anchor = "vec4 ml_pick(vec2 uv) {"
    glsl = glsl.replace("vec3 ml_shade_rock(", _LITE8_CODEC + "vec3 ml_shade_rock(", 1)
    for old, new in _LITE8_SUBS:
        i = glsl.rfind(old)
        assert i >= 0, old[:50]
        glsl = glsl[:i] + new + glsl[i + len(old):]
    # The final pass's quarter-size reads, decoded.
    i = glsl.rfind("vec4 ml_final(vec4 pos) {")
    glsl = glsl[:i] + glsl[i:].replace("texture(puikit_s2_mlQ, ", "ML_Q(").replace(").rgb", ")")
    assert anchor in glsl
    targets = tuple(Target(t.name, scale=t.scale, size=t.size, format="rgba8", depth=t.depth)
                    if t.name in ("mobg", "moq") else t for t in out["targets"])
    return {**out, "source_glsl": glsl, "targets": targets}


#: "desktop": meshlook made to look like the scene at a desktop window's size,
#: where meshlook's approximations show (1440 x 900 on a Retina display):
#: - the rock grid finer (DESKTOP_GRID) and its heights settled onto the
#:   full-detail surface (XM_RRAD_DETAIL), so its crests and blocks are in
#:   the mesh, not only in the normal map;
#: - each crystal's pixels shaded as the scene shades them - its own glass
#:   (shadeCrystal: the inclusions marched, not four samples), the chlorite
#:   coat glassMix lays on it, its shadow (lightTransmit) and occlusion -
#:   with what lies behind still read from the screen where the ray out of
#:   the glass lands. The crystals cover little of the frame, so the scene's
#:   dearest shading costs little here.
#: 8 ms where the scene takes 31 (Apple silicon).
DESKTOP_GRID = 320

_DESKTOP_CRYSTAL = r"""vec4 ml_cry_fs(vec4 pos) {
    vec3 ro, ww, uu, vv;
    xm_ccam(ro, ww, uu, vv);
    vec3 p = mv0.xyz;
    vec3 rd = normalize(p - ro);
    vec3 n = normalize(mv1.xyz);
    if (dot(n, rd) > 0.0) discard;   // a back face of the convex crystal: always hidden
    gl_FragDepth = xm_cdepth(dot(p - ro, ww));
    Look L = ml_look(pos.xy, ro);
    vec3 tr = lightTransmit(p + n * 0.02, L.key, L, VOL_ARGS);
    float ao = calcAO(p, n, VOL_ARGS);
    vec2 g = glassMix(p, VOL_ARGS);
    vec3 rockC = vec3(0.0), clearC = vec3(0.0), coatC = vec3(0.0);
    if (g.x < 0.99) rockC = shadeBasalt(p, n, rd, tr, ao, L);
    if (g.x > 0.01) {
        if (g.y < 0.99) {
            Glass gl = shadeCrystal(p, n, rd, L, VOL_ARGS);
            clearC = gl.col;
            if (gl.fetch > 0.5) {
                // What lies behind, where the ray out of the glass lands on screen.
                vec2 buv = ml_screen(gl.o + gl.d * 0.05, ro, ww, uu, vv);
#ifdef XEFM_GRAPH
                float bf = 1.0;   // a render graph's targets are in use whole
#else
                float bf = pass_inputs[3].w > 0.0 ? pass_inputs[3].w : 1.0;
#endif
                vec3 behind = texture(puikit_s3_mlbg, clamp(buv, 0.0, 1.0) * bf).rgb / EXPOSURE;
                clearC += gl.w * behind;
            }
        }
        if (g.y > 0.01) coatC = shadeSurf(p, n, rd, chlorite(p), 0.4, 0.04, tr, ao, L);
    }
    vec3 col = mix(rockC, mix(clearC, coatC, g.y), g.x);
    return vec4(max(col * EXPOSURE, 0.0), 1.0 / length(p - ro));
}
"""


def crystal_desktop(fields: dict, grid: int = DESKTOP_GRID, brightness=None,
                    focus=None) -> dict:
    """meshlook with the scene's own crystals and a finer, settled rock (above)."""
    out = crystal_meshlook(fields, grid, brightness, focus)
    glsl = "#define XM_RRAD_DETAIL 1\n" + out["source_glsl"]
    a = glsl.rindex("vec4 ml_cry_fs(vec4 pos) {")
    b = glsl.index("#endif\n// The floor and the studio", a)
    return {**out, "source_glsl": glsl[:a] + _DESKTOP_CRYSTAL + glsl[b:]}


#: Variants by scene type and name (background_experiment.json's "variant").
VARIANTS = {
    "starfield": {"mesh": starfield_mesh},
    "hologram": {"mesh": hologram_mesh},
    "wave": {"mesh": wave_mesh},
    "crystal": {"fast": crystal_fast, "faster": crystal_faster, "mesh": crystal_mesh,
                "geotest": geotest, "shadow": crystal_shadow, "shadow2": crystal_shadow2,
                "meshonly": crystal_meshonly, "meshlook": crystal_meshlook,
                "meshlite": crystal_meshlite, "meshlite8": crystal_meshlite8,
                "desktop": crystal_desktop},
}
