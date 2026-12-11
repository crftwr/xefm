"""Localization of the text XeFM and its extensions show (#882).

Text is named by an ID, and each language is a TOML catalog,
``locales/<language>.toml``, beside the code it serves - the core's in
``xefm/locales/``, an extension's beside its ``xefm-extension.toml``.
``en.toml`` is the source: it holds the English, and nothing else does. Another
language's catalog maps the same IDs to its translation::

    # en.toml                                # ja.toml
    [menu]                                   [menu]
    "file.copy_to_other_pane" = "Copy to Other Pane"
                                             "file.copy_to_other_pane" = "反対側のペインへコピー"
    [message]
    "hash.done" = "Hashed {count} files"     "hash.done" = "{count} 個のファイルのハッシュを計算しました"

The tables are the *kinds* of UI text - menu, button, title, label, action,
message, prompt - each with its own style rule (doc/dev/TRANSLATION.md). An ID
names one place the text is used (``file.copy_to_other_pane``,
``context.item.copy_to_other_pane``), not one wording, so two places that say
the same in English can say it differently in another language.

Code asks a :class:`Translator` by kind and ID::

    tr.menu("file.copy_to_other_pane")
    tr.message("hash.done", count=n)

and gets back a :class:`Text`: a ``str`` holding the translation - or the
English when the language has none - that also remembers its English
(``.english``), which a menu mnemonic reads. An ID ``en.toml`` lacks shows as
the ID itself; the checks (:func:`check_locales`, the core's test and ``xefm
ext check``) make sure none does.

Values are filled with :meth:`str.format`, by name. A translation that uses a
value its English does not provide is refused and the English shown, logged
once, so a broken catalog entry can never take a message away.

An ID outlives a change to its English, so a translation can go stale without
anything failing. :func:`stale_translations` finds those from git history: an
entry whose ``en.toml`` line was committed after its own.

What is translated is what is drawn on screen. Text written to a stream - the
CLI, the log file - stays English (CLAUDE.md, "Text written to stdout/stderr
is ASCII"), and so does everything an AI agent reads through ``xefmctl``.
"""

from __future__ import annotations

import ast
import functools
import locale
import os
import re
import string
import sys
import threading
from pathlib import Path
from typing import Iterable, NamedTuple

from xefm.log_manager import getLogger

logger = getLogger("I18n")


#: The kinds of UI text, each a table in a catalog. The order is the order
#: :func:`check_catalog` and the docs list them in.
KINDS = ("menu", "button", "title", "label", "action", "message", "prompt",
         "tip", "details")
#: The long-form kinds - the Tip of the Day and an action's help page. A
#: catalog may leave any of their entries out, and that text then shows in
#: English: every other kind is translated in full in every language, these
#: as translators get to them (#882).
PARTIAL_KINDS = ("tip", "details")

#: What each kind covers, for ``xefm ext check`` and the docs.
KIND_HELP = {
    "menu": "menu bar, submenu and context-menu items and titles",
    "button": "dialog buttons",
    "title": "dialog and window titles",
    "label": "field labels, column headers, short names",
    "action": "an action's one-line description (command palette, help)",
    "message": "status, log and notification sentences",
    "prompt": "questions a dialog asks",
}

#: The ``LANGUAGE`` setting that follows the OS.
AUTO = "auto"

#: The source language: nothing to look up.
SOURCE = "en"

#: A language tag as ``LANGUAGE`` accepts one: ``ja``, ``pt-BR``, ``zh_Hant``.
_TAG = re.compile(r"^[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,8})*$")

#: Where the core's catalogs live.
CORE_LOCALES = Path(__file__).resolve().parent / "locales"


# --------------------------------------------------------------------------- #
# The language in force
# --------------------------------------------------------------------------- #

_language = SOURCE
#: Moves on every :func:`set_language`, so each translator reloads its catalog
#: once - a reload of the config re-reads catalogs an edit may have changed.
_generation = 0
_lock = threading.Lock()


