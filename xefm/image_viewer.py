"""ImageViewer — a modal image viewer with zoom, pan, and sibling navigation.

The fourth full-window modal viewer (after text / file diff / directory diff),
built on the same skeleton: a ``cover`` layer pushed over the file manager, a
header band naming the file, a footer status bar of live key hints, and a help
overlay. Push it with :func:`show_image_viewer`.

Three interactions, all resolved as *geometry* rather than re-encoded pixels:

- **Zoom** — ``1.0`` fits the whole image in the window (letterboxed); each step
  multiplies by :data:`ZOOM_STEP` up to :data:`MAX_ZOOM`. Once zoomed, the image
  is grown past the client area and clipped to it (:meth:`_fill_geometry`), so it
  *fills* the body instead of floating in a letterbox — the standard image-viewer
  behaviour. Dest and source stay proportional, so nothing is distorted.
- **Pan** — the arrow keys (and a mouse drag) move the view center by a fraction
  of the *visible* extent, so a step feels the same however far in you are. The
  center is clamped to what the client area can reach, so panning to an edge
  slides the image flush (never shrinks it) and reversing moves immediately.
- **Prev / next** — the viewer is handed the sibling images from the pane it was
  opened from, so navigation walks the file list the user was already looking
  at, in the order they see it.

Which formats open here, and who decodes each one, is :mod:`xefm.image_decoders`
— and the answer depends on the machine, not on this file. :meth:`_resolve`
picks between the two routes it offers: a format the backend reads itself is
handed over as a **path** (nothing is read here and nothing decoded), and
anything else is decoded from the file's bytes into pixels the backend is given
directly. The second route is why a non-local file — on S3 or SFTP, or inside an
archive — usually needs no temporary copy any more: its bytes go straight to the
decoder. One case still does, and stages a temp file for the life of the viewer:
a format *only* the backend can read, whose bytes are not on a disk it can open.

Where the picture cannot be drawn at all — a terminal with no inline-image
protocol, a missing Pillow, or a format nothing on this machine decodes — the
viewer shows a metadata card (format, dimensions, file size) instead of the
Panel's lone alt glyph, so opening an image still tells you something about it.
Zoom and pan are hidden in that mode; prev/next still work.
"""

from __future__ import annotations

import io
import os
import tempfile
import threading
from typing import Any, Sequence

from puikit.backend import Style, TextAttribute
from puikit.event import Event, EventType
from puikit.panel import Rect
from puikit.text import elide
from puikit.widgets.base import Widget

from xefm import image_decoders
from xefm import surface_actions
from xefm.actions import IMAGE_VIEWER as _CONTEXT
from xefm.config import (find_action_for_event, format_key_for_display,
                        get_keys_for_action)
from xefm.dialog_geometry import panel_size, animate_viewer_open, close_viewer
from xefm import i18n as _i18n
from xefm.i18n import core as _tr
from xefm.log_manager import getLogger
from xefm.text_dialog import keys_markdown, show_markdown
from xefm.hint_bar import click_hint, key, pair
from xefm.text_viewer import (_content_bg, _header_bg, draw_status_bar, footer_height,
                             footer_key, footer_pair_hint, viewer_layer_hints, viewer_pad, VIEWER_Z)

logger = getLogger("ImageViewer")

#: Each zoom step multiplies (or divides) by this — a geometric ramp, so the
#: perceived change is constant whether you are at 1x or 20x.
ZOOM_STEP = 1.25
#: Zoom bounds. 1.0 is fit-to-window; below it there is nothing more to show.
MIN_ZOOM = 1.0
MAX_ZOOM = 40.0
#: One arrow-key pan step, as a fraction of the *visible* extent (not the whole
#: image), so a keypress covers the same share of the screen at every zoom.
PAN_STEP = 0.2

#: Pan action base names in display order, with the arrow glyph each renders as.
_ARROW_GLYPHS = {"UP": "↑", "DOWN": "↓", "LEFT": "←", "RIGHT": "→"}


def _keys_display(action: str, fallback: str = "") -> str:
    """Display label for ``action``'s key(s) **as this viewer resolves them** —
    in the ``image_viewer`` context, so a scoped rebind and the action's
    built-in defaults both show up — formatted for the UI (``DOWN`` -> ↓,
    ``Shift-UP`` -> Shift-↑). ``fallback`` covers an unbound action."""
    keys, _ = get_keys_for_action(action, _CONTEXT)
    if not keys:
        return fallback
    return " / ".join(format_key_for_display(k) for k in keys)


def _pan_keys_label() -> str:
    """One compact label for the four pan actions.

    The expected shapes collapse to a single arrow cluster: the default
    (``Shift-↑↓←→``), any rebind keeping one shared modifier on the four
    arrows, and — when the actions are absent from KEY_BINDINGS (an older
    config template) — the hardcoded plain-arrow pan (``↑↓←→``). Any other
    rebind lists each action's own label."""
    bindings = [get_keys_for_action(f"image_scroll_{base.lower()}", _CONTEXT)[0]
                for base in _ARROW_GLYPHS]
    if not any(bindings):
        return "↑↓←→"
    prefixes = set()
    for keys, base in zip(bindings, _ARROW_GLYPHS):
        if len(keys) == 1 and keys[0].upper().endswith(base):
            prefixes.add(keys[0][:-len(base)])
        else:
            prefixes.add(None)
    if len(prefixes) == 1 and (prefix := next(iter(prefixes))) is not None:
        # "Shift-↑" -> "Shift-" + the full cluster (empty prefix -> "↑↓←→").
        return format_key_for_display(prefix + "UP")[:-1] + "↑↓←→"
    return " ".join(format_key_for_display(k) for keys in bindings for k in keys)


