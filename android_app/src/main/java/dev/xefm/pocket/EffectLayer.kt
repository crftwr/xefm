package dev.xefm.pocket

import android.opengl.GLES30
import android.opengl.GLSurfaceView
import android.os.SystemClock
import android.util.Log
import android.view.Choreographer
import android.view.SurfaceControl
import java.nio.ByteBuffer
import java.nio.ByteOrder
import javax.microedition.khronos.egl.EGLConfig
import javax.microedition.khronos.opengles.GL10

/**
 * The parts of a post effect laid over the main window (xefm#1034): its
 * scanlines, vignette, flicker and roll, drawn into the window's effect layer
 * (a GLLayer over the UI layer and under a foreground), full size so the lines
 * stay crisp. The UI's pixels are never read or drawn again for it: a
 * darkening is black at the share it darkens (premultiplied, the layer scales
 * what is under it), a brightening colour at alpha 0 (it adds). The
 * effect's colour - tint, glow, bloom - is the UI's own (PocketView.colorEffect).
 *
 * The web client's pass, split: what it multiplied the frame by and what it
 * added. Roll and flicker move only while the app is used, and stop with the
 * background when it parks; reduced motion drops them (PuiKit sends none).
 */
class EffectLayer {
    companion object {
        const val TAG = "EffectLayer"
        private const val VERT = "#version 300 es\nin vec2 p; out vec2 vUV;" +
            "void main(){ vUV = p*0.5+0.5; gl_Position = vec4(p,0.0,1.0); }"
        private const val FRAG = """#version 300 es
precision highp float;
uniform vec2 uRes;
uniform float uTime;
uniform float uScanline, uVignette, uFlicker, uRoll;
in vec2 vUV;
out vec4 outColor;
void main() {
  vec2 uv = vUV;
  float keep = 1.0;
  float scan = 0.5 + 0.5 * cos(uv.y * uRes.y * 3.14159 * 0.5);
  keep *= 1.0 - uScanline * scan * 0.65;
  float d = distance(uv, vec2(0.5));
  keep *= 1.0 - uVignette * smoothstep(0.35, 0.9, d);
  keep *= 1.0 - uFlicker * 0.08 * (0.5 + 0.5 * sin(uTime * 47.0));
  vec3 add = vec3(0.0);
  if (uRoll > 0.0) {
    float bandY = fract(uTime * 0.09);
    float band = smoothstep(0.06, 0.0, abs(uv.y - bandY));
    float noise = 0.5 + 0.5 * sin(uv.x * uRes.x * 0.7 + uTime * 60.0);
    add = vec3(uRoll * band * 0.6 * noise);
  }
  // Premultiplied over what is under it: dst * keep + add.
  outColor = vec4(add, 1.0 - keep);
}"""
        const val IDLE_S = 15.0
    }

    private class Parts(val scanline: Float, val vignette: Float, val flicker: Float, val roll: Float) {
        val moves get() = flicker > 0f || roll > 0f
        val any get() = scanline > 0f || vignette > 0f || moves
    }

    private val renderer = Renderer()
    private val layer = GLLayer("effect", PocketView.FX_LAYER, renderer)
    @Volatile private var parts: Parts? = null
    @Volatile private var time = 0f
    private var clock = 0.0
    private var lastTick = 0L
    private var lastInput = SystemClock.uptimeMillis()
    private var running = false
    private var hostControl: SurfaceControl? = null
    private var width = 0
    private var height = 0

    /** The "posteffect" message's overlaid parts (the rest is the UI's). */
    fun set(scanline: Float, vignette: Float, flicker: Float, roll: Float) {
        val p = Parts(scanline, vignette, flicker, roll)
        parts = p.takeIf { it.any }
        clock = 0.0; time = 0f
        attach()
        layer.requestRender()
        noteInput()
    }

    fun host(parent: SurfaceControl?, w: Int, h: Int) {
        hostControl = parent; width = w; height = h
        if (parent == null) { layer.detach(); stop(); return }
        attach()
    }

    private fun attach() {
        val parent = hostControl ?: return
        if (parts == null || width <= 0 || height <= 0) { layer.detach(free = parts == null); stop(); return }
        layer.attach(parent, width, height, width, height)
    }

    fun noteInput() {
        lastInput = SystemClock.uptimeMillis()
        if (parts?.moves == true && !running) start()
    }

    fun onPause() = stop()

    private fun start() {
        running = true
        lastTick = SystemClock.uptimeMillis()
        Choreographer.getInstance().postFrameCallback(tick)
    }

