"""
A pane whose directory goes away moves out of it.

A USB drive or an SD card pulled out, a volume ejected from Finder or Explorer
rather than from XeFM, a folder deleted by another program: the directory a pane
is standing in stops existing. A re-list of that directory (a monitor reload, a
refresh, the periodic probe) moves the pane up to the nearest directory that
still exists, or home when the whole volume went (``xefm.vanished_dir``,
``XeFMApp._may_climb_out``). A navigation to a missing path keeps its own
answer - it goes back (test_jump_to_missing_directory.py).

Run with: python -m pytest test/test_vanished_dir.py -v
"""

import errno
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from xefm import app as xefm_app
from xefm import vanished_dir
from xefm.path import Path
from xefm.state_manager import XeFMStateManager


class GoneErrors(unittest.TestCase):
    def test_a_missing_directory_is_gone(self):
        self.assertTrue(vanished_dir.is_gone_error(FileNotFoundError(errno.ENOENT, "x")))

    def test_a_device_that_went_away_is_gone(self):
        self.assertTrue(vanished_dir.is_gone_error(OSError(errno.ENODEV, "x")))
        self.assertTrue(vanished_dir.is_gone_error(OSError(errno.ENXIO, "x")))

    def test_a_failing_disk_or_a_refusal_is_not(self):
        self.assertFalse(vanished_dir.is_gone_error(OSError(errno.EIO, "x")))
        self.assertFalse(vanished_dir.is_gone_error(PermissionError(errno.EACCES, "x")))

    def test_windows_drive_not_ready_is_gone(self):
        error = OSError(errno.EINVAL, "x")
        error.winerror = 21
        self.assertTrue(vanished_dir.is_gone_error(error))
        error.winerror = 5  # access denied
        self.assertFalse(vanished_dir.is_gone_error(error))


class NearestExistingDir(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_walks_up_past_every_missing_level(self):
        gone = os.path.join(self.tmp, "card", "DCIM", "Camera")
        self.assertEqual(vanished_dir.nearest_existing_dir(gone), self.tmp)

    def test_the_path_itself_is_not_an_answer(self):
        # It is the one that went away, even if something by its name is back.
        sub = os.path.join(self.tmp, "sub")
        os.mkdir(sub)
        self.assertEqual(vanished_dir.nearest_existing_dir(sub), self.tmp)

    def test_a_root_has_nowhere_to_go(self):
        root = os.path.abspath(os.sep)
        self.assertIsNone(vanished_dir.nearest_existing_dir(root))


class PaneLeavesAVanishedDirectory(unittest.TestCase):
    def setUp(self):
        from puikit.backends import create_backend
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.card = os.path.join(self.tmp, "card")
        self.deep = os.path.join(self.card, "DCIM")
        os.makedirs(self.deep)
        with open(os.path.join(self.deep, "photo.jpg"), "w") as f:
            f.write("x")
        self.state_dir = tempfile.mkdtemp()
        self.sm = XeFMStateManager(db_path=os.path.join(self.state_dir, "state.db"))
        self.b = create_backend("memory")
        self.b.open()
        self.app = xefm_app.XeFMApp(self.b, self.deep, self.tmp,
                                    left_provided=True, right_provided=True,
                                    state_manager=self.sm)
        self.app.file_monitor.stop_monitoring()
        self.app.file_monitor.enabled = False
        self.app._settle_listings()
        self.pane = self.app.pane("left")

    def tearDown(self):
        self.app.file_monitor.stop_monitoring()
        self.b.close()
        shutil.rmtree(self.tmp, ignore_errors=True)
        shutil.rmtree(self.state_dir, ignore_errors=True)

    def _log_text(self):
        self.app.panel.render()
        self.app.log._select_all()
        return self.app.log.selection_text()

    def _pull_the_card(self):
        shutil.rmtree(self.card)

    def test_a_reload_moves_the_pane_to_the_nearest_existing_parent(self):
        self._pull_the_card()
        self.app._handle_reload_request("left")
        self.app._settle_listings()

        self.assertEqual(str(self.pane["path"]), self.tmp)
        self.assertTrue(self.pane["listing_ok"])
        self.assertFalse(self.pane.get("error"))
        self.assertIn("Folder no longer exists", self._log_text())

    def test_a_refresh_moves_it_too(self):
        self._pull_the_card()
        self.app._refresh(self.pane)
        self.app._settle_listings()
        self.assertEqual(str(self.pane["path"]), self.tmp)

    def test_the_move_is_a_directory_change(self):
        """Back goes to the folder that went away (and fails there like any
        other missing folder); History holds where the pane landed."""
        self._pull_the_card()
        self.app._handle_reload_request("left")
        self.app._settle_listings()
        self.assertEqual(str(self.pane["_hook_path"]), self.tmp)
        self.assertEqual(str(self.pane["_back"][-1]), self.deep)
        self.assertEqual(self.app._history[-1], self.tmp)

    def test_with_no_parent_left_the_pane_goes_home(self):
        self._pull_the_card()
        with mock.patch.object(vanished_dir, "nearest_existing_dir", return_value=None):
            self.app._handle_reload_request("left")
            self.app._settle_listings()
        self.assertEqual(str(self.pane["path"]), str(Path.home()))

    def test_a_navigation_to_a_missing_folder_does_not_climb(self):
        """Only the directory the pane was already showing is left this way;
        a pane sent somewhere that is not there reports it in place."""
        missing = os.path.join(self.tmp, "never-there")
        self.pane["path"] = Path(missing)
        self.app._list_pane("left")
        self.app._settle_listings()
        self.assertEqual(str(self.pane["path"]), missing)
        self.assertFalse(self.pane["listing_ok"])

    def test_the_probe_finds_a_vanished_directory_without_the_watcher(self):
        self._pull_the_card()
        self.app._probe_pane_dirs()
        deadline = time.monotonic() + 2.0
        while self.app._dir_probe_busy and time.monotonic() < deadline:
            time.sleep(0.01)
        self.app._process_reload_queue()
        self.app._settle_listings()
        self.assertEqual(str(self.pane["path"]), self.tmp)

    def test_the_probe_leaves_a_present_directory_alone(self):
        self.app._probe_pane_dirs()
        deadline = time.monotonic() + 2.0
        while self.app._dir_probe_busy and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(self.app.reload_queue.empty())
        self.assertEqual(str(self.pane["path"]), self.deep)


if __name__ == "__main__":
    unittest.main()
