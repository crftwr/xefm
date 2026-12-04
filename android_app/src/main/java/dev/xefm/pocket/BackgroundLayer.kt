package dev.xefm.pocket

import android.content.Context
import android.graphics.Bitmap
import android.opengl.GLES30
import android.opengl.GLSurfaceView
import android.opengl.GLUtils
import android.os.SystemClock
import android.util.Log
import android.view.Choreographer
import org.json.JSONArray
import org.json.JSONObject
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.concurrent.atomic.AtomicReference
import javax.microedition.khronos.egl.EGLConfig
import javax.microedition.khronos.opengles.GL10

/**
 * What PuiKit draws behind and over the main window: a theme's shader
 * background (capability "background_shader") and its post effect
 * ("post_effects"), drawn with OpenGL ES 3 into the main window's back layer
 * (a GLLayer: a SurfaceControl of our own under the PocketView's surface,
 * below its UI layer - xefm#1034).
 *
 * - **A background** is the scene's GLSL ES 3.00 program (the web backend's
 *   single-pass form), or for a scene with passes and textures a ShaderGraph.
 *   The PocketView then clears to transparent, so the scene shows wherever the
 *   UI paints no fill.
 * - **A post effect** (the web client's CRT pass: bloom, scanlines, vignette,
 *   tint, glow, roll, flicker) needs the UI as a texture: the PocketView draws
 *   each frame into a bitmap (PocketView.capture) and shows nothing; here the
 *   background goes to an offscreen texture and the effect composites the two
 *   onto the surface.
 *
 * It rests as the desktop backends do (Shader.idle): after IDLE_S without input
 * a "freeze" scene coasts to a stop over RAMP_DOWN_S and holds its last frame, a
 * "fade" scene keeps its speed and dissolves into its backdrop over the same
 * span; input brings it back over RAMP_UP_S; the effect's roll and flicker stop
 * with it. Parked, nothing is drawn but a UI change. Reduced motion freezes and
 * never fades. Out of sight (onPause) nothing runs at all.
 *
 * The background renders at no more than MAX_PX_PER_DP pixels per dp unless the
 * scene names a density (Shader.pixel_density), and no faster than its
 * frame_rate, or DEFAULT_FPS. Without a post effect the surface itself is that
 * small (the hardware scaler stretches it); with one the surface is full size,
 * for crisp text, and only the background's texture is small.
 */
class BackgroundLayer(private val context: Context) {
    companion object {
        const val TAG = "Background"
        const val IDLE_S = 15.0
        const val RAMP_DOWN_S = 40.0
        const val RAMP_UP_S = 15.0
        const val MAX_PX_PER_DP = 1.5f
        const val DEFAULT_FPS = 60.0
        const val SEED_BLEND_S = 6.0
        private const val VERT = "#version 300 es\nin vec2 p;\nvoid main(){ gl_Position = vec4(p,0.0,1.0); }"
        // The web client's post effect (puikit/backends/web/client.js); only the UI's
        // texture is sampled flipped (a bitmap's top row is its first) and a missing
        // background is black (the UI frame is opaque without one).
        private const val FX_VERT = "#version 300 es\nin vec2 p; out vec2 vUV;" +
            "void main(){ vUV = p*0.5+0.5; gl_Position = vec4(p,0.0,1.0); }"
        private const val FX_FRAG = """#version 300 es
precision highp float;
uniform sampler2D uUI;
uniform sampler2D uBg;
uniform vec2 uRes;
uniform float uTime;
uniform vec3 uTint;
uniform float uHasTint, uHasBg;
uniform vec2 uBgPart;
uniform float uBgOpacity;
uniform float uBloom, uScanline, uVignette, uGlow, uFlicker, uRoll;
in vec2 vUV;
out vec4 outColor;
const vec3 LUMA = vec3(0.299, 0.587, 0.114);
vec3 frameAt(vec2 uv) {
  vec4 ui = texture(uUI, vec2(uv.x, 1.0 - uv.y));
  vec3 bg = uHasBg > 0.5 ? texture(uBg, uv * uBgPart).rgb * uBgOpacity : vec3(0.0);
  return mix(bg, ui.rgb, ui.a);
}
void main() {
  vec2 uv = vUV;
  vec3 col = frameAt(uv);
  if (uBloom > 0.0) {
    vec3 b = vec3(0.0);
    vec2 px = 1.0 / uRes;
    for (int i = 0; i < 8; i++) {
      float a = float(i) / 8.0 * 6.2831853;
      vec2 o = vec2(cos(a), sin(a));
      b += max(frameAt(uv + o * px * 3.0) - 0.55, 0.0);
      b += max(frameAt(uv + o * px * 6.0) - 0.55, 0.0);
    }
    col += uBloom * b * 0.35;
  }
  col *= 1.0 + uGlow * 0.35;
  if (uHasTint > 0.5) { float l = dot(col, LUMA); col = uTint * l * 1.15; }
  float scan = 0.5 + 0.5 * cos(uv.y * uRes.y * 3.14159 * 0.5);
  col *= 1.0 - uScanline * scan * 0.65;
  float d = distance(uv, vec2(0.5));
  col *= 1.0 - uVignette * smoothstep(0.35, 0.9, d);
  if (uRoll > 0.0) {
    float bandY = fract(uTime * 0.09);
    float band = smoothstep(0.06, 0.0, abs(uv.y - bandY));
    float noise = 0.5 + 0.5 * sin(uv.x * uRes.x * 0.7 + uTime * 60.0);
    col += uRoll * band * 0.6 * noise;
  }
  col *= 1.0 - uFlicker * 0.08 * (0.5 + 0.5 * sin(uTime * 47.0));
  outColor = vec4(col, 1.0);
}"""
    }