    private fun stop() {
        running = false
        Choreographer.getInstance().removeFrameCallback(tick)
    }

    private val tick = object : Choreographer.FrameCallback {
        override fun doFrame(frameTimeNanos: Long) {
            if (!running) return
            val now = SystemClock.uptimeMillis()
            val dt = ((now - lastTick) / 1000.0).coerceIn(0.0, 0.25)
            lastTick = now
            val used = (now - lastInput) / 1000.0 < IDLE_S
            if (parts?.moves != true || !used) { running = false; return }
            clock += dt
            time = clock.toFloat()
            layer.requestRender()
            Choreographer.getInstance().postFrameCallback(this)
        }
    }

    private inner class Renderer : GLSurfaceView.Renderer {
        private var prog = 0
        private var buf = 0
        private var w = 1
        private var h = 1
        private val loc = HashMap<String, Int>()

        override fun onSurfaceCreated(gl: GL10?, config: EGLConfig?) {
            val tri = floatArrayOf(-1f, -1f, 3f, -1f, -1f, 3f)
            val data = ByteBuffer.allocateDirect(tri.size * 4).order(ByteOrder.nativeOrder()).asFloatBuffer().put(tri)
            data.position(0)
            val ids = IntArray(1)
            GLES30.glGenBuffers(1, ids, 0)
            buf = ids[0]
            GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, buf)
            GLES30.glBufferData(GLES30.GL_ARRAY_BUFFER, tri.size * 4, data, GLES30.GL_STATIC_DRAW)
            prog = link()
            for (u in listOf("uRes", "uTime", "uScanline", "uVignette", "uFlicker", "uRoll"))
                loc[u] = GLES30.glGetUniformLocation(prog, u)
        }

        override fun onSurfaceChanged(gl: GL10?, width: Int, height: Int) { w = width; h = height }

        override fun onDrawFrame(gl: GL10?) {
            GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, 0)
            GLES30.glViewport(0, 0, w, h)
            GLES30.glClearColor(0f, 0f, 0f, 0f)
            GLES30.glClear(GLES30.GL_COLOR_BUFFER_BIT)
            val p = parts ?: return
            if (prog == 0) return
            GLES30.glUseProgram(prog)
            GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, buf)
            GLES30.glEnableVertexAttribArray(0)
            GLES30.glVertexAttribPointer(0, 2, GLES30.GL_FLOAT, false, 0, 0)
            GLES30.glUniform2f(loc["uRes"]!!, w.toFloat(), h.toFloat())
            GLES30.glUniform1f(loc["uTime"]!!, time)
            GLES30.glUniform1f(loc["uScanline"]!!, p.scanline)
            GLES30.glUniform1f(loc["uVignette"]!!, p.vignette)
            GLES30.glUniform1f(loc["uFlicker"]!!, p.flicker)
            GLES30.glUniform1f(loc["uRoll"]!!, p.roll)
            GLES30.glDrawArrays(GLES30.GL_TRIANGLES, 0, 3)
        }

        private fun compile(type: Int, src: String): Int {
            val s = GLES30.glCreateShader(type)
            GLES30.glShaderSource(s, src)
            GLES30.glCompileShader(s)
            val ok = IntArray(1)
            GLES30.glGetShaderiv(s, GLES30.GL_COMPILE_STATUS, ok, 0)
            if (ok[0] == 0) { Log.w(TAG, "effect did not compile: ${GLES30.glGetShaderInfoLog(s)}"); return 0 }
            return s
        }

        private fun link(): Int {
            val vs = compile(GLES30.GL_VERTEX_SHADER, VERT)
            val fs = compile(GLES30.GL_FRAGMENT_SHADER, FRAG)
            if (vs == 0 || fs == 0) return 0
            val p = GLES30.glCreateProgram()
            GLES30.glAttachShader(p, vs); GLES30.glAttachShader(p, fs)
            GLES30.glBindAttribLocation(p, 0, "p")
            GLES30.glLinkProgram(p)
            GLES30.glDeleteShader(vs); GLES30.glDeleteShader(fs)
            val ok = IntArray(1)
            GLES30.glGetProgramiv(p, GLES30.GL_LINK_STATUS, ok, 0)
            if (ok[0] == 0) {
                Log.w(TAG, "effect did not link: ${GLES30.glGetProgramInfoLog(p)}")
                GLES30.glDeleteProgram(p)
                return 0
            }
            return p
        }
    }
}
