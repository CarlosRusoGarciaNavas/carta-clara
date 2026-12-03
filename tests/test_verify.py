"""Tests for quote verification (step 5)."""

import ast
import inspect
from typing import Any

import pytest

import carta_clara.verify as verify_module
from carta_clara.schemas import DropReason, Explanation, VerdictAction
from carta_clara.verify import REVIEW_SENTENCE, normalize, verify

# Fictional, anonymized letter inspired by case 01 (fine with several options). Line breaks,
# indentation, a hyphenated word and typographic quotes mimic text extracted from a PDF.
SOURCE = """AYUNTAMIENTO DE [MUNICIPIO_1]
Expediente [EXPEDIENTE_1]. SANCIÓN: 100 €. PUNTOS: 0.
Podrá ABONARLA con el 50% de bonifica-
ción en el plazo de 20 DIAS NATURALES.
Asimismo, puede presentar ALEGACIONES o proponer o aportar las pruebas oportunas en el plazo
de VEINTE DIAS
   NATURALES en el “Registro del Ayuntamiento” o en su sede electrónica.
"""

# Fictional, anonymized fragment inspired by case 02 (favorable resolution).
SOURCE_FAVORABLE = """RESUELVO: Que NO se prosiga con el expediente sancionador, procediendo al
archivo de las actuaciones sin más trámite. Contra esta resolución cabe recurso
contencioso-
administrativo en el plazo de dos meses.
"""


def _explanation(**overrides: Any) -> Explanation:
    data: dict[str, Any] = {
        "verdict": {
            "action": "si",
            "sentence": "Tienes que elegir qué hacer con la multa.",
            "quote": "Podrá ABONARLA con el 50% de bonificación",
        },
        "what_it_is": "Denuncia de tráfico del Ayuntamiento.",
        "options": [
            {
                "description": "Pagar con reducción del 50 %.",
                "deadline_text": "20 DIAS NATURALES",
                "exclusive": True,
                "quote": "con el 50% de bonificación en el plazo de 20 DIAS NATURALES",
            }
        ],
        "amount": {"value": "100 €", "quote": "SANCIÓN: 100 €"},
        "points": None,
        "where": [{"channel": "Sede electrónica", "quote": "en su sede electrónica"}],
        "appeals": [],
        "not_stated": ["La carta no indica la cuenta bancaria."],
    }
    data.update(overrides)
    return Explanation.model_validate(data)


def _option(quote: str, deadline_text: str | None = None) -> dict[str, Any]:
    return {
        "description": "Presentar alegaciones.",
        "deadline_text": deadline_text,
        "exclusive": True,
        "quote": quote,
    }


def _kept_option_quotes(quote: str, source: str = SOURCE) -> list[str]:
    return [o.quote for o in verify(_explanation(options=[_option(quote)]), source).options]


# --- Accepted quotes ------------------------------------------------------------------------


def test_exact_quotes_are_kept() -> None:
    explanation = _explanation()

    result = verify(explanation, SOURCE)

    assert result.dropped_items == []
    assert result.verdict.action == VerdictAction.YES
    assert result.verdict.quote == explanation.verdict.quote
    assert result.options == explanation.options
    assert result.amount == explanation.amount
    assert result.where == explanation.where
    assert result.what_it_is == explanation.what_it_is
    assert result.not_stated == explanation.not_stated


@pytest.mark.parametrize(
    "quote",
    [
        # Different line breaks and spacing.
        "aportar las pruebas oportunas en el plazo de VEINTE DIAS NATURALES",
        # Word hyphenated across a line break ("bonifica-\nción").
        "con el 50% de bonificación en el plazo",
        # Case and accents only.
        "plazo de 20 días naturales",
        "sancion: 100 €",
        # Typographic vs straight quotes.
        'en el "Registro del Ayuntamiento"',
    ],
)
def test_quote_differing_only_in_format_is_kept(quote: str) -> None:
    assert _kept_option_quotes(quote) == [quote]


def test_hyphenated_compound_across_line_break_is_kept() -> None:
    quote = "recurso contencioso-administrativo en el plazo de dos meses"

    assert _kept_option_quotes(quote, SOURCE_FAVORABLE) == [quote]


def test_quote_with_its_negation_is_kept() -> None:
    quote = "NO se prosiga con el expediente sancionador"

    assert _kept_option_quotes(quote, SOURCE_FAVORABLE) == [quote]


# --- Dropped quotes -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("quote", "source"),
    [
        # Invented.
        ("deberá pagar un recargo del 20% si no paga en 10 días", SOURCE),
        # Paraphrased.
        ("tiene 20 días para pagar con un 50 % de descuento", SOURCE),
        # Number changed.
        ("en el plazo de 30 DIAS NATURALES", SOURCE),
        # Amount changed.
        ("SANCIÓN: 1000 €", SOURCE),
        # Truncated inside a number ("100" → "10").
        ("SANCIÓN: 10", SOURCE),
        # Negation removed.
        ("se prosiga con el expediente sancionador", SOURCE_FAVORABLE),
    ],
)
def test_quote_that_is_not_in_the_letter_is_dropped(quote: str, source: str) -> None:
    result = verify(_explanation(options=[_option(quote)]), source)

    assert result.options == []
    assert [(d.field, d.quote) for d in result.dropped_items if d.field.startswith("options")] == [
        ("options[0]", quote)
    ]


