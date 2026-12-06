package dev.xefm.pocket

import android.os.SystemClock
import android.util.Log

/**
 * A debug build's frame counters, logged (as warnings, which every device
 * shows) every few seconds while anything is drawn: how many frames the UI
 * posted and how long each took to record, and how many the background scene
 * drew and how long one took the GPU (every tenth frame timed, to its end) -
 * what a lighter scene for a phone or tablet is tuned by (xefm's
 * background_lite). Off in a release build.
 */
object Perf {
    @Volatile var enabled = false
    private const val PERIOD_MS = 3000L
    private val lock = Any()
    private var since = 0L
    private var uiFrames = 0
    private var uiMs = 0.0
    private var sceneFrames = 0
    private var sceneTimed = 0
    private var sceneMs = 0.0
    private var sceneScale = 0f
    private var sceneSize = ""

    fun ui(ms: Double) {
        if (!enabled) return
        synchronized(lock) { uiFrames++; uiMs += ms; flush() }
    }

    /** A scene frame drawn; [gpuMs] when this one was timed (else < 0). */
    fun scene(gpuMs: Double, f: Float, size: String) {
        if (!enabled) return
        synchronized(lock) {
            sceneFrames++
            if (gpuMs >= 0) { sceneTimed++; sceneMs += gpuMs }
            sceneScale = f; sceneSize = size
            flush()
        }
    }

    /** Whether the scene frame now being drawn should be timed. */
    fun timeThisScene(): Boolean = enabled && sceneFrames % 10 == 0

    private fun flush() {
        val now = SystemClock.uptimeMillis()
        if (since == 0L) { since = now; return }
        val span = now - since
        if (span < PERIOD_MS) return
        val s = span / 1000.0
        Log.w("Perf", "ui %.1f fps (%.1f ms to record) | scene %.1f fps, %.1f ms GPU at scale %.2f of %s"
            .format(uiFrames / s, if (uiFrames > 0) uiMs / uiFrames else 0.0,
                    sceneFrames / s, if (sceneTimed > 0) sceneMs / sceneTimed else 0.0,
                    sceneScale, sceneSize))
        since = now
        uiFrames = 0; uiMs = 0.0; sceneFrames = 0; sceneTimed = 0; sceneMs = 0.0
    }
}
