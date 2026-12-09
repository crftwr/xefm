"""
External programs launched from the picker (``_run_program``) must set the
XEFM_* environment variables and stream the child's stdout/stderr into the
log-pane queue instead of letting it write to the terminal — a direct write
corrupts the curses screen in TUI mode and is lost in desktop mode.

Run with: python -m pytest test/test_run_program_output.py -v
"""

import contextlib
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, ".."))

from xefm import app as xefm_app  # noqa: E402
from xefm.external_programs import (build_xefm_env, get_focused_file,  # noqa: E402
                                    get_selected_or_cursor_files, shell_family)
from xefm.path import Path  # noqa: E402
from xefm.state_manager import XeFMStateManager  # noqa: E402
from puikit.backends import create_backend  # noqa: E402


class TestBuildXefmEnv(unittest.TestCase):
    """Unit tests for the shared XEFM_* environment builder"""

    def test_build_xefm_env(self):
        left = {'path': Path('/L'), 'selected_files': ['/L/a.txt', '/L/b c.txt'],
                'files': [], 'focused_index': 0}
        right = {'path': Path('/R'), 'selected_files': [],
                 'files': [Path('/R/x.txt')], 'focused_index': 0}

        env = build_xefm_env(left, right, left, right)

        # The directories are local paths, so native: \L on Windows.
        self.assertEqual(env['XEFM_LEFT_DIR'], str(Path('/L')))
        self.assertEqual(env['XEFM_RIGHT_DIR'], str(Path('/R')))
        self.assertEqual(env['XEFM_THIS_DIR'], str(Path('/L')))
        self.assertEqual(env['XEFM_OTHER_DIR'], str(Path('/R')))
        self.assertEqual(env['XEFM_LEFT_SELECTED'], '"a.txt" "b c.txt"')
        self.assertEqual(env['XEFM_THIS_SELECTED'], '"a.txt" "b c.txt"')
        # No selection on the right: *_SELECTED is empty, and the focused file
        # is reported by *_FOCUSED alone (#348).
        self.assertEqual(env['XEFM_RIGHT_SELECTED'], '')
        self.assertEqual(env['XEFM_RIGHT_FOCUSED'], '"x.txt"')
        self.assertEqual(env['XEFM_ACTIVE'], '1')

    def test_focused_is_independent_of_the_selection(self):
        """*_FOCUSED names the item under the cursor whether or not anything is
        selected, which is what lets a program tell the two apart (#348)."""
        left = {'path': Path('/L'), 'selected_files': ['/L/a.txt', '/L/b c.txt'],
                'files': [Path('/L/a.txt'), Path('/L/b c.txt'), Path('/L/c.txt')],
                'focused_index': 2}
        right = {'path': Path('/R'), 'selected_files': [],
                 'files': [Path('/R/x.txt')], 'focused_index': 0}

        env = build_xefm_env(left, right, left, right)

        # A selection is live on the left, and the cursor sits off it.
        self.assertEqual(env['XEFM_LEFT_SELECTED'], '"a.txt" "b c.txt"')
        self.assertEqual(env['XEFM_LEFT_FOCUSED'], '"c.txt"')
        self.assertEqual(env['XEFM_THIS_FOCUSED'], '"c.txt"')
        # Nothing selected on the right: the cursor is *not* promoted into
        # *_SELECTED, which is the whole point of the pair.
        self.assertEqual(env['XEFM_RIGHT_SELECTED'], '')
        self.assertEqual(env['XEFM_RIGHT_FOCUSED'], '"x.txt"')
        self.assertEqual(env['XEFM_OTHER_FOCUSED'], '"x.txt"')

    def test_focused_is_empty_for_an_empty_pane(self):
        empty = {'path': Path('/E'), 'selected_files': [], 'files': [],
                 'focused_index': 0}

        env = build_xefm_env(empty, empty, empty, empty)

        self.assertEqual(env['XEFM_THIS_FOCUSED'], '')
        self.assertEqual(env['XEFM_THIS_SELECTED'], '')

    def test_get_focused_file_tolerates_an_out_of_range_cursor(self):
        pane = {'path': Path('/L'), 'selected_files': [],
                'files': [Path('/L/a.txt')], 'focused_index': 7}
        self.assertEqual(get_focused_file(pane), [])

    def test_argv_still_falls_back_to_the_cursor(self):
        """The command line keeps the single-answer rule: one argument list
        cannot express both, so it stays 'selection, else cursor'."""
        pane = {'path': Path('/L'), 'selected_files': [],
                'files': [Path('/L/a.txt'), Path('/L/b.txt')], 'focused_index': 1}
        self.assertEqual(get_selected_or_cursor_files(pane), ['b.txt'])
        pane['selected_files'] = ['/L/a.txt']
        self.assertEqual(get_selected_or_cursor_files(pane), ['a.txt'])


class RunProgramBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cfgdir = tempfile.mkdtemp()
        self.sm = XeFMStateManager(db_path=os.path.join(self.cfgdir, "state.db"))
        self.backend = create_backend("memory")
        self.backend.open()
        self.app = xefm_app.XeFMApp(self.backend, self.tmp, self.tmp,
                                    left_provided=True, right_provided=True,
                                    state_manager=self.sm)
        # A background program is a job (#1155): its exit is reported when
        # the job ends, on a tick - and a tick drains the log queue into the
        # log pane, so the lines are recorded as they are put.
        self.put_lines = []
        put = self.app._log_queue.put

        def record(item, *args, **kwargs):
            self.put_lines.append(item)
            put(item, *args, **kwargs)

        self.app._log_queue.put = record

    def tearDown(self):
        try:
            self.app.file_monitor.stop_monitoring()
            self.backend.close()
            if hasattr(self.sm, "close"):
                self.sm.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)
        shutil.rmtree(self.cfgdir, ignore_errors=True)

    def collect_log_lines(self, until, timeout=8.0):
        """The lines put on the app's log queue, once ``until(lines)`` holds."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.backend.run_animation_ticks()
            lines = list(self.put_lines)
            if until(lines):
                return lines
            time.sleep(0.05)
        lines = list(self.put_lines)
        self.fail(f"Timed out waiting for program output; got: {lines}")


class TestRunProgramOutput(RunProgramBase):
    def test_env_vars_and_stdout_reach_log_queue(self):
        """The child sees XEFM_* variables; its stdout lands in the log queue"""
        program = {
            'name': 'Env Echo',
            'command': [sys.executable, '-c',
                        "import os\n"
                        "print('THIS=' + os.environ.get('XEFM_THIS_DIR', ''))\n"
                        "print('ACTIVE=' + os.environ.get('XEFM_ACTIVE', ''))"],
        }
        self.app._run_program(program)

        lines = self.collect_log_lines(
            lambda ls: any(l[1].startswith('ACTIVE=') for l in ls))
        stdout_lines = [l[1] for l in lines if l[0] == 'STDOUT']
        # realpath both sides: on macOS the pane resolves /var → /private/var.
        this_dirs = [os.path.realpath(l[len('THIS='):]) for l in stdout_lines
                     if l.startswith('THIS=')]
        self.assertIn(os.path.realpath(self.tmp), this_dirs)
        self.assertIn('ACTIVE=1', stdout_lines)

    def test_stderr_and_exit_code_reach_log_queue(self):
        """stderr is routed with its own tag; a nonzero exit is reported"""
        program = {
            'name': 'Failing Tool',
            'command': [sys.executable, '-c',
                        "import sys\n"
                        "print('boom', file=sys.stderr)\n"
                        "sys.exit(3)"],
        }
        self.app._run_program(program)

        lines = self.collect_log_lines(
            lambda ls: any('exited with code 3' in l[1] for l in ls))
        stderr_lines = [l[1] for l in lines if l[0] == 'STDERR']
        self.assertIn('boom', stderr_lines)
        self.assertIn("'Failing Tool' exited with code 3", stderr_lines)


class TestTerminalOption(RunProgramBase):
    def test_terminal_option_hands_off_in_terminal_mode(self):
        """options {'terminal': True} diverts to _run_in_terminal with the env"""
        program = {'name': 'Less', 'command': ['less'],
                   'options': {'terminal': True}}
        with patch.object(self.app, '_run_in_terminal') as handoff, \
                patch('xefm.app.in_terminal', return_value=True):
            self.app._run_program(program)

        handoff.assert_called_once()
        _, kwargs = handoff.call_args
        argv = handoff.call_args[0][0]
        self.assertEqual(argv[0], 'less')
        self.assertEqual(os.path.realpath(kwargs['cwd']),
                         os.path.realpath(self.tmp))
        self.assertEqual(kwargs['env']['XEFM_ACTIVE'], '1')
        self.assertIn('XEFM_THIS_DIR', kwargs['env'])
        self.assertTrue(kwargs['pause_on_error'])

    def test_terminal_option_opens_a_terminal_session_in_desktop_mode(self):
        """Desktop mode has no tty to hand over: the program gets a terminal
        session of its own (#900), with the same env and cwd"""
        program = {'name': 'Echoer',
                   'command': [sys.executable, '-c', "print('piped output')"],
                   'terminal': True}
        with patch.object(self.app, '_run_in_terminal') as handoff, \
                patch('xefm.app.subprocess.Popen') as popen, \
                patch.object(self.app, '_terminal_unavailable', return_value=None), \
                patch.object(self.app, '_start_session') as start, \
                patch('xefm.app.in_terminal', return_value=False):
            self.app._run_program(program)

        handoff.assert_not_called()
        popen.assert_not_called()
        start.assert_called_once()
        argv, kwargs = start.call_args[0][0], start.call_args[1]
        self.assertEqual(argv[:3], program['command'])
        self.assertEqual(os.path.realpath(kwargs['cwd']),
                         os.path.realpath(self.tmp))
        self.assertEqual(kwargs['env']['XEFM_ACTIVE'], '1')
        self.assertEqual(kwargs['name'], 'Echoer')
        self.assertFalse(kwargs['shell'])

    def test_desktop_without_a_terminal_says_why(self):
        """No libghostty: nothing opens, and the log says so"""
        program = {'name': 'Less', 'command': ['less'],
                   'options': {'terminal': True}}
        with patch.object(self.app, 'log_warning') as log, \
                patch.object(self.app, '_terminal_unavailable',
                             return_value='libghostty-vt is missing'), \
                patch('xefm.app.subprocess.Popen') as popen, \
                patch('xefm.app.in_terminal', return_value=False):
            self.app._run_program(program)
        popen.assert_not_called()
        self.assertIn('libghostty-vt is missing', log.call_args[0][0])

    def test_terminal_nonzero_exit_waits_for_enter(self):
        """pause_on_error holds the terminal until Enter on a nonzero exit"""
        with patch('builtins.input', return_value='') as enter:
            self.app._run_in_terminal(
                [sys.executable, '-c', 'import sys; sys.exit(2)'],
                pause_on_error=True)
        enter.assert_called_once()

    def test_terminal_zero_exit_returns_immediately(self):
        """A clean exit returns to XeFM without prompting"""
        with patch('builtins.input', return_value='') as enter:
            self.app._run_in_terminal(
                [sys.executable, '-c', 'pass'], pause_on_error=True)
        enter.assert_not_called()



class TestActionContextRunProgram(RunProgramBase):
    """``ctx.run_program()`` — the picker's launcher, reachable from an action
    so a program can have a key of its own (#454)."""

    def ctx(self):
        from xefm.user_api import ActionContext
        return ActionContext(self.app)

    def test_background_launch_gets_env_and_streams_output(self):
        """No file names appended; XEFM_* and the caller's env reach the child"""
        self.ctx().run_program(
            [sys.executable, '-c',
             "import os, sys\n"
             "print('ARGS=%d' % (len(sys.argv) - 1))\n"
             "print('EXTRA=' + os.environ.get('MY_VAR', ''))\n"
             "print('ACTIVE=' + os.environ.get('XEFM_ACTIVE', ''))"],
            env={'MY_VAR': 'hello'})

        lines = self.collect_log_lines(
            lambda ls: any(l[1].startswith('ACTIVE=') for l in ls))
        stdout_lines = [l[1] for l in lines if l[0] == 'STDOUT']
        self.assertIn('ARGS=0', stdout_lines)
        self.assertIn('EXTRA=hello', stdout_lines)
        self.assertIn('ACTIVE=1', stdout_lines)

    def test_terminal_hands_off_and_returns_the_exit_code(self):
        """terminal=True suspends via _run_in_terminal, in the pane's dir"""
        with patch.object(self.app, '_run_in_terminal',
                          return_value=7) as handoff, \
                patch('xefm.app.in_terminal', return_value=True):
            code = self.ctx().run_program('massren --flag', terminal=True)

        self.assertEqual(code, 7)
        handoff.assert_called_once()
        argv = handoff.call_args[0][0]
        kwargs = handoff.call_args[1]
        self.assertEqual(argv, ['massren', '--flag'])
        self.assertEqual(os.path.realpath(kwargs['cwd']),
                         os.path.realpath(self.tmp))
        self.assertEqual(kwargs['env']['XEFM_ACTIVE'], '1')
        self.assertTrue(kwargs['pause_on_error'])

    def test_terminal_run_really_waits_for_the_child(self):
        """End to end through the memory backend's suspend: the code comes back"""
        with patch('xefm.app.in_terminal', return_value=True), \
                patch('builtins.input', return_value=''):
            code = self.ctx().run_program(
                [sys.executable, '-c', 'import sys; sys.exit(4)'],
                terminal=True)
        self.assertEqual(code, 4)

    def test_terminal_opens_a_terminal_session_in_desktop_mode(self):
        with patch.object(self.app, '_run_in_terminal') as handoff, \
                patch.object(self.app, '_terminal_unavailable', return_value=None), \
                patch.object(self.app, '_start_session') as start, \
                patch('xefm.app.in_terminal', return_value=False):
            code = self.ctx().run_program(['vim'], terminal=True,
                                          env={'MY_VAR': 'hello'})

        self.assertIsNone(code)
        handoff.assert_not_called()
        self.assertEqual(start.call_args[0][0], ['vim'])
        self.assertEqual(start.call_args[1]['env']['MY_VAR'], 'hello')

    def test_an_explicit_cwd_wins(self):
        other = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, other, ignore_errors=True)
        with patch.object(self.app, '_run_in_terminal') as handoff, \
                patch('xefm.app.in_terminal', return_value=True):
            self.ctx().run_program(['ls'], terminal=True, cwd=other)
        self.assertEqual(handoff.call_args[1]['cwd'], other)

    def test_an_empty_command_is_an_error(self):
        with self.assertRaises(ValueError):
            self.ctx().run_program([])

    def test_off_the_ui_thread_is_an_error(self):
        """Off the UI thread it would race the UI for the terminal and read the
        panes from the wrong thread (#755)."""
        errors = []

        def worker():
            try:
                self.ctx().run_program(['ls'])
            except RuntimeError as exc:
                errors.append(exc)

        t = threading.Thread(target=worker)
        t.start()
        t.join()
        self.assertEqual(len(errors), 1)


