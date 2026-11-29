"""Check the core's UI catalogs, xefm/locales/ (#882).

    PYTHONPATH=. python tools/check_locales.py      # or: make check-locales
    PYTHONPATH=. python tools/check_locales.py --strict   # make tag runs this

Errors - an ID the code uses that en.toml does not define, an entry that
cannot be used - exit 1. Then the warnings: IDs nothing uses, text a language
does not translate, and translations whose English changed after them, found
from git history (an en.toml line committed later than the translation's, or
being edited now). test/test_i18n.py holds the errors too; only this command
looks at git. With ``--strict`` (what ``make tag`` runs) a warning fails
too: every language translates every ID, and no translation is older than
its English, before a release.
"""

import sys
from pathlib import Path

from xefm import actions, i18n

ROOT = Path(__file__).resolve().parent.parent


def wanted() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for use in i18n.uses_in_files(sorted((ROOT / "xefm").rglob("*.py")), ROOT):
        found.setdefault(use.kind, set()).add(use.ident)
    for context in actions.registry.contexts():
        for action in actions.registry.actions(context):
            if action.source == "builtin" and action.context == context:
                found.setdefault("action", set()).add(i18n.action_id(action.name, context))
                if action.details:
                    found.setdefault("details", set()).add(action.name)
    return found


def main() -> int:
    strict = "--strict" in sys.argv[1:]
    errors, warnings = i18n.check_locales(i18n.CORE_LOCALES, wanted())
    stale = i18n.stale_translations(i18n.CORE_LOCALES)
    for problem in errors:
        print(f"error: {problem.where}: {problem.message}")
    for problem in warnings + (stale or []):
        print(f"warning: {problem.where}: {problem.message}")
    if stale is None:
        print("note: not a git work tree - stale translations not checked")
    if not errors and not warnings and not stale:
        print("xefm/locales: every ID defined, translated and current")
    if strict and (warnings or stale):
        print("strict: warnings fail - translate, drop or retranslate the entries above")
        return 1
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