    /** What the next frame draws with: written on the main thread, read on the GL thread. */
    private class Frame(
        @Volatile var time: Float = 0f,
        @Volatile var presence: Float = 1f,
        @Volatile var seed: Float = 0f,
        @Volatile var seedPrev: Float = 0f,
        @Volatile var seedMix: Float = 1f,
        @Volatile var effectTime: Float = 0f,
    )

    /** The post effect's settings (the "posteffect" message). */
    private class Effect(val tint: FloatArray?, val bloom: Float, val scanline: Float,
                         val vignette: Float, val glow: Float, val flicker: Float, val roll: Float) {
        val moves get() = flicker > 0f || roll > 0f
        /** Anything to composite (drop_shadow alone is drawn with the text). */
        val composites get() = tint != null || bloom > 0f || scanline > 0f || vignette > 0f ||
            glow > 0f || moves
    }

    private val renderer = SceneRenderer()
    private val frame = Frame()
    /** The layer it draws into: the window's back layer, under the UI (GLLayer). */
    private val layer = GLLayer("background", PocketView.BG_LAYER, renderer)
    private fun requestRender() = layer.requestRender()
    // The host (the main window's PocketView): its surface parents the layer.
    private var hostControl: android.view.SurfaceControl? = null
    private var width = 0
    private var height = 0

    // Background settings (main thread).
    private var speed = 1.0
    @Volatile private var opacity = 1.0f
    private var fades = false
    private var reducedMotion = false
    private var frameRate = DEFAULT_FPS
    @Volatile private var bgScale = 1f
    private var active = false

    // Post effect (main thread; the renderer reads `effect`).
    @Volatile private var effect: Effect? = null
    private var effectClock = 0.0
    /** Called with the PocketView's frames while an effect runs; null without one. */
    var onCaptureWanted: ((Boolean) -> Unit)? = null

    // Rest state (main thread), the desktop backends' rate / fade ramps.
    private var rate = 1.0
    private var fade = 1.0
    private var clock = 0.0
    private var lastTick = 0L
    private var lastInput = SystemClock.uptimeMillis()
    private var lastDrawn = 0L
    private var running = false

    // The scene's seed (PuiKit's SceneSeed): a fresh composition when set, and a
    // new one blended in over SEED_BLEND_S when the app is used again after parking.
    private var seed = 0.0
    private var seedPrev = 0.0
    private var seedMix = 1.0
    private var reseedOwed = false
    private val random = java.util.Random()

