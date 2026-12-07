"""
Editor / subshell hand-off for the PuiKit XeFMApp.

``edit_file`` (E) and ``subshell`` (Shift-X) both hand the terminal to a
full-screen child via ``backend.suspended()`` (a no-op on the headless memory
backend used here; the curses backend does the real endwin/reset_prog_mode
dance). We verify the wiring: the right argv/cwd, the suspend hand-off, the
post-run pane refresh, and the local-only guards. ``subprocess.run`` is mocked
so nothing actually launches.
"""

import os
import sys
import tempfile
import shutil
import unittest
from unittest.mock import patch, MagicMock

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, ".."))

from xefm import app as xefm_app  # noqa: E402
from xefm.external_programs import command_argv  # noqa: E402
from xefm.path import Path  # noqa: E402
from xefm.state_manager import XeFMStateManager  # noqa: E402
from puikit.backends import create_backend  # noqa: E402


class EditSubshellBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state_dir = tempfile.mkdtemp()
        self.file = os.path.join(self.tmp, "note.txt")
        open(self.file, "w").close()
        # Temp state DB, never the real ~/.xefm/state.db: the app restores each
        # pane's sort mode, sort direction and filter from it, so the developer's
        # own last-used settings would otherwise decide these panes' row order.
        self.sm = XeFMStateManager(db_path=os.path.join(self.state_dir, "state.db"))
        self.backend = create_backend("memory")
        self.backend.open()
        self.app = xefm_app.XeFMApp(self.backend, self.tmp, self.tmp,
                              left_provided=True, right_provided=True,
                              state_manager=self.sm)
        self.app._settle_listings()  # startup lists on workers; wait for it
        # ``app.config`` *is* the process-wide config singleton, not a copy of
        # it, and several tests here set TEXT_EDITOR to exercise one spelling.
        # Left alone, the last such test decides the editor for everything that
        # runs after it: `TEXT_EDITOR = None` leaked out of EditorSetting and
        # launched nothing in EditSelectedFiles, three tests that pass alone.
        self._saved_editor = self.app.config.TEXT_EDITOR
        # is_desktop_mode() caches process-global detection other tests can
        # leave True; desktop mode detaches the editor (#644) instead of the
        # subprocess.run these tests stand in for, so pin terminal mode.
        desktop = patch("xefm.app.in_terminal", return_value=True)
        desktop.start()
        self.addCleanup(desktop.stop)

    def tearDown(self):
        self.app.config.TEXT_EDITOR = self._saved_editor
        try:
            self.app.file_monitor.stop_monitoring()
            self.backend.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)
        shutil.rmtree(self.state_dir, ignore_errors=True)

    def _focus(self, name):
        pane = self.app.active_pane()
        pane["focused_index"] = [f.name for f in pane["files"]].index(name)


