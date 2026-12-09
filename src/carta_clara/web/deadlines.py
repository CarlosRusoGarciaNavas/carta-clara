"""The exact date of a deadline, read by code from its verified text (ADR 009).

Only a single `dd/mm/aaaa` date counts. Anything else (no date, a relative deadline, more than
one date, a looser format or an impossible date) gives `None`, and the page shows the deadline
only as the letter says it. The days left are counted in the browser, never here.
"""

import re
from datetime import date

# Anything that looks like a date, strict or not, so that a second one is never missed.
_CANDIDATE = re.compile(r"(?<!\d)\d{1,2}/\d{1,2}/\d{2,4}(?!\d)")
_EXACT = re.compile(r"(\d{2})/(\d{2})/(\d{4})")


def exact_deadline(text: str | None) -> date | None:
    """The date of `text` if it holds exactly one, written as `dd/mm/aaaa`; otherwise `None`."""
    if not text:
        return None
    candidates = _CANDIDATE.findall(text)
    if len(candidates) != 1:
        return None
    match = _EXACT.fullmatch(candidates[0])
    if match is None:
        return None
    day, month, year = (int(part) for part in match.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None
