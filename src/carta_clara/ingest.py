"""Step 1: ingest PDF or pasted text and normalize it.

Error messages never include text from the letter (no letter text in logs).
"""

import io
import json
import logging
import re
import signal
import subprocess
import sys
import threading
import unicodedata
from dataclasses import asdict, dataclass
from typing import Any

import pdfplumber
from pdfminer.psexceptions import PSException
from pdfplumber.page import Page
from pdfplumber.utils.exceptions import MalformedPDFException, PdfminerException

from carta_clara.logs import log_event
from carta_clara.pdf_worker import OUT_OF_MEMORY_EXIT_CODE
from carta_clara.schemas import Document, SourceKind

logger = logging.getLogger(__name__)


class IngestError(Exception):
    """Base class for ingestion errors."""


class ScannedPdfNotSupported(IngestError):
    """The PDF has no text layer (e.g. a scanned image); OCR is out of scope for v1."""

    def __init__(self) -> None:
        super().__init__("El PDF no tiene capa de texto (escaneado): no soportado en v1.")


class FileTooLarge(IngestError):
    """The file exceeds the configured size limit."""

    def __init__(self, size: int, max_bytes: int) -> None:
        self.size = size
        self.max_bytes = max_bytes
        super().__init__(f"El fichero ocupa {size} bytes; el máximo es {max_bytes}.")


class TooManyPages(IngestError):
    """The PDF exceeds the configured page limit."""

    def __init__(self, pages: int, max_pages: int) -> None:
        self.pages = pages
        self.max_pages = max_pages
        super().__init__(f"El PDF tiene {pages} páginas; el máximo es {max_pages}.")


class InvalidPdf(IngestError):
    """The bytes are not a readable PDF."""

    def __init__(self) -> None:
        super().__init__("El fichero no es un PDF válido.")


class PdfTimeout(IngestError):
    """Parsing the PDF takes longer than the time limit."""

    def __init__(self) -> None:
        super().__init__("El PDF supera el tiempo máximo de análisis.")


class PdfMemoryExceeded(IngestError):
    """Parsing the PDF needs more memory than the limit."""

    def __init__(self) -> None:
        super().__init__("El PDF supera la memoria máxima de análisis.")


class PdfBusy(IngestError):
    """Other PDFs were being parsed and the turn of this one did not come in time."""

    def __init__(self) -> None:
        super().__init__("Se están analizando otros PDF.")


class EmptyText(IngestError):
    """The pasted text is empty once normalized."""

    def __init__(self) -> None:
        super().__init__("El texto está vacío.")


class TextTooLong(IngestError):
    """The normalized text (pasted or extracted from a PDF) exceeds the length limit."""

    def __init__(self, length: int, max_chars: int) -> None:
        self.length = length
        self.max_chars = max_chars
        super().__init__(f"El texto tiene {length} caracteres; el máximo es {max_chars}.")


@dataclass(frozen=True)
class IngestLimits:
    """Cost-control limits; `max_text_chars` applies to pasted text and to PDFs.

    `max_pdf_seconds` and `max_pdf_memory_bytes` bound the process that parses a PDF. A dense
    10-page PDF, already over `max_text_chars`, needs about 1 s and 140 MB.
    """

    max_bytes: int = 5 * 1024 * 1024
    max_pages: int = 10
    max_text_chars: int = 30_000
    max_pdf_seconds: float = 10
    max_pdf_memory_bytes: int = 384 * 1024 * 1024


DEFAULT_LIMITS = IngestLimits()

_pdf_turn = threading.Lock()
"""One PDF at a time: the memory of simultaneous PDFs would add up."""

_WORKER_ERRORS: dict[str, type[IngestError]] = {
    error.__name__: error
    for error in (InvalidPdf, ScannedPdfNotSupported, TextTooLong, TooManyPages)
}
"""Errors of `parse_pdf`, by the name the worker process sends."""

SCANNED_IMAGE_COVERAGE = 0.8
"""A page is treated as scanned when a single image covers at least this share of its area."""