class TestTerminalBackendSuspended(RunProgramBase):
    """``ctx.terminal_backend_suspended()`` and ``ctx.program_env()`` — run an
    interactive program yourself and read what it prints (#755)."""

    def ctx(self):
        from xefm.user_api import ActionContext
        return ActionContext(self.app)

    def test_program_env_matches_what_run_program_gives(self):
        launch = self.ctx().program_env()
        self.assertEqual(os.path.realpath(launch['cwd']),
                         os.path.realpath(self.tmp))
        self.assertEqual(launch['env']['XEFM_ACTIVE'], '1')
        self.assertEqual(os.path.realpath(launch['env']['XEFM_THIS_DIR']),
                         os.path.realpath(self.tmp))

    def test_program_env_is_a_fresh_dict_each_time(self):
        ctx = self.ctx()
        ctx.program_env()['env']['MINE'] = '1'
        self.assertNotIn('MINE', ctx.program_env()['env'])

    def test_program_env_off_the_ui_thread_is_an_error(self):
        errors = []

        def worker():
            try:
                self.ctx().program_env()
            except RuntimeError as exc:
                errors.append(exc)

        t = threading.Thread(target=worker)
        t.start()
        t.join()
        self.assertEqual(len(errors), 1)

    def test_subprocess_inside_reads_input_and_captures_stdout(self):
        with patch('xefm.user_api._in_terminal', return_value=True):
            ctx = self.ctx()
            with ctx.terminal_backend_suspended():
                r = subprocess.run(
                    [sys.executable, '-c',
                     'import sys; print(sys.stdin.read().split()[1])'],
                    input='alpha beta\n', text=True, stdout=subprocess.PIPE,
                    **ctx.program_env())
        self.assertEqual(r.stdout.strip(), 'beta')

    def test_suspends_the_backend_and_rereads_the_panes(self):
        events = []
        real = self.backend.suspended

        @contextlib.contextmanager
        def suspended():
            events.append('suspend')
            with real():
                yield
            events.append('resume')

        with patch('xefm.user_api._in_terminal', return_value=True), \
                patch.object(self.backend, 'suspended', suspended), \
                patch.object(self.app, '_relist',
                             side_effect=lambda pane, **kw: events.append('relist')):
            with self.ctx().terminal_backend_suspended():
                events.append('inside')
        self.assertEqual(events, ['suspend', 'inside', 'resume',
                                  'relist', 'relist'])

    def test_entries_are_reread_when_the_with_exits(self):
        """Right after the ``with``, ``ctx.pane.entries`` is the re-read
        listing - not the blank pane of a re-read still in flight (#872) -
        and it holds what the program made while it had the terminal."""
        open(os.path.join(self.tmp, 'before.txt'), 'w').close()
        self.app._list_pane('left')
        self.app._list_pane('right')
        self.app._settle_listings()
        with patch('xefm.user_api._in_terminal', return_value=True):
            ctx = self.ctx()
            self.assertEqual([e.name for e in ctx.pane.entries], ['before.txt'])
            with ctx.terminal_backend_suspended():
                open(os.path.join(self.tmp, 'made.txt'), 'w').close()
            self.assertEqual(sorted(e.name for e in ctx.pane.entries),
                             ['before.txt', 'made.txt'])

    def test_a_slow_reread_keeps_the_rows_it_had(self):
        """A re-read that outlasts the wait leaves the pane showing what it
        showed before, never an empty one."""
        open(os.path.join(self.tmp, 'before.txt'), 'w').close()
        self.app._list_pane('left')
        self.app._list_pane('right')
        self.app._settle_listings()
        with patch('xefm.user_api._in_terminal', return_value=True), \
                patch.object(self.app, '_settle_listings') as settle:
            ctx = self.ctx()
            with ctx.terminal_backend_suspended():
                pass
            settle.assert_called_once()
            self.assertEqual([e.name for e in ctx.pane.entries], ['before.txt'])
        self.app._settle_listings()

    def test_terminal_is_taken_back_after_an_exception(self):
        with patch('xefm.user_api._in_terminal', return_value=True), \
                patch.object(self.app, '_relist') as relist:
            with self.assertRaises(KeyError):
                with self.ctx().terminal_backend_suspended():
                    raise KeyError('x')
            self.assertEqual(relist.call_count, 2)
            # Handed back, so it can be handed over again.
            with self.ctx().terminal_backend_suspended():
                pass

    def test_nesting_is_an_error(self):
        with patch('xefm.user_api._in_terminal', return_value=True):
            ctx = self.ctx()
            with ctx.terminal_backend_suspended():
                with self.assertRaises(RuntimeError):
                    with ctx.terminal_backend_suspended():
                        pass

    def test_desktop_app_is_an_error(self):
        with patch('xefm.user_api._in_terminal', return_value=False):
            ctx = self.ctx()
            self.assertFalse(ctx.is_terminal_backend)
            with self.assertRaises(RuntimeError):
                with ctx.terminal_backend_suspended():
                    pass

    def test_off_the_ui_thread_is_an_error(self):
        errors = []

        def worker():
            try:
                with self.ctx().terminal_backend_suspended():
                    pass
            except RuntimeError as exc:
                errors.append(exc)

        with patch('xefm.user_api._in_terminal', return_value=True):
            t = threading.Thread(target=worker)
            t.start()
            t.join()
        self.assertEqual(len(errors), 1)

