"""A file pane draws a row by replaying its drawing calls of an earlier frame,
shifted to where the row is now (FilePane._draw_rows): what it shows must be
what drawing every row afresh shows, as the pane scrolls and as a row's own
state (cursor, selection) changes."""

import os
import shutil
import tempfile
import unittest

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


class RowCache(unittest.TestCase):

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        for i in range(30):
            with open(os.path.join(self.tmp, f"file{i:02d}.{'txt' if i % 2 else 'py'}"), "w") as f:
                f.write("x" * (i * 37))
        self.flm = FileListManager(_Config())
        self.pane = {"path": Path(self.tmp), "focused_index": 0, "selected_files": set(),
                     "filter_pattern": "", "sort_mode": "filename", "sort_reverse": False,
                     "layout": None}
        self.flm.apply_listing(self.pane, self.flm.compute_listing(Path(self.tmp)))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _panel(self, view):
        backend = MemoryBackend(width=60, height=8)
        panel = Panel(backend)
        view.active = True
        panel.add(view, x=0, y=0, w=60, h=8, hints={"surface": "content"})
        return backend, panel

    @staticmethod
    def _shot(backend, panel):
        panel.render()
        for wid in list(panel._text_anims):
            panel._text_anims[wid] -= 99.0      # past the arriving-text effect
        panel.render()
        return [(x, y, backend._grid[y][x], backend.style_at(x, y))
                for y in range(backend._height) for x in range(backend._width)]

    def _fresh(self, kept):
        """What a pane with nothing kept draws for the same state and scroll."""
        view = FilePane(self.pane, config=_Config())
        view.offset, view._last_cursor = kept.offset, self.pane["focused_index"]
        return self._shot(*self._panel(view))

    def test_scrolling_and_selecting_draw_as_drawing_afresh_does(self):
        kept = FilePane(self.pane, config=_Config())
        backend, panel = self._panel(kept)
        files = self.pane["files"]
        steps = [(0, ()), (3, ()), (3, (2, 5)), (7, (2, 5)), (9, (2,)), (15, (2,)),
                 (14, (13,)), (29, (13,)), (20, ()), (0, ())]
        for step, (cursor, picked) in enumerate(steps):
            self.pane["focused_index"] = cursor
            self.pane["selected_files"] = {str(files[i]) for i in picked}
            self.assertEqual(self._shot(backend, panel), self._fresh(kept), f"step {step}")
        # Rows were kept: here, or as PuiKit's blocks where it has them.
        self.assertTrue(kept._row_ops or (kept.__dict__.get("_puikit_blocks") or (0, 0, {}))[2])


if __name__ == "__main__":
    unittest.main()
