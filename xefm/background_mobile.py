"""Geometry versions of the line scenes, for a handheld GPU (XeFM Pocket).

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

GLSL ES only (PuiKit's geometry passes, ``Pass.vertex``, are @preview);
selected on a test device by ``background_experiment.json``'s ``variant``.
"""

from __future__ import annotations

from puikit.background import Pass, Target

from .background_shaders import HOLOGRAM_GLSL, STARFIELD_GLSL

_ENTRY = "vec4 puikit_bg_fragment(vec2 pos) {"

_COMMON = """
#define XEFM_RP (pixel_scale * 0.5)
vec2 xm_fit(int slot, vec2 pos) {
    vec4 info = pass_inputs[slot];
    float s = info.w > 0.0 ? info.w : 1.0;
    vec2 h = 0.5 / max(info.xy, vec2(1.0));
    return clamp(pos / pass_target.xy, h, 1.0 - h) * s;
}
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
HG_NX = 40              # cells across a plane at its farthest (aspect <= 2)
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


def hologram_mesh(fields: dict) -> dict:
    """The hologram's fields with its panels as geometry."""
    src = _HOLOGRAM % dict(nx=HG_NX, ny=HG_NY, rest=_hologram_rest())
    return {**fields,
            "source_glsl": _COMMON + _body(HOLOGRAM_GLSL) + src,
            "targets": (Target("hg", format="rgba8"),),
            "passes": (Pass("xm_clear", "hg"),
                       Pass("hg_panel_fs", "hg", vertex="hg_panel_vs", vertices=6,
                            instances=HG_LAYERS * HG_NX * HG_NY, blend="max"),
                       Pass("hg_composite", None, inputs=("hg",)))}


#: Variants by scene type and name (background_experiment.json's "variant").
VARIANTS = {
    "starfield": {"mesh": starfield_mesh},
    "hologram": {"mesh": hologram_mesh},
}