    // Testing: `--ef bg_time T --ef bg_seed S` holds the scene at one frame, to
    // compare it with the desktop's render of the same time and seed.
    private var fixedTime = -1.0
    private var fixedSeed = -1.0


    /** Whether anything is drawn here (else the view can be hidden). */
    val showing get() = active || effect != null

    // --- the background -------------------------------------------------------

    /** The "background" message: a scene to run, or none. */
    fun setShader(msg: JSONObject) {
        val kind = msg.optString("kind")
        if (kind != "shader" && kind != "graph") {
            active = false
            renderer.clearScene()
            settle()
            return
        }
        speed = msg.optDouble("speed", 1.0)
        opacity = msg.optDouble("opacity", 1.0).toFloat()
        fades = msg.optString("idle") == "fade"
        reducedMotion = msg.optBoolean("reduced_motion")
        frameRate = msg.optDouble("frame_rate", 0.0).takeIf { it > 0 } ?: DEFAULT_FPS
        renderer.adaptive = msg.optBoolean("adaptive_scale", true)
        val density = context.resources.displayMetrics.density
        val asked = msg.optDouble("pixel_density", 0.0).toFloat()
        bgScale = if (asked > 0) (asked / density).coerceIn(0.1f, 1f)
            else minOf(msg.optDouble("resolution_scale", 1.0).toFloat().coerceIn(0.1f, 1f),
                       MAX_PX_PER_DP / density)
        renderer.pixelScale = density * bgScale
        val ink = rgba(msg.optJSONArray("ink"))
        if (kind == "graph") renderer.graph(msg, ink)
        else renderer.program(msg.getString("source"), ink, rgba(msg.optJSONArray("backdrop")))
        seed = random.nextInt(65536).toDouble()
        seedPrev = seed
        seedMix = 1.0
        reseedOwed = false
        clock = 0.0
        rate = 1.0
        fade = 1.0
        active = true
        settle()
        noteInput()
    }

    private fun rgba(a: JSONArray?): FloatArray =
        FloatArray(4) { i -> a?.optDouble(i, 1.0)?.toFloat() ?: 1f }

    fun holdAt(time: Double, seed: Double) {
        fixedTime = time
        fixedSeed = seed
    }

    // --- the post effect ----------------------------------------------------

    /** The "posteffect" message: an effect over the main window, or none. Its
     *  drop_shadow is returned for the PocketView to draw with the text. */
    fun setEffect(msg: JSONObject): Float {
        val e = if (!msg.optBoolean("on")) null else Effect(
            msg.optJSONArray("tint")?.let { t -> FloatArray(3) { (t.optDouble(it, 0.0) / 255.0).toFloat() } },
            msg.optDouble("bloom", 0.0).toFloat(), msg.optDouble("scanline", 0.0).toFloat(),
            msg.optDouble("vignette", 0.0).toFloat(), msg.optDouble("glow", 0.0).toFloat(),
            msg.optDouble("flicker", 0.0).toFloat(), msg.optDouble("roll", 0.0).toFloat())
        effect = e?.takeIf { it.composites }
        effectClock = 0.0
        onCaptureWanted?.invoke(effect != null)
        settle()
        noteInput()
        requestRender()
        return if (msg.optBoolean("on")) msg.optDouble("drop_shadow", 0.0).toFloat() else 0f
    }

    /** A frame of the main window while an effect runs (PocketView.capture). */
    fun uiFrame(bitmap: Bitmap) {
        renderer.ui(bitmap)
        requestRender()
    }

    /** The surface's size follows what is drawn: full for an effect's crisp UI,
     *  the background's own size without one. */
    private fun settle() {
        applySize(width, height)
        if (!active && effect == null) stop()
    }

    // --- input, size, lifecycle ------------------------------------------------

    /** Input on any of the app's windows: the scene wakes (or keeps going). */
    fun noteInput() {
        lastInput = SystemClock.uptimeMillis()
        if (showing && !running) start()
    }

    /** The host's surface and size (the main window's PocketView), or none
     *  (paused): the layer goes under it, or away. Main thread. */
    fun host(parent: android.view.SurfaceControl?, w: Int, h: Int) {
        hostControl = parent
        width = w; height = h
        renderer.viewW = w; renderer.viewH = h
        if (parent == null) { layer.detach(); stop(); return }
        applySize(w, h)
        if (showing) noteInput()
    }

