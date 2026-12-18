"""Language of the web pages, the daily report, the charts and the window.

English is the source language: the English text sits in the code and is at
the same time the key into the catalogue of another language.  A text
without a translation therefore appears in English instead of failing.

Deliberately not gettext: that needs a compile step and binary catalogues
next to the package.  Here a catalogue is a plain Python dictionary in
``meteorscan/locales/<code>.py``, and the self-test checks that every text
in the code has an entry with the same fields.

Console output and ``--help`` stay English: they are printed before the
configuration is known, and they are what people paste into bug reports.
"""
from __future__ import annotations

from importlib import import_module

#: Languages ``[ui] language`` accepts.
LANGUAGES = ("en", "de")

_language = "en"
_catalogue: dict[str, str] = {}


def set_language(code: str) -> None:
    """Select the language for the whole process; raises on unknown ones."""
    global _language, _catalogue
    key = (code or "en").strip().lower()
    if key not in LANGUAGES:
        raise ValueError(f"Unknown language {code!r} - choose one of "
                         + ", ".join(LANGUAGES))
    _catalogue = ({} if key == "en"
                  else import_module(f".locales.{key}", __package__).TEXTS)
    _language = key


def language() -> str:
    return _language


def tr(text: str, **fields) -> str:
    """``text`` in the selected language, with its fields filled in.

    Format specifications belong into the text, not into the arguments:
    that way a language also decides how a date is written.
    """
    text = _catalogue.get(text, text)
    return text.format(**fields) if fields else text


def decimal(text: str) -> str:
    """A formatted number with the decimal mark of the language."""
    return text.replace(".", ",") if _language == "de" else text
