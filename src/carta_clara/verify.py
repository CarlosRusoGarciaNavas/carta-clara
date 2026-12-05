"""Step 5: verify that every quote appears in the anonymized text.

Matching is exact on normalized text (ADR 006): no fuzzy matching, because a near match can
change the meaning of a quote ("20 días" → "30 días").

Figures (amounts, deadlines, dates, percentages) in free-text fields are checked too: those of
an option's description, a channel or an appeal's kind must appear in that item's quote, and
those of the verdict sentence, `what_it_is` and each `not_stated` line must appear in the
letter. Numbers written in words count as the same figure as in digits ("veinte" ≡ "20"), and
null decimals are ignored ("100,00 €" ≡ "100 €").
"""

import re
import unicodedata
from typing import Protocol, TypeVar

from carta_clara.schemas import (
    DroppedItem,
    DropReason,
    Explanation,
    VerdictAction,
    VerifiedExplanation,
    VerifiedVerdict,
)

REVIEW_SENTENCE = (
    "Puede haber algo que hacer; revisa la carta o consulta al organismo que la envía."
)
"""Verdict sentence shown when the original verdict's quote could not be verified."""

WHAT_IT_IS_FALLBACK = "No hemos podido comprobar el resumen de la carta; revísala directamente."
"""Shown instead of `what_it_is` when it contains a figure that is not in the letter."""

NEGATIONS: frozenset[str] = frozenset({"no", "ni", "nunca", "jamas", "tampoco"})
"""Normalized negation words. A match right after one of them is rejected, so a quote that
drops the negation ("se prosiga" from "NO se prosiga") is not accepted."""

_PUNCTUATION_MAP = str.maketrans(
    {
        "“": '"',  # “
        "”": '"',  # ”
        "„": '"',  # „
        "«": '"',  # «
        "»": '"',  # »
        "‘": "'",  # ‘
        "’": "'",  # ’
        "‚": "'",  # ‚
        "‐": "-",  # hyphen
        "‑": "-",  # non-breaking hyphen
        "‒": "-",  # figure dash
        "–": "-",  # en dash
        "—": "-",  # em dash
        "−": "-",  # minus sign
        "­": "",  # soft hyphen
    }
)
_HYPHEN_LINE_BREAK = re.compile(r"([^\W\d_])-[ \t]*\r?\n\s*([^\W\d_])")
_INTRA_WORD_HYPHEN = re.compile(r"(?<=[^\W\d_])-(?=[^\W\d_])")
_WHITESPACE = re.compile(r"\s+")

_SIMPLE_NUMBERS: dict[str, int] = {
    "cero": 0,
    "dos": 2,
    "tres": 3,
    "cuatro": 4,
    "cinco": 5,
    "seis": 6,
    "siete": 7,
    "ocho": 8,
    "nueve": 9,
    "diez": 10,
    "once": 11,
    "doce": 12,
    "trece": 13,
    "catorce": 14,
    "quince": 15,
    "dieciseis": 16,
    "diecisiete": 17,
    "dieciocho": 18,
    "diecinueve": 19,
    "veinte": 20,
    "veintiuno": 21,
    "veintiun": 21,
    "veintiuna": 21,
    "veintidos": 22,
    "veintitres": 23,
    "veinticuatro": 24,
    "veinticinco": 25,
    "veintiseis": 26,
    "veintisiete": 27,
    "veintiocho": 28,
    "veintinueve": 29,
    "treinta": 30,
    "cuarenta": 40,
    "cincuenta": 50,
    "sesenta": 60,
    "setenta": 70,
    "ochenta": 80,
    "noventa": 90,
    "cien": 100,
}
"""Normalized (accentless) Spanish number words from zero to one hundred, except "one"."""

_ONE = ("uno", "una", "un")
""""One" doubles as an article, so alone it is a figure only before a unit."""

_UNITS = ("dia", "mes", "ano", "semana", "hora", "minuto", "euro", "centimo", "punto")
"""Singular units after which "un"/"una"/"uno" is a figure ("un mes"), normalized."""

