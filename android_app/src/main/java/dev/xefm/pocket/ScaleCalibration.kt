package dev.xefm.pocket

import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sqrt

/**
 * How finely to render the shader background here, measured and changed
 * without steps: puikit/backends/_render_scale.py, ported (the same constants
 * and rule; the web client has the third copy). The surface keeps the scene's
 * own scale; a frame draws a fraction of it, shown stretched by the
 * compositor (SceneLayer), so nothing is rebuilt. GL thread only.
 */
class ScaleCalibration {
    companion object {
        const val BUDGET = 0.25
        const val MIN = 0.3
        const val STEP = 0.05
        const val WARM = 2
        const val FIT = 4
        const val NOISE = 1.15
        const val RESIZE = 4
        /** Seconds a new background takes to appear, once measured. */
        const val FADE_IN = 1.5
        const val EASE = 0.5
        const val GIVE_UP = 40
        const val SETTLE = 5.0
        const val SETTLE_MOVE = 0.15
        const val SETTLE_ROUNDS = 3

        fun fit(samples: List<Pair<Double, Double>>): Pair<Double, Double> {
            val xs = samples.map { it.first * it.first }; val ys = samples.map { it.second }
            val mx = xs.average(); val my = ys.average()
            val v = xs.sumOf { (it - mx) * (it - mx) }
            if (samples.size < 3 || v < 1e-4) return 0.0 to my / max(mx, 1e-6)
            val b = xs.indices.sumOf { (xs[it] - mx) * (ys[it] - my) } / v
            return if (b <= 0) 0.0 to my / max(mx, 1e-6) else (my - b * mx) to b
        }

        fun solve(a: Double, b: Double, allowed: Double): Double =
            if (b <= 0 || allowed <= a) MIN else max(MIN, min(1.0, sqrt((allowed - a) / b)))
    }

    var key: Any? = null; private set
    var fadeIn = false; private set
    var factor = 1.0; private set
    var model: Pair<Double, Double>? = null; private set
    var allowed = 0.0; private set
    var measuring = false; private set
    private var cur = 1.0
    private var frames = 0
    private val samples = ArrayList<Pair<Double, Double>>()
    private var ease: Triple<Double, Double, Double>? = null
    private var doneAt: Double? = null
    // The checks after a decision (_render_scale's SETTLE).
    private var settleAt: Double? = null
    private var settleLeft = 0
    private var settling = false

    val pending get() = key == null

    fun reset() { key = null; measuring = false; ease = null; doneAt = null; settleAt = null }

    /** This scene's share of the GPU (PuiKit's set_scene_budget); a new one
     *  measures the scene again (no scene's key: the next begin fades in). */
    var budget = BUDGET; private set
    fun setBudget(b: Double) {
        val v = b.coerceIn(0.01, 1.0)
        if (v == budget) return
        budget = v
        if (key != null) key = ":"
    }

    fun begin(k: Any, fade: Boolean, now: Double, adaptive: Boolean = true) {
        if (k == key) {
            val at = settleAt
            if (at != null && now >= at && !measuring) {
                // The check: the fraction in use timed again, shown as it is.
                settleAt = null; ease = null
                fadeIn = false; settling = true
                measuring = true; frames = 0; samples.clear()
                cur = factor
            }
            return
        }
        settleAt = null; settling = false
        if (!adaptive) {
            // Shader.adaptive_scale off: not measured, drawn whole. A new scene
            // still appears over FADE_IN from now, as a measured one does once
            // measured (Shinagawa's wave); a resize shows it at once.
            key = k; fadeIn = fade; measuring = false; ease = null
            doneAt = if (fade) now else null
            factor = 1.0; cur = 1.0; model = null
            return
        }
        val start = fraction(now)
        key = k; fadeIn = fade
        measuring = true; frames = 0; samples.clear(); ease = null; doneAt = null
        cur = if (fade) MIN else start
        settleLeft = SETTLE_ROUNDS
    }

    fun fraction(now: Double): Double {
        if (measuring) return cur
        ease?.let { (f0, f1, t0) ->
            var t = (now - t0) / EASE
            if (t >= 1) { ease = null; return f1 }
            t = t * t * (3 - 2 * t)
            return f0 + (f1 - f0) * t
        }
        return factor
    }

    /** A render's time at [fraction] (null: none), the scene drawn [rate] a second. */
    fun record(ms: Double?, rate: Double, now: Double, fraction: Double = cur): Boolean {
        if (!measuring) return false
        frames += 1
        allowed = budget * 1000.0 / max(1.0, rate)
        if (ms == null || frames <= WARM) {
            if (samples.isEmpty() && frames >= GIVE_UP) { settleLeft = 0; return decide(cur, now) }
            return false
        }
        samples += fraction to ms
        if (settling) {
            if (samples.size < RESIZE) return false
            // The median frame, scaled as if all of it were the pixels' part:
            // short of the mark going up when some is fixed, so it errs low.
            val med = samples.map { it.second }.sorted()[samples.size / 2]
            val f = (factor * sqrt(allowed / max(med, 0.1)))
                .coerceIn(factor - SETTLE_MOVE, factor + SETTLE_MOVE).coerceIn(MIN, 1.0)
            android.util.Log.d("Background", "settle at %.2f: %s ms, median %.1f -> %.2f"
                .format(factor, samples.joinToString(",") { "%.1f".format(it.second) }, med, f))
            model = 0.0 to med / max(factor * factor, 1e-6)
            if (abs(f - factor) < STEP / 2) settleLeft = 0
            return decide(f, now)
        }
        val (a, b) = fit(samples).also { model = it }
        if (!fadeIn) return if (samples.size >= RESIZE) decide(solve(a, b, allowed), now) else false
        val nxt = min(1.0, cur + STEP)
        val spread = samples.map { Math.round(it.first * 1000) }.toSet().size
        if (samples.size < FIT || spread < 3) {
            val last = samples.takeLast(2).map { it.second }
            if (last.average() > allowed * NOISE) {
                val done = samples.filter { it.second <= allowed }.map { it.first }
                return decide(done.maxOrNull() ?: MIN, now)
            }
            if (cur >= 1.0) return decide(1.0, now)
            cur = nxt
            return false
        }
        if (a + b * nxt * nxt > allowed || cur >= 1.0) return decide(min(nxt, solve(a, b, allowed)), now)
        cur = nxt
        return false
    }

    private fun decide(f: Double, now: Double): Boolean {
        val start = cur
        measuring = false; factor = f; doneAt = now
        if (abs(start - f) > 1e-3) ease = Triple(start, f, now)
        settling = false
        if (settleLeft > 0) { settleLeft -= 1; settleAt = now + SETTLE }
        return true
    }

    /** A new background stays hidden while it is baked and measured - its
     *  first frames bake the maps, then the rise draws it soft and sharpening -
     *  and appears over FADE_IN once its fraction is chosen. (macOS shows the
     *  rise at up to 85%: here it took a third of a second and read as the
     *  scene popping in half-made.) */
    fun opacity(now: Double): Double {
        if (pending) return 0.0
        if (!fadeIn) return 1.0
        if (measuring) return 0.0
        val d = doneAt ?: return 1.0
        val t = min(1.0, (now - d) / FADE_IN)
        return t * t * (3 - 2 * t)
    }

    /** Measuring or easing: the frames must keep coming. */
    fun busy(now: Double) = (measuring && !settling) || ease != null || (fadeIn && doneAt != null && now - doneAt!! < FADE_IN)
}
