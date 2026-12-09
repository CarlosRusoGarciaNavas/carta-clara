"""The exact date of a deadline, read by code from its verified text (ADR 009).

Only a single `dd/mm/aaaa` date counts, and only when the text says it is the limit: right
after "fecha límite", "hasta el", "antes del", "no más tarde del", "vence el"… A date the
deadline only starts from ("20 días naturales desde el 01/03/2027") is not its end. Anything
else (no date, a relative deadline, more than one date, a looser format, an impossible date or
no limit expression) gives `None`, and the page shows the deadline only as the letter says it.
The days left are counted in the browser, never here.
"""

import re
from datetime import date

# Anything that looks like a date, strict or not, so that a second one is never missed.
_CANDIDATE = re.compile(r"(?<!\d)\d{1,2}/\d{1,2}/\d{2,4}(?!\d)")

# The date must come right after one of these (accents optional: letters are often in capitals
# without them). "el día", "del día" and a colon may follow.
_LIMIT = (
    r"(?:fecha\s+l[ií]mite(?:\s+de\s+pago)?"
    r"|fecha\s+de\s+vencimiento"
    r"|hasta\s+el"
    r"|antes\s+del"
    r"|no\s+m[aá]s\s+tarde\s+del"
    r"|vence\s+el)"
)
_EXACT = re.compile(
    rf"(?<!\w){_LIMIT}(?:\s+d[ií]a)?\s*:?\s*(\d{{2}})/(\d{{2}})/(\d{{4}})(?!\d)", re.IGNORECASE
)


def exact_deadline(text: str | None) -> date | None:
    """The limit date of `text`: its only date, as `dd/mm/aaaa`, after a limit expression."""
    if not text or len(_CANDIDATE.findall(text)) != 1:
        return None
    match = _EXACT.search(text)
    if match is None:
        return None
    day, month, year = (int(part) for part in match.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None
