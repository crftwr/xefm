"""A '#' in an archive's own path or in a name inside it (#1197): the URI
holds one '#', the separator, and a '#' in a name is written %23.

Run with: python -m pytest test/test_container_uri.py -v
"""

import json
import os
import tempfile
import unittest
import zipfile

from xefm import app as xefm_app
from xefm import container_uri, xft
from xefm.archive import get_archive_cache
from xefm.completion import FilepathCompleter
from xefm.path import Path
from xefm.state_manager import _existence_probe


class Quoting(unittest.TestCase):

    def test_round_trip(self):
        for name in ("plain.zip", "a#b", "#", "##", "%", "100%.zip", "a%20b",
                     "%23", "%25", "%2523", "x%#y", "%2", "%2#5", "日本#語"):
            with self.subTest(name=name):
                quoted = container_uri.quote(name)
                self.assertNotIn("#", quoted)
                self.assertEqual(container_uri.unquote(quoted), name)

    def test_a_uri_without_hash_in_a_name_is_unchanged(self):
        for text in (r"C:\dir\test.zip", "/home/u/100%.zip", "a%20b.zip", "docs/a.txt"):
            self.assertEqual(container_uri.quote(text), text)
            self.assertEqual(container_uri.unquote(text), text)

    def test_one_separator(self):
        uri = container_uri.join("archive", "/d/a#b/t#1.zip", "#notes/b#1.txt")
        self.assertEqual(uri, "archive:///d/a%23b/t%231.zip#%23notes/b%231.txt")
        self.assertEqual(uri.count("#"), 1)
        self.assertEqual(container_uri.split(uri[len("archive://"):]),
                         ("/d/a#b/t#1.zip", "#notes/b#1.txt", True))
        self.assertEqual(container_uri.split("/d/x.zip"), ("/d/x.zip", "", False))


class Browsing(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.realpath(self._tmp.name)

    def tearDown(self):
        get_archive_cache().clear()  # Windows cannot delete an open archive
        self._tmp.cleanup()

    def _zip(self, *parts):
        path = os.path.join(self.dir, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("readme.txt", "hello")
            zf.writestr("docs/a.txt", "a")
            zf.writestr("#notes/b#1.txt", "b")
        return path

    def test_hash_in_a_folder_above_the_archive(self):
        zp = self._zip("a#b", "test.zip")
        root = Path(container_uri.join("archive", zp))
        self.assertEqual(str(root).count("#"), 1)
        self.assertEqual(sorted(p.name for p in root.iterdir()), ["#notes", "docs", "readme.txt"])
        self.assertEqual(root.joinpath("readme.txt").read_bytes(), b"hello")
        self.assertEqual(str(root.parent), os.path.dirname(zp))
        self.assertEqual(xefm_app._archive_header_label(str(root.joinpath("docs"))),
                         "[test.zip]/docs")

    def test_hash_in_the_archive_name_and_inside(self):
        zp = self._zip("test#1.zip")
        root = Path(container_uri.join("archive", zp))
        self.assertEqual(xefm_app._archive_header_label(str(root)), "[test#1.zip]")
        notes = next(p for p in root.iterdir() if p.name == "#notes")
        self.assertTrue(notes.is_dir())
        member = next(iter(notes.iterdir()))
        self.assertEqual(member.name, "b#1.txt")
        self.assertEqual(str(member).count("#"), 1)
        self.assertEqual(member.read_bytes(), b"b")
        self.assertEqual(str(member.parent), str(notes))
        # Typed by hand, a '#' in a name is %23.
        typed = Path(f"archive://{zp.replace('#', '%23')}#%23notes/b%231.txt")
        self.assertEqual(typed.read_bytes(), b"b")
        self.assertEqual(typed, member)

    def test_saved_history_probes_the_archive_file(self):
        zp = self._zip("a#b", "test.zip")
        self.assertEqual(_existence_probe(container_uri.join("archive", zp, "docs")), zp)

    def test_completion_offers_quoted_names(self):
        zp = self._zip("test#1.zip")
        root = container_uri.join("archive", zp)
        names = FilepathCompleter(base_directory=self.dir).get_candidates(root + "%23", len(root) + 3)
        self.assertEqual(names, ["%23notes/"])

    def test_xft_in_a_folder_with_hash(self):
        path = os.path.join(self.dir, "a#b", "tree.xft")
        os.makedirs(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"format": "xft", "version": 1, "title": "T", "nodes": [
                {"name": "g#1", "children": []}]}, f)
        top = Path(xft.uri_for(path))
        self.assertEqual(str(top).count("#"), 1)
        group = next(iter(top.iterdir()))
        self.assertEqual(group.name, "g#1")
        self.assertEqual(str(group), container_uri.join("xft", path, "g#1"))
        self.assertEqual(str(group).count("#"), 1)
        self.assertEqual(xft.split(group), (path, "g#1"))
        self.assertEqual(str(group.parent), str(top))


if __name__ == "__main__":
    unittest.main()
