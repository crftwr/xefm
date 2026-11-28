"""New files from templates (**File > New from Template...**, discussion #917).

A template is any file or folder in ``~/.xefm/templates/``. Creating from one
copies it into the active pane's directory under the name the user typed, with
``{{variable}}`` placeholders expanded in the names and in the contents of text
files. A folder is copied whole, so a project skeleton is one step.

This module is the storage-agnostic part: listing the templates, the variable
table, expansion, and writing the result through :class:`xefm.path.Path` — so a
destination on SSH or S3 works the same as a local one, the expansion happening
here before anything is written. ``XeFMApp.create_from_template`` owns the
dialogs and runs :func:`materialize` on a worker.

Three rules keep a template from being damaged by the expansion:

* **Only known names expand.** ``{{date}}`` becomes the date; ``{{foo}}`` with
  no ``foo`` in the table is left exactly as written, so a Jinja or Handlebars
  file kept as a template comes out as it went in.
* **Only text expands.** A file whose bytes contain a NUL or are not UTF-8 is
  copied byte for byte. Text is decoded and re-encoded with no newline
  translation, so CRLF files and a UTF-8 BOM survive.
* **A failing variable is not fatal.** A ``TEMPLATE_VARIABLES`` function that
  raises leaves its placeholder unexpanded and is reported once.
"""

from __future__ import annotations

import datetime as _dt
import getpass
import re
import stat as _stat
from dataclasses import dataclass, field
from pathlib import Path as _StdPath
from typing import Any, Callable, Iterator, Mapping

from xefm.log_manager import getLogger

logger = getLogger("Template")

#: The folder under the config directory (``~/.xefm``) that holds templates.
DIRNAME = "templates"

#: OS clutter that is never a template, at any depth.
_IGNORED = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})

#: A sort prefix: digits and one separator, as in ``01-note.md`` (PowerToys'
#: New+ convention). Stripped from the top-level name only. A dot is not a
#: separator, so ``2024.log`` keeps its name.
_SORT_PREFIX = re.compile(r"^\d+[-_ ]")

#: ``{{name}}``, with optional spaces inside the braces.
_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")

#: What ``{{name}}`` stands for while the name is still being proposed.
PLACEHOLDER_NAME = "untitled"


def templates_dir(config_dir: Any) -> _StdPath:
    """The template folder for a config directory."""
    return _StdPath(str(config_dir)) / DIRNAME


def strip_sort_prefix(name: str) -> str:
    """``01-note.md`` -> ``note.md``. A name that is nothing but the prefix
    (``01-``) keeps it, since stripping would leave no name at all."""
    rest = _SORT_PREFIX.sub("", name, count=1)
    return rest if rest else name


@dataclass(frozen=True)
class Template:
    """One entry of the template folder."""

    path: _StdPath
    #: The name shown and proposed: the file name without its sort prefix.
    label: str
    is_dir: bool

    @property
    def display(self) -> str:
        return self.label + ("/" if self.is_dir else "")


def list_templates(directory: Any) -> list[Template]:
    """The templates in ``directory``, in the order of their file names — which
    is what a sort prefix is for. Missing or unreadable: an empty list."""
    root = _StdPath(str(directory))
    try:
        entries = sorted(root.iterdir(), key=lambda p: p.name.casefold())
    except OSError:
        return []
    result = []
    for entry in entries:
        if entry.name in _IGNORED:
            continue
        try:
            is_dir = entry.is_dir()
        except OSError:
            continue
        result.append(Template(entry, strip_sort_prefix(entry.name), is_dir))
    return result


# --------------------------------------------------------------------------- #
# Variables
# --------------------------------------------------------------------------- #

def name_stem(name: str, is_dir: bool) -> str:
    """What ``{{name}}`` expands to: the typed name without its extension —
    the whole name for a folder or a dotfile."""
    if is_dir:
        return name
    stem, dot, _ = name.rpartition(".")
    return stem if dot and stem else name


def _user_name() -> str:
    try:
        return getpass.getuser()
    except Exception:          # getpass raises various errors with no user
        return ""


def builtin_variables(*, name: str, clipboard: Callable[[], str] | str = "",
                      now: _dt.datetime | None = None) -> dict[str, Any]:
    """The variables every template can use. ``clipboard`` may be a function,
    so the clipboard is read only when a template asks for it."""
    now = now or _dt.datetime.now()
    return {
        "name": name,
        "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%M"),
        "datetime": now.strftime("%Y-%m-%d %H:%M"),
        "year": now.strftime("%Y"),
        "user": _user_name,
        "clipboard": clipboard,
    }


@dataclass
class Variables:
    """A variable table, evaluated lazily: a value that is a function is called
    the first time a placeholder needs it, and its result kept. ``problems``
    collects one message per variable that failed."""

    values: Mapping[str, Any]
    problems: list[str] = field(default_factory=list)
    _cache: dict[str, str | None] = field(default_factory=dict)

    def get(self, key: str) -> str | None:
        if key in self._cache:
            return self._cache[key]
        if key not in self.values:
            return None
        value = self.values[key]
        try:
            if callable(value):
                value = value()
            result = None if value is None else str(value)
        except Exception as exc:
            self.problems.append(f"Template variable '{key}' failed: {exc}")
            logger.warning(f"Template variable '{key}' failed: {exc}")
            result = None
        self._cache[key] = result
        return result

    def expand(self, text: str) -> str:
        """``text`` with every known placeholder replaced; unknown ones, and
        ones whose variable failed, are left as written."""
        def sub(match: re.Match) -> str:
            value = self.get(match.group(1))
            return match.group(0) if value is None else value
        return _PLACEHOLDER.sub(sub, text)


