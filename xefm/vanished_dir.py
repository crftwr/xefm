"""Where a pane goes when the directory it shows goes away.

A directory a pane is standing in can stop existing under it: a USB drive or
an SD card is pulled out, a volume is ejected from Finder or Explorer rather
than from XeFM, another program deletes the folder. The pane should not stay
parked on a path that is no longer there; it moves up to the nearest directory
that still exists, the way the user would have walked out of it.

This module holds the two decisions that need no UI: which errors mean "gone"
(as opposed to "cannot read it right now"), and where to go instead. Both do
blocking I/O, so they are called on a worker thread.
"""

import errno
import os

#: Windows errors that mean the medium or the drive is not there. ERROR_NOT_READY
#: (21) is a card reader whose card was taken out: the drive letter stays, its
#: root cannot be read. ERROR_PATH_NOT_FOUND (3) and ERROR_INVALID_DRIVE (15)
#: are a drive letter that went with its device. ERROR_DEV_NOT_EXIST (55) is a
#: network or USB device that disconnected.
_WINDOWS_GONE = frozenset({3, 15, 21, 55})

#: POSIX errors that mean the device is gone, not that reading it failed.
#: ENODEV and ENXIO are what Linux and Android give for a device that went
#: away; EIO is left out on purpose - a failing but present disk gives it too,
#: and a pane must not walk out of a folder the user is still working in.
_POSIX_GONE = frozenset({errno.ENOENT, errno.ENODEV, errno.ENXIO})


def is_gone_error(error: OSError) -> bool:
    """Whether ``error``, raised reading a directory, means the directory (or
    the volume it was on) is no longer there."""
    if isinstance(error, FileNotFoundError):
        return True
    winerror = getattr(error, "winerror", None)
    if winerror is not None:
        return winerror in _WINDOWS_GONE
    return error.errno in _POSIX_GONE


def nearest_existing_dir(path) -> str | None:
    """The closest ancestor of ``path`` that is still a directory, or None when
    there is none worth standing in - the volume's root went too, as a Windows
    drive letter does (``E:\\`` has no parent to go to).

    ``path`` itself is not considered: it is the one that went away. A local
    path only; a URI (``ssh://``, ``archive://``) has no parent on this
    filesystem to look at."""
    current = os.path.abspath(os.fspath(str(path)))
    while True:
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent
        try:
            if os.path.isdir(current):
                return current
        except OSError:
            continue
