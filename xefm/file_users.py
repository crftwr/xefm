"""Which processes are holding a file — so a failed delete or move can say who
to close (Discussion #916).

On Windows a delete, move or rename of a file another process has open fails
with a sharing violation, and on every OS a busy mount point refuses to
unmount. The OS error names neither the process nor its window; this module
does:

- **Windows:** the Restart Manager (``RmStartSession`` /
  ``RmRegisterResources`` / ``RmGetList``) — documented, no admin rights
  needed for the user's own processes, and what installers use to say "close
  these apps first". A directory is looked up through the files inside it
  (Restart Manager takes files only), up to :data:`MAX_DIR_FILES` of them.
- **macOS / Linux:** ``lsof`` (``+D`` for a directory, ``+f --`` for a mount
  point); on Linux without ``lsof``, a walk of ``/proc/*/fd`` and
  ``/proc/*/cwd``.

Only local paths are looked up: a remote or an archive does not fail this way.
Ending a process is deliberately not offered — naming it is enough.

Everything here blocks (a subprocess, a directory walk), so callers run it on a
worker thread.
"""

from __future__ import annotations

import errno
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Callable, Iterable, Optional

from xefm.log_manager import getLogger


logger = getLogger("FileUsers")

#: How many files inside a directory Windows' lookup registers, at most. A
#: directory is looked up through its files; past this many the rest are not
#: looked at (the lookup would take longer than it is worth).
MAX_DIR_FILES = 4096
#: Seconds one ``lsof`` run may take before it is given up on.
LSOF_TIMEOUT = 30.0
#: Seconds one Restart Manager call is aimed at. Files are registered a batch
#: at a time and the batch is sized to take about this long, so a timeout or a
#: cancel is seen between batches (#1209).
_RM_BATCH_SECONDS = 0.5
_RM_BATCH_MIN = 8
_RM_BATCH_MAX = 1024
_FILE_ATTRIBUTE_READONLY = 0x1

# Windows errors that mean "another process has it open".
_ERROR_ACCESS_DENIED = 5
_ERROR_SHARING_VIOLATION = 32
_ERROR_LOCK_VIOLATION = 33
_IN_USE_WINERRORS = frozenset((_ERROR_SHARING_VIOLATION, _ERROR_LOCK_VIOLATION))
# POSIX errnos that mean the same: a busy mount point or directory, a running
# executable being written.
_IN_USE_ERRNOS = frozenset((errno.EBUSY, errno.ETXTBSY))


class LookupUnavailable(OSError):
    """There is no way to look up file users here (no ``lsof``, no Restart
    Manager)."""


@dataclass(frozen=True)
class FileUser:
    """One process holding a file open."""

    pid: int
    #: The program's name: the executable's file name, or ``lsof``'s command.
    name: str
    #: A window title or the friendly name Windows gives the app; ``""`` when
    #: there is none, or it says no more than ``name``.
    title: str = ""
    #: This process — XeFM itself (a viewer, an open archive).
    is_self: bool = False

    def label(self) -> str:
        """``Word (PID 1234) - report.docx``: what a dialog lists."""
        name = "XeFM (this app)" if self.is_self else self.name
        text = f"{name} (PID {self.pid})"
        if self.title and self.title != self.name:
            text += f" - {self.title}"
        return text


# --------------------------------------------------------------------------- #
# Which errors call for a lookup
# --------------------------------------------------------------------------- #