class TestSubshellEnv(RunProgramBase):
    def _subshell(self, shell):
        """Run the subshell action with SUBSHELL pinned to ``shell`` — the
        app's config is the *user's* here, so the shell has to be forced for
        this to test anything stable — and return (argv, kwargs)."""
        with patch.object(self.app, '_run_in_terminal') as handoff, \
                patch.object(self.app.config, 'SUBSHELL', shell, create=True), \
                patch('xefm.app.in_terminal', return_value=True):
            self.app.subshell()
        handoff.assert_called_once()
        return handoff.call_args[0][0], handoff.call_args[1]

    def test_subshell_gets_xefm_env_and_prompt_marker(self):
        """Shift-X hands the shell the XEFM_* variables and a [XeFM] prompt"""
        argv, kwargs = self._subshell('/bin/zsh')
        self.assertEqual(argv, ['/bin/zsh'])
        self.assertEqual(os.path.realpath(kwargs['cwd']),
                         os.path.realpath(self.tmp))
        env = kwargs['env']
        self.assertEqual(env['XEFM_ACTIVE'], '1')
        self.assertEqual(os.path.realpath(env['XEFM_THIS_DIR']),
                         os.path.realpath(self.tmp))
        self.assertIn('XEFM_LEFT_SELECTED', env)
        self.assertEqual(shell_family(argv), 'posix')
        self.assertTrue(env['PS1'].startswith('[XeFM] '))
        self.assertTrue(env['PROMPT'].startswith('[XeFM] '))

    def test_cmd_exe_gets_a_prompt_it_can_render(self):
        """A cmd.exe subshell must not be handed zsh's %-code prompt"""
        # XeFM builds on the user's own PROMPT, so the test runs without one (#794).
        with patch.dict(os.environ):
            os.environ.pop('PROMPT', None)
            argv, kwargs = self._subshell(['cmd.exe'])
        self.assertEqual(argv, ['cmd.exe'])
        env = kwargs['env']
        self.assertEqual(env['XEFM_ACTIVE'], '1')
        self.assertEqual(env['PROMPT'], '[XeFM] $P$G')

    def test_subshell_is_a_shell_session_in_desktop_mode(self):
        """Desktop mode has no tty to hand over: SUBSHELL runs as a terminal
        session, with the env and prompt marker (#900)"""
        with patch.object(self.app, '_run_in_terminal') as handoff, \
                patch.object(self.app.config, 'SUBSHELL', '/bin/zsh', create=True), \
                patch.object(self.app, '_terminal_unavailable', return_value=None), \
                patch.object(self.app, '_start_session') as start, \
                patch('xefm.app.in_terminal', return_value=False):
            self.app.subshell()

        handoff.assert_not_called()
        start.assert_called_once()
        argv, kwargs = start.call_args[0][0], start.call_args[1]
        self.assertEqual(argv, ['/bin/zsh'])
        self.assertEqual(os.path.realpath(kwargs['cwd']),
                         os.path.realpath(self.tmp))
        self.assertTrue(kwargs['shell'])
        self.assertEqual(kwargs['env']['XEFM_ACTIVE'], '1')
        self.assertTrue(kwargs['env']['PROMPT'].startswith('[XeFM] '))


