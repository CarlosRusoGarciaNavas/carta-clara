"""API tests of the web app with `FakeLLMClient`: never the real API.

The real pipeline runs (ingestion, anonymization, verification); only the model is fake.
Every letter below is invented: no real person's data.
"""

import base64
import hashlib
import json
import logging
import re
import tempfile
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from pdf_factory import make_expanding_pdf, make_image_pdf, make_slow_pdf, make_text_pdf

from carta_clara.ingest import DEFAULT_LIMITS, IngestLimits, _pdf_turn
from carta_clara.llm import FakeLLMClient, LLMError
from carta_clara.ner import build_analyzer
from carta_clara.pipeline import ERROR_MESSAGES, explain
from carta_clara.schemas import (
    Appeal,
    Channel,
    Classification,
    DocumentType,
    Explanation,
    Option,
    PipelineErrorKind,
    QuotedValue,
    Verdict,
    VerdictAction,
)
from carta_clara.web.app import INPUT_ERROR_MESSAGE, app, get_llm, hide_markers, templates
from carta_clara.web.protection import (
    BODY_TOO_LARGE,
    DAILY_LIMIT_ENV,
    MAX_BODY_BYTES,
    RATE_LIMIT,
    SECURITY_HEADERS,
    UNEXPECTED_ERROR,
    DailyLimiter,
)

EVALS_DIR = Path(__file__).resolve().parents[1] / "evals"

LEGAL_NOTICE = "Carta Clara no ofrece asesoramiento legal. Ante cualquier duda, consulta"
PRIVACY_NOTICE = "No guardamos ni la carta ni la respuesta."
FIXED_NOTICE = "Comprueba siempre las fechas e importes en la carta original."

PERSONAL_DATA = ("Marcos Ejemplo Ficticio", "12345678Z", "1234 BCD")

PAY_QUOTE = "Podrá abonar la multa con una reducción del 50 % en el plazo de veinte días naturales"
ALLEGATIONS_QUOTE = "podrá presentar alegaciones en el plazo de veinte días naturales"
WHERE_QUOTE = "en la sede electrónica del Ayuntamiento"
APPEAL_QUOTE = "podrá interponer recurso de reposición en el plazo de un mes"
FALSE_QUOTE = "Deberá presentarse en la Jefatura en el plazo de tres días"

LETTER_LINES = [
    "AYUNTAMIENTO DE PRUEBASVILLA",
    "RESOLUCIÓN SANCIONADORA",
    f"Interesado: {PERSONAL_DATA[0]}",
    f"DNI: {PERSONAL_DATA[1]}",
    f"Vehículo: {PERSONAL_DATA[2]}",
    "Hecho denunciado: estacionar en zona prohibida.",
    "Importe de la multa: 90 euros.",
    f"{PAY_QUOTE}.",
    f"Asimismo, {ALLEGATIONS_QUOTE}.",
    f"Puede realizar los trámites {WHERE_QUOTE}.",
    f"Contra esta resolución {APPEAL_QUOTE}.",
]
LETTER = "\n".join(LETTER_LINES)

UNSUPPORTED_LETTER = f"""AYUNTAMIENTO DE PRUEBASVILLA
GESTIÓN TRIBUTARIA
Titular: {PERSONAL_DATA[0]}
DNI: {PERSONAL_DATA[1]}
Le comunicamos el recibo anual del impuesto sobre bienes inmuebles de su vivienda.
"""

SANCTION = Classification(
    supported=True,
    document_type=DocumentType.SANCTION_RESOLUTION,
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

EXPLANATION = Explanation(
    verdict=Verdict(
        action=VerdictAction.YES,
        sentence="Sí: tienes que elegir entre pagar con descuento o presentar alegaciones.",
        quote=PAY_QUOTE,
    ),
    what_it_is="Una multa de tráfico por estacionar en zona prohibida.",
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
        Option(
            description="Acudir a una oficina que la carta no menciona.",
            exclusive=True,
            quote=FALSE_QUOTE,
        ),
    ],
    amount=QuotedValue(value="90 euros", quote="Importe de la multa: 90 euros"),
    where=[Channel(channel="Sede electrónica del Ayuntamiento.", quote=WHERE_QUOTE)],
    appeals=[
        Appeal(
            kind="Recurso de reposición", deadline_text="un mes", optional=True, quote=APPEAL_QUOTE
        )
    ],
    not_stated=["La carta no indica si la infracción resta puntos del carné."],
)

SECTIONS_IN_ORDER = ["veredicto", "que-es", "opciones", "importe", "donde", "recursos", "no-indica"]


@pytest.fixture(scope="module", autouse=True)
def _analyzer() -> None:
    """Load the spaCy model once for the whole module."""
    build_analyzer()


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _use(llm: FakeLLMClient) -> FakeLLMClient:
    app.dependency_overrides[get_llm] = lambda: llm
    return llm


def _assert_notices(html: str) -> None:
    assert LEGAL_NOTICE in html
    assert PRIVACY_NOTICE in html


def _assert_no_personal_data(html: str) -> None:
    assert not [value for value in PERSONAL_DATA if value in html]


