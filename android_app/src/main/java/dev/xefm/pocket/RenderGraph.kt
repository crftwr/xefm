package dev.xefm.pocket

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.opengl.GLES30
import android.os.SystemClock
import android.util.Base64
import android.util.Log
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.concurrent.Executors
import kotlin.math.exp
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.roundToInt

/**
 * A PuiKit Scene(graph=) (puikit.gpu.graph, layer 2), the "rgraph" message:
 * the graph as data (puikit/gpu/_wire.py) run on OpenGL ES 3 - the web
 * client's makeRenderGraph (puikit/backends/web/client.js), ported. Each
 * pipeline's stages are already GLSL ES 3.00; blocks and samplers bind by
 * name; each uniform block's constants come packed, with where its built-ins
 * and parameters go. Every pass renders into a texture, the screen pass into
 * one of the frame's size; a composite pass then draws that frame into the
 * surface's bottom-left w x h, upside down (the stages negate y, so rows land
 * as on Metal and Direct3D: row 0 at the top), times the opacity, over the
 * backdrop as a background, premultiplied as a foreground. Parameters ease
 * here (setParams), as ParamState does in Python.
 *
 * Lives on the GL thread; built from one message, dropped when another
 * comes. Files (images, buffers, raw images) are read on a worker; until they
 * are all in, a frame is a clear.
 */
class RenderGraph(msg: JSONObject, private val transparent: Boolean) {
    companion object {
        const val TAG = "RenderGraph"
        private val loader = Executors.newSingleThreadExecutor { r -> Thread(r, "graph-files") }
        /** The largest image side uploaded; a bigger image is decoded at half
         *  (or a quarter...) its size, as ShaderGraph does. */
        const val MAX_TEXTURE = 2048
        private const val INVALID_INDEX = -1

        /** [internal format, format, type, float bits (0: none)]. */
        private val FORMATS = mapOf(
            "rgba8unorm" to intArrayOf(GLES30.GL_RGBA8, GLES30.GL_RGBA, GLES30.GL_UNSIGNED_BYTE, 0),
            "bgra8unorm" to intArrayOf(GLES30.GL_RGBA8, GLES30.GL_RGBA, GLES30.GL_UNSIGNED_BYTE, 0),
            "rgba8unorm-srgb" to intArrayOf(GLES30.GL_SRGB8_ALPHA8, GLES30.GL_RGBA, GLES30.GL_UNSIGNED_BYTE, 0),
            "bgra8unorm-srgb" to intArrayOf(GLES30.GL_SRGB8_ALPHA8, GLES30.GL_RGBA, GLES30.GL_UNSIGNED_BYTE, 0),
            "r8unorm" to intArrayOf(GLES30.GL_R8, GLES30.GL_RED, GLES30.GL_UNSIGNED_BYTE, 0),
            "rg8unorm" to intArrayOf(GLES30.GL_RG8, GLES30.GL_RG, GLES30.GL_UNSIGNED_BYTE, 0),
            "r16float" to intArrayOf(GLES30.GL_R16F, GLES30.GL_RED, GLES30.GL_HALF_FLOAT, 16),
            "rg16float" to intArrayOf(GLES30.GL_RG16F, GLES30.GL_RG, GLES30.GL_HALF_FLOAT, 16),
            "rgba16float" to intArrayOf(GLES30.GL_RGBA16F, GLES30.GL_RGBA, GLES30.GL_HALF_FLOAT, 16),
            "r32float" to intArrayOf(GLES30.GL_R32F, GLES30.GL_RED, GLES30.GL_FLOAT, 32),
            "rg32float" to intArrayOf(GLES30.GL_RG32F, GLES30.GL_RG, GLES30.GL_FLOAT, 32),
            "rgba32float" to intArrayOf(GLES30.GL_RGBA32F, GLES30.GL_RGBA, GLES30.GL_FLOAT, 32),
            "depth32float" to intArrayOf(GLES30.GL_DEPTH_COMPONENT32F, GLES30.GL_DEPTH_COMPONENT, GLES30.GL_FLOAT, 0),
        )
        /** Vertex formats: [GL type, normalized (1/0), integer (1/0)]. */
        private val VERTEX = mapOf(
            "float32" to intArrayOf(GLES30.GL_FLOAT, 0, 0), "float16" to intArrayOf(GLES30.GL_HALF_FLOAT, 0, 0),
            "unorm8" to intArrayOf(GLES30.GL_UNSIGNED_BYTE, 1, 0), "snorm8" to intArrayOf(GLES30.GL_BYTE, 1, 0),
            "unorm16" to intArrayOf(GLES30.GL_UNSIGNED_SHORT, 1, 0), "snorm16" to intArrayOf(GLES30.GL_SHORT, 1, 0),
            "uint8" to intArrayOf(GLES30.GL_UNSIGNED_BYTE, 0, 1), "sint8" to intArrayOf(GLES30.GL_BYTE, 0, 1),
            "uint16" to intArrayOf(GLES30.GL_UNSIGNED_SHORT, 0, 1), "sint16" to intArrayOf(GLES30.GL_SHORT, 0, 1),
            "uint32" to intArrayOf(GLES30.GL_UNSIGNED_INT, 0, 1), "sint32" to intArrayOf(GLES30.GL_INT, 0, 1),
        )
        private val TOPOLOGY = mapOf("point-list" to GLES30.GL_POINTS, "line-list" to GLES30.GL_LINES,
            "line-strip" to GLES30.GL_LINE_STRIP, "triangle-list" to GLES30.GL_TRIANGLES,
            "triangle-strip" to GLES30.GL_TRIANGLE_STRIP)
        private val COMPARE = mapOf("never" to GLES30.GL_NEVER, "less" to GLES30.GL_LESS,
            "equal" to GLES30.GL_EQUAL, "less-equal" to GLES30.GL_LEQUAL, "greater" to GLES30.GL_GREATER,
            "not-equal" to GLES30.GL_NOTEQUAL, "greater-equal" to GLES30.GL_GEQUAL, "always" to GLES30.GL_ALWAYS)
        private val FACTOR = mapOf("zero" to GLES30.GL_ZERO, "one" to GLES30.GL_ONE,
            "src" to GLES30.GL_SRC_COLOR, "one-minus-src" to GLES30.GL_ONE_MINUS_SRC_COLOR,
            "src-alpha" to GLES30.GL_SRC_ALPHA, "one-minus-src-alpha" to GLES30.GL_ONE_MINUS_SRC_ALPHA,
            "dst" to GLES30.GL_DST_COLOR, "one-minus-dst" to GLES30.GL_ONE_MINUS_DST_COLOR,
            "dst-alpha" to GLES30.GL_DST_ALPHA, "one-minus-dst-alpha" to GLES30.GL_ONE_MINUS_DST_ALPHA)
        private val OP = mapOf("add" to GLES30.GL_FUNC_ADD, "subtract" to GLES30.GL_FUNC_SUBTRACT,
            "reverse-subtract" to GLES30.GL_FUNC_REVERSE_SUBTRACT, "min" to GLES30.GL_MIN, "max" to GLES30.GL_MAX)
        private val ADDRESS = mapOf("clamp-to-edge" to GLES30.GL_CLAMP_TO_EDGE, "repeat" to GLES30.GL_REPEAT,
            "mirror-repeat" to GLES30.GL_MIRRORED_REPEAT)

        private const val COMPOSITE_VERT = "#version 300 es\nvoid main(){ vec2 p = vec2(float((gl_VertexID << 1) & 2)," +
            " float(gl_VertexID & 2)); gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0); }"
        // The frame (row 0 at its top) into the surface's bottom-left w x h,
        // times params.x: premultiplied as a foreground (params.y 1), over
        // the backdrop as a background - _metal_scene.COMPOSITE's rule.
        private const val COMPOSITE_FRAG = """#version 300 es
precision highp float;
uniform highp sampler2D frame;
uniform vec4 backdrop;
uniform vec4 params;
out vec4 color;
void main() {
  ivec2 size = textureSize(frame, 0);
  ivec2 p = ivec2(gl_FragCoord.xy);
  if (p.x >= size.x || p.y >= size.y) { color = vec4(0.0); return; }
  vec4 c = texelFetch(frame, ivec2(p.x, size.y - 1 - p.y), 0) * params.x;
  color = params.y > 0.5 ? c : vec4(backdrop.rgb * (1.0 - c.a) + c.rgb, 1.0);
}"""

        private fun srgbToLinear(c: Double) = if (c <= 0.04045) c / 12.92 else ((c + 0.055) / 1.055).pow(2.4)
    }

