"""Step 2: local anonymization before any external call (ADR 003).

`anonymize(document)` runs two layers. First, regex rules for identifiers with a recognizable
format; then the NER layer (`ner.py`: Presidio + spaCy and own patterns) for person names and
free-form addresses (`[NOMBRE_1]`, `[DIRECCION_1]`). Each match is replaced by a numbered marker
(`[DNI_1]`, `[MATRICULA_1]`…); the same value always gets the same marker within a document, and
once a value is detected all its other occurrences are redacted too, labeled or not. Numbering
starts after the highest marker of each category already in the text (the eval corpus comes
anonymized), so a new value never reuses an existing marker.

`assert_clean` runs the very same rules again and raises `PiiLeakDetected` if anything is left,
so the LLM is never called with an identifier the rules can see.

Contact data of the issuing body (citizen-service phone or email) is kept when it can be told
apart: service numbers (900/901/902), phones in a sentence that says "atención al ciudadano",
"información" or "teléfono de atención" (never just the issuer's name), emails on institutional
domains or with a role mailbox (`registro@`, `info@`…) outside free webmail. When in doubt the
value is redacted: privacy wins over usefulness.

Known doubtful cases (documented in `docs/02-arquitectura.md`): the issuer's postal code is
always redacted; old-format plates are only detected in upper case; a citizen's phone in a
sentence with one of the service phrases is kept; unlabeled case numbers and CSV codes are not
detected.
"""

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field

from carta_clara.ner import find_entities
from carta_clara.schemas import AnonymizedDocument, Document

# --- Rules ---------------------------------------------------------------------------------

# Do not start inside a word, a number, a path-like reference ("1428/2003") or a marker.
_START = r"(?<![\w\[/])"
_END = r"(?![\w/])"

_PROVINCES = (
    "A|AB|AL|AV|B|BA|BI|BU|C|CA|CC|CE|CO|CR|CS|CU|GC|GE|GI|GR|GU|H|HU|IB|J|L|LE|LO|LU|M|MA|ML|"
    "MU|NA|O|OR|OU|P|PM|PO|S|SA|SE|SG|SO|SS|T|TE|TF|TO|V|VA|VI|Z|ZA"
)

_DNI_DIGITS = r"\d{1,2}[ .]?\d{3}[ .]?\d{3}"
"""7 or 8 digits (old DNIs lack the leading 0), optionally grouped with dots or spaces."""
_ID_LETTER = "[TRWAGMYFPDXBNJZSQVHLCKE]"
"""Letters used as DNI/NIE check letter (no I, Ñ, O, U)."""

_NUMBER_SIGN = r"(?:n\.?\s?[º°o]\.?|n[úu]m(?:ero)?\b\.?)"
"""'nº', 'n.º', 'núm.', 'número'…"""

# Credential value: after ':' or '=' anything; after a bare space only a token with a digit
# ("Usuario CH26X4512", but not "el usuario de la vía"). Closing punctuation is not part of it,
# so sentence boundaries survive the redaction.
_CREDENTIAL_VALUE = r"(?:\s*[:=]\s*|\s+(?=\S*\d))(?P<value>(?!\[)\S*[^\s.,;:)\]])"

