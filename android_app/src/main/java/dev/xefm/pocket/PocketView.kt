package dev.xefm.pocket

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.ImageDecoder
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Rect
import android.graphics.RectF
import android.graphics.Typeface
import android.graphics.fonts.Font
import android.graphics.fonts.FontFamily
import android.os.SystemClock
import android.util.Log
import android.view.InputDevice
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.SurfaceHolder
import android.view.SurfaceView
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.lang.ref.WeakReference
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

/**
 * Replays PuiKit display-list ops (the web backend's op vocabulary, in dp) on a
 * Canvas, and reports input back as the normalized JSON messages client.js
 * sends. Knows nothing about widgets, base units or layout.
 *
 * A frame is drawn as it arrives, not at the next Choreographer frame: the
 * view is a SurfaceView, and a thread of the app's own (pocket-draw) parses
 * the newest frame and draws it into the surface - a frame replaced before
 * it was drawn is not even parsed. Python hands a frame over and goes on.
 * That thread alone touches the drawing state (paints, caches, the frame);
 * the main thread's settings reach it through volatile fields. As a View,
 * drawn in onDraw, a frame waited ~9 ms for the next Choreographer frame and
 * was shown 35 ms after its key; drawn as it arrives, 20 (xefm#1034).
 */
class PocketView(context: Context, private val windowName: String) : SurfaceView(context) {

    /** Sends one input message to the Python backend (set by the activity). */
    var deliver: ((String) -> Unit)? = null

    /** Called on the first frame drawn (startup measurement). */
    var onFirstFrame: (() -> Unit)? = null

    /** Any key, button or touch on this window (the shader background wakes). */
    var onUserInput: (() -> Unit)? = null

    /** A shader background runs behind this view: leave its own background
     *  unpainted, so the scene shows wherever the UI paints no fill. */
    @Volatile var transparentBackground = false
        set(value) { field = value; redraw() }

    private fun clearBackground(canvas: Canvas) {
        if (transparentBackground) canvas.drawColor(Color.TRANSPARENT, android.graphics.PorterDuff.Mode.CLEAR)
        else canvas.drawColor(Color.BLACK)
    }

    /** Read on every use: the activity can move to another screen (another
     *  density) without being made again. */
    private val density get() = resources.displayMetrics.density

    @Volatile private var frame: JSONObject? = null
    @Volatile private var fontDir: String? = null
    private var clipDepth = 0

    private val fill = Paint().apply { style = Paint.Style.FILL; isAntiAlias = true }
    private val stroke = Paint().apply { style = Paint.Style.STROKE; isAntiAlias = true }
    private val text = Paint().apply {
        isAntiAlias = true
        isSubpixelText = true
        // Unhinted, fractional advances: the canvas is scaled by the density,
        // so hinted (whole-pixel at the dp size) advances would be rounded
        // before scaling and drift from the widths Python measured.
        isLinearText = true
        // The Python side measures with kerning and ligatures off (plain sum of
        // hmtx advances); draw the same way so widths match to the pixel.
        fontFeatureSettings = "'kern' 0, 'liga' 0, 'clig' 0, 'calt' 0"
    }
    private val path = Path()
    private val rectF = RectF()
    private val bounds = Rect()

    private val colorCache = HashMap<String, Int>()
    private val typefaceCache = HashMap<String, Typeface>()
    private val fontCache = HashMap<String, Pair<Typeface, Float>>()  // css -> (face, px)
    private val fontItalic = HashMap<String, Boolean>()

    init {
        isFocusable = true
        isFocusableInTouchMode = true
        synchronized(views) { views.add(WeakReference(this)) }
        // Over the window, translucent: the window shows nothing of its own
        // here, and a shader background's layer (SceneLayer) shows
        // through where the UI paints no fill. Nothing in the window is drawn
        // over a PocketView (a popup or the keyboard is a window of its own).
        setZOrderOnTop(true)
        holder.setFormat(android.graphics.PixelFormat.TRANSLUCENT)
        holder.addCallback(object : SurfaceHolder.Callback {
            override fun surfaceCreated(h: SurfaceHolder) = redraw()
            override fun surfaceChanged(h: SurfaceHolder, format: Int, w: Int, hh: Int) {
                fitUiLayer(w, hh)
                onLayerHost?.invoke(surfaceControl, w, hh)
                redraw()
            }
            override fun surfaceDestroyed(h: SurfaceHolder) {
                onLayerHost?.invoke(null, 0, 0)
                dropUiLayer()
            }
        })
    }

    // --- the draw thread -----------------------------------------------------

    /** False until constructed: SurfaceView's own constructor may ask for a
     *  redraw before this class's fields exist. */
    private var ready = false
    /** The newest frame not drawn yet, as Python sent it (parsed on the draw thread). */
    private val pendingFrame = AtomicReference<String?>(null)
    /** A draw is queued; one queued is enough, it draws the newest. */
    private val drawQueued = AtomicBoolean(false)
    /** Something besides a frame wants the frame drawn again (an image came, a setting changed). */
    private val redrawWanted = AtomicBoolean(false)

    init { ready = true }

    /** Pieces of frames to come, as Python sent them (in order, never dropped). */
    private val pendingDefs = java.util.concurrent.ConcurrentLinkedQueue<String>()
    /** Every piece the draw thread holds, by id: a frame is a list of them
     *  (PuiKit's web_backend._frame_parts). Draw thread only. */
    private val pieces = HashMap<Int, JSONArray>()
    /** A piece's drawing, recorded once and replayed (moved) on every frame
     *  after: the JSON is read and the paints set up once a piece, as Windows
     *  keeps a text's layout. Not for a piece with a clip (its state spans
     *  pieces) or an image (it may not be decoded yet). Draw thread only;
     *  emptied with the pieces, and when the text shadow changes. */
    private val nodes = HashMap<Int, android.graphics.Picture?>()

    /** A "defs" message from Python (any thread): kept for the draw thread. */
    fun onDefsText(text: String) {
        pendingDefs.add(text)
    }

    private fun takeDefs() {
        while (true) {
            val text = pendingDefs.poll() ?: return
            val msg = try { JSONObject(text) } catch (e: Exception) { Log.w(TAG, "bad defs: $e"); continue }
            if (msg.optBoolean("reset")) { pieces.clear(); nodes.clear() }
            val defs = msg.optJSONArray("defs") ?: continue
            for (i in 0 until defs.length()) {
                val def = defs.getJSONArray(i)
                pieces[def.getInt(0)] = def.getJSONArray(1)
            }
        }
    }

    /** A frame message from Python (any thread): kept, not parsed, and drawn. */
    fun onFrameText(text: String) {
        pendingFrame.set(text)
        queueDraw()
    }

    /** Draw the current frame again (any thread). */
    fun redraw() {
        if (!ready) return
        redrawWanted.set(true)
        queueDraw()
    }

    private fun queueDraw() {
        if (drawQueued.compareAndSet(false, true)) drawHandler.post { drawNow() }
    }

    // One buffer a display refresh: a frame posted while one this refresh is
    // still queued waits in the surface's queue for a refresh of its own
    // (a terminal's update to shown went 40 -> 42 ms though drawn 7 ms
    // sooner, xefm#1034). So the first frame after a refresh is drawn at
    // once, and one more before the next refresh waits for it (Choreographer
    // on this thread), drawn then as the newest - as Windows draws no frame
    // right after one. Draw thread only.
    private var postedThisRefresh = false
    private var refreshArmed = false
    private var drawAtRefresh = false

