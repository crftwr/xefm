"""The Blocks background scene: a field of dark metal columns, with light leaking
up through the gaps.

A dense square grid of tall blue-black columns with rounded edges, seen in
perspective through blue fog. The columns rise and fall slowly, each at its own
uneven speed — long slow stretches, a brief surge, then nearly still again —
and every so often light leaks up through a gap junction from below, swells,
glows on the sides of the neighbouring columns, and dies away. A slow camera
loops through composed shots: wide oblique views, low close ones where the
columns loom, a skim across the tops, near-overhead views, a macro shot.

**One fragment, no meshes.** The columns are found by walking the grid cells
the ray crosses (a 2D DDA, Amanatides–Woo) and intersecting each cell's column;
the field is infinite (every value hashes from the cell index), so its edge can
never show. The rounded edges are not geometry: near an edge the shading normal
bends round a quarter circle of ``EDGE_R``, which is what puts the thin bright
highlight along every edge.

**Everything is a function of ``time``.** The prototype integrated each
column's phase from a drifting speed; that is per-column state, which a
background cannot keep. Here the speed is ``SLOW + SURGE * s^6`` with ``s = 0.5
+ 0.5 sin(vA t + vB)`` — near zero most of the time, a surge when ``s`` nears 1 —
and its integral is closed form (``s^6`` is ``cos^12`` of half the angle, and
power reduction turns that into a sum of cosines), so the phase is a function
of ``t``. The global swell is integrated the same way. Leaks are hashed events:
each gap junction has one event slot per ``LEAK_PERIOD`` that fires with a
probability weighted toward where the camera looks (the look target is a
closed-form function of time too), with its start, length, peak and radius
from the hash; a point evaluates only the junctions near it.

**Colour.** The leak light is the theme's ``ink``; the fog and the sky are
built from its ``backdrop``. The metal itself is the approved blue-black and
does not follow the palette. A lens (``xefm.background_lens``) supplies the
bloom that carries the glow, tone-maps, and caps the brightness.

What is the same for every pixel is worked out once a frame, in small passes
ahead of the scene pass: the camera, the leak targets and the swell, the
heights of the columns round the camera and which of their junctions leak.
The edge highlights are widened to the pixel and the edges sampled twice,
which takes the crawl out of far edges. This was the handheld version first
(XeFM Pocket); it looks better and costs less on every GPU (#1138). Each
block says why in the source.

**One source.** The scene is GLSL alone; PuiKit translates it for Metal and
Direct3D (``xefm.background_lens``, "One source").
"""

from __future__ import annotations

from dataclasses import replace

from puikit.background import Pass, Target

from .background_lens import Look, lens_shader

#: Options a theme's ``animation`` dict may carry for this scene.
OPTIONS = ("leaks", "leak_strength", "motion", "camera", "exposure", "brightness")

DEFAULT_BRIGHTNESS = 0.5

#: Fraction of native resolution. The edge highlights are a few pixels wide at
#: mid distance; 0.75 keeps them from crawling while saving almost half the cost.
RESOLUTION_SCALE = 0.75

#: How finely it renders, in render pixels per point (PuiKit's
#: ``Shader.pixel_density``): what that fraction gives on a Retina display, kept
#: on a standard one too, where a fraction of *its* pixels would render the
#: scene twice as coarsely. ``RESOLUTION_SCALE`` above is the Retina reading.
PIXEL_DENSITY = 2 * RESOLUTION_SCALE

_OPTIONS = """
// --- per-theme options (baked by xefm.background_blocks.blocks_shader) -------
const float LEAK_RATE  = {leaks};          // how often light leaks (1 = as tuned)
const float LEAK_POWER = {leak_strength};  // how bright a leak gets
const float BOB        = {motion};         // how far the columns rise and fall
const float CAM_SPEED  = {camera};         // camera speed along its loop
const float EXPOSURE   = {exposure};
"""

