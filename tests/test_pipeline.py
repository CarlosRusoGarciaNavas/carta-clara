"""End-to-end tests of the pipeline (`explain`) with `FakeLLMClient`: never the real API.

Real ingestion, anonymization (rules + spaCy) and verification run; only the model is fake.
Every letter below is invented: no real person's data.
"""

import logging
import re

import pytest
from pdf_factory import make_image_pdf, make_text_pdf
from pydantic import BaseModel

import carta_clara.pipeline as pipeline_module
from carta_clara.anonymize import assert_clean
from carta_clara.classify import UNSUPPORTED_BASE
from carta_clara.ingest import IngestLimits
from carta_clara.llm import FakeLLMClient, LLMError, ModelTier
from carta_clara.ner import build_analyzer
from carta_clara.pipeline import ERROR_MESSAGES, explain, explain_with_text
from carta_clara.schemas import (
    AnonymizedDocument,
    Appeal,
    Classification,
    Document,
    DocumentType,
    DropReason,
    ErrorResult,
    Explanation,
    Option,
    PipelineErrorKind,
    PipelineStep,
    QuotedValue,
    Result,
    SourceKind,
    SupportedResult,
    UnsupportedResult,
    Verdict,
    VerdictAction,
)
from carta_clara.verify import REVIEW_SENTENCE

PERSONAL_DATA = ("Marcos Ejemplo Ficticio", "12345678Z", "1234 BCD")

PAY_QUOTE = "Podrá abonar la multa con una reducción del 50 % en el plazo de veinte días naturales"
ALLEGATIONS_QUOTE = "podrá presentar alegaciones en el plazo de veinte días naturales"

COMPLAINT_LETTER = f"""AYUNTAMIENTO DE PRUEBASVILLA
POLICÍA LOCAL
NOTIFICACIÓN DE DENUNCIA
Interesado: {PERSONAL_DATA[0]}
DNI: {PERSONAL_DATA[1]}
Vehículo: {PERSONAL_DATA[2]}
Hecho denunciado: estacionar en zona prohibida.
Importe de la multa: 90 euros.
{PAY_QUOTE}.
Asimismo, {ALLEGATIONS_QUOTE}.
"""

UNSUPPORTED_LETTER = f"""AYUNTAMIENTO DE PRUEBASVILLA
GESTIÓN TRIBUTARIA
Titular: {PERSONAL_DATA[0]}
DNI: {PERSONAL_DATA[1]}
Le comunicamos el recibo anual del impuesto sobre bienes inmuebles de su vivienda.
"""

COMPLAINT = Classification(
    supported=True,
    document_type=DocumentType.COMPLAINT,
    issuer="AYUNTAMIENTO DE PRUEBASVILLA",
    confidence=0.95,
)
UNSUPPORTED = Classification(
    supported=False,
    document_type=DocumentType.OTHER,
    issuer="AYUNTAMIENTO DE PRUEBASVILLA",
    letter_kind="recibo del IBI",
    confidence=0.9,
)


def _explanation(verdict_quote: str = PAY_QUOTE) -> Explanation:
    return Explanation(
        verdict=Verdict(
            action=VerdictAction.YES,
            sentence="Sí: tienes que elegir qué hacer; cada opción tiene su plazo.",
            quote=verdict_quote,
        ),
        what_it_is="Una denuncia de tráfico por estacionar en zona prohibida.",
        options=[
            Option(
                description="Pagar con descuento; se termina el procedimiento.",
                deadline_text="veinte días naturales",
                exclusive=True,
                quote=PAY_QUOTE,
            ),
            Option(
                description="Presentar alegaciones si no estás de acuerdo.",
                deadline_text="veinte días naturales",
                exclusive=True,
                quote=ALLEGATIONS_QUOTE,
            ),
        ],
        amount=QuotedValue(value="90 euros", quote="Importe de la multa: 90 euros"),
    )


@pytest.fixture(scope="module", autouse=True)
def _analyzer() -> None:
    """Load the spaCy model once for the whole module."""
    build_analyzer()


