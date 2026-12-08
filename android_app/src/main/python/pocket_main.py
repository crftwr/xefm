"""XeFM Pocket entry point (crftwr/xefm#1059): `mode` "xefm" (the default) runs
XeFM; the others are development probes (PuiKit demos, key echo, a script).

Runs on a dedicated Python thread the activity starts; the Android main thread
only replays frames and forwards input through deliver().
"""

import logging
import sys
import time

from puikit import EventType, Font, Panel, Style, TextAttribute
from puikit.backends.android_backend import AndroidBackend
from puikit.widgets import Button, Label, ListView

logging.basicConfig(level=logging.INFO, stream=sys.stderr)
logger = logging.getLogger("PocketMain")

_backends = {}


def deliver(window, text):
    from puikit.backends import android_backend
    android_backend.deliver(text, None if window == "main" else window)


def quit():
    for backend in list(_backends.values()):
        backend.quit()


_display = None


def run(bridge, mode, home=None, display=None, storage=None, left=None, right=None):
    global _display
    _display = display
    if mode == "xefm":
        _run_xefm(bridge, home, storage, left, right)
        return
    if mode == "script":
        # Development probe: run <home>/probe.py (pushed with run-as), no UI.
        import os, runpy, traceback
        if home:
            os.environ["HOME"] = home
        try:
            runpy.run_path(os.path.join(home or ".", "probe.py"), run_name="__main__")
        except BaseException:
            logger.error("probe failed:\n%s", traceback.format_exc())
        logger.info("probe done")
        return
    t0 = time.perf_counter()
    backend = AndroidBackend(bridge, base_font=Font(size=12.0, monospace=True))
    _backends["top"] = backend
    logger.info("backend constructed in %.1f ms", (time.perf_counter() - t0) * 1000)
    if mode == "catalog":
        _run_catalog(backend)
    elif mode == "keys":
        _run_keys(backend)
    else:
        _run_dual(backend)


def _run_keys(backend):
    with backend:
        cols, rows = backend.size
        panel = Panel(backend)
        panel.add(Label("XeFM Pocket - PuiKit on Android", Style(attr=TextAttribute.BOLD)),
                  x=1, y=0, w=cols - 2, h=1)
        info = Label(f"{cols} x {rows} base units  |  日本語の表示テスト ▶ ♡", Style())
        panel.add(info, x=1, y=1, w=cols - 2, h=1)
        last = Label("press a key", Style(fg=(120, 200, 255)))
        panel.add(last, x=1, y=2, w=cols - 2, h=1)
        items = [f"item {i:02d}  file_{i:02d}.txt" for i in range(60)]
        lst = ListView(items)
        panel.add(lst, x=1, y=4, w=cols - 2, h=rows - 5)
        panel.focus(lst)
        panel.render()

        def on_event(event):
            if event.type is EventType.KEY:
                mods = "+".join(sorted(event.modifiers))
                last.text = f"key: {mods + '+' if mods else ''}{event.key}"
            panel.dispatch_event(event)
            panel.render()

        backend.run_event_loop(on_event)


