"""Tests for step 4 (structured extraction). Only `FakeLLMClient`: never the real API."""

import re

import pytest
import run_evals

from carta_clara.anonymize import PiiLeakDetected, assert_clean
from carta_clara.extract import (
    PROMPT,
    build_input,
    drop_complaint_appeals,
    drop_do_nothing_options,
    extract,
    move_appeal_options,
)
from carta_clara.llm import FakeLLMClient, ModelTier
from carta_clara.schemas import (
    AnonymizedDocument,
    Appeal,
    Classification,
    DocumentType,
    DropReason,
    Explanation,
    Option,
    QuotedValue,
    Verdict,
    VerdictAction,
)
from carta_clara.verify import verify

COMPLAINT_TEXT = (
    "AYUNTAMIENTO DE PRUEBASVILLA. Interesado: [NOMBRE_1]. Vehículo: [MATRICULA_1]. "
    "Importe de la multa: 90 euros. Podrá abonarla con una reducción del 50 % en el plazo "
    "de veinte días naturales."
)
ARCHIVE_TEXT = (
    "SANCIÓN: 200€. RESUELVO: archivar el expediente sancionador. Contra esta resolución "
    "podrá interponer recurso de reposición en el plazo de un mes."
)


def _doc(text: str) -> AnonymizedDocument:
    return AnonymizedDocument(text=text)


def _classification(document_type: DocumentType, *, issuer: str | None = None) -> Classification:
    return Classification(
        supported=document_type is not DocumentType.OTHER,
        document_type=document_type,
        issuer=issuer,
        confidence=0.9,
    )


def _complaint_explanation() -> Explanation:
    return Explanation(
        verdict=Verdict(
            action=VerdictAction.YES,
            sentence="Sí: tienes que elegir qué hacer en veinte días naturales.",
            quote="en el plazo de veinte días naturales",
        ),
        what_it_is="Una multa de tráfico.",
        options=[
            Option(
                description="Pagar con un 50 % de descuento.",
                deadline_text="veinte días naturales",
                exclusive=True,
                quote="reducción del 50 % en el plazo de veinte días naturales",
            )
        ],
        amount=QuotedValue(value="90 euros", quote="Importe de la multa: 90 euros"),
        appeals=[Appeal(kind="reposición", deadline_text="un mes", optional=True, quote="un mes")],
    )


def _archive_explanation(*, optional: bool) -> Explanation:
    return Explanation(
        verdict=Verdict(
            action=VerdictAction.NO,
            sentence="No tienes que hacer nada.",
            quote="archivar el expediente sancionador",
        ),
        what_it_is="Una resolución que archiva el expediente.",
        appeals=[
            Appeal(
                kind="reposición",
                deadline_text="un mes",
                optional=optional,
                quote="recurso de reposición en el plazo de un mes",
            )
        ],
    )


def test_explanation_comes_from_the_intermediate_model() -> None:
    expected = _complaint_explanation()
    fake = FakeLLMClient({Explanation: expected})
    classification = _classification(DocumentType.COMPLAINT)

    result = extract(_doc(COMPLAINT_TEXT), classification, fake)

    assert result == expected
    assert len(fake.calls) == 1
    assert fake.calls[0].tier is ModelTier.EXTRACT
    assert fake.calls[0].schema is Explanation
    assert fake.calls[0].text_length == len(build_input(_doc(COMPLAINT_TEXT), classification))


def test_input_has_the_classified_type_issuer_and_whole_letter() -> None:
    classification = _classification(
        DocumentType.FAVORABLE_RESOLUTION, issuer="Ayuntamiento de Pruebasvilla"
    )

    text = build_input(_doc(ARCHIVE_TEXT), classification)

    assert "resolucion_estimatoria" in text
    assert "Emisor: Ayuntamiento de Pruebasvilla" in text
    assert f"<carta>\n{ARCHIVE_TEXT}\n</carta>" in text


