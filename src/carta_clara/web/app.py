"""Single-page web app: upload a PDF or paste the letter, get the explanation (ADR 001).

Everything stays in memory for the duration of the request: nothing is stored, and the logs
hold only metrics and codes, never letter text (`logs.py`). Limits, security headers and the
handling of unexpected errors are in `protection.py`. The page works without JavaScript
(full-page form post); with HTMX only the result fragment is swapped in.
"""

import logging
import mimetypes
import os
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, File, Form, Request, Response, UploadFile
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape
from starlette.exceptions import HTTPException
from starlette.formparsers import MultiPartParser

from carta_clara.env import load_dotenv
from carta_clara.extract import is_do_nothing
from carta_clara.ingest import DEFAULT_LIMITS
from carta_clara.llm import AnthropicClient, LLMClient
from carta_clara.logs import configure_logging, log_event
from carta_clara.pipeline import explain_with_text
from carta_clara.schemas import (
    ErrorResult,
    PipelineErrorKind,
    SupportedResult,
    VerdictAction,
    VerifiedExplanation,
)
from carta_clara.verify import quote_spans
from carta_clara.web.deadlines import exact_deadline
from carta_clara.web.example import example_letter, example_result
from carta_clara.web.protection import (
    BODY_TOO_LARGE,
    MAX_BODY_BYTES,
    DailyLimitedLLM,
    DailyLimiter,
    DailyLimitReached,
    Notice,
    RateLimiter,
    RequestGuardMiddleware,
    SafeErrorsMiddleware,
    SecurityHeadersMiddleware,
    daily_limit,
    daily_limit_reached,
    trusted_proxy_hops,
)
from carta_clara.web.summary import (
    DOCUMENT_TYPES,
    HEADLINES,
    HIDDEN_DATA,
    MARKER,
    NOT_CONFIRMED,
    NOT_CONFIRMED_TITLE,
    deadline_label,
    options_title,
    plain_markers,
    summary_text,
)

logger = logging.getLogger(__name__)

_WEB_DIR = Path(__file__).resolve().parent

EXPLAIN_PATH = "/explicar"
EXAMPLE_PATH = "/ejemplo"

_ACTION = re.compile(r"(.+?(?:[:;]|\.(?=\s+[A-ZÁÉÍÓÚÑ¿¡])))\s+(.+)", re.DOTALL)
"""First clause of a description and the rest. A full stop only ends it before a capital
letter, so most abbreviations do not."""

HIDDEN_DATA_HTML = Markup('<span class="hidden-data">{}</span>').format(HIDDEN_DATA)
"""What a marker is shown as: the person does not need to know the marker scheme."""

INPUT_ERROR_MESSAGE = "Sube un PDF o pega el texto de la carta (solo una de las dos cosas)."
"""Shown when the form arrives with neither a file nor text, or with both."""

MISSING_LETTER = Notice(status=422, title="Falta la carta", message=INPUT_ERROR_MESSAGE)
UNREADABLE_FORM = Notice(
    status=400,
    title="No hemos podido leer la carta",
    message="El envío ha llegado incompleto o dañado. Inténtalo de nuevo.",
)

ERROR_STATUS: dict[PipelineErrorKind, int] = {
    PipelineErrorKind.SCANNED_PDF: 422,
    PipelineErrorKind.FILE_TOO_LARGE: 422,
    PipelineErrorKind.TOO_MANY_PAGES: 422,
    PipelineErrorKind.INVALID_PDF: 422,
    PipelineErrorKind.PDF_TIMEOUT: 422,
    PipelineErrorKind.PDF_OUT_OF_MEMORY: 422,
    PipelineErrorKind.SERVER_BUSY: 503,
    PipelineErrorKind.EMPTY_TEXT: 422,
    PipelineErrorKind.TEXT_TOO_LONG: 422,
    PipelineErrorKind.PII_LEAK: 422,
    PipelineErrorKind.LLM_FAILURE: 503,
}
"""HTTP status per pipeline error: the letter cannot be processed (422), or the server is
busy or the model unavailable right now (503)."""

# Starlette writes uploads over 1 MB to a temporary file; the letter must never touch the disk.
MultiPartParser.spool_max_size = MAX_BODY_BYTES