# --- Page -----------------------------------------------------------------------------------


def test_index_shows_form_and_notices(client: TestClient) -> None:
    response = client.get("/")

    assert response.status_code == 200
    assert 'name="archivo"' in response.text
    assert 'name="texto"' in response.text
    assert 'hx-post="/explicar"' in response.text
    _assert_notices(response.text)


def test_form_submits_the_same_fields_to_the_same_route(client: TestClient) -> None:
    html = client.get("/").text
    form = html[html.index("<form") : html.index("</form>")]

    assert 'action="/explicar#resultado" method="post" enctype="multipart/form-data"' in form
    assert re.findall(r'\sname="([^"]+)"', form) == ["archivo", "texto"]
    for field in ("archivo", "texto"):
        assert len(re.findall(rf'<label [^>]*for="{field}"', form)) == 1
    assert "maxlength" not in form
    assert re.findall(r'<button type="submit"[^>]*>(.*?)</button>', form) == [
        '<span class="btn-idle">Explicar mi carta</span><span class="btn-busy">Analizando…</span>'
    ]


def test_waiting_screen_is_the_indicator_of_the_form(client: TestClient) -> None:
    html = client.get("/").text
    waiting = html[html.index('<div id="cargando"') : html.index('<div class="wrap hero">')]

    assert html.count('id="cargando"') == 1
    assert '<div id="cargando" class="waiting" role="status">' in waiting
    assert 'hx-indicator="#cargando"' in html
    assert 'hx-disabled-elt="find button[type=submit]"' in html
    # It hides its following siblings, so it must be the first block.
    assert re.search(r'<main id="contenido">\s*<div id="cargando"', html)
    assert "Analizando tu carta</h2>" in waiting
    # The steps advance by time: the text must not say which one is in progress (ADR 008).
    assert "El avance es orientativo." in waiting
    assert re.findall(r"<li>([^<]+)</li>", waiting) == [
        "Leer la carta",
        "Quitar tus datos personales",
        "Entender qué te piden",
        "Comprobar cada cita en la carta",
    ]


def test_waiting_screen_only_shows_during_an_htmx_request(client: TestClient) -> None:
    """HTMX adds the class: without JavaScript the form is sent and the screen never appears."""
    _fake()
    css = client.get("/static/style.css").text
    page = client.post("/explicar", data={"texto": LETTER}).text
    fragment = client.post("/explicar", data={"texto": LETTER}, headers={"HX-Request": "true"}).text

    assert "htmx-request" not in client.get("/").text + page
    assert 'data-section="veredicto"' in page
    assert 'data-section="veredicto"' in fragment
    assert 'id="cargando"' not in fragment
    assert ".waiting-content { display: none;" in css
    assert ".waiting.htmx-request .waiting-content { display: block; }" in css


def test_reduced_motion_removes_every_animation(client: TestClient) -> None:
    css = client.get("/static/style.css").text
    reduced = css[css.index("@media (prefers-reduced-motion: reduce)") :]

    assert "*, *::before, *::after { animation: none !important;" in reduced
    assert ".waiting-bar { display: none; }" in reduced


def test_file_input_works_without_javascript(client: TestClient) -> None:
    """Only the script hides the native input; what needs the script starts hidden."""
    html = client.get("/").text
    file_input = re.search(r'<input type="file"[^>]*>', html)
    alerts = re.findall(r"<p [^>]*data-file-error=[^>]*>", html)

    assert file_input is not None
    assert "hidden" not in file_input[0]
    assert f'data-max-bytes="{DEFAULT_LIMITS.max_bytes}"' in file_input[0]
    assert "dropzone-enhanced" not in html
    assert '<p id="archivo-elegido" role="status"></p>' in html
    assert re.search(r'<button type="button"[^>]* id="archivo-quitar" hidden>', html)
    assert len(alerts) == 3
    assert all(alert.endswith(" hidden>") for alert in alerts)


def test_dropzone_script_neither_reads_nor_sends_the_file(client: TestClient) -> None:
    assert '<script src="/static/dropzone.js" defer>' in client.get("/").text
    response = client.get("/static/dropzone.js")

    assert response.status_code == 200
    assert not re.search(
        r"FileReader|arrayBuffer|\.text\(|\.bytes\(|\.stream\(|\.slice\(|createObjectURL"
        r"|FormData|fetch|XMLHttpRequest|sendBeacon|WebSocket|htmx|[sS]ubmit\(",
        response.text,
    )


def test_home_sections_in_order(client: TestClient) -> None:
    """The result goes right after the form: without JavaScript it must not end up last."""
    html = client.get("/").text
    blocks = [
        "¿Tienes que hacer algo con esta carta?</h1>",
        "</form>",
        'id="resultado"',
        "De la carta a la respuesta</h2>",
        "Cómo funciona</h2>",
        "Comprobado, no supuesto</h2>",
    ]
    positions = [html.index(block) for block in blocks]

    assert positions == sorted(positions)


