"""Second anonymization layer: person names and free-form addresses (ADR 003).

Two detectors feed the same list of spans:

- Presidio with the Spanish spaCy model, restricted to people (`PER` → `NOMBRE`). Places and
  organizations (`LOC`, `ORG`, `MISC`) are ignored: a town or a body does not identify the
  recipient, and keeping them preserves who issued the letter.
- Own patterns for what spaCy misses in these letters: values after a label (`Nombre:`,
  `Titular:`, `Domicilio:`…), names after a courtesy title (`D.`, `Dña.`), names in upper case
  ("GARCÍA LÓPEZ, MARÍA") and street addresses (`C/ …, 12`, `Avda. … nº 3`, `Plaza … s/n`).

Names that contain a public-entity term (`_PUBLIC_TERMS`: "Ayuntamiento", "Alcalde", "Policía
Local"…) are dropped, so the issuing body and its offices are never redacted. Spans that
overlap a marker of the rule layer (`[DNI_1]`) are dropped too.

This module only finds spans; numbering and replacement live in `anonymize.py`.
"""

import re
import unicodedata
from dataclasses import dataclass
from functools import cache

from presidio_analyzer import AnalyzerEngine, RecognizerRegistry
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_analyzer.predefined_recognizers import SpacyRecognizer

SPACY_MODEL = "es_core_news_md"
"""Chosen over `lg` after measuring memory and quality (see `docs/02-arquitectura.md`)."""

NAME = "NOMBRE"
ADDRESS = "DIRECCION"

_LANGUAGE = "es"
_MIN_SCORE = 0.5


@dataclass(frozen=True)
class Entity:
    """A detected span of `text[start:end]`."""

    category: str
    start: int
    end: int


# --- Presidio + spaCy ----------------------------------------------------------------------


@cache
def build_analyzer() -> AnalyzerEngine:
    """Presidio analyzer with the Spanish model and only the person recognizer.

    Built once per process: loading the spaCy model takes seconds.
    """
    provider = NlpEngineProvider(
        nlp_configuration={
            "nlp_engine_name": "spacy",
            "models": [{"lang_code": _LANGUAGE, "model_name": SPACY_MODEL}],
        }
    )
    registry = RecognizerRegistry(supported_languages=[_LANGUAGE])
    registry.add_recognizer(
        SpacyRecognizer(supported_language=_LANGUAGE, supported_entities=["PERSON"])
    )
    return AnalyzerEngine(
        nlp_engine=provider.create_engine(),
        registry=registry,
        supported_languages=[_LANGUAGE],
    )


_CAPITALIZED = re.compile(r"\b[A-ZÁÉÍÓÚÜÑ][\wÁÉÍÓÚÜÑáéíóúüñ]")


_FIELD_BREAK = re.compile(r"[\n|;·]")


def _spacy_names(text: str) -> list[Entity]:
    """People found by spaCy, cut at the end of the field, with two or more capitalized words.

    spaCy may run a name into the next line ("Ana Gil\\nPlazo…"): the span is cut at the first
    line break or field separator, so the next label survives. A single word ("Garantías",
    "Administraciones") is usually a false positive; a lone first name after a label is
    caught by the patterns instead. Spans with a public-entity term are dropped.
    """
    results = build_analyzer().analyze(
        text=text, language=_LANGUAGE, entities=["PERSON"], score_threshold=_MIN_SCORE
    )
    entities: list[Entity] = []
    for result in results:
        value = text[result.start : result.end]
        cut = _FIELD_BREAK.search(value)
        end = result.start + cut.start() if cut else result.end
        value = text[result.start : end]
        if len(_CAPITALIZED.findall(value)) >= 2 and not _is_not_a_name(value, anchored=False):
            entities.append(Entity(NAME, result.start, end))
    return entities


# --- Own patterns --------------------------------------------------------------------------

_UPPER = "A-ZÁÉÍÓÚÜÑ"
_LETTER = "A-Za-zÁÉÍÓÚÜÑáéíóúüñ"
_PARTICLE = r"(?:de|del|la|las|los|y|i|DE|DEL|LA|LAS|LOS|Y|I)"
_WORD = rf"[{_UPPER}][{_LETTER}'’\-]*"
"""A capitalized (or upper-case) word."""
_NAME_WORD = rf"(?!(?:DNI|NIF|NIE)\b){_WORD}"
"""A capitalized word that is not an ID label ("Titular: DNI [DNI_1]" has no name)."""
_ABBREVIATION = rf"[{_UPPER}][{_LETTER}]{{0,3}}\."
"""An abbreviation inside a street name: "Dr.", "Sta.", "S."."""
_FULL_NAME = rf"{_NAME_WORD}(?:,?[ \t]+(?:{_PARTICLE}[ \t]+)*{_NAME_WORD}){{0,5}}"
"""One to six capitalized words, with particles ("de la") and an optional comma
("GARCÍA LÓPEZ, MARÍA"). Stays on one line."""