_LINE_BREAK = re.compile(r"\r\n?")
_HORIZONTAL_SPACE = re.compile(r"[^\S\n]+")
_SPACE_AROUND_NEWLINE = re.compile(r" ?\n ?")
_HYPHEN_LINE_BREAK = re.compile(r"(?<=[^\W\d_])-\n(?=([^\W\d_]))")
_EXTRA_BLANK_LINES = re.compile(r"\n{3,}")
_PAGE_NUMBER = re.compile(
    r"\b(?:p[aá]gina|p[aá]g\.?|hoja)\s*\d+(?:\s*(?:de|/)\s*\d+)?|^\d+(?:\s*(?:de|/)\s*\d+)?$",
    re.IGNORECASE,
)


def normalize(text: str) -> str:
    """Normalize letter text for display and anonymization; deterministic and idempotent.

    Unifies line breaks and horizontal whitespace, trims lines, joins words hyphenated across
    a line break when the next line starts in lowercase, and keeps at most one blank line
    between paragraphs. Case and accents are preserved.
    """
    text = unicodedata.normalize("NFC", text)
    text = _LINE_BREAK.sub("\n", text).replace("­", "")  # soft hyphen
    text = _HORIZONTAL_SPACE.sub(" ", text)
    text = _SPACE_AROUND_NEWLINE.sub("\n", text)
    text = _HYPHEN_LINE_BREAK.sub(_join_hyphenated, text)
    text = _EXTRA_BLANK_LINES.sub("\n\n", text)
    return text.strip()


def _join_hyphenated(match: re.Match[str]) -> str:
    return "" if match.group(1).islower() else match.group(0)


def _check_length(text: str, limits: IngestLimits) -> None:
    if len(text) > limits.max_text_chars:
        raise TextTooLong(len(text), limits.max_text_chars)


def from_text(text: str, limits: IngestLimits = DEFAULT_LIMITS) -> Document:
    """Build a document from pasted text.

    Raises `EmptyText` or `TextTooLong`, both checked on the normalized text.
    """
    text = normalize(text)
    if not text:
        raise EmptyText()
    _check_length(text, limits)
    return Document(text=text, source=SourceKind.TEXT)


def from_pdf(data: bytes, limits: IngestLimits = DEFAULT_LIMITS) -> Document:
    """Extract the text of a PDF with `parse_pdf`, in a process with limited time and memory.

    Raises `FileTooLarge` (checked before parsing), the errors of `parse_pdf`, `PdfTimeout`,
    `PdfMemoryExceeded` or `PdfBusy`. An unexpected failure of the parser is logged (class and
    place only) and raises `InvalidPdf`.
    """
    if len(data) > limits.max_bytes:
        raise FileTooLarge(len(data), limits.max_bytes)
    if not _pdf_turn.acquire(timeout=limits.max_pdf_seconds):
        raise PdfBusy()
    try:
        # Pipes only, so the letter stays in memory. `run` kills the process on timeout.
        worker = subprocess.run(
            [sys.executable, "-m", "carta_clara.pdf_worker", json.dumps(asdict(limits))],
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,  # a traceback may quote the letter
            timeout=limits.max_pdf_seconds,
        )
    except subprocess.TimeoutExpired:
        raise PdfTimeout() from None
    finally:
        _pdf_turn.release()
    return _read_answer(worker.returncode, worker.stdout)


def _read_answer(exit_code: int, output: bytes) -> Document:
    """The document sent by the worker process, or the typed error that explains its failure."""
    # SIGKILL without a timeout: the system ran out of memory before the limit was reached.
    killed = sys.platform != "win32" and exit_code == -signal.SIGKILL
    if exit_code == OUT_OF_MEMORY_EXIT_CODE or killed:
        raise PdfMemoryExceeded()
    if exit_code != 0:
        log_event(logger, "pdf_unexpected_error", level=logging.ERROR, exit_code=exit_code)
        raise InvalidPdf()
    answer = json.loads(output)
    if "unexpected" in answer:
        log_event(
            logger,
            "pdf_unexpected_error",
            level=logging.ERROR,
            error=answer["unexpected"],
            stack=answer["stack"],
        )
        raise InvalidPdf()
    if "error" in answer:
        raise _WORKER_ERRORS[answer["error"]](**answer["details"])
    return Document.model_validate(answer["document"])