def test_illustration_is_invented_and_never_next_to_a_result(client: TestClient) -> None:
    html = client.get("/").text
    figure = html[html.index("<figure") : html.index("</figure>")]
    letter = figure[figure.index("example-letter") : figure.index("<svg")]
    phrases = re.findall(r"<mark>([^<]+)</mark>", letter)
    corpus = [path.read_text(encoding="utf-8") for path in (EVALS_DIR / "corpus").glob("*.txt")]

    assert "Ejemplo inventado" in figure
    assert re.findall(r'class="hidden-data">([^<]+)<', letter) == [
        "NOMBRE_1",
        "DNI_1",
        "MATRICULA_1",
    ]
    assert len(phrases) == 2
    assert corpus
    assert not [phrase for phrase in phrases if any(phrase in text for text in corpus)]
    css = client.get("/static/style.css").text
    assert ".result:has(> *) ~ .example { display: none; }" in css


def test_home_does_not_promise_what_the_app_does_not_do(client: TestClient) -> None:
    """The example letter (#69) changes this test when it arrives."""
    html = client.get("/").text

    # Dragging needs JavaScript: the only text that offers it is hidden until the script runs.
    assert re.findall(r"<[^>]*>[^<]*\barrastra\b", html, re.IGNORECASE) == [
        '<span id="archivo-arrastrar" hidden>Arrastra'
    ]
    assert "carta de ejemplo" not in html.lower()
    # Personal data is replaced, not deleted.
    assert not re.search(r"borra|elimina", html.lower())


def test_home_cites_the_real_size_of_the_corpus(client: TestClient) -> None:
    html = client.get("/").text
    names = [path.stem for path in (EVALS_DIR / "gold").glob("*.yaml")]
    real, public, synthetic = (
        sum(name.startswith(source) for name in names)
        for source in ("caso-", "publico-", "sintetico-")
    )

    assert real + public + synthetic == len(names)
    assert f"Probado con {len(names)} cartas" in html
    assert f"{real} son reales, {public} son impresos públicos y {synthetic} son inventadas" in html


def test_static_assets_are_served(client: TestClient) -> None:
    assert client.get("/static/style.css").status_code == 200
    assert client.get("/static/htmx.min.js").status_code == 200


def test_header_and_footer(client: TestClient) -> None:
    html = client.get("/").text
    header = html[html.index("<header") : html.index("</header>")]
    footer = html[html.index("<footer") : html.index("</footer>")]

    for link in ("Cómo funciona", "Privacidad"):
        assert f">{link}</a>" in header
    code_link = re.search(r"<a ([^>]*)>Código<span class=\"visually-hidden\">([^<]+)<", header)
    assert code_link
    assert 'target="_blank" rel="noopener"' in code_link[1]
    assert "se abre en otra pestaña" in code_link[2]
    assert LEGAL_NOTICE in footer
    assert "Código abierto · Licencia MIT" in footer


def test_internal_links_have_a_target(client: TestClient) -> None:
    html = client.get("/").text
    targets = re.findall(r'href="#([^"]+)"', html)

    assert {"contenido", "como-funciona", "privacidad"} <= set(targets)
    assert [target for target in targets if html.count(f'id="{target}"') != 1] == []


def test_fonts_are_served_by_the_app_with_their_licences(client: TestClient) -> None:
    urls = re.findall(r"url\(\"?([^)\"]+)", client.get("/static/style.css").text)

    assert len(urls) == 5
    for url in urls:
        assert url.startswith("/static/fonts/")
        response = client.get(url)
        assert response.status_code == 200
        assert response.headers["Content-Type"] == "font/woff2"
        assert response.content.startswith(b"wOF2")
    for licence in ("OFL-Inter.txt", "OFL-SpaceGrotesk.txt"):
        assert "SIL Open Font License" in client.get(f"/static/fonts/{licence}").text


def test_no_third_party_resources(client: TestClient) -> None:
    html = client.get("/").text
    css = client.get("/static/style.css").text
    resources = re.findall(r'\ssrc="([^"]+)"|<link[^>]*\shref="([^"]+)"', html)

    assert resources
    assert all((src or href).startswith("/static/") for src, href in resources)
    assert "@import" not in css
    assert not re.search(r"url\(\"?(https?:|//)", css)


def _contrast(first: str, second: str) -> float:
    """WCAG 2 contrast ratio of two `#RRGGBB` colours."""

    def luminance(colour: str) -> float:
        channels = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        red, green, blue = (
            c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels
        )
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue

    low, high = sorted((luminance(first), luminance(second)))
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize(
    ("foreground", "backgrounds", "minimum"),
    [
        ("tinta", "acento-suave blanco fondo si-fondo no-fondo revisar-fondo vencido-fondo", 4.5),
        ("texto-2", "acento-suave blanco fondo revisar-fondo", 4.5),
        ("texto-3", "blanco fondo revisar-fondo", 4.5),
        ("blanco", "tinta acento acento-fuerte", 4.5),
        ("texto-inverso", "tinta", 4.5),
        # Also the dashed border of the PDF area.
        ("acento", "blanco fondo acento-suave", 4.5),
        ("acento-fuerte", "blanco fondo", 4.5),
        ("si-texto", "si-fondo", 4.5),
        ("no-texto", "no-fondo", 4.5),
        ("revisar-texto", "revisar-fondo", 4.5),
        ("vencido-texto", "blanco vencido-fondo", 4.5),
        # Not text: the border that shows where a field is.
        ("borde-campo", "blanco", 3),
        # Not text: the focus ring, on every background it can appear on.
        ("acento", "si-fondo no-fondo revisar-fondo vencido-fondo", 3),
    ],
)
def test_colours_meet_wcag_aa(
    client: TestClient, foreground: str, backgrounds: str, minimum: float
) -> None:
    css = client.get("/static/style.css").text
    colours = dict(re.findall(r"--([\w-]+): (#[0-9A-F]{6});", css))

    for background in backgrounds.split():
        assert _contrast(colours[foreground], colours[background]) >= minimum, background