def _letter_words(letter: str) -> set[str]:
    """Distinctive words of the letter (5+ letters), lower-cased."""
    return {word.lower() for word in re.findall(r"[^\W\d_]{5,}", letter)}


def _assert_no_letter_text(result: Result, letter: str, caplog: pytest.LogCaptureFixture) -> None:
    """Neither the trace nor the pipeline log line contains any piece of the letter."""
    pipeline_logs = [r.getMessage() for r in caplog.records if r.name == pipeline_module.__name__]
    assert len(pipeline_logs) == 1
    for output in (result.trace.model_dump_json(), pipeline_logs[0]):
        lowered = output.lower()
        assert not [word for word in _letter_words(letter) if word in lowered]
        assert not [value for value in PERSONAL_DATA if value.lower() in lowered]
        assert PAY_QUOTE.lower() not in lowered


def _steps(result: Result) -> list[PipelineStep]:
    return [step.step for step in result.trace.steps]


# --- Acceptance criteria -------------------------------------------------------------------


def test_supported_letter(caplog: pytest.LogCaptureFixture) -> None:
    llm = FakeLLMClient({Classification: COMPLAINT, Explanation: _explanation()})

    with caplog.at_level(logging.INFO, logger=pipeline_module.__name__):
        result = explain(COMPLAINT_LETTER, llm)

    assert isinstance(result, SupportedResult)
    assert result.classification == COMPLAINT
    assert result.explanation.verdict.action is VerdictAction.YES
    assert [o.quote for o in result.explanation.options] == [PAY_QUOTE, ALLEGATIONS_QUOTE]
    assert result.explanation.amount is not None
    assert result.explanation.dropped_items == []
    assert [(c.tier, c.schema) for c in llm.calls] == [
        (ModelTier.CLASSIFY, Classification),
        (ModelTier.EXTRACT, Explanation),
    ]

    trace = result.trace
    assert _steps(result) == list(PipelineStep)
    assert {s.step: s.model for s in trace.steps} == {
        PipelineStep.INGEST: None,
        PipelineStep.ANONYMIZE: None,
        PipelineStep.CLASSIFY: "fake-classify",
        PipelineStep.EXTRACT: "fake-extract",
        PipelineStep.VERIFY: None,
    }
    anonymize_step = trace.steps[1]
    assert {"NOMBRE", "DNI", "MATRICULA"} <= set(anonymize_step.entity_counts)
    assert all(s.error is None and s.duration_ms >= 0 for s in trace.steps)
    assert trace.source is SourceKind.TEXT
    assert trace.text_length is not None and trace.text_length > 0
    assert trace.total_ms >= 0
    _assert_no_letter_text(result, COMPLAINT_LETTER, caplog)


def test_unsupported_letter(caplog: pytest.LogCaptureFixture) -> None:
    llm = FakeLLMClient({Classification: UNSUPPORTED, Explanation: _explanation()})

    with caplog.at_level(logging.INFO, logger=pipeline_module.__name__):
        result = explain(UNSUPPORTED_LETTER, llm)

    assert isinstance(result, UnsupportedResult)
    assert result.message.startswith(UNSUPPORTED_BASE)
    assert "recibo del IBI" in result.message
    assert [c.schema for c in llm.calls] == [Classification]
    assert _steps(result) == [PipelineStep.INGEST, PipelineStep.ANONYMIZE, PipelineStep.CLASSIFY]
    _assert_no_letter_text(result, UNSUPPORTED_LETTER, caplog)


def test_false_quote_turns_verdict_into_review(caplog: pytest.LogCaptureFixture) -> None:
    false_quote = "Deberá pagar la multa en el plazo de diez días hábiles"
    llm = FakeLLMClient(
        {Classification: COMPLAINT, Explanation: _explanation(verdict_quote=false_quote)}
    )

    with caplog.at_level(logging.INFO, logger=pipeline_module.__name__):
        result = explain(COMPLAINT_LETTER, llm)

    assert isinstance(result, SupportedResult)
    verdict = result.explanation.verdict
    assert verdict.action is VerdictAction.REVIEW
    assert verdict.sentence == REVIEW_SENTENCE
    assert verdict.quote is None
    verify_step = result.trace.steps[-1]
    assert verify_step.step is PipelineStep.VERIFY
    assert [(d.field, d.reason) for d in verify_step.dropped] == [
        ("verdict", DropReason.QUOTE_NOT_FOUND)
    ]
    assert "pagar la multa en el plazo de diez" not in result.trace.model_dump_json()
    _assert_no_letter_text(result, COMPLAINT_LETTER, caplog)


