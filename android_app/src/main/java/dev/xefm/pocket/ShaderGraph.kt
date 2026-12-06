package dev.xefm.pocket

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.opengl.GLES30
import android.opengl.GLUtils
import android.util.Log
import org.json.JSONArray
import org.json.JSONObject
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.concurrent.Executors

/**
 * A PuiKit background scene with passes and textures (the "graph" message):
 * PuiKit's Metal/Direct3D model on OpenGL ES 3 - the targets allocated, the
 * textures decoded, the once passes baked, then every frame the frame passes
 * run in order, the last one to the screen. Lives on the GL thread; built from
 * one message, dropped when another comes.
 *
 * Inputs bind by slot: a program's sampler uniform named `puikit_s<N>_...` is
 * unit N (PuiKit's GLSL_PASS_PRELUDE). Targets are linear, clamp-to-edge, no
 * mips; textures carry their own wrap and mip modes.
 */
class ShaderGraph(private val msg: JSONObject) {
    companion object {
        const val TAG = "ShaderGraph"
        private const val VERT = "#version 300 es\nin vec2 p;\nvoid main(){ gl_Position = vec4(p,0.0,1.0); }"
        private val decoder = Executors.newSingleThreadExecutor { r -> Thread(r, "bg-textures") }
        /** The largest texture side uploaded; a bigger image is decoded at half
         *  (or a quarter...) its size. */
        const val MAX_TEXTURE = 2048
    }

    private class Program(val id: Int, val loc: IntArray, val mesh: Boolean = false)

    private class Target(val scale: Float, val size: IntArray?, val half: Boolean,
                         val depth: Boolean = false) {
        var tex = 0
        var fbo = 0
        var rbo = 0
        var w = 0; var h = 0; var d = 1
        val is3d get() = size != null && size.size == 3
    }

    /** A pass; [vertices] > 0 with a mesh program draws geometry (PuiKit's
     *  Pass.vertex, @preview): that many vertices x [instances], blended by [blend]. */
    private class Step(val program: Int, val output: Int, val inputs: List<Pair<Boolean, Int>>,
                       val params: FloatArray, val vertices: Int = 3, val instances: Int = 1,
                       val primitive: String = "triangles", val blend: String = "replace",
                       val depth: Boolean = false, val clear: Boolean = false,
                       val name: String = "")

    private val programs = ArrayList<Program>()
    private val targets = ArrayList<Target>()
    private val once = ArrayList<Step>()
    private val frame = ArrayList<Step>()
    private val textures: IntArray
    private val textureSizes: Array<IntArray>
    @Volatile private var decoded: Array<Bitmap?>? = null
    private var texturesReady = false
    private var baked = false
    private var failed = false
    private var halfFloat = true
    private var drawW = 0; private var drawH = 0
    val backdrop: FloatArray = rgba(msg.optJSONArray("backdrop"))

    init {
        val n = msg.optJSONArray("textures")?.length() ?: 0
        textures = IntArray(n)
        textureSizes = Array(n) { intArrayOf(1, 1) }
        if (n > 0) {
            val specs = msg.getJSONArray("textures")
            decoder.execute {
                // Decoded off the GL thread: a 4096 x 2048 photograph takes a while.
                val out = arrayOfNulls<Bitmap>(n)
                for (i in 0 until n) {
                    val path = specs.getJSONObject(i).getString("path")
                    // At most MAX_TEXTURE wide or high, halved while decoding: the
                    // scene renders at most 1280 px across here, and Earth's two
                    // 4096 x 2048 maps took 86 MB of GPU memory with their mips.
                    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                    BitmapFactory.decodeFile(path, bounds)
                    var sample = 1
                    while (maxOf(bounds.outWidth, bounds.outHeight) / sample > MAX_TEXTURE) sample *= 2
                    val opts = BitmapFactory.Options().apply {
                        inPreferredConfig = Bitmap.Config.ARGB_8888; inScaled = false; inSampleSize = sample }
                    out[i] = BitmapFactory.decodeFile(path, opts)
                    if (out[i] == null) Log.w(TAG, "texture not decoded: $path")
                }
                decoded = out
            }
        }
    }

