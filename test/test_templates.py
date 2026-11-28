"""New from Template (discussion #917): listing, variables, writing, and the
``create_from_template`` action on a headless app.

Run with: python -m pytest test/test_templates.py -v
"""

import datetime as dt
import os
import shutil
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path as StdPath
from unittest import mock

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, ".."))

from xefm import templates  # noqa: E402
from xefm.path import Path  # noqa: E402

NOW = dt.datetime(2026, 11, 28, 9, 5)


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        data = data.encode("utf-8")
    path.write_bytes(data)


class _TempDirs(unittest.TestCase):
    def setUp(self):
        self.src = StdPath(os.path.realpath(tempfile.mkdtemp()))
        self.dst = StdPath(os.path.realpath(tempfile.mkdtemp()))

    def tearDown(self):
        shutil.rmtree(self.src, ignore_errors=True)
        shutil.rmtree(self.dst, ignore_errors=True)


class Listing(_TempDirs):
    def test_sorted_by_file_name_with_prefix_stripped(self):
        _write(self.src / "02-script.py", "")
        _write(self.src / "01-note.md", "")
        (self.src / "10-project").mkdir()
        _write(self.src / ".gitignore", "")
        _write(self.src / ".DS_Store", "")
        found = templates.list_templates(self.src)
        self.assertEqual([t.display for t in found],
                         [".gitignore", "note.md", "script.py", "project/"])

    def test_missing_folder_is_empty(self):
        self.assertEqual(templates.list_templates(self.src / "nope"), [])

    def test_prefix_alone_is_kept(self):
        self.assertEqual(templates.strip_sort_prefix("01-"), "01-")
        self.assertEqual(templates.strip_sort_prefix("2024.log"), "2024.log")
        self.assertEqual(templates.strip_sort_prefix("1 a.txt"), "a.txt")
        self.assertEqual(templates.strip_sort_prefix("note.md"), "note.md")


class Variables(unittest.TestCase):
    def test_known_names_expand_unknown_stay(self):
        v = templates.make_variables(name="report", now=NOW)
        self.assertEqual(v.expand("# {{name}} {{ date }} {{time}} {{foo}} {name}"),
                         "# report 2026-11-28 09:05 {{foo}} {name}")

    def test_user_variables_override_and_are_lazy(self):
        calls = []

        def week():
            calls.append(1)
            return "W48"

        v = templates.make_variables(
            name="x", user={"week": week, "date": "today"}, now=NOW)
        self.assertEqual(calls, [])
        self.assertEqual(v.expand("{{week}} {{week}} {{date}}"), "W48 W48 today")
        self.assertEqual(calls, [1])

    def test_failing_variable_is_left_and_reported(self):
        def boom():
            raise RuntimeError("nope")

        v = templates.make_variables(name="x", user={"bad": boom})
        self.assertEqual(v.expand("a {{bad}} b"), "a {{bad}} b")
        self.assertEqual(len(v.problems), 1)
        self.assertIn("bad", v.problems[0])

    def test_clipboard_function_called_only_when_used(self):
        reads = []
        v = templates.make_variables(
            name="x", clipboard=lambda: reads.append(1) or "clip")
        v.expand("{{name}}")
        self.assertEqual(reads, [])
        self.assertEqual(v.expand("{{clipboard}}"), "clip")

    def test_name_stem(self):
        self.assertEqual(templates.name_stem("report.md", False), "report")
        self.assertEqual(templates.name_stem("a.tar.gz", False), "a.tar")
        self.assertEqual(templates.name_stem(".gitignore", False), ".gitignore")
        self.assertEqual(templates.name_stem("my.project", True), "my.project")

    def test_proposed_name(self):
        t = templates.Template(StdPath("x"), "{{date}}-{{name}}.md", False)
        self.assertEqual(templates.proposed_name(t, now=NOW),
                         "2026-11-28-untitled.md")

    def test_check_user_variables(self):
        self.assertEqual(templates.check_user_variables({}), [])
        self.assertEqual(templates.check_user_variables(None), [])
        self.assertEqual(templates.check_user_variables({"a": "x", "b": len}), [])
        self.assertEqual(len(templates.check_user_variables([])), 1)
        self.assertEqual(len(templates.check_user_variables({"a-b": "x"})), 1)
        self.assertEqual(len(templates.check_user_variables({"a": 3})), 1)


class Expansion(unittest.TestCase):
    def test_binary_and_non_utf8_untouched(self):
        v = templates.make_variables(name="n")
        for data in (b"\0{{name}}", b"\xff\xfe{{name}}"):
            self.assertEqual(templates.expand_bytes(data, v), data)

    def test_crlf_and_bom_survive(self):
        v = templates.make_variables(name="n")
        data = "﻿a {{name}}\r\nb\r\n".encode("utf-8")
        self.assertEqual(templates.expand_bytes(data, v),
                         "﻿a n\r\nb\r\n".encode("utf-8"))