def is_image_file(path: Any) -> bool:
    """Whether ``path``'s extension is one the built-in image viewer handles.
    ``path`` is any object exposing ``suffix`` (``xefm.path.Path`` / ``pathlib``);
    anything else is not an image.

    The set is computed rather than written down — see
    :func:`xefm.image_decoders.claimed_suffixes`. It is only ever formats
    something on this machine can actually decode, so the old promise holds:
    a file that opens here shows a picture."""
    try:
        return image_decoders.normalize(path.suffix) in image_decoders.claimed_suffixes()
    except AttributeError:
        return False


def _have_pillow() -> bool:
    """Whether Pillow is importable. It decodes every format the backend cannot
    (and is what the terminal protocols encode through), so without it the
    viewer shows its metadata card rather than a broken picture."""
    try:
        import PIL.Image  # noqa: F401
    except ImportError:
        return False
    return True


def _no_decoder_message(suffix: str) -> str:
    """What the card says when nothing on this machine reads the format.

    Reachable in one way only — a config registered a decoder for the suffix and
    that decoder returned ``None``, or the backend named a format it then could
    not open. A suffix nothing claims never opens this viewer at all (see
    :func:`is_image_file`), which is the point of computing that list."""
    name = (suffix or "").lstrip(".").upper() or "this format"
    return f"No decoder on this machine reads {name}"


def _format_size(count: int) -> str:
    """A file size as a short human string (``1.4 MB``)."""
    size = float(count)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


class _Resolution:
    """What :func:`_resolve_slow` worked out for one image, handed back to the
    viewer on the UI thread. A plain record rather than writes to the viewer,
    because it is built on a worker thread and may arrive after the viewer has
    moved on to another image."""

    __slots__ = ("suffix", "source", "size", "nbytes", "error", "temp")

    def __init__(self, suffix: str):
        self.suffix = suffix
        self.source: Any = None
        self.size: tuple[int, int] | None = None
        self.nbytes: int | None = None
        self.error: str | None = None
        # Route 3's staged copy. Its size is the backend's to read, which the
        # viewer does once it adopts this (see ImageViewer._install).
        self.temp: str | None = None

    def read(self, path) -> bytes:
        """The image's bytes, from wherever it lives, recording the count."""
        data = path.read_bytes()
        self.nbytes = len(data)
        return data

    def fail(self, message: str, path) -> None:
        """Record a failure for the card and the log. Everything that can go
        wrong here is somebody else's file being unreadable, so it is reported
        rather than raised."""
        self.error = message
        logger.error(f"{message.rstrip('.')}: {path}")


def _resolve_slow(path, local: str | None, suffix: str, draws: bool,
                  native: bool) -> _Resolution:
    """Routes 2–4 of :meth:`ImageViewer._resolve`, plus the card's Pillow size
    probe — everything that reads the file's bytes. Runs on a worker thread, so
    it touches neither the viewer nor the backend: ``draws`` and ``native`` are
    the backend's answers, asked on the UI thread beforehand."""
    res = _Resolution(suffix)

    # No picture is going to be drawn: the dimensions are all the card wants.
    if not draws:
        res.size = _probe_size(res, path, local)
        return res

    # 2. Decode it here.
    if image_decoders.decoder_for(suffix) is not None:
        try:
            raster = image_decoders.decode(suffix, res.read(path))
        except Exception as e:
            res.fail(f"Cannot decode: {e}", path)
            return res
        if raster is not None:
            res.source, res.size = raster, raster.size
            return res

    # 3. The backend's format, somewhere the backend cannot reach.
    if local is None and native:
        res.temp = _stage_temp(res, path, suffix)
        if res.temp is not None:
            return res

    # 4. Nothing read it.
    if res.error is None:
        res.error = _no_decoder_message(suffix)
    return res


def _probe_size(res: _Resolution, path, local: str | None) -> tuple[int, int] | None:
    """Dimensions for the metadata card when no picture will be drawn and the
    backend could not say.

    Pillow's ``open`` parses the header and stops, so this costs a few hundred
    bytes rather than a decode — which is the whole point of asking separately
    instead of reusing the decode path. The size is the upright one, as every
    backend draws it (puikit#174)."""
    try:
        from PIL import Image
        from puikit.image import exif_upright_size

        source = local if local is not None else io.BytesIO(res.read(path))
        with Image.open(source) as image:
            return exif_upright_size(image)
    except Exception:
        return None


def _stage_temp(res: _Resolution, path, suffix: str) -> str | None:
    """Write a non-local image to a temp file the backend can open, kept until
    the viewer moves on or closes. The last resort, for a format only the
    backend reads."""
    try:
        data = res.read(path)
        handle, temp = tempfile.mkstemp(prefix="xefm_img_", suffix=suffix or ".img")
        with os.fdopen(handle, "wb") as out:
            out.write(data)
    except Exception as e:
        res.fail(f"Cannot read: {e}", path)
        return None
    return temp


