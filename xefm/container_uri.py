"""The one ``#`` of a container URI.

``archive://<file>#<inside>`` and ``xft://<file>#<key>`` put a file and a
path inside it on either side of a ``#``. Either side can hold a ``#`` of its
own - a folder ``a#b``, an archive ``test#1.zip``, a member ``#notes.txt``
(#1197) - so each side is written with its ``#`` as ``%23``, and the URI holds
exactly one ``#``: the separator. That makes the URI the one true string for
the location, kept as it is in the history, the session and the clipboard; a
person typing one writes ``%23`` for a ``#`` in a name. The pane header, which
shows ``[test#1.zip]/docs``, decodes.

Only what the separator needs is escaped, so a URI without a ``#`` in a name
reads exactly as it did before:

- ``#`` is ``%23``;
- ``%`` is ``%25`` only where ``23`` or ``25`` follows it, so a name holding
  ``%23`` survives the round trip. Any other ``%`` stays as it is
  (``100%.zip``, ``a%20b.zip``), and decoding leaves any other ``%`` alone.
"""

#: The schemes whose URIs are ``<file>#<inside>``.
SCHEMES = ("archive", "xft")


def quote(text: str) -> str:
    """``text`` as one side of a container URI: no ``#`` left in it."""
    if "#" not in text and "%2" not in text:
        return text
    out = []
    for i, ch in enumerate(text):
        if ch == "#":
            out.append("%23")
        elif ch == "%" and text[i + 1:i + 3] in ("23", "25"):
            out.append("%25")
        else:
            out.append(ch)
    return "".join(out)


def unquote(text: str) -> str:
    """The name :func:`quote` wrote as ``text``."""
    if "%2" not in text:
        return text
    out, i = [], 0
    while i < len(text):
        pair = text[i + 1:i + 3] if text[i] == "%" else ""
        if pair in ("23", "25"):
            out.append("#" if pair == "23" else "%")
            i += 3
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def split(rest: str) -> tuple[str, str, bool]:
    """``(file, inside, had_separator)`` of the text after ``scheme://``,
    both sides decoded."""
    file, sep, inside = rest.partition("#")
    return unquote(file), unquote(inside), bool(sep)


def join(scheme: str, file, inside: str = "") -> str:
    """``scheme://<file>#<inside>`` with each side quoted."""
    return f"{scheme}://{quote(str(file))}#{quote(inside)}"
