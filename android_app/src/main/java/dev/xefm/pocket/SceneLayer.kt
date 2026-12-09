package dev.xefm.pocket

import android.content.Context
import android.opengl.GLES30
import android.opengl.GLSurfaceView
import android.os.SystemClock
import android.util.Log
import android.view.Choreographer
import org.json.JSONArray
import org.json.JSONObject
import java.nio.ByteBuffer
import java.nio.ByteOrder
import javax.microedition.khronos.egl.EGLConfig
import javax.microedition.khronos.opengles.GL10

/**
 * What PuiKit draws behind and over the main window: a theme's shader
 * background (capability "background_shader")
 * ("post_effects"), drawn with OpenGL ES 3 into the main window's back layer
 * (a GLLayer: a SurfaceControl of our own under the PocketView's surface,
 * below its UI layer - xefm#1034).
 *
 * - **A background** is the scene's GLSL ES 3.00 program (the web backend's
 *   single-pass form), or for a scene with passes and textures a ShaderGraph,
 *   or for a Scene(graph=) (PuiKit's render graph, "rgraph") a RenderGraph.
 *   The PocketView then clears to transparent, so the scene shows wherever the
 *   UI paints no fill.
 * - **A post effect** is not drawn here any more: its colour is the UI's own
 *   (PocketView.colorEffect) and its scanlines, vignette and roll
 *   are laid over the window by the effect layer (EffectLayer).
 *
 * It rests as the desktop backends do (Shader.idle): after IDLE_S without input
 * a "freeze" scene coasts to a stop over RAMP_DOWN_S and holds its last frame, a
 * "fade" scene keeps its speed and dissolves into its backdrop over the same
 * span; input brings it back over RAMP_UP_S; the effect's roll stops
 * with it. Parked, nothing is drawn but a UI change. Reduced motion freezes and
 * never fades. Out of sight (onPause) nothing runs at all.
 *
 * The background renders at no more than MAX_PX_PER_DP pixels per dp unless the
 * scene names a density (Shader.pixel_density), and no faster than its
 * frame_rate, or DEFAULT_FPS. Without a post effect the surface itself is that
 * small (the hardware scaler stretches it); with one the surface is full size,
 * for crisp text, and only the background's texture is small.
 */