def test_vendored_htmx_matches_its_integrity_hash(client: TestClient) -> None:
    """The vendored file and the `integrity` attribute of the page must change together."""
    script = client.get("/static/htmx.min.js").content
    digest = base64.b64encode(hashlib.sha384(script).digest()).decode()

    assert f'integrity="sha384-{digest}"' in client.get("/").text


# --- Supported ------------------------------------------------------------------------------


def test_supported_letter_from_text(client: TestClient) -> None:
    llm = _use(FakeLLMClient({Classification: SANCTION, Explanation: EXPLANATION}))

    response = client.post("/explicar", data={"texto": LETTER})

    assert response.status_code == 200
    html = response.text
    assert "<h2>Sí, tienes que hacer algo</h2>" in html
    assert "Elige una" in html
    for quote in (PAY_QUOTE, ALLEGATIONS_QUOTE, WHERE_QUOTE, APPEAL_QUOTE):
        assert quote in html
    assert "veinte días naturales" in html
    assert "90 euros" in html
    assert "Opcional" in html
    assert "Solo si no estás de acuerdo con la resolución. No es una tarea pendiente." in html
    assert "<span>Plazo:</span> veinte días naturales" in html
    assert "resta puntos" in html
    positions = [html.index(f'data-section="{section}"') for section in SECTIONS_IN_ORDER]
    assert positions == sorted(positions)
    # The option whose quote is not in the letter was dropped by verification.
    assert FALSE_QUOTE not in html
    assert "oficina que la carta no menciona" not in html
    _assert_notices(html)
    _assert_no_personal_data(html)
    assert len(llm.calls) == 2


def test_supported_letter_from_pdf(client: TestClient) -> None:
    _use(FakeLLMClient({Classification: SANCTION, Explanation: EXPLANATION}))
    pdf = make_text_pdf([LETTER_LINES])

    response = client.post("/explicar", files={"archivo": ("carta.pdf", pdf, "application/pdf")})

    assert response.status_code == 200
    assert "<h2>Sí, tienes que hacer algo</h2>" in response.text
    assert PAY_QUOTE in response.text
    _assert_no_personal_data(response.text)


def test_dropped_verdict_quote_shows_review(client: TestClient) -> None:
    explanation = EXPLANATION.model_copy(
        update={"verdict": EXPLANATION.verdict.model_copy(update={"quote": FALSE_QUOTE})}
    )
    _use(FakeLLMClient({Classification: SANCTION, Explanation: explanation}))

    response = client.post("/explicar", data={"texto": LETTER})

    assert response.status_code == 200
    assert "Revisa la carta: puede haber algo que hacer" in response.text
    assert FALSE_QUOTE not in response.text


def _render_explanation(explanation: Explanation) -> str:
    return templates.get_template("_soportado.html").render(
        result=SimpleNamespace(explanation=explanation)
    )


def test_quotes_are_native_details() -> None:
    html = _render_explanation(EXPLANATION)

    quotes = re.findall(
        r'<details class="quote">\s*<summary>Lo que dice la carta</summary>\s*'
        r"<blockquote>«(.+?)»</blockquote>\s*</details>",
        html,
    )
    assert PAY_QUOTE in quotes
    assert len(quotes) == html.count("<blockquote")


def test_markers_in_quotes_are_shown_as_hidden_data() -> None:
    html = str(hide_markers("Expediente [REFERENCIA_1] a nombre de [NOMBRE_1] <b>"))

    assert "[REFERENCIA_1]" not in html
    assert "[NOMBRE_1]" not in html
    assert html.count('<span class="hidden-data">(dato personal oculto)</span>') == 2
    assert "&lt;b&gt;" in html


def test_quotes_render_markers_as_hidden_data() -> None:
    explanation = EXPLANATION.model_copy(
        update={
            "amount": QuotedValue(value="90 euros", quote="Expediente [REFERENCIA_1]: 90 euros")
        }
    )

    html = _render_explanation(explanation)

    assert "[REFERENCIA_1]" not in html
    assert 'Expediente <span class="hidden-data">(dato personal oculto)</span>: 90 euros' in html


def test_deadline_starting_with_fecha_limite_has_no_plazo_prefix() -> None:
    option = EXPLANATION.options[0].model_copy(
        update={"deadline_text": "Fecha límite: 15 de enero de 2026"}
    )
    explanation = EXPLANATION.model_copy(update={"options": [option], "appeals": []})

    html = _render_explanation(explanation)

    assert '<p class="deadline">Fecha límite: 15 de enero de 2026</p>' in html
    assert "Plazo:" not in html


