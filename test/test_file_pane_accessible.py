"""What a file pane tells assistive tools and AI agents (FilePane.accessible):
whole names, the marks and the cursor, for the rows on the screen."""

import os
import shutil
import tempfile
import unittest

import puikit
from puikit import Panel
from puikit.backends.memory_backend import MemoryBackend

from xefm.file_list_manager import FileListManager
from xefm.file_pane import FilePane
from xefm.path import Path


class _Config:
    SHOW_HIDDEN_FILES = True
    DATE_FORMAT = "short"
    SEPARATE_EXTENSIONS = True
    MAX_EXTENSION_LENGTH = 5
    DEFAULT_SORT_MODE = "filename"


@unittest.skipUnless(hasattr(puikit, "Accessible"), "needs a PuiKit after 1.60")
class FilePaneAccessible(unittest.TestCase):

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        os.mkdir(os.path.join(self.tmp, "a_dir"))
        for i in range(20):
            with open(os.path.join(self.tmp, f"file{i:02d}.txt"), "w") as f:
                f.write("x" * 10)
        manager = FileListManager(_Config())
        self.pane = {"path": Path(self.tmp), "focused_index": 0, "selected_files": set(),
                     "filter_pattern": "", "sort_mode": "filename", "sort_reverse": False,
                     "layout": None}
        manager.apply_listing(self.pane, manager.compute_listing(Path(self.tmp)))
        self.view = FilePane(self.pane, config=_Config())
        self.panel = Panel(MemoryBackend(width=60, height=8))
        self.panel.add(self.view, x=0, y=0, w=60, h=8)

    def _said(self):
        self.panel.render()
        return self.view.accessible()

    def test_rows_have_whole_names_and_their_columns(self):
        said = self._said()
        self.assertEqual((said.role, said.label), ("list", self.tmp))
        self.assertEqual([p.label for p in said.parts[:2]], ["a_dir", "file00.txt"])
        self.assertIn("<DIR>", said.parts[0].value)
        self.assertIn("10", said.parts[1].value)
        self.assertNotIn("txt", said.parts[1].value)

    def test_the_mark_and_the_cursor(self):
        self.pane["focused_index"] = 2
        self.pane["selected_files"] = {str(self.pane["files"][1])}
        said = self._said()
        self.assertEqual([p.label for p in said.parts if p.current], ["file01.txt"])
        self.assertEqual([p.label for p in said.parts if p.selected], ["file00.txt"])

    def test_only_rows_on_the_screen_where_a_click_finds_them(self):
        self.pane["focused_index"] = 15
        said = self._said()
        self.assertLessEqual(len(said.parts), 9)
        files = [str(f) for f in self.pane["files"]]
        for part in said.parts:
            event = puikit.Event(type=puikit.EventType.MOUSE_CLICK, x=1.0,
                                 y=part.rect.y + part.rect.h / 2, button="left")
            self.assertEqual(files[self.view._row_at(event)], part.key)

    def test_an_empty_pane_has_no_rows(self):
        self.pane["files"] = []
        self.assertEqual(self._said().parts, [])