_INSTITUTIONAL_DOMAINS = (
    "gob.es",
    "dgt.es",
    "gva.es",
    "gencat.cat",
    "juntadeandalucia.es",
    "xunta.gal",
    "euskadi.eus",
    "madrid.es",
    "comunidad.madrid",
    "carm.es",
    "jcyl.es",
    "aragon.es",
    "navarra.es",
    "larioja.org",
    "asturias.es",
    "cantabria.es",
    "caib.es",
    "gobiernodecanarias.org",
    "juntaex.es",
    "castillalamancha.es",
)
_FREE_MAIL_DOMAINS = re.compile(
    r"^(?:gmail|googlemail|hotmail|outlook|live|msn|yahoo|ymail|icloud|me|aol|proton|"
    r"protonmail|gmx|telefonica|movistar|orange|vodafone|ono|terra|wanadoo|yandex|zoho|"
    r"tutanota|mail)\.",
)
_ROLE_MAILBOXES = (
    "info",
    "informacion",
    "atencion",
    "registro",
    "sede",
    "policia",
    "multas",
    "sanciones",
    "tributos",
    "oac",
    "ayuntamiento",
    "ayto",
    "alcaldia",
    "secretaria",
    "recaudacion",
    "contacto",
)
_ROLE_MAILBOX = re.compile(rf"(?:{'|'.join(_ROLE_MAILBOXES)})(?:[._\-]|$)")
"""A whole role word, alone or followed by a separator: `sede@`, `atencion.ciudadano@`, but
not `sedeno.juan@`."""
_SERVICE_PHONE_PREFIXES = ("900", "901", "902")
_SERVICE_PHRASES = re.compile(r"\b(?:atencion al ciudadano|informacion|telefono de atencion)\b")
"""Folded phrases that mark a phone as the issuer's citizen-service line. Mentions of the
issuer itself ("Ayuntamiento", "Policía") are deliberately not a signal: a citizen's phone
often sits next to them."""
_SENTENCE_END = re.compile(r"[.!?;](?=\s|$)|[·|]")