def normalize(tag: str) -> str:
    """``tag`` in the form catalogs are named by (BCP 47 case): a lowercase
    language, a titlecase script, an uppercase region, ``-`` between -
    ``pt-BR``, ``zh-Hant-TW``. Chinese gets its script when only a region
    says it (``zh-TW`` -> ``zh-Hant-TW``, ``zh-CN`` / ``zh`` -> ``zh-Hans``),
    since its catalogs are by script: a Linux ``LANG=zh_TW`` and macOS's
    ``zh-Hant-TW`` must reach the same one."""
    parts = re.split(r"[-_]", tag.strip())
    out = [parts[0].lower()]
    for part in parts[1:]:
        if len(part) == 4 and part.isalpha():
            out.append(part.title())
        elif len(part) == 2 and part.isalpha():
            out.append(part.upper())
        else:
            out.append(part)
    if out[0] == "zh" and not any(p in ("Hans", "Hant") for p in out[1:]):
        region = next((p for p in out[1:] if len(p) == 2 and p.isalpha()), "")
        out.insert(1, "Hant" if region in _TRADITIONAL_REGIONS else "Hans")
    return "-".join(out)


#: Where Chinese is written in traditional characters.
_TRADITIONAL_REGIONS = frozenset({"TW", "HK", "MO"})


def is_tag(value) -> bool:
    """Whether ``value`` is a language tag (``ja``, ``pt-BR``) - what a
    catalog is named by."""
    return isinstance(value, str) and value != AUTO and bool(_TAG.match(value))


def is_valid_setting(value) -> bool:
    """Whether ``value`` is something ``LANGUAGE`` accepts: ``"auto"`` or a
    language tag."""
    return isinstance(value, str) and (value == AUTO or bool(_TAG.match(value)))


def _from_posix(value: str | None) -> str | None:
    """A POSIX locale name (``ja_JP.UTF-8``, ``de_DE@euro``) as a tag, or
    None for an empty one and for ``C`` / ``POSIX``, which name no language."""
    if not value:
        return None
    value = value.split(":")[0].split(".")[0].split("@")[0]
    if not value or value in ("C", "POSIX"):
        return None
    return normalize(value) if _TAG.match(value) else None


def _macos_language() -> str | None:
    """The first of the user's preferred languages in System Settings, read
    through CoreFoundation - what a GUI app started from Finder has instead
    of ``LANG``."""
    import ctypes
    import ctypes.util

    path = ctypes.util.find_library("CoreFoundation")
    if not path:
        return None
    cf = ctypes.CDLL(path)
    cf.CFLocaleCopyPreferredLanguages.restype = ctypes.c_void_p
    cf.CFArrayGetCount.restype = ctypes.c_long
    cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
    cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
    cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
    cf.CFStringGetCString.restype = ctypes.c_bool
    cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p,
                                      ctypes.c_long, ctypes.c_uint32]
    cf.CFRelease.argtypes = [ctypes.c_void_p]
    languages = cf.CFLocaleCopyPreferredLanguages()
    if not languages:
        return None
    try:
        if cf.CFArrayGetCount(languages) < 1:
            return None
        first = cf.CFArrayGetValueAtIndex(languages, 0)
        buf = ctypes.create_string_buffer(64)
        if not cf.CFStringGetCString(first, buf, len(buf), 0x08000100):  # UTF-8
            return None
        tag = buf.value.decode("utf-8")
    finally:
        cf.CFRelease(languages)
    return normalize(tag) if _TAG.match(tag) else None


def _windows_language() -> str | None:
    """The Windows display language (``GetUserDefaultUILanguage``)."""
    import ctypes

    langid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
    name = locale.windows_locale.get(langid)
    return _from_posix(name)


