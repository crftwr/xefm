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
 * PuiKit's shader background (capability "background_shader") behind the main
 * window: the scene's GLSL ES 3.00 program - the one the web backend ships - on
 * an OpenGL ES 3 surface under the PocketView, which then leaves its own
 * background unpainted so the scene shows wherever the UI paints no fill.
 *
 * It rests as the desktop backends do (Shader.idle): after IDLE_S without input
 * a "freeze" scene coasts to a stop over RAMP_DOWN_S and holds its last frame, a
 * "fade" scene keeps its speed and dissolves into its backdrop over the same
 * span; input brings it back over RAMP_UP_S. Parked, nothing is drawn. Reduced
 * motion freezes and never fades. Out of sight (onPause) nothing runs at all.
 *
 * Cost is per pixel and per frame, so on a handheld: rendered at no more than
 * MAX_PX_PER_DP pixels per dp unless the scene asks for a density
 * (Shader.pixel_density) - the hardware scaler stretches it for free - and no
 * faster than the scene's frame_rate, or DEFAULT_FPS when it names none.
 */
class BackgroundView(context: Context) : GLSurfaceView(context) {
    companion object {
        const val TAG = "Background"
        const val IDLE_S = 15.0
        const val RAMP_DOWN_S = 40.0
        const val RAMP_UP_S = 15.0
        const val MAX_PX_PER_DP = 1.5f
        const val DEFAULT_FPS = 60.0
        private const val VERT = "#version 300 es\nin vec2 p;\nvoid main(){ gl_Position = vec4(p,0.0,1.0); }"
    }

    /** What the next frame draws with: written on the main thread, read on the GL thread. */
    private class Frame(
        @Volatile var time: Float = 0f,
        @Volatile var presence: Float = 1f,
    )

    private val renderer = SceneRenderer()
    private val frame = Frame()

    // Scene settings (main thread).
    private var speed = 1.0
    @Volatile private var opacity = 1.0f
    private var fades = false
    private var reducedMotion = false
    private var frameRate = DEFAULT_FPS
    private var renderScale = 1f

    // Rest state (main thread), the desktop backends' rate / fade ramps.
    private var rate = 1.0
    private var fade = 1.0
    private var clock = 0.0
    private var lastTick = 0L
    private var lastInput = SystemClock.uptimeMillis()
    private var lastDrawn = 0L
    private var running = false
    private var active = false

    init {
        setEGLContextClientVersion(3)
        preserveEGLContextOnPause = true
        setRenderer(renderer)
        renderMode = RENDERMODE_WHEN_DIRTY
    }

    /** The "background" message: a shader to run, or none. */
    fun setShader(msg: JSONObject) {
        if (msg.optString("kind") != "shader") {
            active = false
            stop()
            renderer.program(null, null, null)
            return
        }
        speed = msg.optDouble("speed", 1.0)
        opacity = msg.optDouble("opacity", 1.0).toFloat()
        fades = msg.optString("idle") == "fade"
        reducedMotion = msg.optBoolean("reduced_motion")
        frameRate = msg.optDouble("frame_rate", 0.0).takeIf { it > 0 } ?: DEFAULT_FPS
        val density = resources.displayMetrics.density
        val asked = msg.optDouble("pixel_density", 0.0).toFloat()
        renderScale = if (asked > 0) (asked / density).coerceIn(0.1f, 1f)
            else minOf(msg.optDouble("resolution_scale", 1.0).toFloat().coerceIn(0.1f, 1f),
                       MAX_PX_PER_DP / density)
        renderer.pixelScale = density * renderScale
        renderer.program(msg.getString("source"), rgba(msg.optJSONArray("ink")),
                         rgba(msg.optJSONArray("backdrop")))
        clock = 0.0
        rate = 1.0
        fade = 1.0
        active = true
        applySize(width, height)
        noteInput()
    }

    private fun rgba(a: JSONArray?): FloatArray =
        FloatArray(4) { i -> a?.optDouble(i, 1.0)?.toFloat() ?: 1f }

    /** Input on any of the app's windows: the scene wakes (or keeps going). */
    fun noteInput() {
        lastInput = SystemClock.uptimeMillis()
        if (active && !running) start()
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        applySize(w, h)
    }

