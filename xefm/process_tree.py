"""Start a child process as the root of a tree that can be stopped whole:
on POSIX a session of its own (``os.killpg``), on Windows a job object (the
process starts suspended, joins, then resumes) with ``taskkill /T`` as the
fallback. Shared by the command list (:mod:`xefm.command_list`) and the
background external programs (``XeFMApp._start_program``, #1155).

    kwargs, job = tree_popen_kwargs(base_kwargs)
    proc = subprocess.Popen(..., **kwargs)
    if job:
        job.attach(proc.pid)
    ...
    kill_tree(proc, job)   # to stop it
    if job:
        job.close()        # once it has ended
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from typing import Optional

from xefm.external_programs import SUBPROCESS_NO_WINDOW
from xefm.log_manager import getLogger

logger = getLogger("ProcTree")

WINDOWS = sys.platform == "win32"

#: ``CreateProcess``'s flag, which :mod:`subprocess` does not name.
CREATE_SUSPENDED = 0x00000004


class Job:
    """A Windows job object holding a process started suspended, and all it
    starts. :meth:`attach` resumes the process whether or not it could join;
    when it could not, :meth:`terminate` returns False and the caller falls
    back to ``taskkill``."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes
        self._ctypes = ctypes
        k = self._k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.OpenThread.restype = wintypes.HANDLE
        k.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k.ResumeThread.argtypes = [wintypes.HANDLE]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        k.Thread32First.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
        k.Thread32Next.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
        self._handle = k.CreateJobObjectW(None, None)
        self._joined = False

    def attach(self, pid: int) -> None:
        k = self._k32
        if self._handle:
            process = k.OpenProcess(0x0101, False, pid)  # SET_QUOTA | TERMINATE
            if process:
                self._joined = bool(k.AssignProcessToJobObject(self._handle, process))
                k.CloseHandle(process)
        if not self._joined:
            logger.warning(f"The command could not join a job object "
                           f"(error {self._ctypes.get_last_error()})")
        self._resume(pid)

    def _resume(self, pid: int) -> None:
        """Resume the threads of ``pid`` — a process created suspended has one."""
        ctypes, k = self._ctypes, self._k32
        from ctypes import wintypes

        class THREADENTRY32(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                        ("th32ThreadID", wintypes.DWORD),
                        ("th32OwnerProcessID", wintypes.DWORD),
                        ("tpBasePri", wintypes.LONG), ("tpDeltaPri", wintypes.LONG),
                        ("dwFlags", wintypes.DWORD)]

        snapshot = k.CreateToolhelp32Snapshot(0x4, 0)  # TH32CS_SNAPTHREAD
        if snapshot in (None, wintypes.HANDLE(-1).value):
            logger.error(f"Could not list the command's threads to start it "
                         f"(error {ctypes.get_last_error()})")
            return
        try:
            entry = THREADENTRY32(dwSize=ctypes.sizeof(THREADENTRY32))
            more = k.Thread32First(snapshot, ctypes.byref(entry))
            while more:
                if entry.th32OwnerProcessID == pid:
                    thread = k.OpenThread(0x0002, False, entry.th32ThreadID)  # SUSPEND_RESUME
                    if thread:
                        k.ResumeThread(thread)
                        k.CloseHandle(thread)
                more = k.Thread32Next(snapshot, ctypes.byref(entry))
        finally:
            k.CloseHandle(snapshot)

    def terminate(self) -> bool:
        return self._joined and bool(self._k32.TerminateJobObject(self._handle, 1))

    def close(self) -> None:
        if self._handle:
            self._k32.CloseHandle(self._handle)
            self._handle = None


def kill_tree(proc: subprocess.Popen, job: Optional[Job]) -> None:
    """Stop ``proc`` and everything it started."""
    try:
        if WINDOWS:
            if not (job and job.terminate()):
                said = subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                                      capture_output=True, **SUBPROCESS_NO_WINDOW)
                if said.returncode != 0:
                    logger.warning("taskkill could not stop the command's process tree: "
                                   + said.stderr.decode("mbcs", errors="replace").strip())
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError) as e:
        logger.warning(f"Could not stop the command's process tree: {e}")
    try:
        proc.kill()
    except OSError:
        pass


def tree_popen_kwargs(base: dict) -> "tuple[dict, Optional[Job]]":
    """``base`` plus what makes the child the root of a stoppable tree, and
    the job object to :meth:`Job.attach` it to once it exists (None on
    POSIX, where its session is the tree)."""
    kwargs = dict(base)
    if WINDOWS:
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | CREATE_SUSPENDED
        return kwargs, Job()
    kwargs["start_new_session"] = True
    return kwargs, None