def test_input_without_issuer_has_no_issuer_line() -> None:
    text = build_input(_doc(COMPLAINT_TEXT), _classification(DocumentType.COMPLAINT))

    assert "Emisor" not in text


def test_unsupported_letter_is_rejected_before_calling_the_model() -> None:
    fake = FakeLLMClient({Explanation: _complaint_explanation()})

    with pytest.raises(ValueError):
        extract(_doc(COMPLAINT_TEXT), _classification(DocumentType.OTHER), fake)

    assert fake.calls == []


@pytest.mark.parametrize("document_type", [t for t in DocumentType if t is not DocumentType.OTHER])
def test_appeals_are_always_optional(document_type: DocumentType) -> None:
    fake = FakeLLMClient({Explanation: _archive_explanation(optional=False)})

    result = extract(_doc(ARCHIVE_TEXT), _classification(document_type), fake)

    assert [appeal.optional for appeal in result.appeals] == [True]
    assert result.verdict.action is VerdictAction.NO


def test_appeals_of_a_complaint_are_dropped_with_their_reason() -> None:
    explanation = _complaint_explanation()

    result, dropped = drop_complaint_appeals(explanation, DocumentType.COMPLAINT)

    assert result.appeals == []
    assert result.options == explanation.options
    assert [(d.field, d.reason) for d in dropped] == [
        ("appeals[0]", DropReason.APPEAL_IN_COMPLAINT)
    ]
    assert dropped[0].quote == explanation.appeals[0].quote


@pytest.mark.parametrize(
    "document_type", [t for t in DocumentType if t is not DocumentType.COMPLAINT]
)
def test_appeals_of_other_types_are_kept(document_type: DocumentType) -> None:
    explanation = _complaint_explanation()

    result, dropped = drop_complaint_appeals(explanation, document_type)

    assert result == explanation
    assert dropped == []


def _option(description: str, quote: str, deadline_text: str | None = None) -> Option:
    return Option(description=description, deadline_text=deadline_text, exclusive=True, quote=quote)


PAY = _option("Pagar la multa.", "deberá pagar la multa")
REPOSICION = Appeal(
    kind="recurso de reposición (pedir al mismo organismo que revise su decisión)",
    deadline_text="un mes",
    optional=True,
    quote="recurso de reposición en el plazo de un mes",
)


def _with(options: list[Option], appeals: list[Appeal]) -> Explanation:
    return _complaint_explanation().model_copy(update={"options": options, "appeals": appeals})


@pytest.mark.parametrize(
    "description",
    [
        "Recurrir si no estás de acuerdo.",
        "Presentar un recurso de reposición.",
        "Interponer recurso de reposición.",
        "Recurso de reposición (pedir que revisen la multa).",
        "Pedir al Ayuntamiento que revise su decisión.",
    ],
)
def test_option_that_repeats_an_appeal_is_dropped(description: str) -> None:
    duplicate = _option(description, "podrá presentar recurso de reposición")

    result, dropped = move_appeal_options(_with([PAY, duplicate], [REPOSICION]))

    assert result.options == [PAY]
    assert result.appeals == [REPOSICION]
    assert [(d.field, d.reason) for d in dropped] == [("options[1]", DropReason.APPEAL_IN_OPTIONS)]


@pytest.mark.parametrize(
    ("description", "quote"),
    [
        ("Recurrir ante un juez.", "recurso contencioso-administrativo en el plazo de dos meses"),
        ("Recurrir la multa.", "podrá recurrir en el plazo de dos meses"),
    ],
)
def test_appeal_only_in_options_is_moved_not_lost(description: str, quote: str) -> None:
    option = _option(description, quote, "dos meses")

    result, dropped = move_appeal_options(_with([PAY, option], [REPOSICION]))

    assert result.options == [PAY]
    assert result.appeals == [
        REPOSICION,
        Appeal(kind=description, deadline_text="dos meses", optional=True, quote=quote),
    ]
    assert [d.field for d in dropped] == ["options[1]"]