def listening_url() -> str | None:
    """Address the server listens on, or `None` if it was not set through the environment.

    The app does not know uvicorn's options: this reads the variables that set them in the
    `Dockerfile`.
    """
    host, port = os.environ.get("UVICORN_HOST"), os.environ.get("UVICORN_PORT")
    return f"http://{host}:{port}" if host and port else None


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Set up the logs and the empty counters when the server starts."""
    configure_logging()
    app.state.daily_limiter = DailyLimiter(daily_limit())
    app.state.proxy_hops = trusted_proxy_hops()
    app.state.rate_limiter = RateLimiter()
    log_event(logger, "startup", url=listening_url())
    yield


app = FastAPI(
    title="Carta Clara",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
    # FastAPI's telemetry records exception messages, which may quote the letter.
    telemetry={
        "tracing": False,
        "metrics": False,
        "logs": False,
        "operation_spans": False,
        "auto_configure": False,
    },
)
# Python 3.12 does not know this type: the fonts would be served as plain text.
mimetypes.add_type("font/woff2", ".woff2")
app.mount("/static", StaticFiles(directory=_WEB_DIR / "static"), name="static")
templates = Jinja2Templates(directory=_WEB_DIR / "templates")
templates.env.globals["limits"] = DEFAULT_LIMITS


def hide_markers(text: str) -> Markup:
    """Escape a quote and show each anonymization marker as "(dato personal oculto)"."""
    parts = MARKER.split(text)
    return HIDDEN_DATA_HTML.join(escape(part) for part in parts)


def bold_action(description: str) -> Markup:
    """Escape an option's description, with only the action (its first clause) in bold.

    "Pagar con descuento (45 €). Ya no puedes alegar." → the first sentence is bold. A
    description with a single clause is all action.
    """
    match = _ACTION.match(description)
    action, rest = match.groups() if match else (description, "")
    html = Markup("<strong>{}</strong>").format(action)
    return html + Markup(" ") + escape(rest) if rest else html


@dataclass(frozen=True)
class LetterView:
    """The anonymized letter as shown in «Ver en la carta» (#108), with its quotes marked.

    `anchors` maps each quote that could be located to the id of its place in `html`. Lives
    only in the context of one response: never stored or logged.
    """

    html: Markup
    anchors: dict[str, str]


def shown_quotes(explanation: VerifiedExplanation) -> list[str]:
    """The quotes of the result page, in the order it shows them (`_soportado.html`)."""
    if explanation.verdict.action is VerdictAction.REVIEW:
        return []  # The `revisar` view shows nothing from the explanation.
    quotes = [explanation.verdict.quote] if explanation.verdict.quote else []
    for value in (explanation.amount, explanation.points):
        if value is not None:
            quotes.append(value.quote)
    for items in (explanation.options, explanation.where, explanation.appeals):
        quotes.extend(item.quote for item in items)
    return list(dict.fromkeys(quotes))


def _markers_as_labels(text: str) -> Markup:
    """Escape letter text and show each marker (`[NOMBRE_1]`) as a grey label."""
    html = Markup()
    position = 0
    for marker in MARKER.finditer(text):
        html += escape(text[position : marker.start()])
        html += Markup('<span class="letter-marker">{}</span>').format(marker[0][1:-1])
        position = marker.end()
    return html + escape(text[position:])


def letter_view(text: str, quotes: list[str]) -> LetterView | None:
    """The letter with every located quote marked, or `None` if none could be located.

    Quotes may overlap (the verdict and an option often cite the same sentence), so the text
    is cut at every edge of a quote: each piece inside one or more quotes is a `<mark>` that
    lists them in `data-quotes`, and an empty anchor marks where each quote starts. No edge
    falls inside a marker.
    """
    spans = quote_spans(quotes, text)
    if not spans:
        return None
    anchors = {quote: f"cita-{number}" for number, quote in enumerate(spans, start=1)}
    markers = [(m.start(), m.end()) for m in MARKER.finditer(text)]

    def outside_markers(position: int, *, forward: bool) -> int:
        for start, end in markers:
            if start < position < end:
                return end if forward else start
        return position

    located = {
        anchors[quote]: (
            outside_markers(start, forward=False),
            outside_markers(end, forward=True),
        )
        for quote, (start, end) in spans.items()
    }
    edges = sorted({0, len(text), *(edge for span in located.values() for edge in span)})
    html = Markup()
    for start, end in zip(edges, edges[1:], strict=False):
        for anchor, (begin, _) in located.items():
            if begin == start:
                html += Markup('<span class="letter-anchor" id="{}"></span>').format(anchor)
        inside = [anchor for anchor, (begin, finish) in located.items() if begin <= start < finish]
        piece = _markers_as_labels(text[start:end])
        if inside:
            piece = Markup('<mark class="letter-hit" data-quotes="{}">{}</mark>').format(
                " ".join(inside), piece
            )
        html += piece
    return LetterView(html=html, anchors=anchors)


templates.env.filters["hide_markers"] = hide_markers
templates.env.filters["bold_action"] = bold_action
templates.env.filters["deadline_label"] = deadline_label
templates.env.filters["exact_deadline"] = exact_deadline
templates.env.filters["plain_markers"] = plain_markers
templates.env.tests["do_nothing"] = is_do_nothing
# Shared with the copied summary (`summary.py`), so that both always say the same.
templates.env.globals.update(
    headlines=HEADLINES,
    document_types=DOCUMENT_TYPES,
    not_confirmed=NOT_CONFIRMED,
    not_confirmed_title=NOT_CONFIRMED_TITLE,
    options_title=options_title,
    summary_text=summary_text,
)


def _render(
    request: Request, context: dict[str, object], status: int, headers: dict[str, str] | None = None
) -> HTMLResponse:
    """The result fragment for HTMX (`HX-Request` header), or the whole page without it."""
    is_htmx = request.headers.get("HX-Request") == "true"
    template = "_resultado.html" if is_htmx else "index.html"
    return templates.TemplateResponse(
        request, template, context, status_code=status, headers=headers
    )


def render_notice(request: Request, notice: Notice) -> HTMLResponse:
    """Show a fixed notice in the place of the result."""
    return _render(request, {"notice": notice}, notice.status, dict(notice.headers))


# The last one added is the outermost: headers → unexpected errors → limits → routes.
app.add_middleware(RequestGuardMiddleware, path=EXPLAIN_PATH, render=render_notice)
app.add_middleware(SafeErrorsMiddleware, render=render_notice)
app.add_middleware(SecurityHeadersMiddleware)


@app.exception_handler(RequestValidationError)
async def invalid_form(request: Request, exc: RequestValidationError) -> Response:
    """Form fields of the wrong type. FastAPI's default response echoes what was sent."""
    return render_notice(request, MISSING_LETTER)


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException) -> Response:
    """Show the errors of reading the form as a notice; the rest keep the default response."""
    if request.url.path == EXPLAIN_PATH:
        for notice in (UNREADABLE_FORM, BODY_TOO_LARGE):
            if exc.status_code == notice.status:
                log_event(logger, "request_rejected", status=notice.status)
                return render_notice(request, notice)
    return await http_exception_handler(request, exc)


