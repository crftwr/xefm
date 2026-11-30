"""
FileMonitorObserver - Monitors a single directory for filesystem changes.

This module wraps watchdog Observer and provides error handling and status
reporting for monitoring a single directory.
"""

import os
import platform
import sys
import threading
from pathlib import Path
from typing import Callable, Optional
from xefm.log_manager import getLogger

#: How long stopping a watcher may take before XeFM goes on without it.
STOP_TIMEOUT = 5.0

try:
    from watchdog.observers import Observer
    from watchdog.observers.polling import PollingObserver
    from watchdog.events import FileSystemEventHandler
    WATCHDOG_AVAILABLE = True
except ImportError:
    WATCHDOG_AVAILABLE = False
    Observer = None
    PollingObserver = None
    FileSystemEventHandler = None


if WATCHDOG_AVAILABLE and sys.platform == "win32":
    from watchdog.observers import winapi as _winapi

    #: watchdog 7 reads a directory through its own DirectoryChangeReader,
    #: whose thread closes the handle itself once it has left - the fix the
    #: emitter below makes for watchdog 6 and older, which close it on the
    #: stopping thread. With 7 the stock Observer is right and the subclass
    #: would reach for a handle that is no longer there.
    _WATCHDOG_CLOSES_ITS_OWN_HANDLE = hasattr(_winapi, "DirectoryChangeReader")
else:
    _WATCHDOG_CLOSES_ITS_OWN_HANDLE = True

#: The native observer's timeout, where it is not watchdog's default. watchdog
#: 7's Windows reader hands over a batch only once the directory has been
#: quiet for that long - a second by default, which a pane felt as a second's
#: lag before every refresh. XeFM debounces on its own, so a short one is
#: enough.
_NATIVE_OBSERVER_OPTIONS = ({"timeout": 0.1} if WATCHDOG_AVAILABLE and sys.platform == "win32"
                            and _WATCHDOG_CLOSES_ITS_OWN_HANDLE else {})

if WATCHDOG_AVAILABLE and sys.platform == "win32" and not _WATCHDOG_CLOSES_ITS_OWN_HANDLE:
    import contextlib
    from watchdog.observers.api import DEFAULT_OBSERVER_TIMEOUT, BaseObserver
    from watchdog.observers.read_directory_changes import WindowsApiEmitter
    from watchdog.observers.winapi import CancelIoEx, CloseHandle

    class _WindowsApiEmitter(WindowsApiEmitter):
        """watchdog's emitter, with its directory handle closed only once the
        thread reading it has left.

        watchdog closes the handle on the thread that calls ``stop()``, right
        after one ``CancelIoEx``. A reader caught between two
        ``ReadDirectoryChangesW`` calls misses that cancel, then calls again on
        the closed handle — or on whatever reused its value, the next watcher's
        directory handle as often as not — and the process dies with an access
        violation. Re-pointing a pane stops one watcher and starts another, so
        this is the everyday path, not a corner."""

        def on_thread_stop(self) -> None:
            handle = self._whandle
            if not handle:
                return
            if threading.current_thread() is not self:
                # Cancel until the reader is out: one cancel can land while it
                # is between calls and has nothing pending to cancel.
                while self.is_alive():
                    with contextlib.suppress(OSError):
                        CancelIoEx(handle, None)
                    self.join(0.05)
            self._whandle = None
            CloseHandle(handle)

    class _WindowsApiObserver(BaseObserver):
        def __init__(self, *, timeout: float = DEFAULT_OBSERVER_TIMEOUT) -> None:
            super().__init__(_WindowsApiEmitter, timeout=timeout)

    Observer = _WindowsApiObserver