class Materialize(_TempDirs):
    def test_file(self):
        _write(self.src / "01-note.md", "# {{name}}\n{{date}}\n")
        (t,) = templates.list_templates(self.src)
        v = templates.make_variables(name="todo", now=NOW)
        problems = templates.materialize(t, Path(str(self.dst / "todo.md")), v)
        self.assertEqual(problems, [])
        self.assertEqual((self.dst / "todo.md").read_text(), "# todo\n2026-11-28\n")

    def test_folder_with_names_expanded(self):
        root = self.src / "project"
        _write(root / "README.md", "# {{name}}\n")
        _write(root / "src" / "{{name}}" / "__init__.py", "")
        _write(root / "src" / "{{name}}" / "main.py", "print('{{name}}')\n")
        _write(root / "logo.bin", b"\0\1{{name}}")
        _write(root / ".DS_Store", "junk")
        (root / "tests").mkdir()
        (t,) = templates.list_templates(self.src)
        v = templates.make_variables(name="demo")
        problems = templates.materialize(t, Path(str(self.dst / "demo")), v)
        self.assertEqual(problems, [])
        out = self.dst / "demo"
        self.assertEqual((out / "README.md").read_text(), "# demo\n")
        self.assertEqual((out / "src" / "demo" / "main.py").read_text(),
                         "print('demo')\n")
        self.assertTrue((out / "src" / "demo" / "__init__.py").is_file())
        self.assertEqual((out / "logo.bin").read_bytes(), b"\0\1{{name}}")
        self.assertTrue((out / "tests").is_dir())
        self.assertFalse((out / ".DS_Store").exists())

    def test_separator_in_value_does_not_move_a_file(self):
        _write(self.src / "p" / "{{name}}.txt", "x")
        (t,) = templates.list_templates(self.src)
        v = templates.make_variables(name="x", user={"name": "../evil"})
        templates.materialize(t, Path(str(self.dst / "p")), v)
        self.assertTrue((self.dst / "p" / "{{name}}.txt").is_file())
        self.assertFalse((self.dst / "evil.txt").exists())

    @unittest.skipIf(os.name == "nt", "no execute bit on Windows")
    def test_execute_bit_kept(self):
        script = self.src / "run.sh"
        _write(script, "#!/bin/sh\n")
        script.chmod(0o755)
        (t,) = templates.list_templates(self.src)
        templates.materialize(t, Path(str(self.dst / "go.sh")),
                              templates.make_variables(name="go"))
        self.assertTrue(os.stat(self.dst / "go.sh").st_mode & stat.S_IXUSR)


class _AcceptImmediately:
    def __init__(self, text):
        self.text = text
        self.kwargs = None

    def __call__(self, panel, *, on_accept, validate=None, **kwargs):
        self.kwargs = kwargs
        if validate is not None:
            assert validate(self.text) is None, validate(self.text)
        on_accept(self.text)


class CreateFromTemplateAction(unittest.TestCase):
    """The action on a headless XeFMApp (memory backend)."""

    def setUp(self):
        from xefm import app as xefm_app
        from xefm.state_manager import XeFMStateManager
        from puikit.backends import create_backend
        self.xefm_app = xefm_app
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.cfgdir = StdPath(os.path.realpath(tempfile.mkdtemp()))
        os.mkdir(os.path.join(self.tmp, "adir"))
        self.sm = XeFMStateManager(db_path=str(self.cfgdir / "state.db"))
        self.backend = create_backend("memory")
        self.backend.open()
        self.app = xefm_app.XeFMApp(self.backend, self.tmp, self.tmp,
                                    left_provided=True, right_provided=True,
                                    state_manager=self.sm)
        self.app._settle_listings()
        patcher = mock.patch.object(xefm_app.config_manager, "config_dir",
                                    self.cfgdir)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        try:
            self.app.file_monitor.stop_monitoring()
        except Exception:
            pass
        try:
            self.backend.close()
            self.sm.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)
        shutil.rmtree(self.cfgdir, ignore_errors=True)

    def _wait(self):
        deadline = time.monotonic() + 10
        while self.app.tasks.has_active() and time.monotonic() < deadline:
            self.backend.run_animation_ticks()
            time.sleep(0.01)
        self.backend.run_animation_ticks()
        self.app._settle_listings()

    def _pick_first(self, panel, items, *, on_accept, **kwargs):
        on_accept(items[0])

    def test_no_templates_creates_the_folder_and_explains(self):
        boxes = []
        with mock.patch.object(self.xefm_app, "show_message_box",
                               lambda panel, text, **kw: boxes.append(text)):
            self.app.create_from_template()
        self.assertTrue((self.cfgdir / "templates").is_dir())
        self.assertEqual(len(boxes), 1)
        self.assertIn("templates", boxes[0])

    def test_creates_expanded_file_with_cursor_on_it(self):
        _write(self.cfgdir / "templates" / "01-note.md", "# {{name}} by {{who}}\n")
        self.app.config.TEMPLATE_VARIABLES = {"who": "me"}
        prompt = _AcceptImmediately("zz.md")
        with mock.patch.object(self.xefm_app, "show_filter_list", self._pick_first), \
                mock.patch.object(self.xefm_app, "show_input", prompt):
            self.app.create_from_template()
        self._wait()
        self.assertEqual(prompt.kwargs["text"], "note.md")
        self.assertEqual(prompt.kwargs["select_range"], (0, 4))
        self.assertEqual(StdPath(self.tmp, "zz.md").read_text(), "# zz by me\n")
        pane = self.app.active_pane()
        self.assertEqual(pane["files"][pane["focused_index"]].name, "zz.md")

    def test_existing_name_is_refused(self):
        _write(self.cfgdir / "templates" / "note.md", "")
        seen = {}

        def capture(panel, *, validate, **kwargs):
            seen["validate"] = validate

        with mock.patch.object(self.xefm_app, "show_filter_list", self._pick_first), \
                mock.patch.object(self.xefm_app, "show_input", capture):
            self.app.create_from_template()
        self.assertIn("already exists", seen["validate"]("adir"))
        self.assertIn("separator", seen["validate"]("a/b"))
        self.assertIsNone(seen["validate"]("new.md"))


if __name__ == "__main__":
    unittest.main()