def test_scanned_pdf(caplog: pytest.LogCaptureFixture) -> None:
    llm = FakeLLMClient({Classification: COMPLAINT, Explanation: _explanation()})

    with caplog.at_level(logging.INFO, logger=pipeline_module.__name__):
        result = explain(make_image_pdf(), llm)

    assert isinstance(result, ErrorResult)
    assert result.error is PipelineErrorKind.SCANNED_PDF
    assert result.message == ERROR_MESSAGES[PipelineErrorKind.SCANNED_PDF]
    assert llm.calls == []
    assert [(s.step, s.error) for s in result.trace.steps] == [
        (PipelineStep.INGEST, PipelineErrorKind.SCANNED_PDF)
    ]
    assert result.trace.source is None
    assert len([r for r in caplog.records if r.name == pipeline_module.__name__]) == 1


# --- Other typed errors --------------------------------------------------------------------


def test_file_too_large() -> None:
    llm = FakeLLMClient({})
    pdf = make_text_pdf([COMPLAINT_LETTER.splitlines()])

    result = explain(pdf, llm, limits=IngestLimits(max_bytes=100))

    assert isinstance(result, ErrorResult)
    assert result.error is PipelineErrorKind.FILE_TOO_LARGE
    assert llm.calls == []


@pytest.mark.parametrize("text", ["", " \n\t  \r\n "], ids=["empty", "blank"])
def test_empty_text_never_reaches_the_llm(text: str) -> None:
    llm = FakeLLMClient({Classification: COMPLAINT, Explanation: _explanation()})

    result = explain(text, llm)

    assert isinstance(result, ErrorResult)
    assert result.error is PipelineErrorKind.EMPTY_TEXT
    assert llm.calls == []


def test_too_long_text_never_reaches_the_llm(caplog: pytest.LogCaptureFixture) -> None:
    llm = FakeLLMClient({Classification: COMPLAINT, Explanation: _explanation()})
    repeats = IngestLimits().max_text_chars // len(COMPLAINT_LETTER) + 1

    with caplog.at_level(logging.INFO, logger=pipeline_module.__name__):
        result = explain(COMPLAINT_LETTER * repeats, llm)

    assert isinstance(result, ErrorResult)
    assert result.error is PipelineErrorKind.TEXT_TOO_LONG
    assert result.message == ERROR_MESSAGES[PipelineErrorKind.TEXT_TOO_LONG]
    assert llm.calls == []
    _assert_no_letter_text(result, COMPLAINT_LETTER, caplog)


def test_supported_letter_from_pdf() -> None:
    llm = FakeLLMClient({Classification: COMPLAINT, Explanation: _explanation()})
    pdf = make_text_pdf([COMPLAINT_LETTER.splitlines()])

    result = explain(pdf, llm)

    assert isinstance(result, SupportedResult)
    assert result.explanation.verdict.action is VerdictAction.YES
    assert result.trace.source is SourceKind.PDF
    assert result.trace.page_count == 1


