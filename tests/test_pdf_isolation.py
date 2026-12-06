"""Tests of the process that parses PDFs: limits, turns and what is logged about failures.

The malicious PDFs are real: the parser runs in its own process, as in production.
"""

import json
import subprocess
import time

import pytest
from pdf_factory import make_expanding_pdf, make_slow_pdf, make_text_pdf

import carta_clara.ingest as ingest
from carta_clara.ingest import (
    DEFAULT_LIMITS,
    IngestLimits,
    InvalidPdf,
    PdfBusy,
    PdfMemoryExceeded,
    PdfTimeout,
    from_pdf,
)
from carta_clara.pdf_worker import answer

# Fictional letter text, no personal data.
LETTER = "Puede presentar alegaciones en el plazo de veinte dias."
PDF = make_text_pdf([[LETTER]])


def _events(caplog: pytest.LogCaptureFixture) -> list[dict[str, object]]:
    return [json.loads(r.getMessage()) for r in caplog.records if r.name == ingest.__name__]


def test_slow_pdf_is_stopped_and_its_process_killed(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[subprocess.Popen[bytes]] = []

    class RecordedPopen(subprocess.Popen):  # type: ignore[type-arg]
        def __init__(self, *args: object, **kwargs: object) -> None:
            super().__init__(*args, **kwargs)  # type: ignore[call-overload]
            started.append(self)

    monkeypatch.setattr(subprocess, "Popen", RecordedPopen)
    data = make_slow_pdf()
    assert len(data) < 50_000

    begin = time.monotonic()
    with pytest.raises(PdfTimeout):
        from_pdf(data, IngestLimits(max_pdf_seconds=1))

    assert time.monotonic() - begin < 5
    [process] = started
    assert process.poll() is not None
    # The turn is free again.
    assert from_pdf(PDF).text == LETTER


def test_expanding_pdf_is_stopped_by_the_default_memory_limit(
    caplog: pytest.LogCaptureFixture,
) -> None:
    data = make_expanding_pdf()
    assert len(data) < DEFAULT_LIMITS.max_bytes

    with pytest.raises(PdfMemoryExceeded):
        from_pdf(data)

    assert _events(caplog) == []
    assert from_pdf(PDF).text == LETTER


def test_dense_pdf_fits_in_the_default_limits() -> None:
    """Ten pages close to the maximum text length."""
    lines = [f"Linea {n} de una carta con mucho texto en cada pagina." for n in range(52)]

    document = from_pdf(make_text_pdf([lines] * 10))

    assert document.page_count == 10
    assert len(document.text) > 0.8 * DEFAULT_LIMITS.max_text_chars


def test_a_pdf_that_does_not_get_its_turn_is_rejected() -> None:
    with ingest._pdf_turn, pytest.raises(PdfBusy):
        from_pdf(PDF, IngestLimits(max_pdf_seconds=0.05))

    assert from_pdf(PDF).text == LETTER


def test_process_killed_by_the_system_means_no_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ingest.sys, "platform", "linux")
    monkeypatch.setattr(ingest.signal, "SIGKILL", 9, raising=False)

    with pytest.raises(PdfMemoryExceeded):
        ingest._read_answer(-9, b"")


# --- What is logged -------------------------------------------------------------------------


def test_damaged_pdf_is_not_an_unexpected_failure(caplog: pytest.LogCaptureFixture) -> None:
    with pytest.raises(InvalidPdf):
        from_pdf(b"%PDF-1.4\n" + LETTER.encode())

    assert _events(caplog) == []


def test_unexpected_failure_logs_class_and_place(caplog: pytest.LogCaptureFixture) -> None:
    """This page size breaks the parser with a plain `IndexError`."""
    with pytest.raises(InvalidPdf):
        from_pdf(PDF.replace(b"[0 0 595 842]", b"[0 0        ]"))

    [event] = _events(caplog)
    assert (event["event"], event["error"]) == ("pdf_unexpected_error", "IndexError")
    assert any(str(frame).startswith("page.py:") for frame in event["stack"])  # type: ignore[attr-defined]
    assert "alegaciones" not in caplog.text


def test_process_that_dies_without_an_answer_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    """The memory limit cannot be set, so the PDF is not parsed."""
    with pytest.raises(InvalidPdf):
        from_pdf(PDF, IngestLimits(max_pdf_memory_bytes="no"))  # type: ignore[arg-type]

    [event] = _events(caplog)
    assert (event["event"], event["exit_code"]) == ("pdf_unexpected_error", 1)


@pytest.mark.parametrize("wrapped", [False, True], ids=["direct", "inside-pdfminer"])
def test_answer_of_the_process_never_has_the_exception_message(
    monkeypatch: pytest.MonkeyPatch, wrapped: bool
) -> None:
    def broken(*args: object, **kwargs: object) -> None:
        raise RuntimeError(LETTER)

    target = "pdfplumber.pdf.PDFDocument" if wrapped else "pdfplumber.open"
    monkeypatch.setattr(target, broken)

    result = answer(PDF, {})

    assert result["unexpected"] == "RuntimeError"
    assert any("broken" in frame for frame in result["stack"])  # type: ignore[attr-defined]
    assert "alegaciones" not in json.dumps(result)
