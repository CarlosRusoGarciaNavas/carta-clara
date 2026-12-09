"""The full pipeline: ingest → anonymize → classify → extract → verify.

`explain` returns a typed result (supported with a verified explanation, unsupported, or a
typed error) plus a per-step trace. The trace holds only metrics (durations, models, marker
counts, dropped fields and reasons), never letter text, so it can be logged and used by evals.
"""

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager

from carta_clara.anonymize import PiiLeakDetected, anonymize, assert_clean
from carta_clara.classify import classify, unsupported_message
from carta_clara.extract import (
    drop_complaint_appeals,
    drop_do_nothing_options,
    extract,
    move_appeal_options,
)
from carta_clara.ingest import (
    DEFAULT_LIMITS,
    EmptyText,
    FileTooLarge,
    IngestError,
    IngestLimits,
    InvalidPdf,
    PdfBusy,
    PdfMemoryExceeded,
    PdfTimeout,
    ScannedPdfNotSupported,
    TextTooLong,
    TooManyPages,
    from_pdf,
    from_text,
)
from carta_clara.llm import LLMClient, LLMError, ModelTier
from carta_clara.logs import log_event
from carta_clara.schemas import (
    DroppedSummary,
    ErrorResult,
    PipelineErrorKind,
    PipelineStep,
    Result,
    StepTrace,
    SupportedResult,
    Trace,
    UnsupportedResult,
)
from carta_clara.verify import verify

logger = logging.getLogger(__name__)

ERROR_MESSAGES: dict[PipelineErrorKind, str] = {
    PipelineErrorKind.SCANNED_PDF: (
        "El PDF parece escaneado (no tiene texto seleccionable). En esta versión solo se "
        "admiten PDF con texto o el texto pegado de la carta."
    ),
    PipelineErrorKind.FILE_TOO_LARGE: "El fichero es demasiado grande.",
    PipelineErrorKind.TOO_MANY_PAGES: "El PDF tiene demasiadas páginas.",
    PipelineErrorKind.INVALID_PDF: "El fichero no es un PDF válido.",
    PipelineErrorKind.PDF_TIMEOUT: "El PDF es demasiado complejo para analizarlo.",
    PipelineErrorKind.PDF_OUT_OF_MEMORY: "El PDF es demasiado complejo para analizarlo.",
    PipelineErrorKind.SERVER_BUSY: (
        "Ahora mismo estamos procesando otras cartas. Inténtalo de nuevo en un momento."
    ),
    PipelineErrorKind.EMPTY_TEXT: "El texto de la carta está vacío.",
    PipelineErrorKind.TEXT_TOO_LONG: "El texto de la carta es demasiado largo.",
    PipelineErrorKind.PII_LEAK: (
        "No hemos podido anonimizar la carta con seguridad, así que no la hemos analizado."
    ),
    PipelineErrorKind.LLM_FAILURE: (
        "No hemos podido analizar la carta en este momento. Inténtalo de nuevo más tarde."
    ),
}
"""Fixed Spanish notices per error kind; they never include letter text."""

_INGEST_ERRORS: dict[type[IngestError], PipelineErrorKind] = {
    ScannedPdfNotSupported: PipelineErrorKind.SCANNED_PDF,
    FileTooLarge: PipelineErrorKind.FILE_TOO_LARGE,
    TooManyPages: PipelineErrorKind.TOO_MANY_PAGES,
    InvalidPdf: PipelineErrorKind.INVALID_PDF,
    PdfTimeout: PipelineErrorKind.PDF_TIMEOUT,
    PdfMemoryExceeded: PipelineErrorKind.PDF_OUT_OF_MEMORY,
    PdfBusy: PipelineErrorKind.SERVER_BUSY,
    EmptyText: PipelineErrorKind.EMPTY_TEXT,
    TextTooLong: PipelineErrorKind.TEXT_TOO_LONG,
}


class _StepFailed(Exception):
    """Internal: a step failed with a typed error kind (already recorded in the trace)."""

    def __init__(self, kind: PipelineErrorKind) -> None:
        self.kind = kind
        super().__init__(kind.value)


class _Tracer:
    """Collects one `StepTrace` per step and maps known exceptions to error kinds."""

    def __init__(self) -> None:
        self.trace = Trace()

    @contextmanager
    def step(self, step: PipelineStep, *, model: str | None = None) -> Iterator[StepTrace]:
        record = StepTrace(step=step, duration_ms=0, model=model)
        started = time.perf_counter()
        try:
            yield record
        except Exception as exc:
            kind = _error_kind(exc)
            if kind is None:
                raise
            record.error = kind
            raise _StepFailed(kind) from None
        finally:
            record.duration_ms = _elapsed_ms(started)
            self.trace.steps.append(record)