def _chain(exc: BaseException) -> Iterable[BaseException]:
    """``exc`` and what it was raised from — a storage layer wraps the OS
    error now and then."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        yield exc
        exc = exc.__cause__ or exc.__context__


def is_in_use_error(exc: BaseException) -> bool:
    """Whether ``exc`` says that another process has the file open: a
    sharing or lock violation on Windows, ``EBUSY`` / ``ETXTBSY`` anywhere."""
    for e in _chain(exc):
        if not isinstance(e, OSError):
            continue
        if getattr(e, "winerror", None) in _IN_USE_WINERRORS:
            return True
        if e.errno in _IN_USE_ERRNOS:
            return True
    return False


def may_be_in_use(exc: BaseException, path) -> bool:
    """Whether a lookup could explain ``exc`` raised on ``path``: an in-use
    error (:func:`is_in_use_error`), or — on Windows — access denied on a
    directory, which is how moving, renaming or removing a directory fails
    when some file inside it is open. Only a lookup that finds someone tells
    the two kinds of access denied apart, so a caller shows holders only when
    there are some."""
    if is_in_use_error(exc):
        return True
    if sys.platform != "win32":
        return False
    for e in _chain(exc):
        if isinstance(e, OSError) and getattr(e, "winerror", None) == _ERROR_ACCESS_DENIED:
            try:
                return os.path.isdir(str(path))
            except (OSError, ValueError):
                return False
    return False


#: ``scheme://`` — any location named by scheme, registered or not.
_URI = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]+://")


def is_local(path) -> bool:
    """Whether ``path`` is on this computer's filesystem — the only kind
    looked up."""
    from xefm import path_schemes
    text = str(path)
    return not (path_schemes.is_uri(text) or _URI.match(text))


# --------------------------------------------------------------------------- #
# The lookup
# --------------------------------------------------------------------------- #

def find_users(paths: Iterable, *, timeout: Optional[float] = None,
               cancelled: Optional[Callable[[], bool]] = None) -> list[FileUser]:
    """The processes holding any of ``paths`` (or, for a directory, anything
    inside it), one entry per process, XeFM itself last. Non-local paths are
    skipped. Raises :class:`LookupUnavailable` when this OS offers no way to
    look; any other failure is logged and yields what was found so far.

    ``timeout`` is the seconds the whole lookup may take; ``None`` is no limit
    but a cancel (one ``lsof`` run still stops at :data:`LSOF_TIMEOUT`)."""
    return find_users_within(paths, timeout=timeout, cancelled=cancelled)[0]


def find_users_within(paths: Iterable, *, timeout: Optional[float] = None,
                      cancelled: Optional[Callable[[], bool]] = None
                      ) -> tuple[list[FileUser], bool]:
    """:func:`find_users`, and whether it looked at everything - false when
    the timeout or a cancel stopped it first (#1209), so a caller can offer
    to look again without the limit."""
    local = [os.path.abspath(str(p)) for p in paths if is_local(p)]
    if not local:
        return [], True
    deadline = None if timeout is None else time.monotonic() + timeout
    if sys.platform == "win32":
        users, complete = _windows_users(local, deadline, cancelled)
    else:
        users, complete = _posix_users(local, deadline, cancelled)
    me = os.getpid()
    unique: dict[int, FileUser] = {}
    for u in users:
        if u.pid not in unique:
            unique[u.pid] = FileUser(u.pid, u.name, u.title, u.pid == me)
    found = sorted(unique.values(), key=lambda u: (u.is_self, u.name.lower(), u.pid))
    return found, complete


def _remaining(deadline: Optional[float]) -> Optional[float]:
    """Seconds left before ``deadline`` (never below zero), ``None`` for none."""
    return None if deadline is None else max(0.0, deadline - time.monotonic())


def describe(users: list[FileUser], limit: int = 8) -> str:
    """``Word (PID 1234), Excel (PID 99)`` for a log line; ``""`` for none."""
    shown = [u.label() for u in users[:limit]]
    if len(users) > limit:
        shown.append(f"{len(users) - limit} more")
    return ", ".join(shown)


# --- POSIX ----------------------------------------------------------------- #

def _lsof_path() -> Optional[str]:
    return shutil.which("lsof") or next(
        (p for p in ("/usr/sbin/lsof", "/usr/bin/lsof", "/sbin/lsof")
         if os.access(p, os.X_OK)), None)


def _lsof_args(path: str) -> list[str]:
    """What ``lsof`` is asked for ``path``: everything open on the volume for
    a mount point, everything under a directory, the file itself otherwise."""
    if os.path.isdir(path) and not os.path.islink(path):
        if os.path.ismount(path):
            return ["+f", "--", path]
        return ["+D", path]
    return ["--", path]


def parse_lsof(output: str) -> list[FileUser]:
    """The processes in ``lsof -F pc`` output: a ``p<pid>`` line starts a
    process, a ``c<command>`` line names it; other fields are ignored."""
    users: list[FileUser] = []
    pid: Optional[int] = None
    name = ""

    def flush() -> None:
        if pid is not None:
            users.append(FileUser(pid, name or str(pid)))

    for line in output.splitlines():
        if not line:
            continue
        tag, value = line[0], line[1:]
        if tag == "p":
            flush()
            try:
                pid = int(value)
            except ValueError:
                pid = None
            name = ""
        elif tag == "c" and pid is not None:
            name = value
    flush()
    return users


def _posix_users(paths: list[str], deadline: Optional[float],
                 cancelled: Optional[Callable[[], bool]]) -> tuple[list[FileUser], bool]:
    lsof = _lsof_path()
    if lsof is None:
        # The Linux kernel's /proc, with each process's open files under
        # fd/ - Linux and Android alike (a BSD procfs has no fd/).
        if os.path.isdir("/proc/self/fd"):
            users = proc_users(paths, cancelled=cancelled)
            return users, not (cancelled is not None and cancelled())
        raise LookupUnavailable(errno.ENOENT, "lsof was not found")
    users: list[FileUser] = []
    complete = True
    for path in paths:
        if cancelled is not None and cancelled():
            return users, False
        left = _remaining(deadline)
        if left is not None and left <= 0:
            return users, False
        timeout = LSOF_TIMEOUT if left is None else min(left, LSOF_TIMEOUT)
        # -w: no warnings about other filesystems; +c 0: the whole command
        # name, not its first nine characters.
        cmd = [lsof, "-w", "+c", "0", "-F", "pc", *_lsof_args(path)]
        try:
            run = subprocess.run(cmd, capture_output=True, text=True,
                                 errors="replace", timeout=timeout,
                                 stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            logger.warning(f"lsof took longer than {timeout:g}s for {path}")
            complete = False
            continue
        except OSError as e:
            logger.error(f"Cannot run lsof: {e}")
            raise LookupUnavailable(e.errno or errno.EIO, str(e)) from e
        # lsof exits 1 when it found nothing, which is an answer, not a failure.
        users += parse_lsof(run.stdout)
    return users, complete


def _under(target: str, path: str, is_dir: bool) -> bool:
    if path == target:
        return True
    return is_dir and path.startswith(target.rstrip(os.sep) + os.sep)


def proc_users(paths: list[str], *, proc: str = "/proc",
               cancelled: Optional[Callable[[], bool]] = None) -> list[FileUser]:
    """Linux without ``lsof``: the processes in ``proc`` with a descriptor on,
    or the working directory in, one of ``paths`` (or anything under a
    directory among them). Only the user's own processes can be read."""
    targets = [(os.path.realpath(p), os.path.isdir(p)) for p in paths]
    users: list[FileUser] = []
    try:
        pids = [d for d in os.listdir(proc) if d.isdigit()]
    except OSError as e:
        raise LookupUnavailable(e.errno or errno.EIO, str(e)) from e
    for pid in pids:
        if cancelled is not None and cancelled():
            break
        base = os.path.join(proc, pid)
        links = [os.path.join(base, "cwd")]
        try:
            links += [os.path.join(base, "fd", fd)
                      for fd in os.listdir(os.path.join(base, "fd"))]
        except OSError:
            pass  # someone else's process, or it has exited
        for link in links:
            try:
                where = os.readlink(link)
            except OSError:
                continue
            if any(_under(t, where, d) for t, d in targets):
                try:
                    with open(os.path.join(base, "comm"), encoding="utf-8",
                              errors="replace") as f:
                        name = f.read().strip()
                except OSError:
                    name = pid
                users.append(FileUser(int(pid), name))
                break
    return users


# --- Windows --------------------------------------------------------------- #

def _expand_windows(paths: list[str],
                    cancelled: Optional[Callable[[], bool]]) -> list[str]:
    """The files Restart Manager is asked about: each file as it is, each
    directory as the files inside it (not through links), up to
    :data:`MAX_DIR_FILES` in all, read-only ones last."""
    files, read_only = _expand_windows_split(paths, cancelled)
    return files + read_only


def _expand_windows_split(paths: list[str], cancelled: Optional[Callable[[], bool]],
                          deadline: Optional[float] = None
                          ) -> tuple[list[str], list[str]]:
    """:func:`_expand_windows` as ``(files, read-only files)``. Restart
    Manager takes about 0.1 s for each read-only file and next to nothing for
    the others (#1209) - and Git's object files are read-only - so the
    read-only ones are looked at last, in batches sized for them."""
    files: list[str] = []
    read_only: list[str] = []

    def full() -> bool:
        return len(files) + len(read_only) >= MAX_DIR_FILES

    for path in paths:
        if not os.path.isdir(path):
            files.append(path)
            continue
        stack = [path]
        while stack and not full():
            if cancelled is not None and cancelled():
                return files, read_only
            if deadline is not None and time.monotonic() >= deadline:
                return files, read_only  # _rm_lookup then stops at once
            try:
                with os.scandir(stack.pop()) as it:
                    for entry in it:
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                # is_junction: Python 3.12+
                                if not getattr(entry, "is_junction", bool)():
                                    stack.append(entry.path)
                            elif _is_read_only(entry):
                                read_only.append(entry.path)
                            else:
                                files.append(entry.path)
                        except OSError:
                            continue
                        if full():
                            break
            except OSError:
                continue
    return files, read_only


def _is_read_only(entry) -> bool:
    """Whether a directory entry is a read-only file (Windows' attribute,
    which ``scandir`` has already read; never true elsewhere)."""
    attrs = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    return bool(attrs & _FILE_ATTRIBUTE_READONLY)


def _windows_users(paths: list[str], deadline: Optional[float],
                   cancelled: Optional[Callable[[], bool]]) -> tuple[list[FileUser], bool]:
    groups = _expand_windows_split(paths, cancelled, deadline)
    if cancelled is not None and cancelled():
        return [], False
    if not any(groups):
        return [], deadline is None or time.monotonic() < deadline
    try:
        infos, complete = _rm_lookup(groups, deadline, cancelled)
    except OSError as e:
        logger.error(f"Restart Manager lookup failed: {e}")
        raise LookupUnavailable(e.errno or errno.EIO, str(e)) from e
    users = []
    for pid, app_name in infos:
        exe = _process_name(pid)
        title = _window_title(pid) or app_name
        users.append(FileUser(pid, exe or app_name or str(pid),
                              "" if title == exe else title))
    return users, complete


def _rm_lookup(groups, deadline: Optional[float],
               cancelled: Optional[Callable[[], bool]]
               ) -> tuple[list[tuple[int, str]], bool]:
    """:func:`_rm_get_list` over each list of files in ``groups`` a batch at
    a time, stopping at ``deadline`` (``None``: none) or a cancel with what
    was found so far (#1209) - and whether it got through them all. One call cannot be interrupted, so each batch is sized from the
    last one's time per file to take about :data:`_RM_BATCH_SECONDS`, starting
    small again for each group: a group's files cost about the same, a
    different group's may not."""
    infos: list[tuple[int, str]] = []
    total = sum(len(g) for g in groups)
    done = 0
    for files in groups:
        size, i = _RM_BATCH_MIN, 0
        while i < len(files):
            if cancelled is not None and cancelled():
                logger.info(f"Holder lookup cancelled after {done} of {total} files")
                return infos, False
            if deadline is not None and time.monotonic() >= deadline:
                logger.info(f"Holder lookup stopped at its timeout after {done} "
                            f"of {total} files")
                return infos, False
            batch = files[i:i + size]
            started = time.monotonic()
            infos.extend(_rm_get_list(batch))
            i += len(batch)
            done += len(batch)
            per_file = (time.monotonic() - started) / len(batch)
            fit = int(_RM_BATCH_SECONDS / per_file) if per_file > 0 else _RM_BATCH_MAX
            size = max(_RM_BATCH_MIN, min(_RM_BATCH_MAX, size * 2, fit))
    return infos, True


def _rm_get_list(files: list[str]) -> list[tuple[int, str]]:
    """``(pid, app name)`` for each process Restart Manager says holds one of
    ``files``."""
    import ctypes
    from ctypes import wintypes

    class RM_UNIQUE_PROCESS(ctypes.Structure):
        _fields_ = [("dwProcessId", wintypes.DWORD),
                    ("ProcessStartTime", wintypes.FILETIME)]

    class RM_PROCESS_INFO(ctypes.Structure):
        _fields_ = [("Process", RM_UNIQUE_PROCESS),
                    ("strAppName", wintypes.WCHAR * 256),
                    ("strServiceShortName", wintypes.WCHAR * 64),
                    ("ApplicationType", ctypes.c_int),
                    ("AppStatus", wintypes.ULONG),
                    ("TSSessionId", wintypes.DWORD),
                    ("bRestartable", wintypes.BOOL)]

    rm = ctypes.WinDLL("rstrtmgr")
    session = wintypes.DWORD()
    key = ctypes.create_unicode_buffer(33)  # CCH_RM_SESSION_KEY + 1
    code = rm.RmStartSession(ctypes.byref(session), 0, key)
    if code:
        raise OSError(errno.EIO, f"RmStartSession failed (code {code})")
    try:
        names = (wintypes.LPCWSTR * len(files))(*files)
        code = rm.RmRegisterResources(session, len(files), names, 0, None, 0, None)
        if code:
            raise OSError(errno.EIO, f"RmRegisterResources failed (code {code})")
        needed, count = wintypes.UINT(0), wintypes.UINT(0)
        reason = wintypes.DWORD()
        infos = None
        for _ in range(5):  # the list can grow between the two calls
            arr = (RM_PROCESS_INFO * max(needed.value, 1))()
            count.value = len(arr) if needed.value else 0
            code = rm.RmGetList(session, ctypes.byref(needed), ctypes.byref(count),
                                arr if count.value else None, ctypes.byref(reason))
            if code == 234:  # ERROR_MORE_DATA
                continue
            if code:
                raise OSError(errno.EIO, f"RmGetList failed (code {code})")
            infos = arr
            break
        if infos is None:
            return []
        return [(infos[i].Process.dwProcessId, infos[i].strAppName)
                for i in range(count.value)]
    finally:
        rm.RmEndSession(session)


def _process_name(pid: int) -> str:
    """The executable's file name, ``""`` when the process cannot be opened."""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    handle = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buf))
        if not k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return ""
        return os.path.basename(buf.value)
    finally:
        k32.CloseHandle(handle)


def _window_title(pid: int) -> str:
    """The title of ``pid``'s first visible top-level window, ``""`` if it
    has none."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32")
    found: list[str] = []
    proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(hwnd, _lparam):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if (owner.value != pid or not user32.IsWindowVisible(hwnd)
                or user32.GetWindow(hwnd, 4)):  # GW_OWNER: a dialog, not the main window
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        if buf.value:
            found.append(buf.value)
            return False
        return True

    user32.EnumWindows(proc_type(visit), 0)
    return found[0] if found else ""