def test_leak_detected_stops_before_the_llm(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken_anonymize(document: Document) -> AnonymizedDocument:
        return AnonymizedDocument(text=document.text)

    monkeypatch.setattr(pipeline_module, "anonymize", broken_anonymize)
    llm = FakeLLMClient({Classification: COMPLAINT, Explanation: _explanation()})

    with caplog.at_level(logging.INFO, logger=pipeline_module.__name__):
        result = explain(COMPLAINT_LETTER, llm)

    assert isinstance(result, ErrorResult)
    assert result.error is PipelineErrorKind.PII_LEAK
    assert llm.calls == []
    assert [(s.step, s.error) for s in result.trace.steps] == [
        (PipelineStep.INGEST, None),
        (PipelineStep.ANONYMIZE, PipelineErrorKind.PII_LEAK),
    ]
    assert not [value for value in PERSONAL_DATA if value in result.message]
    _assert_no_letter_text(result, COMPLAINT_LETTER, caplog)


def test_llm_failure(caplog: pytest.LogCaptureFixture) -> None:
    llm = FakeLLMClient({}, error=LLMError("API call failed: APITimeoutError"))

    with caplog.at_level(logging.INFO, logger=pipeline_module.__name__):
        result = explain(COMPLAINT_LETTER, llm)

    _assert_no_letter_text(result, COMPLAINT_LETTER, caplog)

    assert isinstance(result, ErrorResult)
    assert result.error is PipelineErrorKind.LLM_FAILURE
    assert result.message == ERROR_MESSAGES[PipelineErrorKind.LLM_FAILURE]
    assert result.trace.steps[-1].step is PipelineStep.CLASSIFY
    assert result.trace.steps[-1].error is PipelineErrorKind.LLM_FAILURE
    assert result.trace.steps[-1].model == "fake-classify"


def test_yes_with_all_options_dropped_becomes_review() -> None:
    explanation = _explanation().model_copy(
        update={
            "options": [
                Option(
                    description="Pagar en diez días.",
                    exclusive=True,
                    quote="Pague en el plazo de diez días hábiles",
                )
            ]
        }
    )
    llm = FakeLLMClient({Classification: COMPLAINT, Explanation: explanation})

    result = explain(COMPLAINT_LETTER, llm)

    assert isinstance(result, SupportedResult)
    assert result.explanation.verdict.action is VerdictAction.REVIEW
    assert [(d.field, d.reason) for d in result.trace.steps[-1].dropped] == [
        ("options[0]", DropReason.QUOTE_NOT_FOUND),
        ("verdict", DropReason.NO_VERIFIED_OPTIONS),
    ]


def test_appeals_of_a_complaint_are_dropped_and_traced() -> None:
    appeal = Appeal(
        kind="contencioso-administrativo",
        deadline_text="dos meses",
        optional=False,
        quote="recurso contencioso-administrativo en el plazo de dos meses",
    )
    explanation = _explanation().model_copy(update={"appeals": [appeal]})
    llm = FakeLLMClient({Classification: COMPLAINT, Explanation: explanation})

    result = explain(COMPLAINT_LETTER, llm)

    assert isinstance(result, SupportedResult)
    assert result.explanation.appeals == []
    assert result.explanation.verdict.action is VerdictAction.YES
    extract_step = next(s for s in result.trace.steps if s.step is PipelineStep.EXTRACT)
    assert [(d.field, d.reason) for d in extract_step.dropped] == [
        ("appeals[0]", DropReason.APPEAL_IN_COMPLAINT)
    ]
    # The trace keeps the path and the reason, never the appeal's quote.
    assert appeal.quote not in result.trace.model_dump_json()


def test_appeal_among_the_options_of_a_complaint_is_removed_and_traced() -> None:
    appeal = Option(
        description="Recurrir ante un juez.",
        deadline_text="dos meses",
        exclusive=True,
        quote="recurso contencioso-administrativo en el plazo de dos meses",
    )
    base = _explanation()
    explanation = base.model_copy(update={"options": [*base.options, appeal], "appeals": []})
    llm = FakeLLMClient({Classification: COMPLAINT, Explanation: explanation})

    result = explain(COMPLAINT_LETTER, llm)

    assert isinstance(result, SupportedResult)
    assert result.explanation.options == base.options
    assert result.explanation.appeals == []
    extract_step = next(s for s in result.trace.steps if s.step is PipelineStep.EXTRACT)
    assert [(d.field, d.reason) for d in extract_step.dropped] == [
        (f"options[{len(base.options)}]", DropReason.APPEAL_IN_OPTIONS),
        ("appeals[0]", DropReason.APPEAL_IN_COMPLAINT),
    ]


def test_do_nothing_outside_a_complaint_is_removed_and_traced() -> None:
    base = _explanation()
    idle = base.options[0].model_copy(update={"description": "No hacer nada: habrá recargos."})
    explanation = base.model_copy(update={"options": [*base.options, idle]})
    resolution = COMPLAINT.model_copy(update={"document_type": DocumentType.SANCTION_RESOLUTION})
    llm = FakeLLMClient({Classification: resolution, Explanation: explanation})

    result = explain(COMPLAINT_LETTER, llm)

    assert isinstance(result, SupportedResult)
    assert result.explanation.options == base.options
    assert result.explanation.verdict.action is VerdictAction.YES
    extract_step = next(s for s in result.trace.steps if s.step is PipelineStep.EXTRACT)
    assert [(d.field, d.reason) for d in extract_step.dropped] == [
        (f"options[{len(base.options)}]", DropReason.DO_NOTHING_OUTSIDE_COMPLAINT)
    ]


def test_every_error_kind_has_a_message() -> None:
    assert set(ERROR_MESSAGES) == set(PipelineErrorKind)


# --- The anonymized text for «Ver en la carta» (#108) ----------------------------------------


class _RecordingLLM:
    """A `FakeLLMClient` that also keeps the text of every call, to compare it in a test."""

    def __init__(self, fake: FakeLLMClient) -> None:
        self.fake = fake
        self.texts: list[str] = []

    def model_for(self, tier: ModelTier) -> str:
        return self.fake.model_for(tier)

    def structured[T: BaseModel](
        self, *, prompt: str, text: str, schema: type[T], tier: ModelTier
    ) -> T:
        self.texts.append(text)
        return self.fake.structured(prompt=prompt, text=text, schema=schema, tier=tier)


@pytest.mark.parametrize("source", ["text", "pdf"])
def test_text_is_the_one_checked_and_sent_to_the_model(source: str) -> None:
    llm = _RecordingLLM(FakeLLMClient({Classification: COMPLAINT, Explanation: _explanation()}))
    letter = COMPLAINT_LETTER if source == "text" else make_text_pdf([COMPLAINT_LETTER.split("\n")])

    result, text = explain_with_text(letter, llm)

    assert isinstance(result, SupportedResult)
    assert text is not None
    # The very object the classification received, not a recomputed copy; the extraction
    # received it inside its input.
    classified, extracted = llm.texts
    assert text is classified
    assert text in extracted
    assert_clean(text)
    assert "[NOMBRE_1]" in text
    assert not [value for value in PERSONAL_DATA if value in text]


def test_text_only_for_a_supported_letter() -> None:
    unsupported = FakeLLMClient({Classification: UNSUPPORTED})
    failing = FakeLLMClient({}, error=LLMError("refusal"))

    assert explain_with_text(UNSUPPORTED_LETTER, unsupported)[1] is None
    assert explain_with_text(COMPLAINT_LETTER, failing)[1] is None
    assert explain_with_text("   ", failing)[1] is None


def test_text_is_neither_in_the_result_nor_logged(caplog: pytest.LogCaptureFixture) -> None:
    responses = {Classification: COMPLAINT, Explanation: _explanation()}

    with caplog.at_level(logging.DEBUG):
        result, text = explain_with_text(COMPLAINT_LETTER, FakeLLMClient(responses))

    assert text is not None
    # The result holds its quotes (and the issuer), nothing else of the letter.
    dumped = result.model_dump_json()
    assert text not in dumped
    unquoted = ["Hecho denunciado: estacionar", "Interesado: [NOMBRE_1]", "[MATRICULA_1]"]
    assert all(line in text for line in unquoted)
    assert not [line for line in unquoted if line in dumped]
    # Trace and logs (every logger): no word of the letter, no marker. The trace does count
    # markers per category ("NOMBRE": 1), so the words of the markers are left out.
    words = _letter_words(re.sub(r"\[[A-Z]+_\d+\]", " ", text))
    logged = "\n".join(record.getMessage() for record in caplog.records)
    for output in (result.trace.model_dump_json().lower(), logged.lower()):
        assert not [word for word in words if word in output]
        assert "nombre_1" not in output
    # `explain` gives the same result, without the text.
    assert explain(COMPLAINT_LETTER, FakeLLMClient(responses)).model_dump(
        exclude={"trace"}
    ) == result.model_dump(exclude={"trace"})
