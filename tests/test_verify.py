"""Tests for quote verification (step 5)."""

import ast
import inspect
from typing import Any

import pytest

import carta_clara.verify as verify_module
from carta_clara.schemas import DropReason, Explanation, VerdictAction
from carta_clara.verify import (
    REVIEW_SENTENCE,
    WHAT_IT_IS_FALLBACK,
    figures,
    figures_in,
    normalize,
    verify,
)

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

VALID_OPTION = _option("puede presentar ALEGACIONES")
"""An option that always verifies, so a "si" verdict keeps a backing action."""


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
    options = [_option(DEADLINE_QUOTE, deadline_text="30 días naturales"), VALID_OPTION]

    result = verify(_explanation(options=options), SOURCE)

    assert [o.quote for o in result.options] == [VALID_OPTION["quote"]]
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


def test_verdict_yes_with_all_options_dropped_becomes_review() -> None:
    options = [_option("presentar ALEGACIONES en el plazo de TREINTA DIAS")]

    result = verify(_explanation(options=options), SOURCE)

    assert result.options == []
    assert result.verdict.action == VerdictAction.REVIEW
    assert result.verdict.sentence == REVIEW_SENTENCE
    assert result.verdict.quote is None
    assert [(d.field, d.reason) for d in result.dropped_items] == [
        ("options[0]", DropReason.QUOTE_NOT_FOUND),
        ("verdict", DropReason.NO_VERIFIED_OPTIONS),
    ]


def test_verdict_yes_without_options_becomes_review() -> None:
    result = verify(_explanation(options=[]), SOURCE)

    assert result.verdict.action == VerdictAction.REVIEW
    assert [(d.field, d.reason) for d in result.dropped_items] == [
        ("verdict", DropReason.NO_VERIFIED_OPTIONS)
    ]


def test_verdict_yes_with_one_verified_option_is_kept() -> None:
    options = [_option("presentar ALEGACIONES en el plazo de TREINTA DIAS"), VALID_OPTION]

    result = verify(_explanation(options=options), SOURCE)

    assert result.verdict.action == VerdictAction.YES


def test_verdict_no_without_options_is_kept() -> None:
    verdict = {
        "action": "no",
        "sentence": "No tienes que hacer nada.",
        "quote": "procediendo al archivo de las actuaciones sin más trámite",
    }

    explanation = _explanation(verdict=verdict, options=[], amount=None, where=[])

    result = verify(explanation, SOURCE_FAVORABLE)

    assert result.verdict.action == VerdictAction.NO
    assert result.dropped_items == []


# --- Figures in free-text fields --------------------------------------------------------------


def _described_option(description: str, quote: str = DEADLINE_QUOTE) -> dict[str, Any]:
    return {"description": description, "deadline_text": None, "exclusive": True, "quote": quote}


def test_option_with_a_figure_not_in_its_quote_is_dropped() -> None:
    options = [_described_option("Pagar con un 50 % de descuento (50,00 €)."), VALID_OPTION]

    result = verify(_explanation(options=options), SOURCE)

    assert [o.quote for o in result.options] == [VALID_OPTION["quote"]]
    assert [(d.field, d.reason) for d in result.dropped_items] == [
        ("options[0]", DropReason.FIGURE_NOT_IN_QUOTE)
    ]


@pytest.mark.parametrize(
    "description",
    [
        "Pagar con un 50 % de descuento en 20 días naturales.",  # "50 %" vs "50%"
        "Pagar con descuento en veinte días naturales.",  # "veinte" vs "20"
        "Pagar con descuento sin más cifras.",
    ],
)
def test_option_whose_figures_are_in_its_quote_is_kept(description: str) -> None:
    result = verify(_explanation(options=[_described_option(description)]), SOURCE)

    assert [o.description for o in result.options] == [description]
    assert result.dropped_items == []


def test_option_figure_found_elsewhere_in_the_letter_is_still_dropped() -> None:
    # "100" is in the letter ("SANCIÓN: 100 €") but not in this option's quote.
    options = [_described_option("Pagar 100 € sin descuento.")]

    result = verify(_explanation(options=options), SOURCE)

    assert result.options == []


def test_verdict_sentence_with_a_figure_not_in_the_letter_becomes_review() -> None:
    verdict = {
        "action": "si",
        "sentence": "Sí: tienes que elegir qué hacer en 30 días naturales.",
        "quote": "Podrá ABONARLA con el 50% de bonificación",
    }

    result = verify(_explanation(verdict=verdict), SOURCE)

    assert result.verdict.action == VerdictAction.REVIEW
    assert result.verdict.sentence == REVIEW_SENTENCE
    assert result.verdict.quote is None
    assert [(d.field, d.reason) for d in result.dropped_items] == [
        ("verdict.sentence", DropReason.FIGURE_NOT_IN_LETTER)
    ]


def test_verdict_sentence_with_figures_from_the_letter_is_kept() -> None:
    sentence = "Sí: tienes que elegir qué hacer en 20 días naturales (multa de 100 €)."
    verdict = {"action": "si", "sentence": sentence, "quote": "Podrá ABONARLA con el 50%"}

    result = verify(_explanation(verdict=verdict), SOURCE)

    assert result.verdict.action == VerdictAction.YES
    assert result.verdict.sentence == sentence
    assert result.dropped_items == []


