"""Step 5: verify that every quote appears in the anonymized text.

Matching is exact on normalized text (ADR 006): no fuzzy matching, because a near match can
change the meaning of a quote ("20 días" → "30 días").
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


def _displayed_values(item: object) -> list[str]:
    """Values shown to the user that must come from the item's own quote."""
    candidates = (getattr(item, "value", None), getattr(item, "deadline_text", None))
    return [value for value in candidates if value is not None]


def verify(explanation: Explanation, source_text: str) -> VerifiedExplanation:
    """Drop every item whose quote is not found in `source_text`.

    Items whose displayed value (`value`, `deadline_text`) is not inside their own quote are
    dropped too. Dropped items are recorded in `dropped_items` with the reason. If the
    verdict's quote is dropped, the verdict becomes `revisar`, whatever its original action.
    """
    source = normalize(source_text)
    dropped: list[DroppedItem] = []

    def check(item: _T, field: str) -> _T | None:
        if not quote_in_text(item.quote, source):
            reason = DropReason.QUOTE_NOT_FOUND
        elif not all(value_in_quote(v, item.quote) for v in _displayed_values(item)):
            reason = DropReason.VALUE_NOT_IN_QUOTE
        else:
            return item
        dropped.append(DroppedItem(field=field, quote=item.quote, reason=reason))
        return None

    def check_all(items: list[_T], field: str) -> list[_T]:
        checked = (check(item, f"{field}[{i}]") for i, item in enumerate(items))
        return [item for item in checked if item is not None]

    original = explanation.verdict
    if check(original, "verdict") is not None:
        verdict = VerifiedVerdict(
            action=original.action, sentence=original.sentence, quote=original.quote
        )
    else:
        verdict = VerifiedVerdict(action=VerdictAction.REVIEW, sentence=REVIEW_SENTENCE, quote=None)

    return VerifiedExplanation(
        verdict=verdict,
        what_it_is=explanation.what_it_is,
        options=check_all(explanation.options, "options"),
        amount=check(explanation.amount, "amount") if explanation.amount else None,
        points=check(explanation.points, "points") if explanation.points else None,
        where=check_all(explanation.where, "where"),
        appeals=check_all(explanation.appeals, "appeals"),
        not_stated=list(explanation.not_stated),
        dropped_items=dropped,
    )