class TestAutoReturnDeprecation(unittest.TestCase):
    def _validate(self, programs):
        from xefm._config import Config
        from xefm.config import ConfigManager

        class UserConfig(Config):
            PROGRAMS = programs

        return ConfigManager().validate_config(UserConfig())

    def test_auto_return_triggers_config_warning(self):
        errors = self._validate([
            {'name': 'Old Tool', 'command': ['x'],
             'options': {'auto_return': True}},
        ])
        matches = [e for e in errors if 'auto_return' in e]
        self.assertEqual(len(matches), 1)
        self.assertIn('Old Tool', matches[0])
        self.assertIn('deprecated', matches[0])

    def test_default_config_carries_no_auto_return(self):
        from xefm._config import Config
        from xefm.config import ConfigManager
        errors = ConfigManager().validate_config(Config())
        self.assertEqual([e for e in errors if 'auto_return' in e], [])


if __name__ == '__main__':
    unittest.main()


class TestProgramIsAJob(RunProgramBase):
    """A background program is a job (#1155): listed while it runs, and
    cancelling the job stops it and what it started."""

    def test_a_running_program_is_listed_and_cancelling_stops_its_tree(self):
        marker = os.path.join(self.tmp, "child.pid")
        child = ("import os, time\n"
                 f"open({marker!r}, 'w').write(str(os.getpid()))\n"
                 "time.sleep(60)\n")
        program = {
            'name': 'Sleeper',
            'command': [sys.executable, '-c',
                        "import subprocess, sys, time\n"
                        f"subprocess.Popen([sys.executable, '-c', {child!r}])\n"
                        "time.sleep(60)\n"],
        }
        self.app._run_program(program)
        jobs = self.app.tasks.background_tasks()
        self.assertEqual([t.title for t in jobs], ['Sleeper'])
        self.assertEqual(jobs[0].kind, 'program')
        deadline = time.monotonic() + 5
        while not os.path.exists(marker) and time.monotonic() < deadline:
            time.sleep(0.05)
        with open(marker) as f:
            child_pid = int(f.read())

        jobs[0].request_cancel()
        deadline = time.monotonic() + 5
        while self.app.tasks.background_tasks() and time.monotonic() < deadline:
            self.backend.run_animation_ticks()
            time.sleep(0.05)
        self.assertEqual(self.app.tasks.background_tasks(), [])
        # The child went with it (its own session's group, or the job object).
        # On Windows os.kill would itself end the process: POSIX only.
        if os.name == "nt":
            return
        deadline = time.monotonic() + 3
        alive = True
        while alive and time.monotonic() < deadline:
            try:
                os.kill(child_pid, 0)
                time.sleep(0.05)
            except ProcessLookupError:
                alive = False
            except PermissionError:
                break
        self.assertFalse(alive)

    def test_the_jobs_list_says_running_not_a_percentage(self):
        program = {'name': 'Sleeper',
                   'command': [sys.executable, '-c', "import time; time.sleep(30)"]}
        self.app._run_program(program)
        [job] = self.app.tasks.background_tasks()
        self.assertEqual(self.app._task_parts()[0], ("busy", "Sleeper"))
        job.request_cancel()
        deadline = time.monotonic() + 5
        while self.app.tasks.background_tasks() and time.monotonic() < deadline:
            self.backend.run_animation_ticks()
            time.sleep(0.05)