@cache
def get_llm() -> LLMClient:
    """The LLM client shared by every request, created on first use (tests override it)."""
    load_dotenv()
    return AnthropicClient()


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    """The page with the form and an empty result area."""
    return templates.TemplateResponse(request, "index.html", {})


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> RedirectResponse:
    """The logo, for clients that ask for `/favicon.ico` instead of reading the page's icon."""
    return RedirectResponse("/static/favicon.svg", status_code=301)


@app.get(EXAMPLE_PATH, response_class=HTMLResponse)
def example(request: Request) -> HTMLResponse:
    """The precomputed result of the invented example letter (#69).

    It never calls the model: no LLM client, so it does not count for the daily limit, and
    the rate limit only guards `EXPLAIN_PATH`. `example` marks the page as an example: it shows
    the banner and, being invented, its dates get no countdown (ADR 009).
    """
    result = example_result()
    context: dict[str, object] = {
        "result": result,
        "letter": letter_view(example_letter(), shown_quotes(result.explanation)),
        "example": True,
    }
    return _render(request, context, 200)


@app.post(
    EXPLAIN_PATH,
    response_class=HTMLResponse,
    max_body_size=MAX_BODY_BYTES,
    # A long text must reach the pipeline to get its typed error, not a parsing error.
    form_limits={"max_part_size": MAX_BODY_BYTES},
)
def explain_letter(
    request: Request,
    llm: Annotated[LLMClient, Depends(get_llm)],
    archivo: Annotated[UploadFile | None, File()] = None,
    texto: Annotated[str | None, Form()] = None,
) -> HTMLResponse:
    """Run the pipeline on the uploaded PDF or the pasted text and render the result.

    Synchronous on purpose: FastAPI runs it in its thread pool, since the pipeline blocks
    (anonymization and LLM calls).
    """
    upload = archivo if archivo is not None and archivo.filename else None
    text = texto if texto is not None and texto.strip() else None

    source: str | bytes | None = None
    if upload is not None and text is None:
        # Reading one byte past the limit is enough for ingestion to reject a large file.
        source = upload.file.read(DEFAULT_LIMITS.max_bytes + 1)
    elif text is not None and upload is None:
        source = text
    if source is None:
        return render_notice(request, MISSING_LETTER)

    daily: DailyLimiter = request.app.state.daily_limiter
    try:
        result, anonymized_text = explain_with_text(source, DailyLimitedLLM(llm, daily))
    except DailyLimitReached:
        notice = daily_limit_reached(daily.seconds_to_reset())
        log_event(logger, "request_rejected", status=notice.status)
        return render_notice(request, notice)
    status = ERROR_STATUS[result.error] if isinstance(result, ErrorResult) else 200
    context: dict[str, object] = {"result": result}
    if isinstance(result, SupportedResult) and anonymized_text is not None:
        context["letter"] = letter_view(anonymized_text, shown_quotes(result.explanation))
    return _render(request, context, status)
