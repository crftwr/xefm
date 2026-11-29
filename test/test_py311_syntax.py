"""The code stays parseable by the oldest Python XeFM supports (3.11).

Development runs on a newer Python, where an f-string may reuse its own
quote inside a replacement field (PEP 701, 3.12+): ``f"{tr("id")}"``. On
3.11 that is a SyntaxError that stops ``import xefm.app`` - the 1.18.0
release test caught it in the 3.11 guest, after every local run had passed.
This reads the source with the running Python's tokenizer, which splits an
f-string into its parts, and refuses a string in a replacement field that
uses an enclosing f-string's quote."""

import io
import re
import sys
import tokenize
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(sys.version_info < (3, 12),
                                reason="needs the 3.12 tokenizer, which splits f-strings")


def _quote(token: str) -> str:
    m = re.match(r"[A-Za-z]*('''|\"\"\"|'|\")", token)
    return m.group(1) if m else ""


def _reused_quotes(path: Path) -> list[str]:
    found, stack = [], []
    for tok in tokenize.generate_tokens(io.StringIO(path.read_text(encoding="utf-8")).readline):
        kind = tokenize.tok_name[tok.type]
        if kind == "FSTRING_START":
            quote = _quote(tok.string)
            if quote in stack:
                found.append(f"{path.relative_to(ROOT)}:{tok.start[0]}: nested f-string reuses {quote}")
            stack.append(quote)
        elif kind == "FSTRING_END":
            stack.pop()
        elif kind == "STRING" and stack:
            quote = _quote(tok.string)
            if quote in stack or any(len(s) == 3 and quote and s[0] == quote[0] for s in stack):
                found.append(f"{path.relative_to(ROOT)}:{tok.start[0]}: {tok.string[:40]} "
                             "reuses the enclosing f-string's quote")
    return found


def test_no_f_string_reuses_its_own_quote():
    problems = []
    for folder in ("xefm", "test", "tools"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            problems += _reused_quotes(path)
    assert problems == [], "only Python 3.12+ parses these:\n" + "\n".join(problems)