    /** The layer's buffer follows what is drawn: full size for an effect's
     *  crisp UI, the background's own size without one; none when nothing
     *  is shown. */
    private fun applySize(w: Int, h: Int) {
        if (w <= 0 || h <= 0) return
        val parent = hostControl ?: return
        if (!showing) { layer.detach(); return }
        val scale = if (effect != null) 1f else bgScale
        renderer.bgFraction = if (effect != null) bgScale else 1f
        layer.attach(parent, maxOf(1, Math.round(w * scale)), maxOf(1, Math.round(h * scale)), w, h)
    }

    fun onPause() = stop()

    fun onResume() { if (showing) noteInput() }

    private fun start() {
        running = true
        lastTick = SystemClock.uptimeMillis()
        Choreographer.getInstance().postFrameCallback(tick)
    }

    private fun stop() {
        running = false
        Choreographer.getInstance().removeFrameCallback(tick)
    }

    private fun approach(current: Double, target: Double, dt: Double): Double {
        val span = if (target > current) RAMP_UP_S else RAMP_DOWN_S
        val step = dt / span
        return if (target > current) minOf(target, current + step) else maxOf(target, current - step)
    }

    private fun smooth(t: Double): Double { val c = t.coerceIn(0.0, 1.0); return c * c * (3 - 2 * c) }

    private val tick = object : Choreographer.FrameCallback {
        override fun doFrame(frameTimeNanos: Long) {
            if (!running) return
            val now = SystemClock.uptimeMillis()
            val dt = ((now - lastTick) / 1000.0).coerceIn(0.0, 0.25)
            lastTick = now
            val used = (now - lastInput) / 1000.0 < IDLE_S
            val dissolves = fades && !reducedMotion
            val fadeTarget = if (dissolves && !used) 0.0 else 1.0
            fade = approach(fade, fadeTarget, dt)
            rate = if (dissolves) (if (fade > 0.0) 1.0 else 0.0)
                   else approach(rate, if (used && !reducedMotion) 1.0 else 0.0, dt)
            clock += dt * smooth(rate) * speed
            if (reseedOwed && used && !reducedMotion) {
                seedPrev = seed; seedMix = 0.0
                seed = random.nextInt(65536).toDouble()
                reseedOwed = false
            }
            if (seedMix < 1.0) seedMix = minOf(1.0, seedMix + dt / SEED_BLEND_S)
            val fx = effect
            val fxMoves = fx != null && fx.moves && used && !reducedMotion
            if (fxMoves) effectClock += dt
            val bgParked = !active || (rate <= 0.0 && fade == fadeTarget)
            val parked = bgParked && !fxMoves
            // Due once the interval less half a tick has passed: the tick
            // nearest it draws, whichever side it falls. "At least the
            // interval" skipped every early tick: 40 frames a second of 60,
            // 22-25 of a scene's 30 (puikit's _frame_gate, xefm#1034).
            val interval = 1000.0 / frameRate
            if (parked || fade < 1.0 || fxMoves || renderer.scaleBusy
                    || now - lastDrawn >= interval - 0.5 * minOf(dt * 1000.0, interval)) {
                lastDrawn = now
                frame.time = (if (fixedTime >= 0) fixedTime else clock).toFloat()
                frame.presence = if (fixedTime >= 0) 1f else smooth(fade).toFloat()
                frame.seed = (if (fixedSeed >= 0) fixedSeed else seed).toFloat()
                frame.seedPrev = (if (fixedSeed >= 0) fixedSeed else seedPrev).toFloat()
                frame.seedMix = if (fixedSeed >= 0) 1f else smooth(seedMix).toFloat()
                frame.effectTime = effectClock.toFloat()
                requestRender()
            }
            if (parked) { running = false; if (active) reseedOwed = true }
            else Choreographer.getInstance().postFrameCallback(this)
        }
    }

    // --- the GL side ------------------------------------------------------------

