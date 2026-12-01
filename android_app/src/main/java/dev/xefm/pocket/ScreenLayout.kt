package dev.xefm.pocket

import android.content.Context
import android.hardware.display.DisplayManager
import android.os.Build
import android.util.DisplayMetrics
import android.util.Log
import android.view.Display
import org.json.JSONArray
import org.json.JSONObject

/**
 * Where XeFM Pocket's windows go on a device with two screens: which one holds
 * the panes (the activity), and whether the other holds the control panel or
 * is left to Android for other apps ("single": the panel docks under the
 * panes). Android says nothing about which screen is on top, so the choice is
 * kept as "the default display" or "the other one":
 *
 * 1. what the user chose (Backend.choose_screens -> the chooser), kept here;
 * 2. else this model's entry in assets/screen_layouts.json;
 * 3. else the panes on the physically larger screen, both screens used.
 */
class ScreenLayout(private val context: Context) {
    companion object {
        const val TAG = "ScreenLayout"
        const val DEFAULT = "default"
        const val OTHER = "other"
    }

    private val prefs = context.getSharedPreferences("screens", Context.MODE_PRIVATE)
    private val dm = context.getSystemService(DisplayManager::class.java)

    /** This model's entry in the device table, or null (see the asset). */
    val known: JSONObject? by lazy { lookup() }

    /** The screens the app may use: on, and not some app's private surface. */
    fun displays(): List<Display> = dm.displays.filter {
        it.state != Display.STATE_OFF && (it.flags and Display.FLAG_PRIVATE) == 0
    }

    private fun defaultDisplay(): Display? = dm.getDisplay(Display.DEFAULT_DISPLAY)

    /** The other screen than `id`, or null on a one-screen device. */
    fun otherThan(id: Int): Display? = displays().firstOrNull { it.displayId != id }

    fun role(d: Display): String = if (d.displayId == Display.DEFAULT_DISPLAY) DEFAULT else OTHER

    /** Both screens used (the panel on the other one), or one. */
    fun dual(): Boolean =
        (prefs.getString("mode", null) ?: known?.optString("mode", "dual") ?: "dual") != "single"

    /** The display id that should hold the panes. */
    fun mainId(): Int {
        val other = otherThan(Display.DEFAULT_DISPLAY) ?: return Display.DEFAULT_DISPLAY
        val pick = prefs.getString("main", null) ?: knownMain() ?: run {
            val def = defaultDisplay() ?: return Display.DEFAULT_DISPLAY
            if (area(other) > area(def)) OTHER else DEFAULT
        }
        return if (pick == OTHER) other.displayId else Display.DEFAULT_DISPLAY
    }

    fun save(main: Display, dual: Boolean) {
        prefs.edit().putString("main", role(main)).putString("mode", if (dual) "dual" else "single").apply()
        Log.i(TAG, "screens: panes on ${role(main)} (${main.name}), ${if (dual) "both screens" else "one screen"}")
    }

    /** "top" / "bottom" for a screen of a model in the table, else null. */
    fun position(d: Display): String? =
        known?.optJSONObject("positions")?.optString(role(d), "")?.ifEmpty { null }

    /** The table's choice for the panes, as DEFAULT / OTHER. */
    private fun knownMain(): String? {
        val where = known?.optString("panes", "")?.ifEmpty { null } ?: return null
        val positions = known?.optJSONObject("positions") ?: return null
        return listOf(DEFAULT, OTHER).firstOrNull { positions.optString(it) == where }
    }

    /** A screen's area in square inches (dp would favor a dense small one). */
    private fun area(d: Display): Double {
        val m = DisplayMetrics()
        @Suppress("DEPRECATION") d.getRealMetrics(m)
        return (m.widthPixels / m.xdpi.toDouble()) * (m.heightPixels / m.ydpi.toDouble())
    }

    private fun lookup(): JSONObject? = try {
        val text = context.assets.open("screen_layouts.json").bufferedReader().use { it.readText() }
        val entries = JSONObject(text).getJSONArray("devices")
        (0 until entries.length()).map { entries.getJSONObject(it) }.firstOrNull {
            it.optString("manufacturer").equals(Build.MANUFACTURER, ignoreCase = true) &&
                matches(it.opt("model"), Build.MODEL)
        }?.also { Log.i(TAG, "screen table: ${Build.MANUFACTURER} ${Build.MODEL}") }
    } catch (e: Exception) {
        Log.w(TAG, "screen table not read: ${e.message}")
        null
    }

    private fun matches(model: Any?, actual: String): Boolean = when (model) {
        is String -> model.equals(actual, ignoreCase = true)
        is JSONArray -> (0 until model.length()).any { model.optString(it).equals(actual, ignoreCase = true) }
        else -> false
    }
}