_TENS = [word for word, value in _SIMPLE_NUMBERS.items() if value in range(30, 100, 10)]
_DIGITS_1_9 = [word for word, value in _SIMPLE_NUMBERS.items() if 2 <= value <= 9]
_NUMBER_WORDS = re.compile(
    rf"\b(?:(?P<tens>{'|'.join(_TENS)}) y (?P<unit>{'|'.join([*_DIGITS_1_9, *_ONE])})"
    rf"|(?P<simple>{'|'.join(sorted(_SIMPLE_NUMBERS, key=len, reverse=True))})"
    rf"|(?P<one>{'|'.join(_ONE)})(?= (?:{'|'.join(_UNITS)})\b))\b"
)
_SPACE_BEFORE_SYMBOL = re.compile(r"(?<=\d) (?=[%€])")
_LARGE_NUMBER_WORD = re.compile(
    r"\b(?:ciento|(?:dos|tres|cuatro|seis|sete|ocho|nove)cient[oa]s|quinient[oa]s"
    r"|mil|millon|millones)\b"
)
"""Number words above one hundred: not converted, so a text with one cannot be verified."""
_NULL_DECIMALS = re.compile(r"(?<=\d)[.,]00(?!\d)")
_MARKER = re.compile(r"\[[a-z]+_\d+\]")
_FIGURE = re.compile(r"\d+(?:[.,/:-]\d+)*[%€]?")


class _Quoted(Protocol):
    @property
    def quote(self) -> str: ...


_T = TypeVar("_T", bound=_Quoted)


def normalize(text: str) -> str:
    """Normalize text for quote matching.

    Applies Unicode NFKC, unifies typographic quotes and dashes, joins words hyphenated
    across a line break, removes hyphens between letters (so "contencioso-administrativo"
    matches however the line was broken), collapses whitespace and ignores case and accents.
    """
    text = unicodedata.normalize("NFKC", text).translate(_PUNCTUATION_MAP)
    text = _HYPHEN_LINE_BREAK.sub(r"\1\2", text)
    text = _INTRA_WORD_HYPHEN.sub("", text)
    text = _WHITESPACE.sub(" ", text).strip().casefold()
    decomposed = unicodedata.normalize("NFD", text)
    without_accents = "".join(c for c in decomposed if not unicodedata.combining(c))
    return unicodedata.normalize("NFC", without_accents)


def _previous_word(text: str, end: int) -> str:
    words = text[:end].split()
    return words[-1].strip("\"'()[]¿¡,;:.") if words else ""


def _on_word_boundaries(text: str, needle: str, start: int) -> bool:
    end = start + len(needle)
    if needle[0].isalnum() and start > 0 and text[start - 1].isalnum():
        return False
    return not (needle[-1].isalnum() and end < len(text) and text[end].isalnum())


def _contains(text: str, needle: str, *, reject_after_negation: bool) -> bool:
    """Return True if normalized `needle` occurs in normalized `text` on word boundaries."""
    if not needle:
        return False
    start = text.find(needle)
    while start != -1:
        if _on_word_boundaries(text, needle, start) and not (
            reject_after_negation and _previous_word(text, start) in NEGATIONS
        ):
            return True
        start = text.find(needle, start + 1)
    return False


def quote_in_text(quote: str, normalized_source: str) -> bool:
    """Return True if `quote` appears exactly in `normalized_source` (already normalized).

    The match must start and end on word boundaries and must not directly follow a
    negation word.
    """
    return _contains(normalized_source, normalize(quote), reject_after_negation=True)


def value_in_quote(value: str, quote: str) -> bool:
    """Return True if `value` appears in `quote`, both normalized, on word boundaries."""
    return _contains(normalize(quote), normalize(value), reject_after_negation=False)


def _number_word_value(match: re.Match[str]) -> str:
    if match["tens"]:
        unit = match["unit"]
        return str(_SIMPLE_NUMBERS[match["tens"]] + (1 if unit in _ONE else _SIMPLE_NUMBERS[unit]))
    if match["simple"]:
        return str(_SIMPLE_NUMBERS[match["simple"]])
    return "1"


def canonical(text: str) -> str:
    """Normalize `text` for figure matching.

    Applies `normalize`, writes number words from zero to one hundred as digits ("un"/"una"/
    "uno" only before a unit such as "mes"), drops null decimals (",00" or ".00", so
    "100,00 €" ≡ "100 €" but "100,50" stays) and removes the space before "%" and "€".
    """
    text = _NUMBER_WORDS.sub(_number_word_value, normalize(text))
    text = _NULL_DECIMALS.sub("", text)
    return _SPACE_BEFORE_SYMBOL.sub("", text)


def figures(text: str) -> list[str]:
    """Figures in `text` (digits with their separators and a trailing "%" or "€"), canonical.

    Anonymization markers such as `[EXPEDIENTE_1]` are not figures.
    """
    return _FIGURE.findall(_MARKER.sub(" ", canonical(text)))


def _figure_in(figure: str, canonical_reference: str) -> bool:
    """Whole-figure match: "100" is not found inside "1000", "100,50" or "1.100"."""
    pattern = rf"(?<!\w)(?<!\d[.,/:-]){re.escape(figure)}(?!\w)(?![.,/:-]\d)"
    return re.search(pattern, canonical_reference) is not None