@pytest.mark.parametrize(
    ("description", "html"),
    [
        (
            "Pagar con descuento (50,00€). Renuncias a alegar.",
            "<strong>Pagar con descuento (50,00€).</strong> Renuncias a alegar.",
        ),
        (
            "No hacer nada: la denuncia pasa a ser la sanción. Hay recargos.",
            "<strong>No hacer nada:</strong> la denuncia pasa a ser la sanción. Hay recargos.",
        ),
        ("Pagar la multa completa.", "<strong>Pagar la multa completa.</strong>"),
        ("Pagar <b>. Ya & <i>", "<strong>Pagar &lt;b&gt;.</strong> Ya &amp; &lt;i&gt;"),
    ],
)
def test_only_the_action_of_an_option_is_bold(description: str, html: str) -> None:
    option = EXPLANATION.options[0].model_copy(update={"description": description})
    for exclusive in (True, False):
        shown = option.model_copy(update={"exclusive": exclusive})
        page = _render_explanation(EXPLANATION.model_copy(update={"options": [shown]}))
        assert f'<p class="option-description">{html}</p>' in page


# --- Unsupported ----------------------------------------------------------------------------


def test_unsupported_letter(client: TestClient) -> None:
    llm = _use(FakeLLMClient({Classification: UNSUPPORTED, Explanation: EXPLANATION}))

    response = client.post("/explicar", data={"texto": UNSUPPORTED_LETTER})

    assert response.status_code == 200
    html = response.text
    assert "aún no está soportado" in html
    assert "recibo del IBI" in html
    assert 'data-section="veredicto"' not in html
    assert [call.schema for call in llm.calls] == [Classification]
    _assert_notices(html)
    _assert_no_personal_data(html)


# --- Errors ---------------------------------------------------------------------------------


def test_llm_failure(client: TestClient) -> None:
    _use(FakeLLMClient({}, error=LLMError("refusal")))

    response = client.post("/explicar", data={"texto": LETTER})

    assert response.status_code == 503
    assert ERROR_MESSAGES[PipelineErrorKind.LLM_FAILURE] in response.text
    assert 'data-error="fallo_llm"' in response.text
    _assert_notices(response.text)
    _assert_no_personal_data(response.text)


def test_scanned_pdf(client: TestClient) -> None:
    llm = _use(FakeLLMClient({Classification: SANCTION, Explanation: EXPLANATION}))

    response = client.post(
        "/explicar", files={"archivo": ("carta.pdf", make_image_pdf(), "application/pdf")}
    )

    assert response.status_code == 422
    assert ERROR_MESSAGES[PipelineErrorKind.SCANNED_PDF] in response.text
    assert llm.calls == []


def test_invalid_pdf(client: TestClient) -> None:
    llm = _use(FakeLLMClient({Classification: SANCTION, Explanation: EXPLANATION}))

    response = client.post(
        "/explicar", files={"archivo": ("carta.pdf", b"no soy un pdf", "application/pdf")}
    )

    assert response.status_code == 422
    assert ERROR_MESSAGES[PipelineErrorKind.INVALID_PDF] in response.text
    assert llm.calls == []


@pytest.mark.parametrize(
    ("data", "files"),
    [
        ({}, None),
        ({"texto": "   \n  "}, None),
        ({"texto": LETTER}, {"archivo": ("carta.pdf", b"%PDF-1.4", "application/pdf")}),
    ],
    ids=["nothing", "blank-text", "both"],
)
def test_input_error(
    client: TestClient, data: dict[str, str], files: dict[str, tuple[str, bytes, str]] | None
) -> None:
    llm = _use(FakeLLMClient({Classification: SANCTION, Explanation: EXPLANATION}))

    response = client.post("/explicar", data=data, files=files)

    assert response.status_code == 422
    assert INPUT_ERROR_MESSAGE in response.text
    assert llm.calls == []


# --- HTMX -----------------------------------------------------------------------------------


def test_htmx_request_returns_fragment(client: TestClient) -> None:
    _use(FakeLLMClient({Classification: SANCTION, Explanation: EXPLANATION}))

    fragment = client.post("/explicar", data={"texto": LETTER}, headers={"HX-Request": "true"})
    page = client.post("/explicar", data={"texto": LETTER})

    assert fragment.status_code == page.status_code == 200
    assert "<html" not in fragment.text
    assert 'data-section="veredicto"' in fragment.text
    assert FIXED_NOTICE in fragment.text
    assert "<html" in page.text
    assert 'data-section="veredicto"' in page.text


# --- Protection: limits ---------------------------------------------------------------------


def _fake() -> FakeLLMClient:
    return _use(FakeLLMClient({Classification: SANCTION, Explanation: EXPLANATION}))