def test_number_split_by_hyphen_at_line_end_is_not_joined() -> None:
    source = "Dispone de un plazo de 10-\n15 DIAS para alegar."

    assert _kept_option_quotes("plazo de 1015 DIAS", source) == []
    assert _kept_option_quotes("plazo de 10- 15 DIAS", source) == ["plazo de 10- 15 DIAS"]


def test_only_the_unverified_item_is_dropped() -> None:
    invented = "deberá pagar un recargo del 20% si no paga en 10 días"
    options = [_option("Registro del Ayuntamiento"), _option(invented)]

    result = verify(_explanation(options=options), SOURCE)

    assert [o.quote for o in result.options] == ["Registro del Ayuntamiento"]
    assert [(d.field, d.quote) for d in result.dropped_items] == [("options[1]", invented)]


def test_amount_with_changed_value_is_dropped() -> None:
    amount = {"value": "1000 €", "quote": "SANCIÓN: 1000 €"}

    result = verify(_explanation(amount=amount), SOURCE)

    assert result.amount is None
    assert [(d.field, d.reason) for d in result.dropped_items] == [
        ("amount", DropReason.QUOTE_NOT_FOUND)
    ]


# --- Displayed value must come from its own quote -------------------------------------------

DEADLINE_QUOTE = "con el 50% de bonificación en el plazo de 20 DIAS NATURALES"


def test_amount_not_in_its_quote_is_dropped() -> None:
    amount = {"value": "1000 €", "quote": "SANCIÓN: 100 €"}

    result = verify(_explanation(amount=amount), SOURCE)

    assert result.amount is None
    assert [(d.field, d.reason) for d in result.dropped_items] == [
        ("amount", DropReason.VALUE_NOT_IN_QUOTE)
    ]


def test_points_not_in_their_quote_are_dropped() -> None:
    points = {"value": "4", "quote": "PUNTOS: 0"}

    result = verify(_explanation(points=points), SOURCE)

    assert result.points is None
    assert [(d.field, d.reason) for d in result.dropped_items] == [
        ("points", DropReason.VALUE_NOT_IN_QUOTE)
    ]


def test_deadline_not_in_its_quote_is_dropped() -> None:
    options = [_option(DEADLINE_QUOTE, deadline_text="30 días naturales")]

    result = verify(_explanation(options=options), SOURCE)

    assert result.options == []
    assert [(d.field, d.reason) for d in result.dropped_items] == [
        ("options[0]", DropReason.VALUE_NOT_IN_QUOTE)
    ]


def test_deadline_in_its_quote_is_kept() -> None:
    options = [_option(DEADLINE_QUOTE, deadline_text="20 días naturales")]

    result = verify(_explanation(options=options), SOURCE)

    assert [o.deadline_text for o in result.options] == ["20 días naturales"]
    assert result.dropped_items == []


def test_appeal_deadline_not_in_its_quote_is_dropped() -> None:
    quote = "recurso contencioso-administrativo en el plazo de dos meses"
    appeal = {"kind": "contencioso-administrativo", "optional": True, "quote": quote}
    appeals = [{**appeal, "deadline_text": "dos meses"}, {**appeal, "deadline_text": "un mes"}]

    result = verify(_explanation(appeals=appeals), SOURCE_FAVORABLE)

    assert [a.deadline_text for a in result.appeals] == ["dos meses"]
    assert ("appeals[1]", DropReason.VALUE_NOT_IN_QUOTE) in [
        (d.field, d.reason) for d in result.dropped_items
    ]


# --- Verdict --------------------------------------------------------------------------------


def test_verdict_no_with_false_quote_becomes_review() -> None:
    verdict = {
        "action": "no",
        "sentence": "No tienes que hacer nada.",
        "quote": "procediendo al archivo de las actuaciones sin más trámite",
    }

    result = verify(_explanation(verdict=verdict), SOURCE)

    assert result.verdict.action == VerdictAction.REVIEW
    assert result.verdict.sentence == REVIEW_SENTENCE
    assert result.verdict.quote is None
    assert [d.field for d in result.dropped_items] == ["verdict"]


# --- Normalization and isolation ------------------------------------------------------------


def test_normalize_unifies_case_accents_quotes_and_whitespace() -> None:
    assert normalize("  «DÍAS»\n\tNaturales — “ya” ") == '"dias" naturales - "ya"'


def test_verify_does_not_depend_on_llm_modules() -> None:
    tree = ast.parse(inspect.getsource(verify_module))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    forbidden = {"anthropic", "rapidfuzz", "carta_clara.extract", "carta_clara.classify"}
    assert not imported & forbidden