    /** What every frame gets from the scene layer. */
    class Uniforms(val time: Float, val opacity: Float, val backdrop: FloatArray, val seed: Float,
                   val seedPrev: Float, val seedMix: Float, val pixelScale: Float)

    // --- parameters: puikit.gpu.graph.ParamState ------------------------------

    private class Param(val name: String, val type: String, val smooth: Double, val default: DoubleArray)

    /** Targets set at event rate, approached each frame by their smooth
     *  (seconds, exponential); int and mat4 jump. */
    inner class Params(list: JSONArray, values: JSONObject?) {
        private val defs = LinkedHashMap<String, Param>()
        private val current = HashMap<String, DoubleArray>()
        private val target = HashMap<String, DoubleArray>()
        private val tau = HashMap<String, Double>()
        private var last = -1.0
        var version = 0; private set
        val settled get() = tau.isEmpty()

        init {
            for (i in 0 until list.length()) {
                val o = list.getJSONObject(i)
                val type = o.getString("type")
                val p = Param(o.getString("name"), type, o.optDouble("smooth", 0.0),
                              vector(type, o.opt("default")) ?: DoubleArray(if (type == "color") 4 else 1))
                defs[p.name] = p
                current[p.name] = p.default.copyOf(); target[p.name] = p.default.copyOf()
            }
            if (values != null) set(values, 0.0)
        }

        private fun vector(type: String, v: Any?): DoubleArray? {
            val out = when (v) {
                is Number -> doubleArrayOf(v.toDouble())
                is JSONArray -> DoubleArray(v.length()) { v.optDouble(it, 0.0) }
                else -> return null
            }
            // A colour may come as (r, g, b): opaque.
            return if (type == "color" && out.size == 3) out + 255.0 else out
        }

        private fun smoothable(p: Param) = p.type != "int" && p.type != "mat4"

        fun set(values: JSONObject, transition: Double?) {
            for (name in values.keys()) {
                val p = defs[name] ?: continue
                val v = vector(p.type, values.opt(name)) ?: continue
                val t = if (transition == null) p.smooth else max(0.0, transition)
                target[name] = v
                if (t <= 0 || !smoothable(p)) {
                    tau.remove(name)
                    if (!current[name]!!.contentEquals(v)) { current[name] = v.copyOf(); version++ }
                } else tau[name] = t
            }
        }

        fun jump() {
            if (tau.isEmpty()) return
            for (n in tau.keys) current[n] = target[n]!!.copyOf()
            tau.clear()
            version++
        }

        fun step(now: Double) {
            val dt = if (last < 0) 0.0 else max(0.0, min(0.25, now - last))
            last = now
            val it = tau.entries.iterator()
            while (it.hasNext()) {
                val (name, t) = it.next()
                val k = if (dt > 0) 1 - exp(-dt / t) else 0.0
                val cur = current[name]!!; val goal = target[name]!!
                var done = true
                for (i in goal.indices) {
                    val next = cur[i] + (goal[i] - cur[i]) * k
                    cur[i] = next
                    if (Math.abs(goal[i] - next) > 1e-4 * max(1.0, Math.abs(goal[i]))) done = false
                }
                if (done) { current[name] = goal.copyOf(); it.remove() }
                if (k > 0) version++
            }
        }

        /** What a block gets: a colour linear 0..1 (sRGB 0-255 as declared). */
        fun value(name: String): DoubleArray {
            val p = defs[name] ?: return DoubleArray(1)
            val v = current[name]!!
            if (p.type == "color") return doubleArrayOf(srgbToLinear(v[0] / 255), srgbToLinear(v[1] / 255),
                                                       srgbToLinear(v[2] / 255), v[3] / 255)
            return v
        }

        fun count(name: String) = max(0, (current[name]?.get(0) ?: 0.0).roundToInt())
    }