def test_rate_limit_per_ip(client: TestClient) -> None:
    llm = _fake()
    for _ in range(RATE_LIMIT):
        assert client.post("/explicar", data={"texto": LETTER}).status_code == 200
    calls = len(llm.calls)

    rejected = client.post("/explicar", data={"texto": LETTER})
    fragment = client.post("/explicar", data={"texto": LETTER}, headers={"HX-Request": "true"})

    assert rejected.status_code == fragment.status_code == 429
    assert 0 < int(rejected.headers["Retry-After"]) <= 3600
    assert "Has enviado muchas cartas seguidas" in rejected.text
    assert "<html" in rejected.text
    assert "<html" not in fragment.text
    assert len(llm.calls) == calls
    # Only sending letters is limited.
    assert client.get("/").status_code == 200


def test_forged_forwarded_header_does_not_avoid_the_rate_limit(client: TestClient) -> None:
    statuses = [
        client.post("/explicar", headers={"X-Forwarded-For": f"203.0.113.{i}"}).status_code
        for i in range(RATE_LIMIT + 1)
    ]

    assert statuses == [422] * RATE_LIMIT + [429]


def test_clients_behind_a_trusted_proxy_have_their_own_limit(client: TestClient) -> None:
    app.state.proxy_hops = 1

    def send(ip: str) -> int:
        return client.post("/explicar", headers={"X-Forwarded-For": ip}).status_code

    assert [send("203.0.113.1") for _ in range(RATE_LIMIT + 1)][-1] == 429
    assert send("203.0.113.2") == 422