def figures_in(text: str, reference: str) -> bool:
    """Return True if every figure of `text` appears in `reference`.

    A text with a number word above one hundred ("ciento veinte", "mil") is never verified:
    only part of it would be converted ("ciento 20").
    """
    if _LARGE_NUMBER_WORD.search(normalize(text)):
        return False
    canonical_reference = canonical(reference)
    return all(_figure_in(figure, canonical_reference) for figure in figures(text))


_FREE_TEXT_FIELDS = ("description", "channel", "kind")
"""Free-text fields of a quoted item whose figures must come from the item's own quote."""


def _free_texts(item: object) -> list[str]:
    """Free texts shown to the user whose figures must come from the item's own quote."""
    candidates = (getattr(item, name, None) for name in _FREE_TEXT_FIELDS)
    return [text for text in candidates if text is not None]


def _displayed_values(item: object) -> list[str]:
    """Values shown to the user that must come from the item's own quote."""
    candidates = (getattr(item, "value", None), getattr(item, "deadline_text", None))
    return [value for value in candidates if value is not None]


def verify(explanation: Explanation, source_text: str) -> VerifiedExplanation:
    """Drop every item whose quote is not found in `source_text`.

    Items whose displayed value (`value`, `deadline_text`) is not inside their own quote are
    dropped too, and so are options, channels and appeals with a figure in their free text
    (`description`, `channel`, `kind`) that is not in their quote. A `not_stated` line with a
    figure that is not in the letter is removed. Dropped items are recorded in
    `dropped_items` with the reason. If the verdict's quote is dropped, or the verdict
    sentence or `what_it_is` has a figure that is not in the letter, the verdict becomes
    `revisar`, whatever its original action; such a `what_it_is` is replaced by
    `WHAT_IT_IS_FALLBACK`. A `si` verdict with no verified option left (all dropped, or none
    given) also becomes `revisar` (reason `sin_opciones_verificadas`).
    """
    source = normalize(source_text)
    dropped: list[DroppedItem] = []

    def check(item: _T, field: str) -> _T | None:
        if not quote_in_text(item.quote, source):
            reason = DropReason.QUOTE_NOT_FOUND
        elif not all(value_in_quote(v, item.quote) for v in _displayed_values(item)):
            reason = DropReason.VALUE_NOT_IN_QUOTE
        elif not all(figures_in(text, item.quote) for text in _free_texts(item)):
            reason = DropReason.FIGURE_NOT_IN_QUOTE
        else:
            return item
        dropped.append(DroppedItem(field=field, quote=item.quote, reason=reason))
        return None

    def check_all(items: list[_T], field: str) -> list[_T]:
        checked = (check(item, f"{field}[{i}]") for i, item in enumerate(items))
        return [item for item in checked if item is not None]

    original = explanation.verdict
    verdict_ok = check(original, "verdict") is not None
    if verdict_ok and not figures_in(original.sentence, source_text):
        verdict_ok = False
        dropped.append(
            DroppedItem(
                field="verdict.sentence",
                quote=original.quote,
                reason=DropReason.FIGURE_NOT_IN_LETTER,
            )
        )

    what_it_is = explanation.what_it_is
    if not figures_in(what_it_is, source_text):
        verdict_ok = False
        dropped.append(
            DroppedItem(
                field="what_it_is", quote=what_it_is, reason=DropReason.FIGURE_NOT_IN_LETTER
            )
        )
        what_it_is = WHAT_IT_IS_FALLBACK

    not_stated: list[str] = []
    for i, line in enumerate(explanation.not_stated):
        if figures_in(line, source_text):
            not_stated.append(line)
        else:
            dropped.append(
                DroppedItem(
                    field=f"not_stated[{i}]", quote=line, reason=DropReason.FIGURE_NOT_IN_LETTER
                )
            )

    options = check_all(explanation.options, "options")
    if verdict_ok and original.action is VerdictAction.YES and not options:
        # A "yes" must be backed by at least one verified action.
        verdict_ok = False
        dropped.append(
            DroppedItem(
                field="verdict", quote=original.quote, reason=DropReason.NO_VERIFIED_OPTIONS
            )
        )

    if verdict_ok:
        verdict = VerifiedVerdict(
            action=original.action, sentence=original.sentence, quote=original.quote
        )
    else:
        verdict = VerifiedVerdict(action=VerdictAction.REVIEW, sentence=REVIEW_SENTENCE, quote=None)

    return VerifiedExplanation(
        verdict=verdict,
        what_it_is=what_it_is,
        options=options,
        amount=check(explanation.amount, "amount") if explanation.amount else None,
        points=check(explanation.points, "points") if explanation.points else None,
        where=check_all(explanation.where, "where"),
        appeals=check_all(explanation.appeals, "appeals"),
        not_stated=not_stated,
        dropped_items=dropped,
    )