class EditFile(EditSubshellBase):
    def test_launches_editor_on_focused_file(self):
        self._focus("note.txt")
        # The pane path is resolve()'d at startup (e.g. /var -> /private/var on
        # macOS), so compare against the actual focused entry, not self.file.
        # Read before the call: returning re-lists both panes on workers, which
        # empties them until the results land.
        entry = self.app._focused_entry()
        with patch("subprocess.run") as run:
            self.app.edit_files()
        run.assert_called_once()
        argv = run.call_args.args[0]
        self.assertEqual(argv[-1], str(entry))
        self.assertIn(command_argv(self.app.config.TEXT_EDITOR)[0], argv[0])

    def test_launches_the_editor_by_the_path_PATH_answers_with(self):
        """CreateProcess only ever appends .exe, so a bare TEXT_EDITOR never
        finds the code.cmd a scoop shim (or VS Code's own installer) leaves on
        PATH. Launch what the PATHEXT-aware lookup found (#345)."""
        self._focus("note.txt")
        with patch("shutil.which", return_value=r"C:\shims\code.cmd"), \
             patch("subprocess.run") as run:
            self.app.edit_files()
        self.assertEqual(run.call_args.args[0][0], r"C:\shims\code.cmd")

    def test_desktop_mode_detaches_the_editor(self):
        """``code --wait`` stays alive until the tab closes; waiting for it on
        the UI thread froze the window for the whole edit (#644)."""
        self._focus("note.txt")
        entry = self.app._focused_entry()
        self.app.config.TEXT_EDITOR = "code --wait"
        with patch("xefm.app.in_terminal", return_value=False), \
             patch("shutil.which", return_value=None), \
             patch.object(self.app.backend, "suspended") as suspended, \
             patch("subprocess.run") as run, \
             patch("subprocess.Popen") as popen:
            self.app.edit_files()
        run.assert_not_called()
        suspended.assert_not_called()
        popen.assert_called_once()
        self.assertEqual(popen.call_args.args[0], ["code", "--wait", str(entry)])

    def test_desktop_mode_says_opened_and_paints_it_at_once(self):
        """A detached editor has edited nothing yet, so the log says it was
        opened — and the repaint comes after that line, or the line waits for
        some later repaint (the editor exiting, say) to show up."""
        self._focus("note.txt")
        self.app.config.TEXT_EDITOR = "code --wait"
        events = []
        with patch("xefm.app.in_terminal", return_value=False), \
             patch("shutil.which", return_value=None), \
             patch("subprocess.Popen"), \
             patch.object(self.app, "log_info",
                          side_effect=lambda m: events.append(("log", m))), \
             patch.object(self.app.panel, "render",
                          side_effect=lambda *a, **k: events.append(("render",))):
            self.app.edit_files()
        self.assertEqual(events, [("log", "Opened note.txt in code"), ("render",)])

    def test_desktop_mode_reports_a_missing_editor(self):
        self._focus("note.txt")
        self.app.config.TEXT_EDITOR = "no-such-editor"
        with patch("xefm.app.in_terminal", return_value=False), \
             patch("subprocess.Popen", side_effect=FileNotFoundError), \
             patch.object(self.app, "log_info") as log, \
             patch.object(self.app, "log_warning", log), \
             patch.object(self.app, "log_error", log):
            self.app.edit_files()
        logged = [str(c.args[0]) for c in log.call_args_list]
        self.assertEqual(logged, ["Command not found: no-such-editor"])

    def test_hands_terminal_over_via_suspended(self):
        self._focus("note.txt")
        suspended_cm = MagicMock()
        suspended_cm.__enter__ = MagicMock()
        suspended_cm.__exit__ = MagicMock(return_value=False)
        with patch.object(self.app.backend, "suspended", return_value=suspended_cm), \
             patch("subprocess.run"):
            self.app.edit_files()
        suspended_cm.__enter__.assert_called_once()

    def test_refreshes_panes_after_edit(self):
        self._focus("note.txt")
        # A file created "while editing" should appear after the run.
        def fake_run(*a, **k):
            open(os.path.join(self.tmp, "created.txt"), "w").close()
        with patch("subprocess.run", side_effect=fake_run):
            self.app.edit_files()
        self.app._settle_listings()  # the post-edit re-list runs on a worker
        names = [f.name for f in self.app.pm.left_pane["files"]]
        self.assertIn("created.txt", names)

    def test_skips_directory(self):
        os.makedirs(os.path.join(self.tmp, "adir"))
        self.app._refresh(self.app.active_pane())
        self.app._settle_listings()  # _refresh lists on a worker; wait for it
        self._focus("adir")
        with patch("subprocess.run") as run:
            self.app.edit_files()
        run.assert_not_called()

    def test_skips_remote_path(self):
        pane = self.app.active_pane()
        pane["files"] = [Path("ssh://host/remote.txt")]
        pane["focused_index"] = 0
        with patch("subprocess.run") as run:
            self.app.edit_files()
        run.assert_not_called()


class EditorSetting(EditSubshellBase):
    """``TEXT_EDITOR`` in either spelling the config template documents.

    The list spelling is what lets an editor carry arguments a shlex split
    would mangle — ``['wt', 'nt', 'vim']`` runs vim in a new Windows Terminal
    tab. It used to reach ``shlex.split`` all the same and take XeFM down with
    it (#428).
    """

    def _edit(self, editor):
        self._focus("note.txt")
        self.app.config.TEXT_EDITOR = editor
        entry = self.app._focused_entry()
        with patch("shutil.which", return_value=None),              patch("xefm.app.in_terminal", return_value=True),              patch("subprocess.run") as run:
            self.app.edit_files()
        return run, str(entry)

    def test_a_list_editor_launches_as_written(self):
        run, path = self._edit(["wt", "nt", "vim"])
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], ["wt", "nt", "vim", path])

    def test_a_string_editor_still_carries_its_arguments(self):
        run, path = self._edit("code --wait")
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], ["code", "--wait", path])

    def test_no_editor_configured_launches_nothing(self):
        """And in particular does not hand None to ``shlex.split``, which
        would read from stdin with the display suspended."""
        run, _ = self._edit(None)
        run.assert_not_called()

    def test_edit_config_honors_the_list_spelling(self):
        self.app.config.TEXT_EDITOR = ["wt", "nt", "vim"]
        with patch("shutil.which", return_value=None),              patch("xefm.app.in_terminal", return_value=True),              patch.object(self.app, "reload_config"),              patch("subprocess.run") as run:
            self.app.edit_config()
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0][:3], ["wt", "nt", "vim"])

    def test_a_bad_editor_setting_does_not_take_the_app_down(self):
        """The report's failure mode: the action raised out of dispatch and
        the file manager went with it. A config mistake is one logged line."""
        self._focus("note.txt")
        self.app.config.TEXT_EDITOR = "vim"
        with patch.object(self.app, "_editor_argv",
                          side_effect=RuntimeError("boom")):
            self.assertTrue(self.app.dispatch("edit_file") in (True, False))