def test_what_it_is_with_a_figure_not_in_the_letter_is_replaced_and_verdict_reviewed() -> None:
    verdict = {
        "action": "no",
        "sentence": "No tienes que hacer nada.",
        "quote": "NO se prosiga con el expediente sancionador",
    }
    what_it_is = "Resolución que archiva una multa de 200 € del 15/11/2025."

    result = verify(_explanation(verdict=verdict, what_it_is=what_it_is), SOURCE_FAVORABLE)

    assert result.verdict.action == VerdictAction.REVIEW
    assert result.verdict.sentence == REVIEW_SENTENCE
    assert result.what_it_is == WHAT_IT_IS_FALLBACK
    assert ("what_it_is", DropReason.FIGURE_NOT_IN_LETTER) in [
        (d.field, d.reason) for d in result.dropped_items
    ]


def test_what_it_is_with_figures_from_the_letter_is_kept() -> None:
    what_it_is = "Denuncia con una multa de 100 € y un descuento del 50 %."

    result = verify(_explanation(what_it_is=what_it_is), SOURCE)

    assert result.what_it_is == what_it_is
    assert result.verdict.action == VerdictAction.YES


def test_channel_with_a_figure_not_in_its_quote_is_dropped() -> None:
    where = [
        {"channel": "Sede electrónica", "quote": "en su sede electrónica"},
        {"channel": "Teléfono 900 123 456", "quote": "en su sede electrónica"},
    ]

    result = verify(_explanation(where=where), SOURCE)

    assert [c.channel for c in result.where] == ["Sede electrónica"]
    assert [(d.field, d.reason) for d in result.dropped_items] == [
        ("where[1]", DropReason.FIGURE_NOT_IN_QUOTE)
    ]


def test_appeal_kind_with_a_figure_not_in_its_quote_is_dropped() -> None:
    quote = "recurso contencioso-administrativo en el plazo de dos meses"
    appeal = {"deadline_text": "dos meses", "optional": True, "quote": quote}
    appeals = [
        {**appeal, "kind": "contencioso-administrativo (2 meses)"},
        {**appeal, "kind": "contencioso-administrativo (art. 46)"},
    ]

    result = verify(_explanation(appeals=appeals), SOURCE_FAVORABLE)

    assert [a.kind for a in result.appeals] == ["contencioso-administrativo (2 meses)"]
    assert ("appeals[1]", DropReason.FIGURE_NOT_IN_QUOTE) in [
        (d.field, d.reason) for d in result.dropped_items
    ]


def test_not_stated_line_with_a_figure_not_in_the_letter_is_removed() -> None:
    not_stated = [
        "La carta no indica la cuenta bancaria.",
        "La carta no indica si se pierden puntos más allá de los 0 que figuran.",
        "La carta no indica qué pasa después de 30 días.",
    ]

    result = verify(_explanation(not_stated=not_stated), SOURCE)

    assert result.not_stated == not_stated[:2]
    assert [(d.field, d.reason) for d in result.dropped_items] == [
        ("not_stated[2]", DropReason.FIGURE_NOT_IN_LETTER)
    ]
    assert result.verdict.action == VerdictAction.YES


@pytest.mark.parametrize(
    ("text", "reference"),
    [
        ("20 días", "en el plazo de VEINTE DIAS NATURALES"),
        ("veinte días", "en el plazo de 20 DÍAS NATURALES"),
        ("un mes", "en el plazo de 1 mes"),
        ("1 mes", "recurso de reposición en el plazo de un mes"),
        ("31 días", "treinta y un días"),
        ("dos meses", "en el plazo de 2 meses"),
        ("50 %", "con el 50% de bonificación"),
        ("100 €", "SANCIÓN: 100€"),
        ("antes del 23/04/2026", "Fecha límite: 23/04/2026 | Importe: 50,00€"),
        ("50,00 euros", "Importe: 50,00€"),
        ("100 €", "SANCIÓN: 100,00 €"),
        ("100,00 €", "SANCIÓN: 100 €"),
        ("100.00 €", "SANCIÓN: 100 €"),
        ("100,50 €", "SANCIÓN: 100,50 €"),
        ("No figura en [EXPEDIENTE_1]", "Expediente [EXPEDIENTE_2]"),
    ],
)
def test_figure_written_another_way_is_found(text: str, reference: str) -> None:
    assert figures_in(text, reference)


@pytest.mark.parametrize(
    ("text", "reference"),
    [
        ("30 días", "en el plazo de VEINTE DIAS NATURALES"),
        ("100 €", "SANCIÓN: 1000 €"),
        ("50 €", "SANCIÓN: 1.050 €"),
        ("50 €", "con el 50% de bonificación"),
        ("antes del 23/05/2026", "Fecha límite: 23/04/2026"),
        ("100,50 €", "SANCIÓN: 100,00 €"),
        ("100 €", "SANCIÓN: 100,50 €"),
        ("1.000 €", "SANCIÓN: 1 €"),
        ("ciento veinte euros", "en el plazo de 20 días"),
        ("ciento veinte euros", "SANCIÓN: ciento veinte euros"),
        ("doscientos euros", "SANCIÓN: 100 €"),
        ("mil euros", "SANCIÓN: mil euros"),
        ("un mes", "en el plazo de dos meses"),
    ],
)
def test_different_figure_is_not_found(text: str, reference: str) -> None:
    assert not figures_in(text, reference)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Contra esta resolución cabe un recurso.", []),
        ("Lo puedes hacer una vez.", []),
        ("En un mes o en una semana.", ["1", "1"]),
        ("VEINTE DIAS NATURALES, veintidós y cien", ["20", "22", "100"]),
        ("Pagar 50,00 € (50 %) antes del 23/04/2026.", ["50€", "50%", "23/04/2026"]),
        ("Importe: 100,50 € o 1.000 €", ["100,50€", "1.000€"]),
        ("Expediente [EXPEDIENTE_1].", []),
    ],
)
def test_figures_are_extracted_in_canonical_form(text: str, expected: list[str]) -> None:
    assert figures(text) == expected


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