BLOCKS_BODY = """
// --- tunables ---------------------------------------------------------------
const float PI         = 3.14159265;
const float HALF_W     = 0.455;    // half the width of a column (pitch 1, gap 0.09)
const float EDGE_R     = 0.045;    // radius of the rounded edges
const float FLOOR_Y    = -3.75;    // the glowing floor, well below the columns
const float FOG_D      = 0.055;    // exponential-squared fog density
const int   MAX_CELLS  = 72;       // cells a ray may cross before it is fog
const float MAX_T      = 42.0;     // and the distance at which it is fog anyway
const float SLOW       = 0.06;     // a column's resting speed ...
const float SURGE      = 1.5;      // ... and how much faster it gets at a surge
const float METAL      = 0.92;
const float ROUGH      = 0.36;
const float ENV_INT    = 0.4;
const float LOOP_SEC   = 300.0;    // one pass through every shot
const int   SHOT_COUNT = 8;
const float LEAK_PERIOD = 10.0;    // each junction's event slot, seconds
const float LEAK_BASE  = 0.00028;  // leaks per junction per second, anywhere
const float LEAK_NEAR  = 0.0084;   // ... and extra near the camera's target
const float LEAK_NEAR_R = 3.0;     // how near "near" is
const float LEAK_RANGE = 4.5;      // how far a leak lights the columns' sides
const float LEAK_LIGHT = 9.0;      // and how strongly

// The prototype's colours, taken as three.js r147 takes a hex colour: as linear
// values, not sRGB. Decoding them would make the metal a near-black it never was.
const vec3 ALBEDO   = vec3(0.106, 0.149, 0.208);      // #1b2635
const vec3 KEY_COL  = vec3(0.725, 0.839, 0.961) * 0.75;
const vec3 SKY_COL  = vec3(0.373, 0.525, 0.722) * 0.12;

// The shots: camera position, look target and vertical field of view (degrees).
// Columns are centred on integers here and on half-integers in the prototype, so
// the positions are the prototype's shifted by half a cell to frame the same gaps.
//                               wide  low   skim   high   top   far   macro  high-wide
const float CAM_X[8] = float[8](0.5, 3.5, -3.5, -1.5, 3.5, 8.5, 2.1, -5.5);
const float CAM_Y[8] = float[8](5.5, 1.9, 1.4, 9.5, 5.5, 2.4, 1.5, 8.0);
const float CAM_Z[8] = float[8](13.5, 6.5, 2.5, 1.7, -1.5, -5.5, -0.5, 8.5);
const float TGT_X[8] = float[8](0.5, 0.5, -7.5, -1.5, 3.7, 2.5, 0.5, 0.5);
const float TGT_Y[8] = float[8](-0.5, 0.6, 0.4, 0.0, 0.0, 0.0, 0.8, -1.0);
const float TGT_Z[8] = float[8](0.5, -1.5, -5.5, 1.1, -1.0, -0.5, -2.1, 0.5);
const float CAM_FOV[8] = float[8](38.0, 32.0, 46.0, 40.0, 34.0, 34.0, 29.0, 42.0);

struct Cam { vec3 ro; vec3 fw; vec3 rt; vec3 up; float focal; vec3 target; };
struct Hit { float t; vec3 n; vec2 cell; float top; int kind; };   // kind 0 none, 1 column, 2 floor

float hash2(vec2 p) {
    vec3 p3 = fract(vec3(p.xyx) * 0.1031);
    p3 += dot(p3, p3.yzx + 33.33);
    return fract((p3.x + p3.y) * p3.z);
}

vec3 hash3(vec3 p) {
    p = fract(p * vec3(0.1031, 0.1030, 0.0973));
    p += dot(p, p.yxz + 33.33);
    return fract((p.xxy + p.yxx) * p.zyx);
}

// --- the camera: closed Catmull-Rom loops through the shots ------------------

vec3 shot_pos(int i) { return vec3(CAM_X[i], CAM_Y[i], CAM_Z[i]); }
vec3 shot_tgt(int i) { return vec3(TGT_X[i], TGT_Y[i], TGT_Z[i]); }

// Non-uniform Catmull-Rom with centripetal knot spacing, as three.js builds it.
vec3 centripetal(vec3 p0, vec3 p1, vec3 p2, vec3 p3, float u) {
    float dt0 = puikit_pow(max(dot(p1 - p0, p1 - p0), 1e-8), 0.25);
    float dt1 = puikit_pow(max(dot(p2 - p1, p2 - p1), 1e-8), 0.25);
    float dt2 = puikit_pow(max(dot(p3 - p2, p3 - p2), 1e-8), 0.25);
    if (dt1 < 1e-4) dt1 = 1.0;
    if (dt0 < 1e-4) dt0 = dt1;
    if (dt2 < 1e-4) dt2 = dt1;
    vec3 m1 = ((p1 - p0) / dt0 - (p2 - p0) / (dt0 + dt1) + (p2 - p1) / dt1) * dt1;
    vec3 m2 = ((p2 - p1) / dt1 - (p3 - p1) / (dt1 + dt2) + (p3 - p2) / dt2) * dt1;
    vec3 c2 = -3.0 * p1 + 3.0 * p2 - 2.0 * m1 - m2;
    vec3 c3 = 2.0 * p1 - 2.0 * p2 + m1 + m2;
    return p1 + m1 * u + c2 * u * u + c3 * u * u * u;
}

float catmull(float x0, float x1, float x2, float x3, float u) {
    float m1 = 0.5 * (x2 - x0), m2 = 0.5 * (x3 - x1);
    return x1 + m1 * u + (-3.0 * x1 + 3.0 * x2 - 2.0 * m1 - m2) * u * u
         + (2.0 * x1 - 2.0 * x2 + m1 + m2) * u * u * u;
}

// Where the loop is at camera time c: lingering near each shot, travelling between.
float loop_param(float c) {
    float u = fract(c / LOOP_SEC) * float(SHOT_COUNT);
    float k = floor(u), f = u - k;
    float e = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
    return k + 0.35 * f + 0.65 * e;               // in shots, 0..SHOT_COUNT
}

int wrap_shot(int i) { return (i % SHOT_COUNT + SHOT_COUNT) % SHOT_COUNT; }

// The camera's look target at time t -- also where leaks favour.
vec3 target_at(float t) {
    float p = loop_param(t * CAM_SPEED);
    int k = int(floor(p));
    float w = p - float(k);
    return centripetal(shot_tgt(wrap_shot(k - 1)), shot_tgt(wrap_shot(k)),
                       shot_tgt(wrap_shot(k + 1)), shot_tgt(wrap_shot(k + 2)), w);
}

Cam camera(float t, float aspect) {
    float c = t * CAM_SPEED;
    float p = loop_param(c);
    int k = int(floor(p));
    float w = p - float(k);
    int i0 = wrap_shot(k - 1), i1 = wrap_shot(k), i2 = wrap_shot(k + 1), i3 = wrap_shot(k + 2);
    Cam cam;
    cam.ro = centripetal(shot_pos(i0), shot_pos(i1), shot_pos(i2), shot_pos(i3), w);
    cam.target = centripetal(shot_tgt(i0), shot_tgt(i1), shot_tgt(i2), shot_tgt(i3), w);
    // A slow breathing drift on top of the path.
    cam.ro += vec3(0.25 * sin(c * 0.11), 0.15 * sin(c * 0.083), 0.0);
    float fov = catmull(CAM_FOV[i0], CAM_FOV[i1], CAM_FOV[i2], CAM_FOV[i3], w);
    if (aspect < 0.8) fov *= 1.35;                 // portrait: widen
    cam.focal = 0.5 / tan(fov * PI / 360.0);
    cam.fw = normalize(cam.target - cam.ro);
    vec3 rt = normalize(cross(cam.fw, vec3(0.0, 1.0, 0.0)));
    vec3 up = cross(rt, cam.fw);
    float roll = 0.04 * sin(c * 0.05);
    cam.rt = rt * cos(roll) + up * sin(roll);
    cam.up = up * cos(roll) - rt * sin(roll);
    return cam;
}

// --- the columns -------------------------------------------------------------

// The integral of s^6 over time, s = 0.5 + 0.5 sin(a t + b), up to a constant:
// s = cos^2(psi) with psi = (a t + b - PI/2) / 2, and cos^12 reduces to a sum of
// cosines whose integrals are sines.
float surge_integral(float t, float a, float b) {
    float psi = 0.5 * (a * t + b - 0.5 * PI);
    float f = 924.0 * psi + 792.0 * sin(2.0 * psi) + 247.5 * sin(4.0 * psi)
            + 73.3333 * sin(6.0 * psi) + 16.5 * sin(8.0 * psi) + 2.4 * sin(10.0 * psi)
            + 0.166667 * sin(12.0 * psi);
    return f / 4096.0 * 2.0 / a;
}

// The global swell's phase: the integral of 0.3 (0.35 + 1.3 (0.5 + 0.5 sin 0.07t)^2).
float swell(float t) {
    float s2 = 0.375 * t - 0.5 * cos(0.07 * t) / 0.07 - 0.125 * sin(0.14 * t) / 0.14;
    return 0.3 * (0.35 * t + 1.3 * s2);
}

float column_top(vec2 c, float t, float sw) {
    float base = floor(hash2(c) * 3.0 + 0.5) * 0.28 + 0.15 * sin(0.35 * c.x) + 0.15 * cos(0.27 * c.y);
    float phase = hash2(c + vec2(17.0, 3.0)) * 2.0 * PI;
    float freq = 0.15 + 0.25 * hash2(c + vec2(5.0, 41.0));
    float amp = 0.12 + 0.35 * hash2(c + vec2(9.0, 7.0));
    float va = 0.05 + 0.12 * hash2(c + vec2(23.0, 13.0));
    float vb = 2.0 * PI * hash2(c + vec2(31.0, 29.0));
    float ph = phase + freq * 2.0 * (SLOW * t + SURGE * surge_integral(t, va, vb));
    return base + (0.8 * sin(ph) + 0.2 * sin(1.618 * ph + 1.3)) * amp * BOB
         + 0.12 * sin(sw + 0.25 * c.x + 0.18 * c.y) * BOB;
}

// Walk the cells the ray crosses (centres on integers) and hit the first column.

float xm_hi(float x) {
    float m = abs(x);
    if (m < 6.2e-5) return 0.0;
    float sc = exp2(10.0 - floor(log2(m)));
    return sign(x) * floor(m * sc) / sc;
}

// The frame's values, once a frame: the camera spline, the three leak targets
// (more splines) and the swell are the same for every pixel, so xm_bframe
// computes them into a tiny target (each float as high and low halves, as
// xm_hi below), and xm_btops computes the heights of the 128 x 128 cells round
// the camera -- all a ray can reach before MAX_T; six hashes and ten sines
// each -- which the march reads instead.
uniform sampler2D puikit_s0_xmbf;
uniform sampler2D puikit_s1_xmbt;
vec4 xm_bframe(vec4 pos) {
    float t = time;
    Cam c = camera(t, resolution.x / resolution.y);
    float v[26];
    v[0] = c.ro.x; v[1] = c.ro.y; v[2] = c.ro.z;
    v[3] = c.fw.x; v[4] = c.fw.y; v[5] = c.fw.z;
    v[6] = c.rt.x; v[7] = c.rt.y; v[8] = c.rt.z;
    v[9] = c.up.x; v[10] = c.up.y; v[11] = c.up.z;
    v[12] = c.focal;
    v[13] = c.target.x; v[14] = c.target.y; v[15] = c.target.z;
    for (int f = 0; f < 3; f++) {
        float off = float(f) / 3.0;
        vec3 tg = target_at((floor(t / LEAK_PERIOD + off) - off) * LEAK_PERIOD);
        v[16 + 3 * f] = tg.x; v[17 + 3 * f] = tg.y; v[18 + 3 * f] = tg.z;
    }
    v[25] = swell(t);
    int k = int(pos.x);
    float a = v[2 * k], b = v[2 * k + 1];
    return vec4(xm_hi(a), a - xm_hi(a), xm_hi(b), b - xm_hi(b));
}
float xm_bv(int i) {
    vec4 q = texelFetch(puikit_s0_xmbf, ivec2(i / 2, 0), 0);
    return (i - (i / 2) * 2) == 0 ? q.x + q.y : q.z + q.w;
}
vec3 xm_bv3(int i) { return vec3(xm_bv(i), xm_bv(i + 1), xm_bv(i + 2)); }
void xm_bread(out Cam c, out vec3 t0, out vec3 t1, out vec3 t2, out float sw) {
    c.ro = xm_bv3(0); c.fw = xm_bv3(3); c.rt = xm_bv3(6); c.up = xm_bv3(9);
    c.focal = xm_bv(12); c.target = xm_bv3(13);
    t0 = xm_bv3(16); t1 = xm_bv3(19); t2 = xm_bv3(22);
    sw = xm_bv(25);
}
const float XM_TN = 128.0;
vec2 xm_torigin(vec3 ro) { return floor(ro.xz + 0.5) - floor(XM_TN * 0.5); }
vec4 xm_btops(vec4 pos) {
    Cam c; vec3 a, b, d; float sw;
    xm_bread(c, a, b, d, sw);
    float top = column_top(xm_torigin(c.ro) + floor(pos.xy), time, sw);
    return vec4(xm_hi(top), top - xm_hi(top), 0.0, 1.0);
}
float xm_top(vec2 cell, vec3 ro, float t, float sw) {
    vec2 k = cell - xm_torigin(ro);
    if (k.x < 0.0 || k.y < 0.0 || k.x >= XM_TN || k.y >= XM_TN) return column_top(cell, t, sw);
    vec4 q = texelFetch(puikit_s1_xmbt, ivec2(k), 0);
    return q.x + q.y;
}

Hit trace(vec3 ro, vec3 rd, float t0, float time, float sw) {
    Hit h;
    h.kind = 0;
    h.t = MAX_T;
    float ymax = 1.3 + 0.6 * BOB;
    float t = t0;
    if (ro.y > ymax) {
        if (rd.y >= 0.0) return h;
        t = max(t, (ymax - ro.y) / rd.y);
    }
    vec2 rdxz = vec2(abs(rd.x) < 1e-6 ? 1e-6 : rd.x, abs(rd.z) < 1e-6 ? 1e-6 : rd.z);
    vec2 p = ro.xz + rdxz * t;
    vec2 cell = floor(p + 0.5);
    vec2 stp = vec2(rdxz.x > 0.0 ? 1.0 : -1.0, rdxz.y > 0.0 ? 1.0 : -1.0);
    vec2 tdelta = abs(1.0 / rdxz);
    vec2 tmax = t + ((cell + 0.5 * stp) - p) / rdxz;
    float tfloor = rd.y < 0.0 ? (FLOOR_Y - ro.y) / rd.y : 1e9;
    PUIKIT_LOOP for (int i = 0; i < MAX_CELLS; i++) {
        float texit = min(tmax.x, tmax.y);
        float top = xm_top(cell, ro, time, sw);
        vec2 lo = (cell - HALF_W - ro.xz) / rdxz, hi = (cell + HALF_W - ro.xz) / rdxz;
        vec2 tn = min(lo, hi), tf = max(lo, hi);
        float ty = (top - ro.y) / rd.y;
        float tye = rd.y < 0.0 ? ty : (ro.y <= top ? -1e9 : 1e9);
        float tyx = rd.y < 0.0 ? 1e9 : (ro.y <= top ? ty : -1e9);
        float te = max(max(tn.x, tn.y), tye);
        float tx = min(min(tf.x, tf.y), tyx);
        if (te <= tx && te > 1e-3 && te < tfloor) {
            h.kind = 1;
            h.t = te;
            h.cell = cell;
            h.top = top;
            if (te == tye) h.n = vec3(0.0, 1.0, 0.0);
            else if (tn.x > tn.y) h.n = vec3(-stp.x, 0.0, 0.0);
            else h.n = vec3(0.0, 0.0, -stp.y);
            return h;
        }
        if (tfloor <= texit) {
            h.kind = 2;
            h.t = tfloor;
            h.n = vec3(0.0, 1.0, 0.0);
            return h;
        }
        if (texit > MAX_T) return h;
        if (tmax.x < tmax.y) { cell.x += stp.x; tmax.x += tdelta.x; }
        else { cell.y += stp.y; tmax.y += tdelta.y; }
    }
    return h;
}

// The rounded edge, as shading: near an edge the normal turns round a quarter
// circle of EDGE_R toward the neighbouring face.
vec3 rounded_normal(vec3 p, Hit h) {
    vec2 l = p.xz - h.cell;
    float dy = h.top - p.y;
    vec2 e = clamp((abs(l) - (HALF_W - EDGE_R)) / EDGE_R, 0.0, 1.0);
    float uy = clamp((EDGE_R - dy) / EDGE_R, 0.0, 1.0);
    vec2 s = vec2(l.x < 0.0 ? -1.0 : 1.0, l.y < 0.0 ? -1.0 : 1.0);
    if (h.n.y > 0.5) {
        return normalize(vec3(s.x * e.x, sqrt(max(1.0 - e.x * e.x - e.y * e.y, 0.0)), s.y * e.y));
    }
    if (abs(h.n.x) > 0.5) {
        return normalize(vec3(h.n.x * sqrt(max(1.0 - uy * uy - e.y * e.y, 0.0)), uy, s.y * e.y));
    }
    return normalize(vec3(s.x * e.x, uy, h.n.z * sqrt(max(1.0 - uy * uy - e.x * e.x, 0.0))));
}

// --- light leaking from below ------------------------------------------------

// The leak at junction j (a cell corner) at time t: x = brightness, y = radius.
// Three families of junctions run their event slots a third of a period apart,
// so the slots' boundaries do not pulse the whole field at once; targets holds
// the camera target at the start of each family's current slot.
vec2 xm_leak_calc(vec2 j, float t, vec3 targets[3]) {
    float fam = floor(hash2(j + vec2(41.0, 11.0)) * 3.0);
    int fi = int(fam);
    float offset = fam / 3.0;
    float k = floor(t / LEAK_PERIOD + offset);
    float start = (k - offset) * LEAK_PERIOD;
    vec3 h = hash3(vec3(j, k));
    vec2 d = j - targets[fi].xz;
    float rate = LEAK_RATE * (LEAK_BASE + LEAK_NEAR * exp(-dot(d, d) / (2.0 * LEAK_NEAR_R * LEAK_NEAR_R)));
    if (h.x > rate * LEAK_PERIOD) return vec2(0.0, 1.0);
    vec3 g = hash3(vec3(j + 7.3, k + 1.7));
    float dur = 3.0 + 5.0 * h.y;
    float u = (t - start - (LEAK_PERIOD - dur) * h.z) / dur;
    if (u <= 0.0 || u >= 1.0) return vec2(0.0, 1.0);
    float rise = sin(u / 0.3 * 0.5 * PI);
    float env = u < 0.3 ? rise * rise : puikit_pow(1.0 - (u - 0.3) / 0.7, 1.6);
    float flick = 0.9 + 0.1 * sin(t * 7.3 + j.x * 3.1);
    return vec2(env * (0.5 + 0.7 * g.x) * LEAK_POWER * flick, 0.5 + 0.9 * g.y);
}

// --- shading -----------------------------------------------------------------

// A soft studio in place of the prototype's room environment: a dark gradient
// and a few emissive panels that widen with roughness.

// The leaks, mapped too: leak(j, t, targets) -- which of the half-integer
// junctions glows, and how -- depends on the junction and the frame alone, and
// a column's side asked it of 16 junctions, the floor of 25. xm_bleaks maps the
// 128 x 128 junctions round the camera each frame; leak() reads the map where
// it covers the junction and computes it elsewhere.
uniform sampler2D puikit_s2_xmbl;
vec2 xm_lorigin = vec2(0.0);
bool xm_luse = false;
vec4 xm_bleaks(vec4 pos) {
    Cam c; vec3 t0, t1, t2; float sw;
    xm_bread(c, t0, t1, t2, sw);
    vec3 tg[3]; tg[0] = t0; tg[1] = t1; tg[2] = t2;
    return vec4(xm_leak_calc(xm_torigin(c.ro) + floor(pos.xy) + 0.5, time, tg), 0.0, 1.0);
}
vec2 leak(vec2 j, float t, vec3 targets[3]) {
    vec2 k = j - 0.5 - xm_lorigin;
    if (!xm_luse || k.x < 0.0 || k.y < 0.0 || k.x >= XM_TN || k.y >= XM_TN)
        return xm_leak_calc(j, t, targets);
    return texelFetch(puikit_s2_xmbl, ivec2(k), 0).xy;
}

vec3 environment(vec3 d, float rough) {
    float w = 0.15 + rough;
    vec3 c = mix(vec3(0.02, 0.025, 0.03), vec3(0.45, 0.47, 0.5), smoothstep(-0.1, 1.0, d.y));
    c += vec3(3.0, 3.0, 3.0) * smoothstep(1.0 - 0.25 * w, 1.0, d.y);                            // ceiling panel
    c += vec3(2.0, 2.0, 2.0) * smoothstep(1.0 - 0.3 * w, 1.0, dot(d, normalize(vec3(-0.7, 0.4, 0.5))));
    c += vec3(1.6, 1.6, 1.6) * smoothstep(1.0 - 0.3 * w, 1.0, dot(d, normalize(vec3(0.8, 0.3, -0.4))));
    return c;
}

float ggx(vec3 n, vec3 v, vec3 l, float rough) {
    vec3 hv = normalize(v + l);
    float nh = max(dot(n, hv), 0.0), nl = max(dot(n, l), 0.0), nv = max(dot(n, v), 1e-3);
    float a = rough * rough, a2 = a * a;
    float dd = nh * nh * (a2 - 1.0) + 1.0;
    float D = a2 / (PI * dd * dd);
    float k = a * 0.5;
    float G = nl / (nl * (1.0 - k) + k) * nv / (nv * (1.0 - k) + k);
    return D * G / (4.0 * nv + 1e-4);
}

vec3 fresnel(vec3 f0, float c) {
    return f0 + (1.0 - f0) * puikit_pow(1.0 - c, 5.0);
}

// The edge highlights widened to the pixel (specular antialiasing, after
// Toksvig): on a rounded edge the normal turns a quarter circle over EDGE_R, so
// a pixel of footprint f spans (pi/2) f / EDGE_R of it; the roughness grows by
// that angle (x 3), and the environment's lights dim as they widen. A rounded
// edge's reflection of the softbox lights was otherwise thinner than a pixel at
// a small render scale and lit every few of them along it: a dotted line.
float xm_rough = ROUGH;
float xm_envk = 1.0;
bool xm_cheap = false;
vec3 shade_column(vec3 p, vec3 n, vec3 rd, Hit h, float t, vec3 glow,
                                  vec3 targets[3]) {
    vec3 v = -rd;
    vec3 f0 = mix(vec3(0.04, 0.04, 0.04), ALBEDO, METAL);
    vec3 diff = ALBEDO * (1.0 - METAL);
    float nv = max(dot(n, v), 0.0);
    vec3 key = normalize(vec3(-6.0, 10.0, 4.0));
    float nl = max(dot(n, key), 0.0);
    vec3 col = (diff / PI + fresnel(f0, max(dot(normalize(v + key), v), 0.0)) * ggx(n, v, key, xm_rough))
               * KEY_COL * nl * PI;
    col += diff * mix(vec3(0.0, 0.0, 0.0), SKY_COL, 0.5 + 0.5 * n.y);
    col += (environment(reflect(rd, n), xm_rough) * xm_envk) * fresnel(f0, nv) * ENV_INT;
    // The leaks below light the sides that face their gap. Only the junctions
    // of this column and the ring round it can reach, and only sides see them.
    if (n.y < 0.7 && !xm_cheap) {
        for (int jz = -1; jz <= 2; jz++) {
            for (int jx = -1; jx <= 2; jx++) {
                vec2 j = h.cell + vec2(float(jx) - 0.5, float(jz) - 0.5);
                vec2 lk = leak(j, t, targets);
                if (lk.x <= 0.0) continue;
                vec3 lp = vec3(j.x, h.top - 0.9, j.y);
                vec3 dl = lp - p;
                float dist = length(dl);
                float att = max(1.0 - dist / LEAK_RANGE, 0.0);
                if (att <= 0.0) continue;
                vec3 l = dl / dist;
                float lnl = max(dot(n, l), 0.0);
                vec3 spec = fresnel(f0, max(dot(normalize(v + l), v), 0.0)) * ggx(n, v, l, xm_rough);
                col += (diff / PI + spec) * glow * lk.x * LEAK_LIGHT * att * att * lnl;
            }
        }
    }
    return col;
}

vec3 floor_glow(vec2 x, float t, vec3 glow, vec3 targets[3]) {
    float g = 0.0;
    vec2 c = floor(x) + 0.5;                    // the junction lattice is at half-integers
    for (int jz = -2; jz <= 2; jz++) {
        for (int jx = -2; jx <= 2; jx++) {
            vec2 j = c + vec2(float(jx), float(jz));
            vec2 lk = leak(j, t, targets);
            if (lk.x <= 0.0) continue;
            vec2 d = x - j;
            g += lk.x * exp(-dot(d, d) / (lk.y * lk.y));
        }
    }
    return glow * (g * 3.2 + 0.035);
}

// --- the distance: haze, a faint glow, dust ---------------------------------

float vnoise(vec3 x) {
    vec3 i = floor(x), f = fract(x);
    f = f * f * (3.0 - 2.0 * f);
    float a = hash2(i.xy + 37.0 * i.z), b = hash2(i.xy + vec2(1, 0) + 37.0 * i.z);
    float c = hash2(i.xy + vec2(0, 1) + 37.0 * i.z), d = hash2(i.xy + vec2(1, 1) + 37.0 * i.z);
    float e = hash2(i.xy + 37.0 * (i.z + 1.0)), g = hash2(i.xy + vec2(1, 0) + 37.0 * (i.z + 1.0));
    float k = hash2(i.xy + vec2(0, 1) + 37.0 * (i.z + 1.0)), m = hash2(i.xy + vec2(1, 1) + 37.0 * (i.z + 1.0));
    return mix(mix(mix(a, b, f.x), mix(c, d, f.x), f.y), mix(mix(e, g, f.x), mix(k, m, f.x), f.y), f.z);
}

float fbm(vec3 p) {
    float a = 0.5, s = 0.0;
    for (int i = 0; i < 4; i++) {
        s += a * vnoise(p);
        p = p * 2.03 + vec3(1.7, 9.2, 3.1);
        a *= 0.5;
    }
    return s;
}

vec3 sky(vec3 d, float t, vec3 fog, vec3 glow) {
    float h = d.y;
    vec3 top = fog * vec3(0.154, 0.14, 0.174);
    vec3 col = mix(fog, top, smoothstep(0.0, 0.55, h));
    col = mix(col, fog * 0.45, smoothstep(0.0, 0.4, -h));
    float band = exp(-h * h * 9.0);
    if (band > 0.02) {
        float n = fbm(d * vec3(2.2, 7.0, 2.2) + vec3(t * 0.012, 0.0, t * 0.008));
        col += fog * vec3(2.6, 2.0, 1.75) * smoothstep(0.42, 0.85, n) * band * 0.55;
        float aur = fbm(d * vec3(1.2, 3.0, 1.2) - vec3(0.0, t * 0.006, t * 0.01));
        col += glow * 0.07 * smoothstep(0.5, 0.8, aur) * band * (0.6 + 0.4 * sin(t * 0.05 + d.x * 2.0));
    }
    return col;
}

// Fine motes in the air between the camera and what it sees: a few layers of
// hashed cells along the ray, each holding at most one mote that rises and sways.
vec3 dust(vec3 ro, vec3 rd, float tmax, float t, float pxAng, vec3 glow) {
    vec3 sum = vec3(0.0, 0.0, 0.0);
    for (int i = 0; i < 6; i++) {
        float d = 1.6 + 2.2 * float(i);
        if (d > tmax) break;
        vec3 q = ro + rd * d;
        vec3 drift = vec3(0.6 * sin(t * 0.05 + float(i)), -0.05 * t, 0.6 * cos(t * 0.04 + float(i)));
        vec3 g = (q + drift) * 0.9;
        vec3 cell = floor(g);
        vec3 h = hash3(cell + float(i) * 17.0);
        if (h.x > 0.35) continue;
        vec3 mote = (cell + 0.2 + 0.6 * hash3(cell + 3.7)) / 0.9 - drift;
        if (mote.y < 1.2 || mote.y > 7.2) continue;
        vec3 w = mote - ro;
        float along = dot(w, rd);
        if (along <= 0.0 || along > tmax) continue;
        float off = length(w - rd * along) / along;          // angle off the ray
        float size = pxAng * (1.2 + 1.5 * h.y) + 0.004 / along;
        float a = exp(-off * off / (size * size));
        float tw = 0.55 + 0.45 * sin(t * (0.8 + h.z * 1.8) + h.y * 40.0);
        sum += mix(vec3(0.55, 0.68, 0.85), glow, 0.5) * a * 0.05 * tw * exp(-puikit_pow(FOG_D * along, 2.0));
    }
    return sum;
}


// The rounded edges sampled twice a pixel: a pixel within a pixel of an edge
// traces one more ray, from just short of the first one's hit and shaded
// without the leaks, and takes the mean (four samples cost twice the scene;
// this about a quarter more). The steps of a near-horizontal edge were the
// highlight alternating between the top's band and the side's.
bool xm_near_edge(vec3 p, Hit h, float r) {
    vec2 l = abs(p.xz - h.cell);
    if (h.n.y > 0.5) return max(l.x, l.y) > HALF_W - r;
    return h.top - p.y < r || (abs(h.n.x) > 0.5 ? l.y : l.x) > HALF_W - r;
}
vec3 xm_ray(Cam cam, vec3 rd, float t0, float t, float sw, vec3 glow, vec3 fog,
            vec3 targets[3], float pxAng, out Hit h) {
    h = trace(cam.ro, rd, t0, t, sw);
    vec3 col;
    if (h.kind == 1) {
        vec3 p = cam.ro + rd * h.t;
        vec3 xm_n = rounded_normal(p, h);
        float xm_bent = step(1e-4, 1.0 - dot(xm_n, h.n));
        float xm_dth = 1.5708 * h.t * pxAng / EDGE_R * xm_bent;
        xm_rough = sqrt(ROUGH * ROUGH + 3.00 * xm_dth * xm_dth);
        xm_envk = (0.15 + ROUGH) / (0.15 + xm_rough);
        col = shade_column(p, xm_n, rd, h, t, glow, targets);
    } else if (h.kind == 2) {
        vec3 p = cam.ro + rd * h.t;
        col = floor_glow(p.xz, t, glow, targets);
        col = mix(col, fog * 0.6, (1.0 - exp(-puikit_pow(FOG_D * h.t, 2.0))) * 0.85);
    } else {
        col = sky(rd, t, fog, glow);
    }
    if (h.kind == 1) col = mix(col, fog, 1.0 - exp(-puikit_pow(FOG_D * h.t, 2.0)));

    return col;
}
vec4 puikit_bg_fragment(vec4 pos) {
    float t = time;
    Cam cam; vec3 xm_t0, xm_t1, xm_t2; float xm_sw;
    xm_bread(cam, xm_t0, xm_t1, xm_t2, xm_sw);
    xm_lorigin = xm_torigin(cam.ro); xm_luse = true;
    vec2 uv = vec2(pos.x - 0.5 * resolution.x, 0.5 * resolution.y - pos.y) / resolution.y;
    vec3 rd = normalize(uv.x * cam.rt + uv.y * cam.up + cam.focal * cam.fw);
    float pxAng = 1.0 / (resolution.y * cam.focal);
    // Taken as linear, like every prototype colour (see ALBEDO): the theme's
    // backdrop #0a1626 is then exactly the prototype's fog.
    vec3 glow = ink.rgb;
    vec3 fog = backdrop.rgb;
    float sw = xm_sw;
    // The camera target at the start of each leak family's current slot.
    vec3 targets[3];
    targets[0] = xm_t0; targets[1] = xm_t1; targets[2] = xm_t2;

    Hit h;
    vec3 col = xm_ray(cam, rd, 0.0, t, sw, glow, fog, targets, pxAng, h);
    if (h.kind == 1 && xm_near_edge(cam.ro + rd * h.t, h, EDGE_R + 0.75 * h.t * pxAng)) {
        // Nearly parallel, they meet what this ray met: traced from just
        // short of it, not across the field again.
        float t0 = max(0.0, h.t - 1.5);
        // Half a pixel down and a quarter across: a near-horizontal edge's
        // step falls between it and the centre, a near-vertical one's too.
        vec2 u = uv + vec2(0.25, -0.5) / resolution.y;
        vec3 rk = normalize(u.x * cam.rt + u.y * cam.up + cam.focal * cam.fw);
        Hit hk;
        // Shaded without the leaks' light (sixteen lights a side face): an
        // edge is lit by the sky and the key.
        xm_cheap = true;
        col = 0.5 * (col + xm_ray(cam, rk, t0, t, sw, glow, fog, targets, pxAng, hk));
        xm_cheap = false;
    }
    col += dust(cam.ro, rd, h.t, t, pxAng, glow);
    // Linear HDR out: the lens blooms, tone-maps and caps it.
    return vec4(max(col * EXPOSURE, 0.0), 1.0);
}
"""



