package dev.xefm.pocket

import android.app.Activity
import android.app.Presentation
import android.content.Context
import android.hardware.display.DisplayManager
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.os.Environment
import android.provider.Settings
import android.os.Looper
import android.os.Process
import android.os.SystemClock
import android.os.Build
import android.util.Log
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.widget.LinearLayout
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONObject
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors

/** One per surface; called from Python (Chaquopy) on the PuiKit UI thread. */
class Bridge(private val activity: MainActivity, private val view: PocketView,
             private val onClose: () -> Unit = {},
             private val onResize: ((Double) -> Unit)? = null) {
    fun onMessage(text: String) {
        // A frame goes to the view unparsed: its draw thread parses the newest
        // and draws it, and Python goes on at once - parsing 100+ KB of JSON
        // here held PuiKit's UI thread, which waits for this call (xefm#1034).
        if (text.startsWith("{\"type\":\"frame\"") || text.startsWith("{\"type\": \"frame\"")) {
            view.onFrameText(text)
            return
        }
        if (text.startsWith("{\"type\":\"defs\"")) {
            view.onDefsText(text)       // the draw thread reads it, before the frame
            return
        }
        val msg = JSONObject(text)
        when (msg.optString("type")) {
            "close" -> activity.runOnUiThread(onClose)
            // main_window.hide(): to the back, as the system's Back does at an
            // app's root; the app keeps running.
            "hide" -> activity.runOnUiThread { activity.moveTaskToBack(true) }
            // WindowHandle.resize_to_px(): a docked window's height, in dp
            // (one on a screen of its own fills that screen).
            "resize_to" -> onResize?.let { r -> activity.runOnUiThread { r(msg.optDouble("h", 0.0)) } }
            "open_url" -> activity.runOnUiThread { activity.openUrl(msg.getString("url")) }
            "clipboard" -> activity.runOnUiThread { activity.setClipboard(msg.optString("text")) }
            "notify" -> activity.runOnUiThread { activity.notify(msg.optString("title"), msg.optString("text")) }
            "soft_keyboard" -> activity.runOnUiThread { activity.setSoftKeyboard(view, msg.optBoolean("visible")) }
            // main_window.update_platform_options({"android": {"screen": id}}).
            "place_main" -> activity.runOnUiThread { activity.placeMain(msg.getString("screen")) }
            // Backend.set_background(Shader): the scene behind the main window.
            "background" -> activity.runOnUiThread { activity.setBackground(msg) }
            // Backend.set_system_bar_color: the band under the status bar.
            "system_bar_color" -> activity.runOnUiThread { activity.setSystemBarColor(msg.optJSONArray("color")) }
            // Backend.set_foreground(Shader): a scene over the main window.
            "foreground" -> activity.runOnUiThread { activity.setForeground(msg) }
            // Backend.set_scene_budget: each scene's share of the GPU.
            "budget" -> activity.runOnUiThread { activity.setBudget(msg) }
            // Backend.set_post_effect: the effect over the main window.
            "posteffect" -> activity.runOnUiThread { activity.setPostEffect(msg) }
            "background_work" -> activity.runOnUiThread {
                activity.backgroundWork(msg.optBoolean("active"), msg.optString("text"))
            }
            else -> view.onPythonMessage(msg)
        }
    }

    /** get_clipboard(): Android's clipboard, read on the main thread. */
    fun getClipboard(): String = activity.readClipboard()

    /** Where a secondary window goes (spec: {"display": null|"secondary"|"main", "h": dp}). */
    fun openWindow(windowId: String, spec: String): Bridge? = activity.openWindow(windowId, JSONObject(spec))
}

class MainActivity : Activity() {
    private lateinit var top: PocketView
    private lateinit var root: LinearLayout
    private lateinit var background: SceneLayer
    /** A scene over everything (Backend.set_foreground): the top layer. */
    private lateinit var foreground: SceneLayer
    /** The post effect's overlaid parts, over the UI layer (EffectLayer). */
    private val effect = EffectLayer()
    private var py: PyObject? = null
    private val presentations = mutableListOf<Presentation>()
    /** Each Presentation's view (the control panel moves it while the keyboard is up). */
    private val presentationViews = mutableMapOf<Presentation, PocketView>()
    private val screens by lazy { ScreenLayout(this) }
    /** A debug build's TEST_BANNER receiver (registered only there). */
    private var testBannerReceiver: android.content.BroadcastReceiver? = null
    /** The display the activity was on at the last look (it can be moved). */
    private var lastDisplayId = android.view.Display.DEFAULT_DISPLAY

