"""The screen of an AI agent session XeFM draws itself (discussion #959).

A full-window layer on a screen of its own, like a terminal session's: the
header names the agent, where it works and what it is doing; the transcript
is a ``MarkdownView`` that follows its end as the reply streams in; the
message is typed in a ``TextArea`` at the bottom. It is the same in the
desktop app and in terminal mode - nothing here needs a terminal emulator,
which is the point: in terminal mode the agent no longer takes the terminal
over, so XeFM keeps its screen and can show the agent's questions and
``xefmctl``'s confirmations.

Keys (fixed here, as a viewer's are):

- **Enter** sends; **Alt+Enter**, **Shift+Enter** or **Ctrl+J** starts a new
  line. A message sent while the agent works waits for its turn to end.
- **Escape** stops the agent while it works; otherwise goes back to the file
  manager, the session kept (the agent key or the screen switcher returns).
- **Up / Down** on the first (last) row of the message bring back earlier
  messages.
- **Page Up / Page Down** scroll the transcript; so does the wheel.
- ``/clear`` starts a new conversation; ``/exit`` ends the session.
- Typing ``/`` at the start lists the session's commands, ``@`` a file to
  mention (what is selected in the panes first, then the folder's files):
  Up/Down pick, Tab takes it, Enter takes it (and runs a command that needs
  no argument), Escape closes the list.
- **Shift+Tab** steps the permission mode: ask before tools, accept edits,
  plan.

The view owns the agent's process (:class:`xefm.agent_chat.ChatClient`) and
the conversation (:class:`xefm.agent_chat.Conversation`); the app hands it
what it cannot know - how to ask the user (a dialog on this view's screen),
how to close it or go back to the panes.
"""

from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from puikit.backend import Style, TextAttribute
from puikit.event import Event, EventType
from puikit.focus import FocusContainer
from puikit.panel import Rect
from puikit.text import elide
from puikit.widgets.base import Widget
from puikit.widgets.markdown_view import MarkdownView
from puikit.widgets.text_area import TextArea

from xefm import agent_chat as C
from xefm import surface_actions
from xefm.config import find_action_for_event
from xefm.actions import AGENT_CHAT
from xefm.terminal import (key_event, no_program_receives, qualified_binding,
                           screen_action_handlers, strip_event)
from xefm.hint_bar import click_hint, key, note, pair
from xefm.i18n import core as _tr
from xefm.log_manager import getLogger

logger = getLogger("AgentChat")

#: The context the view takes its bindings from: its own (``agent_chat.close``,
#: ``agent_chat.screens``, actions a config put there), so its keys can differ
#: from a shell's though it is a screen like a terminal's.
CONTEXT = AGENT_CHAT

_MOUSE = (EventType.MOUSE_DOWN, EventType.MOUSE_UP, EventType.MOUSE_DRAG,
          EventType.MOUSE_CLICK, EventType.MOUSE_SCROLL, EventType.MOUSE_MOVE)

def newline_key(pixel_layout: bool) -> str:
    """The new-line key to name: Shift+Enter in the desktop app; Ctrl+J in a
    terminal, which every terminal delivers - Shift+Enter needs a terminal
    that reports it apart from Enter, and Alt+Enter is Windows Terminal's
    full-screen key and needs Option sent as Meta on a Mac. (All three still
    work wherever they arrive.)"""
    return "Shift+Enter" if pixel_layout else "Ctrl+J"


#: XeFM's own commands, listed before the agent's.
def _local_commands() -> list[dict]:
    return [{"name": "clear", "description": _tr.label("agent_chat.cmd.clear")},
            {"name": "exit", "description": _tr.label("agent_chat.cmd.exit")},
            {"name": "model", "description": _tr.label("agent_chat.cmd.model"),
             "argumentHint": "<model>"}]
#: Rows the candidate list shows at once.
_MENU_ROWS = 8
#: Folders the file index for ``@`` does not walk into.
_SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__",
              ".tox", ".mypy_cache", ".pytest_cache", "dist", "build", ".idea"}
#: Files the index stops at: a mention list, not a search engine.
_INDEX_LIMIT = 20000
_SLASH_RE = re.compile(r"/([\w:.-]*)")
_MODEL_RE = re.compile(r"/model\s+(\S*)")
#: Rows of the to-do list pinned over the message field.
_TODO_ROWS = 6
_AT_RE = re.compile(r"(?:^|\s)@(\"[^\"]*|[^\s\"]*)$")


@dataclass
class _Menu:
    """The candidate list over the message field: ``/`` commands or ``@``
    files. ``start`` is where the token being completed begins."""

    kind: str
    start: int
    query: str
    #: (label, detail, text inserted, runs as is) per row.
    items: list[tuple[str, str, str, bool]] = field(default_factory=list)
    index: int = 0
    top: int = 0


def _user_actions() -> set:
    from xefm.actions import registry
    return {a.name for a in registry.actions(CONTEXT) if a.is_user and a.context == CONTEXT}