#: The passes ahead of the scene pass, and their targets: the frame's values
#: (camera, leak targets, swell), the column heights and the leaks of the
#: :data:`TOPS` x :data:`TOPS` cells round the camera. The scene pass reads
#: them at the slots its source names (``puikit_s0_xmbf`` ... ``puikit_s2_xmbl``).
TOPS = 128
_FRAME_TARGETS = (
    Target("xmbf", size=(13, 1)),       # 26 floats, two a texel
    Target("xmbt", size=(TOPS, TOPS)),
    Target("xmbl", size=(TOPS, TOPS)),
)
_FRAME_PASSES = (
    Pass("xm_bframe", "xmbf"),
    Pass("xm_btops", "xmbt", inputs=("xmbf",)),
    Pass("xm_bleaks", "xmbl", inputs=("xmbf",)),
)

#: The options in a render graph: parameters in a block at binding 11, so the
#: source is the same whatever a theme sets. The theme's colours come in the
#: graph's theme block (``xefm.background_graph.THEME_GLSL``).
_OPTIONS_GRAPH = """
// --- per-theme options (xefm.background_blocks.blocks_graph's parameters) ----
layout(std140, set = 0, binding = 11) uniform BlocksOptions {
    float LEAK_RATE;   // how often light leaks (1 = as tuned)
    float LEAK_POWER;  // how bright a leak gets
    float BOB;         // how far the columns rise and fall
    float CAM_SPEED;   // camera speed along its loop
    float EXPOSURE;
};
"""

