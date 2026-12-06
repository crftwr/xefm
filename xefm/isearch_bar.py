"""ISearchBar — the incremental-search input, rendered *in* the pane footer.

Unlike the other prompts (which are centered modals), isearch has to sit exactly
on the active pane's footer bar — same slot, same size — while the file list
above it stays fully visible and its cursor keeps moving as you type. So the
controller pushes this widget as a thin overlay layer positioned at the footer's
captured rect (see ``XeFMApp.enter_isearch``).

Being the top layer makes it the focus root, which is what lets its ``TextEdit``
engage the IME and blink a caret — a plain in-footer draw could do neither.

Layout is one row: a bold prompt on the left and the editable pattern field
stretched across the rest. ``isearch.prev_match`` / ``isearch.next_match`` walk
the match set, ``isearch.toggle_select_up`` / ``isearch.toggle_select_down`` walk
it marking as they go, ``isearch.select_matches`` marks the whole set at once,
``isearch.accept`` stops at the current match, and ``isearch.cancel`` (or a click
outside) cancels. The controller owns what those outcomes mean and passes them in
as callbacks.

Those keys are named actions in the ``isearch`` context (``xefm.actions``), so a
config can rebind them — but this is the one surface whose keys compete with
*typing*, which makes its routing different from a viewer's:

1. **Text wins.** A printable key the field would insert goes straight there and
   the keymap never sees it. That is what keeps ``Q``, ``?`` and SPACE typeable
   into a pattern while ``quit``, ``help`` and ``toggle_select_down`` own them a
   row above. Chords holding Ctrl/Cmd are excluded first, in the same order
   ``TextEdit`` itself uses, so ``Cmd+A`` stays a command and never types "a".
2. **Only what the bar owns runs.** The lookup resolves in a context that
   inherits the ``common`` actions, and ``quit`` firing from under an open search
   prompt is not wanted; the bar tries its own action names and nothing else.
3. **Everything else is the field's.** Left/Right/Home/End, Backspace, Delete
   and the clipboard chords fall through untouched.

A keystroke the field accepted can still be *taken back*: the owner answers
``on_change`` by calling :meth:`ISearchBar.reject_edit`, and the pattern rolls
back to the last one it accepted. That is how the file pane refuses a character
that would leave the search with no candidate at all (issue #370) — see
``XeFMApp._isearch_recompute``.
"""

from __future__ import annotations

from typing import Callable

from puikit.backend import Style, TextAttribute
from puikit.event import Event, EventType
from puikit.focus import FocusContainer, focus_on_click
from puikit.panel import Rect
from puikit.widgets._input import typed_char
from puikit.widgets.base import Widget
from puikit.widgets.text_edit import TextEdit

from xefm.actions import ISEARCH
from xefm.config import is_action_for_event

#: The keys a quick-search bar keeps for its field; any other key it does not
#: own passes through to the file list (``ISearchBar.on_passthrough``).
_EDIT_KEYS = frozenset({"backspace", "delete"})

# Context rows kept visible above and below the match a search jumps to.
SEARCH_SCROLL_MARGIN = 3