    // --- what the message holds -----------------------------------------------

    private class Program(val id: Int, val pl: JSONObject)

    private class Tex(val id: Int, val kind: Int, val w: Int, val h: Int, val d: Int, val levels: Int)

    private class Block(val binding: Int, val ubo: Int, val bytes: ByteBuffer, val fields: JSONArray)

    private class Draw(val spec: JSONObject, val prog: Program, val vao: Int, val blocks: List<Block>)

    private val wire = msg
    private val programs = HashMap<String, Program>()
    private val samplers = HashMap<String, Int>()
    private val buffers = HashMap<String, Int>()
    private val textures = HashMap<String, Tex>()
    private val texSpecs = HashMap<String, JSONObject>()
    private val draws = HashMap<JSONObject, Draw>()
    private val passes = ArrayList<JSONObject>()
    private var composite = 0
    private var compLoc = IntArray(3)
    private var fbo = 0
    private var screen: Tex? = null
    private var screenW = 0; private var screenH = 0
    private var attached = 0
    private val baked = HashMap<Int, Int>()
    private var frameNo = 0
    private var failed = false
    private var built = false
    lateinit var params: Params; private set

    /** Files read on the worker: a buffer's or raw image's bytes, an image's bitmap. */
    @Volatile private var loaded: Map<String, Any>? = null
    private var uploaded = false
    private val screenName = msg.optString("screen", "screen")
    /** The graph answers its opacity and idle fade itself (wire "opacity": "scene"). */
    private val selfOpacity = wire.optString("opacity", "composite") == "scene"

    val settled get() = !built || params.settled

    private fun fail(why: String): Boolean {
        Log.w(TAG, "render graph not drawn: $why")
        failed = true
        return false
    }

    /** Compile and allocate what can be; false when the graph cannot run
     *  (logged). Needs the GL context. */
    fun build(): Boolean {
        if (wire.optInt("version") != 1) return fail("message version ${wire.optInt("version")}")
        val ext = GLES30.glGetString(GLES30.GL_EXTENSIONS) ?: ""
        val extFloat = "GL_EXT_color_buffer_float" in ext
        val extHalf = extFloat || "GL_EXT_color_buffer_half_float" in ext
        fun renderable(fmt: String): Boolean {
            val bits = FORMATS[fmt]?.get(3) ?: 0
            return bits == 0 || (if (bits == 16) extHalf else extFloat)
        }
        // Targets: a format this GL cannot render to takes its fallback, and
        // the pipelines then are the ones made with PUIKIT_FALLBACK_<name>.
        var fallback = false
        val texList = wire.getJSONArray("textures")
        for (i in 0 until texList.length()) {
            val t = texList.getJSONObject(i)
            val spec = JSONObject(t.toString())
            if (t.getString("kind") == "target" && !renderable(t.getString("format"))) {
                val fb = t.optString("fallback", "")
                if (fb.isEmpty() || t.isNull("fallback"))
                    return fail("this GPU cannot render to ${t.getString("format")} (${t.getString("name")})")
                spec.put("format", fb)
                fallback = true
            }
            if (FORMATS[spec.getString("format")] == null) return fail("format ${spec.getString("format")}")
            texSpecs[t.getString("name")] = spec
        }

        val pls = wire.getJSONArray("pipelines")
        for (i in 0 until pls.length()) {
            val pl = pls.getJSONObject(i)
            val src = if (fallback && pl.has("fallback") && !pl.isNull("fallback")) pl.getJSONObject("fallback") else pl
            val id = link(src.getString("vertex"), src.getString("fragment"), "pipeline ${pl.getString("name")}")
            if (id == 0) return false.also { failed = true }
            GLES30.glUseProgram(id)
            val blocks = pl.getJSONObject("blocks")
            for (b in blocks.keys()) {
                val idx = GLES30.glGetUniformBlockIndex(id, blocks.getString(b))
                if (idx != INVALID_INDEX) GLES30.glUniformBlockBinding(id, idx, b.toInt())
            }
            val texs = pl.getJSONObject("textures")
            for (b in texs.keys()) {
                val loc = GLES30.glGetUniformLocation(id, texs.getString(b))
                if (loc >= 0) GLES30.glUniform1i(loc, b.toInt())
            }
            val base = GLES30.glGetUniformLocation(id, "SPIRV_Cross_BaseInstance")
            if (base >= 0) GLES30.glUniform1i(base, 0)
            programs[pl.getString("name")] = Program(id, pl)
        }
        composite = link(COMPOSITE_VERT, COMPOSITE_FRAG, "composite")
        if (composite == 0) return false.also { failed = true }
        compLoc = intArrayOf(GLES30.glGetUniformLocation(composite, "frame"),
            GLES30.glGetUniformLocation(composite, "backdrop"), GLES30.glGetUniformLocation(composite, "params"))

        params = Params(wire.getJSONArray("params"), wire.optJSONObject("values"))

        val ss = wire.getJSONArray("samplers")
        for (i in 0 until ss.length()) {
            val s = ss.getJSONObject(i)
            val ids = IntArray(1); GLES30.glGenSamplers(1, ids, 0)
            val id = ids[0]
            val lin = s.optString("filter") == "linear"
            val mip = s.optString("mipmap_filter", "none")
            GLES30.glSamplerParameteri(id, GLES30.GL_TEXTURE_MAG_FILTER, if (lin) GLES30.GL_LINEAR else GLES30.GL_NEAREST)
            GLES30.glSamplerParameteri(id, GLES30.GL_TEXTURE_MIN_FILTER, when {
                mip == "none" -> if (lin) GLES30.GL_LINEAR else GLES30.GL_NEAREST
                lin -> if (mip == "linear") GLES30.GL_LINEAR_MIPMAP_LINEAR else GLES30.GL_LINEAR_MIPMAP_NEAREST
                else -> if (mip == "linear") GLES30.GL_NEAREST_MIPMAP_LINEAR else GLES30.GL_NEAREST_MIPMAP_NEAREST
            })
            val a = s.getJSONArray("address")
            fun wrap(i: Int) = ADDRESS[a.optString(i)] ?: GLES30.GL_CLAMP_TO_EDGE
            GLES30.glSamplerParameteri(id, GLES30.GL_TEXTURE_WRAP_S, wrap(0))
            GLES30.glSamplerParameteri(id, GLES30.GL_TEXTURE_WRAP_T, wrap(1))
            GLES30.glSamplerParameteri(id, GLES30.GL_TEXTURE_WRAP_R, wrap(2))
            samplers[s.getString("name")] = id
        }

        val bs = wire.getJSONArray("buffers")
        for (i in 0 until bs.length()) {
            val ids = IntArray(1); GLES30.glGenBuffers(1, ids, 0)
            buffers[bs.getJSONObject(i).getString("name")] = ids[0]
        }
        // Fixed-size targets now; images and buffers once read (upload).
        for (i in 0 until texList.length()) {
            val t = texList.getJSONObject(i)
            if (t.getString("kind") != "target" || t.opt("size") !is JSONArray) continue
            val size = t.getJSONArray("size")
            textures[t.getString("name")] = makeTexture(texSpecs[t.getString("name")]!!,
                size.getInt(0), size.getInt(1), if (size.length() > 2) size.getInt(2) else 1)
        }

        val ps = wire.getJSONArray("passes")
        for (i in 0 until ps.length()) passes += ps.getJSONObject(i)
        val ids = IntArray(1)
        GLES30.glGenFramebuffers(1, ids, 0); fbo = ids[0]
        built = true
        load()
        return true
    }