if WATCHDOG_AVAILABLE:
    class XeFMFileSystemEventHandler(FileSystemEventHandler):
        """
        Handles filesystem events from watchdog.
        
        Filters events and forwards relevant changes to FileMonitorManager.
        Only processes events for immediate children of the watched directory,
        ignoring subdirectory events.
        """
        
        def __init__(self, callback: Callable, watched_path: str):
            """
            Initialize event handler.
            
            Args:
                callback: Function to call on events (event_type: str, filename: str) -> None
                watched_path: Directory being watched (for filtering subdirectory events)
            """
            super().__init__()
            self.callback = callback
            self.watched_path = Path(watched_path)
            self.logger = getLogger("FileMonitor")
        
        def _is_immediate_child(self, event_path: str) -> bool:
            """
            Check if the event path is an immediate child of the watched directory.
            
            Args:
                event_path: Path of the file/directory that triggered the event
                
            Returns:
                True if the path is an immediate child, False if it's in a subdirectory
            """
            event_path_obj = Path(event_path)
            
            # Get the parent directory of the event path
            parent = event_path_obj.parent
            
            # Check if the parent is exactly the watched directory
            return parent == self.watched_path
        
        def _get_filename(self, event_path: str) -> str:
            """
            Extract the filename from an event path.
            
            Args:
                event_path: Full path from the event
                
            Returns:
                Just the filename (last component of the path)
            """
            return Path(event_path).name
        
        def on_created(self, event):
            """
            Handle file/directory creation.
            
            Args:
                event: FileSystemEvent from watchdog
            """
            try:
                # Filter out subdirectory events first
                if not self._is_immediate_child(event.src_path):
                    return
                
                filename = self._get_filename(event.src_path)
                item_type = "Directory" if event.is_directory else "File"
                self.logger.debug(f"{item_type} created: {filename}")
                self.callback("created", filename)
            except Exception as e:
                self.logger.error(f"Error handling creation event: {e}")
        
        def on_deleted(self, event):
            """
            Handle file/directory deletion.
            
            Args:
                event: FileSystemEvent from watchdog
            """
            try:
                # Filter out subdirectory events first
                if not self._is_immediate_child(event.src_path):
                    return
                
                filename = self._get_filename(event.src_path)
                item_type = "Directory" if event.is_directory else "File"
                self.logger.debug(f"{item_type} deleted: {filename}")
                self.callback("deleted", filename)
            except Exception as e:
                self.logger.error(f"Error handling deletion event: {e}")
        
        def on_modified(self, event):
            """
            Handle file/directory modification.
            
            Args:
                event: FileSystemEvent from watchdog
            """
            try:
                event_path_obj = Path(event.src_path)
                
                # Special case: If the modified path IS the watched directory itself,
                # this indicates a change to its contents (child added/removed/modified).
                # This is how FSEvents reports directory content changes on macOS.
                # We should trigger a reload but not log a specific filename.
                if event_path_obj.resolve() == self.watched_path.resolve():
                    if event.is_directory:
                        self.logger.debug(f"Directory contents modified: {self.watched_path.name}")
                        self.callback("modified", "")
                        return
                
                # Filter out subdirectory events
                if not self._is_immediate_child(event.src_path):
                    return
                
                filename = self._get_filename(event.src_path)
                item_type = "Directory" if event.is_directory else "File"
                self.logger.debug(f"{item_type} modified: {filename}")
                self.callback("modified", filename)
            except Exception as e:
                self.logger.error(f"Error handling modification event: {e}")
        
        def on_attrib(self, event):
            """A file's metadata changed - its time, its permissions. watchdog
            7 reports this apart from a content change, where 6 called it
            modified; the listing shows both, so both reload it."""
            self.on_modified(event)

        def on_moved(self, event):
            """
            Handle file/directory rename/move.
            
            Handles four cases:
            1. Move within watched directory (rename) - treat as modified
            2. Move into watched directory from outside - treat as creation
            3. Move out of watched directory - treat as deletion
            4. Move within subdirectory - ignore
            
            Args:
                event: FileSystemMovedEvent from watchdog
            """
            try:
                src_is_child = self._is_immediate_child(event.src_path)
                dest_is_child = self._is_immediate_child(event.dest_path)
                
                item_type = "Directory" if event.is_directory else "File"
                
                # Case 1: Move within watched directory (rename)
                if src_is_child and dest_is_child:
                    # This is a rename operation within the watched directory
                    # We could treat this as a delete + create, but a single "modified" is more efficient
                    src_filename = self._get_filename(event.src_path)
                    dest_filename = self._get_filename(event.dest_path)
                    self.logger.debug(f"{item_type} renamed: {src_filename} -> {dest_filename}")
                    # Trigger a reload to show both the deletion and creation
                    self.callback("modified", dest_filename)
                
                # Case 2: Move into watched directory from outside (move-in)
                elif not src_is_child and dest_is_child:
                    # File/directory moved into the watched directory - treat as creation
                    filename = self._get_filename(event.dest_path)
                    self.logger.debug(f"{item_type} moved in: {filename}")
                    self.callback("created", filename)
                
                # Case 3: Move out of watched directory (move-out)
                elif src_is_child and not dest_is_child:
                    # File/directory moved out of the watched directory - treat as deletion
                    filename = self._get_filename(event.src_path)
                    self.logger.debug(f"{item_type} moved out: {filename}")
                    self.callback("deleted", filename)
                
                # Case 4: Move within subdirectory - ignore
                # (both src_is_child and dest_is_child are False)
            except Exception as e:
                self.logger.error(f"Error handling move event: {e}")