def test_text_over_the_limit(client: TestClient) -> None:
    llm = _fake()
    for size in (DEFAULT_LIMITS.max_text_chars, 2 * 1024 * 1024):
        response = client.post("/explicar", data={"texto": LETTER * (size // len(LETTER) + 1)})

        assert response.status_code == 422
        assert 'data-error="texto_demasiado_largo"' in response.text
        assert "estacionar en zona prohibida" not in response.text
    assert llm.calls == []


def test_pdf_over_the_page_and_size_limits(client: TestClient) -> None:
    llm = _fake()
    too_many_pages = make_text_pdf([LETTER_LINES] * (DEFAULT_LIMITS.max_pages + 1))
    too_large = b"%PDF-1.4" + b"x" * DEFAULT_LIMITS.max_bytes

    for pdf, error in (
        (too_many_pages, "demasiadas_paginas"),
        (too_large, "fichero_demasiado_grande"),
    ):
        response = client.post("/explicar", files={"archivo": ("c.pdf", pdf, "application/pdf")})
        assert response.status_code == 422
        assert f'data-error="{error}"' in response.text
    assert llm.calls == []


def _send_large_body(client: TestClient, *, declared: bool) -> Response:
    head = (
        b'--x\r\nContent-Disposition: form-data; name="archivo"; filename="c.pdf"\r\n'
        b"Content-Type: application/pdf\r\n\r\n"
    )
    body = head + b"x" * MAX_BODY_BYTES + b"\r\n--x--\r\n"
    chunks = (body[i : i + 65536] for i in range(0, len(body), 65536))
    return client.post(
        "/explicar",
        content=body if declared else chunks,
        headers={"Content-Type": "multipart/form-data; boundary=x"},
    )


@pytest.mark.parametrize("declared", [True, False], ids=["content-length", "chunked"])
def test_body_over_the_limit(client: TestClient, declared: bool) -> None:
    llm = _fake()

    response = _send_large_body(client, declared=declared)

    assert ("content-length" in response.request.headers) is declared
    assert response.status_code == 413
    assert BODY_TOO_LARGE.message in response.text
    assert llm.calls == []


def test_uploads_are_never_written_to_disk(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    rollovers: list[object] = []
    monkeypatch.setattr(tempfile.SpooledTemporaryFile, "rollover", rollovers.append)
    _fake()

    pdf = b"x" * (DEFAULT_LIMITS.max_bytes - 1)
    response = client.post("/explicar", files={"archivo": ("c.pdf", pdf, "application/pdf")})

    assert response.status_code == 422
    assert rollovers == []


@pytest.mark.parametrize(
    ("kwargs", "status"),
    [
        # The letter sent as the file field, but as plain text.
        ({"data": {"archivo": LETTER}}, 422),
        ({"content": LETTER.encode(), "headers": {"Content-Type": "multipart/form-data"}}, 400),
    ],
    ids=["wrong-type", "broken-form"],
)
def test_invalid_forms_do_not_echo_the_letter(
    client: TestClient, kwargs: dict[str, object], status: int
) -> None:
    _fake()

    response = client.post("/explicar", **kwargs)  # type: ignore[arg-type]

    assert response.status_code == status
    assert 'role="alert"' in response.text
    assert "estacionar" not in response.text
    _assert_no_personal_data(response.text)


# --- Protection: malicious PDFs --------------------------------------------------------------


@pytest.mark.parametrize(
    ("make_pdf", "limits", "kind"),
    [
        (make_slow_pdf, IngestLimits(max_pdf_seconds=2), PipelineErrorKind.PDF_TIMEOUT),
        (make_expanding_pdf, DEFAULT_LIMITS, PipelineErrorKind.PDF_OUT_OF_MEMORY),
        (lambda: b"no soy un pdf", DEFAULT_LIMITS, PipelineErrorKind.INVALID_PDF),
    ],
    ids=["time", "memory", "damaged"],
)
def test_malicious_pdf_is_rejected_and_the_app_keeps_working(
    client: TestClient,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    make_pdf: Callable[[], bytes],
    limits: IngestLimits,
    kind: PipelineErrorKind,
) -> None:
    llm = _fake()
    caplog.set_level(logging.INFO, logger="carta_clara")

    with monkeypatch.context() as patch:
        patch.setattr("carta_clara.web.app.explain", partial(explain, limits=limits))
        response = client.post(
            "/explicar", files={"archivo": ("c.pdf", make_pdf(), "application/pdf")}
        )

    assert response.status_code == 422
    assert f'data-error="{kind.value}"' in response.text
    assert ERROR_MESSAGES[kind] in response.text
    assert llm.calls == []
    # Each reason is different in the log.
    assert [(e["event"], e["error"]) for e in _events(caplog)] == [("pipeline", kind.value)]

    assert client.get("/").status_code == 200
    pdf = make_text_pdf([LETTER_LINES])
    response = client.post("/explicar", files={"archivo": ("c.pdf", pdf, "application/pdf")})
    assert response.status_code == 200


def test_busy_server(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    llm = _fake()
    limits = IngestLimits(max_pdf_seconds=0.05)
    monkeypatch.setattr("carta_clara.web.app.explain", partial(explain, limits=limits))

    with _pdf_turn:
        pdf = make_text_pdf([LETTER_LINES])
        response = client.post("/explicar", files={"archivo": ("c.pdf", pdf, "application/pdf")})

    assert response.status_code == 503
    assert ERROR_MESSAGES[PipelineErrorKind.SERVER_BUSY] in response.text
    assert llm.calls == []


# --- Protection: logs -----------------------------------------------------------------------


def _events(caplog: pytest.LogCaptureFixture) -> list[dict[str, object]]:
    return [
        json.loads(record.getMessage())
        for record in caplog.records
        if record.name.startswith("carta_clara")
    ]


@pytest.mark.parametrize(
    ("env", "url"),
    [
        ({"UVICORN_HOST": "0.0.0.0", "UVICORN_PORT": "8000"}, "http://0.0.0.0:8000"),
        ({}, None),
    ],
)
def test_startup_is_logged_with_the_url(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    env: dict[str, str],
    url: str | None,
) -> None:
    for name in ("UVICORN_HOST", "UVICORN_PORT"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    with TestClient(app):
        pass

    assert [(e["event"], e["url"]) for e in _events(caplog)] == [("startup", url)]


def _assert_no_letter_in_logs(caplog: pytest.LogCaptureFixture) -> None:
    """No logger, of any library and at any level, wrote a distinctive word of the letter."""
    logs = caplog.text.lower()
    word = re.compile(r"[^\W\d_]{5,}")
    assert not set(word.findall(LETTER.lower())) & set(word.findall(logs))
    assert not [value for value in PERSONAL_DATA if value.lower() in logs]


@pytest.mark.parametrize("line", LETTER_LINES)
def test_the_log_check_detects_any_line_of_the_letter(
    caplog: pytest.LogCaptureFixture, line: str
) -> None:
    """Guards the helper: a check that never fails would hide a real leak."""
    logging.getLogger("otra.libreria").warning("procesando: %s", line)

    with pytest.raises(AssertionError):
        _assert_no_letter_in_logs(caplog)


@pytest.mark.parametrize("as_pdf", [False, True], ids=["text", "pdf"])
def test_logs_of_a_request_have_the_trace_but_no_letter_text(
    client: TestClient, caplog: pytest.LogCaptureFixture, as_pdf: bool
) -> None:
    _fake()
    caplog.set_level(logging.DEBUG)

    if as_pdf:
        pdf = make_text_pdf([LETTER_LINES])
        response = client.post("/explicar", files={"archivo": ("c.pdf", pdf, "application/pdf")})
    else:
        response = client.post("/explicar", data={"texto": LETTER})

    assert response.status_code == 200
    [event] = _events(caplog)
    assert (event["event"], event["status"]) == ("pipeline", "soportado")
    assert len(event["trace"]["steps"]) == 5  # type: ignore[index]
    _assert_no_letter_in_logs(caplog)


def test_unexpected_error_shows_and_logs_no_letter_text(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """The test client re-raises what reaches the server, so this also checks nothing does."""
    _use(FakeLLMClient({}, error=RuntimeError(LETTER)))
    caplog.set_level(logging.DEBUG)

    response = client.post("/explicar", data={"texto": LETTER})

    assert response.status_code == 500
    assert UNEXPECTED_ERROR.message in response.text
    assert "estacionar" not in response.text
    [event] = _events(caplog)
    assert (event["event"], event["error"]) == ("unhandled_error", "RuntimeError")
    assert any(str(frame).startswith("llm.py:") for frame in event["stack"])  # type: ignore[attr-defined]
    _assert_no_letter_in_logs(caplog)


def test_rejected_requests_are_logged_without_the_ip(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    app.state.proxy_hops = 1
    caplog.set_level(logging.DEBUG, logger="carta_clara")

    for _ in range(RATE_LIMIT + 1):
        client.post("/explicar", headers={"X-Forwarded-For": "203.0.113.77"})

    assert [(e["event"], e["status"]) for e in _events(caplog)] == [("request_rejected", 429)]
    assert "203.0.113.77" not in caplog.text
    assert logging.getLogger("uvicorn.access").disabled
    # WebSocket handshakes are logged with their IP here, at INFO.
    assert not logging.getLogger("uvicorn.error").isEnabledFor(logging.INFO)


def test_failure_of_the_error_page_itself_is_also_contained(
    client: TestClient, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: object, **kwargs: object) -> None:
        raise RuntimeError(LETTER)

    _fake()
    monkeypatch.setattr(templates, "TemplateResponse", broken)
    caplog.set_level(logging.DEBUG)

    response = client.post("/explicar", data={"texto": LETTER})

    assert (response.status_code, response.text) == (500, UNEXPECTED_ERROR.message)
    assert "Content-Security-Policy" in response.headers
    _assert_no_letter_in_logs(caplog)


# --- Protection: headers --------------------------------------------------------------------


def test_security_headers_are_in_every_response(client: TestClient) -> None:
    _use(FakeLLMClient({}, error=RuntimeError("bug")))
    responses = [client.get("/"), client.get("/static/app.js"), client.get("/no-existe")]
    responses += [client.post("/explicar", data={"texto": LETTER}) for _ in range(RATE_LIMIT + 1)]

    assert {response.status_code for response in responses} == {200, 404, 500, 429}
    for response in responses:
        assert {name: response.headers.get(name) for name in SECURITY_HEADERS} == SECURITY_HEADERS
        is_static = response.request.url.path.startswith("/static/")
        assert (response.headers.get("Cache-Control") == "no-store") is not is_static


def test_content_security_policy_is_not_relaxed() -> None:
    """Exact on purpose: any change to the policy must be deliberate."""
    assert SECURITY_HEADERS["Content-Security-Policy"].split("; ") == [
        "default-src 'none'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self'",
        "font-src 'self'",
        "connect-src 'self'",
        "form-action 'self'",
        "base-uri 'none'",
        "frame-ancestors 'none'",
    ]


def test_page_has_nothing_the_content_security_policy_blocks(client: TestClient) -> None:
    _fake()
    html = client.post("/explicar", data={"texto": LETTER}).text

    assert "unsafe" not in SECURITY_HEADERS["Content-Security-Policy"]
    assert "hx-on" not in html
    assert not re.search(r"<style|\sstyle=|\son\w+=|<script(?![^>]*\ssrc=\"/static/)", html)
    assert "http://" not in html


# --- Protection: daily limit ----------------------------------------------------------------


def test_daily_limit_of_the_whole_demo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(DAILY_LIMIT_ENV, "2")
    llm = _fake()
    try:
        with TestClient(app) as client:
            app.state.proxy_hops = 1

            def send(ip: int, **form: object) -> Response:
                headers = {"X-Forwarded-For": f"203.0.113.{ip}"}
                return client.post("/explicar", headers=headers, **form)  # type: ignore[arg-type]

            # Letters that never reach the LLM do not use up the day.
            broken = {"archivo": ("c.pdf", b"no soy un pdf", "application/pdf")}
            assert [send(1, files=broken).status_code for _ in range(3)] == [422] * 3
            assert [send(ip, data={"texto": LETTER}).status_code for ip in (2, 3)] == [200, 200]
            calls = len(llm.calls)

            rejected = send(4, data={"texto": LETTER})

            assert rejected.status_code == 503
            assert "La demo ha alcanzado el límite de hoy, vuelve mañana" in rejected.text
            assert 0 < int(rejected.headers["Retry-After"]) <= 24 * 3600
            assert len(llm.calls) == calls == 4
    finally:
        app.dependency_overrides.clear()


def test_failed_llm_calls_count_for_the_daily_limit(client: TestClient) -> None:
    """A failed call may have been billed."""
    app.state.daily_limiter = DailyLimiter(1)
    llm = _use(FakeLLMClient({}, error=LLMError("refusal")))

    responses = [client.post("/explicar", data={"texto": LETTER}) for _ in range(2)]

    assert ERROR_MESSAGES[PipelineErrorKind.LLM_FAILURE] in responses[0].text
    assert "límite de hoy" in responses[1].text
    assert len(llm.calls) == 1


def test_only_unexpected_errors_after_calling_the_llm_count_for_the_daily_limit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bug before the first call must not let anyone close the demo for free."""

    def broken(*args: object) -> None:
        raise RuntimeError("bug")

    app.state.daily_limiter = DailyLimiter(1)
    llm = _fake()

    def send() -> int:
        return client.post("/explicar", data={"texto": LETTER}).status_code

    with monkeypatch.context() as patch:
        patch.setattr("carta_clara.pipeline.anonymize", broken)
        assert [send(), send()] == [500, 500]
    assert llm.calls == []
    with monkeypatch.context() as patch:
        patch.setattr("carta_clara.pipeline.verify", broken)
        assert send() == 500
    assert len(llm.calls) == 2
    assert send() == 503
    assert len(llm.calls) == 2