def system_language() -> str:
    """The language the user runs the OS in, as a tag (``ja``, ``en-US``).

    The locale variables come first - a terminal user who set ``LANG`` (or
    the GNU ``LANGUAGE`` list) meant it - then the OS's own setting, which is
    all a desktop app started from Finder or the Start menu has. English when
    nothing says."""
    lang = os.environ.get("LANG")
    candidates = [os.environ.get("LC_ALL"), os.environ.get("LC_MESSAGES"), lang]
    if _from_posix(lang) or _from_posix(os.environ.get("LC_ALL")):
        # GNU LANGUAGE is honored only beside a real locale, as gettext does.
        candidates.insert(0, os.environ.get("LANGUAGE"))
    for value in candidates:
        tag = _from_posix(value)
        if tag:
            return tag
    try:
        if sys.platform == "darwin":
            tag = _macos_language()
        elif sys.platform == "win32":
            tag = _windows_language()
        else:
            tag = None
    except Exception as e:  # noqa: BLE001 - a language XeFM can live without
        logger.warning(f"Could not read the OS language ({e}); using English")
        tag = None
    return tag or SOURCE


def resolve(setting) -> str:
    """The language ``setting`` (a ``LANGUAGE`` value) stands for now."""
    if not is_valid_setting(setting) or setting == AUTO:
        return system_language()
    return normalize(setting)


def set_language(setting) -> str:
    """Put ``setting`` (a ``LANGUAGE`` value) in force for every translator,
    and return the tag it resolved to. Catalogs are read again on next use."""
    global _language, _generation
    tag = resolve(setting)
    with _lock:
        _language = tag
        _generation += 1
    logger.info(f"UI language: {tag}" + (f" (from {setting})" if setting == AUTO else ""))
    return tag


def language() -> str:
    """The language tag in force."""
    return _language


def _fallbacks(tag: str) -> list[str]:
    """The catalogs to try for ``tag``, most specific first: ``pt-BR`` then
    ``pt``. Nothing for English, the source."""
    parts = tag.split("-")
    chain = ["-".join(parts[:i]) for i in range(len(parts), 0, -1)]
    return [t for t in chain if t.lower() != SOURCE]


# --------------------------------------------------------------------------- #
# Text and catalogs
# --------------------------------------------------------------------------- #

class Text(str):
    """A string shown on screen, remembering its English (``english``) - the
    same string when the language is English or the text untranslated - and,
    for a menu item, the keyboard letter its catalog marked (``mnemonic``)."""

    english: str
    mnemonic: str | None
    ident: str | None

    def __new__(cls, shown: str, english: str, mnemonic: str | None = None,
                ident: str | None = None):
        self = super().__new__(cls, shown)
        self.english = english
        self.mnemonic = mnemonic
        self.ident = ident
        return self


def ident(text) -> str | None:
    """The ID ``text`` was looked up by, or None for plain text."""
    return getattr(text, "ident", None)


def is_button(label, button_id: str) -> bool:
    """Whether ``label``, the answer a dialog reported, is the core button
    ``button_id``. A dialog reports the button pressed as the object it was
    given - a :class:`Text` carrying its ID - so the answer is the same in
    every language; a plain string (a test, an agent pressing a button by
    name) is matched by its English or the shown translation."""
    found = ident(label)
    if found is not None:
        return found == button_id
    return label in (core.english("button", button_id), str(core.button(button_id)))


def take_mnemonic(text: str) -> tuple[str, str | None]:
    """``text`` without its Windows-style mnemonic mark, and the marked letter:
    ``"Ay&uda"`` -> ``("Ayuda", "u")``. ``&&`` is a literal ``&``. A menu
    entry marks one when its language's labels would share a first letter
    (Spanish Archivo and Ayuda)."""
    out: list[str] = []
    letter = None
    i = 0
    while i < len(text):
        c = text[i]
        if c == "&" and i + 1 < len(text):
            if text[i + 1] == "&":
                out.append("&")
                i += 2
                continue
            if letter is None:
                letter = text[i + 1]
            i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out), letter


def english(text: str) -> str:
    """The English behind ``text``: its ``.english`` when it is a
    :class:`Text`, else ``text`` itself."""
    return getattr(text, "english", text)


def join(separator: str, texts) -> "Text":
    """``separator.join(texts)``, keeping the English beside it: a list of
    translated parts joined into one value stays English on that side."""
    texts = list(texts)
    return Text(separator.join(texts), separator.join(english(t) for t in texts))