else:
    # Dummy class when watchdog is not available
    class XeFMFileSystemEventHandler:
        """Dummy event handler when watchdog is not available."""
        def __init__(self, callback: Callable, watched_path: str):
            pass


class FileMonitorObserver:
    """
    Monitors a single directory for filesystem changes.
    
    Wraps watchdog Observer and provides error handling and status reporting.
    """
    
    def __init__(self, path: Path, event_callback: Callable, logger, force_polling: bool = False, polling_interval: float = 5.0):
        """
        Initialize observer for a directory.
        
        Args:
            path: Directory path to monitor
            event_callback: Function to call on events (event_type: str, filename: str) -> None
            logger: Logger instance
            force_polling: If True, use polling mode even if native monitoring is available
            polling_interval: Polling interval in seconds for fallback mode (default: 5.0)
        """
        self.path = path
        self.event_callback = event_callback
        self.logger = logger
        self.force_polling = force_polling
        self.polling_interval = polling_interval
        
        # Observer state
        self.observer = None
        self.monitoring_mode = "disabled"
        self._event_handler = None
        # Set when a start failed because the directory cannot be read at all
        # (a folder a non-elevated process may not list, #909). Retrying will
        # not change that, so the manager gives up at once instead of walking
        # its retry ladder - and the pane's own "Permission denied" has already
        # told the user.
        self.unreadable = False
        
        # Log initialization with monitoring mode (Requirement 12.1)
        mode = "polling" if force_polling else "native (will attempt, may fallback to polling)"
        self.logger.debug(f"FileMonitorObserver initialized for {path} - monitoring mode: {mode}, polling interval: {polling_interval}s")
    
    def _detect_platform_and_api(self) -> tuple[str, str]:
        """
        Detect the current platform and available native monitoring API.
        
        Returns:
            Tuple of (platform_name, api_name) where:
            - platform_name: "Linux", "macOS", "Windows", or "Unknown"
            - api_name: "inotify", "FSEvents", "ReadDirectoryChangesW", or "unavailable"
        """
        system = platform.system()
        
        # Android reports itself as "Android" but has the Linux kernel's
        # inotify. (Importing watchdog's inotify module elsewhere fails in
        # ways that differ by platform, so this one asks the name.)
        if system in ("Linux", "Android"):
            # Check if inotify is available
            # On Linux, watchdog uses inotify which is available in kernel 2.6.13+
            # We can check if the inotify module can be imported
            try:
                # Try to import the inotify module that watchdog uses
                from watchdog.observers.inotify import InotifyObserver
                return ("Linux", "inotify")
            except ImportError:
                return ("Linux", "unavailable")
        
        elif system == "Darwin":
            # macOS uses FSEvents
            # Check if FSEvents is available
            try:
                from watchdog.observers.fsevents import FSEventsObserver
                return ("macOS", "FSEvents")
            except ImportError:
                return ("macOS", "unavailable")
        
        elif system == "Windows":
            # Windows uses ReadDirectoryChangesW
            # Check if the Windows API is available
            try:
                from watchdog.observers.read_directory_changes import WindowsApiObserver
                return ("Windows", "ReadDirectoryChangesW")
            except ImportError:
                return ("Windows", "unavailable")
        
        else:
            return (system, "unavailable")
    
    def start(self) -> bool:
        """
        Start monitoring the directory.

        Blocking: the liveness check below and watchdog's own setup both stat the
        directory, and a polling start scandirs all of it — seconds on a slow or
        unreachable mount. Call it from a worker, never from the UI thread; the
        manager's monitor worker is the one place that does (#410).

        Returns:
            True if monitoring started successfully, False otherwise
        """
        if not WATCHDOG_AVAILABLE:
            self.logger.error("watchdog library not available - cannot start monitoring")
            return False
        
        # One stat, not two: is_dir() is False for a directory that is gone as
        # well as for a path that was never one, and both end here. The check
        # cannot go away, though it looks like it only buys a better message:
        # macOS FSEvents accepts a path that does not exist and watches it
        # silently forever, so without this a vanished directory would report a
        # healthy observer and never reach the retry/fallback chain (#416).
        if not self.path.is_dir():
            # Debug, not error: this is one rung of a ladder that has its own
            # ending. The caller retries, falls back to polling, and says so
            # once if everything is exhausted — while this line fired on every
            # attempt, so a single missing directory produced five copies of it
            # among a dozen other ERROR lines, for a fact the pane's own
            # "Directory not found" had already stated.
            self.logger.debug(f"Cannot monitor - not an existing directory: {self.path}")
            return False

        # A directory that exists but may not be listed (#909) is found here,
        # before either start: watchdog's Windows reader opens the directory
        # on a thread of its own, so its PermissionError never reaches us -
        # the start waits 2 s and raises an empty queue.Empty, and the thread's
        # traceback goes to stderr. Opening it to list costs one call, on the
        # monitor worker.
        try:
            with os.scandir(self.path) as entries:
                next(entries, None)
        except PermissionError as e:
            self.logger.debug(f"Cannot monitor - permission denied: {self.path}: {e}")
            self.unreadable = True
            return False
        except OSError as e:
            # Anything else is left to the starts below, which say what failed.
            self.logger.debug(f"Listing probe failed for {self.path}: {e}")
        
        # Detect platform and monitoring API (Requirement 5.1, 5.2, 5.3)
        platform_name, api_name = self._detect_platform_and_api()
        self.logger.debug(f"Platform detected: {platform_name}, Native monitoring API: {api_name}")
        
        # If force_polling is True, skip native monitoring and go straight to polling
        if self.force_polling:
            self.logger.debug(f"Force polling mode requested for: {self.path}")
            return self._start_polling_observer()
        
        # If native API is unavailable, use polling
        if api_name == "unavailable":
            self.logger.debug(f"Native monitoring API not available on {platform_name}, using polling mode")
            return self._start_polling_observer()
        
        try:
            # Try to use native Observer first
            self.logger.debug(f"Attempting to start native monitoring for: {self.path} using {api_name}")
            self.observer = Observer(**_NATIVE_OBSERVER_OPTIONS)
            self.monitoring_mode = "native"
            
            # Create XeFMFileSystemEventHandler
            self._event_handler = XeFMFileSystemEventHandler(self.event_callback, str(self.path))
            
            # Schedule the observer to watch the directory
            # recursive=False means only watch the directory itself, not subdirectories
            self.observer.schedule(self._event_handler, str(self.path), recursive=False)
            
            # Start the observer thread
            self.observer.start()
            
            self.logger.debug(f"Successfully started native monitoring for: {self.path} using {api_name}")
            return True
            
        except PermissionError as e:
            # Debug: the polling start below decides. A folder that cannot be
            # listed fails there too and ends quietly as ``unreadable``.
            self.logger.debug(f"Native monitoring denied for {self.path}: {e}")
            return self._start_polling_observer()
        except Exception as e:
            self.logger.error(f"Native monitoring failed for {self.path}: {e}")
            self.logger.debug(f"Mode transition: native -> polling (reason: native monitoring initialization failed - {e})")
            
            return self._start_polling_observer()
    
    def _start_polling_observer(self) -> bool:
        """
        Start monitoring using polling observer.
        
        Uses the configured polling interval (default 5 seconds) for checking
        filesystem changes. This is used when native monitoring is unavailable
        or for unsupported backends like S3, network mounts, etc.
        
        Returns:
            True if polling started successfully, False otherwise
        """
        try:
            self.logger.debug(f"Starting polling observer for: {self.path} with interval: {self.polling_interval}s")
            
            # Fall back to polling observer with configured interval
            # The timeout parameter sets how often the observer checks for changes
            self.observer = PollingObserver(timeout=self.polling_interval)
            self.monitoring_mode = "polling"
            
            # Create XeFMFileSystemEventHandler
            self._event_handler = XeFMFileSystemEventHandler(self.event_callback, str(self.path))
            
            self.observer.schedule(self._event_handler, str(self.path), recursive=False)
            self.observer.start()
            
            self.logger.debug(f"Successfully started polling monitoring for: {self.path} (interval: {self.polling_interval}s)")
            return True
            
        except PermissionError as e:
            self.logger.debug(f"Cannot monitor - permission denied: {self.path}: {e}")
            self.observer = None
            self.monitoring_mode = "disabled"
            self.unreadable = True
            return False
        except Exception as e:
            self.logger.error(f"Failed to start polling monitoring for {self.path}: {e}")
            self.logger.error(f"Monitoring disabled for {self.path} - all monitoring methods failed")
            self.observer = None
            self.monitoring_mode = "disabled"
            return False
    
    def stop(self) -> None:
        """Stop monitoring and cleanup resources."""
        if self.observer is None:
            self.logger.debug(f"No active monitoring to stop for: {self.path}")
            return
        
        try:
            self.logger.debug(f"Stopping monitoring for: {self.path}")
            # watchdog's Observer.stop() joins its emitter threads with no
            # timeout, and on Windows an emitter can stay blocked in
            # ReadDirectoryChangesW: stop() then never returns, and neither
            # does whoever closed the pane or quit XeFM (the 1.18.0 release
            # test's qa-win workers died this way). So it runs on a daemon
            # thread of its own, given the same time as the join below.
            stopper = threading.Thread(target=self.observer.stop, daemon=True,
                                       name="watchdog-stop")
            stopper.start()
            stopper.join(timeout=STOP_TIMEOUT)
            if stopper.is_alive():
                self.logger.warning(f"Observer did not stop within {STOP_TIMEOUT:.0f} s "
                                    f"for: {self.path}; left to finish in the background")
                return
            self.observer.join(timeout=STOP_TIMEOUT)
            
            if self.observer.is_alive():
                self.logger.warning(f"Observer thread did not stop cleanly for: {self.path}")
            else:
                self.logger.debug(f"Successfully stopped monitoring for: {self.path}")
            
        except Exception as e:
            self.logger.error(f"Error stopping observer for {self.path}: {e}")
        
        finally:
            self.observer = None
            self._event_handler = None
            self.monitoring_mode = "disabled"
    
    def is_alive(self) -> bool:
        """Check if observer is running."""
        if self.observer is None:
            return False
        
        try:
            return self.observer.is_alive()
        except Exception as e:
            self.logger.error(f"Error checking observer status for {self.path}: {e}")
            return False
    
    def get_monitoring_mode(self) -> str:
        """
        Get current monitoring mode.
        
        Returns:
            "native" or "polling"
        """
        return self.monitoring_mode