    /** Render below the view's size: the surface's hardware scaler stretches it. */
    private fun applySize(w: Int, h: Int) {
        if (w <= 0 || h <= 0) return
        holder.setFixedSize(maxOf(1, Math.round(w * renderScale)), maxOf(1, Math.round(h * renderScale)))
    }

    override fun onPause() {
        stop()
        super.onPause()
    }

    override fun onResume() {
        super.onResume()
        if (active) noteInput()
    }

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
            val parked = rate <= 0.0 && fade == fadeTarget
            // A frame the scene's rate allows, and always the settled last one.
            if (parked || fade < 1.0 || now - lastDrawn >= 1000.0 / frameRate) {
                lastDrawn = now
                frame.time = clock.toFloat()
                frame.presence = smooth(fade).toFloat()
                requestRender()
            }
            if (parked) running = false
            else Choreographer.getInstance().postFrameCallback(this)
        }
    }

    private inner class SceneRenderer : Renderer {
        @Volatile var pixelScale = 1f
        @Volatile private var pending: Triple<String?, FloatArray?, FloatArray?>? = null
        private var prog = 0
        private var buf = 0
        private var ink = floatArrayOf(1f, 1f, 1f, 1f)
        private var backdrop = floatArrayOf(0f, 0f, 0f, 1f)
        private var w = 1
        private var h = 1
        private val loc = IntArray(7) { -1 }

        fun program(source: String?, ink: FloatArray?, backdrop: FloatArray?) {
            pending = Triple(source, ink, backdrop)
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
            prog = 0   // a new context: the program is built again from the last source
            lastSource?.let { pending = Triple(it, ink, backdrop) }
        }

        private var lastSource: String? = null

        override fun onSurfaceChanged(gl: GL10?, width: Int, height: Int) {
            w = width; h = height
            GLES30.glViewport(0, 0, width, height)
        }

        override fun onDrawFrame(gl: GL10?) {
            pending?.let { (source, i, b) ->
                pending = null
                if (prog != 0) { GLES30.glDeleteProgram(prog); prog = 0 }
                lastSource = source
                if (i != null) ink = i
                if (b != null) backdrop = b
                if (source != null) prog = build(source)
            }
            if (prog == 0) {
                GLES30.glClearColor(0f, 0f, 0f, 0f)
                GLES30.glClear(GLES30.GL_COLOR_BUFFER_BIT)
                return
            }
            GLES30.glUseProgram(prog)
            GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, buf)
            GLES30.glEnableVertexAttribArray(loc[0])
            GLES30.glVertexAttribPointer(loc[0], 2, GLES30.GL_FLOAT, false, 0, 0)
            if (loc[1] >= 0) GLES30.glUniform2f(loc[1], w.toFloat(), h.toFloat())
            if (loc[2] >= 0) GLES30.glUniform1f(loc[2], frame.time)
            if (loc[3] >= 0) GLES30.glUniform1f(loc[3], opacity * frame.presence)
            if (loc[4] >= 0) GLES30.glUniform4fv(loc[4], 1, ink, 0)
            if (loc[5] >= 0) GLES30.glUniform4fv(loc[5], 1, backdrop, 0)
            if (loc[6] >= 0) GLES30.glUniform1f(loc[6], pixelScale)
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

        /** The scene's program, or 0: a broken scene leaves the bare backdrop. */
        private fun build(fragment: String): Int {
            val vs = compile(GLES30.GL_VERTEX_SHADER, VERT)
            val fs = compile(GLES30.GL_FRAGMENT_SHADER, fragment)
            if (vs == 0 || fs == 0) return 0
            val p = GLES30.glCreateProgram()
            GLES30.glAttachShader(p, vs)
            GLES30.glAttachShader(p, fs)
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
            loc[0] = GLES30.glGetAttribLocation(p, "p")
            listOf("resolution", "time", "opacity", "ink", "backdrop", "pixel_scale")
                .forEachIndexed { i, name -> loc[i + 1] = GLES30.glGetUniformLocation(p, name) }
            return p
        }
    }
}
