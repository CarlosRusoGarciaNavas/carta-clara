"""Tests for step 4 (structured extraction). Only `FakeLLMClient`: never the real API."""

import re

import pytest
import run_evals

from carta_clara.anonymize import PiiLeakDetected, assert_clean
from carta_clara.extract import PROMPT, build_input, drop_complaint_appeals, extract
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
        appeals=[Appeal(kind="reposición", deadline_text="un mes", optional=False, quote="un mes")],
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


def test_appeals_against_a_favorable_resolution_are_optional() -> None:
    fake = FakeLLMClient({Explanation: _archive_explanation(optional=False)})

    result = extract(_doc(ARCHIVE_TEXT), _classification(DocumentType.FAVORABLE_RESOLUTION), fake)

    assert [appeal.optional for appeal in result.appeals] == [True]
    assert result.verdict.action is VerdictAction.NO


def test_appeals_of_other_letters_are_left_as_the_model_says() -> None:
    fake = FakeLLMClient({Explanation: _complaint_explanation()})

    result = extract(_doc(COMPLAINT_TEXT), _classification(DocumentType.SANCTION_RESOLUTION), fake)

    assert [appeal.optional for appeal in result.appeals] == [False]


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
    assert len(letters) == len(answers) == 2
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