    /** Read every file the graph names, off the GL thread. */
    private fun load() {
        val jobs = ArrayList<Pair<String, JSONObject>>()
        val bs = wire.getJSONArray("buffers")
        for (i in 0 until bs.length()) bs.getJSONObject(i).let { jobs += "buffer:" + it.getString("name") to it }
        val ts = wire.getJSONArray("textures")
        for (i in 0 until ts.length()) ts.getJSONObject(i).let {
            if (it.getString("kind") != "target") jobs += "texture:" + it.getString("name") to it
        }
        if (jobs.isEmpty()) { loaded = emptyMap(); return }
        loader.execute {
            val out = HashMap<String, Any>()
            try {
                for ((key, spec) in jobs) {
                    val image = key.startsWith("texture:") && !spec.has("width")
                    out[key] = if (image) decode(spec) ?: throw java.io.IOException("not decoded: $key")
                               else bytesOf(spec)
                }
                loaded = out
            } catch (e: Exception) {
                Log.w(TAG, "render graph file not read: $e")
                failed = true
            }
        }
    }

    private fun bytesOf(spec: JSONObject): ByteArray = when {
        spec.has("path") -> File(spec.getString("path")).readBytes()
        spec.has("data") -> Base64.decode(spec.getString("data"), Base64.DEFAULT)
        else -> throw java.io.IOException("no data for ${spec.optString("name")}")
    }

    /** An image file, unpremultiplied RGBA, at most MAX_TEXTURE on a side. */
    private fun decode(spec: JSONObject): Bitmap? {
        val bytes = if (spec.has("file")) Base64.decode(spec.getString("file"), Base64.DEFAULT) else null
        val path = spec.optString("path")
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        if (bytes != null) BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
        else BitmapFactory.decodeFile(path, bounds)
        var sample = 1
        while (max(bounds.outWidth, bounds.outHeight) / sample > MAX_TEXTURE) sample *= 2
        val opts = BitmapFactory.Options().apply {
            inPreferredConfig = Bitmap.Config.ARGB_8888; inScaled = false; inSampleSize = sample
            inPremultiplied = false
        }
        return if (bytes != null) BitmapFactory.decodeByteArray(bytes, 0, bytes.size, opts)
               else BitmapFactory.decodeFile(path, opts)
    }