def _fold(text: str) -> str:
    """Lower-case and strip accents, for keyword checks."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


def _sentence_of(match: re.Match[str]) -> str:
    """The sentence around the match, bounded by sentence punctuation or a line break."""
    text = match.string
    start = text.rfind("\n", 0, match.start()) + 1
    for end_mark in _SENTENCE_END.finditer(text, start, match.start()):
        start = end_mark.end()
    line_end = text.find("\n", match.end())
    end = line_end if line_end != -1 else len(text)
    end_mark = _SENTENCE_END.search(text, match.end(), end)
    if end_mark:
        end = end_mark.start()
    return text[start:end]


def _is_personal_iban(match: re.Match[str]) -> bool:
    return sum(c.isdigit() for c in match.group("value")) >= 8


def _is_personal_email(match: re.Match[str]) -> bool:
    local, _, domain = _fold(match.group("value")).partition("@")
    if any(domain == d or domain.endswith("." + d) for d in _INSTITUTIONAL_DOMAINS):
        return False
    if _FREE_MAIL_DOMAINS.match(domain):
        return True
    return not _ROLE_MAILBOX.match(local)


def _is_personal_phone(match: re.Match[str]) -> bool:
    digits = re.sub(r"\D", "", match.group("value"))
    if digits.startswith(("34", "0034")) and len(digits) > 9:
        digits = digits[-9:]
    if digits.startswith(_SERVICE_PHONE_PREFIXES):
        return False
    return not _SERVICE_PHRASES.search(_fold(_sentence_of(match)))


def _is_masked_id(match: re.Match[str]) -> bool:
    """A masked ID needs at least two asterisks and three visible digits."""
    value = match.group("value")
    return value.count("*") >= 2 and sum(c.isdigit() for c in value) >= 3


def _always(_match: re.Match[str]) -> bool:
    return True


@dataclass(frozen=True)
class _Rule:
    """One identifier pattern. Only the `value` group is replaced by the marker."""

    category: str
    pattern: re.Pattern[str]
    is_personal: Callable[[re.Match[str]], bool]


def _rule(
    category: str,
    pattern: str,
    flags: int = 0,
    is_personal: Callable[[re.Match[str]], bool] = _always,
) -> _Rule:
    return _Rule(category, re.compile(pattern, flags), is_personal)


# Order matters: specific patterns run before generic ones that could match part of them.
_RULES: tuple[_Rule, ...] = (
    # Spanish IBAN with any grouping of its 20 digits ("ES91 2100 0418 45 0200051332").
    _rule("IBAN", rf"{_START}(?P<value>ES ?\d{{2}}(?:[ -]?\d){{20}}){_END}", re.IGNORECASE),
    # Old 20-digit account number (CCC) without the country code.
    _rule("IBAN", rf"{_START}(?P<value>\d{{4}}[ -]?\d{{4}}[ -]?\d{{2}}[ -]?\d{{10}}){_END}"),
    _rule(
        "IBAN",
        rf"{_START}(?P<value>[A-Z]{{2}}\d{{2}}[A-Z0-9]{{11,30}}){_END}",
        is_personal=_is_personal_iban,
    ),
    _rule(
        "EMAIL",
        r"(?<![\w.%+\-\[])(?P<value>[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*"
        r"\.[A-Za-z]{2,})\b",
        is_personal=_is_personal_email,
    ),
    _rule("USUARIO", rf"\b(?:usuario|user|login){_CREDENTIAL_VALUE}", re.IGNORECASE),
    _rule(
        "CONTRASENA",
        r"\b(?:contrase[ñn]a|clave(?:\s+de\s+acceso)?|c[óo]digo\s+de\s+acceso|password|PIN)"
        rf"{_CREDENTIAL_VALUE}",
        re.IGNORECASE,
    ),
    _rule(
        "CSV",
        r"\b(?:CSV|c[óo]digo\s+seguro\s+de\s+verificaci[óo]n|"
        r"c[óo]digo\s+de\s+(?:validaci[óo]n|verificaci[óo]n))\b"
        r"(?:\s*\(CSV\))?\s*[:.=]?\s*"
        # One token with a digit, optionally followed by space-separated groups with a digit
        # ("1A2B 3C4D 5E6F").
        r"(?P<value>(?=[A-Z0-9\-]*\d)[A-Z0-9][A-Z0-9\-]{2,}[A-Z0-9]"
        r"(?:[ ](?=[A-Z]*\d)[A-Z0-9]{3,})*)\b",
        re.IGNORECASE,
    ),
    _rule(
        "EXPEDIENTE",
        r"\b(?:"
        rf"(?:expediente(?:\s+sancionador)?|expte\b\.?|exp\b\.?|ref\b\.?|referencia\b)"
        rf"(?:\s*{_NUMBER_SIGN})?\s*[:.]?"
        # "denuncia"/"boletín" are ordinary words: they need a number sign or a colon.
        rf"|(?:denuncia|bolet[íi]n)\b(?:\s*{_NUMBER_SIGN}\s*[:.]?|\s*:)"
        r")\s*"
        r"(?P<value>(?=[A-Z0-9/.\-]*\d)[A-Z0-9][A-Z0-9/.\-]{2,}[A-Z0-9])\b",
        re.IGNORECASE,
    ),
    # Payment references: the "Identificación" number of a payment slip (digits after a colon,
    # so "identificación del conductor" is not one) and the Tax Agency's settlement key.
    _rule(
        "REFERENCIA",
        r"\bidentificaci[óo]n\s*:\s*(?P<value>\d(?:[ .\-]?\d){5,})(?![\w/])",
        re.IGNORECASE,
    ),
    _rule(
        "REFERENCIA",
        r"\bclave\s+de\s+liquidaci[óo]n\s*:?\s*(?P<value>(?=[A-Z]*\d)[A-Z0-9]{6,})\b",
        re.IGNORECASE,
    ),
    # NIE before DNI: an old 7-digit DNI would match the NIE's digits.
    _rule(
        "NIE",
        rf"{_START}(?P<value>[XYZ][ .-]?\d{{7}}[ .-]?{_ID_LETTER}){_END}",
        re.IGNORECASE,
    ),
    _rule(
        "DNI",
        rf"{_START}(?P<value>{_DNI_DIGITS}[ -]?{_ID_LETTER}){_END}",
        re.IGNORECASE,
    ),
    # Without the check letter, only when labeled.
    _rule(
        "DNI",
        rf"\b(?:DNI|NIF|D\.N\.I\.?|N\.I\.F\.?)(?:\s*{_NUMBER_SIGN})?\s*[:.]?\s*"
        rf"(?P<value>{_DNI_DIGITS}){_END}",
        re.IGNORECASE,
    ),
    # Masked DNI/NIE as printed in official notifications ("***5137**", "X***5137*Z").
    _rule(
        "DNI",
        r"(?<![\w*\[])(?P<value>(?:[XYZ][ -]?)?[\d*]{6,10}(?:[ -]?" + _ID_LETTER + r")?)"
        r"(?![\w*])",
        re.IGNORECASE,
        is_personal=_is_masked_id,
    ),
    # Current format, with the optional prefix of mopeds (C), special vehicles (E) and
    # trailers (R).
    _rule(
        "MATRICULA",
        rf"{_START}(?P<value>(?:[CER][ -]?)?\d{{4}}[ -]?[BCDFGHJKLMNPRSTVWXYZ]{{3}}){_END}",
        re.IGNORECASE,
    ),
    _rule("MATRICULA", rf"{_START}(?P<value>(?:{_PROVINCES})[ -]?\d{{4}}[ -]?[A-Z]{{1,2}}){_END}"),
    _rule(
        "TELEFONO",
        r"(?<![\w\[/+])(?P<value>(?:(?:\+|00)34[ .-]?)?(?:"
        r"[6789]\d{2}[ .-]?\d{3}[ .-]?\d{3}|"
        r"[6789]\d{2}[ .-]?\d{2}[ .-]?\d{2}[ .-]?\d{2}|"
        r"[6789]\d[ .-]?\d{3}[ .-]?\d{2}[ .-]?\d{2}))(?![\w/]|[.,]\d)",
        is_personal=_is_personal_phone,
    ),
    _rule(
        "CP",
        r"(?<![\w\[/.,])(?P<value>(?:0[1-9]|[1-4]\d|5[0-2])\d{3})"
        r"(?![\w/]|[.,]\d|\s?(?:€|euros?\b|EUR\b))",
    ),
    # Labeled postal code, even glued to the label ("C.P.46380").
    _rule(
        "CP",
        r"\b(?:C\.\s?P\.|CP\b|c[óo]digo\s+postal)\s*:?\s*(?P<value>\d{5})(?!\d)",
        re.IGNORECASE,
    ),
)

# --- Public API ----------------------------------------------------------------------------


class PiiLeakDetected(Exception):
    """Raised when identifiers remain in text that is about to leave the server.

    The message only names categories and counts, never the values, so it can be logged.
    """

    def __init__(self, counts: dict[str, int]) -> None:
        self.counts = counts
        summary = ", ".join(f"{category} ({n})" for category, n in sorted(counts.items()))
        super().__init__(f"Identifiers remain after anonymization: {summary}")


def _canonical(value: str) -> str:
    return re.sub(r"[\s.\-]", "", value).upper()


_EXISTING_MARKER = re.compile(r"\[(?P<category>[A-Z]+)_(?P<number>\d+)\]")
"""A marker already in the input text (the eval corpus comes anonymized)."""


@dataclass
class _MarkerTable:
    """Markers assigned in one document, numbered after those already present in its text."""

    offsets: dict[str, int]
    """Category → highest number already used in the input text (`{"DIRECCION": 1}`)."""
    seen: dict[str, dict[str, str]] = field(default_factory=dict)
    """Category → canonical value → marker (`{"DNI": {"12345678Z": "[DNI_1]"}}`)."""

    @classmethod
    def for_text(cls, text: str) -> "_MarkerTable":
        offsets: dict[str, int] = {}
        for match in _EXISTING_MARKER.finditer(text):
            category, number = match["category"], int(match["number"])
            offsets[category] = max(offsets.get(category, 0), number)
        return cls(offsets=offsets)

    def marker_for(self, category: str, value: str) -> str:
        seen = self.seen.setdefault(category, {})
        key = _canonical(value)
        if key not in seen:
            seen[key] = f"[{category}_{self.offsets.get(category, 0) + len(seen) + 1}]"
        return seen[key]

    def counts(self) -> dict[str, int]:
        """New values detected per category; markers already in the text do not count."""
        return {category: len(seen) for category, seen in self.seen.items() if seen}

    def known(self) -> list[tuple[str, str]]:
        """Every (canonical value, marker) pair assigned so far."""
        return [(key, marker) for seen in self.seen.values() for key, marker in seen.items()]


def anonymize(document: Document) -> AnonymizedDocument:
    """Full step 2: identifier rules, then names and addresses (NER), then propagation.

    The NER layer runs on text the rules have already redacted, so it never sees an ID.
    """
    markers = _MarkerTable.for_text(document.text)
    text = _apply_rules(document.text, markers)
    text = _apply_entities(text, markers)
    text = _propagate(text, markers)
    return AnonymizedDocument(text=text, entity_counts=markers.counts())


def redact_identifiers(text: str) -> AnonymizedDocument:
    """Replace every formatted identifier with a numbered, consistent marker (rules only)."""
    markers = _MarkerTable.for_text(text)
    text = _propagate(_apply_rules(text, markers), markers)
    return AnonymizedDocument(text=text, entity_counts=markers.counts())


def _apply_entities(text: str, markers: _MarkerTable) -> str:
    """Replace names and addresses found by `ner.find_entities`, numbered in reading order."""
    pieces: list[str] = []
    position = 0
    for entity in find_entities(text):
        pieces.append(text[position : entity.start])
        pieces.append(markers.marker_for(entity.category, text[entity.start : entity.end]))
        position = entity.end
    pieces.append(text[position:])
    return "".join(pieces)


def _apply_rules(text: str, markers: _MarkerTable) -> str:
    """Replace the `value` group of every rule match with its marker."""
    for rule in _RULES:

        def replace(match: re.Match[str], rule: _Rule = rule) -> str:
            if not rule.is_personal(match):
                return match.group(0)
            marker = markers.marker_for(rule.category, match.group("value"))
            start, end = match.span("value")
            offset = match.start()
            whole = match.group(0)
            return whole[: start - offset] + marker + whole[end - offset :]

        text = rule.pattern.sub(replace, text)
    return text


_MIN_PROPAGATED_LENGTH = 4
"""Shorter values ("PIN: 12") are not propagated: they would wipe ordinary numbers."""


def _propagate(text: str, markers: _MarkerTable) -> str:
    """Replace every other occurrence of an already detected value, even without a label.

    "Nº DE EXPEDIENTE: 52731964" teaches the value, so "denuncia-52731964" is redacted too.
    Occurrences may differ in spaces, dots and hyphens ("1234 BCD" / "1234BCD").
    """
    known = [(key, marker) for key, marker in markers.known() if len(key) >= _MIN_PROPAGATED_LENGTH]
    # Longest first, so a value that contains another one is replaced whole.
    for key, marker in sorted(known, key=lambda item: len(item[0]), reverse=True):
        body = r"[\s.\-]?".join(re.escape(char) for char in key)
        pattern = re.compile(rf"(?<![\w\[*])(?:{body})(?![\w\]*])", re.IGNORECASE)
        text = pattern.sub(marker, text)
    return text


def find_identifiers(text: str) -> dict[str, int]:
    """Count the identifiers the rules still detect in `text`, per category."""
    counts: dict[str, int] = {}
    for rule in _RULES:
        n = sum(1 for match in rule.pattern.finditer(text) if rule.is_personal(match))
        if n:
            counts[rule.category] = counts.get(rule.category, 0) + n
    return counts


def assert_clean(text: str) -> None:
    """Safety check before any external call: raise if any rule still detects an identifier."""
    counts = find_identifiers(text)
    if counts:
        raise PiiLeakDetected(counts)