    private inner class SceneRenderer : GLSurfaceView.Renderer {
        @Volatile var pixelScale = 1f
        /** The background's size as a fraction of the surface (below 1 under an effect). */
        @Volatile var bgFraction = 1f
        /** Whether the scene may be rendered at a measured fraction of its scale
         *  (Shader.adaptive_scale); false renders it whole, unmeasured. */
        @Volatile var adaptive = true
        // How finely the scene renders here, measured (ScaleCalibration), and
        // what the compositor shows of the surface. GL thread, but for these.
        @Volatile var scaleBusy = false
        @Volatile var viewW = 0
        @Volatile var viewH = 0
        private val cal = ScaleCalibration()
        private var sceneId = 0
        private var sizeSeen = ""
        private var sizeSince = 0.0
        private var shownPart = -1f
        private var shownOpacity = -1f
        private var bgPart = 1f
        private var bgOpacity = 1f
        @Volatile private var pending: Triple<String?, FloatArray?, FloatArray?>? = null
        @Volatile private var pendingGraph: JSONObject? = null
        @Volatile private var clearPending = false
        private val uiPending = AtomicReference<Bitmap?>(null)
        private var prog = 0
        private var buf = 0
        private var ink = floatArrayOf(1f, 1f, 1f, 1f)
        private var backdrop = floatArrayOf(0f, 0f, 0f, 1f)
        private var w = 1
        private var h = 1
        private val loc = IntArray(7) { -1 }
        private var lastSource: String? = null
        private var graph: ShaderGraph? = null
        private var graphMsg: JSONObject? = null
        // The effect's program, the UI's texture, the background's offscreen target.
        private var fxProg = 0
        private val fxLoc = HashMap<String, Int>()
        private var uiTex = 0
        private var bgTex = 0
        private var bgFbo = 0
        private var bgW = 0
        private var bgH = 0

        fun program(source: String?, ink: FloatArray?, backdrop: FloatArray?) {
            pendingGraph = null
            pending = Triple(source, ink, backdrop)
            requestRender()
        }

        /** A scene with passes and textures (ShaderGraph). */
        fun graph(msg: JSONObject, ink: FloatArray) {
            this.ink = ink
            pending = null
            pendingGraph = msg
            requestRender()
        }

        fun clearScene() {
            pending = null; pendingGraph = null; clearPending = true
            requestRender()
        }

        fun ui(bitmap: Bitmap) { uiPending.set(bitmap) }

        override fun onSurfaceCreated(gl: GL10?, config: EGLConfig?) {
            val tri = floatArrayOf(-1f, -1f, 3f, -1f, -1f, 3f)
            val data = ByteBuffer.allocateDirect(tri.size * 4).order(ByteOrder.nativeOrder()).asFloatBuffer().put(tri)
            data.position(0)
            val ids = IntArray(1)
            GLES30.glGenBuffers(1, ids, 0)
            buf = ids[0]
            GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, buf)
            GLES30.glBufferData(GLES30.GL_ARRAY_BUFFER, tri.size * 4, data, GLES30.GL_STATIC_DRAW)
            // A new context: everything is built again from what was last set.
            prog = 0; fxProg = 0; uiTex = 0; bgTex = 0; bgFbo = 0; bgW = 0; bgH = 0
            lastSource?.let { pending = Triple(it, ink, backdrop) }
            graph = null
            graphMsg?.let { pendingGraph = it }
        }

        override fun onSurfaceChanged(gl: GL10?, width: Int, height: Int) {
            w = width; h = height
        }