def parse_pdf(data: bytes, limits: IngestLimits = DEFAULT_LIMITS) -> Document:
    """Extract and normalize the text layer of a PDF, in this process.

    Nothing bounds its time or memory here: the app must call `from_pdf`.

    Vertical or rotated text (margin bands with the verification code or the electronic
    signature) is discarded: it comes out reversed, so anonymization could not see it.

    Raises `InvalidPdf`, `TooManyPages`, `TextTooLong` or `ScannedPdfNotSupported` when no page
    has extractable horizontal text. Running out of memory raises `MemoryError`. Any other
    exception is unexpected: a bug, or a malformed PDF that breaks the parser (IndexError…).
    """
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            page_count = len(pdf.pages)
            if page_count > limits.max_pages:
                raise TooManyPages(page_count, limits.max_pages)
            if any(_is_scanned(page) for page in pdf.pages):
                raise ScannedPdfNotSupported()
            pages = [_horizontal_text(page) for page in pdf.pages]
    except IngestError:
        raise
    except Exception as exc:
        raise _parser_error(exc) from None
    text = normalize("\n\n".join(_strip_repeated_lines(pages)))
    if not text:
        raise ScannedPdfNotSupported()
    _check_length(text, limits)
    return Document(text=text, source=SourceKind.PDF, page_count=page_count)


def _parser_error(exc: Exception) -> Exception:
    """What a parser failure means: no memory, a damaged PDF or the original exception.

    pdfplumber wraps any exception of pdfminer, even `MemoryError`, in `PdfminerException`.
    """
    cause: BaseException | None = exc
    while cause is not None:
        if isinstance(cause, MemoryError):
            return MemoryError()
        cause = cause.__context__
    if isinstance(exc, PdfminerException) and isinstance(exc.__context__, Exception):
        exc = exc.__context__
    if isinstance(exc, PSException | MalformedPDFException):
        return InvalidPdf()
    return exc


def _is_upright(obj: dict[str, Any]) -> bool:
    """Keep every object except characters that are not upright (rotated text)."""
    return obj.get("object_type") != "char" or bool(obj.get("upright", True))


def _horizontal_text(page: Page) -> str:
    """Text of the page without its vertical or rotated characters."""
    return page.filter(_is_upright).extract_text() or ""


def _is_scanned(page: Page) -> bool:
    """True if one image covers most of the page, even with text on top.

    Scanner apps (Adobe Scan and similar) put an invisible OCR text layer over the page image;
    that text is not reliable enough to quote, so the page counts as scanned.
    """
    page_area = float(page.width * page.height)
    if page_area <= 0:
        return False
    for image in page.images:
        width = min(image["x1"], page.bbox[2]) - max(image["x0"], page.bbox[0])
        height = min(image["bottom"], page.bbox[3]) - max(image["top"], page.bbox[1])
        if width > 0 and height > 0 and width * height / page_area >= SCANNED_IMAGE_COVERAGE:
            return True
    return False


def _strip_repeated_lines(pages: list[str]) -> list[str]:
    """Remove a header or footer line repeated on every page, keeping it on the first page.

    Page numbering is treated as equivalent ("Página 1 de 3" matches "Página 2 de 3"); any
    other difference, including other numbers such as amounts, keeps the line.
    """
    lines = [[line for line in page.splitlines() if line.strip()] for page in pages]
    if len(lines) < 2 or any(not page for page in lines):
        return pages
    repeated = [index for index in (0, -1) if len({_line_key(page[index]) for page in lines}) == 1]
    for index in repeated:
        for page in lines[1:]:
            if page:
                page.pop(index)
    return ["\n".join(page) for page in lines]


def _line_key(line: str) -> str:
    """Comparison key: only page numbering is masked, so other numbers (amounts) must match."""
    return _PAGE_NUMBER.sub("#", line.strip())