class EditSelectedFiles(EditSubshellBase):
    """E opens *all* selected files, not just the focused one (#273)."""

    def _make(self, *names):
        for name in names:
            open(os.path.join(self.tmp, name), "w").close()
        self.app._refresh(self.app.active_pane())
        self.app._settle_listings()

    def _select(self, *names):
        pane = self.app.active_pane()
        pane["selected_files"] = {str(f) for f in pane["files"]
                                  if f.name in names}

    def test_opens_all_selected_in_one_editor_run(self):
        self._make("a.txt", "b.txt")
        self._select("a.txt", "b.txt")
        pane = self.app.active_pane()
        expected = [str(f) for f in pane["files"] if f.name in ("a.txt", "b.txt")]
        with patch("subprocess.run") as run:
            self.app.edit_files()
        run.assert_called_once()
        argv = run.call_args.args[0]
        self.assertEqual(argv[-2:], expected)
        self.assertIn(command_argv(self.app.config.TEXT_EDITOR)[0], argv[0])

    def test_selection_skips_directories(self):
        self._make("a.txt")
        os.makedirs(os.path.join(self.tmp, "adir"))
        self.app._refresh(self.app.active_pane())
        self.app._settle_listings()
        self._select("a.txt", "adir")
        pane = self.app.active_pane()
        expected = [str(f) for f in pane["files"] if f.name == "a.txt"]
        with patch("subprocess.run") as run:
            self.app.edit_files()
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0][-1:], expected)

    def test_association_batches_share_one_launch(self):
        self._make("a.md", "b.md", "c.txt")
        self._select("a.md", "b.md", "c.txt")
        pane = self.app.active_pane()
        md = [str(f) for f in pane["files"] if f.name.endswith(".md")]
        txt = [str(f) for f in pane["files"] if f.name == "c.txt"]

        def assoc(name, verb):
            return (["mdedit"], None) if name.endswith(".md") else None

        # Pin terminal mode (is_desktop_mode caches process-global detection
        # other tests can pollute) so both launches go through subprocess.run.
        with patch("xefm.app.get_command_for_file", side_effect=assoc), \
             patch("xefm.app.has_explicit_association", return_value=False), \
             patch("xefm.app.in_terminal", return_value=True), \
             patch("subprocess.run") as run:
            self.app.edit_files()
        # One run for the .md pair (mdedit a.md b.md), one TEXT_EDITOR run
        # for the leftover .txt.
        argvs = [c.args[0] for c in run.call_args_list]
        self.assertEqual(len(argvs), 2)
        self.assertEqual(argvs[0], ["mdedit"] + md)
        self.assertEqual(argvs[1][-1:], txt)

    def test_explicit_none_association_is_skipped(self):
        self._make("a.pdf")
        self._select("a.pdf")
        with patch("xefm.app.get_command_for_file", return_value=None), \
             patch("xefm.app.has_explicit_association", return_value=True), \
             patch("subprocess.run") as run:
            self.app.edit_files()
        run.assert_not_called()


class Subshell(EditSubshellBase):
    # is_desktop_mode() caches process-global detection that other tests in the
    # same worker can pollute (XEFM_BACKEND, loaded GUI modules); pin it so the
    # terminal-only guard doesn't fire order-dependently.
    def test_launches_shell_in_active_pane_dir(self):
        # SUBSHELL comes from the *user's* config here; pin it off so this
        # exercises the $SHELL fallback rather than whatever they configured.
        with patch.dict(os.environ, {"SHELL": "/bin/zsh"}, clear=False), \
             patch.object(self.app.config, "SUBSHELL", None, create=True), \
             patch("xefm.app.in_terminal", return_value=True), \
             patch("subprocess.run") as run:
            self.app.subshell()
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], ["/bin/zsh"])
        self.assertEqual(run.call_args.kwargs["cwd"],
                         str(self.app.active_pane()["path"]))

    def test_skips_remote_directory(self):
        self.app.active_pane()["path"] = Path("s3://bucket/")
        with patch("xefm.app.in_terminal", return_value=True), \
             patch("subprocess.run") as run:
            self.app.subshell()
        run.assert_not_called()


class IsLocal(unittest.TestCase):
    def test_local_and_remote(self):
        self.assertTrue(xefm_app.XeFMApp._is_local(Path("/tmp/x")))
        for remote in ("ssh://h/p", "s3://b/k", "scp://h/p", "archive:///a"):
            self.assertFalse(xefm_app.XeFMApp._is_local(remote))


if __name__ == "__main__":
    unittest.main()