        override fun onDrawFrame(gl: GL10?) {
            takePending()
            val now = SystemClock.uptimeMillis() / 1000.0
            val fx = effect
            val bw = if (fx == null) w else maxOf(1, Math.round(w * bgFraction))
            val bh = if (fx == null) h else maxOf(1, Math.round(h * bgFraction))
            val hasBg = graph != null || prog != 0
            // The scale: measured when the scene or the settled size is new.
            val key = "$sceneId:${bw}x$bh"
            if (key != sizeSeen) { sizeSeen = key; sizeSince = now }
            if (hasBg && now - sizeSince >= 0.3 && (graph?.ready() ?: true)) {
                val newScene = cal.pending || (cal.key as String).substringBefore(':') != "$sceneId"
                cal.begin(key, newScene, now, adaptive)
            }
            val shown = hasBg && !cal.pending
            val f = cal.fraction(now).toFloat()
            val op = cal.opacity(now).toFloat()
            scaleBusy = cal.busy(now) || (hasBg && cal.pending)
            if (fx == null) {
                if (shown) timedDraw(0, bw, bh, f, now) else clearSurface()
                showPart(if (shown) f else 1f, op, bw, bh)
                return
            }
            // Under an effect: the background into its texture, then the effect,
            // which samples the part drawn; the surface is shown whole.
            if (shown) {
                ensureBgTarget(bw, bh)
                timedDraw(bgFbo, bw, bh, f, now)
            }
            bgPart = f; bgOpacity = op
            drawEffect(fx, shown)
            showPart(1f, 1f, w, h)
        }

        /** drawBackground at [f], timed to the GPU's end while measuring. */
        private fun timedDraw(fbo: Int, bw: Int, bh: Int, f: Float, now: Double) {
            if (!cal.measuring) { drawBackground(fbo, bw, bh, f); return }
            GLES30.glFinish()
            val t0 = System.nanoTime()
            drawBackground(fbo, bw, bh, f)
            GLES30.glFinish()
            if (cal.record((System.nanoTime() - t0) / 1e6, frameRate, now, f.toDouble())) {
                val (a, b) = cal.model ?: (0.0 to 0.0)
                Log.i(TAG, "background scale %.2f (%.1f + %.1f f^2 ms a frame, %.1f ms allowed)"
                    .format(cal.factor, a, b, cal.allowed))
            }
        }

