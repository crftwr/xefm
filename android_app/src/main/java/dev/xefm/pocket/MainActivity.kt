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
        val msg = JSONObject(text)
        when (msg.optString("type")) {
            "close" -> activity.runOnUiThread(onClose)
            // hide_main_window(): to the back, as the system's Back does at an
            // app's root; the app keeps running.
            "hide" -> activity.runOnUiThread { activity.moveTaskToBack(true) }
            // WindowHandle.resize_to_px(): a docked window's height, in dp
            // (one on a screen of its own fills that screen).
            "resize_to" -> onResize?.let { r -> activity.runOnUiThread { r(msg.optDouble("h", 0.0)) } }
            "open_url" -> activity.runOnUiThread { activity.openUrl(msg.getString("url")) }
            "clipboard" -> activity.runOnUiThread { activity.setClipboard(msg.optString("text")) }
            "notify" -> activity.runOnUiThread { activity.notify(msg.optString("title"), msg.optString("text")) }
            "soft_keyboard" -> activity.runOnUiThread { view.setSoftKeyboard(msg.optBoolean("visible")) }
            // Backend.choose_screens(): the chooser on each screen.
            "choose_screens" -> activity.runOnUiThread { activity.chooseScreens() }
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
    private var py: PyObject? = null
    private val presentations = mutableListOf<Presentation>()
    private val screens by lazy { ScreenLayout(this) }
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
        root.addView(top, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f))
        setContentView(root)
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
            if (!focusable) { view.isFocusable = false; view.isFocusableInTouchMode = false }
            view.deliver = { msg -> pyInput.execute { main.callAttr("deliver", windowId, msg) } }
            presentation.setContentView(view)
            presentation.show()
            presentations += presentation
            Log.i(TAG, "window $windowId on display ${display.displayId} (${display.name})")
            // onClose by name: a trailing lambda would land in onResize (its
            // implicit `it` fits (Double) -> Unit) and never dismiss anything.
            return Bridge(this, view, onClose = { presentation.dismiss(); presentations -= presentation })
        }
        // Docked along the bottom of the main screen, the requested height tall.
        val view = PocketView(this, windowId)
        if (!spec.optBoolean("focusable", true)) { view.isFocusable = false; view.isFocusableInTouchMode = false }
        view.deliver = { msg -> pyInput.execute { main.callAttr("deliver", windowId, msg) } }
        val heightPx = kotlin.math.ceil(spec.optDouble("h", 200.0) * resources.displayMetrics.density).toInt()
        root.addView(view, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, heightPx))
        Log.i(TAG, "window $windowId docked on the main screen, $heightPx px tall")
        return Bridge(this, view, { root.removeView(view) }) { hDp ->
            val lp = view.layoutParams
            lp.height = kotlin.math.ceil(hDp * resources.displayMetrics.density).toInt().coerceAtLeast(1)
            view.layoutParams = lp
        }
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
            android.widget.Toast.makeText(this, "No app opens this", android.widget.Toast.LENGTH_SHORT).show()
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
        if (active) startForegroundService(service) else stopService(service)
    }

    /** The second screen, or null: none, or `--ez single true` (testing the
     *  single-screen layout on a two-screen emulator). */
    private fun secondaryDisplay(): android.view.Display? {
        if (intent.getBooleanExtra("single", false) || !screens.dual()) return null
        return screens.otherThan(hereId())
    }

    /** Bring the panes' task to the front again: the focused screen follows,
     *  and keys and the gamepad reach the panes. */
    private fun takeFocusBack() {
        try {
            getSystemService(android.app.ActivityManager::class.java).moveTaskToFront(taskId, 0)
        } catch (e: SecurityException) {
            Log.w(TAG, "focus not taken back: ${e.message}")
        }
    }

    private fun hereId(): Int = display?.displayId ?: android.view.Display.DEFAULT_DISPLAY

    // --- screens: which one holds the panes (ScreenLayout) -------------------

    /** Put the activity on the screen that should hold the panes. A move is
     *  no new activity (configChanges in the manifest): the views resize and
     *  onConfigurationChanged reports the screens again. */
    private fun placeActivity() {
        val target = screens.mainId()
        if (target == hereId()) return
        try {
            val options = android.app.ActivityOptions.makeBasic().setLaunchDisplayId(target)
            startActivity(Intent(this, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), options.toBundle())
            Log.i(TAG, "moving to display $target")
        } catch (e: Exception) {
            // A screen that takes no activities: the panes stay where they are.
            Log.w(TAG, "cannot move to display $target: ${e.message}")
        }
    }

    /** Closers of the chooser's windows, one per screen. */
    private val choosers = mutableListOf<() -> Unit>()

    private fun closeChoosers() {
        val all = choosers.toList()
        choosers.clear()
        all.forEach { it() }
    }

    /** Backend.choose_screens(): the same few buttons on every screen, so the
     *  screen a button is pressed on is the answer - no need to know which
     *  is on top (the device table may still name them). */
    fun chooseScreens() {
        closeChoosers()
        val all = screens.displays()
        if (all.size < 2) return
        for (d in all) {
            if (d.displayId != hereId() && d.displayId == android.view.Display.DEFAULT_DISPLAY) {
                // A Presentation cannot go to the default display.
                choosers += SurfaceActivity.open(this, d, focusable = true) { surface ->
                    surface.onBack = { closeChoosers() }
                    chooserView(surface, d)
                }
                continue
            }
            val dialog: android.app.Dialog =
                if (d.displayId == hereId()) android.app.Dialog(this, android.R.style.Theme_DeviceDefault_Dialog)
                else Presentation(this, d, android.R.style.Theme_DeviceDefault)
            dialog.setContentView(chooserView(dialog.context, d))
            dialog.setOnCancelListener { closeChoosers() }
            try {
                dialog.show()
                choosers += { dialog.dismiss() }
            } catch (e: Exception) {
                Log.w(TAG, "no chooser on display ${d.displayId}: ${e.message}")
            }
        }
    }

    private fun chooserView(context: Context, d: android.view.Display): android.view.View {
        val pad = (16 * context.resources.displayMetrics.density).toInt()
        val box = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }
        val where = when (screens.position(d)) {
            "top" -> getString(R.string.screens_top)
            "bottom" -> getString(R.string.screens_bottom)
            else -> getString(R.string.screens_this_screen)
        }
        box.addView(android.widget.TextView(context).apply {
            text = "${getString(R.string.screens_title)} - $where"
            textSize = 20f
            setPadding(0, 0, 0, pad)
        })
        val dual = screens.dual()
        val isMain = d.displayId == hereId()
        fun button(label: Int, current: Boolean, action: (() -> Unit)?) {
            box.addView(android.widget.Button(context).apply {
                text = getString(label) + if (current) " " + getString(R.string.screens_current) else ""
                isAllCaps = false
                setOnClickListener {
                    closeChoosers()
                    action?.invoke()
                }
            })
        }
        button(R.string.screens_files_here, isMain && dual) { applyScreens(d, true) }
        button(R.string.screens_only_here, isMain && !dual) { applyScreens(d, false) }
        button(R.string.screens_cancel, false, null)
        return box
    }

    private fun applyScreens(main: android.view.Display, dual: Boolean) {
        screens.save(main, dual)
        if (main.displayId != hereId()) placeActivity()   // reports once moved
        else reportScreens()                              // panel reopens (XeFM)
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
    private fun reportScreens() {
        val screens = org.json.JSONArray()
        val d = resources.displayMetrics
        screens.put(org.json.JSONArray().put(d.widthPixels / d.density.toDouble()).put(d.heightPixels / d.density.toDouble()))
        secondaryDisplay()?.let { disp ->
            val m = android.util.DisplayMetrics()
            @Suppress("DEPRECATION") disp.getRealMetrics(m)
            screens.put(org.json.JSONArray().put(m.widthPixels / m.density.toDouble()).put(m.heightPixels / m.density.toDouble()))
        }
        top.deliver?.invoke(JSONObject().put("type", "displays").put("screens", screens)
            .put("all", this.screens.displays().size).toString())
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

    /** Full screen: the system bars come back on an edge swipe only. */
    private fun immersive() {
        window.setDecorFitsSystemWindows(false)
        window.insetsController?.let {
            it.hide(WindowInsets.Type.systemBars())
            it.systemBarsBehavior = WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        }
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
        presentations.forEach { it.show() }
        if (SurfaceActivity.bringAllToFront(this)) takeFocusBack()
    }

    override fun onStop() {
        top.deliver?.invoke("""{"type":"visibility","visible":false}""")
        presentations.forEach { it.hide() }
        SurfaceActivity.sendAllToBack()
        super.onStop()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) immersive()
    }

    override fun onDestroy() {
        py?.callAttr("quit")
        presentations.forEach { it.dismiss() }
        pyInput.shutdown()
        super.onDestroy()
    }

    companion object { const val TAG = "PocketMain" }
}
