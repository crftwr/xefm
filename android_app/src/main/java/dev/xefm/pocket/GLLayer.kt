package dev.xefm.pocket

import android.graphics.PixelFormat
import android.graphics.Rect
import android.opengl.EGL14
import android.opengl.EGLConfig
import android.opengl.EGLContext
import android.opengl.EGLDisplay
import android.opengl.EGLSurface
import android.opengl.GLSurfaceView
import android.os.Handler
import android.os.HandlerThread
import android.util.Log
import android.view.Surface
import android.view.SurfaceControl
import java.util.concurrent.atomic.AtomicBoolean

/**
 * One of a window's layers drawn with OpenGL ES 3 (xefm#1034): a SurfaceControl
 * of our own under the window's host (PocketView's surface), at a z we set -
 * back to front background, UI, post effect, foreground - with its own buffer
 * size, stretched over the window by the compositor. It runs a
 * [GLSurfaceView.Renderer] as a GLSurfaceView would, on a GL thread of its
 * own, drawing when asked ([requestRender]); the context outlives the host
 * surface, so a pause keeps every program and texture.
 */
class GLLayer(private val name: String, private val z: Int,
              private val renderer: GLSurfaceView.Renderer,
              /** Frees what the renderer made, its context current (GL thread):
               *  called when the layer is dropped for good (detach(free)). */
              private val onFree: (() -> Unit)? = null) {
    companion object { const val TAG = "GLLayer" }

    private val thread = HandlerThread("gl-$name").apply { start() }
    private val gl = Handler(thread.looper)
    private val queued = AtomicBoolean(false)

    // Main thread.
    var control: SurfaceControl? = null
        private set
    private var surface: Surface? = null
    private var bufferW = 0
    private var bufferH = 0

    // GL thread.
    private var display: EGLDisplay = EGL14.EGL_NO_DISPLAY
    private var config: EGLConfig? = null
    private var context: EGLContext = EGL14.EGL_NO_CONTEXT
    private var eglSurface: EGLSurface = EGL14.EGL_NO_SURFACE
    private var created = false
    private var drawnW = 0
    private var drawnH = 0

    /** Attach under [parent] at a buffer of [bw] x [bh], shown over [vw] x [vh]
     *  (or resize, if attached). Main thread. */
    fun attach(parent: SurfaceControl, bw: Int, bh: Int, vw: Int, vh: Int) {
        if (bw <= 0 || bh <= 0 || vw <= 0 || vh <= 0) return
        // A new buffer size is a new layer: the window surface EGL draws into
        // takes its size when made, so the layer is made again (rare: a resize,
        // a rotation, a post effect turned on or off).
        if (control != null && (bw != bufferW || bh != bufferH)) detach()
        val t = SurfaceControl.Transaction()
        val sc = control ?: SurfaceControl.Builder().setName("pocket-$name").setParent(parent)
            .setBufferSize(bw, bh).setFormat(PixelFormat.RGBA_8888).build().also {
                control = it
                val s = Surface(it)
                surface = s
                gl.post { bind(s) }
            }
        bufferW = bw; bufferH = bh
        t.setLayer(sc, z)
        @Suppress("DEPRECATION")
        t.setGeometry(sc, Rect(0, 0, bw, bh), Rect(0, 0, vw, vh), 0)
        // A SurfaceControl is made hidden: shown here, or a layer nothing else
        // shows (the effect's) is drawn and never seen.
        t.setVisibility(sc, true)
        t.apply()
        requestRender()
    }

    /** Show [src] of the buffer over [dst] at [alpha]. Any thread. */
    fun show(src: Rect, dst: Rect, alpha: Float, visible: Boolean = true) {
        val sc = control ?: return
        val t = SurfaceControl.Transaction()
        @Suppress("DEPRECATION")
        t.setGeometry(sc, src, dst, 0)
        t.setAlpha(sc, alpha)
        t.setVisibility(sc, visible)
        t.apply()
    }

    fun setVisible(visible: Boolean) {
        val sc = control ?: return
        SurfaceControl.Transaction().setVisibility(sc, visible).apply()
    }

    /** Drop the layer. The host's surface is gone (a pause): the GL context
     *  stays, with every program and texture, for a quick return. [free]:
     *  nothing is shown here any more - the renderer frees what it made and
     *  the context goes too. Main thread. */
    fun detach(free: Boolean = false) {
        val s = surface
        if (s == null) {
            if (free) gl.post { freeContext() }
            return
        }
        surface = null
        val sc = control
        control = null
        bufferW = 0; bufferH = 0
        gl.post {
            if (free) {
                onFree?.invoke()               // with the surface still current
                unbind()
                freeContext()
            } else unbind()
            s.release()
        }
        sc?.let { SurfaceControl.Transaction().reparent(it, null).apply(); it.release() }
    }

    /** Draw a frame on the GL thread; one queued is enough. Any thread. */
    fun requestRender() {
        if (queued.getAndSet(true)) return
        gl.post {
            queued.set(false)
            draw()
        }
    }

    /** Run [block] on the GL thread. */
    fun queueEvent(block: () -> Unit) { gl.post(block) }

    // --- the GL thread ------------------------------------------------------

    private fun ensureContext(): Boolean {
        if (context != EGL14.EGL_NO_CONTEXT) return true
        display = EGL14.eglGetDisplay(EGL14.EGL_DEFAULT_DISPLAY)
        val version = IntArray(2)
        if (!EGL14.eglInitialize(display, version, 0, version, 1)) { Log.w(TAG, "$name: no EGL"); return false }
        val attribs = intArrayOf(
            EGL14.EGL_RED_SIZE, 8, EGL14.EGL_GREEN_SIZE, 8, EGL14.EGL_BLUE_SIZE, 8, EGL14.EGL_ALPHA_SIZE, 8,
            EGL14.EGL_RENDERABLE_TYPE, 0x40 /* EGL_OPENGL_ES3_BIT */, EGL14.EGL_SURFACE_TYPE, EGL14.EGL_WINDOW_BIT,
            EGL14.EGL_NONE)
        val configs = arrayOfNulls<EGLConfig>(1)
        val n = IntArray(1)
        if (!EGL14.eglChooseConfig(display, attribs, 0, configs, 0, 1, n, 0) || n[0] == 0) {
            Log.w(TAG, "$name: no EGL config"); return false
        }
        config = configs[0]
        context = EGL14.eglCreateContext(display, config, EGL14.EGL_NO_CONTEXT,
            intArrayOf(EGL14.EGL_CONTEXT_CLIENT_VERSION, 3, EGL14.EGL_NONE), 0)
        return context != EGL14.EGL_NO_CONTEXT
    }

    private fun bind(s: Surface) {
        if (!ensureContext()) return
        eglSurface = EGL14.eglCreateWindowSurface(display, config, s, intArrayOf(EGL14.EGL_NONE), 0)
        if (eglSurface == EGL14.EGL_NO_SURFACE) { Log.w(TAG, "$name: no window surface"); return }
        EGL14.eglMakeCurrent(display, eglSurface, eglSurface, context)
        if (!created) { renderer.onSurfaceCreated(null, null); created = true }
        drawnW = 0; drawnH = 0
    }

    private fun freeContext() {
        if (context == EGL14.EGL_NO_CONTEXT) return
        EGL14.eglMakeCurrent(display, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_CONTEXT)
        EGL14.eglDestroyContext(display, context)
        context = EGL14.EGL_NO_CONTEXT
        created = false
    }

    private fun unbind() {
        if (eglSurface == EGL14.EGL_NO_SURFACE) return
        EGL14.eglMakeCurrent(display, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_SURFACE, context)
        EGL14.eglDestroySurface(display, eglSurface)
        eglSurface = EGL14.EGL_NO_SURFACE
    }

    private fun draw() {
        if (eglSurface == EGL14.EGL_NO_SURFACE) return
        val w = IntArray(1); val h = IntArray(1)
        EGL14.eglQuerySurface(display, eglSurface, EGL14.EGL_WIDTH, w, 0)
        EGL14.eglQuerySurface(display, eglSurface, EGL14.EGL_HEIGHT, h, 0)
        if (w[0] != drawnW || h[0] != drawnH) {
            drawnW = w[0]; drawnH = h[0]
            renderer.onSurfaceChanged(null, w[0], h[0])
        }
        renderer.onDrawFrame(null)
        EGL14.eglSwapBuffers(display, eglSurface)
    }
}