    /** What was read goes to the GPU here, on the GL thread; the draws'
     *  vertex arrays are made once the buffers hold their data. */
    private fun upload(): Boolean {
        if (uploaded) return true
        val files = loaded ?: return false
        val bs = wire.getJSONArray("buffers")
        for (i in 0 until bs.length()) {
            val b = bs.getJSONObject(i)
            val kind = when (b.optString("usage")) {
                "index" -> GLES30.GL_ELEMENT_ARRAY_BUFFER
                "uniform" -> GLES30.GL_UNIFORM_BUFFER
                else -> GLES30.GL_ARRAY_BUFFER
            }
            val bytes = files["buffer:" + b.getString("name")] as ByteArray
            val buf = ByteBuffer.allocateDirect(bytes.size).order(ByteOrder.nativeOrder()).put(bytes)
            buf.position(0)
            if (kind == GLES30.GL_ELEMENT_ARRAY_BUFFER) GLES30.glBindVertexArray(0)
            GLES30.glBindBuffer(kind, buffers[b.getString("name")]!!)
            GLES30.glBufferData(kind, bytes.size, buf, GLES30.GL_STATIC_DRAW)
            GLES30.glBindBuffer(kind, 0)
        }
        val ts = wire.getJSONArray("textures")
        for (i in 0 until ts.length()) {
            val t = ts.getJSONObject(i)
            if (t.getString("kind") == "target") continue
            val spec = texSpecs[t.getString("name")]!!
            when (val v = files["texture:" + t.getString("name")]) {
                is Bitmap -> {
                    val buf = ByteBuffer.allocateDirect(v.byteCount).order(ByteOrder.nativeOrder())
                    v.copyPixelsToBuffer(buf); buf.position(0)
                    uploadImage(spec, buf, v.width, v.height)
                    v.recycle()
                }
                is ByteArray -> {
                    val buf = ByteBuffer.allocateDirect(v.size).order(ByteOrder.nativeOrder()).put(v)
                    buf.position(0)
                    uploadImage(spec, buf, t.getInt("width"), t.getInt("height"))
                }
            }
        }
        loaded = null
        makeDraws()
        uploaded = true
        return true
    }

    private fun makeTexture(spec: JSONObject, w: Int, h: Int, d: Int): Tex {
        val f = FORMATS[spec.getString("format")]!!
        val is3d = d > 1
        val kind = if (is3d) GLES30.GL_TEXTURE_3D else GLES30.GL_TEXTURE_2D
        val ml = spec.opt("mip_levels")
        val levels = if (ml == "full") (Math.floor(Math.log(max(w, h).toDouble()) / Math.log(2.0)).toInt() + 1)
                     else max(1, (ml as? Number)?.toInt() ?: 1)
        val ids = IntArray(1); GLES30.glGenTextures(1, ids, 0)
        GLES30.glBindTexture(kind, ids[0])
        if (is3d) GLES30.glTexStorage3D(kind, levels, f[0], w, h, d)
        else GLES30.glTexStorage2D(kind, levels, f[0], w, h)
        // Unsampled by a sampler object (the composite), still complete.
        GLES30.glTexParameteri(kind, GLES30.GL_TEXTURE_MIN_FILTER,
            if (levels > 1) GLES30.GL_LINEAR_MIPMAP_LINEAR else GLES30.GL_LINEAR)
        GLES30.glTexParameteri(kind, GLES30.GL_TEXTURE_MAG_FILTER, GLES30.GL_LINEAR)
        GLES30.glBindTexture(kind, 0)
        return Tex(ids[0], kind, w, h, d, levels)
    }

