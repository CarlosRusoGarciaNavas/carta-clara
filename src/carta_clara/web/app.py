"""Single-page web app: upload a PDF or paste the letter, get the explanation (ADR 001).

Everything stays in memory for the duration of the request: nothing is stored and nothing
new is logged (the pipeline logs only its trace, never letter text). The page works without
JavaScript (full-page form post); with HTMX only the result fragment is swapped in.
"""

import re
from functools import cache
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape

from carta_clara.env import load_dotenv
from carta_clara.ingest import DEFAULT_LIMITS
from carta_clara.llm import AnthropicClient, LLMClient
from carta_clara.pipeline import explain
from carta_clara.schemas import ErrorResult, PipelineErrorKind, Result

_WEB_DIR = Path(__file__).resolve().parent

MARKER = re.compile(r"\[[A-Z]+_\d+\]")
"""An anonymization marker (`[NOMBRE_1]`, `[REFERENCIA_2]`) inside a verified quote."""

_ACTION = re.compile(r"(.+?(?:[:;]|\.(?=\s+[A-ZÁÉÍÓÚÑ¿¡])))\s+(.+)", re.DOTALL)
"""First clause of a description and the rest. A full stop only ends it before a capital
letter, so most abbreviations do not."""

HIDDEN_DATA_HTML = Markup('<span class="hidden-data">(dato personal oculto)</span>')
"""What a marker is shown as: the person does not need to know the marker scheme."""

INPUT_ERROR_MESSAGE = "Sube un PDF o pega el texto de la carta (solo una de las dos cosas)."
"""Shown when the form arrives with neither a file nor text, or with both."""

ERROR_STATUS: dict[PipelineErrorKind, int] = {
    PipelineErrorKind.SCANNED_PDF: 422,
    PipelineErrorKind.FILE_TOO_LARGE: 422,
    PipelineErrorKind.TOO_MANY_PAGES: 422,
    PipelineErrorKind.INVALID_PDF: 422,
    PipelineErrorKind.PII_LEAK: 422,
    PipelineErrorKind.LLM_FAILURE: 503,
}
"""HTTP status per pipeline error: the letter cannot be processed (422) or the model is
unavailable right now (503)."""

app = FastAPI(title="Carta Clara", docs_url=None, redoc_url=None, openapi_url=None)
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


templates.env.filters["hide_markers"] = hide_markers
templates.env.filters["bold_action"] = bold_action


@cache
def get_llm() -> LLMClient:
    """The LLM client shared by every request, created on first use (tests override it)."""
    load_dotenv()
    return AnthropicClient()


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    """The page with the form and an empty result area."""
    return templates.TemplateResponse(request, "index.html", {})


@app.post("/explicar", response_class=HTMLResponse)
def explain_letter(
    request: Request,
    llm: Annotated[LLMClient, Depends(get_llm)],
    archivo: Annotated[UploadFile | None, File()] = None,
    texto: Annotated[str | None, Form()] = None,
) -> HTMLResponse:
    """Run the pipeline on the uploaded PDF or the pasted text and render the result.

    Synchronous on purpose: FastAPI runs it in its thread pool, since the pipeline blocks
    (anonymization and LLM calls). With an `HX-Request` header only the result fragment is
    returned; otherwise the whole page.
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
        context: dict[str, object] = {"input_error": INPUT_ERROR_MESSAGE}
        status = 422
    else:
        result: Result = explain(source, llm)
        context = {"result": result}
        status = ERROR_STATUS[result.error] if isinstance(result, ErrorResult) else 200

    is_htmx = request.headers.get("HX-Request") == "true"
    template = "_resultado.html" if is_htmx else "index.html"
    return templates.TemplateResponse(request, template, context, status_code=status)