#: The frame targets' names, at the bindings the scene's passes read them.
_GRAPH_INPUTS = {"xmbf": 1, "xmbt": 2, "xmbl": 3}

#: The lens: bloom carries the glow of the leaks and the edge highlights.
LENS = Look(bloom=0.9, threshold=0.55, vignette=0.12)


def _clamped(value, default: float, lo: float, hi: float) -> float:
    try:
        v = float(default if value is None else value)
    except (TypeError, ValueError):
        v = default
    return min(hi, max(lo, v))


def blocks_look(brightness=None) -> Look:
    """:data:`LENS` under a theme's ``brightness`` ceiling (0..1, default 0.5)."""
    return replace(LENS, level=_clamped(brightness, DEFAULT_BRIGHTNESS, 0.0, 1.0))


def _options(leaks, leak_strength, motion, camera, exposure) -> dict:
    return dict(leaks=_clamped(leaks, 1.0, 0.0, 3.0),
                leak_strength=_clamped(leak_strength, 1.0, 0.0, 3.0),
                motion=_clamped(motion, 1.0, 0.0, 2.0),
                camera=_clamped(camera, 1.0, 0.0, 3.0),
                # three.js's ACES divides the exposure by 0.6 before the curve
                # the lens uses; 0.95 there is 1.58 here.
                exposure=_clamped(exposure, 1.58, 0.1, 4.0))