    private fun uploadImage(spec: JSONObject, data: ByteBuffer, w: Int, h: Int) {
        val t = makeTexture(spec, w, h, 1)
        val f = FORMATS[spec.getString("format")]!!
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, t.id)
        GLES30.glPixelStorei(GLES30.GL_UNPACK_ALIGNMENT, 1)
        // Rows top first: the same mapping from v to rows as Metal and D3D.
        GLES30.glTexSubImage2D(GLES30.GL_TEXTURE_2D, 0, 0, 0, w, h, f[1], f[2], data)
        if (t.levels > 1) GLES30.glGenerateMipmap(GLES30.GL_TEXTURE_2D)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, 0)
        textures[spec.getString("name")] = t
    }

    /** Per draw: its vertex array, and a uniform buffer for each block with
     *  the block's bytes (constants in) to write the per-frame fields over. */
    private fun makeDraws() {
        for (ps in passes) {
            val ds = ps.getJSONArray("draws")
            for (i in 0 until ds.length()) {
                val d = ds.getJSONObject(i)
                val prog = programs[d.getString("pipeline")]!!
                val ids = IntArray(1)
                GLES30.glGenVertexArrays(1, ids, 0)
                val vao = ids[0]
                GLES30.glBindVertexArray(vao)
                val layouts = prog.pl.getJSONArray("buffers")
                val vbs = d.getJSONArray("vertex_buffers")
                for (slot in 0 until layouts.length()) {
                    val layout = layouts.getJSONObject(slot)
                    GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, buffers[vbs.getString(slot)]!!)
                    val stride = layout.getInt("stride")
                    val attrs = layout.getJSONArray("attributes")
                    for (j in 0 until attrs.length()) {
                        val a = attrs.getJSONArray(j)
                        val loc = a.getInt(0); val offset = a.getInt(2)
                        val m = Regex("^([a-z]+\\d+)(?:x(\\d))?$").find(a.getString(1))!!
                        val v = VERTEX[m.groupValues[1]]!!
                        val n = m.groupValues[2].ifEmpty { "1" }.toInt()
                        GLES30.glEnableVertexAttribArray(loc)
                        if (v[2] == 1) GLES30.glVertexAttribIPointer(loc, n, v[0], stride, offset)
                        else GLES30.glVertexAttribPointer(loc, n, v[0], v[1] == 1, stride, offset)
                        GLES30.glVertexAttribDivisor(loc, if (layout.optString("step") == "instance") 1 else 0)
                    }
                }
                if (!d.isNull("index_buffer"))
                    GLES30.glBindBuffer(GLES30.GL_ELEMENT_ARRAY_BUFFER, buffers[d.getString("index_buffer")]!!)
                GLES30.glBindVertexArray(0)
                GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, 0)
                val blocks = ArrayList<Block>()
                val bindings = d.getJSONObject("bindings")
                for (b in bindings.keys()) {
                    val v = bindings.getJSONObject(b)
                    if (!v.has("block")) continue
                    val raw = Base64.decode(v.getString("block"), Base64.DEFAULT)
                    val bytes = ByteBuffer.allocateDirect(raw.size).order(ByteOrder.LITTLE_ENDIAN).put(raw)
                    bytes.position(0)
                    GLES30.glGenBuffers(1, ids, 0)
                    GLES30.glBindBuffer(GLES30.GL_UNIFORM_BUFFER, ids[0])
                    GLES30.glBufferData(GLES30.GL_UNIFORM_BUFFER, raw.size, null, GLES30.GL_DYNAMIC_DRAW)
                    blocks += Block(b.toInt(), ids[0], bytes, v.getJSONArray("fields"))
                }
                GLES30.glBindBuffer(GLES30.GL_UNIFORM_BUFFER, 0)
                draws[d] = Draw(d, prog, vao, blocks)
            }
        }
    }

    // --- a frame --------------------------------------------------------------

    private fun fitScreen(w: Int, h: Int) {
        if (w == screenW && h == screenH && screen != null) return
        screenW = w; screenH = h
        screen?.let { GLES30.glDeleteTextures(1, intArrayOf(it.id), 0) }
        screen = makeTexture(JSONObject().put("format", "rgba8unorm").put("mip_levels", 1), w, h, 1)
        val ts = wire.getJSONArray("textures")
        for (i in 0 until ts.length()) {
            val t = ts.getJSONObject(i)
            if (t.getString("kind") != "target" || t.opt("size") != "screen") continue
            val name = t.getString("name")
            textures[name]?.let { GLES30.glDeleteTextures(1, intArrayOf(it.id), 0) }
            val scale = t.optDouble("scale", 1.0)
            textures[name] = makeTexture(texSpecs[name]!!, max(1, (w * scale).toInt()), max(1, (h * scale).toInt()), 1)
            // A target the size of the screen is new: what was baked into it is gone.
            baked.clear()
        }
    }

    private fun texOf(name: String): Tex = if (name == screenName) screen!! else textures[name]!!

    private fun builtin(name: String, u: Uniforms, size: IntArray, z: Int): DoubleArray = when (name) {
        "time" -> doubleArrayOf(u.time.toDouble())
        "frame" -> doubleArrayOf(frameNo.toDouble())
        "resolution" -> doubleArrayOf(screenW.toDouble(), screenH.toDouble())
        "aspect" -> doubleArrayOf(screenW.toDouble() / max(1, screenH))
        "pixel_scale" -> doubleArrayOf(u.pixelScale.toDouble())
        "seed" -> doubleArrayOf(u.seed.toDouble())
        "seed_prev" -> doubleArrayOf(u.seedPrev.toDouble())
        "seed_mix" -> doubleArrayOf(u.seedMix.toDouble())
        "slice" -> doubleArrayOf(z.toDouble())
        "target_size" -> doubleArrayOf(size[0].toDouble(), size[1].toDouble(), size[2].toDouble())
        "opacity" -> doubleArrayOf(u.opacity.toDouble())
        else -> doubleArrayOf(0.0)
    }

    private fun writeField(buf: ByteBuffer, f: JSONArray, u: Uniforms, size: IntArray, z: Int) {
        val offset = f.getInt(0); val kind = f.getString(1); val count = f.getInt(2); val stride = f.getInt(3)
        val src = f.getJSONArray(4)
        val v = if (src.getString(0) == "param") params.value(src.getString(1)) else builtin(src.getString(1), u, size, z)
        for (i in 0 until count) {
            val at = if (stride != 0) offset + (i / 4) * stride + (i % 4) * 4 else offset + i * 4
            val x = if (i < v.size) v[i] else 0.0
            when (kind) {
                "f" -> buf.putFloat(at, x.toFloat())
                "i" -> buf.putInt(at, x.roundToInt())
                else -> buf.putInt(at, max(0, x.roundToInt()))
            }
        }
    }

    private fun setState(pl: JSONObject) {
        val targets = pl.getJSONArray("targets")
        val blend = if (targets.length() > 0) targets.getJSONObject(0).optJSONObject("blend") else null
        if (blend != null) {
            GLES30.glEnable(GLES30.GL_BLEND)
            val c = blend.getJSONArray("color"); val a = blend.getJSONArray("alpha")
            GLES30.glBlendEquationSeparate(OP[c.getString(0)]!!, OP[a.getString(0)]!!)
            GLES30.glBlendFuncSeparate(FACTOR[c.getString(1)]!!, FACTOR[c.getString(2)]!!,
                                       FACTOR[a.getString(1)]!!, FACTOR[a.getString(2)]!!)
        } else GLES30.glDisable(GLES30.GL_BLEND)
        val prim = pl.getJSONObject("primitive")
        val cull = prim.optString("cull", "none")
        if (cull == "none") GLES30.glDisable(GLES30.GL_CULL_FACE)
        else { GLES30.glEnable(GLES30.GL_CULL_FACE); GLES30.glCullFace(if (cull == "front") GLES30.GL_FRONT else GLES30.GL_BACK) }
        // y is negated in the stages, which turns the winding over.
        GLES30.glFrontFace(if (prim.optString("front", "ccw") == "ccw") GLES30.GL_CW else GLES30.GL_CCW)
        val ds = pl.optJSONObject("depth_stencil")
        if (ds != null) {
            GLES30.glEnable(GLES30.GL_DEPTH_TEST)
            GLES30.glDepthFunc(COMPARE[ds.getString("compare")]!!)
            GLES30.glDepthMask(ds.optBoolean("write"))
        } else GLES30.glDisable(GLES30.GL_DEPTH_TEST)
    }

    private fun clearColor(c: Any?, u: Uniforms): FloatArray =
        if (c == "clear" || c !is JSONArray) (if (transparent) FloatArray(4) else u.backdrop)
        else FloatArray(4) { c.optDouble(it, 0.0).toFloat() }

    private fun runPass(ps: JSONObject, u: Uniforms) {
        val color = ps.getJSONArray("color")
        val first = texOf(color.getJSONObject(0).getString("target"))
        val slices = if (ps.optBoolean("slices")) first.d else 1
        val depth = ps.optJSONObject("depth")
        val n = color.length()
        for (z in 0 until slices) {
            GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, fbo)
            for (i in 0 until n) {
                val c = color.getJSONObject(i)
                val t = texOf(c.getString("target"))
                val slice = if (ps.optBoolean("slices") && i == 0) z else c.optInt("slice")
                if (t.d > 1) GLES30.glFramebufferTextureLayer(GLES30.GL_FRAMEBUFFER, GLES30.GL_COLOR_ATTACHMENT0 + i,
                                                              t.id, c.optInt("level"), slice)
                else GLES30.glFramebufferTexture2D(GLES30.GL_FRAMEBUFFER, GLES30.GL_COLOR_ATTACHMENT0 + i,
                                                   GLES30.GL_TEXTURE_2D, t.id, c.optInt("level"))
            }
            for (i in n until attached)
                GLES30.glFramebufferTexture2D(GLES30.GL_FRAMEBUFFER, GLES30.GL_COLOR_ATTACHMENT0 + i, GLES30.GL_TEXTURE_2D, 0, 0)
            attached = n
            GLES30.glFramebufferTexture2D(GLES30.GL_FRAMEBUFFER, GLES30.GL_DEPTH_ATTACHMENT, GLES30.GL_TEXTURE_2D,
                if (depth != null) textures[depth.getString("target")]!!.id else 0, 0)
            GLES30.glDrawBuffers(n, IntArray(n) { GLES30.GL_COLOR_ATTACHMENT0 + it }, 0)
            val level = color.getJSONObject(0).optInt("level")
            val vw = max(1, first.w shr level); val vh = max(1, first.h shr level)
            GLES30.glViewport(0, 0, vw, vh)
            GLES30.glDisable(GLES30.GL_SCISSOR_TEST)
            GLES30.glColorMask(true, true, true, true)
            for (i in 0 until n) {
                val c = color.getJSONObject(i)
                if (c.optString("load") == "clear")
                    GLES30.glClearBufferfv(GLES30.GL_COLOR, i, clearColor(c.opt("clear"), u), 0)
            }
            if (depth != null && depth.optString("load") == "clear") {
                GLES30.glDepthMask(true)
                GLES30.glClearBufferfv(GLES30.GL_DEPTH, 0, floatArrayOf(depth.optDouble("clear", 1.0).toFloat()), 0)
            }
            val size = intArrayOf(vw, vh, first.d)
            val ds = ps.getJSONArray("draws")
            for (k in 0 until ds.length()) {
                val d = ds.getJSONObject(k)
                val rt = draws[d]!!
                GLES30.glUseProgram(rt.prog.id)
                setState(rt.prog.pl)
                GLES30.glBindVertexArray(rt.vao)
                for (b in rt.blocks) {
                    for (j in 0 until b.fields.length()) writeField(b.bytes, b.fields.getJSONArray(j), u, size, z)
                    b.bytes.position(0)
                    GLES30.glBindBuffer(GLES30.GL_UNIFORM_BUFFER, b.ubo)
                    GLES30.glBufferSubData(GLES30.GL_UNIFORM_BUFFER, 0, b.bytes.capacity(), b.bytes)
                    GLES30.glBindBufferBase(GLES30.GL_UNIFORM_BUFFER, b.binding, b.ubo)
                }
                val bindings = d.getJSONObject("bindings")
                for (key in bindings.keys()) {
                    val v = bindings.getJSONObject(key); val unit = key.toInt()
                    if (v.has("texture")) {
                        val t = texOf(v.getString("texture"))
                        GLES30.glActiveTexture(GLES30.GL_TEXTURE0 + unit)
                        GLES30.glBindTexture(t.kind, t.id)
                        GLES30.glBindSampler(unit, samplers[v.getString("sampler")] ?: 0)
                    } else if (v.has("buffer")) {
                        GLES30.glBindBufferBase(GLES30.GL_UNIFORM_BUFFER, unit, buffers[v.getString("buffer")]!!)
                    }
                }
                fun number(key: String): Int {
                    val x = d.opt(key)
                    return if (x is JSONArray) params.count(x.getString(1)) else (x as? Number)?.toInt() ?: 0
                }
                val count = number("count"); val instances = number("instances")
                val mode = TOPOLOGY[rt.prog.pl.getJSONObject("primitive").getString("topology")]!!
                val firstIndex = d.optInt("first")
                if (count > 0 && instances > 0) {
                    if (!d.isNull("index_buffer")) {
                        val big = indexFormat(d.getString("index_buffer")) == "uint32"
                        GLES30.glDrawElementsInstanced(mode, count,
                            if (big) GLES30.GL_UNSIGNED_INT else GLES30.GL_UNSIGNED_SHORT,
                            firstIndex * (if (big) 4 else 2), instances)
                    } else GLES30.glDrawArraysInstanced(mode, firstIndex, count, instances)
                }
                for (key in bindings.keys()) {
                    if (!bindings.getJSONObject(key).has("texture")) continue
                    val unit = key.toInt()
                    GLES30.glActiveTexture(GLES30.GL_TEXTURE0 + unit)
                    GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, 0)
                    GLES30.glBindTexture(GLES30.GL_TEXTURE_3D, 0)
                    GLES30.glBindSampler(unit, 0)
                }
            }
        }
        GLES30.glBindVertexArray(0)
        GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
    }

    private val indexFormats by lazy {
        val out = HashMap<String, String>()
        val bs = wire.getJSONArray("buffers")
        for (i in 0 until bs.length()) bs.getJSONObject(i).let { out[it.getString("name")] = it.optString("index_format", "uint16") }
        out
    }
    private fun indexFormat(name: String) = indexFormats[name] ?: "uint16"

    private fun resetState(target: Int) {
        GLES30.glDisable(GLES30.GL_BLEND)
        GLES30.glDisable(GLES30.GL_CULL_FACE)
        GLES30.glDisable(GLES30.GL_DEPTH_TEST)
        GLES30.glDepthMask(true)
        GLES30.glFrontFace(GLES30.GL_CCW)
        GLES30.glBlendEquation(GLES30.GL_FUNC_ADD)
        GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, target)
    }

    /** Built and its files up: a frame now is a frame of the scene. */
    fun ready(): Boolean = built && !failed && upload()

    fun setParams(values: JSONObject, transition: Double?, jump: Boolean) {
        if (!built) return
        params.set(values, transition)
        if (jump) params.jump()
    }

    /**
     * One frame into [target] (0: the surface), its bottom-left [fraction] of
     * w x h: the passes at that size, then the composite. A clear until the
     * files are in; a clear for good if the graph failed.
     */
    fun draw(w: Int, h: Int, u: Uniforms, target: Int, fraction: Float = 1f) {
        if (built) params.step(SystemClock.uptimeMillis() / 1000.0)
        if (!ready()) {
            resetState(target)
            GLES30.glViewport(0, 0, w, h)
            GLES30.glClearColor(0f, 0f, 0f, 0f)
            GLES30.glClear(GLES30.GL_COLOR_BUFFER_BIT)
            return
        }
        fitScreen(max(1, (w * fraction).roundToInt()), max(1, (h * fraction).roundToInt()))
        val version = params.version
        for ((i, ps) in passes.withIndex()) {
            val whenRun = ps.optString("when", "frame")
            if (whenRun == "frame") continue
            val ran = baked[i]
            if (ran == null || (whenRun == "change" && ran != version)) {
                runPass(ps, u)
                baked[i] = version
            }
        }
        for (ps in passes) if (ps.optString("when", "frame") == "frame") runPass(ps, u)
        frameNo++
        resetState(target)
        GLES30.glViewport(0, 0, w, h)
        GLES30.glUseProgram(composite)
        GLES30.glBindVertexArray(0)
        GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, screen!!.id)
        GLES30.glBindSampler(0, 0)
        GLES30.glUniform1i(compLoc[0], 0)
        GLES30.glUniform4fv(compLoc[1], 1, u.backdrop, 0)
        // A graph that answers its opacity itself is put over the backdrop whole.
        GLES30.glUniform4f(compLoc[2], if (selfOpacity) 1f else u.opacity,
            if (transparent) 1f else 0f, 0f, 0f)
        GLES30.glDrawArrays(GLES30.GL_TRIANGLES, 0, 3)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, 0)
    }

    /** Free what this graph holds on the GPU. */
    fun release() {
        for (p in programs.values) GLES30.glDeleteProgram(p.id)
        if (composite != 0) GLES30.glDeleteProgram(composite)
        for (s in samplers.values) GLES30.glDeleteSamplers(1, intArrayOf(s), 0)
        for (b in buffers.values) GLES30.glDeleteBuffers(1, intArrayOf(b), 0)
        for (t in textures.values) GLES30.glDeleteTextures(1, intArrayOf(t.id), 0)
        screen?.let { GLES30.glDeleteTextures(1, intArrayOf(it.id), 0) }
        for (d in draws.values) {
            GLES30.glDeleteVertexArrays(1, intArrayOf(d.vao), 0)
            for (b in d.blocks) GLES30.glDeleteBuffers(1, intArrayOf(b.ubo), 0)
        }
        if (fbo != 0) GLES30.glDeleteFramebuffers(1, intArrayOf(fbo), 0)
        loaded?.values?.forEach { (it as? Bitmap)?.recycle() }
        programs.clear(); samplers.clear(); buffers.clear(); textures.clear(); draws.clear()
        screen = null; built = false
    }

    // --- GL helpers -----------------------------------------------------------

    private fun compile(type: Int, src: String, what: String): Int {
        val s = GLES30.glCreateShader(type)
        GLES30.glShaderSource(s, src)
        GLES30.glCompileShader(s)
        val ok = IntArray(1)
        GLES30.glGetShaderiv(s, GLES30.GL_COMPILE_STATUS, ok, 0)
        if (ok[0] == 0) {
            Log.w(TAG, "$what did not compile: ${GLES30.glGetShaderInfoLog(s)}")
            GLES30.glDeleteShader(s)
            return 0
        }
        return s
    }

    private fun link(vertex: String, fragment: String, what: String): Int {
        val vs = compile(GLES30.GL_VERTEX_SHADER, vertex, what)
        val fs = compile(GLES30.GL_FRAGMENT_SHADER, fragment, what)
        if (vs == 0 || fs == 0) {
            if (vs != 0) GLES30.glDeleteShader(vs)
            if (fs != 0) GLES30.glDeleteShader(fs)
            return 0
        }
        val p = GLES30.glCreateProgram()
        GLES30.glAttachShader(p, vs)
        GLES30.glAttachShader(p, fs)
        GLES30.glLinkProgram(p)
        GLES30.glDeleteShader(vs)
        GLES30.glDeleteShader(fs)
        val ok = IntArray(1)
        GLES30.glGetProgramiv(p, GLES30.GL_LINK_STATUS, ok, 0)
        if (ok[0] == 0) {
            Log.w(TAG, "$what did not link: ${GLES30.glGetProgramInfoLog(p)}")
            GLES30.glDeleteProgram(p)
            return 0
        }
        return p
    }
}
