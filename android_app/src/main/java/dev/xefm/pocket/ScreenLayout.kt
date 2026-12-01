package dev.xefm.pocket

import android.content.Context
import android.hardware.display.DisplayManager
import android.os.Build
import android.util.DisplayMetrics
import android.view.Display
import org.json.JSONArray
import org.json.JSONObject

/**
 * The device's screens as the app reports them, and where the panes were last
 * put. Which screen should hold them is XeFM's to decide (it asks through
 * PuiKit's main_window.update_platform_options); this only names the screens - "default" for
 * display 0, "other" for the next (display ids past 0 can change between
 * starts) - and remembers the last placement, so a start goes straight there
 * instead of moving after the first frame.
 */
class ScreenLayout(context: Context) {
    companion object {
        const val DEFAULT = "default"
        const val OTHER = "other"
    }

    private val prefs = context.getSharedPreferences("screens", Context.MODE_PRIVATE)
    private val dm = context.getSystemService(DisplayManager::class.java)

    /** The screens the app may use: on, and not some app's private surface. */
    fun displays(): List<Display> = dm.displays.filter {
        it.state != Display.STATE_OFF && (it.flags and Display.FLAG_PRIVATE) == 0
    }.sortedBy { it.displayId }

    fun otherThan(id: Int): Display? = displays().firstOrNull { it.displayId != id }

    /** The app's id for a screen: "default", "other", "other2", ... */
    fun idOf(d: Display): String {
        if (d.displayId == Display.DEFAULT_DISPLAY) return DEFAULT
        val n = displays().filter { it.displayId != Display.DEFAULT_DISPLAY }.indexOfFirst { it.displayId == d.displayId }
        return if (n <= 0) OTHER else "$OTHER${n + 1}"
    }

    fun byId(id: String): Display? = displays().firstOrNull { idOf(it) == id }

    /** Where the panes were last put (place_main), or null. */
    fun lastMain(): Display? = prefs.getString("main", null)?.let { byId(it) }

    fun rememberMain(id: String) = prefs.edit().putString("main", id).apply()

    /** The "device" part of the displays message: PuiKit's device_screens. */
    fun describe(mainId: Int): JSONObject {
        val screens = JSONArray()
        for (d in displays()) {
            val m = DisplayMetrics()
            @Suppress("DEPRECATION") d.getRealMetrics(m)
            screens.put(JSONObject()
                .put("id", idOf(d))
                .put("w", m.widthPixels / m.density.toDouble())
                .put("h", m.heightPixels / m.density.toDouble())
                .put("inches", JSONArray().put(m.widthPixels / m.xdpi.toDouble())
                    .put(m.heightPixels / m.ydpi.toDouble()))
                .put("main", d.displayId == mainId))
        }
        return JSONObject().put("manufacturer", Build.MANUFACTURER).put("model", Build.MODEL)
            .put("screens", screens)
    }
}