def blocks_shader(leaks=None, leak_strength=None, motion=None, camera=None,
                  exposure=None, brightness=None) -> dict:
    """The ``Shader`` fields for the Blocks scene with a theme's options applied:
    ``leaks`` (how often light leaks, 0..3, 1 as tuned), ``leak_strength``
    (0..3), ``motion`` (how far the columns rise and fall, 0..2), ``camera``
    (camera speed, 0..3), ``exposure`` (0.1..4) and ``brightness`` (the
    picture's ceiling, 0..1, default 0.5). Bad values fall back to the defaults."""
    options = {k: repr(v) for k, v in
               _options(leaks, leak_strength, motion, camera, exposure).items()}
    return {
        **lens_shader(_OPTIONS.format(**options) + BLOCKS_BODY, blocks_look(brightness),
                      scene_inputs=("xmbf", "xmbt", "xmbl"),
                      scene_targets=_FRAME_TARGETS, scene_once=_FRAME_PASSES),
        "resolution_scale": RESOLUTION_SCALE,
        "pixel_density": PIXEL_DENSITY,
        "idle": "freeze",
    }


def blocks_graph(leaks=None, leak_strength=None, motion=None, camera=None,
                 exposure=None, brightness=None):
    """The Blocks scene with a theme's options applied, as a render graph
    (``Scene(graph=)``, every backend from one source): the passes of
    :func:`blocks_shader`, the frame targets read at :data:`_GRAPH_INPUTS`.
    The options are :func:`blocks_shader`'s; all but ``brightness`` (the lens
    table's) are the graph's parameters, with the theme's ``ink`` and
    ``backdrop``, so the source - and a shader bundle of it - is the same for
    every theme."""
    from puikit.gpu import graph as g

    from .background_graph import HDR, HDR_FALLBACK, Step, theme_graph_params
    from .background_lens import lens_graph

    o = _options(leaks, leak_strength, motion, camera, exposure)
    ranges = {"leaks": (0.0, 3.0), "leak_strength": (0.0, 3.0), "motion": (0.0, 2.0),
              "camera": (0.0, 3.0), "exposure": (0.1, 4.0)}
    params = tuple(g.Param(k, "float", o[k], min=lo, max=hi) for k, (lo, hi) in ranges.items())
    params += theme_graph_params(ink=(99, 214, 255), backdrop=(10, 22, 38))
    options = g.Block({"LEAK_RATE": g.param("leaks"), "LEAK_POWER": g.param("leak_strength"),
                       "BOB": g.param("motion"), "CAM_SPEED": g.param("camera"),
                       "EXPOSURE": g.param("exposure")})
    targets = tuple(g.Target(t.name, format=HDR, size=t.size, fallback=HDR_FALLBACK)
                    for t in _FRAME_TARGETS)
    b = _GRAPH_INPUTS
    steps = (Step("xm_bframe", "xmbf"),
             Step("xm_btops", "xmbt", {b["xmbf"]: "xmbf"}),
             Step("xm_bleaks", "xmbl", {b["xmbf"]: "xmbf"}))
    body = BLOCKS_BODY
    for i, name in enumerate(_GRAPH_INPUTS):
        decl = f"uniform sampler2D puikit_s{i}_{name};"
        assert decl in body, decl
        body = body.replace(decl, f"layout(set = 0, binding = {b[name]}) {decl}")
    return lens_graph(_OPTIONS_GRAPH + body, blocks_look(brightness),
                      scene_inputs={v: k for k, v in b.items()}, scene_targets=targets,
                      scene_steps=steps, label="Blocks", params=params,
                      shared={11: options}, theme=True)


def blocks_scene(leaks=None, leak_strength=None, motion=None, camera=None,
                 exposure=None, brightness=None) -> dict:
    """The ``Scene`` fields for the Blocks scene with a theme's options applied:
    :func:`blocks_graph`'s render graph, drawn at the scale :func:`blocks_shader`
    draws at and frozen when the app idles."""
    return {
        "graph": blocks_graph(leaks, leak_strength, motion, camera, exposure, brightness),
        "resolution_scale": RESOLUTION_SCALE,
        "pixel_density": PIXEL_DENSITY,
        "idle": "freeze",
    }