    private fun armRefresh() {
        if (refreshArmed) return
        refreshArmed = true
        android.view.Choreographer.getInstance().postFrameCallback {
            refreshArmed = false
            postedThisRefresh = false
            if (drawAtRefresh) {
                drawAtRefresh = false
                drawNow()
            }
        }
    }

    private fun drawNow() {
        drawQueued.set(false)
        if (postedThisRefresh) {
            drawAtRefresh = true
            armRefresh()
            return
        }
        val again = redrawWanted.getAndSet(false)
        val text = pendingFrame.getAndSet(null)
        // The pieces Python sent before the frame just taken: it sends them
        // ahead of the frame that first names them.
        takeDefs()
        if (text != null) {
            val msg = try { JSONObject(text) } catch (e: Exception) { Log.w(TAG, "bad frame: $e"); null }
            // A frame that names no changed rows (PuiKit sends one only to
            // carry a key's timestamp) shows what is on screen already.
            val dirty = msg?.optJSONArray("dirty")
            if (msg != null && !(dirty != null && dirty.length() == 0 && frame != null)) frame = msg
            else if (!again) return
        }
        applyTextShadow()
        toSurface { drawColored(it); drawTestBanner(it) }
    }

    private val bannerFrame = Paint().apply {
        color = BANNER_COLOR; style = Paint.Style.STROKE
    }
    private val bannerFill = Paint().apply { color = BANNER_COLOR; isAntiAlias = true }
    private val bannerText = Paint().apply {
        color = Color.BLACK; isAntiAlias = true; typeface = Typeface.DEFAULT_BOLD
    }

    /** testBanner, over the frame: an amber edge round the window and the
     *  notice at its bottom centre, so a person sees at a glance that a test
     *  is driving the app. Drawn on the UI layer, so it follows the view to
     *  whichever window holds it. */
    private fun drawTestBanner(canvas: Canvas) {
        val label = testBanner ?: return
        val d = density
        val w = canvas.width.toFloat()
        val h = canvas.height.toFloat()
        val edge = 4f * d
        bannerFrame.strokeWidth = edge
        canvas.drawRect(edge / 2, edge / 2, w - edge / 2, h - edge / 2, bannerFrame)
        bannerText.textSize = 15f * d
        val padX = 14f * d
        val bh = 28f * d
        val bw = minOf(w - 2 * edge, bannerText.measureText(label) + 2 * padX)
        val left = (w - bw) / 2
        val top = h - edge - bh
        canvas.drawRoundRect(left, top, left + bw, h - edge, 6f * d, 6f * d, bannerFill)
        val fm = bannerText.fontMetrics
        canvas.save()
        canvas.clipRect(left, top, left + bw, h - edge)
        canvas.drawText(label, left + padX, top + bh / 2 - (fm.ascent + fm.descent) / 2, bannerText)
        canvas.restore()
    }

    private inline fun toSurface(draw: (Canvas) -> Unit) {
        synchronized(layerLock) {
            val surface = uiSurface ?: return
            if (!surface.isValid) return
            val t0 = System.nanoTime()
            val canvas = try { surface.lockHardwareCanvas() } catch (e: Exception) { null } ?: return
            try { draw(canvas) } finally { surface.unlockCanvasAndPost(canvas) }
            Perf.ui((System.nanoTime() - t0) / 1e6)
        }
        postedThisRefresh = true
        armRefresh()
    }

    // --- the window's layers ---------------------------------------------------
    //
    // This view's own surface shows nothing: it takes the touches, the keys and
    // the IME, and parents the window's layers - SurfaceControls of our own, in
    // an order we set (xefm#1034: background, UI, post effect, foreground; each
    // its own size, as a desktop backend's layers are). The UI is drawn into
    // the UI layer, full size.

    /** The window's other layers go under this view's surface (the main
     *  window's background, effect and foreground): told its control and size,
     *  or null when it is gone. Main thread. */
    var onLayerHost: ((android.view.SurfaceControl?, Int, Int) -> Unit)? = null

    private val layerLock = Any()
    private var uiLayer: android.view.SurfaceControl? = null
    private var uiSurface: android.view.Surface? = null

    private fun fitUiLayer(w: Int, h: Int) {
        if (w <= 0 || h <= 0) return
        synchronized(layerLock) {
            val t = android.view.SurfaceControl.Transaction()
            val sc = uiLayer ?: android.view.SurfaceControl.Builder()
                .setName("pocket-ui-$windowName").setParent(surfaceControl)
                .setBufferSize(w, h).setFormat(android.graphics.PixelFormat.RGBA_8888)
                .build().also { uiLayer = it; uiSurface = android.view.Surface(it) }
            t.setBufferSize(sc, w, h)
            t.setLayer(sc, UI_LAYER)
            @Suppress("DEPRECATION")
            t.setGeometry(sc, android.graphics.Rect(0, 0, w, h), android.graphics.Rect(0, 0, w, h), 0)
            t.setVisibility(sc, true)
            t.apply()
        }
    }

    private fun dropUiLayer() {
        synchronized(layerLock) {
            uiSurface?.release(); uiSurface = null
            uiLayer?.let { android.view.SurfaceControl.Transaction().reparent(it, null).apply(); it.release() }
            uiLayer = null
        }
    }

    // --- messages from Python (any thread) ---------------------------------

    /** Runs once the backend has said hello (the activity reports the screens). */
    var onHello: (() -> Unit)? = null

    fun onPythonMessage(msg: JSONObject) {
        when (msg.optString("type")) {
            "hello" -> {
                fontDir = msg.getString("font_dir")
                // The screens first: open() waits for the resize, so they are known by then.
                post { onHello?.invoke(); sendResize() }
            }
            "frame" -> onFrameText(msg.toString())
            "asset" -> loadAsset(msg.getString("id"), msg.getString("path"), msg.optBoolean("temp"))
            // A long press something took (a context menu opened).
            "haptic" -> post { performHapticFeedback(android.view.HapticFeedbackConstants.LONG_PRESS) }
        }
    }

    private fun sendResize() {
        if (width <= 0 || height <= 0) return
        send(JSONObject().put("type", "resize")
            .put("w", width / density.toDouble()).put("h", height / density.toDouble())
            // What this app runs beyond the protocol's base: PuiKit's render
            // graph scenes (RenderGraph), which turn on scene_graph.
            .put("features", JSONArray().put("rgraph")))
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        if (fontDir != null) sendResize()
    }

    /** Moved to a screen of another density: the same pixels are another
     *  size in dp. */
    override fun onConfigurationChanged(newConfig: android.content.res.Configuration?) {
        super.onConfigurationChanged(newConfig)
        if (fontDir != null) sendResize()
        redraw()
    }

    private fun send(obj: JSONObject) {
        deliver?.invoke(obj.toString())
    }

    /** Where typing goes - keys, the gamepad and the platform keyboard's
     *  text: the panes' window while this view, the control panel's, hosts
     *  that keyboard for them (MainActivity.setSoftKeyboard). Touch stays
     *  this window's. */
    var typingTo: ((String) -> Unit)? = null

    private fun sendTyped(obj: JSONObject) {
        (typingTo ?: deliver)?.invoke(obj.toString())
    }

    // --- drawing -----------------------------------------------------------

    private var firstDrawn = false