def make_variables(*, name: str, user: Mapping[str, Any] | None = None,
                   clipboard: Callable[[], str] | str = "",
                   now: _dt.datetime | None = None) -> Variables:
    """The built-ins, then ``TEMPLATE_VARIABLES`` from the config on top — a
    user entry of the same name wins, ``name`` included."""
    values = builtin_variables(name=name, clipboard=clipboard, now=now)
    if user:
        values.update({str(k): v for k, v in user.items()})
    return Variables(values)


def check_user_variables(value: Any) -> list[str]:
    """Why ``TEMPLATE_VARIABLES`` cannot be used, one message per problem."""
    if value is None:
        return []
    if not isinstance(value, dict):
        return ["TEMPLATE_VARIABLES must be a dict of name -> text or function"]
    problems = []
    for key, val in value.items():
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            problems.append(f"TEMPLATE_VARIABLES key {key!r} is not a name "
                            f"(letters, digits and _)")
        elif not (isinstance(val, str) or callable(val)):
            problems.append(f"TEMPLATE_VARIABLES['{key}'] must be text or a "
                            f"function taking no arguments")
    return problems


def proposed_name(template: Template, now: _dt.datetime | None = None) -> str:
    """The name the prompt starts with: the label, its ``{{name}}`` shown as
    ``untitled`` and the date-like variables filled in. Nothing that runs user
    code or reads the clipboard is evaluated for a mere proposal."""
    values = builtin_variables(name=PLACEHOLDER_NAME, now=now)
    values = {k: v for k, v in values.items() if isinstance(v, str)}
    return Variables(values).expand(template.label)


# --------------------------------------------------------------------------- #
# Writing
# --------------------------------------------------------------------------- #

def expand_bytes(data: bytes, variables: Variables) -> bytes:
    """A file's contents with its placeholders expanded, or the bytes unchanged
    when they are not UTF-8 text (a NUL anywhere counts as binary)."""
    if b"{{" not in data or b"\0" in data:
        return data
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return data
    return variables.expand(text).encode("utf-8")


def _walk(root: _StdPath) -> Iterator[tuple[tuple[str, ...], _StdPath, bool]]:
    """Every entry under ``root`` as ``(relative parts, path, is_dir)``,
    parents before children, in name order. Symlinks are followed."""
    stack = [((), root)]
    while stack:
        rel, here = stack.pop()
        children = sorted(here.iterdir(), key=lambda p: p.name, reverse=True)
        for child in children:
            if child.name in _IGNORED:
                continue
            parts = rel + (child.name,)
            is_dir = child.is_dir()
            if is_dir:
                stack.append((parts, child))
            yield parts, child, is_dir
    return


def _safe_component(name: str, original: str) -> str:
    """An expanded name component must still be one component: a variable
    whose value holds a separator or is empty must not move the file."""
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        return original
    return name


def materialize(template: Template, dest: Any, variables: Variables,
                checkpoint: Callable[[], None] | None = None) -> list[str]:
    """Write ``template`` as ``dest`` (an :class:`xefm.path.Path` that does not
    exist yet): the file with its contents expanded, or the folder with every
    name and text file inside expanded. Returns the problems met on the way —
    a file that could not be written is skipped, the rest still written.
    ``checkpoint`` is called between files; a cancelled task raises from it."""
    problems: list[str] = []

    def copy_file(src: _StdPath, target: Any) -> None:
        data = expand_bytes(src.read_bytes(), variables)
        target.write_bytes(data)
        try:
            mode = src.stat().st_mode
            if mode & (_stat.S_IXUSR | _stat.S_IXGRP | _stat.S_IXOTH):
                target.chmod(_stat.S_IMODE(mode))
        except (OSError, NotImplementedError, AttributeError):
            pass                       # a storage with no modes keeps its own

    if not template.is_dir:
        copy_file(template.path, dest)
        return problems + variables.problems

    dest.mkdir(parents=False, exist_ok=False)
    # Each source folder's destination, so an expanded parent name is used by
    # its children.
    placed: dict[tuple[str, ...], Any] = {(): dest}
    for parts, src, is_dir in _walk(template.path):
        if checkpoint is not None:
            checkpoint()
        parent = placed.get(parts[:-1])
        if parent is None:             # its folder failed; already reported
            continue
        name = _safe_component(variables.expand(parts[-1]), parts[-1])
        target = parent / name
        try:
            if is_dir:
                target.mkdir(parents=False, exist_ok=True)
                placed[parts] = target
            else:
                copy_file(src, target)
        except OSError as exc:
            problems.append(f"{'/'.join(parts)}: {exc}")
    return problems + variables.problems