    /** Input goes to Python on this thread, never on the main thread: the main
     *  thread must not wait for the GIL while Python renders (or while Python
     *  waits for the main thread to open a window). */
    private val pyInput = Executors.newSingleThreadExecutor { r -> Thread(r, "py-input") }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val tCreate = SystemClock.uptimeMillis()
        top = PocketView(this, "top")
        // The main window fills what docked windows leave (see openWindow).
        root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        // A theme's shader background and post effect run on a surface under the
        // main window's layers (SceneLayer, EffectLayer), the size of the main window.
        background = SceneLayer(this, "background", PocketView.BG_LAYER, transparent = false)
        foreground = SceneLayer(this, "foreground", PocketView.FG_LAYER, transparent = true)
        val panes = android.widget.FrameLayout(this)
        val fill = android.widget.FrameLayout.LayoutParams.MATCH_PARENT
        panes.addView(top, android.widget.FrameLayout.LayoutParams(fill, fill))
        root.addView(panes, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f))
        setContentView(root)
        root.setOnApplyWindowInsetsListener { _, insets -> fitUnderStatusBar(insets); insets }
        top.onUserInput = { background.noteInput(); effect.noteInput(); foreground.noteInput() }
        // The main window's layers under its PocketView: background, then (over
        // the UI layer) the post effect's.
        top.onLayerHost = { sc, w, h ->
            background.host(sc, w, h); effect.host(sc, w, h); foreground.host(sc, w, h)
        }
        if (intent.hasExtra("bg_time"))
            background.holdAt(intent.getFloatExtra("bg_time", 0f).toDouble(),
                              intent.getFloatExtra("bg_seed", 0f).toDouble())
        immersive()
        top.requestFocus()
        top.onFirstFrame = {
            val now = SystemClock.uptimeMillis()
            Log.i(TAG, "first frame: ${now - Process.getStartUptimeMillis()} ms after process start, " +
                "${now - tCreate} ms after onCreate")
        }

        // Back (button, gesture, or a pad that sends it) is the app's to
        // answer: XeFM closes what is on top, or hides itself.
        if (Build.VERSION.SDK_INT >= 33) {
            onBackInvokedDispatcher.registerOnBackInvokedCallback(
                android.window.OnBackInvokedDispatcher.PRIORITY_DEFAULT) { sendBack() }
        }
        listenForTestBanner()
        Perf.enabled = (applicationInfo.flags and android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE) != 0
        askForAllFilesAccess()
        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) !=
                android.content.pm.PackageManager.PERMISSION_GRANTED)
            requestPermissions(arrayOf(android.Manifest.permission.POST_NOTIFICATIONS), 1)
        if (!Python.isStarted()) Python.start(AndroidPlatform(this))
        Log.i(TAG, "Python.start done ${SystemClock.uptimeMillis() - tCreate} ms after onCreate")
        val main = Python.getInstance().getModule("pocket_main")
        py = main
        top.deliver = { msg -> pyInput.execute { main.callAttr("deliver", "main", msg) } }
        top.onHello = { reportScreens(); reportKeyboard(resources.configuration) }
        (getSystemService(Context.DISPLAY_SERVICE) as DisplayManager).registerDisplayListener(
            object : DisplayManager.DisplayListener {
                override fun onDisplayAdded(id: Int) = reportScreens()
                override fun onDisplayRemoved(id: Int) = reportScreens()
                override fun onDisplayChanged(id: Int) {}
            }, null)
        lastDisplayId = hereId()
        placeActivity()
        val mode = intent.getStringExtra("mode") ?: "xefm"
        Thread({
            try {
                main.callAttr("run", Bridge(this, top), mode, filesDir.absolutePath,
                    intent.getStringExtra("display"),
                    Environment.getExternalStorageDirectory().absolutePath,
                    intent.getStringExtra("left"), intent.getStringExtra("right"))
            } catch (e: Throwable) {
                Log.e(TAG, "python app died", e)
            }
            runOnUiThread { finish() }
        }, "puikit-ui").start()
    }

    /** Open a surface for a PuiKit secondary window. Called on the PuiKit UI
     *  thread; the surface is built on the main thread. Placement:
     *  display=null -> the presentation display if there is one, else docked;
     *  "secondary" -> presentation display or nothing; "main" -> docked. */
    fun openWindow(windowId: String, spec: JSONObject): Bridge? {
        if (Looper.myLooper() == Looper.getMainLooper()) return openWindowOnMain(windowId, spec)
        var result: Bridge? = null
        val done = CountDownLatch(1)
        runOnUiThread { result = openWindowOnMain(windowId, spec); done.countDown() }
        done.await()
        return result
    }

    private fun openWindowOnMain(windowId: String, spec: JSONObject): Bridge? {
        val want = if (spec.isNull("display")) null else spec.getString("display")
        val dm = getSystemService(Context.DISPLAY_SERVICE) as DisplayManager
        val display = if (want == "main") null else secondaryDisplay()
        if (display == null && want == "secondary") return null
        val main = py!!
        if (display != null && display.displayId == android.view.Display.DEFAULT_DISPLAY) {
            // The panes are on the other screen; a Presentation cannot reach
            // the default display, an activity of its own can.
            val focusable = spec.optBoolean("focusable", true)
            val view = PocketView(createDisplayContext(display), windowId)
            view.onUserInput = { background.noteInput(); effect.noteInput(); foreground.noteInput() }
            if (!focusable) { view.isFocusable = false; view.isFocusableInTouchMode = false }
            view.deliver = { msg -> pyInput.execute { main.callAttr("deliver", windowId, msg) } }
            val close = SurfaceActivity.open(this, display, focusable,
                onShown = if (focusable) null else ({ takeFocusBack() })) { view }
            Log.i(TAG, "window $windowId on display ${display.displayId} (${display.name}), own activity")
            return Bridge(this, view, close)
        }
        if (display != null) {
            val presentation = Presentation(this, display)
            val focusable = spec.optBoolean("focusable", true)
            if (!focusable) {
                // Touch only: the keyboard (and a gamepad) stays with the main window.
                presentation.window?.addFlags(android.view.WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE)
            }
            val view = PocketView(presentation.context, windowId)
            view.onUserInput = { background.noteInput(); effect.noteInput(); foreground.noteInput() }
            if (!focusable) { view.isFocusable = false; view.isFocusableInTouchMode = false }
            view.deliver = { msg -> pyInput.execute { main.callAttr("deliver", windowId, msg) } }
            presentation.setContentView(view)
            presentation.show()
            presentations += presentation
            presentationViews[presentation] = view
            Log.i(TAG, "window $windowId on display ${display.displayId} (${display.name})")
            // onClose by name: a trailing lambda would land in onResize (its
            // implicit `it` fits (Double) -> Unit) and never dismiss anything.
            return Bridge(this, view, onClose = {
                presentation.dismiss(); presentations -= presentation; presentationViews -= presentation
            })
        }
        // Docked along the bottom of the main screen, the requested height tall.
        val view = PocketView(this, windowId)
        view.onUserInput = { background.noteInput(); effect.noteInput(); foreground.noteInput() }
        if (!spec.optBoolean("focusable", true)) { view.isFocusable = false; view.isFocusableInTouchMode = false }
        view.deliver = { msg -> pyInput.execute { main.callAttr("deliver", windowId, msg) } }
        val asked = kotlin.math.ceil(spec.optDouble("h", 200.0) * resources.displayMetrics.density).toInt()
        docked[view] = asked
        val heightPx = dockedHeight(asked)
        root.addView(view, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, heightPx))
        Log.i(TAG, "window $windowId docked on the main screen, $heightPx px tall")
        return Bridge(this, view, { root.removeView(view); docked.remove(view) }) { hDp ->
            docked[view] = kotlin.math.ceil(hDp * resources.displayMetrics.density).toInt().coerceAtLeast(1)
            val lp = view.layoutParams
            lp.height = dockedHeight(docked.getValue(view))
            view.layoutParams = lp
        }
    }

    /** The "background" message: a scene to run behind the panes, or none. */
    fun setBackground(msg: JSONObject) {
        val on = msg.optString("kind") in setOf("shader", "graph")
        top.transparentBackground = on
        background.setShader(msg)
    }

    /** The "foreground" message: a scene over everything, or none. */
    fun setForeground(msg: JSONObject) = foreground.setShader(msg)

    fun setBudget(msg: JSONObject) {
        background.setBudget(msg.optDouble("background", 0.25))
        foreground.setBudget(msg.optDouble("foreground", 0.25))
    }

    /** The "posteffect" message: the colour (tint, glow, bloom) is the UI's
     *  own, the scanlines, vignette and roll are the effect layer's, and
     *  drop_shadow is drawn with the text. Flicker is not drawn (macOS draws
     *  none). */
    fun setPostEffect(msg: JSONObject) {
        val on = msg.optBoolean("on")
        fun f(k: String) = if (on) msg.optDouble(k, 0.0).toFloat() else 0f
        top.textShadow = f("drop_shadow")
        val tint = if (!on) null
            else msg.optJSONArray("tint")?.let { t -> FloatArray(3) { (t.optDouble(it, 0.0) / 255.0).toFloat() } }
        val bloom = f("bloom")
        top.colorEffect = if (!on) null else PocketView.ColorEffect(tint, f("glow"), bloom,
            if (f("scanline") > 0f) minOf(bloom * 18f, 2f) else bloom * 18f)
        effect.density = resources.displayMetrics.density
        effect.set(f("scanline"), f("vignette"), f("roll"), tint)
    }

    // --- the platform's services (PuiKit's open_url, clipboard, notifications) ---

    fun openUrl(url: String) {
        val intent = if (url.startsWith("/")) {
            Intent(Intent.ACTION_VIEW).setDataAndType(PocketProvider.uriFor(packageName, url),
                PocketProvider.mimeOf(url))
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION)
        } else Intent(Intent.ACTION_VIEW, Uri.parse(url))
        try {
            startActivity(Intent.createChooser(intent, null))
        } catch (e: Exception) {
            Log.w(TAG, "no app opens $url", e)
            android.widget.Toast.makeText(this, R.string.no_app_opens, android.widget.Toast.LENGTH_SHORT).show()
        }
    }

    private val clipboard by lazy { getSystemService(android.content.ClipboardManager::class.java) }

    fun setClipboard(text: String) {
        clipboard.setPrimaryClip(android.content.ClipData.newPlainText("XeFM", text))
    }

    fun readClipboard(): String {
        if (Looper.myLooper() == Looper.getMainLooper())
            return clipboard.primaryClip?.getItemAt(0)?.coerceToText(this)?.toString() ?: ""
        var text = ""
        val done = CountDownLatch(1)
        runOnUiThread { text = readClipboard(); done.countDown() }
        done.await()
        return text
    }

    private var notificationId = 100

    fun notify(title: String, text: String) {
        val nm = getSystemService(android.app.NotificationManager::class.java)
        if (nm.getNotificationChannel("events") == null)
            nm.createNotificationChannel(android.app.NotificationChannel("events", "XeFM",
                android.app.NotificationManager.IMPORTANCE_DEFAULT))
        val open = android.app.PendingIntent.getActivity(this, notificationId,
            Intent(this, MainActivity::class.java).putExtra("notification_clicked", true),
            android.app.PendingIntent.FLAG_IMMUTABLE)
        nm.notify(notificationId++, android.app.Notification.Builder(this, "events")
            .setSmallIcon(android.R.drawable.stat_notify_more)
            .setContentTitle(title).setContentText(text)
            .setContentIntent(open).setAutoCancel(true).build())
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (intent.getBooleanExtra("notification_clicked", false))
            top.deliver?.invoke("""{"type":"notification_clicked"}""")
    }

    fun backgroundWork(active: Boolean, text: String) {
        val service = Intent(this, WorkService::class.java).putExtra("text", text)
        if (!active) { stopService(service); return }
        try {
            startForegroundService(service)
        } catch (e: IllegalStateException) {
            // ForegroundServiceStartNotAllowedException: started from the
            // background, or Android 15's dataSync budget is used up. The job
            // still runs; only the keep-alive is missing until the app is
            // brought back.
            android.util.Log.w("WorkService", "no foreground service: ${e.message}")
        }
    }

    /** The second screen, or null: none, or `--ez single true` (testing the
     *  single-screen layout on a two-screen emulator). */
    private fun secondaryDisplay(): android.view.Display? {
        if (intent.getBooleanExtra("single", false)) return null
        return screens.otherThan(hereId())
    }

    /** Bring the panes' task to the front again: the focused screen follows,
     *  and keys and the gamepad reach the panes. */
    /** Puts the control panel back in its Presentation, while the platform keyboard is up. */
    private var imeHostClose: (() -> Unit)? = null

    /** Backend.set_soft_keyboard: the platform keyboard, for the panes.
     *  Android opens it on the screen that holds the focus, which a
     *  Presentation cannot take, and under a Presentation's window - with
     *  the control panel on a screen of its own the keyboard opened over the
     *  panes, or hidden under the panel. So while it is up the panel's view
     *  moves into an activity on its screen, which takes that screen's focus
     *  and lies under the keyboard; what it types goes to the panes. The
     *  panel gives up the rows the keyboard reports covering (none, when the
     *  keyboard is pinned or floating: it then draws over the panel). */
    fun setSoftKeyboard(main: PocketView, visible: Boolean) {
        imeHostClose?.let { close ->
            imeHostClose = null
            close()
            if (!visible) {
                takeFocusBack()
                return
            }
        }
        val panel = presentations.firstOrNull { it.display.displayId != hereId() }
        val view = panel?.let { presentationViews[it] }
        if (!visible || panel == null || view == null) {
            main.setSoftKeyboard(visible)
            return
        }
        val wasFocusable = view.isFocusable
        val frame = android.widget.FrameLayout(createDisplayContext(panel.display))
        frame.setOnApplyWindowInsetsListener { _, insets ->
            val ime = insets.getInsets(android.view.WindowInsets.Type.ime()).bottom
            (view.layoutParams as? android.widget.FrameLayout.LayoutParams)?.let { lp ->
                if (view.parent === frame && lp.bottomMargin != ime) { lp.bottomMargin = ime; view.layoutParams = lp }
            }
            insets
        }
        var moved = false
        var closed = false
        var close: (() -> Unit)? = null
        imeHostClose = {
            closed = true
            if (moved) {
                view.setSoftKeyboard(false)
                view.typingTo = null
                view.snapshot { bmp ->
                    // The keyboard's window keeps a picture of the panel
                    // until the Presentation has drawn it again.
                    val hand = {
                        frame.removeView(view)
                        view.isFocusable = wasFocusable
                        view.isFocusableInTouchMode = wasFocusable
                        panel.setContentView(view)
                        panel.show()
                        frame.postDelayed({ close?.invoke() }, HANDOVER_MS)
                        Unit
                    }
                    if (bmp == null) hand()
                    else {
                        frame.addView(still(frame.context, bmp))
                        // The view goes once the picture is on screen.
                        afterFrame(frame, hand)
                    }
                }
            } else {
                close?.invoke()
            }
        }
        // The new window is transparent (ImeHostActivity): the panel shows
        // through it until the view moves in, and then the Presentation keeps
        // a picture of the panel until the view has drawn in its new window -
        // a SurfaceView gets a new surface there, blank meanwhile. Hidden at
        // once, the screen showed what lay under both for a moment, a flash.
        close = SurfaceActivity.open(this, panel.display, focusable = true, cls = ImeHostActivity::class.java,
            onShown = {
                if (!closed && !moved) {
                    moved = true
                    view.snapshot { bmp ->
                        if (closed) return@snapshot
                        val hand = {
                            view.typingTo = main.deliver
                            view.isFocusable = true
                            view.isFocusableInTouchMode = true
                            (view.parent as? android.view.ViewGroup)?.removeView(view)
                            frame.addView(view, android.widget.FrameLayout.LayoutParams(
                                android.view.ViewGroup.LayoutParams.MATCH_PARENT,
                                android.view.ViewGroup.LayoutParams.MATCH_PARENT))
                            view.setSoftKeyboard(true)
                            frame.postDelayed({ if (!closed) panel.hide() }, HANDOVER_MS)
                            Unit
                        }
                        val host = view.parent as? android.view.ViewGroup
                        if (bmp == null || host == null) hand()
                        else {
                            // The picture goes over the view, and the view
                            // leaves once it is on screen.
                            host.addView(still(panel.context, bmp))
                            afterFrame(host) { if (!closed) hand() }
                        }
                    }
                }
            }) { frame }
    }

    /** `then` once the frame `view`'s window draws next is on screen. */
    private fun afterFrame(view: android.view.View, then: () -> Unit) {
        var done = false
        val once = { if (!done) { done = true; then() } }
        view.viewTreeObserver.registerFrameCommitCallback { view.post(once) }
        view.invalidate()
        view.postDelayed(once, 100)   // no frame drawn after all
    }

    /** A picture of the panel, drawn as it was: it stands in for the view
     *  in the window it is leaving. */
    private fun still(ctx: android.content.Context, bmp: android.graphics.Bitmap) = android.widget.ImageView(ctx).apply {
        bmp.density = android.graphics.Bitmap.DENSITY_NONE   // pixel for pixel
        setImageBitmap(bmp)
        scaleType = android.widget.ImageView.ScaleType.MATRIX
        layoutParams = android.widget.FrameLayout.LayoutParams(
            android.view.ViewGroup.LayoutParams.MATCH_PARENT, android.view.ViewGroup.LayoutParams.MATCH_PARENT)
    }

    private fun takeFocusBack() {
        try {
            getSystemService(android.app.ActivityManager::class.java).moveTaskToFront(taskId, 0)
        } catch (e: SecurityException) {
            Log.w(TAG, "focus not taken back: ${e.message}")
        }
    }

    private fun hereId(): Int = display?.displayId ?: android.view.Display.DEFAULT_DISPLAY

    // --- screens: where the panes go (XeFM decides, ScreenLayout names) ------

    /** Put the activity on `target`. A move is no new activity
     *  (configChanges in the manifest): the views resize and
     *  onConfigurationChanged reports the screens again. */
    private fun moveTo(target: android.view.Display) {
        if (target.displayId == hereId()) return
        try {
            val options = android.app.ActivityOptions.makeBasic().setLaunchDisplayId(target.displayId)
            startActivity(Intent(this, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), options.toBundle())
            Log.i(TAG, "moving to display ${target.displayId}")
        } catch (e: Exception) {
            // A screen that takes no activities: the panes stay where they are.
            Log.w(TAG, "cannot move to display ${target.displayId}: ${e.message}")
        }
    }

    /** At start: where the panes were last put, before the first frame. */
    private fun placeActivity() {
        screens.lastMain()?.let { moveTo(it) }
    }

    /** main_window.update_platform_options: the panes to that screen, remembered for the next start. */
    fun placeMain(id: String) {
        val target = screens.byId(id) ?: run { Log.w(TAG, "no screen $id"); return }
        screens.rememberMain(id)
        moveTo(target)
    }

    /** Backend.hardware_keyboard(): a physical keyboard attached (and open). */
    private fun reportKeyboard(c: android.content.res.Configuration) {
        // `--ez no_keyboard true`: the emulator's host keyboard counts as a
        // physical one; this lets the one-screen panel be seen there.
        val present = !intent.getBooleanExtra("no_keyboard", false) &&
            c.keyboard == android.content.res.Configuration.KEYBOARD_QWERTY &&
            c.hardKeyboardHidden == android.content.res.Configuration.HARDKEYBOARDHIDDEN_NO
        top.deliver?.invoke("""{"type":"hardware_keyboard","present":$present}""")
    }

    override fun onConfigurationChanged(newConfig: android.content.res.Configuration) {
        super.onConfigurationChanged(newConfig)
        reportKeyboard(newConfig)
        if (hereId() != lastDisplayId) {
            // Moved to the other screen: the screens' order (and the panel's
            // place) changed; XeFM opens the panel again where it belongs.
            Log.i(TAG, "now on display ${hereId()}")
            lastDisplayId = hereId()
            immersive()
            reportScreens()
        }
    }

    /** Backend.screen_frames(): each screen's size in dp, the main one first. */
    // --- a foldable half open on a table (Jetpack WindowManager) ---------------
    //
    // Half open with the fold across the screen (the "tabletop" posture), one
    // display is two: the half standing up and the half lying flat - a
    // dual-screen handheld. The screens are reported so (XeFM then gives the
    // control panel a screen of its own, unfolded) and a docked window fills the
    // flat half below the fold; the panes keep the upright half. Fully open or
    // closed, the display is one screen again.

    /** The fold's bounds in the window while in the tabletop posture, else null. */
    private var tabletop: android.graphics.Rect? = null
    /** Docked windows and the height (px) each asked for. */
    private val docked = LinkedHashMap<PocketView, Int>()
    private var foldTracker: androidx.window.java.layout.WindowInfoTrackerCallbackAdapter? = null
    private val foldListener = androidx.core.util.Consumer<androidx.window.layout.WindowLayoutInfo> { info ->
        val fold = info.displayFeatures.filterIsInstance<androidx.window.layout.FoldingFeature>().firstOrNull {
            it.state == androidx.window.layout.FoldingFeature.State.HALF_OPENED &&
                it.orientation == androidx.window.layout.FoldingFeature.Orientation.HORIZONTAL
        }
        val bounds = fold?.bounds?.let { android.graphics.Rect(it) }
        if (bounds != tabletop) {
            tabletop = bounds
            Log.i(TAG, if (bounds != null) "tabletop: fold at $bounds" else "not tabletop")
            for ((view, asked) in docked) {
                val lp = view.layoutParams
                lp.height = dockedHeight(asked)
                view.layoutParams = lp
            }
            reportScreens()
        }
    }

    /** A docked window's height: the flat half in the tabletop posture. */
    private fun dockedHeight(asked: Int): Int =
        tabletop?.let { maxOf(1, window.decorView.height - it.bottom) } ?: asked

    private fun reportScreens() {
        immersive()
        root.requestApplyInsets()
        val screens = org.json.JSONArray()
        val d = resources.displayMetrics
        val fold = tabletop
        val height = window.decorView.height.takeIf { it > 0 } ?: d.heightPixels
        if (fold != null) {
            // The upright half, then the flat half: two screens of one display.
            screens.put(org.json.JSONArray().put(d.widthPixels / d.density.toDouble()).put(fold.top / d.density.toDouble()))
            screens.put(org.json.JSONArray().put(d.widthPixels / d.density.toDouble())
                .put((height - fold.bottom) / d.density.toDouble()))
            top.deliver?.invoke(JSONObject().put("type", "displays").put("screens", screens)
                .put("device", this.screens.describe(hereId())).toString())
            return
        }
        screens.put(org.json.JSONArray().put(d.widthPixels / d.density.toDouble()).put(d.heightPixels / d.density.toDouble()))
        secondaryDisplay()?.let { disp ->
            val m = android.util.DisplayMetrics()
            @Suppress("DEPRECATION") disp.getRealMetrics(m)
            screens.put(org.json.JSONArray().put(m.widthPixels / m.density.toDouble()).put(m.heightPixels / m.density.toDouble()))
        }
        top.deliver?.invoke(JSONObject().put("type", "displays").put("screens", screens)
            .put("device", this.screens.describe(hereId())).toString())
    }

    /** Shared storage by plain path needs "All files access"; without it XeFM
     *  sees only the app's own directories. Asked once per start until given. */
    private fun askForAllFilesAccess() {
        if (Environment.isExternalStorageManager()) return
        Log.i(TAG, "asking for all files access")
        try {
            startActivity(Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                Uri.parse("package:$packageName")))
        } catch (e: Exception) {
            Log.w(TAG, "cannot open the all-files-access setting", e)
        }
    }

    /** One screen, not folded: the panes share it with everything else, as
     *  any app's window does, so the status bar stays. */
    private fun oneScreen(): Boolean = secondaryDisplay() == null && tabletop == null

    /** Drawn to the screen's edges. The navigation bar comes back on an edge
     *  swipe only; the status bar (the clock, notifications, signal, battery)
     *  stays on one screen, and the window starts under it, on a band of the
     *  menu bar's colour (fitUnderStatusBar, setSystemBarColor).
     *  Two screens are all the panes' and the panel's: no bars at all. */
    private fun immersive() {
        window.setDecorFitsSystemWindows(false)
        val status = oneScreen()
        if (status) {
            window.clearFlags(android.view.WindowManager.LayoutParams.FLAG_FULLSCREEN)
            @Suppress("DEPRECATION")
            window.statusBarColor = android.graphics.Color.TRANSPARENT
        }
        window.insetsController?.let {
            if (status) {
                it.hide(WindowInsets.Type.navigationBars())
                it.show(WindowInsets.Type.statusBars())
            } else {
                it.hide(WindowInsets.Type.systemBars())
            }
            it.systemBarsBehavior = WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        }
    }

    /** Where the status bar stays (one screen), the window starts under it:
     *  the root is padded by its height, and the band shows the root's colour
     *  (setSystemBarColor). The hidden navigation bar's edge is kept clear
     *  too: a swipe brings the bar (or the gesture handle) back over that
     *  edge, where it would cover the bottom row and take its swipes. Its
     *  size is read ignoring visibility, so the padding holds still while the
     *  bar comes and goes. */
    private fun fitUnderStatusBar(insets: WindowInsets) {
        val one = oneScreen()
        val top = if (one) insets.getInsets(WindowInsets.Type.statusBars()).top else 0
        val nav = if (one) insets.getInsetsIgnoringVisibility(WindowInsets.Type.navigationBars())
                  else android.graphics.Insets.NONE
        if (root.paddingTop != top || root.paddingLeft != nav.left ||
            root.paddingRight != nav.right || root.paddingBottom != nav.bottom) {
            Log.i(TAG, "status bar over the window: $top px, navigation bar: " +
                "${nav.left}/${nav.right}/${nav.bottom} px (left/right/bottom)")
            root.setPadding(nav.left, top, nav.right, nav.bottom)
        }
    }

    /** Backend.set_system_bar_color: the band under the status bar, and its
     *  icons dark over a light colour, light over a dark one. */
    fun setSystemBarColor(rgb: org.json.JSONArray?) {
        val light = android.view.WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
        if (rgb == null || rgb.length() < 3) {
            root.setBackgroundColor(android.graphics.Color.BLACK)
            window.insetsController?.setSystemBarsAppearance(0, light)
            return
        }
        val r = rgb.getInt(0); val g = rgb.getInt(1); val b = rgb.getInt(2)
        root.setBackgroundColor(android.graphics.Color.rgb(r, g, b))
        val luma = 0.299 * r + 0.587 * g + 0.114 * b
        window.insetsController?.setSystemBarsAppearance(if (luma > 150) light else 0, light)
    }

    private fun sendBack() {
        top.deliver?.invoke(JSONObject().put("type", "key").put("key", "BrowserBack")
            .put("mods", JSONObject()).toString())
    }

    @Deprecated("API < 33 path; 33+ uses OnBackInvokedDispatcher")
    override fun onBackPressed() = sendBack()

    // The panes out of sight (Back, Home, another app): the control panel on
    // the other screen goes too, leaving that screen to Android, and comes
    // back with them.
    override fun onStart() {
        super.onStart()
        top.deliver?.invoke("""{"type":"visibility","visible":true}""")
        background.onResume()
        effect.noteInput()
        foreground.onResume()
        foldTracker = androidx.window.java.layout.WindowInfoTrackerCallbackAdapter(
            androidx.window.layout.WindowInfoTracker.getOrCreate(this)).also {
            it.addWindowLayoutInfoListener(this, mainExecutor, foldListener)
        }
        presentations.forEach { it.show() }
        if (SurfaceActivity.bringAllToFront(this)) takeFocusBack()
    }

    override fun onStop() {
        top.deliver?.invoke("""{"type":"visibility","visible":false}""")
        background.onPause()
        effect.onPause()
        foreground.onPause()
        foldTracker?.removeWindowLayoutInfoListener(foldListener)
        foldTracker = null
        presentations.forEach { it.hide() }
        SurfaceActivity.sendAllToBack()
        super.onStop()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) immersive()
    }

    /** A debug build only: `adb shell am broadcast -a dev.xefm.pocket.TEST_BANNER
     *  --es text "..."` puts a notice over every window (PocketView.testBanner)
     *  while an automated test drives the device, so the person holding it
     *  knows not to touch it; no text (or empty) takes it away. A release build
     *  never registers it. android_app/test_banner.sh sends it. */
    private fun listenForTestBanner() {
        if ((applicationInfo.flags and android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE) == 0) return
        val receiver = object : android.content.BroadcastReceiver() {
            override fun onReceive(context: Context, intent: Intent) {
                val text = intent.getStringExtra("text")?.takeIf { it.isNotEmpty() }
                PocketView.testBanner = text
                Log.w(TAG, "test banner: ${text ?: "(off)"}")
            }
        }
        val filter = android.content.IntentFilter(TEST_BANNER)
        // Exported: adb's shell sends it, from outside the app.
        if (Build.VERSION.SDK_INT >= 33) registerReceiver(receiver, filter, Context.RECEIVER_EXPORTED)
        else registerReceiver(receiver, filter)
        testBannerReceiver = receiver
    }

    override fun onDestroy() {
        testBannerReceiver?.let { unregisterReceiver(it) }
        PocketView.testBanner = null
        py?.callAttr("quit")
        presentations.forEach { it.dismiss() }
        pyInput.shutdown()
        super.onDestroy()
    }

    companion object {
        const val TAG = "PocketMain"
        /** The debug build's broadcast for the automated-test notice. */
        const val TEST_BANNER = "dev.xefm.pocket.TEST_BANNER"
        /** How long (ms) the window the panel left keeps its picture: long
         *  enough for the view to have drawn in the other. */
        const val HANDOVER_MS = 300L
    }
}