_NAME_LABEL = re.compile(
    r"(?:^|(?<=[;|·]))[ \t]*"
    r"(?i:Nombre(?:[ \t]+y[ \t]+apellidos)?|Apellidos[ \t]+y[ \t]+nombre|Titular|"
    r"Interesad[oa]|Destinatari[oa]|Denunciad[oa]|Conductor(?:a)?|Remitente|"
    r"Recurrente|Deudor(?:a)?)"
    rf"[ \t]*:[ \t]*(?P<value>{_FULL_NAME})",
    re.MULTILINE,
)
"""A name after a field label that opens a field: at the start of a line or after `;`, `|`
or `·` ("HECHO DENUNCIADO: CIRCULAR A…" is not a name). The label is case-insensitive; the
name must be capitalized."""

_TITLE = re.compile(
    rf"(?<![{_LETTER}.])(?:D\.ª|Dª|Dña\.|D\.|Don|Doña|Sr\.|Sra\.)[ \t]+"
    rf"(?P<value>{_NAME_WORD}(?:[ \t]+(?:{_PARTICLE}[ \t]+)*{_NAME_WORD}){{1,4}})"
)
"""A name of two or more words after a courtesy title ("D. Juan Pérez Martín")."""

_SIGNATURE = re.compile(rf"\bFdo\.?[ \t]*:?[ \t]*(?P<value>{_FULL_NAME})")
"""The signer ("Fdo.: Ana Ruiz Soler"). Offices ("Fdo.: El Alcalde") fall to `_PUBLIC_TERMS`."""

_COMMON_STREET_TYPES = (
    r"C/",
    r"Calle",
    r"Avda\.?",
    r"Avenida",
    r"Av\.",
    r"Plaza",
    r"Plza\.?",
    r"Pza\.?",
    r"Paseo",
    r"Camino",
    r"Ctra\.",
    r"Carretera",
)
"""Matched in any case ("con domicilio en calle de las Flores 3")."""
_OTHER_STREET_TYPES = (
    r"Pl\.",
    r"P[º°]",
    r"Travesía",
    r"Ronda",
    r"Urbanización",
    r"Urb\.",
    r"Partida",
    r"Pasaje",
    r"Glorieta",
)
"""Also ordinary words ("la partida presupuestaria 2026"): capitalized or upper case only."""
_STREET_TYPE = f"(?i:{'|'.join(_COMMON_STREET_TYPES)})|" + "|".join(
    _OTHER_STREET_TYPES + tuple(t.upper() for t in _OTHER_STREET_TYPES)
)
_STREET_NUMBER = (
    r"(?:n[º°o]\.?|núm\.?|número)?[ \t]*\d{1,4}(?:[A-Za-z]|[ \t][A-Z])?(?![\w/])|[sS]/[nN]"
)
"""Street number, with a letter glued ("12b") or a capital after a space ("12 B")."""
_FLOOR = (
    r"(?:,?[ \t]*(?:\d{1,2}[ \t]?[º°ª]|bajo|[áa]tico|pta\.?|puerta|esc\.?)"
    r"(?:[ \t]*[A-Za-z0-9]{1,2}(?!\w))?)"
)
"""Floor and door: ", 3º B", ", bajo", ", pta. 4"."""
_STREET = re.compile(
    rf"(?<![{_LETTER}])(?P<value>(?:{_STREET_TYPE})[ \t]*"
    rf"(?:(?:{_PARTICLE}|{_ABBREVIATION}|{_WORD})[ \t]+){{0,6}}?"
    rf"(?:{_WORD}|{_ABBREVIATION})"
    rf",?[ \t]*(?:{_STREET_NUMBER}){_FLOOR}*)"
)
"""Street type + name + number or "s/n", with optional floor and door."""

_ADDRESS_LABEL = re.compile(
    r"\b(?:Domicilio(?:[ \t]+a[ \t]+efectos[ \t]+de[ \t]+notificaciones)?|"
    r"Direcci[óo]n(?:[ \t]+postal)?)[ \t]*:[ \t]*"
    r"(?P<value>(?!\[)[^\n|\[]*[^\s|\[,;.])",
    re.IGNORECASE,
)
"""Everything after "Domicilio:" up to the end of the line, a `|` or a marker (`[CP_1]`)."""

_PLACE_LABEL = re.compile(
    r"\bLugar(?:[ \t]+de[ \t]+(?:la[ \t]+)?(?:infracci[óo]n|denuncia|los[ \t]+hechos))?"
    r"[ \t]*:[ \t]*$",
    re.IGNORECASE,
)
"""Where the offense happened is not the recipient's address: it is kept."""

_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (NAME, _NAME_LABEL),
    (NAME, _TITLE),
    (NAME, _SIGNATURE),
    (ADDRESS, _ADDRESS_LABEL),
    (ADDRESS, _STREET),
)


def _pattern_entities(text: str) -> list[Entity]:
    entities: list[Entity] = []
    for category, pattern in _PATTERNS:
        for match in pattern.finditer(text):
            start, end = match.span("value")
            if category == ADDRESS and _PLACE_LABEL.search(_line_before(text, start)):
                continue
            if category == NAME and _is_not_a_name(match.group("value"), anchored=True):
                continue
            entities.append(Entity(category, start, end))
    return entities