def test_legitimate_options_that_mention_an_appeal_are_kept() -> None:
    options = [
        _option(
            "Pagar con descuento. Ya no podrás alegar ni recurrir.",
            "Si paga, no podrá presentar alegaciones ni recurso de reposición",
        ),
        _option("Presentar alegaciones.", "puede presentar alegaciones"),
        _option("Pedir que revisen la denuncia.", "puede presentar alegaciones"),
        _option(
            "Pedir que revisen la denuncia.",
            "Puede presentar alegaciones (ver el apartado alegaciones y recursos)",
        ),
        _option("Identificar al conductor.", "deberá identificar al conductor"),
        _option(
            "No hacer nada: podrás recurrir más adelante.",
            "será sanción, contra la que cabe recurso de reposición",
        ),
    ]
    explanation = _with(options, [REPOSICION])

    assert move_appeal_options(explanation) == (explanation, [])


DO_NOTHING = _option("No hacer nada: te cobrarán la multa a la fuerza.", "se procederá a su cobro")


@pytest.mark.parametrize(
    "document_type", [t for t in DocumentType if t is not DocumentType.COMPLAINT]
)
def test_do_nothing_is_not_an_option_outside_a_complaint(document_type: DocumentType) -> None:
    explanation = _with([PAY, DO_NOTHING], [REPOSICION])

    result, dropped = drop_do_nothing_options(explanation, document_type)

    assert result.options == [PAY]
    assert result.appeals == [REPOSICION]
    assert [(d.field, d.reason) for d in dropped] == [
        ("options[1]", DropReason.DO_NOTHING_OUTSIDE_COMPLAINT)
    ]


def test_do_nothing_is_kept_in_a_complaint() -> None:
    explanation = _with([PAY, DO_NOTHING], [])

    assert drop_do_nothing_options(explanation, DocumentType.COMPLAINT) == (explanation, [])


def test_option_that_only_mentions_doing_nothing_is_kept() -> None:
    option = _option("Pagar la multa. Si no haces nada, habrá recargos.", "deberá pagar la multa")
    explanation = _with([option], [])

    result = drop_do_nothing_options(explanation, DocumentType.SANCTION_RESOLUTION)

    assert result == (explanation, [])


def test_text_with_identifier_never_reaches_the_model() -> None:
    fake = FakeLLMClient({Explanation: _complaint_explanation()})

    with pytest.raises(PiiLeakDetected):
        extract(
            _doc("El titular con DNI 12345678Z debe pagar la multa."),
            _classification(DocumentType.COMPLAINT),
            fake,
        )

    assert fake.calls == []


def test_prompt_states_the_key_rules_and_is_clean() -> None:
    assert PROMPT.strip()
    for action in VerdictAction:
        assert f"`{action.value}`" in PROMPT
    for rule in ("ante cualquier duda", "not_stated", "optional: true", "exclusive: true"):
        assert rule in PROMPT
    assert_clean(PROMPT)


def _prompt_examples() -> list[tuple[str, str]]:
    """(letter, answer JSON) for each few-shot example: the code blocks come in pairs."""
    blocks = re.findall(r"```(json)?\n(.*?)```", PROMPT, flags=re.DOTALL)
    letters = [body for lang, body in blocks if not lang]
    answers = [body for lang, body in blocks if lang]
    assert len(letters) == len(answers) == 3
    return list(zip(letters, answers, strict=True))


def test_prompt_examples_pass_verification_against_their_letter() -> None:
    # The few-shot answers must fit the schema and have every quote and deadline verified,
    # or they teach the model something that step 5 would drop.
    for letter, answer in _prompt_examples():
        verified = verify(Explanation.model_validate_json(answer), letter)
        assert verified.dropped_items == []


def test_prompt_examples_are_in_plain_language() -> None:
    for _, answer in _prompt_examples():
        explanation = Explanation.model_validate_json(answer)
        assert run_evals.find_jargon(explanation) == []
        assert run_evals.find_not_stated_comments(explanation.not_stated) == []
        assert explanation.verdict.quote.endswith(".")  # the whole sentence, not cut short