    private fun rgba(a: JSONArray?) = FloatArray(4) { i -> a?.optDouble(i, 1.0)?.toFloat() ?: 1f }

    /** Compile everything; false when the scene cannot run (logged). Needs the GL context. */
    fun build(): Boolean {
        val ext = GLES30.glGetString(GLES30.GL_EXTENSIONS) ?: ""
        halfFloat = "GL_EXT_color_buffer_half_float" in ext || "GL_EXT_color_buffer_float" in ext
        if (!halfFloat) Log.w(TAG, "no float render targets: the scene renders in 8 bits")
        val sources = msg.getJSONArray("programs")
        for (i in 0 until sources.length()) {
            val o = sources.get(i)
            val p = (if (o is JSONObject) link(o.getString("fragment"), o.getString("vertex"))
                     else link(o as String)) ?: run { failed = true; return false }
            programs += p
        }
        val ts = msg.getJSONArray("targets")
        for (i in 0 until ts.length()) {
            val t = ts.getJSONObject(i)
            val size = t.optJSONArray("size")?.let { a -> IntArray(a.length()) { a.getInt(it) } }
            targets += Target(t.optDouble("scale", 1.0).toFloat(), size, t.optString("format") != "rgba8",
                              t.optBoolean("depth", false))
        }
        fun steps(a: JSONArray, into: ArrayList<Step>) {
            for (i in 0 until a.length()) {
                val s = a.getJSONObject(i)
                val ins = s.getJSONArray("inputs")
                val refs = (0 until ins.length()).map { j ->
                    val r = ins.getJSONArray(j); (r.getString(0) == "texture") to r.getInt(1)
                }
                val pa = s.getJSONArray("params")
                into += Step(s.getInt("program"), if (s.isNull("output")) -1 else s.getInt("output"),
                             refs, FloatArray(4) { pa.optDouble(it, 0.0).toFloat() },
                             s.optInt("vertices", 3), s.optInt("instances", 1),
                             s.optString("primitive", "triangles"), s.optString("blend", "replace"),
                             s.optBoolean("depth", false), s.optBoolean("clear", false),
                             s.optString("entry", ""))
            }
        }
        steps(msg.getJSONArray("once"), once)
        steps(msg.getJSONArray("frame"), frame)
        return true
    }

    private fun compile(type: Int, src: String): Int {
        val s = GLES30.glCreateShader(type)
        GLES30.glShaderSource(s, src)
        GLES30.glCompileShader(s)
        val ok = IntArray(1)
        GLES30.glGetShaderiv(s, GLES30.GL_COMPILE_STATUS, ok, 0)
        if (ok[0] == 0) {
            Log.w(TAG, "pass did not compile: ${GLES30.glGetShaderInfoLog(s)}")
            GLES30.glDeleteShader(s)
            return 0
        }
        return s
    }

    private val uniformNames = arrayOf("resolution", "time", "opacity", "ink", "backdrop", "seed",
        "seed_prev", "seed_mix", "pixel_scale", "pass_params", "pass_target", "pass_inputs")