def _line_before(text: str, position: int) -> str:
    return text[text.rfind("\n", 0, position) + 1 : position]


# --- Exceptions ----------------------------------------------------------------------------

_OFFICES_AND_BODIES = (
    # Offices.
    "alcalde",
    "alcaldesa",
    "alcaldia",
    "concejal",
    "concejala",
    "concejalia",
    "instructor",
    "instructora",
    "inspector",
    "inspectora",
    "agente",
    "secretario",
    "secretaria",
    "interventor",
    "interventora",
    "presidente",
    "presidenta",
    "jefe",
    "jefa",
    "director",
    "directora",
    "delegado",
    "delegada",
    "subdelegado",
    "subdelegada",
    # Bodies.
    "ayuntamiento",
    "ajuntament",
    "policia",
    "guardia civil",
    "trafico",
    "dgt",
    "jefatura",
    "direccion general",
    "subdelegacion",
    "delegacion",
    "diputacion",
    "generalitat",
    "ministerio",
    "agencia tributaria",
    "recaudacion",
    "tesoreria",
    "juzgado",
    "tribunal",
    "sede electronica",
)
"""Public offices and bodies. After a person cue ("D.", "Fdo.:") only these count, and only at
the start: "Fdo.: El Alcalde" is kept, "D. Pedro Junta Ramos" is redacted."""

_PUBLIC_TERMS = (
    *_OFFICES_AND_BODIES,
    # Bodies whose name is also a common surname or word: only for spaCy spans.
    "junta",
    "gobierno",
    "hacienda",
    "registro",
    # Legal references that spaCy sometimes tags as people.
    "ley",
    "real decreto",
    "decreto",
    "reglamento",
    "texto refundido",
    "boe",
    "constitucion",
    "anexo",
    "articulo",
)
_PUBLIC_TERM = re.compile(rf"\b(?:{'|'.join(_PUBLIC_TERMS)})\b")


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


_PUBLIC_START = re.compile(rf"^(?:(?:el|la|los|las)\s+)?(?:{'|'.join(_OFFICES_AND_BODIES)})\b")

_NOT_NAMES = frozenset({"fdo", "firmado", "atentamente", "notifiquese", "interesado"})
"""Words of the letter that spaCy tags as a person when they stand alone."""

_NOT_NAME_WORDS = frozenset(
    {
        "identificado",
        "identificada",
        "desconocido",
        "desconocida",
        "conductor",
        "conductora",
        "titular",
        "consta",
        "ninguno",
        "ninguna",
    }
)
"""A value made only of these words (and "no") is a status, not a name ("Conductor: NO
IDENTIFICADO"). One of them inside a name ("Juan Consta Ruiz") does not count."""


def is_public_entity(value: str) -> bool:
    """True if a detected name contains a public body, office or legal reference."""
    return bool(_PUBLIC_TERM.search(_fold(value)))


def _is_not_a_name(value: str, *, anchored: bool) -> bool:
    """Whether a detected name is not a person.

    `anchored` spans come after a person cue (`D.`, `Interesado:`, `Fdo.:`): they are only
    public when they start with the office ("El Alcalde"), so a surname such as "Junta" or
    "Ley" is still redacted. spaCy spans have no such cue: any public term discards them.
    """
    folded = _fold(value.strip())
    words = set(re.findall(r"\w+", folded))
    if folded in _NOT_NAMES or (words & _NOT_NAME_WORDS and words <= _NOT_NAME_WORDS | {"no"}):
        return True
    if anchored:
        return bool(_PUBLIC_START.match(folded))
    return is_public_entity(value)


# --- Public API ----------------------------------------------------------------------------

_MARKER = re.compile(r"\[[A-Z]+_\d+\]")


def _trim(text: str, entity: Entity) -> Entity | None:
    """Strip surrounding spaces and punctuation; drop spans too short to be data."""
    value = text[entity.start : entity.end]
    stripped = value.strip(" \t\n,;:.-")
    if len(stripped) < 3:
        return None
    start = entity.start + value.index(stripped)
    return Entity(entity.category, start, start + len(stripped))


def _overlaps(entity: Entity, start: int, end: int) -> bool:
    return entity.start < end and start < entity.end


def find_entities(text: str) -> list[Entity]:
    """Names and addresses in `text`, without overlaps and in document order.

    Spans touching a marker of the rule layer (`[DNI_1]`) are dropped. When two spans overlap
    the longest one wins (an address contains "Dr. Cajal").
    """
    markers = [match.span() for match in _MARKER.finditer(text)]
    candidates: list[Entity] = []
    for entity in _pattern_entities(text) + _spacy_names(text):
        trimmed = _trim(text, entity)
        if trimmed is None or any(_overlaps(trimmed, *span) for span in markers):
            continue
        candidates.append(trimmed)

    chosen: list[Entity] = []
    for entity in sorted(candidates, key=lambda e: (-(e.end - e.start), e.start)):
        if all(entity.end <= other.start or entity.start >= other.end for other in chosen):
            chosen.append(entity)
    return sorted(chosen, key=lambda e: e.start)