        private fun clearSurface() {
            GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, 0)
            GLES30.glViewport(0, 0, w, h)
            GLES30.glClearColor(0f, 0f, 0f, 0f)
            GLES30.glClear(GLES30.GL_COLOR_BUFFER_BIT)
        }

        /**
         * The compositor shows the surface's bottom-left part a frame of [f]
         * draws, stretched over the view (1 px in from its far edges, past
         * which the frame did not draw), at [op]: one transaction, put with
         * the frame being drawn where the platform can (Android 14), so the
         * two land together.
         */
        private fun showPart(f: Float, op: Float, bw: Int, bh: Int) {
            val vw = viewW; val vh = viewH
            if (vw <= 0 || vh <= 0 || bw <= 0 || bh <= 0) return
            if (f >= 1f && op >= 1f && shownPart >= 1f && shownOpacity >= 1f) return
            val lw = minOf(bw, Math.ceil((bw * f).toDouble()).toInt())
            val lh = minOf(bh, Math.ceil((bh * f).toDouble()).toInt())
            val inset = if (f < 1f) 1 else 0
            layer.show(android.graphics.Rect(0, bh - lh + inset, maxOf(1, lw - inset), bh),
                       android.graphics.Rect(0, 0, vw, vh), op)
            shownPart = f; shownOpacity = op
        }

        private fun takePending() {
            if (clearPending || pendingGraph != null || pending != null) { sceneId += 1; cal.reset() }
            if (clearPending) {
                clearPending = false
                graph?.release(); graph = null; graphMsg = null
                if (prog != 0) { GLES30.glDeleteProgram(prog); prog = 0 }
                lastSource = null
            }
            pendingGraph?.let { msg ->
                pendingGraph = null
                graph?.release()
                if (prog != 0) { GLES30.glDeleteProgram(prog); prog = 0 }
                lastSource = null
                graphMsg = msg
                graph = ShaderGraph(msg).takeIf { it.build() }
            }
            pending?.let { (source, i, b) ->
                pending = null
                if (prog != 0) { GLES30.glDeleteProgram(prog); prog = 0 }
                graph?.release(); graph = null; graphMsg = null
                lastSource = source
                if (i != null) ink = i
                if (b != null) backdrop = b
                if (source != null) prog = build(source)
            }
        }

        /** The background into `fbo` (0: the surface) at bw x bh, or a clear. */
        private fun drawBackground(fbo: Int, bw: Int, bh: Int, f: Float = 1f) {
            graph?.let { g ->
                g.draw(bw, bh, ShaderGraph.Uniforms(frame.time, opacity * frame.presence, ink,
                    frame.seed, frame.seedPrev, frame.seedMix, pixelScale * f), buf, fbo, f)
                return
            }
            GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, fbo)
            // Only the bottom-left part (ScaleCalibration's fraction).
            GLES30.glViewport(0, 0, Math.ceil((bw * f).toDouble()).toInt(), Math.ceil((bh * f).toDouble()).toInt())
            if (prog == 0) {
                GLES30.glClearColor(0f, 0f, 0f, 0f)
                GLES30.glClear(GLES30.GL_COLOR_BUFFER_BIT)
                return
            }
            GLES30.glUseProgram(prog)
            GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, buf)
            GLES30.glEnableVertexAttribArray(loc[0])
            GLES30.glVertexAttribPointer(loc[0], 2, GLES30.GL_FLOAT, false, 0, 0)
            if (loc[1] >= 0) GLES30.glUniform2f(loc[1], bw * f, bh * f)
            if (loc[2] >= 0) GLES30.glUniform1f(loc[2], frame.time)
            if (loc[3] >= 0) GLES30.glUniform1f(loc[3], opacity * frame.presence)
            if (loc[4] >= 0) GLES30.glUniform4fv(loc[4], 1, ink, 0)
            if (loc[5] >= 0) GLES30.glUniform4fv(loc[5], 1, backdrop, 0)
            if (loc[6] >= 0) GLES30.glUniform1f(loc[6], pixelScale * f)
            GLES30.glDrawArrays(GLES30.GL_TRIANGLES, 0, 3)
        }

        private fun texture(): Int {
            val ids = IntArray(1)
            GLES30.glGenTextures(1, ids, 0)
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, ids[0])
            GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MIN_FILTER, GLES30.GL_LINEAR)
            GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MAG_FILTER, GLES30.GL_LINEAR)
            GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_S, GLES30.GL_CLAMP_TO_EDGE)
            GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_T, GLES30.GL_CLAMP_TO_EDGE)
            return ids[0]
        }

        private fun ensureBgTarget(bw: Int, bh: Int) {
            if (bgTex != 0 && bw == bgW && bh == bgH) return
            if (bgTex != 0) GLES30.glDeleteTextures(1, intArrayOf(bgTex), 0)
            if (bgFbo != 0) GLES30.glDeleteFramebuffers(1, intArrayOf(bgFbo), 0)
            bgTex = texture()
            GLES30.glTexImage2D(GLES30.GL_TEXTURE_2D, 0, GLES30.GL_RGBA8, bw, bh, 0,
                                GLES30.GL_RGBA, GLES30.GL_UNSIGNED_BYTE, null)
            val ids = IntArray(1)
            GLES30.glGenFramebuffers(1, ids, 0); bgFbo = ids[0]
            GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, bgFbo)
            GLES30.glFramebufferTexture2D(GLES30.GL_FRAMEBUFFER, GLES30.GL_COLOR_ATTACHMENT0,
                                          GLES30.GL_TEXTURE_2D, bgTex, 0)
            GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, 0)
            bgW = bw; bgH = bh
        }

        private fun drawEffect(fx: Effect, hasBg: Boolean) {
            if (fxProg == 0) {
                fxProg = link(FX_VERT, FX_FRAG)
                if (fxProg == 0) { drawBackground(0, w, h); return }
                for (u in listOf("uUI", "uBg", "uBgPart", "uBgOpacity", "uRes", "uTime", "uTint", "uHasTint", "uHasBg",
                                 "uBloom", "uScanline", "uVignette", "uGlow", "uFlicker", "uRoll"))
                    fxLoc[u] = GLES30.glGetUniformLocation(fxProg, u)
            }
            if (uiTex == 0) {
                uiTex = texture()
                GLES30.glTexImage2D(GLES30.GL_TEXTURE_2D, 0, GLES30.GL_RGBA8, 1, 1, 0,
                                    GLES30.GL_RGBA, GLES30.GL_UNSIGNED_BYTE, null)
            }
            uiPending.getAndSet(null)?.let { bmp ->
                if (!bmp.isRecycled) {
                    GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, uiTex)
                    GLUtils.texImage2D(GLES30.GL_TEXTURE_2D, 0, bmp, 0)
                }
            }
            GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, 0)
            GLES30.glViewport(0, 0, w, h)
            GLES30.glUseProgram(fxProg)
            GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, buf)
            GLES30.glEnableVertexAttribArray(0)
            GLES30.glVertexAttribPointer(0, 2, GLES30.GL_FLOAT, false, 0, 0)
            GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, uiTex)
            GLES30.glUniform1i(fxLoc["uUI"]!!, 0)
            GLES30.glActiveTexture(GLES30.GL_TEXTURE1)
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, if (hasBg) bgTex else uiTex)
            GLES30.glUniform1i(fxLoc["uBg"]!!, 1)
            GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
            GLES30.glUniform2f(fxLoc["uRes"]!!, w.toFloat(), h.toFloat())
            GLES30.glUniform1f(fxLoc["uTime"]!!, frame.effectTime)
            val tint = fx.tint
            GLES30.glUniform3fv(fxLoc["uTint"]!!, 1, tint ?: floatArrayOf(0f, 0f, 0f), 0)
            GLES30.glUniform1f(fxLoc["uHasTint"]!!, if (tint != null) 1f else 0f)
            GLES30.glUniform1f(fxLoc["uHasBg"]!!, if (hasBg) 1f else 0f)
            GLES30.glUniform2f(fxLoc["uBgPart"]!!, bgPart, bgPart)
            GLES30.glUniform1f(fxLoc["uBgOpacity"]!!, bgOpacity)
            GLES30.glUniform1f(fxLoc["uBloom"]!!, fx.bloom)
            GLES30.glUniform1f(fxLoc["uScanline"]!!, fx.scanline)
            GLES30.glUniform1f(fxLoc["uVignette"]!!, fx.vignette)
            GLES30.glUniform1f(fxLoc["uGlow"]!!, fx.glow)
            GLES30.glUniform1f(fxLoc["uFlicker"]!!, fx.flicker)
            GLES30.glUniform1f(fxLoc["uRoll"]!!, fx.roll)
            GLES30.glDrawArrays(GLES30.GL_TRIANGLES, 0, 3)
        }

        private fun compile(type: Int, src: String): Int {
            val s = GLES30.glCreateShader(type)
            GLES30.glShaderSource(s, src)
            GLES30.glCompileShader(s)
            val ok = IntArray(1)
            GLES30.glGetShaderiv(s, GLES30.GL_COMPILE_STATUS, ok, 0)
            if (ok[0] == 0) {
                Log.w(TAG, "shader did not compile: ${GLES30.glGetShaderInfoLog(s)}")
                GLES30.glDeleteShader(s)
                return 0
            }
            return s
        }

        private fun link(vert: String, fragment: String): Int {
            val vs = compile(GLES30.GL_VERTEX_SHADER, vert)
            val fs = compile(GLES30.GL_FRAGMENT_SHADER, fragment)
            if (vs == 0 || fs == 0) return 0
            val p = GLES30.glCreateProgram()
            GLES30.glAttachShader(p, vs)
            GLES30.glAttachShader(p, fs)
            GLES30.glBindAttribLocation(p, 0, "p")
            GLES30.glLinkProgram(p)
            GLES30.glDeleteShader(vs)
            GLES30.glDeleteShader(fs)
            val ok = IntArray(1)
            GLES30.glGetProgramiv(p, GLES30.GL_LINK_STATUS, ok, 0)
            if (ok[0] == 0) {
                Log.w(TAG, "shader did not link: ${GLES30.glGetProgramInfoLog(p)}")
                GLES30.glDeleteProgram(p)
                return 0
            }
            return p
        }

        /** The scene's program, or 0: a broken scene leaves the bare backdrop. */
        private fun build(fragment: String): Int {
            val p = link(VERT, fragment)
            if (p == 0) return 0
            loc[0] = 0
            listOf("resolution", "time", "opacity", "ink", "backdrop", "pixel_scale")
                .forEachIndexed { i, name -> loc[i + 1] = GLES30.glGetUniformLocation(p, name) }
            return p
        }
    }
}
