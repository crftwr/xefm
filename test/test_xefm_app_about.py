"""
About box content for the PuiKit XeFMApp.

The About/Info dialogs were largely already ported — Info's scrollable-panel
role is covered by ``show_text`` (used by help/file-details), and ``show_about``
existed but was a bare message box. This pins the enriched About body (name,
version, project URL) so it stays in sync with the constants.
"""

import os
import platform
import sys
import unittest

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, ".."))

from xefm import app as xefm_app  # noqa: E402
from xefm.const import VERSION, GITHUB_URL  # noqa: E402


class AboutText(unittest.TestCase):
    def test_includes_version_and_url(self):
        text = xefm_app.XeFMApp._about_text()
        self.assertIn(VERSION, text)
        self.assertIn(GITHUB_URL, text)

    def test_names_the_app(self):
        self.assertIn("XeFM", xefm_app.XeFMApp._about_text())

    def test_markdown_shape_keeps_rows_and_links_url(self):
        # The body renders as Markdown (show_about passes markdown=True): the
        # first line must end with a hard break (trailing backslash) so name and
        # version keep their own rows, and the URL must sit in its own paragraph
        # so it autolinkifies into a clickable link — the desktop About showed
        # it as inert text while the terminal auto-linked it (issue #307).
        text = xefm_app.XeFMApp._about_text()
        self.assertTrue(text.split("\n")[0].endswith("\\"))
        self.assertIn("\n\n" + GITHUB_URL, text)

    def test_names_the_python_and_its_gil(self):
        # On its own row, so a free-threaded app build can be told by eye.
        text = xefm_app.XeFMApp._about_text()
        line = xefm_app.XeFMApp._python_text()
        self.assertIn("\n" + line + "\n\n", text)
        self.assertTrue(line.startswith("Python " + platform.python_version()))