def placeholders(text: str) -> set[str] | None:
    """The named fields ``text`` takes, or None when it is not a valid
    format string."""
    try:
        return {name.split(".")[0].split("[")[0]
                for _, name, _, _ in string.Formatter().parse(text) if name}
    except ValueError:
        return None


class CatalogProblem(NamedTuple):
    where: str
    message: str


def read_catalog(path: Path) -> tuple[dict[str, dict[str, str]], list[CatalogProblem]]:
    """The tables of the catalog at ``path``, keeping only well-formed
    entries, and what was wrong with the rest. Nothing here compares it with
    the English: :func:`check_locales` does."""
    import tomllib

    problems: list[CatalogProblem] = []
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        return {}, [CatalogProblem(path.name, f"cannot be read: {e}")]
    tables: dict[str, dict[str, str]] = {}
    for kind, table in data.items():
        if kind not in KINDS:
            problems.append(CatalogProblem(
                f"{path.name} [{kind}]", f"unknown table - known: {', '.join(KINDS)}"))
            continue
        if not isinstance(table, dict):
            problems.append(CatalogProblem(f"{path.name} [{kind}]", "must be a table"))
            continue
        good = {}
        for ident, value in table.items():
            where = f"{path.name} [{kind}] {ident}"
            if not isinstance(value, str) or not value:
                problems.append(CatalogProblem(where, "must be a non-empty string"))
            elif placeholders(value) is None:
                problems.append(CatalogProblem(where, "is not a valid format string "
                                               "(write a literal brace as {{ or }})"))
            else:
                good[ident] = value
        tables[kind] = good
    return tables, problems


class Translator:
    """Looks text up by ID in the catalogs of one ``locales`` directory:
    ``en.toml``, the source, and the catalog of the language in force
    (:func:`set_language`)."""

    def __init__(self, locales: Path | None):
        self.locales = Path(locales) if locales is not None else None
        self._generation = -1
        self._source: dict[str, dict[str, str]] = {}
        self._tables: dict[str, dict[str, str]] = {}
        self._warned: set[tuple[str, str]] = set()

    def _read(self, tag: str) -> dict[str, dict[str, str]]:
        path = self.locales / f"{tag}.toml" if self.locales is not None else None
        if path is None or not path.is_file():
            return {}
        tables, problems = read_catalog(path)
        for problem in problems:
            logger.warning(f"{self.locales}: {problem.where}: {problem.message}")
        return tables

    def _load(self) -> None:
        if self._generation == _generation:
            return
        source = self._read(SOURCE)
        merged: dict[str, dict[str, str]] = {}
        # The general catalog first, so a regional one overrides it.
        for tag in reversed(_fallbacks(_language)):
            for kind, table in self._read(tag).items():
                english = source.get(kind, {})
                for ident, value in table.items():
                    want = placeholders(english.get(ident, ""))
                    if want is not None and placeholders(value) - want:
                        self._warn(kind, ident, f"{tag}.toml uses a value the English "
                                   "does not provide; showing the English")
                        continue
                    merged.setdefault(kind, {})[ident] = value
        self._source, self._tables, self._generation = source, merged, _generation

    def _warn(self, kind: str, ident: str, message: str) -> None:
        if (kind, ident) not in self._warned:
            self._warned.add((kind, ident))
            logger.warning(f"{self.locales}: [{kind}] {ident}: {message}")

    def lookup(self, kind: str, ident: str, /, default: str | None = None,
               **values) -> Text:
        """The text ``ident`` of ``kind`` in the language in force, with
        ``values`` filled in. ``default`` is the English when ``en.toml`` has
        none - a manifest's own label; without either the ID itself is shown,
        which is what a missing entry looks like."""
        self._load()
        source = self._source.get(kind, {}).get(ident, default)
        if source is None:
            self._warn(kind, ident, "is not in en.toml")
            source = ident
        source_letter = None
        if kind == "menu":
            source, source_letter = take_mnemonic(source)
        try:
            # A value that is itself translated text fills the English with
            # its English, so a message built of messages stays English
            # throughout on that side.
            shown_english = (source.format(**{k: english(v) for k, v in values.items()})
                             if values else source)
        except (KeyError, IndexError, ValueError) as e:
            self._warn(kind, ident, f"the English does not fit its values ({e})")
            shown_english = source
        found = self._tables.get(kind, {}).get(ident)
        if found is not None:
            letter = None
            if kind == "menu":
                found, letter = take_mnemonic(found)
            try:
                return Text(found.format(**values) if values else found, shown_english,
                            letter, ident)
            except (KeyError, IndexError, ValueError) as e:
                self._warn(kind, ident, f"the translation does not fit its values ({e})")
        return Text(shown_english, shown_english, source_letter, ident)

    def english(self, kind: str, ident: str) -> str | None:
        """The English of ``ident`` of ``kind`` from ``en.toml``, whatever the
        language - what a stream (the CLI, ``xefmctl``) prints."""
        self._load()
        return self._source.get(kind, {}).get(ident)

    def menu(self, ident: str, /, **values) -> Text:
        """A menu bar, submenu or context-menu item, or a menu's title."""
        return self.lookup("menu", ident, **values)

    def button(self, ident: str, /, **values) -> Text:
        """A dialog button."""
        return self.lookup("button", ident, **values)

    def title(self, ident: str, /, **values) -> Text:
        """A dialog or window title."""
        return self.lookup("title", ident, **values)

    def label(self, ident: str, /, **values) -> Text:
        """A field label, a column header, a short name."""
        return self.lookup("label", ident, **values)

    def action(self, ident: str, /, **values) -> Text:
        """An action's one-line description."""
        return self.lookup("action", ident, **values)

    def message(self, ident: str, /, **values) -> Text:
        """A status, log or notification sentence."""
        return self.lookup("message", ident, **values)

    def prompt(self, ident: str, /, **values) -> Text:
        """A question a dialog asks."""
        return self.lookup("prompt", ident, **values)

    def tip(self, ident: str, /, **values) -> Text:
        """A Tip of the Day's title or body (partial: see :data:`PARTIAL_KINDS`)."""
        return self.lookup("tip", ident, **values)

    def details(self, ident: str, /, **values) -> Text:
        """An action's help-page explanation (partial: see :data:`PARTIAL_KINDS`)."""
        return self.lookup("details", ident, **values)


