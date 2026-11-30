"""
FileMonitorManager - Central coordinator for filesystem monitoring.

This module manages filesystem monitoring for XeFM directories, coordinating
monitoring of both left and right pane directories, handling event coalescing,
and triggering file list reloads via a thread-safe queue mechanism.
"""

from pathlib import Path
from typing import Optional, Dict, Tuple
import queue
import threading
import time
from xefm.log_manager import getLogger
from xefm.file_monitor_observer import FileMonitorObserver, WATCHDOG_AVAILABLE


#: How often check_observer_health() really looks at the observers. The UI pump
#: calls it on every drain — many times a second while the user works — and a
#: dead observer is not something that becomes true between two keystrokes.
HEALTH_CHECK_INTERVAL_S = 5.0


class FileMonitorManager:
    """
    Manages filesystem monitoring for XeFM directories.
    
    Coordinates monitoring of both left and right pane directories,
    handles event coalescing, and triggers file list reloads via
    a thread-safe queue mechanism.
    """
    
    def __init__(self, config, file_manager):
        """
        Initialize the file monitor manager.
        
        Args:
            config: XeFM configuration object
            file_manager: FileManager instance (for accessing reload_queue)
        """
        # Initialize logger with name "FileMonitor" as per requirement 12.4
        self.logger = getLogger("FileMonitor")
        
        # Store configuration and file_manager reference
        self.config = config
        self.file_manager = file_manager
        
        # Store reference to file_manager.reload_queue for thread-safe communication
        # This queue is used to post reload requests from the monitor thread to the main UI thread
        self.reload_queue = file_manager.reload_queue
        
        # Initialize monitoring state dictionaries for left and right panes
        # Each pane has its own monitoring state to track independently.
        # 'failed_path' is the directory that used up every retry and the polling
        # fallback, not a verdict on the pane: a directory that vanished under
        # the watcher must not cost the pane its monitoring for the rest of the
        # session, so the pane resumes the moment it points anywhere else (#416).
        # 'attempt' is this pane's current claim on an observer. Every attempt
        # to start one — a re-point, a retry, the polling fallback — bumps it
        # and remembers the value; the start itself runs with no lock held
        # (#410), so by the time it returns another attempt may own the pane.
        # Only the attempt whose number still matches installs what it started;
        # the rest stop theirs, so a burst of navigation leaves exactly one
        # observer running.
        self.monitoring_state = {
            'left': {
                'path': None,
                'observer': None,
                'last_reload_time': 0.0,
                'pending_reload': False,
                'error_count': 0,
                'retry_count': 0,
                'last_successful_start': 0.0,
                'failed_path': None,
                'attempt': 0
            },
            'right': {
                'path': None,
                'observer': None,
                'last_reload_time': 0.0,
                'pending_reload': False,
                'error_count': 0,
                'retry_count': 0,
                'last_successful_start': 0.0,
                'failed_path': None,
                'attempt': 0
            }
        }
        
        # Set up event coalescing timer and rate limiting state
        # Coalescing timer is used to batch multiple rapid events into a single reload
        self.coalesce_timers: Dict[str, Optional[threading.Timer]] = {
            'left': None,
            'right': None
        }
        
        # Rate limiting state to prevent excessive reloads
        # Tracks reload times to enforce max_reloads_per_second limit
        self.reload_times: Dict[str, list] = {
            'left': [],
            'right': []
        }

        # Directories whose filesystem events are currently ignored, refcounted
        # by str(path). While one of XeFM's own file operations mutates a
        # directory, its watcher would otherwise drive re-lists at the rate
        # limit for the operation's whole duration — work the operation's
        # completion refresh makes redundant (issue #243). See suppress_path().
        self.suppressed_paths: Dict[str, int] = {}
        
        # Lock for thread-safe access to internal state
        self.state_lock = threading.Lock()

        # Starting a watcher is filesystem work, and watchdog does it on
        # whichever thread calls observer.start(): its BaseThread.start() runs
        # on_thread_start() in the *caller*, which stats the directory and, in
        # polling mode, scandirs all of it for the first snapshot. On a slow or
        # unreachable mount that is seconds — and it used to run on the UI
        # thread, on the frame that noticed the pane had moved, freezing the app
        # (#410). Navigation now only posts the pane's new directory here;
        # this worker does the starting and stopping. One thread, FIFO, so
        # navigating fast queues attempts instead of racing them.
        self._job_queue: queue.Queue = queue.Queue()
        self._worker: Optional[threading.Thread] = None
        self._worker_running = False
        # The directory each pane last *asked* for. It runs ahead of
        # state['path'] while jobs wait behind a slow start, so a queued
        # re-point the user has already navigated past is dropped unstarted
        # rather than watched for the moment until the next job undoes it.
        self._requested_paths: Dict[str, Optional[Path]] = {'left': None, 'right': None}
        # Outstanding jobs, so wait_for_idle() can wait for the worker to settle
        # instead of sleeping for a guessed interval.
        self._idle = threading.Condition()
        self._pending_jobs = 0
        
        # When check_observer_health() last really looked (see its docstring)
        self._last_health_check = 0.0
        
        # Read monitoring enabled flag from configuration (requirement 11.1)
        self.enabled = config.FILE_MONITORING_ENABLED
        
        # If the watchdog library is not installed, filesystem monitoring cannot
        # run at all (even polling mode is provided by watchdog). Disable monitoring
        # up front and emit a single clear message instead of letting every pane
        # cascade through retries and polling fallbacks that all fail the same way.
        if self.enabled and not WATCHDOG_AVAILABLE:
            self.logger.warning(
                "File monitoring disabled: the 'watchdog' library is not installed. "
                "Install it with 'pip install watchdog' to enable automatic file list reloading."
            )
            self.enabled = False
        
        # Log initialization with monitoring status (Requirement 12.1)
        if self.enabled:
            self.logger.debug("FileMonitorManager initialized - monitoring enabled")
        else:
            self.logger.debug("FileMonitorManager initialized - monitoring disabled by configuration")
    
    def start_monitoring(self, left_path: Path, right_path: Path) -> None:
        """
        Start monitoring both pane directories, on the calling thread.

        Not for the UI thread: the start blocks for as long as the directory
        takes to stat and snapshot, which is seconds on a slow mount (#410).
        Navigation uses update_monitored_directory(), which hands that to the
        monitor worker and returns.

        Args:
            left_path: Path object for left pane directory
            right_path: Path object for right pane directory
        """
        if not self.enabled:
            self.logger.debug("Monitoring is disabled by configuration")
            return
        
        # Log watched directories on start_monitoring (Requirement 12.1)
        self.logger.debug(f"Starting monitoring for directories - left: {left_path}, right: {right_path}")
        
        # Start monitoring for left pane
        self._start_pane_monitoring('left', left_path)
        
        # Start monitoring for right pane
        self._start_pane_monitoring('right', right_path)
    
    # --- monitor worker ------------------------------------------------------
    #
    # Everything that starts or stops an observer runs here rather than on the
    # UI thread (#410). A job is (kind, pane_name, path):
    #   "point"     the pane navigated; watch its new directory
    #   "retry"     a backoff attempt after a start that failed
    #   "fallback"  the last-resort polling attempt once the retries ran out

    def _post_job(self, kind: str, pane_name: str, path: Path) -> None:
        """Queue work for the monitor worker, starting the worker on first use."""
        with self._idle:
            self._pending_jobs += 1
            if not self._worker_running:
                self._worker_running = True
                self._worker = threading.Thread(target=self._run_jobs,
                                                name="xefm-monitor", daemon=True)
                self._worker.start()
        self._job_queue.put((kind, pane_name, path))

    def _run_jobs(self) -> None:
        """Drain the job queue until stop_monitoring() retires this worker."""
        while True:
            job = self._job_queue.get()
            if job is None:
                return
            kind, pane_name, path = job
            try:
                if kind == "point":
                    # Overtaken while it waited behind a slow start: the pane has
                    # asked for somewhere else since, and watching this directory
                    # now would only cost another start/stop pair.
                    with self.state_lock:
                        requested = self._requested_paths[pane_name]
                    if requested != path:
                        self.logger.debug(
                            f"Skipping re-point of {pane_name} pane to {path}: "
                            f"the pane has moved on to {requested}")
                        continue
                    self._start_pane_monitoring(pane_name, path)
                elif kind == "retry":
                    self._retry_pane_monitoring(pane_name, path)
                else:
                    self._attempt_polling_fallback(pane_name, path)
            except Exception as e:
                self.logger.error(
                    f"Error running {kind} job for {pane_name} pane at {path}: {e}")
            finally:
                with self._idle:
                    self._pending_jobs -= 1
                    self._idle.notify_all()

    def wait_for_idle(self, timeout: float = 5.0) -> bool:
        """Block until the monitor worker has run every job posted so far.

        Re-pointing a watcher is asynchronous (#410), so anything that needs the
        watcher actually in place before it looks — tests, mostly — has to wait
        for it. A retry still waiting out its backoff has not been posted yet and
        so does not count; wait out the backoff first, then call this to let the
        worker run it. Returns True if the worker settled within ``timeout``.
        """
        with self._idle:
            return self._idle.wait_for(lambda: self._pending_jobs == 0, timeout)

    def _start_and_adopt(self, pane_name: str, path: Path, attempt: int,
                         *, force_polling: bool) -> Tuple[str, Optional[FileMonitorObserver]]:
        """Start an observer for ``path`` with no lock held, then install it if
        this attempt still owns the pane.

        The start is the blocking part — a stat, and a full scandir in polling
        mode — so it may not run under state_lock either: the UI thread takes
        that lock on its own hot path (check_observer_health), and holding it
        across a slow start would freeze the app just as surely as doing the work
        there (#410). By the time the start returns the pane may have navigated
        on, or a retry may have overtaken this attempt; the observer is then
        stopped instead of installed, so no thread is left running for a
        directory nobody is looking at.

        Returns ("started" | "failed" | "unreadable" | "superseded",
        observer-or-None); "unreadable" is a failure no retry can fix (see
        FileMonitorObserver.unreadable).
        """
        def event_callback(event_type: str, filename: str):
            self._on_filesystem_event(self._holder(observer, pane_name),
                                      event_type, filename)

        polling_interval = self.config.FILE_MONITORING_FALLBACK_POLL_INTERVAL_S
        observer = FileMonitorObserver(path, event_callback, self.logger,
                                       force_polling=force_polling,
                                       polling_interval=polling_interval)
        started = observer.start()

        with self.state_lock:
            state = self.monitoring_state[pane_name]
            if state['attempt'] != attempt:
                self.logger.debug(
                    f"Discarding monitoring attempt for {pane_name} pane at {path}: superseded")
                if started:
                    self._stop_observer_async(observer)
                return ("superseded", None)
            if not started:
                return ("unreadable" if observer.unreadable is True else "failed", None)
            state['observer'] = observer
            state['error_count'] = 0
            state['retry_count'] = 0
            state['failed_path'] = None
            state['last_successful_start'] = time.time()
        return ("started", observer)

    def _holder(self, observer, pane_name: str) -> str:
        """The pane an event from ``observer`` is for. ``pane_name`` is the
        pane that started it; when that pane moves on while the other pane
        stays on the same directory, the other pane keeps the shared observer
        and its events are that pane's (#830). An observer neither pane holds
        (not installed yet, or on its way out) stays with ``pane_name``."""
        other_pane = 'right' if pane_name == 'left' else 'left'
        with self.state_lock:
            if (self.monitoring_state[pane_name]['observer'] is not observer
                    and self.monitoring_state[other_pane]['observer'] is observer):
                return other_pane
        return pane_name

    def _start_pane_monitoring(self, pane_name: str, path: Path) -> None:
        """
        Start monitoring for a specific pane.
        
        Includes retry logic with exponential backoff and automatic fallback to polling
        mode after repeated failures (requirement 9.2, 9.3).
        
        If both panes are monitoring the same directory, they will share the same observer
        to avoid FSEvents "already scheduled" errors.

        Runs on the monitor worker — or, for start_monitoring(), on whatever
        thread called it — but never on the UI thread. state_lock is taken only
        for the bookkeeping at either end and released around the start itself;
        see _start_and_adopt() for why (#410).

        Args:
            pane_name: "left" or "right"
            path: Directory path to monitor
        """
        with self.state_lock:
            state = self.monitoring_state[pane_name]
            other_pane = 'right' if pane_name == 'left' else 'left'
            other_state = self.monitoring_state[other_pane]
            
            # This directory exhausted its retries and its polling fallback.
            # While the pane stays on it there is nothing new to try; moving
            # anywhere else clears the verdict, which is what the directory-scoped
            # 'failed_path' buys over a per-pane flag (#416).
            if state['failed_path'] is not None:
                if state['failed_path'] == path:
                    self.logger.debug(f"Monitoring for {pane_name} pane already failed for {path}, not retrying")
                    return
                self.logger.debug(f"Leaving unwatchable directory, {pane_name} pane resumes monitoring: {path}")
                state['failed_path'] = None
                state['retry_count'] = 0
            
            # Check if the other pane is already monitoring this same directory
            # If so, share the observer instead of creating a new one
            if other_state['path'] == path and other_state['observer'] is not None:
                self.logger.debug(f"Both panes monitoring same directory: {path} - sharing observer")
                
                # Stop existing observer for this pane if any
                if state['observer'] is not None and state['observer'] != other_state['observer']:
                    self.logger.debug(f"Stopping separate observer for {pane_name} pane")
                    self._stop_observer_async(state['observer'])
                
                # Share the other pane's observer
                # Note: The observer's callback will trigger events for both panes
                # because _on_filesystem_event checks which panes are monitoring the path
                state['observer'] = other_state['observer']
                state['path'] = path
                state['error_count'] = 0
                state['retry_count'] = 0
                state['attempt'] += 1
                state['last_successful_start'] = time.time()
                self.logger.debug(f"Successfully started monitoring for {pane_name} pane: {path} (shared observer, mode: {state['observer'].get_monitoring_mode()})")
                return
            
            # Stop existing observer if any (and it's not shared with the other pane)
            if state['observer'] is not None:
                # Only stop if this observer is not shared with the other pane
                if state['observer'] != other_state['observer']:
                    self.logger.debug(f"Stopping existing observer for {pane_name} pane")
                    self._stop_observer_async(state['observer'])
                state['observer'] = None
            
            # Update path
            state['path'] = path
            attempt = state['attempt'] = state['attempt'] + 1

        # No lock held from here on: _detect_monitoring_mode() stats the path for
        # its network-mount heuristic and the start below stats or scandirs the
        # directory, and either is seconds on a slow mount (#410).

        # Check if this is an unsupported backend (S3, SSH/SFTP, network mounts)
        # Requirements 6.4, 6.5
        monitoring_mode = self._detect_monitoring_mode(path)

        # Remote/virtual backends (S3, SSH/SFTP, archives) cannot be watched
        # by watchdog at all — not even in polling mode, which still stats the
        # raw path and raises [Errno 2] on e.g. "s3://bucket/" (issue #181).
        # Skip monitoring cleanly instead of cascading through failing retries
        # and polling fallbacks that all log errors and end up disabled anyway.
        if monitoring_mode == "disabled":
            self.logger.debug(
                f"Filesystem monitoring not supported for {pane_name} pane backend: {path} "
                f"- skipping (watchdog only monitors local paths)"
            )
            with self.state_lock:
                if state['attempt'] == attempt:
                    state['observer'] = None
                    state['error_count'] = 0
                    state['retry_count'] = 0
            return

        force_polling = (monitoring_mode == "polling")

        if force_polling:
            self.logger.debug(f"Unsupported backend detected for {pane_name} pane: {path} - forcing polling mode")

        status, observer = self._start_and_adopt(pane_name, path, attempt,
                                                 force_polling=force_polling)
        if status == "superseded":
            return
        if status == "started":
            self.logger.debug(f"Successfully started monitoring for {pane_name} pane: {path} (mode: {observer.get_monitoring_mode()})")
            return
        if status == "unreadable":
            self._give_up_unreadable(pane_name, path, attempt)
            return

        with self.state_lock:
            # Each rung of the ladder is debug; only its verdict is worth a
            # line in the log pane (see _attempt_polling_fallback).
            self.logger.debug(f"Failed to start monitoring for {pane_name} pane: {path} (error_count: {state['error_count'] + 1})")
            state['error_count'] += 1

            # Attempt reinitialization with retry logic (requirement 9.2)
            self.logger.debug(f"Scheduling retry for {pane_name} pane (attempt will be {state['retry_count'] + 1}/3)")
            self._schedule_retry(pane_name, path)
    
    def _give_up_unreadable(self, pane_name: str, path: Path, attempt: int) -> None:
        """Stop trying to watch a directory that cannot be read (#909).

        Retries and the polling fallback would each fail the same way, and
        logged a dozen errors doing it, for a fact the listing has already
        reported once ("Permission denied"). The directory is recorded as
        unwatchable, exactly as an exhausted ladder records it, so the pane
        resumes watching as soon as it moves elsewhere."""
        self.logger.debug(f"Not monitoring {pane_name} pane at {path}: the directory cannot be read")
        with self.state_lock:
            state = self.monitoring_state[pane_name]
            if state['attempt'] == attempt:
                state['observer'] = None
                state['failed_path'] = path

    def _schedule_retry(self, pane_name: str, path: Path) -> None:
        """
        Schedule a retry attempt to reinitialize monitoring.
        
        Implements exponential backoff: 1s, 2s, 4s for up to 3 attempts.
        After 3 failures, falls back to polling mode permanently (requirement 9.3).
        
        Args:
            pane_name: "left" or "right"
            path: Directory path to monitor
        """
        state = self.monitoring_state[pane_name]
        
        # Check if we've exceeded retry limit
        if state['retry_count'] >= 3:
            self.logger.debug(f"Monitoring initialization failed 3 times for {pane_name} pane at {path}")
            self.logger.debug(f"Mode transition: native -> polling (reason: 3 consecutive initialization failures)")
            self.logger.debug(f"Attempting final polling fallback for {pane_name} pane")
            
            # Try one last time with polling mode explicitly. That attempt owns
            # the verdict: only if polling fails too is the directory recorded
            # as unwatchable. On the worker, like every other start (#410) —
            # this runs under state_lock from _start_pane_monitoring's failure
            # branch, and a polling start snapshots the whole directory.
            self._post_job("fallback", pane_name, path)
            return
        
        # Calculate backoff delay: 1s, 2s, 4s
        backoff_delay = 2 ** state['retry_count']
        state['retry_count'] += 1
        
        self.logger.debug(f"Retry attempt {state['retry_count']}/3 scheduled for {pane_name} pane in {backoff_delay}s (exponential backoff)")
        
        # Schedule retry with exponential backoff. The timer thread only posts
        # the job; the attempt itself runs on the monitor worker, where a start
        # that blocks on a slow mount blocks nothing else (#410).
        timer = threading.Timer(
            backoff_delay, lambda: self._post_job("retry", pane_name, path))
        timer.daemon = True
        timer.start()

    def _retry_pane_monitoring(self, pane_name: str, path: Path) -> None:
        """One backoff attempt at restarting a pane's observer, on the worker.

        Args:
            pane_name: "left" or "right"
            path: Directory path to monitor
        """
        state = self.monitoring_state[pane_name]
        self.logger.debug(f"Executing retry attempt {state['retry_count']}/3 for {pane_name} pane at {path}")
        with self.state_lock:
            # The pane navigated away while this retry waited out its
            # backoff. Whatever it watches now was started for the directory
            # it actually shows; installing an observer for the old one here
            # would swap that out without stopping it — a leaked observer
            # thread - and feed the pane a stale directory's events (#416).
            if state['path'] != path:
                self.logger.debug(f"Abandoning retry for {pane_name} pane: {path} is no longer its directory")
                return
            attempt = state['attempt'] = state['attempt'] + 1
            retry_count = state['retry_count']

        status, observer = self._start_and_adopt(pane_name, path, attempt,
                                                 force_polling=False)
        if status == "superseded":
            return
        if status == "started":
            self.logger.debug(f"Retry {retry_count}/3 successful for {pane_name} pane: {path} (mode: {observer.get_monitoring_mode()})")
            return
        if status == "unreadable":
            self._give_up_unreadable(pane_name, path, attempt)
            return

        self.logger.debug(f"Retry {retry_count}/3 failed for {pane_name} pane at {path}")
        with self.state_lock:
            state['error_count'] += 1

            # Schedule next retry if we haven't exceeded the limit
            if state['retry_count'] < 3:
                self._schedule_retry(pane_name, path)
            else:
                # Final failure - fall back to polling
                self.logger.debug(f"All retry attempts exhausted for {pane_name} pane")
                self._schedule_retry(pane_name, path)  # Falls through to the polling fallback
    
    def _attempt_polling_fallback(self, pane_name: str, path: Path) -> None:
        """
        Attempt to start monitoring in polling mode as a last resort.
        
        This is called after all retry attempts have failed, on the monitor
        worker (a polling start snapshots the whole directory; see #410).

        Args:
            pane_name: "left" or "right"
            path: Directory path to monitor
        """
        state = self.monitoring_state[pane_name]

        self.logger.debug(f"Attempting polling mode fallback for {pane_name} pane at {path}")

        with self.state_lock:
            attempt = state['attempt'] = state['attempt'] + 1

        status, _observer = self._start_and_adopt(pane_name, path, attempt,
                                                  force_polling=True)
        if status == "superseded":
            return
        if status == "unreadable":
            self._give_up_unreadable(pane_name, path, attempt)
            return
        if status == "started":
            self.logger.debug(f"Polling mode fallback successful for {pane_name} pane: {path}")
            self.logger.debug(f"Fallback mode activated: using polling observer after repeated native monitoring failures")
            return

        self.logger.debug(f"Polling mode fallback failed for {pane_name} pane at {path}")
        # The one line the ladder is allowed. Warning, not error: the pane still
        # lists, it just will not notice changes by itself until it moves — which
        # is degraded behaviour worth knowing about, not a failure.
        self.logger.warning(f"Monitoring disabled for {pane_name} pane while it stays at {path} - all monitoring methods exhausted")
        with self.state_lock:
            if state['attempt'] == attempt:
                state['observer'] = None
                state['failed_path'] = path
    
    def _detect_monitoring_mode(self, path: Path) -> str:
        """
        Detect the appropriate monitoring mode for a path.

        watchdog (both its native and PollingObserver backends) can only watch
        paths that live in the local filesystem — it ultimately calls
        os.scandir()/os.stat() on the raw path string. Remote and virtual
        backends (S3, SSH/SFTP, archives) are not mounted locally, so even
        polling mode fails: scheduling a watch on "s3://bucket/" raises
        [Errno 2] No such file or directory (issue #181). For those backends
        monitoring must be disabled entirely rather than attempted.

        Args:
            path: Path to check

        Returns:
            "native", "polling", or "disabled"
        """
        # Preferred check: the XeFM Path abstraction knows its own storage
        # scheme. watchdog only understands local ('file') paths, so disable
        # monitoring for every other backend (s3, ssh, scp, ftp, archive, …).
        try:
            scheme = getattr(path, "scheme", None)
        except Exception as e:
            self.logger.debug(f"Could not determine scheme for {path}: {e}")
            scheme = None
        if isinstance(scheme, str) and scheme != "file":
            self.logger.debug(f"Remote/virtual backend detected ({scheme}): {path} - monitoring disabled")
            return "disabled"

        path_str = str(path)

        # Fallback heuristics for plain str/pathlib paths, which have no
        # scheme. These remote/virtual URIs cannot be watched by watchdog
        # either. Note: pathlib normalizes "s3://" to "s3:", so match the bare
        # scheme prefix as well as the collapsed "/s3/" form.
        if path_str.startswith(('s3:', '/s3/', 'ssh:', 'sftp:', 'scp:', 'ftp:', 'archive:')):
            self.logger.debug(f"Remote/virtual path detected: {path} - monitoring disabled")
            return "disabled"

        # Check for network mounts (common patterns). Unlike the backends above,
        # network mounts present as real local filesystem paths, so watchdog's
        # polling observer can watch them. This is a heuristic - network mounts
        # can be mounted anywhere but commonly appear in /mnt, /net, or use
        # UNC-style paths.
        if any(pattern in path_str for pattern in ['/mnt/', '/net/', '//']) and not path.exists():
            self.logger.debug(f"Detected potential network mount: {path} - will use polling mode")
            return "polling"

        # For local filesystem, let FileMonitorObserver try native first
        # It will automatically fall back to polling if native fails
        return "native"
    
    def _on_filesystem_event(self, pane_name: str, event_type: str, filename: str) -> None:
        """
        Handle a filesystem event from an observer.
        
        This method is called from the observer thread, so it must be thread-safe.
        It implements event coalescing and rate limiting before posting reload requests.
        Includes error handling to ensure monitoring continues even if event processing fails.
        
        When both panes are monitoring the same directory, this method will be called
        with the pane_name of whichever pane created the observer first. We need to
        check if both panes are monitoring the same path and post reload requests for both.
        If that pane has since moved on, it is called with the pane that kept the
        observer (see _holder).
        
        Args:
            pane_name: "left" or "right" (a pane that holds the observer)
            event_type: Type of event ("created", "deleted", "modified")
            filename: Name of the affected file
        """
        try:
            with self.state_lock:
                state = self.monitoring_state[pane_name]

                # Monitoring stopped: an observer winding down can still deliver
                # an event, which must not arm a timer that outlives the stop.
                if state['path'] is None:
                    return

                # One of our own file operations is mutating this directory:
                # drop the event before it costs anything (no coalesce timer —
                # a thread per event — and no re-list). The operation's
                # completion refresh reconciles the pane; see suppress_path().
                if self.suppressed_paths and str(state['path']) in self.suppressed_paths:
                    return

                other_pane = 'right' if pane_name == 'left' else 'left'
                other_state = self.monitoring_state[other_pane]
                
                # Check if both panes are monitoring the same directory
                # If so, we need to post reload requests for both panes
                panes_to_reload = [pane_name]
                if other_state['path'] == state['path'] and other_state['observer'] == state['observer']:
                    panes_to_reload.append(other_pane)
                    self.logger.debug(f"Event detected in shared directory, will reload both panes (event: {event_type}, file: {filename})")
                
                # Process reload for each pane that's monitoring this directory
                for pane in panes_to_reload:
                    pane_state = self.monitoring_state[pane]

                    # Check rate limiting for this pane
                    if not self._check_rate_limit(pane):
                        self.logger.warning(f"Rate limit exceeded for {pane} pane, skipping reload (event: {event_type}, file: {filename})")
                        continue
                    
                    # Cancel existing coalesce timer if any
                    if self.coalesce_timers[pane] is not None:
                        self.coalesce_timers[pane].cancel()
                    
                    # Mark that a reload is pending
                    pane_state['pending_reload'] = True
                    
                    # Set up coalescing timer
                    coalesce_delay_s = self.config.FILE_MONITORING_COALESCE_DELAY_MS / 1000.0
                    
                    timer_box = []  # this timer, for the closure to know itself

                    def coalesced_reload(pane_to_reload=pane, box=timer_box):
                        try:
                            self._post_reload_request(pane_to_reload, timer=box[0])
                        except Exception as e:
                            self.logger.error(f"Error posting reload request for {pane_to_reload} pane: {e}")
                    
                    timer = threading.Timer(coalesce_delay_s, coalesced_reload)
                    timer_box.append(timer)
                    self.coalesce_timers[pane] = timer
                    timer.start()
        
        except Exception as e:
            # Log error but continue monitoring (requirement 9.1)
            self.logger.error(f"Error processing filesystem event for {pane_name} pane (event: {event_type}, file: {filename}, path: {self.monitoring_state[pane_name].get('path', 'unknown')}): {e}")
            # Don't re-raise - we want monitoring to continue
    
    def _check_rate_limit(self, pane_name: str) -> bool:
        """
        Check if a reload is allowed under the rate limit.
        
        Args:
            pane_name: "left" or "right"
            
        Returns:
            True if reload is allowed, False if rate limit exceeded
        """
        current_time = time.time()
        max_reloads = self.config.FILE_MONITORING_MAX_RELOADS_PER_SECOND
        
        # Clean up old reload times (older than 1 second)
        self.reload_times[pane_name] = [
            t for t in self.reload_times[pane_name]
            if current_time - t < 1.0
        ]
        
        # Check if we've exceeded the rate limit
        if len(self.reload_times[pane_name]) >= max_reloads:
            return False
        
        return True
    
    def _post_reload_request(self, pane_name: str, timer=None) -> None:
        """
        Post a reload request to the file manager's reload queue.
        
        This method is called from the coalescing timer thread, so it must be thread-safe.
        
        Args:
            pane_name: "left" or "right"
            timer: the coalesce timer posting it, if any; it posts only while
                it is still the pane's timer
        """
        with self.state_lock:
            state = self.monitoring_state[pane_name]

            # Stopped or overtaken while the timer waited for state_lock:
            # cancel() cannot recall a timer that has already fired (#1020).
            if timer is not None:
                if self.coalesce_timers[pane_name] is not timer:
                    return
                self.coalesce_timers[pane_name] = None

            # A coalesce timer armed just before suppress_path() was called can
            # still fire mid-operation; drop it here too rather than re-list a
            # directory we are mutating ourselves.
            if self.suppressed_paths and str(state['path']) in self.suppressed_paths:
                state['pending_reload'] = False
                return

            # Clear pending reload flag
            state['pending_reload'] = False
            
            # Record reload time for rate limiting
            current_time = time.time()
            self.reload_times[pane_name].append(current_time)
            state['last_reload_time'] = current_time
            
            # Post to reload queue (thread-safe)
            self.reload_queue.put(pane_name)
            self.logger.debug(f"Posted reload request for {pane_name} pane")

        # Wake the UI thread to drain the queue (event-driven backends have no
        # idle polling timer). Outside the state lock; a no-op where unsupported.
        wake = getattr(self.file_manager, "_wake_pump", None)
        if wake is not None:
            wake()
    
    def suppress_path(self, path: Path) -> None:
        """Ignore filesystem events for ``path`` until :meth:`release_path`.

        Bracketed (from any thread) around a file operation that mutates
        ``path``: the operation's own writes would otherwise re-list the
        watching pane(s) at the configured rate limit for its whole duration,
        competing with the operation for disk I/O — and the operation already
        refreshes the affected panes on completion (issue #243). Events are
        dropped, not deferred; that completion refresh is the reconciliation
        (it also picks up any external change made during the operation).

        Refcounted per directory, so overlapping operations on the same
        directory stay suppressed until the last one releases it.
        """
        key = str(path)
        with self.state_lock:
            self.suppressed_paths[key] = self.suppressed_paths.get(key, 0) + 1
        self.logger.debug(f"Suppressing filesystem events for {key}")

    def release_path(self, path: Path) -> None:
        """Undo one :meth:`suppress_path`. Events resume once every suppression
        of the path is released; releasing an unsuppressed path is a no-op."""
        key = str(path)
        with self.state_lock:
            count = self.suppressed_paths.get(key, 0) - 1
            if count > 0:
                self.suppressed_paths[key] = count
            else:
                self.suppressed_paths.pop(key, None)
        self.logger.debug(f"Resumed filesystem events for {key}")

    def update_monitored_directory(self, pane_name: str, new_path: Path) -> None:
        """
        Update the monitored directory for a specific pane.

        Returns immediately. The UI thread calls this on the frame that notices
        a pane has moved, and pointing a watcher at a directory is filesystem
        work — seconds on a slow or unreachable mount, which froze the whole app
        (#410). The monitor worker does the stopping and starting; wait_for_idle()
        waits for it to land.

        Args:
            pane_name: "left" or "right"
            new_path: New directory path to monitor
        """
        if not self.enabled:
            return
        
        self.logger.debug(f"Updating monitored directory: pane={pane_name}, path={new_path}")
        
        # Stop monitoring the old directory and start monitoring the new one
        with self.state_lock:
            self._requested_paths[pane_name] = new_path
            state = self.monitoring_state[pane_name]
            # Leaving a directory that gave up clears its verdict here rather
            # than in _start_pane_monitoring, because the visit that does the
            # leaving may never be started: navigate away and straight back and
            # the intermediate job is skipped as superseded, yet the pane did
            # leave, and the directory deserves the fresh attempt it would get
            # from a slower user (#416).
            if state['failed_path'] is not None and state['failed_path'] != new_path:
                state['failed_path'] = None
                state['retry_count'] = 0
        self._post_job("point", pane_name, new_path)

    def _stop_observer_async(self, observer) -> None:
        """Stop a detached observer on a background thread.

        Never stop an observer while holding state_lock: watchdog's
        BaseObserver.stop() acquires the observer's internal lock, and the
        observer's dispatch thread holds that same lock while delivering events
        into _on_filesystem_event — which acquires state_lock. Stopping in-line
        under state_lock is a lock-order inversion that deadlocks the UI thread
        (observed as a whole-app freeze on navigation). Callers detach the
        observer from monitoring_state first, so nothing else references it
        while it winds down.
        """
        threading.Thread(target=observer.stop, name="xefm-monitor-stop",
                         daemon=True).start()

    def stop_monitoring(self) -> None:
        """Stop all monitoring and cleanup resources."""
        self.logger.debug("Stopping all monitoring")

        # Detach everything under the lock, but stop the observers outside it:
        # stopping joins watchdog threads that may be blocked acquiring
        # state_lock in _on_filesystem_event (see _stop_observer_async).
        observers_to_stop = []
        with self.state_lock:
            for pane_name in ['left', 'right']:
                state = self.monitoring_state[pane_name]

                # Cancel coalesce timer if any
                if self.coalesce_timers[pane_name] is not None:
                    self.coalesce_timers[pane_name].cancel()
                    self.coalesce_timers[pane_name] = None

                # Detach observer if any (may be shared between panes)
                if state['observer'] is not None:
                    self.logger.debug(f"Stopping observer for {pane_name} pane")
                    if state['observer'] not in observers_to_stop:
                        observers_to_stop.append(state['observer'])
                    state['observer'] = None

                # Clear state
                state['path'] = None
                state['pending_reload'] = False
                self._requested_paths[pane_name] = None
                # Anything the worker is in the middle of starting stops itself
                # instead of installing, rather than leaving a watcher thread
                # running for a pane that is going away.
                state['attempt'] += 1

        # Retire the worker (a queued job still runs, finds its attempt stale
        # and drops out). A later post starts a fresh one.
        with self._idle:
            self._worker_running = False
        self._job_queue.put(None)

        # Side by side: each stop is bounded (STOP_TIMEOUT, file_monitor_observer)
        # but a stuck one takes all of it (#1056), and in turn the two panes'
        # watchers made quitting wait twice as long, on the UI thread.
        if len(observers_to_stop) == 1:
            observers_to_stop[0].stop()
        elif observers_to_stop:
            stoppers = [threading.Thread(target=observer.stop, name="xefm-monitor-stop",
                                         daemon=True) for observer in observers_to_stop]
            for stopper in stoppers:
                stopper.start()
            for stopper in stoppers:
                stopper.join()

        self.logger.debug("All monitoring stopped")
    
    def is_monitoring_enabled(self) -> bool:
        """Check if monitoring is currently enabled."""
        return self.enabled
    
    def is_watchdog_available(self) -> bool:
        """
        Check whether the watchdog library is installed.
        
        Filesystem monitoring (including polling fallback) requires the watchdog
        library. When it is not installed, monitoring cannot be enabled.
        
        Returns:
            True if watchdog is available, False otherwise
        """
        return WATCHDOG_AVAILABLE
    
    def get_monitoring_mode(self, path: Path) -> str:
        """
        Get the monitoring mode for a path.
        
        Returns:
            "native", "polling", or "disabled"
        """
        if not self.enabled:
            return "disabled"
        
        # Check if this path is currently being monitored
        with self.state_lock:
            for pane_name in ['left', 'right']:
                state = self.monitoring_state[pane_name]
                if state['path'] == path and state['observer'] is not None:
                    return state['observer'].get_monitoring_mode()
        
        # If not currently monitored, detect what mode would be used
        return self._detect_monitoring_mode(path)
    
    def check_observer_health(self) -> None:
        """
        Check if observers are still alive and attempt recovery if needed.
        
        Called from the UI pump on every drain (issue #416): a watcher that dies
        takes the pane's freshness with it and announces nothing — silence is
        exactly what a dead watcher looks like - so nothing else would ever
        notice. Rate-limited to HEALTH_CHECK_INTERVAL_S so that a caller on the
        UI thread's hot path costs nothing.
        """
        if not self.enabled:
            return
        
        now = time.time()
        with self.state_lock:
            if now - self._last_health_check < HEALTH_CHECK_INTERVAL_S:
                return
            self._last_health_check = now
            
            # Both panes reach a shared observer; stop it once (see stop_monitoring)
            stopped = []
            
            for pane_name in ['left', 'right']:
                state = self.monitoring_state[pane_name]
                
                # No observer means monitoring is deliberately off for this pane
                # — an unwatchable backend, or a directory that used up its
                # retries — and starting one is navigation's job, not ours.
                if state['observer'] is None:
                    continue
                
                # Check if observer is still alive
                if not state['observer'].is_alive():
                    path = state['path']
                    self.logger.error(f"Observer for {pane_name} pane has died unexpectedly (path: {path})")
                    self.logger.debug(f"Connection loss detected for {pane_name} pane, attempting recovery")
                    
                    # Stop the dead observer (off-thread; see _stop_observer_async)
                    if state['observer'] not in stopped:
                        stopped.append(state['observer'])
                        self._stop_observer_async(state['observer'])
                    state['observer'] = None
                    state['error_count'] += 1
                    
                    # Attempt reinitialization
                    self.logger.debug(f"Initiating reinitialization for {pane_name} pane after connection loss")
                    self._schedule_retry(pane_name, path)
    
    def is_in_fallback_mode(self) -> bool:
        """
        Check if any pane is operating in fallback (polling) mode.
        
        Returns:
            True if any pane is in polling mode, False otherwise
        """
        if not self.enabled:
            return False
        
        with self.state_lock:
            for pane_name in ['left', 'right']:
                state = self.monitoring_state[pane_name]
                if state['observer'] is not None:
                    if state['observer'].get_monitoring_mode() == "polling":
                        return True
        
        return False
