"""Shared storage on Android (XeFM Pocket, #1155): whether XeFM may read it,
and the way to the system setting that allows it.

Android gives an app its shared storage (``/storage/emulated/0``, an SD card,
a USB drive) by plain path only with "All files access"
(``MANAGE_EXTERNAL_STORAGE``). Without it a folder there lists empty or
refuses, which looks like XeFM losing the files. The app explains that and
offers the setting (``XeFMApp._explain_storage_access``); this module is the
platform's half: one question and one intent, through Chaquopy's ``java``
bridge. Everywhere else it answers ``None``, "not a question here".
"""

from __future__ import annotations

import sys

from xefm.log_manager import getLogger

logger = getLogger("Storage")

#: Where shared storage lives by path. ``/sdcard`` is a link to the first.
_SHARED_ROOTS = ("/storage/", "/sdcard", "/mnt/sdcard")


def all_files_access() -> bool | None:
    """True or False on Android 11+ (API 30: the setting exists there);
    None elsewhere and when the platform cannot be asked (Android 10 still
    has the older storage permission, which the manifest asks for)."""
    if sys.platform != "android":
        return None
    try:
        from java import jclass  # Chaquopy
        if jclass("android.os.Build$VERSION").SDK_INT < 30:
            return None
        return bool(jclass("android.os.Environment").isExternalStorageManager())
    except Exception as e:  # noqa: BLE001 - no bridge (a test, a probe): unknown
        logger.warning(f"Cannot ask for all files access: {e}")
        return None


def is_shared(path) -> bool:
    """Whether ``path`` is on shared storage - the places All files access
    opens. XeFM's home (the app's own folder) is not."""
    text = str(path)
    return any(text == root.rstrip("/") or text.startswith(root.rstrip("/") + "/")
               for root in _SHARED_ROOTS)


def open_settings() -> bool:
    """Open the system's All files access page for XeFM. True when it opened.
    From the app's context, so a new task; Back comes back to XeFM."""
    try:
        from java import jclass  # Chaquopy
        from com.chaquo.python import Python
        app = Python.getPlatform().getApplication()
        Intent = jclass("android.content.Intent")
        intent = Intent(jclass("android.provider.Settings").ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                        jclass("android.net.Uri").parse("package:" + app.getPackageName()))
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        app.startActivity(intent)
        logger.info("Opened the all files access setting")
        return True
    except Exception as e:  # noqa: BLE001 - a platform refusal, reported
        logger.error(f"Cannot open the all files access setting: {e}")
        return False