#: The core's translator.
core = Translator(CORE_LOCALES)


@functools.cache
def read_source(locales: Path) -> dict[str, dict[str, str]]:
    """``locales/en.toml``'s tables, read once at import by what needs the
    English before any language is set (the action registry).

    Parsed once per process: the action registry and the tips each ask at
    import, and each parse cost ~15 ms (#1058). The callers share the tables
    and only read them."""
    path = Path(locales) / f"{SOURCE}.toml"
    if not path.is_file():
        return {}
    tables, problems = read_catalog(path)
    for problem in problems:
        logger.warning(f"{locales}: {problem.where}: {problem.message}")
    return tables


class _Ids:
    """Marks an ID used where the call that shows it cannot name it
    literally - a table of IDs picked by name at run time::

        _SORT_MENU_IDS = {"size": ids.menu("view.sort_by.size"), ...}
        MenuItem(_tr.menu(_SORT_MENU_IDS[mode]))

    Each method returns the ID unchanged; what it adds is a call the checker
    (:func:`uses_in_source`) finds, so ``en.toml`` must define the ID and the
    ID counts as used."""

    def __getattr__(self, kind: str):
        if kind not in KINDS:
            raise AttributeError(kind)
        return lambda ident, /: ident


#: See :class:`_Ids`.
ids = _Ids()


def action_id(name: str, context: str) -> str:
    """The ``[action]`` ID of an action's description: its name when that is
    already qualified (``file_diff.next_block``, an extension's
    ``hello.greet``), else ``<context>.<name>`` (``filer.copy_files``,
    ``dir_diff.copy_files`` - the same name doing a different thing)."""
    return name if "." in name else f"{context}.{name}"


# --------------------------------------------------------------------------- #
# Checking
# --------------------------------------------------------------------------- #