class SceneLayer(private val context: Context, private val name: String, z: Int,
                 private val transparent: Boolean) {
    companion object {
        const val TAG = "Background"
        const val IDLE_S = 15.0
        const val RAMP_DOWN_S = 40.0
        const val RAMP_UP_S = 15.0
        const val MAX_PX_PER_DP = 1.5f
        const val DEFAULT_FPS = 60.0
        const val SEED_BLEND_S = 6.0
        private const val VERT = "#version 300 es\nin vec2 p;\nvoid main(){ gl_Position = vec4(p,0.0,1.0); }"
        /** The drawn part of [partTex] stretched over the whole target. */
        private const val STRETCH = "#version 300 es\nprecision highp float;\n" +
            "uniform sampler2D part; uniform vec2 used; uniform vec2 edge; out vec4 o;\n" +
            "uniform vec2 size;\n" +
            "void main(){ vec2 uv = gl_FragCoord.xy / size * used;\n" +
            "  o = texture(part, min(uv, edge)); }"
    }

    /** What the next frame draws with: written on the main thread, read on the GL thread. */
    private class Frame(
        @Volatile var time: Float = 0f,
        @Volatile var presence: Float = 1f,
        @Volatile var seed: Float = 0f,
        @Volatile var seedPrev: Float = 0f,
        @Volatile var seedMix: Float = 1f,
    )

    private val renderer = SceneRenderer()
    private val frame = Frame()
    /** The layer it draws into: the window's back layer, under the UI (GLLayer). */
    private val layer = GLLayer(name, z, renderer, onFree = { renderer.free() })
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
    val showing get() = active

    // --- the background -------------------------------------------------------

    /** The "background" message: a scene to run, or none. */
    fun setShader(msg: JSONObject) {
        val kind = msg.optString("kind")
        if (kind != "shader" && kind != "graph" && kind != "rgraph") {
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
        else if (kind == "rgraph") renderer.rgraph(msg.getJSONObject("graph"), rgba(msg.optJSONArray("backdrop")))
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

    /** The "scene_params" message (Backend.set_scene_params): a render
     *  graph's new parameter targets, eased there; reduced motion jumps. */
    fun setParams(msg: JSONObject) {
        val values = msg.optJSONObject("values") ?: return
        val transition = if (msg.isNull("transition")) null else msg.optDouble("transition")
        renderer.params(values, transition, reducedMotion)
        // Parked, the tick wakes to draw the easing (and parks again once settled).
        if (showing && !running) start()
    }

    private fun rgba(a: JSONArray?): FloatArray =
        FloatArray(4) { i -> a?.optDouble(i, 1.0)?.toFloat() ?: 1f }

    fun holdAt(time: Double, seed: Double) {
        fixedTime = time
        fixedSeed = seed
    }

    private fun settle() {
        applySize(width, height)
        if (!active) stop()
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

    /** The layer's buffer is the scene's own size, stretched over the window
     *  by the compositor; none when nothing is shown. */
    private fun applySize(w: Int, h: Int) {
        if (w <= 0 || h <= 0) return
        val parent = hostControl ?: return
        if (!showing) { layer.detach(free = true); return }
        layer.attach(parent, maxOf(1, Math.round(w * bgScale)), maxOf(1, Math.round(h * bgScale)), w, h)
    }

    /** This scene's share of the GPU (the "budget" message). */
    fun setBudget(b: Double) {
        layer.queueEvent { renderer.cal.setBudget(b) }
        if (showing) noteInput()
        requestRender()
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
            // A render graph's parameters still easing keep it drawing.
            val parked = !active || (rate <= 0.0 && fade == fadeTarget && renderer.settled)
            // Due once the interval less half a tick has passed: the tick
            // nearest it draws, whichever side it falls. "At least the
            // interval" skipped every early tick: 40 frames a second of 60,
            // 22-25 of a scene's 30 (puikit's _frame_gate, xefm#1034).
            val interval = 1000.0 / frameRate
            if (parked || fade < 1.0 || renderer.scaleBusy
                    || now - lastDrawn >= interval - 0.5 * minOf(dt * 1000.0, interval)) {
                lastDrawn = now
                frame.time = (if (fixedTime >= 0) fixedTime else clock).toFloat()
                frame.presence = if (fixedTime >= 0) 1f else smooth(fade).toFloat()
                frame.seed = (if (fixedSeed >= 0) fixedSeed else seed).toFloat()
                frame.seedPrev = (if (fixedSeed >= 0) fixedSeed else seedPrev).toFloat()
                frame.seedMix = if (fixedSeed >= 0) 1f else smooth(seedMix).toFloat()
                requestRender()
            }
            if (parked) { running = false; if (active) reseedOwed = true }
            else Choreographer.getInstance().postFrameCallback(this)
        }
    }

    // --- the GL side ------------------------------------------------------------

    private inner class SceneRenderer : GLSurfaceView.Renderer {
        @Volatile var pixelScale = 1f
        /** Whether the scene may be rendered at a measured fraction of its scale
         *  (Shader.adaptive_scale); false renders it whole, unmeasured. */
        @Volatile var adaptive = true
        // How finely the scene renders here, measured (ScaleCalibration), and
        // what the compositor shows of the surface. GL thread, but for these.
        @Volatile var scaleBusy = false
        @Volatile var viewW = 0
        @Volatile var viewH = 0
        /** No render graph parameter is easing (RenderGraph.settled). */
        @Volatile var settled = true
        val cal = ScaleCalibration()
        private var sceneId = 0
        private var sizeSeen = ""
        private var sizeSince = 0.0
        private var shownPart = -1f
        private var shownOpacity = -1f
        @Volatile private var pending: Triple<String?, FloatArray?, FloatArray?>? = null
        @Volatile private var pendingGraph: JSONObject? = null
        @Volatile private var pendingRGraph: JSONObject? = null
        @Volatile private var clearPending = false
        private var prog = 0
        private var buf = 0
        // The part a frame draws at a fraction, stretched over the surface
        // here rather than by the compositor's crop: a crop is a transaction
        // the compositor applies at once, the frame reaches it a vsync or two
        // later, so while the fraction changed the picture jumped in scale.
        private var partFbo = 0
        private var partTex = 0
        private var partW = 0
        private var partH = 0
        private var stretch = 0
        private var ink = floatArrayOf(1f, 1f, 1f, 1f)
        private var backdrop = floatArrayOf(0f, 0f, 0f, 1f)
        private var w = 1
        private var h = 1
        private val loc = IntArray(7) { -1 }
        private var lastSource: String? = null
        private var graph: ShaderGraph? = null
        private var graphMsg: JSONObject? = null
        private var rgraph: RenderGraph? = null
        /** The render graph's message, its values the latest targets: built
         *  again from it when the context is lost. */
        private var rgraphMsg: JSONObject? = null
        fun program(source: String?, ink: FloatArray?, backdrop: FloatArray?) {
            pendingGraph = null
            pendingRGraph = null
            pending = Triple(source, ink, backdrop)
            requestRender()
        }

        /** A scene with passes and textures (ShaderGraph). */
        fun graph(msg: JSONObject, ink: FloatArray) {
            this.ink = ink
            pending = null
            pendingRGraph = null
            pendingGraph = msg
            requestRender()
        }

        /** A Scene(graph=): the wire graph (RenderGraph), over [backdrop]. */
        fun rgraph(wire: JSONObject, backdrop: FloatArray) {
            pending = null
            pendingGraph = null
            pendingBackdrop = backdrop
            pendingRGraph = wire
            requestRender()
        }
        @Volatile private var pendingBackdrop: FloatArray? = null

        /** New parameter targets for the render graph (GL thread). */
        fun params(values: JSONObject, transition: Double?, jump: Boolean) = layer.queueEvent {
            val waiting = pendingRGraph
            // Kept as the message's values: a graph built from it later starts there.
            (waiting ?: rgraphMsg)?.let { m ->
                val into = m.optJSONObject("values") ?: JSONObject().also { m.put("values", it) }
                for (k in values.keys()) into.put(k, values.get(k))
            }
            if (waiting == null) rgraph?.setParams(values, transition, jump)
            settled = rgraph?.settled ?: true
            requestRender()
        }

        /** No scene any more and the layer dropped: its program, its graph's
         *  textures and targets go now, not when a scene is set again. GL thread. */
        fun free() {
            graph?.release(); graph = null; graphMsg = null
            rgraph?.release(); rgraph = null; rgraphMsg = null; settled = true
            if (prog != 0) { GLES30.glDeleteProgram(prog); prog = 0 }
            if (buf != 0) { GLES30.glDeleteBuffers(1, intArrayOf(buf), 0); buf = 0 }
            freePart()
            if (stretch != 0) { GLES30.glDeleteProgram(stretch); stretch = 0 }
            lastSource = null
            // A scene set meanwhile (pending) is left for the next context.
        }

        fun clearScene() {
            pending = null; pendingGraph = null; pendingRGraph = null; clearPending = true
            requestRender()
        }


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
            prog = 0
            stretch = 0; partFbo = 0; partTex = 0; partW = 0; partH = 0
            lastSource?.let { pending = Triple(it, ink, backdrop) }
            graph = null
            graphMsg?.let { pendingGraph = it }
            rgraph = null
            rgraphMsg?.let { pendingRGraph = it }
        }

        override fun onSurfaceChanged(gl: GL10?, width: Int, height: Int) {
            w = width; h = height
        }

        override fun onDrawFrame(gl: GL10?) {
            takePending()
            val now = SystemClock.uptimeMillis() / 1000.0
            val bw = w
            val bh = h
            val hasBg = graph != null || rgraph != null || prog != 0
            // The scale: measured when the scene or the settled size is new.
            val key = "$sceneId:${bw}x$bh"
            if (key != sizeSeen) { sizeSeen = key; sizeSince = now }
            if (hasBg && now - sizeSince >= 0.3 && (graph?.ready() ?: true)
                    && (rgraph?.ready() ?: true)) {
                val newScene = cal.pending || (cal.key as String).substringBefore(':') != "$sceneId"
                cal.begin(key, newScene, now, adaptive)
            }
            val shown = hasBg && !cal.pending
            val f = cal.fraction(now).toFloat()
            val op = cal.opacity(now).toFloat()
            scaleBusy = cal.busy(now) || (hasBg && cal.pending)
            if (shown) timedDraw(0, bw, bh, f, now) else clearSurface()
            showPart(1f, op, bw, bh)
        }

        /** drawBackground at [f], timed to the GPU's end while measuring. */
        private fun timedDraw(fbo: Int, bw: Int, bh: Int, f: Float, now: Double) {
            if (!cal.measuring) {
                if (name == "background" && Perf.timeThisScene()) {
                    GLES30.glFinish()
                    val t0 = System.nanoTime()
                    drawBackground(fbo, bw, bh, f)
                    GLES30.glFinish()
                    Perf.scene((System.nanoTime() - t0) / 1e6, f, "${bw}x$bh")
                } else {
                    drawBackground(fbo, bw, bh, f)
                    if (name == "background") Perf.scene(-1.0, f, "${bw}x$bh")
                }
                return
            }
            GLES30.glFinish()
            val t0 = System.nanoTime()
            drawBackground(fbo, bw, bh, f)
            GLES30.glFinish()
            if (cal.record((System.nanoTime() - t0) / 1e6, frameRate, now, f.toDouble())) {
                val (a, b) = cal.model ?: (0.0 to 0.0)
                Log.d(TAG, "%s scale %.2f (%.1f + %.1f f^2 ms a frame, %.1f ms allowed)"
                    .format(name, cal.factor, a, b, cal.allowed))
            }
        }

        private fun clearSurface() {
            GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, 0)
            GLES30.glViewport(0, 0, w, h)
            GLES30.glClearColor(0f, 0f, 0f, 0f)
            GLES30.glClear(GLES30.GL_COLOR_BUFFER_BIT)
        }

        /**
         * The compositor shows the surface over the view at [op]. [f] is 1 now
         * that a fraction is stretched in GL (drawBackground): a crop here is
         * applied at once while the frame it belongs to lands a vsync or two
         * later, so the two disagreed whenever the fraction moved.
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
            if (clearPending || pendingGraph != null || pendingRGraph != null || pending != null) {
                sceneId += 1; cal.reset()
            }
            if (clearPending || pendingGraph != null || pending != null) {
                rgraph?.release(); rgraph = null; rgraphMsg = null; settled = true
            }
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
                // Debug: per-pass GPU times when files/.xefm/passtime exists.
                graph?.timePasses = Perf.enabled &&
                    java.io.File(context.filesDir, ".xefm/passtime").exists()
            }
            pendingRGraph?.let { wire ->
                pendingRGraph = null
                graph?.release(); graph = null; graphMsg = null
                if (prog != 0) { GLES30.glDeleteProgram(prog); prog = 0 }
                lastSource = null
                rgraph?.release()
                rgraphMsg = wire
                pendingBackdrop?.let { backdrop = it }
                rgraph = RenderGraph(wire, transparent).takeIf { it.build() }
                settled = rgraph?.settled ?: true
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

        /** The background into `fbo` (0: the surface) at bw x bh, or a clear;
         *  at a fraction [f] < 1 drawn into the part target and stretched. */
        private fun drawBackground(fbo: Int, bw: Int, bh: Int, f: Float = 1f) {
            if (f < 0.999f && ensurePart(bw, bh)) {
                drawScene(partFbo, bw, bh, f)
                stretchPart(fbo, bw, bh, f)
                return
            }
            drawScene(fbo, bw, bh, f)
        }

        private fun ensurePart(bw: Int, bh: Int): Boolean {
            if (stretch == 0) {
                stretch = link(VERT, STRETCH)
                if (stretch == 0) return false
            }
            if (partFbo != 0 && partW == bw && partH == bh) return true
            freePart()
            val ids = IntArray(1)
            GLES30.glGenTextures(1, ids, 0); partTex = ids[0]
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, partTex)
            GLES30.glTexImage2D(GLES30.GL_TEXTURE_2D, 0, GLES30.GL_RGBA8, bw, bh, 0,
                GLES30.GL_RGBA, GLES30.GL_UNSIGNED_BYTE, null)
            for ((k, v) in listOf(GLES30.GL_TEXTURE_MIN_FILTER to GLES30.GL_LINEAR,
                    GLES30.GL_TEXTURE_MAG_FILTER to GLES30.GL_LINEAR,
                    GLES30.GL_TEXTURE_WRAP_S to GLES30.GL_CLAMP_TO_EDGE,
                    GLES30.GL_TEXTURE_WRAP_T to GLES30.GL_CLAMP_TO_EDGE))
                GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, k, v)
            GLES30.glGenFramebuffers(1, ids, 0); partFbo = ids[0]
            GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, partFbo)
            GLES30.glFramebufferTexture2D(GLES30.GL_FRAMEBUFFER, GLES30.GL_COLOR_ATTACHMENT0,
                GLES30.GL_TEXTURE_2D, partTex, 0)
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, 0)
            partW = bw; partH = bh
            return true
        }

        private fun freePart() {
            if (partFbo != 0) GLES30.glDeleteFramebuffers(1, intArrayOf(partFbo), 0)
            if (partTex != 0) GLES30.glDeleteTextures(1, intArrayOf(partTex), 0)
            partFbo = 0; partTex = 0; partW = 0; partH = 0
        }

        private fun stretchPart(fbo: Int, bw: Int, bh: Int, f: Float) {
            GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, fbo)
            GLES30.glViewport(0, 0, bw, bh)
            GLES30.glDisable(GLES30.GL_BLEND)
            GLES30.glUseProgram(stretch)
            GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, partTex)
            GLES30.glUniform1i(GLES30.glGetUniformLocation(stretch, "part"), 0)
            GLES30.glUniform2f(GLES30.glGetUniformLocation(stretch, "size"), bw.toFloat(), bh.toFloat())
            GLES30.glUniform2f(GLES30.glGetUniformLocation(stretch, "used"), f, f)
            // Half a texel inside what the frame drew: past it is an older frame.
            val pw = Math.ceil((bw * f).toDouble()).toFloat(); val ph = Math.ceil((bh * f).toDouble()).toFloat()
            GLES30.glUniform2f(GLES30.glGetUniformLocation(stretch, "edge"),
                (pw - 0.5f) / bw, (ph - 0.5f) / bh)
            GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, buf)
            GLES30.glEnableVertexAttribArray(0)
            GLES30.glVertexAttribPointer(0, 2, GLES30.GL_FLOAT, false, 0, 0)
            GLES30.glDrawArrays(GLES30.GL_TRIANGLES, 0, 3)
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, 0)
        }

        private fun drawScene(fbo: Int, bw: Int, bh: Int, f: Float) {
            if (transparent) {
                // A foreground: nothing of the last frame stays - what the scene
                // leaves (alpha 0, or discarded) shows what is under it.
                GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, fbo)
                GLES30.glViewport(0, 0, bw, bh)
                GLES30.glClearColor(0f, 0f, 0f, 0f)
                GLES30.glClear(GLES30.GL_COLOR_BUFFER_BIT)
            }
            rgraph?.let { g ->
                g.draw(bw, bh, RenderGraph.Uniforms(frame.time, opacity * frame.presence, backdrop,
                    frame.seed, frame.seedPrev, frame.seedMix, pixelScale * f), fbo, f)
                settled = g.settled
                return
            }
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