    /** The post effect's colour - tint, glow, bloom - is the UI's own: the
     *  frame is recorded into a RenderNode wearing a RenderEffect (Android 12),
     *  drawn on the GPU into the UI layer as ever; nothing is read back. Before
     *  Android 12 tint and glow are a colour filter on a layer, and bloom is
     *  left out. Its scanlines, vignette and roll are laid over the
     *  window by its effect layer (EffectLayer). Main thread sets it. */
    class ColorEffect(val tint: FloatArray?, val glow: Float, val bloom: Float,
                      /** CIBloom's radius in dp: bloom x 18, at most 2 under scanlines. */
                      val bloomRadius: Float = bloom * 18f) {
        val any get() = tint != null || glow > 0f || bloom > 0f
    }
    @Volatile var colorEffect: ColorEffect? = null
        set(value) { field = value?.takeIf { it.any }; colorBuilt = null; redraw() }
    private var colorBuilt: ColorEffect? = null
    private var colorNode: android.graphics.RenderNode? = null
    private var colorPaint: android.graphics.Paint? = null

    /** The look is macOS's (xefm#1034), whose colour stages are Core Image's
     *  built-in filters: CIColorMonochrome (the Rec. 709 luma overlaid with
     *  the tint) and CIColorControls (contrast about 0.5, then saturation
     *  about the luma, then brightness added), both in linear light - AGSL
     *  computes them exactly (Android 13). Before it, this colour matrix
     *  comes near in the encoded values. Glow sets the controls as macOS does. */
    private fun colorMatrix(e: ColorEffect): android.graphics.ColorMatrix {
        val c = 1f + e.glow * 0.15f; val sat = 1f + e.glow * 0.4f; val b = e.glow * 0.12f * 255f
        val m = android.graphics.ColorMatrix(floatArrayOf(
            c, 0f, 0f, 0f, 127.5f * (1f - c), 0f, c, 0f, 0f, 127.5f * (1f - c),
            0f, 0f, c, 0f, 127.5f * (1f - c), 0f, 0f, 0f, 1f, 0f))
        m.postConcat(android.graphics.ColorMatrix().apply { setSaturation(sat) })
        m.postConcat(android.graphics.ColorMatrix(floatArrayOf(
            1f, 0f, 0f, 0f, b, 0f, 1f, 0f, 0f, b, 0f, 0f, 1f, 0f, b, 0f, 0f, 0f, 1f, 0f)))
        e.tint?.let { t ->
            // Overlay near its dark half: 2 x luma x tint.
            val tm = android.graphics.ColorMatrix(floatArrayOf(
                2 * t[0] * 0.2125f, 2 * t[0] * 0.7154f, 2 * t[0] * 0.0721f, 0f, 0f,
                2 * t[1] * 0.2125f, 2 * t[1] * 0.7154f, 2 * t[1] * 0.0721f, 0f, 0f,
                2 * t[2] * 0.2125f, 2 * t[2] * 0.7154f, 2 * t[2] * 0.0721f, 0f, 0f,
                0f, 0f, 0f, 1f, 0f))
            tm.postConcat(m)
            return tm
        }
        return m
    }

    private val GRADE_AGSL = """
uniform shader content;
uniform float3 uTint;
uniform float uHasTint;
uniform float3 uControls;
half4 main(float2 xy) {
    half4 c = content.eval(xy);
    if (c.a <= 0.0) return c;
    float3 v = toLinearSrgb(float3(c.rgb) / float(c.a));
    const float3 L709 = float3(0.2125, 0.7154, 0.0721);
    if (uHasTint > 0.5) {
        float l = dot(v, L709);
        v = l < 0.5 ? 2.0 * l * uTint : 1.0 - 2.0 * (1.0 - l) * (1.0 - uTint);
    }
    v = (v - 0.5) * uControls.x + 0.5;
    float l2 = dot(v, L709);
    v = l2 + uControls.y * (v - l2) + uControls.z;
    v = fromLinearSrgb(clamp(v, 0.0, 1.0));
    return half4(half3(v) * c.a, c.a);
}"""

    /** The colour stages as a RenderEffect (Android 12): exact in AGSL from
     *  Android 13, the colour matrix before. */
    private fun gradeEffect(e: ColorEffect): android.graphics.RenderEffect {
        if (android.os.Build.VERSION.SDK_INT >= 33) {
            val shader = android.graphics.RuntimeShader(GRADE_AGSL)
            val lin = { v: Float -> if (v <= 0.04045f) v / 12.92f else Math.pow((v + 0.055) / 1.055, 2.4).toFloat() }
            val t = e.tint
            shader.setFloatUniform("uTint", if (t != null) lin(t[0]) else 0f,
                                   if (t != null) lin(t[1]) else 0f, if (t != null) lin(t[2]) else 0f)
            shader.setFloatUniform("uHasTint", if (t != null) 1f else 0f)
            shader.setFloatUniform("uControls", 1f + e.glow * 0.15f, 1f + e.glow * 0.4f, e.glow * 0.12f)
            return android.graphics.RenderEffect.createRuntimeShaderEffect(shader, "content")
        }
        return android.graphics.RenderEffect.createColorFilterEffect(
            android.graphics.ColorMatrixColorFilter(colorMatrix(e)))
    }