def _unlink_temp(temp: str) -> None:
    try:
        os.unlink(temp)
    except OSError as e:
        logger.error(f"Could not remove temp image {temp}: {e}")


def _discard(res: _Resolution) -> None:
    """Drop a load nobody is waiting for any more — its staged copy included,
    which would otherwise outlive the viewer that asked for it."""
    if res.temp is not None:
        _unlink_temp(res.temp)


class ImageViewer(Widget):
    """Full-window modal image viewer. Construct via :func:`show_image_viewer`."""

    focusable = True

    def __init__(self, path, siblings: Sequence | None = None, index: int = 0,
                 on_close=None, on_navigate=None, panel: Any = None):
        # The sibling list is a snapshot taken at open time, never a live
        # reference to the pane's list: the file monitor mutates that in place on
        # refresh, which would shift the index out from under the viewer.
        self.paths = list(siblings) if siblings else [path]
        try:
            self.index = self.paths.index(path)
        except ValueError:
            self.paths = [path]
            self.index = 0
        if siblings and 0 <= index < len(self.paths) and self.paths[index] == path:
            self.index = index  # trust the caller's index when it agrees
        self.zoom = MIN_ZOOM
        self.cx = self.cy = 0.5  # pan center, normalized image coordinates
        # Called once when the viewer closes. The app uses it to restore the
        # theme's post-effect, which it suspends while a picture is up so the
        # real pixels show instead of a CRT/scanline-filtered version of them.
        self._on_close = on_close
        # Called with the new path each time prev/next (or Home/End) moves to
        # another image. The app uses it to keep the pane's cursor on the file
        # being shown, so closing the viewer leaves the user where they looked.
        self._on_navigate = on_navigate
        # Set before _resolve runs, not after the layer is pushed: resolving asks
        # the backend which formats it reads and how big this one is, so the
        # viewer has to be holding the panel by the time it opens its first file.
        self._panel: Any = panel
        self._child_z = 90
        # What the backend is handed for the current image: a filesystem path it
        # opens itself, or a puikit RasterImage of pixels decoded here. None
        # until _resolve settles it, and again whenever the index moves.
        self._source: Any = None
        self._temp: str | None = None
        self._size: tuple[int, int] | None = None
        self._bytes: int | None = None
        self._error: str | None = None
        # The slow routes — reading the bytes, decoding them, staging a temp
        # file — run on a worker thread (issue #732), and the card says
        # "Loading…" meanwhile. _load_gen numbers each resolution so a result
        # that lands after the user moved on (or closed) is recognized as stale;
        # the worker appends its answer to _load_results, which the animation
        # tick drains on the UI thread, the same hand-off quick view uses. A
        # list, not one slot: a stale answer and the current one can both land
        # between two ticks, and the stale one may hold a temp file to delete.
        self._loading = False
        self._load_gen = 0
        self._load_results: list[tuple[int, _Resolution]] = []
        # Workers started and not yet drained, stale ones included: the tick
        # keeps running until each has been heard from, so a load that outlives
        # its image (or the viewer) still gets its temp file deleted.
        self._inflight = 0
        self._loader: threading.Thread | None = None
        self._ticking = False
        # Body rect (layer-local) captured each draw, so a mouse drag can turn a
        # pixel delta into a pan.
        self._body_rect: tuple[float, float, float, float] | None = None
        self._drag: tuple[float, float] | None = None
        #: Action handlers, built on first key (see _handlers_table).
        self._handlers: dict | None = None
        # Client-area geometry captured each draw — (body_w, body_h, base_w,
        # base_h), the first two in base units and the last two the pixel size of
        # a base unit — so pan clamping knows the real client area between frames.
        self._view: tuple[float, float, float, float] | None = None
        # The panel the current resolution was made against. Which route an
        # image takes is the backend's answer, so a viewer built before its
        # panel was known — or moved onto another one — has to ask again; draw()
        # compares this against the live panel and re-resolves when they differ.
        self._resolved_panel: Any = None
        self._resolve()

    # --- current image --------------------------------------------------------

    @property
    def path(self):
        """The image currently being shown."""
        return self.paths[self.index]

    def _resolve(self) -> None:
        """Settle what the backend will be handed for the current image, and how
        big it is. Recorded in ``_source`` / ``_size``; any failure lands in
        ``_error`` and is surfaced on the card rather than raised, because a
        directory of images should not become unbrowsable over one corrupt file.

        Four outcomes, in the order they are tried:

        1. **The backend reads this format from a path** and the file is on a
           disk it can open — hand over the path. Nothing is read here, nothing
           decoded, no pixels copied. This is where HEIC and camera RAW land on
           macOS, and everything ordinary lands everywhere.
        2. **Something here can decode it** — Pillow, or a decoder a config
           registered — so the bytes go straight to it and the pixels come back
           as a ``RasterImage``. The bytes may come from anywhere, which is what
           spares an S3 or in-archive file the temporary copy it used to need.
        3. **Only the backend can read it, and the bytes are not on a disk.**
           Stage them in a temp file for the life of the viewer. A HEIC inside a
           zip, on a machine with no Pillow HEIF plugin.
        4. **Nothing can read it** — the card says so.

        Between 1 and 2 sits the one thing worth spelling out: when the backend
        cannot draw pictures at all, no decode is attempted. The dimensions still
        come out, by the cheapest route available, because the card shows them.

        Only route 1, and the backend's own size reading for the card, run here:
        both are metadata reads. Everything that reads the file's bytes — a
        decode, a remote read, a staged copy — is :func:`_resolve_slow`, which
        runs on a worker thread wherever the backend ticks (issue #732); a
        Pillow decode of a 24-megapixel photo alone is several hundred
        milliseconds the UI thread should not spend.
        """
        self._release_temp()
        self._load_gen += 1
        self._loading = False
        self._resolved_panel = self._panel
        self._source = self._size = self._bytes = self._error = None
        path = self.path
        suffix = image_decoders.normalize(getattr(path, "suffix", ""))
        try:
            local = self._local_path(path)
        except Exception as e:
            self._fail(f"Cannot read: {e}", path)
            return

        # 1. The fast lane.
        if local is not None and image_decoders.is_native(suffix):
            size = self._backend_size(local)
            if size is not None:
                self._source, self._size = local, size
                return
            # The backend names the format but could not read this particular
            # file. Fall through: a decoder here may still manage it.

        # No picture is going to be drawn, so decoding one would be waste — but
        # the card still names the dimensions. The backend's own reading is a
        # header parse; only when it has none does Pillow get asked, off-thread.
        draws = self._draws_pictures()
        if not draws and local is not None:
            self._size = self._backend_size(local)
            if self._size is not None:
                return

        # Everything left reads the file. Asked here, not on the worker: the
        # first ask may be what calls into the backend for its format list.
        native = suffix in image_decoders.native_suffixes()
        job = (path, local, suffix, draws, native)
        gen = self._load_gen
        # Set before the tick can run, so the first tick sees a load in flight.
        self._loading = True
        if not self._start_ticking():
            # A still backend (or no panel yet): no tick would ever pick the
            # answer up, so it is worked out here, the way it always was.
            self._install(_resolve_slow(*job))
            return

        def worker() -> None:
            # Always answer: the tick runs until every worker has reported.
            try:
                res = _resolve_slow(*job)
            except Exception as e:
                logger.error(f"Image load failed for {path}: {e}")
                res = _Resolution(suffix)
            self._load_results.append((gen, res))

        self._inflight += 1
        self._loader = threading.Thread(target=worker, name="xefm-image-load",
                                        daemon=True)
        self._loader.start()

    def _install(self, res: "_Resolution") -> None:
        """Adopt a finished :func:`_resolve_slow` answer for the current image.
        Route 3's size is measured here, on the UI thread, because it is the
        backend's own reading of the staged file."""
        self._loading = False
        self._source, self._size, self._error = res.source, res.size, res.error
        if res.nbytes is not None:
            self._bytes = res.nbytes
        self._temp = res.temp
        if res.temp is not None and res.source is None:
            size = self._backend_size(res.temp)
            if size is not None:
                self._source, self._size = res.temp, size
            else:
                self._error = _no_decoder_message(res.suffix)

    def _start_ticking(self) -> bool:
        """Make sure the animation tick that collects a worker's answer is
        running; ``False`` where the backend has none (or there is no panel)."""
        if self._ticking:
            return True
        if self._panel is not None and self._panel.request_animation_ticks(self._tick):
            self._ticking = True
        return self._ticking

    def _tick(self) -> bool:
        """Animation tick while a load is out: adopt the worker's answer once it
        lands, or drop it if the viewer has moved on since it was asked."""
        while self._load_results:
            gen, res = self._load_results.pop(0)
            self._inflight -= 1
            if gen == self._load_gen and self._loading:
                self._install(res)
                if self._panel is not None:
                    self._panel.render()
            else:
                _discard(res)
        busy = self._inflight > 0
        self._ticking = busy
        return busy

    # --- the pieces _resolve is built from ------------------------------------

    def _local_path(self, path) -> str | None:
        """The image's path on a filesystem the backend can open, or ``None``
        when it lives somewhere else (S3, SFTP, inside an archive). Records the
        file's size on the way past, which is free for a local file and the only
        cheap chance to learn it."""
        if getattr(path, "is_remote", lambda: False)():
            return None
        local = str(path)
        if not os.path.exists(local):
            return None
        self._bytes = os.path.getsize(local)
        return local

    def _draws_pictures(self) -> bool:
        """Whether the backend draws real pixels at all. Asked here rather than
        at draw time because it decides whether a decode is worth spending."""
        return self._panel is not None and self._panel.images

    def _backend_size(self, local: str) -> tuple[int, int] | None:
        """The backend's own reading of the file's pixel size — ImageIO on macOS,
        WIC on Windows, Pillow in a terminal. ``None`` means it could not read
        the file, which is also the answer to "will this draw?"."""
        if self._panel is None:
            return None
        try:
            return self._panel.backend.image_size(local)
        except Exception as e:
            logger.error(f"Could not measure {local}: {e}")
            return None

    def _fail(self, message: str, path) -> None:
        """Record a failure for the card and the log. Everything that can go
        wrong here is somebody else's file being unreadable, so it is reported
        rather than raised."""
        self._error = message
        logger.error(f"{message.rstrip('.')}: {path}")

    def _release_temp(self) -> None:
        """Delete the staged copy of a non-local image, if one was needed."""
        if self._temp is None:
            return
        _unlink_temp(self._temp)
        self._temp = None

    # --- navigation / zoom / pan ---------------------------------------------

    def _step_image(self, delta: int) -> None:
        """Move ``delta`` images through the sibling list, wrapping at both ends.
        Zoom and pan reset, since a fresh image has its own extent and carrying a
        20x crop across would open the next file on an arbitrary corner."""
        if len(self.paths) < 2:
            return
        self.index = (self.index + delta) % len(self.paths)
        self.zoom = MIN_ZOOM
        self.cx = self.cy = 0.5
        self._resolve()
        if self._on_navigate is not None:
            self._on_navigate(self.path)

    def _zoom_by(self, factor: float) -> None:
        """Multiply the zoom by ``factor``, clamped to the allowed range, then
        re-clamp the pan center — zooming out shrinks the reachable range, so a
        center parked near an edge has to come back in. At the fit level
        ``_clamp_center`` pins it to the middle (there is nowhere to pan)."""
        self.zoom = max(MIN_ZOOM, min(MAX_ZOOM, self.zoom * factor))
        self._clamp_center()

    def _pan_by(self, dx: float, dy: float) -> None:
        """Move the pan center by ``(dx, dy)`` in fractions of the *visible*
        extent. Dividing by the zoom is what makes one keypress cover the same
        share of the screen at 2x and at 20x."""
        self.cx += dx / self.zoom
        self.cy += dy / self.zoom
        self._clamp_center()

    def _pixel_dims(self, body_w: float, body_h: float,
                    base_w: float, base_h: float):
        """The client area and the displayed image, both in *device pixels*, as
        ``(bw, bh, dw, dh)`` — or ``None`` when the image size is unknown.

        Working in device pixels (base units × the pixel size of a base unit)
        keeps the aspect ratio correct where a base unit is not square — GUI
        cells are taller than wide. ``bw``/``bh`` is the client area; ``dw``/``dh``
        is the image scaled by *fit-scale × zoom*, where fit-scale is the largest
        that shows the whole image. So at zoom 1 the image just fits the body and
        at zoom 2 it is twice that — big enough to overflow and fill the body."""
        if self._size is None:
            return None
        iw, ih = self._size
        bw, bh = body_w * base_w, body_h * base_h
        if bw <= 0 or bh <= 0 or iw <= 0 or ih <= 0:
            return None
        scale = min(bw / iw, bh / ih) * self.zoom
        return bw, bh, iw * scale, ih * scale

    def _clamp_center(self) -> None:
        """Clamp the pan center to the range it can actually *reach*.

        A dimension the displayed image does not overflow (``dw <= bw``) cannot
        pan — it is centered, so the center pins to ``0.5``. A dimension it does
        overflow pans within ``[k, 1 - k]``, where ``k`` is half the visible
        fraction of the image on that axis. Clamping to the *reachable* range
        (not the full ``0..1``) is what stops the center accumulating off the
        edge: otherwise panning past a border keeps incrementing an unreachable
        value, and reversing direction moves nothing until it winds back in.

        Uses the client-area geometry cached at the last draw; before any draw it
        falls back to a plain ``0..1`` clamp."""
        if self.zoom <= MIN_ZOOM:
            self.cx = self.cy = 0.5  # fit: the whole image shows, nothing to pan
            return
        dims = self._pixel_dims(*self._view) if self._view is not None else None
        if dims is None:
            self.cx = min(1.0, max(0.0, self.cx))
            self.cy = min(1.0, max(0.0, self.cy))
            return
        bw, bh, dw, dh = dims
        self.cx = 0.5 if dw <= bw else min(1 - bw / (2 * dw), max(bw / (2 * dw), self.cx))
        self.cy = 0.5 if dh <= bh else min(1 - bh / (2 * dh), max(bh / (2 * dh), self.cy))

    def _fill_geometry(self, body_w: float, body_h: float,
                       base_w: float, base_h: float):
        """The destination rect and source crop for the *scaled-image-clipped-to-
        the-client-area* view, or ``None`` when the size is unknown.

        Returns ``((dx, dy, dw, dh), src)``: the dest offset+size in base units
        (relative to the body origin) and the normalized ``src`` crop. As the
        zoom grows the image overflows the body and the visible rect expands to
        cover it, so a zoomed image fills the whole client area instead of
        floating in a letterbox. Dest and source stay proportional (the image is
        uniformly scaled), so ``fit="fill"`` draws them without distortion."""
        dims = self._pixel_dims(body_w, body_h, base_w, base_h)
        if dims is None:
            return None
        bw, bh, dw, dh = dims
        # Top-left of the displayed image within the body (device px): centered
        # while it fits an axis, else panned and clamped so it always covers it.
        ox = (bw - dw) / 2 if dw <= bw else min(0.0, max(bw - dw, bw / 2 - self.cx * dw))
        oy = (bh - dh) / 2 if dh <= bh else min(0.0, max(bh - dh, bh / 2 - self.cy * dh))
        # Visible intersection of the displayed image with the body.
        vx0, vy0 = max(0.0, ox), max(0.0, oy)
        vx1, vy1 = min(bw, ox + dw), min(bh, oy + dh)
        dest = (vx0 / base_w, vy0 / base_h,
                (vx1 - vx0) / base_w, (vy1 - vy0) / base_h)
        src = ((vx0 - ox) / dw, (vy0 - oy) / dh,
               (vx1 - vx0) / dw, (vy1 - vy0) / dh)
        return dest, src

    def _can_render(self, ctx) -> bool:
        """Whether a real picture can be drawn: the backend must support images
        and ``_resolve`` must have settled on something to hand it. Otherwise the
        metadata card stands in."""
        return ctx.images and self._source is not None and self._error is None

    # --- drawing --------------------------------------------------------------

    def draw(self, ctx) -> None:
        self._panel = ctx.panel
        if self._resolved_panel is not self._panel:
            self._resolve()
        theme = ctx.theme
        wu, hu = ctx.size_units
        pad_x, pad_y = viewer_pad(ctx)
        bg = _content_bg(theme)
        # Like the other viewers: over an animated background the page fill is
        # dropped so the scene reads at full strength.
        if not ctx.wallpaper:
            ctx.fill_rect(0, 0, wu, hu, Style(bg=bg))

        text_fg = theme.text if theme is not None else (212, 212, 212)
        muted = theme.muted_text if theme is not None else (150, 150, 150)
        accent = theme.accent if theme is not None else (0, 122, 204)

        # Header — file name left, position / dimensions / zoom right.
        head_h = 1.0 + pad_y
        header_bg = _header_bg(theme)
        ctx.fill_rect(0, 0, wu, head_h, Style(bg=header_bg))
        iw = max(1.0, wu - 2 * pad_x)
        header = f" {self.path.name}"
        if len(self.paths) > 1:
            header += f"  ({self.index + 1}/{len(self.paths)})"
        ctx.draw_text(pad_x, pad_y,
                      elide(header, iw, where="end", measure=ctx.measure_text),
                      Style(fg=accent, bg=header_bg, attr=TextAttribute.BOLD))
        info = f"{self._dimensions_label()} "
        if self._can_render(ctx) and self.zoom > MIN_ZOOM:
            info = f"{self.zoom:.1f}x  " + info
        ctx.draw_text(max(pad_x, wu - pad_x - len(info)), pad_y, info,
                      Style(fg=muted, bg=header_bg))

        # Body — the picture, or the metadata card where it cannot be drawn.
        fy = hu - footer_height(ctx) - pad_y
        body_h = max(1.0, fy - head_h)
        self._body_rect = (pad_x, head_h, iw, body_h)
        # The *physical* pixel size of a base unit, not base_size: on a character
        # grid base_size is (1, 1) but a cell is taller than wide, and the image
        # fit is aspect-sensitive — a square-cell assumption crops to the wrong
        # aspect and the terminal letterboxes the picture. On GUI the two agree.
        base_w, base_h = ctx.base_pixel_size
        self._view = (iw, body_h, base_w, base_h)  # for pan clamping between frames
        if self._can_render(ctx):
            self._draw_image(ctx, pad_x, head_h, iw, body_h, base_w, base_h)
        else:
            self._draw_card(ctx, pad_x, head_h, iw, body_h, text_fg, muted, bg)

        self._hint_hits = draw_status_bar(ctx, fy, self._hint(ctx), pad_x=pad_x,
                                          bottom_pad=pad_y, owner=self)

    def _draw_image(self, ctx, x: float, y: float, body_w: float, body_h: float,
                    base_w: float, base_h: float) -> None:
        """Draw the picture into the body at ``(x, y)``.

        The *scaled-image-clipped-to-the-client-area* geometry (``_fill_geometry``)
        drives every zoom level, including the fit level. At fit it returns a
        **centered** destination box holding the whole image (``src=(0,0,1,1)``),
        so the letterbox splits evenly — a plain ``fit="contain"`` would let a
        terminal place the letterboxed picture at the top-left of its cell box,
        leaving all the empty space at the bottom. Zoomed in, the box grows to
        cover the client area so the image fills it. Dest and source stay
        proportional, so ``fit="fill"`` draws them undistorted."""
        geom = self._fill_geometry(body_w, body_h, base_w, base_h)
        if geom is None:  # size unknown — let the backend contain the whole image
            ctx.draw_image(x, y, self._source,
                           hints={"w": body_w, "h": body_h, "fit": "contain",
                                  "src": None, "alt": "🖼"})
            return
        (dx, dy, dw, dh), src = geom
        ctx.draw_image(x + dx, y + dy, self._source,
                       hints={"w": dw, "h": dh, "fit": "fill", "src": src,
                              "alt": "🖼"})

    def _dimensions_label(self) -> str:
        """The right-hand header tag: pixel dimensions and file size, as far as
        each is known."""
        parts = []
        if self._size is not None:
            parts.append(f"{self._size[0]}x{self._size[1]}")
        if self._bytes is not None:
            parts.append(_format_size(self._bytes))
        return "  ".join(parts)

    def _card_reason(self, ctx) -> list[str]:
        """Why the picture is not on screen, in the order the reasons actually
        apply. A file that failed says so; one still being read on the worker
        says that; a format nothing here reads says what would read it;
        otherwise it is the terminal that cannot show pictures at all, whatever
        the file is."""
        if self._error is not None:
            return [self._error]
        if self._loading:
            return [_tr.label("image_viewer.loading")]
        if not _have_pillow():
            return [_tr.label("image_viewer.need_pillow")]
        if not ctx.images:
            return [_tr.label("image_viewer.no_terminal_images"),
                    _tr.label("image_viewer.try_terminals")]
        return [_tr.label("image_viewer.cannot_decode")]

    def _draw_card(self, ctx, x: float, y: float, w: float, h: float,
                   text_fg, muted, bg) -> None:
        """The fallback shown when the picture cannot be drawn: the file's format,
        dimensions and size, centered, with the reason underneath. Better than the
        Panel's lone alt glyph — opening an image still tells you what it is."""
        suffix = (self.path.suffix or "").lstrip(".").upper()
        rows = [(f"[ {suffix} ]" if suffix else "[ IMAGE ]", text_fg)]
        label = self._dimensions_label()
        if label:
            rows.append((label, text_fg))
        for line in self._card_reason(ctx):
            rows.append((line, muted))
        top = y + max(0.0, (h - len(rows)) / 2.0)
        for offset, (line, color) in enumerate(rows):
            text = elide(line, w, where="end", measure=ctx.measure_text)
            width = ctx.measure_text(text)
            ctx.draw_text(x + max(0.0, (w - width) / 2.0), top + offset, text,
                          Style(fg=color, bg=bg))

    def _hint(self, ctx) -> list:
        """The footer key hints — only for what is actually available: zoom and
        pan are omitted where no picture can be drawn, prev/next where the file
        has no siblings."""
        quit_k = footer_key("quit", _CONTEXT, "q")
        help_k = footer_key("help", _CONTEXT, "F1")
        parts = []
        if self._can_render(ctx):
            # Named from the live keymap, not the default ``+/-``, so a rebind
            # reads the same here as in the help dialog (issue #382). The pair
            # takes each action's first key: zoom is bound twice by default
            # (``+``/``=``, ``-``/``_``) and the bar has no room for all four.
            parts += footer_pair_hint("image_viewer.zoom_in", "image_viewer.zoom_out", _CONTEXT,
                                      _tr.label("hint.image_viewer.zoom"), ("zoom_in", "zoom_out"))
            if self.zoom > MIN_ZOOM:
                parts.append(key(_pan_keys_label(), _tr.label("hint.image_viewer.pan")))
                parts.append(key(footer_key("image_viewer.zoom_reset", _CONTEXT, "0"), _tr.label("hint.image_viewer.fit"),
                                 icon="fit_screen"))
        if len(self.paths) > 1:
            parts.append(pair(footer_key("image_viewer.prev", _CONTEXT, "p"),
                              footer_key("image_viewer.next", _CONTEXT, "n"),
                              _tr.label("hint.image_viewer.prev_next"), ("skip_previous", "skip_next")))
        parts.append(key(help_k, _tr.label("hint.image_viewer.help"), icon="help_outline"))
        parts.append(key(f"{quit_k}/Esc", _tr.label("hint.image_viewer.close"), icon="close"))
        return parts

    # --- events ---------------------------------------------------------------

    #: The keys the footer names, as drawn: a click on one presses it
    #: (:mod:`xefm.hint_bar`).
    _hint_hits: list = []

    def handle_event(self, event: Event) -> bool:
        if click_hint(self, self._hint_hits, event):
            return True
        if event.type is EventType.MOUSE_SCROLL:
            # Scroll zooms about the center, the convention every image viewer
            # uses; panning is the drag gesture below.
            uy = event.hints.get("scroll_units")
            delta = float(uy) if uy is not None else float(event.scroll)
            if delta:
                self._zoom_by(ZOOM_STEP ** delta)
            return True
        if event.type in (EventType.MOUSE_DOWN, EventType.MOUSE_DRAG, EventType.MOUSE_UP):
            self._drag_mouse(event)
            return True
        if event.type is not EventType.KEY:
            return True  # modal: swallow other non-key events
        # Every key here is a named action in the ``image_viewer`` context
        # (xefm.actions), resolved against that context alone — which is what
        # lets '-' and the arrows keep sharing bindings with the file list's
        # own actions without either surface stealing the other's key. Esc is
        # the universal modal dismiss and stays hardcoded.
        action = find_action_for_event(event, context=_CONTEXT)
        if event.means("escape") or action == "quit":
            self._close()
            return True
        if action == "help":
            self._show_help()
            return True
        handler = self._handlers_table().get(action)
        if handler is not None:
            handler()
        return True

    #: The command palette's view of this surface (#900): its action context,
    #: the actions it can run by name, and running one without a key - so the
    #: palette opened over it offers what this surface does first.
    palette_context = _CONTEXT

    def palette_actions(self) -> set:
        return {"quit", "help", *self._handlers_table()}

    def run_action(self, name: str) -> bool:
        if name == "quit":
            self._close()
        elif name == "help":
            self._show_help()
        else:
            handler = self._handlers_table().get(name)
            if handler is None:
                return False
            handler()
        return True

    def _handlers_table(self) -> dict:
        """This viewer's actions, by name."""
        if self._handlers is None:
            self._handlers = {
                "image_viewer.zoom_in": lambda: self._zoom_by(ZOOM_STEP),
                "image_viewer.zoom_out": lambda: self._zoom_by(1.0 / ZOOM_STEP),
                "image_viewer.zoom_reset": self._zoom_reset,
                "image_viewer.next": lambda: self._step_image(1),
                "image_viewer.prev": lambda: self._step_image(-1),
                "image_viewer.pan_left": lambda: self._pan_by(-PAN_STEP, 0.0),
                "image_viewer.pan_right": lambda: self._pan_by(PAN_STEP, 0.0),
                "image_viewer.pan_up": lambda: self._pan_by(0.0, -PAN_STEP),
                "image_viewer.pan_down": lambda: self._pan_by(0.0, PAN_STEP),
                "image_viewer.first": lambda: self._step_image(-self.index),
                "image_viewer.last": lambda: self._step_image(
                    len(self.paths) - 1 - self.index),
            }
            # The app-wide actions any surface may run (#900).
            self._handlers.update(surface_actions.handlers())
        return self._handlers

    def _zoom_reset(self) -> None:
        self.zoom = MIN_ZOOM
        self.cx = self.cy = 0.5

    def _drag_mouse(self, event: Event) -> None:
        """Drag to pan: a press anchors, each drag step converts the pointer
        delta into a pan proportional to the body rect, so the image tracks the
        pointer. Only meaningful while zoomed in — at fit there is nowhere to go."""
        if event.type is EventType.MOUSE_UP:
            self._drag = None
            return
        position = (float(event.x), float(event.y))
        if event.type is EventType.MOUSE_DOWN:
            self._drag = position
            return
        if self._drag is None or self._body_rect is None or self.zoom <= MIN_ZOOM:
            return
        _, _, body_w, body_h = self._body_rect
        dx, dy = position[0] - self._drag[0], position[1] - self._drag[1]
        self._drag = position
        # Dragging right moves the image right, i.e. the window left — hence the
        # negated delta.
        if body_w > 0 and body_h > 0:
            self._pan_by(-dx / body_w, -dy / body_h)

    # --- chrome ---------------------------------------------------------------

    def _close(self) -> None:
        panel = self._panel
        self._release_temp()
        # A load still out lands on a viewer that is gone: the tick drops it
        # (and its staged copy) instead of adopting it.
        self._load_gen += 1
        self._loading = False
        if panel is not None and panel.has_layer(self):
            close_viewer(panel, self, lambda: self._closed(panel))

    def _closed(self, panel) -> None:
        panel.remove_layer(self)
        # Only after the layer is gone: the callback restores the theme's
        # post-effect the app suspended while the picture was up. Reached only
        # from a close on the top layer, so a stray close cannot fire it.
        if self._on_close is not None:
            self._on_close()

    def _show_help(self) -> None:
        if self._panel is None:
            return
        rows = [
            (_keys_display("image_viewer.zoom_in", "+"), _tr.label("viewer_help.image.zoom_in")),
            (_keys_display("image_viewer.zoom_out", "-"), _tr.label("viewer_help.image.zoom_out")),
            (_keys_display("image_viewer.zoom_reset", "0"), _tr.label("viewer_help.image.fit_to_window")),
            (_pan_keys_label(), _tr.label("viewer_help.image.pan_while_zoomed_in")),
            (_tr.label("viewer_help.image.key_drag"), _tr.label("viewer_help.image.pan_with_the_mouse")),
            (_tr.label("viewer_help.image.key_scroll"), _tr.label("viewer_help.image.zoom_in_out")),
        ]
        if len(self.paths) > 1:
            rows += [
                (_keys_display("image_viewer.next", "n"), _tr.label("viewer_help.image.next_image")),
                (_keys_display("image_viewer.prev", "p"), _tr.label("viewer_help.image.previous_image")),
                (f'{_keys_display("image_viewer.first")} / '
                 f'{_keys_display("image_viewer.last")}', _tr.label("viewer_help.image.first_last_image")),
            ]
        rows += [
            (_keys_display("help", "F1"), _tr.label("viewer_help.image.this_help")),
            (_keys_display("quit", "q") + " / Esc", _tr.label("viewer_help.image.close")),
        ]
        show_markdown(self._panel, keys_markdown(rows),
                      title=_tr.title("dlg.show_help.title"), z=self._child_z)