    private fun link(fragment: String, vertex: String? = null): Program? {
        val vs = compile(GLES30.GL_VERTEX_SHADER, vertex ?: VERT)
        val fs = compile(GLES30.GL_FRAGMENT_SHADER, fragment)
        if (vs == 0 || fs == 0) return null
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
            Log.w(TAG, "pass did not link: ${GLES30.glGetProgramInfoLog(p)}")
            GLES30.glDeleteProgram(p)
            return null
        }
        val loc = IntArray(uniformNames.size) { GLES30.glGetUniformLocation(p, uniformNames[it]) }
        // Samplers named puikit_s<N>_... take unit N.
        GLES30.glUseProgram(p)
        val count = IntArray(1)
        GLES30.glGetProgramiv(p, GLES30.GL_ACTIVE_UNIFORMS, count, 0)
        val size = IntArray(1); val type = IntArray(1)
        for (i in 0 until count[0]) {
            val name = GLES30.glGetActiveUniform(p, i, size, 0, type, 0)
            val m = Regex("^puikit_s(\\d)_").find(name) ?: continue
            GLES30.glUniform1i(GLES30.glGetUniformLocation(p, name), m.groupValues[1].toInt())
        }
        return Program(p, loc, vertex != null)
    }

    /** Textures decoded on the worker go to the GPU here, on the GL thread. */
    private fun uploadTextures(): Boolean {
        if (texturesReady) return true
        val bitmaps = decoded ?: return textures.isEmpty().also { texturesReady = it }
        val specs = msg.getJSONArray("textures")
        GLES30.glGenTextures(textures.size, textures, 0)
        for (i in textures.indices) {
            val spec = specs.getJSONObject(i)
            val bmp = bitmaps[i] ?: run { failed = true; return false }
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, textures[i])
            val srgb = spec.optBoolean("srgb")
            // RGBA bytes, top row first: the same mapping from v to rows as Metal and D3D.
            val buf = ByteBuffer.allocateDirect(bmp.byteCount).order(ByteOrder.nativeOrder())
            bmp.copyPixelsToBuffer(buf)
            buf.position(0)
            GLES30.glPixelStorei(GLES30.GL_UNPACK_ALIGNMENT, 1)
            GLES30.glTexImage2D(GLES30.GL_TEXTURE_2D, 0,
                if (srgb) GLES30.GL_SRGB8_ALPHA8 else GLES30.GL_RGBA8,
                bmp.width, bmp.height, 0, GLES30.GL_RGBA, GLES30.GL_UNSIGNED_BYTE, buf)
            textureSizes[i] = intArrayOf(bmp.width, bmp.height)
            val mips = spec.optBoolean("mipmaps", true)
            if (mips) GLES30.glGenerateMipmap(GLES30.GL_TEXTURE_2D)
            GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MIN_FILTER,
                if (mips) GLES30.GL_LINEAR_MIPMAP_LINEAR else GLES30.GL_LINEAR)
            GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MAG_FILTER, GLES30.GL_LINEAR)
            fun wrap(w: String) = if (w == "clamp") GLES30.GL_CLAMP_TO_EDGE else GLES30.GL_REPEAT
            GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_S, wrap(spec.optString("wrap_u", "repeat")))
            GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_T, wrap(spec.optString("wrap_v", "clamp")))
            bmp.recycle()
        }
        decoded = null
        texturesReady = true
        return true
    }

    /** (Re)allocate the targets for a drawable of w x h. */
    private fun allocate(w: Int, h: Int) {
        if (w == drawW && h == drawH) return
        drawW = w; drawH = h
        for (t in targets) {
            val nw: Int; val nh: Int; val nd: Int
            if (t.size != null) { nw = t.size[0]; nh = t.size[1]; nd = if (t.is3d) t.size[2] else 1 }
            else { nw = maxOf(1, (w * t.scale).toInt()); nh = maxOf(1, (h * t.scale).toInt()); nd = 1 }
            if (t.tex != 0 && t.w == nw && t.h == nh && t.d == nd) continue
            if (t.tex != 0) GLES30.glDeleteTextures(1, intArrayOf(t.tex), 0)
            if (t.fbo != 0) GLES30.glDeleteFramebuffers(1, intArrayOf(t.fbo), 0)
            if (t.rbo != 0) GLES30.glDeleteRenderbuffers(1, intArrayOf(t.rbo), 0)
            t.rbo = 0
            t.w = nw; t.h = nh; t.d = nd
            val ids = IntArray(1)
            GLES30.glGenTextures(1, ids, 0); t.tex = ids[0]
            GLES30.glGenFramebuffers(1, ids, 0); t.fbo = ids[0]
            val half = t.half && halfFloat
            val internal = if (half) GLES30.GL_RGBA16F else GLES30.GL_RGBA8
            val type = if (half) GLES30.GL_HALF_FLOAT else GLES30.GL_UNSIGNED_BYTE
            val kind = if (t.is3d) GLES30.GL_TEXTURE_3D else GLES30.GL_TEXTURE_2D
            GLES30.glBindTexture(kind, t.tex)
            if (t.is3d) GLES30.glTexImage3D(kind, 0, internal, nw, nh, nd, 0, GLES30.GL_RGBA, type, null)
            else GLES30.glTexImage2D(kind, 0, internal, nw, nh, 0, GLES30.GL_RGBA, type, null)
            GLES30.glTexParameteri(kind, GLES30.GL_TEXTURE_MIN_FILTER, GLES30.GL_LINEAR)
            GLES30.glTexParameteri(kind, GLES30.GL_TEXTURE_MAG_FILTER, GLES30.GL_LINEAR)
            GLES30.glTexParameteri(kind, GLES30.GL_TEXTURE_WRAP_S, GLES30.GL_CLAMP_TO_EDGE)
            GLES30.glTexParameteri(kind, GLES30.GL_TEXTURE_WRAP_T, GLES30.GL_CLAMP_TO_EDGE)
            if (t.is3d) GLES30.glTexParameteri(kind, GLES30.GL_TEXTURE_WRAP_R, GLES30.GL_CLAMP_TO_EDGE)
            if (!t.is3d) {
                GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, t.fbo)
                GLES30.glFramebufferTexture2D(GLES30.GL_FRAMEBUFFER, GLES30.GL_COLOR_ATTACHMENT0,
                                              GLES30.GL_TEXTURE_2D, t.tex, 0)
                if (t.depth) {
                    // A depth buffer for geometry passes (PuiKit's Target.depth, @preview).
                    val rb = IntArray(1)
                    GLES30.glGenRenderbuffers(1, rb, 0); t.rbo = rb[0]
                    GLES30.glBindRenderbuffer(GLES30.GL_RENDERBUFFER, t.rbo)
                    GLES30.glRenderbufferStorage(GLES30.GL_RENDERBUFFER, GLES30.GL_DEPTH_COMPONENT24, nw, nh)
                    GLES30.glFramebufferRenderbuffer(GLES30.GL_FRAMEBUFFER, GLES30.GL_DEPTH_ATTACHMENT,
                                                     GLES30.GL_RENDERBUFFER, t.rbo)
                    val st = GLES30.glCheckFramebufferStatus(GLES30.GL_FRAMEBUFFER)
                    val bits = IntArray(1)
                    GLES30.glGetFramebufferAttachmentParameteriv(GLES30.GL_FRAMEBUFFER,
                        GLES30.GL_DEPTH_ATTACHMENT, GLES30.GL_FRAMEBUFFER_ATTACHMENT_DEPTH_SIZE, bits, 0)
                    Log.w(TAG, "depth target ${nw}x$nh: status 0x${Integer.toHexString(st)}, " +
                          "${bits[0]} depth bits, error 0x${Integer.toHexString(GLES30.glGetError())}")
                }
            }
        }
        GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, 0)
    }

    /** What every pass gets. */
    class Uniforms(val time: Float, val opacity: Float, val ink: FloatArray, val seed: Float,
                   val seedPrev: Float, val seedMix: Float, val pixelScale: Float)

    /** Built and its textures up: a frame now is a frame of the scene. */
    fun ready(): Boolean = !failed && uploadTextures()

    /** The part of a drawable-sized target a frame draws (draw's fraction). */
    private var part = 1f
    private fun used(t: Target) = if (t.size != null) 1f else part

    /**
     * Draw one frame into the current surface (w x h). The backdrop until the
     * textures are up and the bake is done; nothing at all if the scene failed.
     * [fraction] draws only that bottom-left part (GL's origin) of the surface
     * and of the drawable-sized targets, as a smaller surface would be drawn
     * (PassUniforms.inputs[i].w is the fraction in use).
     */
    fun draw(w: Int, h: Int, u: Uniforms, vbo: Int, screen: Int = 0, fraction: Float = 1f) {
        this.screen = screen
        if (failed || !uploadTextures()) { clear(); return }
        allocate(w, h)
        if (!baked) {
            for (s in once) {
                val t = targets[s.output]
                for (z in 0 until t.d) run(s, w, h, u, vbo, z)
            }
            baked = true
        }
        part = fraction
        if (timePasses) {
            // Debug: each pass to its GPU end, logged as averages every few seconds.
            GLES30.glFinish()
            for ((i, s) in frame.withIndex()) {
                val t0 = System.nanoTime()
                run(s, w, h, u, vbo, 0)
                GLES30.glFinish()
                passMs[i] += (System.nanoTime() - t0) / 1e6
            }
            passFrames++
            val now = android.os.SystemClock.uptimeMillis()
            if (now - passSince > 3000 && passFrames > 0) {
                Log.w("PassTime", frame.indices.joinToString(" | ") { i ->
                    "${frame[i].name}:%.2f".format(passMs[i] / passFrames) })
                passMs.fill(0.0); passFrames = 0; passSince = now
            }
        } else {
            for (s in frame) run(s, w, h, u, vbo, 0)
        }
        part = 1f
    }

    /** Debug: time every frame pass (set by the scene layer when Perf is on and
     *  the experiment asks for it). */
    @Volatile var timePasses = false
    private val passMs by lazy { DoubleArray(frame.size) }
    private var passFrames = 0
    private var passSince = 0L

    /** Where the last pass draws: the window, or the post effect's input. */
    private var screen = 0

    private fun clear() {
        GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, screen)
        GLES30.glClearColor(0f, 0f, 0f, 0f)
        GLES30.glClear(GLES30.GL_COLOR_BUFFER_BIT)
    }

    private fun run(s: Step, w: Int, h: Int, u: Uniforms, vbo: Int, slice: Int) {
        val p = programs[s.program]
        val out = if (s.output >= 0) targets[s.output] else null
        val of = if (out != null) used(out) else part
        val ow = (out?.w ?: w) * of; val oh = (out?.h ?: h) * of; val od = out?.d ?: 1
        if (out == null) {
            GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, screen)
        } else {
            GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, out.fbo)
            if (out.is3d) GLES30.glFramebufferTextureLayer(GLES30.GL_FRAMEBUFFER,
                GLES30.GL_COLOR_ATTACHMENT0, out.tex, 0, slice)
        }
        GLES30.glViewport(0, 0, Math.ceil(ow.toDouble()).toInt(), Math.ceil(oh.toDouble()).toInt())
        if (s.clear) {
            GLES30.glClearColor(0f, 0f, 0f, 0f)
            GLES30.glClearDepthf(1f)
            GLES30.glDepthMask(true)
            GLES30.glClear(GLES30.GL_COLOR_BUFFER_BIT or GLES30.GL_DEPTH_BUFFER_BIT)
        }
        if (s.depth) {
            GLES30.glEnable(GLES30.GL_DEPTH_TEST)
            GLES30.glDepthFunc(GLES30.GL_LESS)
            GLES30.glDepthMask(true)
        }
        GLES30.glUseProgram(p.id)
        val l = p.loc
        if (l[0] >= 0) GLES30.glUniform2f(l[0], w * part, h * part)
        if (l[1] >= 0) GLES30.glUniform1f(l[1], u.time)
        if (l[2] >= 0) GLES30.glUniform1f(l[2], u.opacity)
        if (l[3] >= 0) GLES30.glUniform4fv(l[3], 1, u.ink, 0)
        if (l[4] >= 0) GLES30.glUniform4fv(l[4], 1, backdrop, 0)
        if (l[5] >= 0) GLES30.glUniform1f(l[5], u.seed)
        if (l[6] >= 0) GLES30.glUniform1f(l[6], u.seedPrev)
        if (l[7] >= 0) GLES30.glUniform1f(l[7], u.seedMix)
        if (l[8] >= 0) GLES30.glUniform1f(l[8], u.pixelScale)
        if (l[9] >= 0) GLES30.glUniform4fv(l[9], 1, s.params, 0)
        if (l[10] >= 0) GLES30.glUniform4f(l[10], ow, oh, od.toFloat(), slice.toFloat())
        val sizes = FloatArray(32)
        for ((i, ref) in s.inputs.withIndex()) {
            GLES30.glActiveTexture(GLES30.GL_TEXTURE0 + i)
            if (ref.first) {
                GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, textures[ref.second])
                sizes[i * 4] = textureSizes[ref.second][0].toFloat()
                sizes[i * 4 + 1] = textureSizes[ref.second][1].toFloat()
                sizes[i * 4 + 2] = 1f
                sizes[i * 4 + 3] = 1f
            } else {
                val t = targets[ref.second]
                GLES30.glBindTexture(if (t.is3d) GLES30.GL_TEXTURE_3D else GLES30.GL_TEXTURE_2D, t.tex)
                val f = used(t)
                sizes[i * 4] = t.w * f; sizes[i * 4 + 1] = t.h * f; sizes[i * 4 + 2] = t.d.toFloat()
                sizes[i * 4 + 3] = f
            }
        }
        if (l[11] >= 0) GLES30.glUniform4fv(l[11], 8, sizes, 0)
        if (p.mesh) {
            // Geometry from gl_VertexID / gl_InstanceID; no attributes.
            GLES30.glDisableVertexAttribArray(0)
            when (s.blend) {
                "over" -> { GLES30.glEnable(GLES30.GL_BLEND)
                    GLES30.glBlendFuncSeparate(GLES30.GL_ONE, GLES30.GL_ONE_MINUS_SRC_ALPHA, GLES30.GL_ZERO, GLES30.GL_ONE) }
                "add" -> { GLES30.glEnable(GLES30.GL_BLEND)
                    GLES30.glBlendFuncSeparate(GLES30.GL_ONE, GLES30.GL_ONE, GLES30.GL_ZERO, GLES30.GL_ONE) }
                "max" -> { GLES30.glEnable(GLES30.GL_BLEND)
                    GLES30.glBlendEquation(GLES30.GL_MAX) }
                "add_max" -> { GLES30.glEnable(GLES30.GL_BLEND)
                    GLES30.glBlendFuncSeparate(GLES30.GL_ONE, GLES30.GL_ONE, GLES30.GL_ONE, GLES30.GL_ONE)
                    GLES30.glBlendEquationSeparate(GLES30.GL_FUNC_ADD, GLES30.GL_MAX) }
            }
            val mode = when (s.primitive) {
                "triangle_strip" -> GLES30.GL_TRIANGLE_STRIP
                "lines" -> GLES30.GL_LINES
                "line_strip" -> GLES30.GL_LINE_STRIP
                "points" -> GLES30.GL_POINTS
                else -> GLES30.GL_TRIANGLES
            }
            GLES30.glDrawArraysInstanced(mode, 0, s.vertices, s.instances)
            GLES30.glDisable(GLES30.GL_BLEND)
            GLES30.glBlendEquation(GLES30.GL_FUNC_ADD)
        } else {
            GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, vbo)
            GLES30.glEnableVertexAttribArray(0)
            GLES30.glVertexAttribPointer(0, 2, GLES30.GL_FLOAT, false, 0, 0)
            GLES30.glDrawArrays(GLES30.GL_TRIANGLES, 0, 3)
        }
        if (s.depth) GLES30.glDisable(GLES30.GL_DEPTH_TEST)
        // Unbind the inputs, so the next pass may render into one of them.
        for (i in s.inputs.indices) {
            GLES30.glActiveTexture(GLES30.GL_TEXTURE0 + i)
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, 0)
            GLES30.glBindTexture(GLES30.GL_TEXTURE_3D, 0)
        }
        GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
    }

    /** Free what this scene holds on the GPU. */
    fun release() {
        for (p in programs) GLES30.glDeleteProgram(p.id)
        for (t in targets) {
            if (t.tex != 0) GLES30.glDeleteTextures(1, intArrayOf(t.tex), 0)
            if (t.fbo != 0) GLES30.glDeleteFramebuffers(1, intArrayOf(t.fbo), 0)
            if (t.rbo != 0) GLES30.glDeleteRenderbuffers(1, intArrayOf(t.rbo), 0)
        }
        if (texturesReady && textures.isNotEmpty()) GLES30.glDeleteTextures(textures.size, textures, 0)
        decoded?.forEach { it?.recycle() }
    }
}