def match_scroll_top(top: float, row: int, view_h: int,
                     margin: int = SEARCH_SCROLL_MARGIN) -> float:
    """Scroll position that keeps a search match visible *with context*.

    Returns the new ``top`` for a viewer jumping to the match at display row
    ``row``: unchanged when the row already sits at least ``margin`` rows from
    both edges of the ``view_h``-row viewport (issue #321 — landing a match on
    the very first or last row hid the lines around it), otherwise the scroll
    that puts the row at the viewport's vertical center, so a far jump lands
    with equal context above and below instead of hugging an edge. The margin
    shrinks on short viewports so the row itself always stays visible. The
    caller clamps the result to its content bounds, which is also what lets
    the centering collapse at the very start and end of the document.
    PuiKit's rich viewers (Markdown / JSON / table) follow the same rule via
    ``puikit/widgets/_scroll.py``.
    """
    m = min(margin, max(0, (view_h - 1) // 2))
    t = int(top)
    if t + m <= row <= t + (view_h - 1) - m:
        return top
    return float(row - (view_h - 1) // 2)


class ISearchBar(FocusContainer, Widget):
    """One-row footer overlay: prompt + pattern field. Construct it and push it as
    a layer at the footer's rect; it owns layout, focus, and key routing, and
    reports outcomes through the callbacks."""

    focusable = True
    # Responds to keys on its own (escape, up/down) so it stays a focus stop.
    focus_stop_when_empty = True

    def __init__(
        self,
        *,
        text: str = "",
        prompt: str = "I-Search:",
        surface: str = "status",
        on_change: Callable[[str], None] | None = None,
        on_navigate: Callable[[int], None] | None = None,
        on_select: Callable[[int], None] | None = None,
        on_select_all: Callable[[], None] | None = None,
        on_submit: Callable[[], None] | None = None,
        on_cancel: Callable[[], None] | None = None,
        get_status: Callable[[], tuple[int, int]] | None = None,
        on_passthrough: Callable[[Event], None] | None = None,
        navigate_actions: tuple[str, str, str] | None = None,
    ):
        self.prompt = prompt
        self.surface = surface
        #: Live pattern edits (every keystroke), for the incremental jump. The
        #: owner may call :meth:`reject_edit` from inside it to take the edit
        #: back — the file pane does, when the new pattern matches nothing.
        self.on_change = on_change
        #: ``-1`` (Up) / ``+1`` (Down) — walk to the previous / next match.
        self.on_navigate = on_navigate
        #: ``-1`` / ``+1`` — mark the current item, then walk to the previous /
        #: next match. Left ``None`` by an owner with nothing to select (the
        #: viewers' bar), which is what leaves those keys to the field there.
        self.on_select = on_select
        #: Mark every current match at once. ``None`` for an owner with nothing
        #: to select, like ``on_select``.
        self.on_select_all = on_select_all
        #: Enter in the field: accept the current match and close.
        self.on_submit = on_submit
        #: Esc / outside click: cancel and restore the pre-search cursor.
        self.on_cancel = on_cancel
        #: Returns ``(position, total)`` for the match counter on the right edge —
        #: the 1-based index of the cursor within the matches, and the match count.
        self.get_status = get_status
        #: Quick-search mode (the Orthodox type-ahead): a key the bar does not
        #: own — anything but typing, Backspace / Delete and the bar's own
        #: actions — is handed here instead of to the field, so the owner can
        #: close the search and let the key act on the file list.
        self.on_passthrough = on_passthrough
        #: ``(context, next_action, prev_action)``: another surface's find
        #: next / previous actions whose keys walk the matches too while the
        #: bar is open — a viewer's ``search_next`` / ``search_prev``, so
        #: ``F3`` keeps stepping whether the bar is up or not (#737). Not the
        #: ``isearch`` context's own keys: the file list's bar shares those,
        #: and an Orthodox ``F3`` there has to stay "view" for the type-ahead.
        self.navigate_actions = navigate_actions

        self._panel = None
        self.edit = TextEdit(text=text, on_change=self._edit_changed,
                             on_submit=self._edit_submitted)
        self.edit.cursor = len(text)
        #: The last pattern the owner let stand — what :meth:`reject_edit`
        #: rolls back to.
        self._accepted = text
        self._focused = self.edit
        self._edit_rect = Rect(0.0, 0.0, 0.0, 0.0)
        self._size: tuple[float, float] = (0.0, 0.0)

    @property
    def pattern(self) -> str:
        return self.edit.text

    # --- focus ---------------------------------------------------------------

    def focus_children(self) -> list[object]:
        return [self.edit]

    # --- child callbacks -----------------------------------------------------

    def _edit_changed(self, text: str) -> None:
        if self.on_change is not None:
            self.on_change(text)
        # The owner may have rolled this edit back from inside on_change, so
        # what the field holds now — not ``text`` — is what stands.
        self._accepted = self.edit.text

    def _edit_submitted(self, _text: str) -> None:
        if self.on_submit is not None:
            self.on_submit()

    def reject_edit(self) -> bool:
        """Take back the edit being reported through ``on_change``: the field
        goes back to the last pattern the owner accepted, caret and all.

        Only an edit that *added* text is taken back. Refusing a character
        keeps the search on its last hit, which is the point; refusing a
        deletion would strand the user in a pattern they cannot back out of.
        Returns whether anything was rolled back, so an owner that computes
        state per keystroke can tell a refused edit (leave everything alone)
        from one it has to apply.
        """
        added = len(self.edit.text) - len(self._accepted)
        if added <= 0:
            return False
        self.edit.cursor = max(0, self.edit.cursor - added)
        self.edit.text = self._accepted
        return True

    # --- key routing ---------------------------------------------------------

    def _handlers(self) -> dict[str, Callable[[], None]]:
        """``{action name: handler}`` for the keys this bar answers, built from
        the callbacks it was given — so the viewers' bar, which has nothing to
        select, simply does not claim ``isearch.toggle_select_*``, whose keys
        then fall through to the field.

        It is also the filter that keeps the ``common`` actions every context
        inherits from firing here: ``quit`` may well resolve in the ``isearch``
        context, but it is not in this table, so the key goes to the field
        instead of tearing the application down from under an open prompt.

        Built per keystroke rather than cached in ``__init__``: the callbacks are
        public attributes, and a table frozen at construction would go stale the
        moment an owner reassigned one.
        """
        handlers: dict[str, Callable[[], None]] = {}
        if self.on_select is not None:
            handlers["isearch.toggle_select_down"] = lambda: self.on_select(1)
            handlers["isearch.toggle_select_up"] = lambda: self.on_select(-1)
        if self.on_select_all is not None:
            handlers["isearch.select_matches"] = self.on_select_all
        if self.on_navigate is not None:
            handlers["isearch.next_match"] = lambda: self.on_navigate(1)
            handlers["isearch.prev_match"] = lambda: self.on_navigate(-1)
        if self.on_submit is not None:
            handlers["isearch.accept"] = self.on_submit
        if self.on_cancel is not None:
            handlers["isearch.cancel"] = self.on_cancel
        return handlers

    # --- drawing -------------------------------------------------------------

    def draw(self, ctx) -> None:
        self._panel = ctx.panel
        self._size = ctx.size_units
        theme = ctx.theme
        wu, hu = ctx.size_units
        # The layer was pushed with a "surface" hint, so the Panel has already
        # filled the row with the status background; the prompt uses the same
        # text color the footer draws on that bar (NOT the accent — on the GUI
        # theme the status surface *is* the accent, so accent text would vanish).
        bg = theme.surface_bg(self.surface) if theme is not None else None
        fg = theme.text if theme is not None else None

        label = f"  {self.prompt}  "
        ctx.draw_text(0, 0, label, Style(bg=bg, fg=fg, attr=TextAttribute.BOLD))
        label_w = ctx.measure_text(label)

        # Match counter "position/total" pinned to the right edge (same background
        # as the footer). Always shown while searching; "0/0" reads as no matches
        # (and is what an empty pattern shows too).
        status = ""
        if self.get_status is not None:
            pos, total = self.get_status()
            status = f"{pos}/{total}"
        status_style = Style(bg=bg, fg=fg)
        status_w = ctx.measure_text(status, status_style) if status else 0.0
        right_reserve = status_w + 2.0 if status else 0.0
        if status:
            ctx.draw_text(wu - status_w - 1.0, 0, status, status_style)

        edit_x = label_w
        edit_w = max(1.0, wu - edit_x - right_reserve)
        # One row, like the prompt and the counter: a footer along a screen's
        # bottom edge is taller than its text (the edge's room under it), and
        # the field centers its text in whatever height it gets - given the
        # whole bar, the pattern sat lower than the prompt beside it.
        edit_h = min(hu, 1.0)
        self.edit.width = edit_w
        self._edit_rect = Rect(edit_x, 0.0, edit_w, edit_h)
        ctx.draw_child(self.edit, edit_x, 0, edit_w, edit_h,
                       hints={"focused": self._focused is self.edit})

    # --- events --------------------------------------------------------------

    def handle_event(self, event: Event) -> bool:
        if event.type is EventType.IME_COMPOSITION:
            # Forward IME composition (preedit) to the field so CJK input renders
            # inline; the bar is the top layer and receives every event, so it must
            # relay composition to the field itself.
            self.edit.handle_event(event)
            return True
        if event.type is EventType.KEY:
            # Text first (see the module docstring): a printable key belongs to
            # the pattern, and the keymap never gets a say over it. Ctrl/Cmd
            # chords are taken out before that test — the order TextEdit itself
            # uses — so a command chord is not mistaken for typing its letter.
            if not (event.modifiers & {"ctrl", "cmd"}) and typed_char(event) is not None:
                self.edit.handle_event(event)
                return True
            for name, handler in self._handlers().items():
                if is_action_for_event(event, name, context=ISEARCH):
                    handler()
                    return True
            if self.navigate_actions is not None and self.on_navigate is not None:
                context, next_action, prev_action = self.navigate_actions
                for name, delta in ((next_action, 1), (prev_action, -1)):
                    if is_action_for_event(event, name, context=context):
                        self.on_navigate(delta)
                        return True
            if self.on_passthrough is not None and event.key not in _EDIT_KEYS:
                self.on_passthrough(event)
                return True
            # Not one of the bar's own: editing keys (and any inherited action
            # it does not run) go to the field.
            self.edit.handle_event(event)
            return True

        if event.type in (
            EventType.MOUSE_DOWN, EventType.MOUSE_UP, EventType.MOUSE_CLICK,
            EventType.MOUSE_DRAG, EventType.MOUSE_SCROLL,
        ):
            if event.x is not None and self._edit_rect.contains(event.x, event.y):
                if event.type is EventType.MOUSE_DOWN:
                    focus_on_click(self, self.edit)
                self.edit.handle_event(
                    event.translated(-self._edit_rect.x, -self._edit_rect.y))
                return True
            # A click outside the bar entirely dismisses it (like the modals).
            if event.type is EventType.MOUSE_CLICK and event.x is not None and not (
                0 <= event.x < self._size[0] and 0 <= event.y < self._size[1]
            ):
                if self.on_cancel is not None:
                    self.on_cancel()
            return True
        return True  # modal: swallow everything else


class ViewerISearch:
    """Drives an :class:`ISearchBar` for a full-window modal viewer (text / diff).

    The viewer owns match computation and highlighting; this owns the bar's
    lifecycle — building it, pushing it as a thin overlay pinned to the viewer's
    footer row, and tearing it down on Enter / Esc — so both viewers get the main
    file manager's incremental-search UX without each re-implementing the
    plumbing (the same reason the main window's search lives in ``ISearchBar``).

    The viewer supplies five callbacks:
        recompute(pattern): fired live on every keystroke — recompute the match
            set, repaint highlights, and jump to the nearest match.
        navigate(delta):    Up (``-1``) / Down (``+1``) — walk to the prev / next
            match. (No ``select`` / ``select_all`` callbacks: a viewer has no
            selection to mark, so the bar leaves the marking actions' keys to
            the pattern field there.)
        status():           returns ``(position, total)`` for the bar's counter.
        accept():           Enter — keep the current match; clear the search chrome.
        cancel():           Esc / outside click — restore the pre-search view.
    """

    def __init__(self, *, recompute, navigate, status, accept, cancel,
                 context: str | None = None):
        self._recompute = recompute
        self._navigate = navigate
        self._status = status
        self._accept = accept
        self._cancel = cancel
        #: The viewer's action context: its ``<context>.search_next`` /
        #: ``search_prev`` keys step the matches while the bar is open too.
        self._context = context
        self.active = False
        self._bar: ISearchBar | None = None
        self._panel = None
        #: The pattern the bar last closed on, which :meth:`reopen` runs again,
        #: and the 1-based match it closed on (0: none) — the "cursor" find
        #: next steps from, since a viewer's scroll alone does not say which
        #: of the matches in view was the current one.
        self.last_pattern = ""
        self.last_position = 0

    def open(self, panel, footer_rect, z: int, text: str = "") -> None:
        """Open the search bar over ``footer_rect`` (``(x, y, w, h)`` in the
        panel's size units, e.g. the viewer's footer row), holding ``text``.
        ``footer_rect`` may be a callable returning it instead, read again
        every frame, so the bar follows the footer when the window changes
        height under it (a touch screen's keyboard coming up as it opens).
        No-op when already open or the footer hasn't been captured yet (nothing
        to anchor to)."""
        get_rect = footer_rect if callable(footer_rect) else None
        if get_rect is not None:
            footer_rect = get_rect()
        if self.active or panel is None or footer_rect is None:
            return
        self.active = True
        self._panel = panel
        navigate_actions = None
        if self._context is not None:
            navigate_actions = (self._context, f"{self._context}.search_next",
                                f"{self._context}.search_prev")
        self._bar = ISearchBar(
            text=text,
            on_change=self._recompute,
            on_navigate=self._navigate,
            on_submit=self._accept_and_close,
            on_cancel=self._cancel_and_close,
            get_status=self._status,
            navigate_actions=navigate_actions,
        )
        x, y, w, h = footer_rect
        # Pinned over the footer with the "status" surface so it reads as the
        # viewer's bottom bar; z sits above the viewer's own layer so it becomes
        # the focus root (its TextEdit engages the IME and blinks a caret).
        reflow = None
        if get_rect is not None:
            from puikit.panel import Rect

            def reflow(_sw, _sh, last=[footer_rect]):
                rect = get_rect()
                if rect is not None:
                    last[0] = rect
                return Rect(*last[0])
        panel.push_layer(self._bar, z=z,
                         hints={"surface": "status", "x": x, "y": y, "w": w, "h": h},
                         reflow=reflow)
        panel.render()

    def reopen(self, panel, footer_rect, z: int, delta: int) -> None:
        """Find next (``delta`` 1) / previous (-1) after the bar has closed:
        open it again on :attr:`last_pattern`, run that, and step from the
        match it lands on. With no pattern yet, just open it."""
        pattern = self.last_pattern
        self.open(panel, footer_rect, z, text=pattern)
        if not pattern or self._bar is None:
            return
        self._recompute(pattern)
        pos, total = self._status()
        if total:
            # Walk to the match after / before the one the bar closed on; the
            # same pattern over the same text numbers its matches the same.
            # One step at a time, as the bar's own keys do.
            start = self.last_position - 1 if self.last_position else pos - 1
            if start < 0:      # on no match: next is the first, previous the last
                target = 0 if delta > 0 else total - 1
            else:
                target = (start + delta) % total
            for _ in range(total):
                if self._status()[0] - 1 == target:
                    break
                self._navigate(1)
        panel.render()

    @property
    def pattern(self) -> str:
        return self._bar.pattern if self._bar is not None else ""

    def _teardown(self) -> None:
        if self._bar is not None and self._bar.pattern:
            self.last_pattern = self._bar.pattern
            self.last_position = self._status()[0]
        self.active = False
        panel = self._panel
        if (panel is not None and panel.has_layers
                and panel._layers[-1].widget is self._bar):
            panel.pop_layer()
        self._bar = None

    def _accept_and_close(self) -> None:
        self._teardown()
        self._accept()

    def _cancel_and_close(self) -> None:
        self._teardown()
        self._cancel()
