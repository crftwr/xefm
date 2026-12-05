package dev.xefm.pocket

import android.app.Activity
import android.app.ActivityOptions
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.view.Display
import android.view.View
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.WindowManager
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicInteger

/**
 * A window of XeFM Pocket's on the default display while the panes are on the
 * other one. A Presentation - how the control panel reaches the second screen -
 * cannot be shown on the default display, so there the view rides in an
 * activity of its own (its own task, out of Recents). Not focusable unless
 * asked: keys and the gamepad stay with the panes, as with a Presentation.
 */
open class SurfaceActivity : Activity() {
    companion object {
        private val next = AtomicInteger()
        private val pending = ConcurrentHashMap<String, (SurfaceActivity) -> View>()
        private val shown = ConcurrentHashMap<String, () -> Unit>()
        private val live = ConcurrentHashMap<String, SurfaceActivity>()

        /** The panes went out of sight: their windows on the other screen go
         *  with them, and that screen is Android's meanwhile. */
        fun sendAllToBack() = live.values.forEach { it.moveTaskToBack(true) }

        /** The panes are back: so are these. True when there were any. */
        fun bringAllToFront(context: android.content.Context): Boolean {
            val am = context.getSystemService(android.app.ActivityManager::class.java)
            val all = live.values.toList()
            all.forEach {
                try { am.moveTaskToFront(it.taskId, 0) } catch (e: SecurityException) { }
            }
            return all.isNotEmpty()
        }

        /** Open `content(activity)` on `display`; returns a closer. */
        fun open(from: Activity, display: Display, focusable: Boolean,
                 onShown: (() -> Unit)? = null,
                 cls: Class<out SurfaceActivity> = SurfaceActivity::class.java,
                 content: (SurfaceActivity) -> View): () -> Unit {
            val key = "s${next.incrementAndGet()}"
            pending[key] = content
            onShown?.let { shown[key] = it }
            val options = ActivityOptions.makeBasic().setLaunchDisplayId(display.displayId)
            from.startActivity(Intent(from, cls)
                .putExtra("key", key).putExtra("focusable", focusable)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_MULTIPLE_TASK
                    or (if (cls == SurfaceActivity::class.java) Intent.FLAG_ACTIVITY_NO_ANIMATION else 0)),
                options.toBundle())
            return {
                pending.remove(key)
                shown.remove(key)
                live.remove(key)?.finish()
            }
        }
    }

    private var key: String? = null
    /** Back on this screen (the chooser's Cancel); nothing for the panel. */
    var onBack: (() -> Unit)? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val k = intent.getStringExtra("key")
        val content = k?.let { pending.remove(it) }
        if (content == null) { finish(); return }   // closed before it came up
        key = k
        live[k] = this
        if (!intent.getBooleanExtra("focusable", false))
            window.addFlags(WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE)
        setContentView(content(this))
        window.setDecorFitsSystemWindows(false)
        window.insetsController?.let {
            it.hide(WindowInsets.Type.systemBars())
            it.systemBarsBehavior = WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        }
        if (Build.VERSION.SDK_INT >= 33) {
            onBackInvokedDispatcher.registerOnBackInvokedCallback(
                android.window.OnBackInvokedDispatcher.PRIORITY_DEFAULT) { onBack?.invoke() }
        }
    }

    @Deprecated("API < 33 path; 33+ uses OnBackInvokedDispatcher")
    override fun onBackPressed() { onBack?.invoke() }

    /** Coming up took the focus to this screen, where nothing takes keys:
     *  the opener hands it back (onShown). */
    override fun onResume() {
        super.onResume()
        key?.let { shown.remove(it)?.invoke() }
    }

    override fun onDestroy() {
        key?.let { live.remove(it) }
        super.onDestroy()
    }
}

/**
 * The window that hosts the platform keyboard on the control panel's screen
 * (MainActivity.setSoftKeyboard). Transparent, with no starting window and no
 * animation (the ImeHost theme): it comes up over the panel, and a white
 * preview or a dark background there flashed before the panel moved in.
 */
class ImeHostActivity : SurfaceActivity()