class ChatView(FocusContainer, Widget):
    """One drawn agent session's screen."""

    focusable = True
    focus_stop_when_empty = True
    #: The command palette's view of this surface (as a terminal's).
    palette_context = CONTEXT

    def __init__(self, argv: list[str], *, cwd: str, env: dict, name: str,
                 post: Callable[[Callable[[], None]], None],
                 ask: Callable[["ChatView", C.Permission], None],
                 on_close_request: Callable[["ChatView"], None],
                 on_screens_request: Callable[[], None] | None = None,
                 on_user_action: Callable[[str], bool] | None = None,
                 on_link: Callable[[str], bool] | None = None,
                 on_change: Callable[["ChatView"], None] | None = None,
                 restart_argv: Callable[[str], list[str]] | None = None,
                 on_diff: Callable[["ChatView", C.Item], None] | None = None,
                 mention_paths: Callable[[], list[str]] | None = None,
                 protocol: C.Protocol | None = None) -> None:
        #: How this agent is driven (Claude Code's way unless told).
        self.protocol = protocol or C.ClaudeProtocol()
        self.argv = list(argv)
        self.cwd = cwd
        self.env = env
        self.name = name
        self._post = post
        self._ask = ask
        self.on_close_request = on_close_request
        self.on_screens_request = on_screens_request
        self.on_user_action = on_user_action
        self.on_change = on_change
        self._restart_argv = restart_argv
        self.on_diff = on_diff
        self.mention_paths = mention_paths
        self._app_link = on_link
        self.conversation = self.protocol.conversation()
        self.client: C.ChatClient | None = None
        self.transcript = MarkdownView("", selectable=True, code_copy=True, on_link=self._link)
        self.transcript.follow_end = True
        # A relative image path in a reply means the agent's folder.
        self.transcript.base_dir = cwd
        self.input = TextArea(submit_on_enter=True, min_rows=1, max_rows=10,
                              on_submit=self._submit, on_change=self._typed,
                              placeholder=_tr.label("agent_chat.placeholder", name=name))
        self.menu: _Menu | None = None
        #: The text Escape closed the list on: it stays closed until it changes.
        self._menu_closed_on: str | None = None
        self._menu_rect = Rect(0, 0, 0, 0)
        self._menu_pitch = 1.0
        #: The folder's files (relative paths) for ``@``, walked once on a
        #: thread; None until it is done.
        self._file_index: list[str] | None = None
        self._indexing = False
        self._focused: Any = self.input
        self._source = ""
        self._dirty = True
        self._panel: Any = None
        self._transcript_rect = Rect(0, 0, 0, 0)
        self._input_rect = Rect(0, 0, 0, 0)
        self._mouse_target: Any = None
        #: Messages sent, oldest first, for Up/Down; ``_hist`` is the one shown.
        self.history: list[str] = []
        self._hist: int | None = None
        self._draft = ""
        #: Set by the screen manager while this view's screen is on.
        self.shown = False
        #: Set while it slides away; takes no input then.
        self.closing = False
        self.started_at = time.time()
        # What a terminal session's view also says, for the session list.
        self.title = ""
        self.pwd = ""
        #: Set by the app (#1019), as on a terminal session's view
        #: (:mod:`xefm.terminal`): the screen strip's clicks and the actions
        #: that move between screens.
        self.on_strip_event: Callable[[Any], bool] | None = None
        self.on_screen_action: Callable[[str], bool] | None = None
        #: Set by the app when the window's status bar shows this view's
        #: keys (:attr:`status_parts`): the view then draws no footer of its own.
        self.chrome_status = False
        self._pixel_layout = False

    # --- the session list's view of it ----------------------------------------

    @property
    def running(self) -> bool:
        return self.client is not None and self.client.running

    @property
    def busy(self) -> bool:
        """Whether closing it would interrupt the agent mid-turn."""
        return self.running and self.conversation.busy

    @property
    def exit_code(self) -> int | None:
        return self.client.exit_code if self.client is not None else None

    @property
    def chat_state(self) -> str:
        return self.conversation.state

    @property
    def status_parts(self) -> list:
        """The keys for what can be done now, as :class:`~xefm.hint_bar.Hint`
        parts - for the window's status bar, or the view's own footer where
        that is not shown. Each part's click runs what its key does (#1019
        hand check); a part that only says something is a note."""
        state = self.conversation.state
        newline = newline_key(self._pixel_layout)

        def typed(text: str):
            def run() -> None:
                self.input.insert_text(text)
                self._typed(self.input.text)
            return run

        def send() -> None:
            self._submit(self.input.text)

        # Each with its button's icon on a touch device: most of these keys
        # (a modifier, a letter) have none of their own.
        if state == C.STARTING:
            # Run as the keys are: pressed (a key with no run of its own).
            return [key("Enter", _tr.label("hint.agent_chat_view.send"), icon="send"),
                    key(newline, _tr.label("hint.agent_chat_view.new_line"), icon="subdirectory_arrow_left")]
        if state == C.WORKING:
            return [key("Esc", _tr.label("hint.agent_chat_view.stop"), self.interrupt, icon="stop"),
                    key("Enter", _tr.label("hint.agent_chat_view.send_next"), send, icon="send"),
                    pair("PgUp", "PgDn", _tr.label("hint.agent_chat_view.scroll"), ("expand_less", "expand_more"))]
        if state == C.ASKING:
            return [note(_tr.label("hint.agent_chat_view.answer_the_question")),
                    key("Esc", _tr.label("hint.agent_chat_view.stop"), self.interrupt, icon="stop")]
        if state == C.EXITED:
            return [key("Enter", _tr.label("hint.agent_chat_view.start_again"), send, icon="replay"),
                    key("/exit", _tr.label("hint.agent_chat_view.close"), lambda: self.on_close_request(self),
                        icon="close")]
        return [key("Enter", _tr.label("hint.agent_chat_view.send"), send, icon="send"),
                key(newline, _tr.label("hint.agent_chat_view.new_line"), typed("\n"), icon="subdirectory_arrow_left"),
                key("/", _tr.label("hint.agent_chat_view.commands"), typed("/"), icon="terminal"),
                key("@", _tr.label("hint.agent_chat_view.files"), typed("@"), icon="attach_file"),
                key("Shift+Tab", _tr.label("hint.agent_chat_view.mode"), self.cycle_mode, icon="cached"),
                key("↑", _tr.label("hint.agent_chat_view.earlier_message"), lambda: self._recall(-1), icon="history")]

    # --- the process ------------------------------------------------------------

    def start(self, panel: Any = None, argv: list[str] | None = None) -> bool:
        """Start the agent; False (with the reason in the transcript) when it
        cannot."""
        if panel is not None:
            self._panel = panel
        if self.running:
            return True
        self.conversation.state = C.STARTING
        box: dict = {}
        client = self.protocol.client(
            argv or self.argv, self.conversation, cwd=self.cwd, env=self.env, post=self._post,
            on_message=lambda msg: self._message(box["c"], msg),
            on_exit=lambda code, err: self._exited(box["c"], code, err))
        box["c"] = client
        try:
            client.start()
        except OSError as e:
            logger.error(f"Could not start {self.name}: {e}")
            self.conversation.exited(None, "")
            self.conversation.add_notice(f"Could not start {self.name}: {e}", error=True)
            self._changed()
            return False
        self.client = client
        logger.info(f"Started {self.name} (drawn) in {self.cwd}")
        self._changed()
        return True

    def close(self) -> None:
        """End the agent's process (the session is closing)."""
        client, self.client = self.client, None
        if client is not None:
            client.close()

    def _restart(self, *, resume: bool) -> bool:
        """A new process: the same conversation (``--resume``) after the old
        one ended, or a new one (``/clear``)."""
        old = self.client
        self.client = None
        if old is not None:
            old.close()
        return self.protocol.restart(self, resume=resume)

    def new_conversation(self) -> None:
        """Forget the conversation shown (``/clear``)."""
        self.conversation = self.protocol.conversation()
        self._source = ""
        self.transcript.set_source("")

    def _message(self, client: C.ChatClient, msg: dict) -> None:
        if client is not self.client:
            return  # a process replaced or closed on purpose
        result = self.protocol.handle(self, msg)
        if isinstance(result, C.Permission):
            self._ask(self, result)
        self._changed()

    def _exited(self, client: C.ChatClient, code: int | None, err: str) -> None:
        if client is not self.client:
            return  # a process replaced or closed on purpose
        self.conversation.exited(code, err)
        logger.info(f"{self.name} exited with code {code}")
        self._changed()

    def answer(self, perm: C.Permission, response: dict) -> None:
        """Send the user's answer to ``perm`` back to the agent."""
        if self.client is not None:
            self.client.respond(perm.request_id, response)
        self.conversation.answered(perm, response.get("behavior") == "allow",
                                   response.get("updatedInput"))
        self._changed()

    def send(self, text: str) -> bool:
        """Send ``text`` as the user's message (starting the agent again
        first when it had ended)."""
        if not self.running and not self._restart(resume=True):
            return False
        if self.client is None or not self.client.send(text):
            self.conversation.add_notice(_tr.message("agent_chat.unreachable"), error=True)
            self._changed()
            return False
        self.conversation.add_user(text)
        self._changed()
        return True

    def interrupt(self) -> None:
        if self.client is not None and self.conversation.busy:
            self.client.interrupt()
            self.conversation.add_notice(_tr.label("agent_chat.stopping"))
            self._changed()

    def _changed(self) -> None:
        self._dirty = True
        if self.on_change is not None:
            self.on_change(self)
        if self._panel is not None:
            self._panel.render()

    # --- the permission mode ---------------------------------------------------------

    def set_mode(self, mode: str) -> None:
        """Ask the agent for permission mode ``mode`` (one of the
        conversation's ``modes``)."""
        if self.client is None or not self.running:
            return
        self.protocol.set_mode(self, mode)
        self._changed()

    def approve_plan(self, perm: C.Permission, mode: str) -> None:
        """The user approved the plan: go on with it in ``mode``."""
        if self.client is not None:
            self.protocol.approve_plan(self, perm, mode)
            self._changed()

    def set_model(self, model: str) -> None:
        """Ask the CLI to switch to ``model`` (a ``models`` value, or a name
        it knows); the header shows it once the CLI agrees."""
        conv = self.conversation
        if self.client is None or not self.running:
            conv.add_notice("Start the agent first (Enter) to switch the model", error=True)
            self._changed()
            return
        self.protocol.set_model(self, model)
        self._changed()

    def cycle_mode(self) -> None:
        """Shift+Tab: the next permission mode, as in the CLI."""
        mode = self.conversation.permission_mode
        modes = self.conversation.modes
        if not modes:
            return  # the session is not open yet, or it has none
        nxt = modes[(modes.index(mode) + 1) % len(modes)] if mode in modes else modes[0]
        self.set_mode(nxt)

    # --- the transcript's own links ---------------------------------------------

    def _link(self, href: str) -> bool:
        if not href.startswith(C.LINK_SCHEME):
            return bool(self._app_link(href)) if self._app_link is not None else False
        what, _, num = href[len(C.LINK_SCHEME):].partition("/")
        items = self.conversation.items
        try:
            item = items[int(num)]
        except (ValueError, IndexError):
            return True
        if what in ("expand", "collapse"):
            item.expanded = what == "expand"
            self._changed()
        elif what == "diff" and self.on_diff is not None:
            self.on_diff(self, item)
        return True

    # --- the candidate list (/ commands, @ files) --------------------------------

    def _typed(self, _text: str) -> None:
        self._update_menu()

    def _update_menu(self) -> None:
        text, cur = self.input.text, self.input.cursor
        if self._menu_closed_on is not None:
            if text == self._menu_closed_on:
                self.menu = None
                return
            self._menu_closed_on = None
        before = text[:cur]
        menu = None
        m = _MODEL_RE.fullmatch(before)
        if m and "\n" not in text and self.conversation.models:
            menu = _Menu("model", 0, m.group(1), self._model_items(m.group(1)))
        elif (m := _SLASH_RE.fullmatch(before)) and "\n" not in text:
            menu = _Menu("/", 0, m.group(1), self._command_items(m.group(1)))
        else:
            m = _AT_RE.search(before)
            if m:
                start = m.start(1) - 1
                menu = _Menu("@", start, m.group(1), self._file_items(m.group(1)))
        if menu is None or not menu.items:
            self.menu = None
            return
        old = self.menu
        if old is not None and old.kind == menu.kind and old.start == menu.start:
            menu.index = min(old.index, len(menu.items) - 1)
            menu.top = min(old.top, menu.index)
        self.menu = menu

    def _command_items(self, query: str) -> list[tuple[str, str, str, bool]]:
        q = query.lower()
        seen, first, then = set(), [], []
        conv = self.conversation
        local = [c for c in _local_commands()
                 if c["name"] != "model" or self.protocol.can_set_model(conv)]
        for cmd in local + self.protocol.local_commands(conv) + list(conv.commands):
            name = str(cmd.get("name") or "")
            if not name or name in seen:
                continue
            seen.add(name)
            hint = str(cmd.get("argumentHint") or "")
            desc = str(cmd.get("description") or "")
            row = (f"/{name}" + (f" {hint}" if hint else ""), desc, f"/{name} ", not hint)
            low = name.lower()
            if low.startswith(q):
                first.append(row)
            elif q and q in low:
                then.append(row)
        return (first + then)[:200]

    def _model_items(self, query: str) -> list[tuple[str, str, str, bool]]:
        q = query.lower()
        rows = []
        for model in self.conversation.models:
            value = model["value"]
            label = str(model.get("displayName") or value)
            if q and q not in value.lower() and q not in label.lower():
                continue
            rows.append((label, str(model.get("description") or ""), f"/model {value}", True))
        return rows

    def _file_items(self, query: str) -> list[tuple[str, str, str, bool]]:
        q = query.lstrip('"')
        rows: list[tuple[str, str, str, bool]] = []
        seen: set[str] = set()

        def add(rel: str, detail: str, is_dir: bool) -> None:
            if rel in seen:
                return
            seen.add(rel)
            shown = rel + ("/" if is_dir and not rel.endswith("/") else "")
            token = f'@"{shown}"' if " " in shown else f"@{shown}"
            rows.append((shown, detail, token + ("" if is_dir else " "), False))

        # What the user has picked in the panes comes first.
        for path in (self.mention_paths() if self.mention_paths is not None else []):
            rel = self._rel(path)
            if q.lower() in rel.lower():
                add(rel, "in XeFM", os.path.isdir(path))
        # The folder named so far, listed.
        head, _, tail = q.rpartition("/")
        folder = os.path.join(self.cwd, os.path.expanduser(head)) if head else self.cwd
        try:
            names = sorted(os.listdir(folder), key=str.lower)
        except OSError:
            names = []
        for name in names:
            if not name.lower().startswith(tail.lower()):
                continue
            if name.startswith(".") and not tail.startswith("."):
                continue
            full = os.path.join(folder, name)
            add((head + "/" if head else "") + name, "", os.path.isdir(full))
            if len(rows) > 100:
                break
        # Deeper files by name, from the index (walked once, on a thread).
        if q and "/" not in q:
            index = self._file_index
            if index is None:
                self._start_index()
            else:
                low = q.lower()
                hits = [r for r in index if low in os.path.basename(r).lower()]
                hits.sort(key=lambda r: (not os.path.basename(r).lower().startswith(low),
                                         r.count("/"), r.lower()))
                for rel in hits[:50]:
                    add(rel, os.path.dirname(rel), False)
        return rows

    def _rel(self, path: str) -> str:
        try:
            rel = os.path.relpath(path, self.cwd)
        except ValueError:
            return path  # another drive
        return path if rel.startswith("..") else rel.replace(os.sep, "/")

    def _start_index(self) -> None:
        if self._indexing:
            return
        self._indexing = True
        root = self.cwd

        def walk() -> None:
            found: list[str] = []
            try:
                for top, dirs, files in os.walk(root):
                    dirs[:] = sorted(d for d in dirs
                                     if d not in _SKIP_DIRS and not d.startswith("."))
                    rel_top = os.path.relpath(top, root)
                    for name in files:
                        found.append(name if rel_top == "." else
                                     os.path.join(rel_top, name).replace(os.sep, "/"))
                    if len(found) >= _INDEX_LIMIT:
                        break
            except OSError as e:
                logger.warning(f"Could not list {root} for @ mentions: {e}")
            self._post(lambda: self._index_ready(found))

        threading.Thread(target=walk, name="AgentFileIndex", daemon=True).start()

    def _index_ready(self, found: list[str]) -> None:
        self._file_index = found
        if self.menu is not None and self.menu.kind == "@":
            self._update_menu()
            if self._panel is not None:
                self._panel.render()

    def _menu_move(self, step: int) -> None:
        menu = self.menu
        menu.index = (menu.index + step) % len(menu.items)
        if menu.index < menu.top:
            menu.top = menu.index
        elif menu.index >= menu.top + _MENU_ROWS:
            menu.top = menu.index - _MENU_ROWS + 1

    def _menu_take(self, *, run: bool) -> None:
        """Put the picked row in the message; ``run`` (Enter) sends a command
        that takes no argument at once."""
        menu = self.menu
        _label, _detail, insert, plain = menu.items[menu.index]
        text, cur = self.input.text, self.input.cursor
        new = text[:menu.start] + insert + text[cur:]
        self.input.set_text(new)
        self.input.cursor = menu.start + len(insert)
        self.menu = None
        if run and menu.kind in ("/", "model") and plain:
            self._submit(new)
            return
        self._update_menu()  # a folder taken lists what is in it

    def _menu_key(self, event: Event) -> bool:
        """A key while the list is open; True when the list took it."""
        key, mods = event.key, event.modifiers or frozenset()
        if mods - {"shift"}:
            return False
        if key in ("up", "down"):
            self._menu_move(-1 if key == "up" else 1)
            return True
        if (key == "tab" or event.means("enter")) and not mods:
            self._menu_take(run=event.means("enter"))
            return True
        if event.means("escape"):
            self.menu = None
            self._menu_closed_on = self.input.text
            return True
        return False

    def _draw_menu(self, ctx, x: float, bottom: float, w: float, theme) -> None:
        menu = self.menu
        rows = menu.items[menu.top:menu.top + _MENU_ROWS]
        pitch = 1.3 if ctx.vector_shapes else 1.0
        pad = 0.3 if ctx.vector_shapes else 0.0
        h = len(rows) * pitch + 2 * pad + (0.0 if ctx.vector_shapes else 2.0)
        y = max(0.0, bottom - h)
        bg = theme.popup_bg if theme is not None else (37, 37, 38)
        border = theme.popup_border if theme is not None else (84, 84, 92)
        if ctx.vector_shapes:
            ctx.round_rect(x, y, w, h, Style(bg=bg, fg=border), radius=6.0,
                           hints={"fill": True, "shadow": True})
            ry = y + pad
        else:
            ctx.draw_box(x, y, w, h, Style(bg=bg, fg=border), hints={"fill": True})
            ry = y + 1.0
        self._menu_rect = Rect(x, ry, w, len(rows) * pitch)
        self._menu_pitch = pitch
        line_h = ctx.line_height()
        text_fg = theme.text if theme is not None else None
        muted = theme.muted_text if theme is not None else None
        sel_bg = theme.selection_active_bg if theme is not None else (10, 105, 178)
        inner = w - 4.0
        for i, (label, detail, _ins, _plain) in enumerate(rows):
            row_y = ry + i * pitch
            ty = row_y + (pitch - line_h) / 2.0
            row_bg = bg
            if menu.top + i == menu.index:
                row_bg = sel_bg
                ctx.round_rect(x + 1.0, row_y, w - 2.0, pitch, Style(bg=sel_bg),
                               radius=4.0, hints={"fill": True})
            label_style = Style(fg=text_fg, bg=row_bg, attr=TextAttribute.BOLD)
            label = elide(label, inner * 0.6, where="end",
                          measure=lambda t: ctx.measure_text(t, label_style))
            ctx.draw_text(x + 2.0, ty, label, label_style)
            if detail:
                lx = x + 2.0 + ctx.measure_text(label + "   ", label_style)
                room = x + w - 2.0 - lx
                if room > 2:
                    ctx.draw_text(lx, ty, elide(" ".join(detail.split()), room, where="end",
                                                measure=ctx.measure_text),
                                  Style(fg=muted, bg=row_bg))
        if len(menu.items) > _MENU_ROWS and not ctx.vector_shapes:
            # Where the list is, on its top border (a grid has the row).
            more = f" {menu.index + 1}/{len(menu.items)} "
            ctx.draw_text(x + w - 2.0 - ctx.measure_text(more), y, more,
                          Style(fg=muted, bg=bg))

    # --- typing -------------------------------------------------------------------

    def _submit(self, text: str) -> None:
        self.menu = None
        stripped = text.strip()
        if not stripped:
            if not self.running and self.conversation.state == C.EXITED:
                self._restart(resume=True)
            return
        if stripped in ("/exit", "/quit"):
            self.input.set_text("")
            self.on_close_request(self)
            return
        if stripped == "/clear":
            self.input.set_text("")
            self._restart(resume=False)
            return
        m = re.fullmatch(r"/model\s+(\S+)", stripped)
        if m and self.protocol.can_set_model(self.conversation):
            self.input.set_text("")
            self.set_model(m.group(1))
            return
        if self.protocol.command(self, stripped):
            self.input.set_text("")
            self._changed()
            return
        if self.send(text.rstrip()):
            if not self.history or self.history[-1] != text.rstrip():
                self.history.append(text.rstrip())
            self._hist = None
            self.input.set_text("")

    def _recall(self, step: int) -> bool:
        """Up/Down on the message's edge: an earlier (later) sent message."""
        if not self.history:
            return False
        if self._hist is None:
            if step > 0:
                return False
            self._draft = self.input.text
            self._hist = len(self.history)
        pos = self._hist + step
        if pos < 0:
            return True
        if pos >= len(self.history):
            self._hist = None
            self.input.set_text(self._draft)
            return True
        self._hist = pos
        self.input.set_text(self.history[pos])
        return True

    # --- actions ------------------------------------------------------------------

    def _actions(self) -> dict:
        table = {f"{CONTEXT}.close": lambda: self.on_close_request(self)}
        if self.on_screens_request is not None:
            table[f"{CONTEXT}.screens"] = self.on_screens_request
        table.update(screen_action_handlers(self.on_screen_action, CONTEXT))
        table.update(surface_actions.handlers())
        return table

    def palette_actions(self) -> set:
        return set(self._actions()) | set(_user_actions())

    def run_action(self, name: str) -> bool:
        handler = self._actions().get(name)
        if handler is not None:
            handler()
            return True
        if self.on_user_action is not None and name in _user_actions():
            return bool(self.on_user_action(name))
        return False

    def takes_key(self, expr: str, action: str) -> bool:
        """Whether the key ``expr`` bound to ``action`` works here, rather
        than typing into the message (:meth:`_takes`): the command palette
        shows only those."""
        event = key_event(expr)
        return event is not None and self._takes(event, action)

    @staticmethod
    def _takes(event: Event, action: str) -> bool:
        """Whether a binding beats typing: one made for this context - an
        ``agent_chat.*`` action, a config's or extension's action here, a
        context-qualified ``'agent_chat.<action>'`` entry - or a chord a text
        field never types (Command, Ctrl+Shift, Ctrl+Tab - as a terminal takes
        them: :func:`~xefm.terminal.no_program_receives`)."""
        if action.startswith(CONTEXT + ".") or action in _user_actions():
            return True
        if qualified_binding(CONTEXT, event, action):
            return True
        return no_program_receives(event)

    # --- focus ------------------------------------------------------------------

    def focus_children(self) -> list[Any]:
        return [self.input]

    # --- drawing ----------------------------------------------------------------

    def draw(self, ctx) -> None:
        from xefm.text_viewer import _content_bg, _header_bg, draw_status_bar, footer_height, viewer_pad
        self._panel = ctx.panel
        theme = ctx.theme
        wu, hu = ctx.size_units
        pad_x, pad_y = viewer_pad(ctx)
        # A margin of about 5% on each side, so a wide window does not run
        # the conversation edge to edge (whole cells on a grid).
        margin = wu * 0.05
        pad_x = max(pad_x, margin if ctx.pixel_layout else float(round(margin)))
        bg = _content_bg(theme)
        if not ctx.wallpaper:
            ctx.fill_rect(0, 0, wu, hu, Style(bg=bg))
        text_fg = theme.text if theme is not None else (212, 212, 212)
        muted = theme.muted_text if theme is not None else (150, 150, 150)
        accent = theme.accent if theme is not None else (0, 122, 204)
        iw = max(4.0, wu - 2 * pad_x)

        # Header: who, where, and what it is doing - its one inset split above
        # and below the line (padded on top only, it sat low, #1019 hand check).
        head_h = 1.0 + pad_y
        text_y = pad_y / 2
        header_bg = _header_bg(theme)
        ctx.fill_rect(0, 0, wu, head_h, Style(bg=header_bg))
        conv = self.conversation
        mode = conv.mode_labels.get(conv.permission_mode, conv.permission_mode)
        context, sandbox = conv.context_label(), conv.sandbox_label()
        right = (f"{mode} · " if mode else "") + conv.state + \
            (f" · {sandbox}" if sandbox else "") + \
            (f" · {conv.model}" if conv.model else "") + \
            (f" · {context}" if context else "") + " "
        right_w = ctx.measure_text(right)
        title = f" {self.name}  {_short(self.cwd)}"
        # Measured in the bold it is drawn in: bold is wider, and elided by
        # the regular widths the title ran into the state on the right.
        title_style = Style(fg=accent, bg=header_bg, attr=TextAttribute.BOLD)
        ctx.draw_text(pad_x, text_y,
                      elide(title, max(1.0, iw - right_w - 1), where="end",
                            measure=lambda t: ctx.measure_text(t, title_style)),
                      title_style)
        state_fg = accent if conv.busy else muted
        ctx.draw_text(max(pad_x, wu - pad_x - right_w), text_y, right,
                      Style(fg=state_fg, bg=header_bg))

        # Footer: the keys for what can be done now - in the window's status
        # bar when it shows them (a session's screen, #1019), else here.
        self._pixel_layout = bool(ctx.pixel_layout)
        self._hint_hits = []
        if self.chrome_status:
            fy = hu - pad_y
        else:
            fy = hu - footer_height(ctx) - pad_y
            self._hint_hits = draw_status_bar(ctx, fy, self.status_parts, pad_x=pad_x + 1,
                                              bottom_pad=pad_y, owner=self)

        # The message field, as tall as what is typed (up to its max).
        lc = ctx.layout_context()
        in_w = max(4.0, iw - 2)
        in_h = self.input.measure(lc, "y", in_w).preferred
        # A gap under it: half a line where the backend draws sub-cell. On a
        # grid a row above and one below, each half in the field (half-block
        # glyphs), so its text gets half a cell of room as a field does on a
        # vector backend and it does not run into the status bar (#1019 hand
        # check).
        band = 0.0 if ctx.pixel_layout else 1.0
        in_y = fy - in_h - (0.5 if ctx.pixel_layout else band)
        self._input_rect = Rect(pad_x + 1, in_y, in_w, in_h)
        # A line above it while the agent works or asks.
        status = ""
        if conv.state == C.WORKING:
            status = "● Working…" + (f"  ({conv.pending_turns - 1} message(s) waiting)"
                                     if conv.pending_turns > 1 else "")
        elif conv.state == C.ASKING:
            status = "● Waiting for your answer"
        elif conv.state == C.STARTING:
            status = _tr.label("agent_chat.starting")
        top_of_input = in_y - band
        todos = conv.todos()
        if todos:
            top_of_input = self._draw_todos(ctx, todos, pad_x + 1, top_of_input, in_w, theme, bg)
        if status:
            top_of_input -= 1.0
            ctx.draw_text(pad_x + 1, top_of_input, elide(status, in_w, where="end",
                                                         measure=ctx.measure_text),
                          Style(fg=accent if conv.busy else muted, bg=bg))

        # The transcript fills the rest.
        if self._dirty:
            self._dirty = False
            source = C.to_markdown(conv.items) if conv.items else _welcome(self.name)
            if source != self._source:
                self._source = source
                self.transcript.update_source(source)
        self.transcript.style = Style(fg=text_fg, bg=bg)
        ty = head_h + (0.5 if ctx.pixel_layout else 0.0)
        th = max(1.0, top_of_input - ty - (0.5 if ctx.pixel_layout else 0.0))
        # The transcript spans the window; the margin is its padding, so the
        # scrollbar sits at the edge, outside the reading column.
        self.transcript.pad_x = pad_x + 1
        self._transcript_rect = Rect(0.0, ty, wu, th)
        r = self._transcript_rect
        ctx.draw_child(self.transcript, r.x, r.y, r.w, r.h,
                       hints={"focused": False, "bg": bg})
        r = self._input_rect
        ctx.draw_child(self.input, r.x, r.y, r.w, r.h,
                       hints={"focused": not self.closing})
        if band:
            field_bg = theme.control_bg if theme is not None else bg
            cells = "▀" * int(round(r.w))
            ctx.draw_text(r.x, r.y - band, cells.replace("▀", "▄"),
                          Style(fg=field_bg, bg=bg), ink=False)
            ctx.draw_text(r.x, r.y + r.h, cells, Style(fg=field_bg, bg=bg), ink=False)
        if self.menu is not None:
            self._draw_menu(ctx, r.x, r.y - (0.2 if ctx.pixel_layout else 0.0), r.w, theme)
        else:
            self._menu_rect = Rect(0, 0, 0, 0)

    def _draw_todos(self, ctx, todos: list[dict], x: float, bottom: float, w: float,
                    theme, bg) -> float:
        """The agent's to-do list, pinned over the message field while
        something on it is left to do: the one in progress and those after
        it, the finished ones counted. Returns the top it took."""
        text_fg = theme.text if theme is not None else (212, 212, 212)
        muted = theme.muted_text if theme is not None else (150, 150, 150)
        accent = theme.accent if theme is not None else (0, 122, 204)
        done = sum(1 for t in todos if t.get("status") == "completed")
        first = next((i for i, t in enumerate(todos) if t.get("status") != "completed"), 0)
        shown = todos[first:first + _TODO_ROWS]
        rows: list[tuple[str, tuple]] = [(f"To do · {done}/{len(todos)} done", muted)]
        for todo in shown:
            status = todo.get("status")
            if status == "in_progress":
                rows.append(("▸ " + str(todo.get("activeForm") or todo.get("content") or ""),
                             accent))
            elif status == "completed":
                rows.append(("✓ " + str(todo.get("content") or ""), muted))
            else:
                rows.append(("○ " + str(todo.get("content") or ""), text_fg))
        left = len(todos) - first - len(shown)
        if left > 0:
            rows.append((f"… {left} more", muted))
        vector = ctx.vector_shapes
        pad = 0.3 if vector else 0.0
        h = len(rows) + 2 * pad
        y = bottom - h - (0.4 if ctx.pixel_layout else 0.0)
        panel_bg = theme.button_secondary_bg if theme is not None and vector else bg
        if vector:
            ctx.round_rect(x, y, w, h, Style(bg=panel_bg), radius=6.0, hints={"fill": True})
        ty = y + pad
        for text, fg in rows:
            ctx.draw_text(x + (1.0 if vector else 0.0), ty,
                          elide(text, max(1.0, w - 2.0), where="end", measure=ctx.measure_text),
                          Style(fg=fg, bg=panel_bg))
            ty += 1.0
        return y

    # --- events -----------------------------------------------------------------

    #: The keys its own footer names, as drawn: a click on one presses it
    #: (:mod:`xefm.hint_bar`).
    _hint_hits: list = []

    def handle_event(self, event: Event) -> bool:
        if self.closing:
            return True
        if strip_event(self, event):
            return True
        if click_hint(self, self._hint_hits, event):
            return True
        if event.type is EventType.KEY:
            self._key(event)
            return True
        if event.type is EventType.IME_COMPOSITION:
            self.input.handle_event(event)
            return True
        if event.type in _MOUSE:
            self._mouse(event)
            return True
        return True  # a screen: nothing reaches the panes underneath

    def _key(self, event: Event) -> None:
        mods = event.modifiers or frozenset()
        key = event.key
        if self.menu is not None and self._menu_key(event):
            return
        if key == "tab" and mods == {"shift"}:
            self.cycle_mode()
            return
        if key == "d" and mods == {"ctrl"} and not self.input.text and self.menu is None:
            # A shell's end of input: Ctrl-D on an empty message closes the
            # session (#1019), a key every terminal delivers.
            self.on_close_request(self)
            return
        action = find_action_for_event(event, context=CONTEXT)
        if action is not None and self._takes(event, action) and self.run_action(action):
            return
        if event.means("escape") and not mods:
            # Stops the agent, or drops a selection - and no more: the
            # conversation is one of the window's tabs (#1019), which Esc
            # does not leave, as it leaves no shell's.
            if self.conversation.busy:
                self.interrupt()
            elif self.transcript.selection_text():
                self.transcript.clear_selection()
            return
        if key in ("pageup", "pagedown") and not mods & {"shift"}:
            page = max(1.0, self._transcript_rect.h - 1.0)
            self.transcript.scroll_by(-page if key == "pageup" else page)
            return
        if key == "c" and mods & {"ctrl", "cmd"} and not self.input.selection_text \
                and self.transcript.selection_text():
            self.transcript.handle_event(event)
            return
        if self.input.handle_event(event):
            if key not in ("up", "down"):
                self._hist = None
            if key in ("left", "right", "home", "end") or self.menu is not None:
                self._update_menu()  # the caret moved off (or onto) a token
            return
        if key in ("up", "down") and not mods:
            self._recall(-1 if key == "up" else 1)

    def _mouse(self, event: Event) -> None:
        r = self._menu_rect
        if self.menu is not None and event.x is not None and event.y is not None \
                and r.contains(event.x, event.y):
            if event.type is EventType.MOUSE_CLICK:
                row = int((event.y - r.y) / self._menu_pitch)
                if 0 <= row < _MENU_ROWS and self.menu.top + row < len(self.menu.items):
                    self.menu.index = self.menu.top + row
                    self._menu_take(run=False)
            return
        target = None
        if event.type in (EventType.MOUSE_DRAG, EventType.MOUSE_UP) and self._mouse_target:
            target = self._mouse_target
        elif event.x is not None and event.y is not None:
            for widget, rect in ((self.transcript, self._transcript_rect),
                                 (self.input, self._input_rect)):
                if rect.contains(event.x, event.y):
                    target = (widget, rect)
                    break
        if target is None:
            return
        widget, rect = target
        if event.type is EventType.MOUSE_DOWN:
            self._mouse_target = target
        elif event.type is EventType.MOUSE_UP:
            self._mouse_target = None
        widget.handle_event(event.translated(-rect.x, -rect.y))


def _short(path: str) -> str:
    from xefm.terminal_sessions import _short as short
    return short(path)


def _welcome(name: str) -> str:
    # What the user can do, not how XeFM runs the agent (#1019 hand check).
    return (f"_Type a request to {name} below and press Enter. XeFM asks you "
            "before the agent runs a tool that needs permission._\n")