    /** What the view shows now, drawn into a bitmap - to stand in for it
     *  while it moves to another window, whose new surface is blank until it
     *  has drawn again - to `done` on the main thread; null when there is
     *  nothing to draw or drawing failed. */
    fun snapshot(done: (Bitmap?) -> Unit) {
        val w = width
        val h = height
        val main = android.os.Handler(android.os.Looper.getMainLooper())
        if (w <= 0 || h <= 0 || !ready) { done(null); return }
        drawHandler.post {
            val bmp = if (frame == null) null else try {
                Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888).also { drawColored(Canvas(it)) }
            } catch (e: Exception) {
                Log.w(TAG, "snapshot failed: $e")
                null
            }
            main.post { done(bmp) }
        }
    }

    /** drawFrame, through the colour effect when there is one. */
    private fun drawColored(canvas: Canvas) {
        val e = colorEffect ?: run { drawFrame(canvas); return }
        if (android.os.Build.VERSION.SDK_INT >= 31 && canvas.isHardwareAccelerated) {
            val node = colorNode ?: android.graphics.RenderNode("pocket-color").also { colorNode = it }
            if (colorBuilt !== e || node.width != width || node.height != height) {
                node.setPosition(0, 0, width, height)
                val grade = gradeEffect(e)
                node.setRenderEffect(if (e.bloom <= 0f) grade else {
                    // CIBloom: the brighter of the graded frame and a Gaussian
                    // blur of it (sigma = the radius, macOS's bloom x 18 dp)
                    // times the intensity.
                    val r = e.bloomRadius * density
                    val halo = android.graphics.RenderEffect.createColorFilterEffect(
                        android.graphics.ColorMatrixColorFilter(android.graphics.ColorMatrix().apply {
                            setScale(e.bloom, e.bloom, e.bloom, e.bloom) }),
                        android.graphics.RenderEffect.createBlurEffect(r, r, grade,
                            android.graphics.Shader.TileMode.DECAL))
                    android.graphics.RenderEffect.createBlendModeEffect(grade, halo,
                        android.graphics.BlendMode.LIGHTEN)
                })
                colorBuilt = e
            }
            val rc = node.beginRecording()
            try { drawFrame(rc) } finally { node.endRecording() }
            canvas.drawColor(Color.TRANSPARENT, android.graphics.PorterDuff.Mode.CLEAR)
            canvas.drawRenderNode(node)
            return
        }
        val paint = colorPaint ?: Paint().also { colorPaint = it }
        if (colorBuilt !== e) {
            paint.colorFilter = android.graphics.ColorMatrixColorFilter(colorMatrix(e))
            colorBuilt = e
        }
        canvas.drawColor(Color.TRANSPARENT, android.graphics.PorterDuff.Mode.CLEAR)
        canvas.saveLayer(null, paint)
        drawFrame(canvas)
        canvas.restore()
    }

    /** PostEffect.drop_shadow: a soft shadow under the text only (not the
     *  fills), down and to the right, as the macOS backend draws it. 0 for none.
     *  Set on the main thread; the draw thread puts it on its paint. */
    @Volatile var textShadow = 0f
        set(value) { field = value; redraw() }
    private var shadowApplied = 0f

    private fun applyTextShadow() {
        val value = textShadow
        if (value == shadowApplied) return
        shadowApplied = value
        nodes.clear()       // recorded with the old shadow
        if (value > 0f) {
            val depth = 0.6f + value * 1.4f          // dp; the canvas is scaled by the density
            val alpha = (255 * minOf(0.6f, 0.2f + value * 0.45f)).toInt()
            text.setShadowLayer(maxOf(0.1f, value * 1.6f), depth * 0.5f, depth, Color.argb(alpha, 0, 0, 0))
        } else text.clearShadowLayer()
    }

    private fun drawFrame(canvas: Canvas) {
        val f = frame ?: run { clearBackground(canvas); return }
        val t0 = SystemClock.uptimeMillis()
        clearBackground(canvas)
        canvas.save()
        canvas.scale(density, density)
        clipDepth = 0
        val ops = f.optJSONArray("ops")
        if (ops != null) for (i in 0 until ops.length()) paint(canvas, ops.getJSONArray(i))
        else paintPieces(canvas, f)
        while (clipDepth > 0) { canvas.restore(); clipDepth-- }
        canvas.restore()
        val now = SystemClock.uptimeMillis()
        if (f.has("key_t")) {
            val keyT = f.getDouble("key_t").toLong()
            Log.i(TAG, "[$windowName] key-to-draw ${now - keyT} ms (draw ${now - t0} ms, ser ${f.optDouble("ser_ms")} ms, ${ops?.length() ?: f.optJSONArray("list")?.length()} ops)")
            f.remove("key_t")
        }
        if (!firstDrawn) {
            firstDrawn = true
            onFirstFrame?.let { cb -> post { cb() } }
        }
    }

    /** A frame as a list of pieces, each ``id`` or ``[id, dy]`` (drawn moved
     *  down dy); ``tdefs`` are the frame's own. A piece not held: Python is
     *  told, and sends them all with the next frame. */
    private fun paintPieces(c: Canvas, f: JSONObject) {
        val list = f.optJSONArray("list") ?: return
        var temp: HashMap<Int, JSONArray>? = null
        val tdefs = f.optJSONArray("tdefs")
        if (tdefs != null && tdefs.length() > 0) {
            val t = HashMap<Int, JSONArray>()
            for (i in 0 until tdefs.length()) { val def = tdefs.getJSONArray(i); t[def.getInt(0)] = def.getJSONArray(1) }
            temp = t
        }
        var missing = false
        for (i in 0 until list.length()) {
            val entry = list.get(i)
            val id: Int
            val dy: Float
            if (entry is JSONArray) { id = entry.getInt(0); dy = entry.getDouble(1).toFloat() }
            else { id = (entry as Number).toInt(); dy = 0f }
            val ops = if (id < 0) temp?.get(id) else pieces[id]
            if (ops == null) { missing = true; continue }
            val node = if (id > 0) nodeOf(id, ops) else null
            if (node != null) {
                if (dy != 0f) c.translate(0f, dy)
                c.drawPicture(node)
                if (dy != 0f) c.translate(0f, -dy)
                continue
            }
            for (k in 0 until ops.length()) {
                val op = ops.getJSONArray(k)
                if (dy == 0f) { paint(c, op); continue }
                if (op.getString(0) == "clip") {
                    // A clip saves the canvas: moved by its rect, not the
                    // matrix, or the move would come back with its unclip.
                    c.save(); clipDepth++
                    c.clipRect(d(op, 1), d(op, 2) + dy, d(op, 1) + d(op, 3), d(op, 2) + dy + d(op, 4))
                } else {
                    c.translate(0f, dy)
                    paint(c, op)
                    c.translate(0f, -dy)
                }
            }
        }
        if (missing) send(JSONObject().put("type", "defs_missing"))
    }

    private fun nodeOf(id: Int, ops: JSONArray): android.graphics.Picture? {
        if (nodes.containsKey(id)) return nodes[id]
        for (k in 0 until ops.length()) {
            when (ops.getJSONArray(k).getString(0)) {
                "clip", "unclip", "img" -> { nodes[id] = null; return null }
            }
        }
        val picture = android.graphics.Picture()
        val rc = picture.beginRecording(maxOf(1, (width / density).toInt() + 1), maxOf(1, (height / density).toInt() + 1))
        val depth = clipDepth
        try { for (k in 0 until ops.length()) paint(rc, ops.getJSONArray(k)) }
        finally { picture.endRecording(); clipDepth = depth }
        nodes[id] = picture
        return picture
    }

    private fun color(css: Any?): Int? {
        if (css == null || css == JSONObject.NULL) return null
        val s = css as String
        return colorCache.getOrPut(s) {
            // rgba(r,g,b,a)
            val parts = s.substring(s.indexOf('(') + 1, s.indexOf(')')).split(',')
            val a = if (parts.size > 3) (parts[3].trim().toFloat() * 255f).toInt() else 255
            Color.argb(a, parts[0].trim().toInt(), parts[1].trim().toInt(), parts[2].trim().toInt())
        }
    }

    private fun d(a: JSONArray, i: Int) = a.getDouble(i).toFloat()

    private fun paint(c: Canvas, op: JSONArray) {
        when (op.getString(0)) {
            "fill" -> {
                fill.color = color(op.get(5)) ?: return
                c.drawRect(d(op, 1), d(op, 2), d(op, 1) + d(op, 3), d(op, 2) + d(op, 4), fill)
            }
            "box" -> {
                val x = d(op, 1); val y = d(op, 2); val w = d(op, 3); val h = d(op, 4)
                color(op.opt(6))?.let { fill.color = it; c.drawRect(x, y, x + w, y + h, fill) }
                color(op.opt(5))?.let {
                    val lw = d(op, 7)
                    stroke.color = it; stroke.strokeWidth = lw
                    c.drawRect(x + lw / 2, y + lw / 2, x + w - lw / 2, y + h - lw / 2, stroke)
                }
            }
            "rrect" -> {
                val x = d(op, 1); val y = d(op, 2); val w = d(op, 3); val h = d(op, 4)
                val r = radius(op.opt(5), w, h)
                rectF.set(x, y, x + w, y + h)
                color(op.opt(7))?.let { fill.color = it; c.drawRoundRect(rectF, r, r, fill) }
                color(op.opt(6))?.let {
                    stroke.color = it; stroke.strokeWidth = d(op, 8)
                    c.drawRoundRect(rectF, r, r, stroke)
                }
            }
            "check" -> {
                val x = d(op, 1); val y = d(op, 2); val w = d(op, 3); val h = d(op, 4)
                strokePath(op.get(5), w) {
                    moveTo(x + w * 0.22f, y + h * 0.52f); lineTo(x + w * 0.42f, y + h * 0.72f)
                    lineTo(x + w * 0.78f, y + h * 0.28f)
                }
                c.drawPath(path, stroke)
            }
            "chevron" -> {
                val x = d(op, 1); val y = d(op, 2); val w = d(op, 3); val h = d(op, 4)
                val expanded = op.getBoolean(5)
                strokePath(op.get(6), w) {
                    if (expanded) {
                        moveTo(x + w * 0.25f, y + h * 0.4f); lineTo(x + w * 0.5f, y + h * 0.65f)
                        lineTo(x + w * 0.75f, y + h * 0.4f)
                    } else {
                        moveTo(x + w * 0.4f, y + h * 0.25f); lineTo(x + w * 0.65f, y + h * 0.5f)
                        lineTo(x + w * 0.4f, y + h * 0.75f)
                    }
                }
                c.drawPath(path, stroke)
            }
            "text" -> {
                val x = d(op, 1); val baseline = d(op, 2); val s = op.getString(3)
                val col = color(op.get(5)) ?: return
                setFont(op.getString(4)); text.color = col
                c.drawText(s, x, baseline, text)
                if (op.optBoolean(6) || op.optBoolean(7)) {
                    rule(c, x, x + text.measureText(s), baseline, op.optBoolean(6), col)
                }
            }
            "gtext" -> {
                val col = color(op.get(2)) ?: return
                setFont(op.getString(1)); text.color = col
                val baseline = d(op, 3)
                val cells = op.getJSONArray(8)
                for (i in 0 until cells.length()) {
                    val cell = cells.getJSONArray(i)
                    if (cell.length() > 2) seat(c, cell.getString(0), d(cell, 1), baseline, d(cell, 2))
                    else c.drawText(cell.getString(0), d(cell, 1), baseline, text)
                }
                if (op.optBoolean(4) || op.optBoolean(5)) {
                    val xs = d(op, 6)
                    rule(c, xs, xs + d(op, 7), baseline, op.optBoolean(4), col)
                }
            }
            "dim" -> {
                fill.color = Color.argb(128, 0, 0, 0)
                c.drawRect(d(op, 1), d(op, 2), d(op, 1) + d(op, 3), d(op, 2) + d(op, 4), fill)
            }
            "shadow" -> {
                val x = d(op, 1); val y = d(op, 2); val w = d(op, 3); val h = d(op, 4)
                val r = if (op.isNull(5)) 0f else d(op, 5)
                fill.color = color(op.opt(6)) ?: Color.BLACK
                fill.setShadowLayer(16f, 0f, 4f, Color.argb(90, 0, 0, 0))
                rectF.set(x, y, x + w, y + h)
                c.drawRoundRect(rectF, r, r, fill)
                fill.clearShadowLayer()
            }
            "sbar" -> {
                val x = d(op, 1); val y = d(op, 2); val w = d(op, 3); val h = d(op, 4)
                val pos = d(op, 5); val ratio = d(op, 6)
                fill.color = color(op.get(8)) ?: 0; c.drawRect(x, y, x + w, y + h, fill)
                fill.color = color(op.get(7)) ?: 0
                if (op.getString(9) == "horizontal") {
                    val len = maxOf(6f, w * ratio); val off = (w - len) * pos
                    rectF.set(x + off, y + h * 0.25f, x + off + len, y + h * 0.75f)
                    c.drawRoundRect(rectF, h * 0.25f, h * 0.25f, fill)
                } else {
                    val len = maxOf(6f, h * ratio); val off = (h - len) * pos
                    rectF.set(x + w * 0.25f, y + off, x + w * 0.75f, y + off + len)
                    c.drawRoundRect(rectF, w * 0.25f, w * 0.25f, fill)
                }
            }
            "clip" -> {
                c.save(); clipDepth++
                c.clipRect(d(op, 1), d(op, 2), d(op, 1) + d(op, 3), d(op, 2) + d(op, 4))
            }
            "unclip" -> if (clipDepth > 0) { c.restore(); clipDepth-- }
            "img" -> {
                val (bmp, scale) = images[op.getString(1)] ?: return
                val sx = d(op, 2) * scale; val sy = d(op, 3) * scale
                val sw = d(op, 4) * scale; val sh = d(op, 5) * scale
                bounds.set(sx.toInt(), sy.toInt(), (sx + sw).toInt(), (sy + sh).toInt())
                rectF.set(d(op, 6), d(op, 7), d(op, 6) + d(op, 8), d(op, 7) + d(op, 9))
                imagePaint.alpha = (d(op, 10) * 255).toInt().coerceIn(0, 255)
                c.drawBitmap(bmp, bounds, rectF, imagePaint)
            }
        }
    }

    private fun radius(r: Any?, w: Float, h: Float): Float {
        val v = if (r == null || r == JSONObject.NULL) minOf(w, h) / 2 else (r as Number).toFloat()
        return maxOf(0f, minOf(v, w / 2, h / 2))
    }

    private inline fun strokePath(css: Any?, w: Float, build: Path.() -> Unit) {
        stroke.color = color(css) ?: Color.WHITE
        stroke.strokeWidth = maxOf(1.2f, w * 0.12f)
        stroke.strokeCap = Paint.Cap.ROUND; stroke.strokeJoin = Paint.Join.ROUND
        path.reset(); path.build()
    }

    private fun rule(c: Canvas, x0: Float, x1: Float, baseline: Float, underline: Boolean, col: Int) {
        stroke.color = col; stroke.strokeWidth = 1f; stroke.strokeCap = Paint.Cap.BUTT
        val y = if (underline) baseline + 1.5f else baseline - 4f
        c.drawLine(x0, y, x1, y, stroke)
    }

    /** Seat a solo grid glyph in its cell: nudge or squeeze ink that would cross
     *  into the neighbour (client.js seatGridCell). */
    private fun seat(c: Canvas, s: String, x: Float, baseline: Float, cellW: Float) {
        text.getTextBounds(s, 0, s.length, bounds)
        val inkL = bounds.left.toFloat(); val inkW = bounds.width().toFloat()
        if (inkW <= 0f) { c.drawText(s, x, baseline, text); return }
        val scale = if (inkW > cellW) cellW / inkW else 1f
        val left = scale * inkL
        var shift = 0f
        if (left + scale * inkW > cellW) shift = cellW - (left + scale * inkW)
        if (left + shift < 0) shift = -left
        if (scale == 1f && kotlin.math.abs(shift) < 0.01f) { c.drawText(s, x, baseline, text); return }
        c.save(); c.translate(x + shift, 0f); c.scale(scale, 1f); c.translate(-x, 0f)
        c.drawText(s, x, baseline, text); c.restore()
    }

    // --- fonts -------------------------------------------------------------

    /** Apply a CSS font string from the backend: `[italic ]<weight> <px>px <families>`. */
    private fun setFont(css: String) {
        val (face, px) = fontCache.getOrPut(css) {
            var rest = css
            val italic = rest.startsWith("italic ")
            if (italic) rest = rest.removePrefix("italic ")
            val sp1 = rest.indexOf(' ')
            val weight = rest.substring(0, sp1).toInt()
            rest = rest.substring(sp1 + 1)
            val sp2 = rest.indexOf("px ")
            val px = rest.substring(0, sp2).toFloat()
            val families = rest.substring(sp2 + 3)
            val mono = families.contains("PuiMono")
            val cjk = families.contains("CJK")
            fontItalic[css] = italic
            Pair(typeface(mono, weight >= 600, cjk), px)
        }
        text.typeface = face
        text.textSize = px
        text.textSkewX = if (fontItalic[css] == true) -0.2f else 0f
    }

    /** The bundled Noto face, with the bundled CJK face as its first fallback:
     *  the same chain the Python side measures with (and client.css declares). */
    private fun typeface(mono: Boolean, bold: Boolean, cjk: Boolean): Typeface {
        val key = "$mono/$bold/$cjk"
        return typefaceCache.getOrPut(key) {
            val dir = fontDir ?: return@getOrPut Typeface.MONOSPACE
            val base = if (mono) "NotoSansMono" else "NotoSans"
            val primary = Font.Builder(File(dir, "$base-${if (bold) "Bold" else "Regular"}.ttf"))
                .setWeight(if (bold) 700 else 400).build()
            val builder = Typeface.CustomFallbackBuilder(FontFamily.Builder(primary).build())
            if (cjk) {
                val cjkFile = File(dir, if (mono) "NotoSansMonoCJKjp-Regular.otf" else "NotoSansCJKjp-Regular.otf")
                if (cjkFile.exists()) {
                    builder.addCustomFallback(FontFamily.Builder(Font.Builder(cjkFile).build()).build())
                }
            }
            builder.setSystemFallback(if (mono) "monospace" else "sans-serif").build()
        }
    }

    // --- input -------------------------------------------------------------

    // --- the platform's on-screen keyboard (PuiKit set_soft_keyboard) -------
    //
    // Off by default: XeFM types with its own keyboard on the control panel.
    // Asked for (kana-kanji conversion, say), the view becomes a text editor
    // to the IME, and what it composes goes to Python as the web backend's
    // ime_preedit / ime_commit messages.

    private var imeWanted = false

    fun setSoftKeyboard(visible: Boolean) {
        val imm = context.getSystemService(android.view.inputmethod.InputMethodManager::class.java)
        imeWanted = visible
        imm.restartInput(this)
        if (visible) { requestFocus(); imm.showSoftInput(this, 0) }
        else imm.hideSoftInputFromWindow(windowToken, 0)
    }

    override fun onCheckIsTextEditor() = imeWanted

    /** Asked for before the window had the focus - a window opened to host
     *  the keyboard (MainActivity.setSoftKeyboard) - the keyboard comes up
     *  once it has. */
    override fun onWindowFocusChanged(hasWindowFocus: Boolean) {
        super.onWindowFocusChanged(hasWindowFocus)
        if (hasWindowFocus && imeWanted) {
            requestFocus()
            context.getSystemService(android.view.inputmethod.InputMethodManager::class.java)
                .showSoftInput(this, 0)
        }
    }

    override fun onCreateInputConnection(outAttrs: android.view.inputmethod.EditorInfo):
            android.view.inputmethod.InputConnection? {
        if (!imeWanted) return null
        outAttrs.inputType = android.text.InputType.TYPE_CLASS_TEXT
        outAttrs.imeOptions = android.view.inputmethod.EditorInfo.IME_FLAG_NO_FULLSCREEN or
            android.view.inputmethod.EditorInfo.IME_FLAG_NO_EXTRACT_UI
        return object : android.view.inputmethod.BaseInputConnection(this, false) {
            // Only a composition actually under way is ended: an empty preedit
            // sent otherwise would replace the field's selection.
            private var composing = false
            override fun setComposingText(text: CharSequence, newCursorPosition: Int): Boolean {
                if (text.isEmpty() && !composing) return true
                composing = text.isNotEmpty()
                sendTyped(JSONObject().put("type", "ime_preedit").put("text", text.toString())
                    .put("caret", text.length))
                return true
            }
            override fun commitText(text: CharSequence, newCursorPosition: Int): Boolean {
                composing = false
                if (text.isNotEmpty()) sendTyped(JSONObject().put("type", "ime_commit").put("text", text.toString()))
                return true
            }
            override fun finishComposingText(): Boolean {
                if (composing) {
                    composing = false
                    sendTyped(JSONObject().put("type", "ime_preedit").put("text", "").put("caret", 0))
                }
                return true
            }
            override fun deleteSurroundingText(before: Int, after: Int): Boolean {
                repeat(before) { sendKey("Backspace") }
                repeat(after) { sendKey("Delete") }
                return true
            }
        }
    }

    private fun sendKey(name: String) {
        sendTyped(JSONObject().put("type", "key").put("key", name).put("mods", JSONObject()))
    }

    override fun onKeyDown(keyCode: Int, event: KeyEvent): Boolean {
        onUserInput?.invoke()
        gamepadButton(keyCode, event)?.let { button ->
            if (button in triggerHeld) triggerKeys.add(button)
            // The button by its Android name only: where it sits and what it
            // means are the backend's tables (puikit.gamepad). A held modifier
            // repeats nothing; a held D-pad repeats like an arrow key.
            if (event.repeatCount == 0 || button.startsWith("dpad_")) {
                sendTyped(JSONObject().put("type", "gamepad").put("button", button)
                    .put("mods", mods(event)).put("t", event.eventTime))
            }
            return true
        }
        val key = keyName(keyCode, event) ?: return super.onKeyDown(keyCode, event)
        sendTyped(JSONObject().put("type", "key").put("key", key).put("mods", mods(event))
            .put("t", event.eventTime))
        return true
    }

    override fun onKeyUp(keyCode: Int, event: KeyEvent): Boolean {
        gamepadButton(keyCode, event)?.let { button ->
            if (button in triggerHeld) triggerKeys.add(button)
            // Releases matter for L1 / R1, which are held as modifiers.
            sendTyped(JSONObject().put("type", "gamepad").put("button", button).put("up", true)
                .put("mods", mods(event)))
            return true
        }
        return super.onKeyUp(keyCode, event)
    }

    // --- analog triggers ------------------------------------------------------
    //
    // Many pads send KEYCODE_BUTTON_L2 / R2 for their triggers; some report
    // only an axis (AXIS_LTRIGGER / AXIS_RTRIGGER, or AXIS_BRAKE / AXIS_GAS).
    // Such a trigger becomes the same "l2" / "r2" press and release here, so
    // it can be a gamepad modifier (GAMEPAD_MODIFIERS) like any button. Two
    // thresholds keep a trigger resting near one of them from chattering. A
    // trigger that has sent a key event once is left to its key events, so a
    // pad that sends both is not pressed twice.

    private val triggerPress = 0.5f
    private val triggerRelease = 0.3f
    private val triggerHeld = mutableMapOf("l2" to false, "r2" to false)
    private val triggerKeys = mutableSetOf<String>()

    private fun triggerValue(e: MotionEvent, axis: Int, fallback: Int): Float =
        maxOf(e.getAxisValue(axis), e.getAxisValue(fallback))

    private fun trigger(button: String, value: Float, e: MotionEvent) {
        if (button in triggerKeys) return
        val held = triggerHeld.getValue(button)
        val now = if (held) value > triggerRelease else value >= triggerPress
        if (now == held) return
        triggerHeld[button] = now
        val msg = JSONObject().put("type", "gamepad").put("button", button)
            .put("mods", JSONObject()).put("t", e.eventTime)
        if (!now) msg.put("up", true)
        send(msg)
    }

    // --- the right stick: smooth scrolling ---------------------------------------
    //
    // Tilted, the right stick scrolls what has focus (PuiKit aims a scroll with
    // no position there), as fast as it is tilted: on every animation frame
    // while it is out of its dead zone, that frame's share of the scroll goes
    // to the backend as a "stick_scroll" in dp, the browser's sign (down
    // reveals what is below). The curve is squared, for fine control near the
    // centre. Most pads report the stick as AXIS_Z / AXIS_RZ, some as
    // AXIS_RX / AXIS_RY.

    private var stickX = 0f
    private var stickY = 0f
    private var stickLast = 0L
    private var stickRunning = false

    private fun stickAxis(e: MotionEvent, axis: Int, fallback: Int): Float {
        val v = e.getAxisValue(axis)
        return if (v != 0f) v else e.getAxisValue(fallback)
    }

    private fun stickCurve(v: Float): Float {
        val a = kotlin.math.abs(v)
        if (a < STICK_DEAD_ZONE) return 0f
        val t = (a - STICK_DEAD_ZONE) / (1f - STICK_DEAD_ZONE)
        return kotlin.math.sign(v) * t * t
    }

    private val stickTick = object : Runnable {
        override fun run() {
            val now = SystemClock.uptimeMillis()
            val dt = ((now - stickLast).coerceIn(0L, 50L)) / 1000f
            stickLast = now
            val vx = stickCurve(stickX)
            val vy = stickCurve(stickY)
            if (vx == 0f && vy == 0f) { stickRunning = false; return }
            if (dt > 0f) {
                send(JSONObject().put("type", "stick_scroll")
                    .put("dx", (vx * STICK_SPEED_DP * dt).toDouble())
                    .put("dy", (vy * STICK_SPEED_DP * dt).toDouble()))
            }
            postOnAnimation(this)
        }
    }

    private fun stick(e: MotionEvent) {
        stickX = stickAxis(e, MotionEvent.AXIS_Z, MotionEvent.AXIS_RX)
        stickY = stickAxis(e, MotionEvent.AXIS_RZ, MotionEvent.AXIS_RY)
        if (!stickRunning && (stickCurve(stickX) != 0f || stickCurve(stickY) != 0f)) {
            stickRunning = true
            stickLast = SystemClock.uptimeMillis()
            postOnAnimation(stickTick)
        }
    }

    override fun onGenericMotionEvent(e: MotionEvent): Boolean {
        onUserInput?.invoke()
        if (e.isFromSource(InputDevice.SOURCE_JOYSTICK) && e.actionMasked == MotionEvent.ACTION_MOVE) {
            trigger("l2", triggerValue(e, MotionEvent.AXIS_LTRIGGER, MotionEvent.AXIS_BRAKE), e)
            trigger("r2", triggerValue(e, MotionEvent.AXIS_RTRIGGER, MotionEvent.AXIS_GAS), e)
            stick(e)
        }
        // Not consumed: Android turns an unhandled hat (and stick) motion into
        // the D-pad key events gamepadButton reads.
        return super.onGenericMotionEvent(e)
    }

    private fun mods(e: KeyEvent) = JSONObject()
        .put("shift", e.isShiftPressed).put("ctrl", e.isCtrlPressed)
        .put("alt", e.isAltPressed).put("meta", e.isMetaPressed)

    /** A gamepad's button by its Android name - KEYCODE_BUTTON_<NAME> as
     *  "<name>", and the D-pad as "dpad_<dir>" when it comes from a pad (a
     *  keyboard's arrows stay arrow keys) - or null for anything else. */
    private fun gamepadButton(keyCode: Int, e: KeyEvent): String? {
        if (KeyEvent.isGamepadButton(keyCode)) {
            val name = KeyEvent.keyCodeToString(keyCode)   // "KEYCODE_BUTTON_A"
            return if (name.startsWith("KEYCODE_BUTTON_")) name.removePrefix("KEYCODE_BUTTON_").lowercase() else null
        }
        val fromPad = e.isFromSource(InputDevice.SOURCE_GAMEPAD) ||
            e.isFromSource(InputDevice.SOURCE_JOYSTICK) ||
            (e.isFromSource(InputDevice.SOURCE_DPAD) && !e.isFromSource(InputDevice.SOURCE_KEYBOARD))
        if (!fromPad) return null
        return when (keyCode) {
            KeyEvent.KEYCODE_DPAD_UP -> "dpad_up"
            KeyEvent.KEYCODE_DPAD_DOWN -> "dpad_down"
            KeyEvent.KEYCODE_DPAD_LEFT -> "dpad_left"
            KeyEvent.KEYCODE_DPAD_RIGHT -> "dpad_right"
            else -> null
        }
    }

    /** Android key -> the browser `KeyboardEvent.key` name the backend already
     *  translates. Gamepad buttons are handled before this (gamepadButton). */
    private fun keyName(keyCode: Int, e: KeyEvent): String? = when (keyCode) {
        KeyEvent.KEYCODE_DPAD_UP -> "ArrowUp"
        KeyEvent.KEYCODE_DPAD_DOWN -> "ArrowDown"
        KeyEvent.KEYCODE_DPAD_LEFT -> "ArrowLeft"
        KeyEvent.KEYCODE_DPAD_RIGHT -> "ArrowRight"
        KeyEvent.KEYCODE_ENTER, KeyEvent.KEYCODE_NUMPAD_ENTER -> "Enter"
        KeyEvent.KEYCODE_TAB -> "Tab"
        KeyEvent.KEYCODE_ESCAPE -> "Escape"
        KeyEvent.KEYCODE_DEL -> "Backspace"
        KeyEvent.KEYCODE_FORWARD_DEL -> "Delete"
        KeyEvent.KEYCODE_MOVE_HOME -> "Home"
        KeyEvent.KEYCODE_MOVE_END -> "End"
        KeyEvent.KEYCODE_PAGE_UP -> "PageUp"
        KeyEvent.KEYCODE_PAGE_DOWN -> "PageDown"
        KeyEvent.KEYCODE_INSERT -> "Insert"
        in KeyEvent.KEYCODE_F1..KeyEvent.KEYCODE_F12 -> "F${keyCode - KeyEvent.KEYCODE_F1 + 1}"
        else -> {
            // Ctrl/Alt chords: report the base letter, as a browser does.
            val meta = e.metaState and (KeyEvent.META_CTRL_MASK or KeyEvent.META_ALT_MASK).inv()
            val ch = e.getUnicodeChar(meta)
            if (ch > 0 && !Character.isISOControl(ch)) String(Character.toChars(ch)) else null
        }
    }

    // --- touch -------------------------------------------------------------
    //
    // Touch becomes the mouse PuiKit already understands, decided per gesture
    // once the finger has moved past the touch slop:
    //   tap        -> left press + release where it landed (two quick taps are
    //                 the app's double click)
    //   long press -> a context-menu request where it rests; only what has a
    //                 menu there acts on it (PuiKit's CONTEXT_MENU), and the
    //                 vibration comes back from Python when something did
    //   vertical   -> wheel scrolling that follows the finger, then a fling
    //   horizontal -> a left drag (a swipe a widget can read: page turning)
    //
    // The press is sent once the finger has rested for the tap timeout, as
    // Android's own views show their pressed state, so a widget can light up
    // under the finger; a scroll that starts sooner sends no press at all. If
    // the touch turns into a scroll or a long press after the press was sent,
    // a "cancel" ends it without a click. A tap quicker than the timeout sends
    // its press at once and holds the release back a moment, so the pressed
    // state is still seen.

    private enum class Gesture { PENDING, SCROLL, DRAG, LONG, DONE }

    private val slop = android.view.ViewConfiguration.get(context).scaledTouchSlop.toFloat()
    private val tapTimeout = android.view.ViewConfiguration.getTapTimeout().toLong()
    private val pressedHoldMs = 90L
    private var gesture = Gesture.DONE
    private var downX = 0f
    private var downY = 0f
    private var lastY = 0f
    private var pressSent = false
    private var velocity: android.view.VelocityTracker? = null
    private val prePress = Runnable {
        if (gesture == Gesture.PENDING && !pressSent) {
            pressSent = true
            mouse("down", downX, downY)
        }
    }
    private var pendingRelease: Runnable? = null
    private fun flushRelease() {
        pendingRelease?.let { removeCallbacks(it); it.run() }
        pendingRelease = null
    }
    private fun cancelPress() {
        if (pressSent) {
            pressSent = false
            send(JSONObject().put("type", "mouse").put("kind", "cancel").put("mods", JSONObject()))
        }
    }
    private val longPress = Runnable {
        if (gesture == Gesture.PENDING) {
            gesture = Gesture.LONG
            cancelPress()
            mouse("context_menu", downX, downY)
        }
    }

    private fun mouse(kind: String, x: Float, y: Float, button: String = "left") {
        send(JSONObject().put("type", "mouse").put("kind", kind)
            .put("x", x / density.toDouble()).put("y", y / density.toDouble())
            .put("button", button).put("mods", JSONObject()))
    }

    /** Wheel delta in dp, the browser's sign: positive scrolls the content up
     *  (reveals what is below), as dragging the finger up does. */
    private fun wheel(x: Float, y: Float, dyPx: Float) {
        send(JSONObject().put("type", "mouse").put("kind", "scroll")
            .put("x", x / density.toDouble()).put("y", y / density.toDouble())
            .put("dx", 0.0).put("dy", dyPx / density.toDouble()).put("mods", JSONObject()))
    }

    private var flingY = 0f
    private var flingX = 0f
    private val fling = object : Runnable {
        private var last = 0L
        var v = 0f   // px/s, wheel sign
        fun start(vy: Float) { v = vy; last = SystemClock.uptimeMillis(); postOnAnimation(this) }
        fun stop() { v = 0f; removeCallbacks(this) }
        override fun run() {
            val now = SystemClock.uptimeMillis()
            val dt = (now - last).coerceAtLeast(1) / 1000f
            last = now
            wheel(flingX, flingY, v * dt)
            v *= Math.pow(0.04, dt.toDouble()).toFloat()   // ~96% of the speed lost per second
            if (kotlin.math.abs(v) > 60f) postOnAnimation(this)
        }
    }

    override fun onTouchEvent(e: MotionEvent): Boolean {
        onUserInput?.invoke()
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                if (isFocusable) requestFocus()
                fling.stop()
                flushRelease()
                gesture = Gesture.PENDING
                pressSent = false
                downX = e.x; downY = e.y; lastY = e.y
                velocity?.recycle()
                velocity = android.view.VelocityTracker.obtain().also { it.addMovement(e) }
                postDelayed(prePress, tapTimeout)
                // A long press asks for a context menu in the main window
                // only: on the control panel a key held down repeats, and the
                // press the long press cancels would stop it.
                if (windowName == "top")
                    postDelayed(longPress, android.view.ViewConfiguration.getLongPressTimeout().toLong())
            }
            MotionEvent.ACTION_MOVE -> {
                velocity?.addMovement(e)
                val dx = e.x - downX
                val dy = e.y - downY
                if (gesture == Gesture.PENDING && (kotlin.math.abs(dx) > slop || kotlin.math.abs(dy) > slop)) {
                    removeCallbacks(longPress)
                    removeCallbacks(prePress)
                    if (kotlin.math.abs(dy) >= kotlin.math.abs(dx)) {
                        gesture = Gesture.SCROLL
                        cancelPress()
                    } else {
                        gesture = Gesture.DRAG
                        if (!pressSent) { pressSent = true; mouse("down", downX, downY) }
                    }
                }
                when (gesture) {
                    Gesture.SCROLL -> { wheel(e.x, e.y, lastY - e.y); lastY = e.y }
                    Gesture.DRAG -> mouse("move", e.x, e.y)
                    else -> {}
                }
            }
            MotionEvent.ACTION_UP -> {
                removeCallbacks(longPress)
                removeCallbacks(prePress)
                velocity?.addMovement(e)
                when (gesture) {
                    Gesture.PENDING -> {
                        if (pressSent) {
                            mouse("up", e.x, e.y)
                        } else {
                            mouse("down", e.x, e.y)
                            val x = e.x; val y = e.y
                            pendingRelease = Runnable { pendingRelease = null; mouse("up", x, y) }
                                .also { postDelayed(it, pressedHoldMs) }
                        }
                    }
                    Gesture.DRAG -> mouse("up", e.x, e.y)
                    Gesture.SCROLL -> velocity?.let {
                        it.computeCurrentVelocity(1000)
                        val vy = -it.yVelocity
                        if (kotlin.math.abs(vy) > 300f) { flingX = e.x; flingY = e.y; fling.start(vy) }
                    }
                    else -> {}
                }
                pressSent = false
                gesture = Gesture.DONE
            }
            MotionEvent.ACTION_CANCEL -> {
                removeCallbacks(longPress)
                removeCallbacks(prePress)
                cancelPress()
                gesture = Gesture.DONE
            }
        }
        return true
    }

    private val imagePaint = Paint().apply { isFilterBitmap = true; isAntiAlias = true }

    companion object {
        /** The window's layers, back to front (the UI's; the others to come). */
        const val BG_LAYER = 0
        const val UI_LAYER = 1
        const val FX_LAYER = 2
        const val FG_LAYER = 3
        const val TAG = "PocketView"
        private val BANNER_COLOR = Color.rgb(255, 176, 0)
        /** The right stick's dead zone (of its full tilt), and how fast it
         *  scrolls at full tilt, in dp a second. */
        private const val STICK_DEAD_ZONE = 0.15f
        private const val STICK_SPEED_DP = 1600f

        /** A notice over every window while an automated test drives the app
         *  (a debug build's TEST_BANNER broadcast, MainActivity); null for
         *  none. Read on the draw thread. */
        @Volatile var testBanner: String? = null
            set(value) {
                field = value
                synchronized(views) {
                    views.removeAll { it.get() == null }
                    views.forEach { it.get()?.redraw() }
                }
            }
        /** Longest side an image is kept at; larger ones are decoded smaller. */
        private const val MAX_IMAGE_SIDE = 2048

        /** Decoded images by asset id, with the scale from source pixels to the
         *  bitmap's (the ops address source pixels). Shared by every view. */
        private val images = ConcurrentHashMap<String, Pair<Bitmap, Float>>()
        private val decoding = ConcurrentHashMap.newKeySet<String>()
        private val decoder = Executors.newSingleThreadExecutor { r -> Thread(r, "image-decode") }
        private val views = mutableListOf<WeakReference<PocketView>>()

        /** Where every window's frames are parsed and drawn, in turn. */
        private val drawHandler by lazy {
            android.os.Handler(android.os.HandlerThread("pocket-draw").apply { start() }.looper)
        }

        private fun loadAsset(id: String, path: String, temp: Boolean) {
            if (images.containsKey(id) || !decoding.add(id)) return
            decoder.execute {
                try {
                    var scale = 1f
                    val src = ImageDecoder.createSource(File(path))
                    val bmp = ImageDecoder.decodeBitmap(src) { dec, info, _ ->
                        val w = info.size.width; val h = info.size.height
                        val longest = maxOf(w, h)
                        if (longest > MAX_IMAGE_SIDE) {
                            scale = MAX_IMAGE_SIDE.toFloat() / longest
                            dec.setTargetSize((w * scale).toInt().coerceAtLeast(1), (h * scale).toInt().coerceAtLeast(1))
                        }
                        dec.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
                    }
                    images[id] = Pair(bmp, scale)
                    Log.i(TAG, "image $id: ${bmp.width}x${bmp.height} (scale $scale)")
                } catch (e: Exception) {
                    Log.w(TAG, "cannot decode $path: $e")
                } finally {
                    decoding.remove(id)
                    if (temp) File(path).delete()
                }
                synchronized(views) {
                    views.removeAll { it.get() == null }
                    views.forEach { it.get()?.redraw() }
                }
            }
        }
    }
}