def show_image_viewer(panel: Any, path, siblings: Sequence | None = None,
                      index: int = 0, z: int = VIEWER_Z, on_close=None,
                      on_navigate=None) -> ImageViewer:
    """Push a full-window modal :class:`ImageViewer` over ``panel``.

    ``siblings`` is the image files from the pane the viewer was opened from, in
    the order the user sees them, so prev/next walks that list; ``index`` is
    ``path``'s position in it. Omit both to view a single image with navigation
    disabled. ``on_close`` runs once when the viewer closes (the app restores the
    post-effect it suspended for a faithful picture); ``on_navigate(path)`` runs
    each time prev/next or Home/End moves to another image (the app keeps the
    pane's cursor on the shown file). Like the other viewers, ``reflow``
    re-derives the layer rect from the live window size each render, so it
    follows resizes."""
    # The panel goes in through the constructor, not after it: resolving the
    # first image asks the backend what it can read and how big this one is.
    viewer = ImageViewer(path, siblings=siblings, index=index, on_close=on_close,
                         on_navigate=on_navigate, panel=panel)
    sw, sh = panel_size(panel)
    viewer._child_z = z + 10  # help overlay stacks above the viewer's own layer
    panel.push_layer(viewer, z=z, hints=viewer_layer_hints(sw, sh),
                     reflow=lambda sw, sh: Rect(0, 0, sw, sh))
    animate_viewer_open(panel, viewer)
    return viewer