class ThirdPartyNotices(unittest.TestCase):
    """An app build's notices file, found beside or above the package (#1059)."""

    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def _write(self, *parts):
        path = os.path.join(self.root, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("notices")
        return path

    def test_inside_the_package_android(self):
        path = self._write("xefm", "THIRD_PARTY_NOTICES.txt")
        self.assertEqual(xefm_app.XeFMApp._third_party_notices(
            os.path.join(self.root, "xefm")), path)

    def test_beside_the_package_macos(self):
        path = self._write("THIRD_PARTY_NOTICES.txt")
        self.assertEqual(xefm_app.XeFMApp._third_party_notices(
            os.path.join(self.root, "xefm")), path)

    def test_above_it_in_the_windows_bundle(self):
        path = self._write("THIRD_PARTY_NOTICES.txt")
        self.assertEqual(xefm_app.XeFMApp._third_party_notices(
            os.path.join(self.root, "app", "xefm")), path)

    def test_a_checkout_has_none(self):
        self.assertIsNone(xefm_app.XeFMApp._third_party_notices(
            os.path.join(self.root, "app", "xefm")))

    def test_the_about_text_links_them_only_when_asked(self):
        link = xefm_app.XeFMApp._NOTICES_LINK
        self.assertNotIn(link, xefm_app.XeFMApp._about_text())
        self.assertTrue(xefm_app.XeFMApp._about_text(True).endswith(
            f"\n\n[Third-party notices]({link})"))


class PythonText(unittest.TestCase):
    def test_a_free_threaded_build_with_the_gil_off(self):
        self.assertEqual(xefm_app.XeFMApp._python_text("3.15.2", True, False, "arm64"),
                         "Python 3.15.2 arm64 (free-threaded, GIL off)")

    def test_a_free_threaded_build_that_turned_the_gil_back_on(self):
        # An extension module without free-threading support, or PYTHON_GIL=1.
        self.assertEqual(xefm_app.XeFMApp._python_text("3.15.2", True, True, "x64"),
                         "Python 3.15.2 x64 (free-threaded build, GIL on)")

    def test_a_default_build(self):
        self.assertEqual(xefm_app.XeFMApp._python_text("3.14.10", False, True, "x64"),
                         "Python 3.14.10 x64 (GIL on)")

    def test_names_the_running_architecture(self):
        line = xefm_app.XeFMApp._python_text()
        self.assertIn(" " + xefm_app.XeFMApp._python_arch() + " (", line)


class PythonArch(unittest.TestCase):
    def arch(self, tag, machine=None):
        return xefm_app.XeFMApp._python_arch(tag, machine)

    def test_windows_reads_the_interpreter_build_tag(self):
        # Not platform.machine(): an x64 Python emulated on ARM64 says x64.
        self.assertEqual(self.arch("win-amd64", "ARM64"), "x64")
        self.assertEqual(self.arch("win-arm64", "ARM64"), "arm64")
        self.assertEqual(self.arch("win32", "AMD64"), "x86")

    def test_macos_reads_the_process_machine(self):
        # A universal2 build names no one architecture; Rosetta says x86_64.
        self.assertEqual(self.arch("macosx-11.0-universal2", "arm64"), "arm64")
        self.assertEqual(self.arch("macosx-11.0-universal2", "x86_64"), "x64")

    def test_linux(self):
        self.assertEqual(self.arch("linux-x86_64", "x86_64"), "x64")
        self.assertEqual(self.arch("linux-aarch64", "aarch64"), "arm64")

    def test_an_unknown_architecture_keeps_its_own_name(self):
        self.assertEqual(self.arch("linux-riscv64", "riscv64"), "riscv64")


if __name__ == "__main__":
    unittest.main()


@pytest.fixture
def about_app(tmp_path):
    from puikit.backends import create_backend
    from xefm.state_manager import XeFMStateManager
    root = os.path.realpath(str(tmp_path))
    backend = create_backend("memory")
    backend.open()
    a = xefm_app.XeFMApp(backend, root, root, left_provided=True, right_provided=True,
                         state_manager=XeFMStateManager(db_path=os.path.join(root, "state.db")))
    a.file_monitor.stop_monitoring()
    a.file_monitor.enabled = False
    a._settle_listings()
    yield a
    backend.close()


def test_the_notices_link_closes_about_and_opens_the_viewer(about_app, tmp_path, monkeypatch):
    from xefm.text_viewer import TextViewer
    notices = tmp_path / "THIRD_PARTY_NOTICES.txt"
    notices.write_text("libfoo - MIT\n", encoding="utf-8")
    monkeypatch.setattr(xefm_app.XeFMApp, "_third_party_notices",
                        staticmethod(lambda package_dir=None: str(notices)))
    about_app.show_about()
    box = about_app.panel._layers[-1].widget
    assert xefm_app.XeFMApp._NOTICES_LINK in box.message
    assert box.on_link("https://example.com") is False  # the browser's, as before
    assert box.on_link(xefm_app.XeFMApp._NOTICES_LINK) is True
    assert box not in [layer.widget for layer in about_app.panel._layers]
    assert isinstance(about_app.panel._layers[-1].widget, TextViewer)


def test_without_notices_the_about_box_has_no_link(about_app, monkeypatch):
    monkeypatch.setattr(xefm_app.XeFMApp, "_third_party_notices",
                        staticmethod(lambda package_dir=None: None))
    about_app.show_about()
    box = about_app.panel._layers[-1].widget
    assert xefm_app.XeFMApp._NOTICES_LINK not in box.message


class SystemText(unittest.TestCase):
    """The system on its own row, for bug reports (XeFM Pocket's device)."""

    def test_android_names_the_release_api_and_device(self):
        from types import SimpleNamespace
        info = SimpleNamespace(release="15", api_level=35, manufacturer="Retroid",
                               model="Retroid Pocket Duo", device="sun", is_emulator=False)
        self.assertEqual(xefm_app.XeFMApp._system_text("android", info),
                         "Android 15 (API 35) - Retroid Pocket Duo")
        emu = SimpleNamespace(release="16", api_level=36, manufacturer="", model="",
                              device="", is_emulator=True)
        self.assertEqual(xefm_app.XeFMApp._system_text("android", emu),
                         "Android 16 (API 36) - emulator")

    def test_the_maker_is_named_once(self):
        from types import SimpleNamespace
        info = SimpleNamespace(release="14", api_level=34, manufacturer="Google",
                               model="Pixel 8", device="shiba", is_emulator=False)
        self.assertEqual(xefm_app.XeFMApp._system_text("android", info),
                         "Android 14 (API 34) - Google Pixel 8")

    def test_the_about_text_has_it_on_its_own_row(self):
        text = xefm_app.XeFMApp._about_text()
        self.assertIn("\\\n" + xefm_app.XeFMApp._system_text() + "\\\n", text)
