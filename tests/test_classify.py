"""Tests for step 3 (classification). Only `FakeLLMClient`: never the real API."""

import pytest

from carta_clara.anonymize import PiiLeakDetected, assert_clean
from carta_clara.classify import PROMPT, UNSUPPORTED_BASE, classify, unsupported_message
from carta_clara.llm import FakeLLMClient, ModelTier
from carta_clara.schemas import AnonymizedDocument, Classification, DocumentType

ARCHIVE_TEXT = (
    "AJUNTAMENT DE CHESTE · AYUNTAMIENTO  DE CHESTE\n"
    "Interesado: [NOMBRE_1]. HECHO DENUNCIADO: CIRCULAR A 41 KM/H. SANCIÓN: 100€. "
    "RESUELVO: que NO se prosiga con el expediente sancionador, procediendo al archivo "
    "de las actuaciones sin más trámite."
)
TAX_TEXT = (
    "Ayuntamiento de Pruebasvilla. "
    "Liquidación del Impuesto sobre Bienes Inmuebles a nombre de [NOMBRE_1]."
)
ADDRESS_ONLY_TEXT = (
    "NOTIFICACIÓN\n[NOMBRE_1]\n[DIRECCION_1]\nAlicante/Alacant [CP_1] (Alicante)\n"
    "Mediante la presente se le notifica la siguiente Resolución. RESUELVO: archivar el "
    "expediente sancionador. Recurso ante la Alcaldía de este Ayuntamiento."
)


def _doc(text: str) -> AnonymizedDocument:
    return AnonymizedDocument(text=text)


def _classification(
    document_type: DocumentType,
    *,
    supported: bool,
    issuer: str | None = None,
    letter_kind: str | None = None,
) -> Classification:
    return Classification(
        supported=supported,
        document_type=document_type,
        issuer=issuer,
        letter_kind=letter_kind,
        confidence=0.9,
    )


def test_supported_letter_is_classified_with_the_small_model() -> None:
    expected = _classification(
        DocumentType.FAVORABLE_RESOLUTION, supported=True, issuer="Ayuntamiento de Cheste"
    )
    fake = FakeLLMClient({Classification: expected})

    result = classify(_doc(ARCHIVE_TEXT), fake)

    assert result == expected
    assert len(fake.calls) == 1
    assert fake.calls[0].tier is ModelTier.CLASSIFY
    assert fake.calls[0].schema is Classification
    assert fake.calls[0].text_length == len(ARCHIVE_TEXT)


def test_unsupported_letter_keeps_issuer_and_kind() -> None:
    expected = _classification(
        DocumentType.OTHER,
        supported=False,
        issuer="Ayuntamiento de Pruebasvilla",
        letter_kind="liquidación del IBI",
    )
    fake = FakeLLMClient({Classification: expected})

    result = classify(_doc(TAX_TEXT), fake)

    assert result.supported is False
    assert result.document_type is DocumentType.OTHER
    assert unsupported_message(result) == (
        "Este tipo de carta aún no está soportado. Parece: liquidación del IBI. "
        "Emisor: Ayuntamiento de Pruebasvilla."
    )


@pytest.mark.parametrize("issuer", ["Ayuntamiento de Cheste", "ayuntamiento de cheste"])
def test_issuer_in_the_letter_is_kept_with_verify_normalization(issuer: str) -> None:
    # The letter has "AYUNTAMIENTO  DE CHESTE" (upper case, double space).
    fake = FakeLLMClient(
        {
            Classification: _classification(
                DocumentType.FAVORABLE_RESOLUTION, supported=True, issuer=issuer
            )
        }
    )

    assert classify(_doc(ARCHIVE_TEXT), fake).issuer == issuer


def test_issuer_inferred_from_an_address_is_dropped() -> None:
    # Case 02: the letter never names the municipality; Alicante is the recipient's town.
    fake = FakeLLMClient(
        {
            Classification: _classification(
                DocumentType.FAVORABLE_RESOLUTION,
                supported=True,
                issuer="Ayuntamiento de Alicante",
            )
        }
    )

    result = classify(_doc(ADDRESS_ONLY_TEXT), fake)

    assert result.issuer is None
    assert result.document_type is DocumentType.FAVORABLE_RESOLUTION
    assert result.supported is True


@pytest.mark.parametrize("issuer", ["[NOMBRE_1]", "Ayuntamiento de [DIRECCION_1]"])
def test_issuer_with_a_marker_is_dropped(issuer: str) -> None:
    # The marker is in the letter, so the literal check alone would let it through.
    text = f"Interesado: [NOMBRE_1]. Ayuntamiento de [DIRECCION_1]. {TAX_TEXT}"
    fake = FakeLLMClient(
        {
            Classification: _classification(
                DocumentType.OTHER, supported=False, issuer=issuer, letter_kind="IBI"
            )
        }
    )

    result = classify(_doc(text), fake)

    assert result.issuer is None
    assert "[" not in unsupported_message(result)


def test_inferred_issuer_is_not_shown_for_unsupported_letters() -> None:
    fake = FakeLLMClient(
        {
            Classification: _classification(
                DocumentType.OTHER,
                supported=False,
                issuer="Agencia Tributaria",
                letter_kind="liquidación del IBI",
            )
        }
    )

    result = classify(_doc(TAX_TEXT), fake)

    assert result.issuer is None
    assert unsupported_message(result) == (
        "Este tipo de carta aún no está soportado. Parece: liquidación del IBI."
    )


def test_unsupported_message_without_issuer_or_kind() -> None:
    result = _classification(DocumentType.OTHER, supported=False)

    assert unsupported_message(result) == UNSUPPORTED_BASE


@pytest.mark.parametrize(
    ("document_type", "claimed", "expected"),
    [
        (DocumentType.OTHER, True, False),
        (DocumentType.COMPLAINT, False, True),
        (DocumentType.SANCTION_RESOLUTION, True, True),
        (DocumentType.OTHER, False, False),
    ],
)
def test_supported_follows_document_type(
    document_type: DocumentType, claimed: bool, expected: bool
) -> None:
    fake = FakeLLMClient({Classification: _classification(document_type, supported=claimed)})

    result = classify(_doc(ARCHIVE_TEXT), fake)

    assert result.supported is expected
    assert result.document_type is document_type


def test_text_with_identifier_never_reaches_the_model() -> None:
    fake = FakeLLMClient({Classification: _classification(DocumentType.COMPLAINT, supported=True)})

    with pytest.raises(PiiLeakDetected):
        classify(_doc("El titular con DNI 12345678Z debe pagar la multa."), fake)

    assert fake.calls == []


def test_prompt_lists_every_document_type_and_is_clean() -> None:
    assert PROMPT.strip()
    for document_type in DocumentType:
        assert f"`{document_type.value}`" in PROMPT
    assert_clean(PROMPT)
