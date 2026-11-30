"""The help dialog against the backend it is being shown on.

XeFM runs the same widget code as a desktop app and as a TUI, and a few actions
only one of them can perform. The help used to list them unconditionally, so the
macOS build offered ``F10, Alt — Open the menu bar`` (PuiKit's ``MenuBar`` opens
nothing once the OS bar owns the menu): a row that named a key and then did
nothing when pressed. ``subshell`` was gated the same way until desktop mode
learned to open it in an external terminal (#472); it is listed in both now.

``_help_markdown`` is built here from a bare instance — the keymap and a stubbed
menu bar are all it reads — so both frontends can be checked in one process.
"""

import re
import types
import unittest

import xefm.app as app_module
from xefm import keymap_presets  # noqa: E402
from xefm import _config
from xefm.app import UNBOUND_KEYS, XeFMApp
from xefm.config import KeyBindings


def menu_bar(*, takes_activation_key: bool):
    """A stand-in for PuiKit's MenuBar, which reports whether an activation key
    (F10, a bare Alt tap) opens it — False once an OS bar owns the menu."""
    return types.SimpleNamespace(takes_activation_key=takes_activation_key)


class HelpMarkdownCase(unittest.TestCase):
    """Builds the help body for a chosen frontend."""

    def setUp(self):
        # in_terminal() caches a process-wide answer, so the gate reads the
        # module global and each test puts back what it found.
        real = app_module.in_terminal
        self.addCleanup(setattr, app_module, "in_terminal", real)

    def help_for(self, *, native_menus: bool, desktop: bool) -> str:
        app_module.in_terminal = lambda: not desktop
        app = object.__new__(XeFMApp)  # no __init__: no config file, no panel
        app.keys = KeyBindings(keymap_presets.table(keymap_presets.AFX))
        app.menu_bar = menu_bar(takes_activation_key=not native_menus)
        app._fonts_adjustable = lambda: desktop  # the fonts capability
        return app._help_markdown()

    def desktop_help(self) -> str:
        return self.help_for(native_menus=True, desktop=True)

    def terminal_help(self) -> str:
        return self.help_for(native_menus=False, desktop=False)


class TestBackendGatedRows(HelpMarkdownCase):

    def test_menu_bar_row_is_absent_under_an_os_menu_bar(self):
        # MenuBar.open_menu returns False on a native_menus backend, so the key
        # would be advertised and then answer nothing.
        self.assertNotIn("Open the menu bar", self.desktop_help())

    def test_menu_bar_row_is_present_in_the_terminal(self):
        self.assertIn("Open the menu bar", self.terminal_help())

    def test_subshell_row_is_present_in_desktop_mode(self):
        # Desktop mode runs the shell as a terminal session (#900).
        self.assertIn("Go to the terminal sessions, or open a shell here",
                      self.desktop_help())

    def test_subshell_row_is_present_in_the_terminal(self):
        self.assertIn("Go to the terminal sessions, or open a shell here",
                      self.terminal_help())

    def test_gating_only_removes_rows(self):
        # Each frontend's rows are the ungated table's with some taken out: the
        # gate subtracts, it never rewrites or reorders what the frontends
        # share. (Each side has rows the other lacks: the menu bar key in a
        # terminal, the font size in the desktop app.)
        rows = lambda md: [line for line in md.splitlines() if line.startswith("| ")]
        gates = XeFMApp._BACKEND_GATED
        self.addCleanup(setattr, XeFMApp, "_BACKEND_GATED", gates)
        XeFMApp._BACKEND_GATED = {}
        ungated = rows(self.terminal_help())
        XeFMApp._BACKEND_GATED = gates
        for gated in (rows(self.desktop_help()), rows(self.terminal_help())):
            self.assertTrue(set(gated) <= set(ungated))
            self.assertEqual(gated, [r for r in ungated if r in set(gated)])

    def test_font_size_rows_are_desktop_only(self):
        # A terminal draws in its own font; View > Font Size is not there.
        self.assertIn("Larger text until XeFM quits", self.desktop_help())
        self.assertNotIn("Larger text until XeFM quits", self.terminal_help())

    def test_a_fully_gated_section_loses_its_heading(self):
        # Nothing gates a whole section today; the dialog must not grow an empty
        # table if something ever does.
        gates = dict(XeFMApp._BACKEND_GATED)
        gates.update({name: (lambda self: False)
                      for name, _desc in dict(XeFMApp._HELP_SECTIONS)["help.section.other"]})
        self.addCleanup(setattr, XeFMApp, "_BACKEND_GATED",
                        XeFMApp._BACKEND_GATED)
        XeFMApp._BACKEND_GATED = gates
        self.assertNotIn("## Other", self.terminal_help())


class TestUnboundRowsReadAsUnbound(HelpMarkdownCase):

    #: A key cell holding a code span — what a real binding renders as.
    _CODE_KEY = re.compile(r"^\| `.+?` \| ", re.MULTILINE)

    def test_unbound_key_is_not_typeset_as_a_key(self):
        # "—" in the same code style as Q or ? reads as a key you could press,
        # and reset_log_height's binding really is an underscore.
        md = self.terminal_help()
        # The description is a link to the action's page (it has details).
        self.assertIn(f"| {UNBOUND_KEYS} | [Copy the whole log", md)
        self.assertNotIn(f"| `{UNBOUND_KEYS}` |", md)

    def test_bound_key_is_still_typeset_as_a_key(self):
        md = self.terminal_help()
        self.assertIn("| `Q` | [Quit XeFM](xefm-action:quit) · `quit` |", md)
        self.assertIn("| `_` | [Reset the log pane height](xefm-action:reset_log_height) "
                      "· `reset_log_height` |", md)
        self.assertTrue(self._CODE_KEY.search(md))

    def test_every_row_names_its_action(self):
        # The name KEY_BINDINGS and ctx.invoke take, so a key can be rebound
        # straight from the help.
        md = self.terminal_help()
        self.assertIn("| `Q` | [Quit XeFM](xefm-action:quit) · `quit` |", md)
        self.assertIn(f"| {UNBOUND_KEYS} | [Copy the whole log", md)
        for line in md.splitlines():
            if line.startswith("| ") and "xefm-action:" in line:
                self.assertRegex(line, r" · `[a-z_.]+` \|$", line)

    def test_every_unbound_row_names_the_menu_that_reaches_it(self):
        # A row with no key and no route names a feature and withholds the one
        # way to use it.
        routeless = [line for line in self.terminal_help().splitlines()
                     if line.startswith(f"| {UNBOUND_KEYS} |")
                     and "menu)" not in line]
        self.assertEqual(routeless, [],
                         f"unbound help rows with no route: {routeless}")

    def test_menu_routes_match_the_menu_bar(self):
        md = self.terminal_help()
        self.assertIn("Copy the whole log (Edit menu)", md)
        self.assertIn("(Tools menu)", md)


if __name__ == "__main__":
    unittest.main()