def _run_dual(backend):
    """Top screen displays, bottom screen operates (concept section 5)."""
    with backend:
        cols, rows = backend.size
        top = Panel(backend)
        top.add(Label("XeFM Pocket - top screen (display)", Style(attr=TextAttribute.BOLD)),
                x=1, y=0, w=cols - 2, h=1)
        status = Label("D-pad moves the list; tap a button below", Style(fg=(120, 200, 255)))
        top.add(status, x=1, y=1, w=cols - 2, h=1)
        items = [f"file_{i:02d}.txt" for i in range(60)]
        lst = ListView(items)
        top.add(lst, x=1, y=3, w=cols - 2, h=rows - 4)
        top.focus(lst)
        top.render()

        try:
            window = backend.create_window(40, 8, platform_options={"android": {"display": _display}})
        except Exception as e:
            logger.warning("no secondary window: %s", e)
            window = None
        if window is not None:
            bcols, brows = (int(v) for v in window.size_units)
            bottom = Panel(backend, window=window)
            bottom.add(Label("bottom screen (operate)", Style(attr=TextAttribute.BOLD)),
                       x=1, y=0, w=bcols - 2, h=1)

            def act(name):
                def run():
                    status.text = f"{name}: {lst.items[lst.selected] if hasattr(lst, 'items') else ''}"
                    top.render()
                return run

            for i, name in enumerate(["Copy", "Move", "Rename", "Delete"]):
                bottom.add(Button(name, on_click=act(name)), x=1 + (i % 2) * (bcols // 2), y=2 + (i // 2) * 4,
                           w=bcols // 2 - 2, h=3)
            bottom.add(Label(f"{bcols} x {brows} units on the presentation display", Style()),
                       x=1, y=brows - 1, w=bcols - 2, h=1)
            bottom.render()

        def on_event(event):
            if event.type is EventType.KEY:
                status.text = f"key: {event.key}"
            top.dispatch_event(event)
            top.render()

        backend.run_event_loop(on_event)


def _run_catalog(backend):
    # PuiKit's demo catalog, unchanged, with create_backend answering ours.
    import puikit.backends
    puikit.backends.create_backend = lambda name, **kwargs: backend
    sys.argv = ["demo_catalog", "--backend", "android"]
    import demo_catalog.main as demo
    demo.create_backend = puikit.backends.create_backend
    demo.main()


def _run_xefm(bridge, home, storage=None, left=None, right=None):
    """XeFM itself, unchanged: the launcher registers the bridge, and XeFM's
    own main() creates the backend by name (--backend android)."""
    import os
    if home:
        os.environ["HOME"] = home
    from puikit.backends import android_backend

    android_backend.set_bridge(bridge)
    _install_programs(home)
    import xefm.app
    sys.argv = ["xefm", "--backend", "android"] + _pane_args(home, storage, left, right)
    xefm.app.main()


def _pane_args(home, storage, left, right):
    """The panes' startup folders. A folder the intent names wins; otherwise
    XeFM restores where the panes were last time, as on a desktop - a folder
    given on the command line would replace that on every launch. Only the
    first launch, with nothing saved yet, starts in shared storage: its
    Download folder on the left (where files arriving on the device land)
    and the storage itself on the right. Home - the app's own folder - holds
    nothing a user brought; it is a favorite and a drive to go to."""
    import os
    state = os.path.join(home or os.path.expanduser("~"), ".xefm", "state.db")
    first = not os.path.exists(state)
    download = os.path.join(storage, "Download") if storage else None
    args = []
    if left or first:
        args += ["--left", left or (download if download and os.path.isdir(download)
                                    else storage or home or "/")]
    if right or first:
        args += ["--right", right or storage or home or "/"]
    return args


#: Programs the APK carries as lib<name>.so (jniLibs), by the name a shell or
#: XeFM runs them under.
_PROGRAMS = {"ssh": "libssh.so", "ssh-keygen": "libssh-keygen.so", "sftp": "libsftp.so",
             "micro": "libmicro.so"}


def _install_programs(home):
    """Put the APK's programs on PATH, as an app bundle would: symlinks in
    <home>/bin to nativeLibraryDir, the one directory an app may execute
    files from (targetSdk >= 29 forbids exec from its writable storage)."""
    import os
    from com.chaquo.python import Python
    libdir = Python.getPlatform().getApplication().getApplicationInfo().nativeLibraryDir
    bindir = os.path.join(home or os.environ.get("HOME", "."), "bin")
    os.makedirs(bindir, exist_ok=True)
    for name, lib in _PROGRAMS.items():
        target, link = os.path.join(libdir, lib), os.path.join(bindir, name)
        if not os.path.exists(target):
            continue
        if os.path.islink(link) and os.readlink(link) == target:
            continue
        if os.path.lexists(link):
            os.remove(link)
        os.symlink(target, link)  # the APK's path changes on every update
    os.environ["PATH"] = bindir + os.pathsep + os.environ.get("PATH", "/system/bin")
    logger.info("programs from %s on PATH via %s", libdir, bindir)
    # libarchive (.7z .rar .iso .cab .cpio .rpm): libarchive-c loads whatever
    # LIBARCHIVE names, read once at its import (xefm/archive_libarchive.py),
    # so this has to happen before XeFM starts.
    archive = os.path.join(libdir, "libarchive.so")
    if os.path.exists(archive) and not os.environ.get("LIBARCHIVE"):
        os.environ["LIBARCHIVE"] = archive
    _ssh_defaults(home or os.environ.get("HOME", "."))


#: Appended once to ~/.ssh/config (the app's own: nothing else reads it). One
#: connection per host, shared by the SFTP pane and every ssh in a terminal,
#: so "a shell on this server" is instant; kept for ten minutes after the last
#: user; probed every 30 s so a dead link (sleep, a Wi-Fi change) is noticed.
_SSH_BLOCK = """
# --- XeFM Pocket defaults (edit or delete freely; written once) ---
Host *
    ControlMaster auto
    ControlPath ~/.ssh/cm-%C
    ControlPersist 10m
    ServerAliveInterval 30
    ServerAliveCountMax 3
    StrictHostKeyChecking accept-new
"""
_SSH_MARK = "# --- XeFM Pocket defaults"


def _ssh_defaults(home):
    import os
    ssh = os.path.join(home, ".ssh")
    os.makedirs(ssh, mode=0o700, exist_ok=True)
    path = os.path.join(ssh, "config")
    text = open(path).read() if os.path.exists(path) else ""
    if _SSH_MARK in text:
        return
    with open(path, "a") as f:
        f.write(_SSH_BLOCK)
    os.chmod(path, 0o600)
    logger.info("ssh defaults written to %s", path)