class Use(NamedTuple):
    """One translator call found in source: ``kind`` and ``ident`` at
    ``file:line``."""
    kind: str
    ident: str
    file: str
    line: int


#: What a translator, or :data:`ids`, is called where it is asked - ``tr`` or
#: ``_tr`` (a name or an attribute: ``extension(__name__).tr``), ``ids`` or
#: ``_ids``. Only calls on these are read as IDs, so ``ctx.message("hi")``,
#: an API that happens to share a kind's name, is not one.
TRANSLATOR_NAMES = frozenset({"tr", "_tr", "ids", "_ids"})


def _is_translator(node: ast.AST) -> bool:
    if isinstance(node, ast.Name):
        return node.id in TRANSLATOR_NAMES
    return isinstance(node, ast.Attribute) and node.attr in TRANSLATOR_NAMES


def uses_in_source(source: str, file: str = "<source>") -> list[Use]:
    """Every ``tr.<kind>("literal", ...)`` call in ``source`` - how a
    translator is asked, and how :data:`ids` marks an ID - with the literal as
    the ID (see :data:`TRANSLATOR_NAMES`). The first argument may also choose
    between literals - ``tr.message("x.one" if n == 1 else "x.many", ...)`` -
    and each branch counts. A call whose ID is computed otherwise cannot be
    checked and is skipped."""
    try:
        tree = ast.parse(source, filename=file)
    except SyntaxError:
        return []

    def literals(node: ast.AST) -> list[str] | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return [node.value]
        if isinstance(node, ast.IfExp):
            body, orelse = literals(node.body), literals(node.orelse)
            if body is not None and orelse is not None:
                return body + orelse
        return None

    found = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in KINDS and _is_translator(node.func.value)
                and node.args):
            for ident in literals(node.args[0]) or ():
                found.append(Use(node.func.attr, ident, file, node.lineno))
    return found


def uses_in_files(paths: Iterable[Path], root: Path | None = None) -> list[Use]:
    """:func:`uses_in_source` over ``paths``, files named relative to
    ``root``."""
    found = []
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        name = str(path.relative_to(root)) if root else str(path)
        found += uses_in_source(text, name)
    return found


def check_locales(locales: Path, wanted: dict[str, set[str]], *,
                  defaults: dict[str, set[str]] | None = None
                  ) -> tuple[list[CatalogProblem], list[CatalogProblem]]:
    """The catalogs in ``locales`` against ``wanted`` (kind -> the IDs the
    code asks for): ``(errors, warnings)``.

    Errors: an entry that cannot be used, an ID the code asks for that
    ``en.toml`` does not define (it would show as the bare ID), a catalog
    whose name is not a language, a translation using a value its English
    does not provide. Warnings: an ID nothing asks for, and asked-for text a
    language does not translate. ``defaults`` are the IDs that have English
    elsewhere (a manifest's labels), so ``en.toml`` need not define them."""
    locales = Path(locales)
    defaults = defaults or {}
    errors: list[CatalogProblem] = []
    warnings: list[CatalogProblem] = []
    source_path = locales / f"{SOURCE}.toml"
    source: dict[str, dict[str, str]] = {}
    if source_path.is_file():
        source, problems = read_catalog(source_path)
        errors += problems
    for kind in KINDS:
        have = set(source.get(kind, {}))
        for ident in sorted(wanted.get(kind, set()) - have - defaults.get(kind, set())):
            errors.append(CatalogProblem(f"{SOURCE}.toml [{kind}] {ident}",
                                         "is used but not defined - it would show as its ID"))
        for ident in sorted(have - wanted.get(kind, set())):
            warnings.append(CatalogProblem(f"{SOURCE}.toml [{kind}] {ident}", "is not used"))
    for path in sorted(locales.glob("*.toml")):
        if path.stem == SOURCE:
            continue
        if not is_tag(path.stem):
            errors.append(CatalogProblem(path.name, "is not named for a language - "
                                         "such as ja.toml or pt-BR.toml"))
            continue
        tables, problems = read_catalog(path)
        errors += problems
        for kind in KINDS:
            english = source.get(kind, {})
            known = set(english) | defaults.get(kind, set())
            table = tables.get(kind, {})
            for ident, value in sorted(table.items()):
                where = f"{path.name} [{kind}] {ident}"
                if ident not in known:
                    warnings.append(CatalogProblem(where, f"is not in {SOURCE}.toml"))
                    continue
                want = placeholders(english.get(ident, ""))
                got = placeholders(value) or set()
                if want is not None and got - want:
                    errors.append(CatalogProblem(
                        where, f"uses {', '.join(sorted(got - want))}, which the "
                        "English does not provide"))
            if kind in PARTIAL_KINDS:
                continue  # left out is shown in English, by design
            for ident in sorted((wanted.get(kind, set()) & known) - set(table)):
                warnings.append(CatalogProblem(f"{path.name} [{kind}] {ident}",
                                               "has no translation"))
    return errors, warnings