def _error_kind(exc: Exception) -> PipelineErrorKind | None:
    if isinstance(exc, IngestError):
        return _INGEST_ERRORS.get(type(exc))
    if isinstance(exc, PiiLeakDetected):
        return PipelineErrorKind.PII_LEAK
    if isinstance(exc, LLMError):
        return PipelineErrorKind.LLM_FAILURE
    return None


def _elapsed_ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


def explain(
    source: str | bytes, llm: LLMClient, *, limits: IngestLimits = DEFAULT_LIMITS
) -> Result:
    """Run the whole pipeline on pasted text (`str`) or a PDF (`bytes`).

    The anonymization safety check runs before the first LLM call (and again inside the
    client). Known failures (scanned, invalid or too complex PDF, busy server, empty text,
    size limits, detected leak, LLM failure) become an `ErrorResult`; any other exception is a
    bug and propagates.
    """
    return explain_with_text(source, llm, limits=limits)[0]


def explain_with_text(
    source: str | bytes, llm: LLMClient, *, limits: IngestLimits = DEFAULT_LIMITS
) -> tuple[Result, str | None]:
    """Like `explain`, plus the anonymized text the quotes were verified against.

    The text is the very one that passed `assert_clean` and was sent to the model, so the web
    can show each quote in its context (#108) without anonymizing again. It is returned only
    for a supported letter, and kept out of the `Result` on purpose: the result's trace is
    logged and evals save results, and neither may hold letter text.
    """
    tracer = _Tracer()
    started = time.perf_counter()
    text: str | None = None
    result: Result
    try:
        result, text = _run(source, llm, limits, tracer)
    except _StepFailed as failure:
        result = ErrorResult(
            error=failure.kind, message=ERROR_MESSAGES[failure.kind], trace=tracer.trace
        )
    tracer.trace.total_ms = _elapsed_ms(started)
    _log_trace(result)
    return result, text


def _run(
    source: str | bytes, llm: LLMClient, limits: IngestLimits, tracer: _Tracer
) -> tuple[SupportedResult | UnsupportedResult, str | None]:
    """The steps, plus the anonymized text for a supported letter (see `explain_with_text`)."""
    trace = tracer.trace
    with tracer.step(PipelineStep.INGEST):
        if isinstance(source, str):
            document = from_text(source, limits)
        else:
            document = from_pdf(source, limits)
    trace.source = document.source
    trace.page_count = document.page_count
    trace.text_length = len(document.text)

    with tracer.step(PipelineStep.ANONYMIZE) as record:
        anonymized = anonymize(document)
        record.entity_counts = dict(anonymized.entity_counts)
        assert_clean(anonymized.text)

    with tracer.step(PipelineStep.CLASSIFY, model=llm.model_for(ModelTier.CLASSIFY)):
        classification = classify(anonymized, llm)
    if not classification.supported:
        unsupported = UnsupportedResult(
            classification=classification,
            message=unsupported_message(classification),
            trace=trace,
        )
        return unsupported, None

    with tracer.step(PipelineStep.EXTRACT, model=llm.model_for(ModelTier.EXTRACT)) as record:
        explanation = extract(anonymized, classification, llm)
        # First, so that its paths are those of the model's own list of options.
        explanation, idle = drop_do_nothing_options(explanation, classification.document_type)
        explanation, moved = move_appeal_options(explanation)
        explanation, dropped = drop_complaint_appeals(explanation, classification.document_type)
        record.dropped = [
            DroppedSummary(field=item.field, reason=item.reason)
            for item in [*idle, *moved, *dropped]
        ]

    with tracer.step(PipelineStep.VERIFY) as record:
        verified = verify(explanation, anonymized.text)
        record.dropped = [
            DroppedSummary(field=item.field, reason=item.reason) for item in verified.dropped_items
        ]
    supported = SupportedResult(classification=classification, explanation=verified, trace=trace)
    return supported, anonymized.text


def _log_trace(result: Result) -> None:
    """Log the outcome and the trace: metrics only, never letter text."""
    log_event(
        logger,
        "pipeline",
        status=result.status,
        error=result.error.value if isinstance(result, ErrorResult) else None,
        trace=result.trace.model_dump(mode="json"),
    )