# --------------------------------------------------------------------------- #
# Stale translations, from git history
# --------------------------------------------------------------------------- #

_TABLE_LINE = re.compile(r"^\s*\[\s*([A-Za-z_]+)\s*\]\s*(?:#.*)?$")
_ENTRY_LINE = re.compile(r'^\s*(?:"((?:[^"\\]|\\.)*)"|([A-Za-z0-9_.-]+))\s*=')


def _blame_times(path: Path) -> dict[tuple[str, str], float] | None:
    """When each ``(kind, id)`` line of the catalog at ``path`` last changed,
    from ``git blame``: a commit's time, or infinity for a line not yet
    committed - newer than any commit, as the doc check counts an edit in
    progress. None when ``path`` is not in a git work tree."""
    import math
    import subprocess

    def git(*args):
        return subprocess.run(["git", *args], cwd=path.parent, capture_output=True,
                              text=True, encoding="utf-8", timeout=30)

    try:
        run = git("blame", "--line-porcelain", "--", path.name)
        if run.returncode != 0:
            # Not yet added - every line new - or not in a work tree at all.
            inside = git("rev-parse", "--is-inside-work-tree")
            if inside.returncode != 0 or not path.is_file():
                return None
            lines = path.read_text(encoding="utf-8").splitlines()
            run = subprocess.CompletedProcess(
                run.args, 0, "".join(f"author Not Committed Yet\n\t{line}\n"
                                     for line in lines), "")
    except (OSError, UnicodeDecodeError, subprocess.SubprocessError):
        return None
    times: dict[tuple[str, str], float] = {}
    kind = None
    commit_time = None
    uncommitted = False
    for line in run.stdout.splitlines():
        if line.startswith("committer-time "):
            commit_time = float(line.split()[1])
        elif line.startswith("author ") and line == "author Not Committed Yet":
            uncommitted = True
        elif line.startswith("\t"):
            text = line[1:]
            table = _TABLE_LINE.match(text)
            if table:
                kind = table.group(1)
            else:
                entry = _ENTRY_LINE.match(text)
                if entry and kind is not None:
                    ident = entry.group(1) if entry.group(1) is not None else entry.group(2)
                    times[(kind, ident)] = math.inf if uncommitted else (commit_time or 0.0)
            uncommitted = False
    return times


def stale_translations(locales: Path) -> list[CatalogProblem] | None:
    """The translations in ``locales`` whose English changed after them: an
    entry of ``<lang>.toml`` whose ``en.toml`` line was committed later (or
    is being edited now) than its own. None when the catalogs are not in a
    git work tree - an installed extension - so there is nothing to compare."""
    locales = Path(locales)
    source = _blame_times(locales / f"{SOURCE}.toml")
    if source is None:
        return None
    stale = []
    for path in sorted(locales.glob("*.toml")):
        if path.stem == SOURCE or not is_tag(path.stem):
            continue
        times = _blame_times(path)
        if times is None:
            continue
        for (kind, ident), when in sorted(times.items()):
            changed = source.get((kind, ident))
            if changed is not None and changed > when:
                stale.append(CatalogProblem(
                    f"{path.name} [{kind}] {ident}",
                    f"may be stale - its English in {SOURCE}.toml changed after it"))
    return stale
