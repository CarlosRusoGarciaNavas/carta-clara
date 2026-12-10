"""API tests of the web app with `FakeLLMClient`: never the real API.

The real pipeline runs (ingestion, anonymization, verification); only the model is fake.
Every letter below is invented: no real person's data.
"""

import base64
import hashlib
import html as html_module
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
from carta_clara.pipeline import ERROR_MESSAGES, explain_with_text
from carta_clara.schemas import (
    Appeal,
    Channel,
    Classification,
    DocumentType,
    DroppedItem,
    DropReason,
    Explanation,
    Option,
    PipelineErrorKind,
    QuotedValue,
    Verdict,
    VerdictAction,
    VerifiedExplanation,
    VerifiedVerdict,
)
from carta_clara.web.app import (
    INPUT_ERROR_MESSAGE,
    app,
    get_llm,
    hide_markers,
    letter_view,
    shown_quotes,
    templates,
)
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

SECTIONS_IN_ORDER = [
    "veredicto",
    "datos-clave",
    "que-es",
    "opciones",
    "donde",
    "recursos",
    "no-indica",
    "aviso",
]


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


SLOW_NOTICE = "Está tardando más de lo habitual. Seguimos esperando la respuesta."


def test_slow_notice_starts_empty_in_the_waiting_screen(client: TestClient) -> None:
    """Empty until the script fills it: nothing is shown or announced ahead of time (#119)."""
    html = client.get("/").text
    waiting = html[html.index('<div id="cargando"') : html.index('<div class="wrap hero">')]

    notice = re.search(r'<p id="espera-larga"[^>]*>(.*?)</p>', waiting)
    assert notice is not None
    assert notice.group(1) == ""
    assert 'class="waiting-slow"' in notice.group(0)
    assert 'role="status"' in notice.group(0)
    assert f'data-message="{SLOW_NOTICE}"' in notice.group(0)
    assert "style=" not in notice.group(0)
    # Timed, not real progress (ADR 008): it promises no time and names no step.
    assert not re.search(r"paso|segundo|minuto|\d", SLOW_NOTICE, re.IGNORECASE)


def test_slow_notice_is_timed_and_reset_on_every_request(client: TestClient) -> None:
    js = client.get("/static/app.js").text

    assert "const SLOW_AFTER_MS = 20000;" in js
    reset = js[js.index("const resetSlowNotice") :]
    reset = reset[: reset.index("};")]
    assert "clearTimeout(slowTimer);" in reset
    assert 'slowNotice.textContent = "";' in reset

    start = js.index('"htmx:beforeRequest"')
    before = js[start : js.index("});", start)]
    assert before.index("resetSlowNotice();") < before.index("setTimeout(")
    assert "slowNotice.textContent = slowNotice.dataset.message;" in before
    assert "SLOW_AFTER_MS" in before

    # Success or failure, the notice never outlives its request.
    after = js[js.index('"htmx:afterRequest"') :]
    assert after.index("resetSlowNotice();") < after.index("if (event.detail.successful) return;")


def test_slow_notice_needs_no_animation(client: TestClient) -> None:
    """Reduced motion removes every animation: the notice must appear without one."""
    css = client.get("/static/style.css").text
    rule = css[css.index(".waiting-slow {") :]
    rule = rule[: rule.index("}")]

    assert "animation" not in rule
    assert "transition" not in rule
    assert ".waiting-slow:empty { display: none; }" in css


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


def test_form_buttons_of_error_cards_move_the_focus_and_open_the_file_picker(
    client: TestClient,
) -> None:
    script = client.get("/static/app.js").text

    assert "a[data-focus-field]" in script
    handler = script[script.index('addEventListener("click"') :]
    handler = handler[: handler.index("\n  });")]
    assert ".focus(" in handler
    assert not re.search(r"fetch|XMLHttpRequest|htmx|[sS]ubmit", handler)
    # «Probar con otro archivo» opens the picker (#111), and only for the file field: the only
    # `click` is the fallback of `showPicker`, never on a button of the form.
    picker = handler[handler.index('if (field.type !== "file") return;') :]
    assert "field.showPicker()" in picker
    assert re.findall(r"\.click\(\)", handler) == [".click()"]
    assert "field.click();" in picker
    assert "catch" in picker


def test_favicon_is_the_logo_served_by_the_app(client: TestClient) -> None:
    html = client.get("/").text
    icon = client.get("/static/favicon.svg")
    legacy = client.get("/favicon.ico", follow_redirects=False)

    assert '<link rel="icon" href="/static/favicon.svg" type="image/svg+xml">' in html
    assert icon.status_code == 200
    assert icon.headers["Content-Type"].startswith("image/svg+xml")
    assert "<script" not in icon.text and "style=" not in icon.text
    # Browsers that still ask for it get the logo, not a 404 in the console.
    assert legacy.status_code == 301
    assert legacy.headers["Location"] == "/static/favicon.svg"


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
    html = client.get("/").text

    # Dragging needs JavaScript: the only text that offers it is hidden until the script runs.
    assert re.findall(r"<[^>]*>[^<]*\barrastra\b", html, re.IGNORECASE) == [
        '<span id="archivo-arrastrar" hidden>Arrastra'
    ]
    # The example letter (#69) is offered only through a plain link to its page.
    assert re.findall(r"<a [^>]*>[^<]*carta de ejemplo", html, re.IGNORECASE) == [
        '<a class="example-link" href="/ejemplo#resultado">¿No tienes una a mano? Prueba con una'
        " carta de ejemplo"
    ]
    assert client.get("/ejemplo").status_code == 200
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
        # A quote marked in the letter, and the one just opened.
        ("texto-2", "resalte resalte-fuerte", 4.5),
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
    assert "Qué puedes hacer: elige una" in html
    for quote in (PAY_QUOTE, ALLEGATIONS_QUOTE, WHERE_QUOTE, APPEAL_QUOTE):
        assert quote in html
    assert "veinte días naturales" in html
    assert "90 euros" in html
    assert "Opcional" in html
    assert "Solo si no estás de acuerdo con la carta. No es una tarea pendiente." in html
    assert '<span class="badge deadline">Plazo: veinte días naturales</span>' in html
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
    html = response.text
    assert "<h2>Revisa la carta con calma</h2>" in html
    assert 'class="verdict-head verdict-revisar"' in html
    assert "una resolución sancionadora" in html
    assert "La envía: AYUNTAMIENTO DE PRUEBASVILLA." in html
    assert FALSE_QUOTE not in html
    assert EXPLANATION.verdict.sentence not in html
    _assert_notices(html)
    _assert_no_personal_data(html)


def _render_explanation(
    explanation: Explanation | VerifiedExplanation, classification: Classification = SANCTION
) -> str:
    return templates.get_template("_soportado.html").render(
        result=SimpleNamespace(explanation=explanation, classification=classification)
    )


REVIEW_SECTIONS = ["veredicto", "sabemos", "no-confirmado", "pasos", "aviso"]


def _review(
    sentence: str = "Revisa: quizá debas pagar 90 euros en veinte días naturales.",
) -> VerifiedExplanation:
    """A `revisar` explanation that still holds verified items and dropped ones."""
    return VerifiedExplanation(
        verdict=VerifiedVerdict(action=VerdictAction.REVIEW, sentence=sentence, quote=None),
        what_it_is=EXPLANATION.what_it_is,
        options=EXPLANATION.options[:2],
        amount=EXPLANATION.amount,
        points=QuotedValue(value="4 puntos", quote="detracción de 4 puntos"),
        where=EXPLANATION.where,
        appeals=EXPLANATION.appeals,
        not_stated=EXPLANATION.not_stated,
        dropped_items=[
            DroppedItem(field="options[2]", quote=FALSE_QUOTE, reason=DropReason.QUOTE_NOT_FOUND)
        ],
    )


def test_review_shows_only_fixed_texts_and_the_classification() -> None:
    explanation = _review()

    html = _render_explanation(explanation)

    positions = [html.index(f'data-section="{section}"') for section in REVIEW_SECTIONS]
    assert positions == sorted(positions)
    assert "Lo que sí sabemos" in html
    assert "Es <strong>una resolución sancionadora</strong>." in html
    assert "Lo que no hemos podido confirmar" in html
    assert "Qué te recomendamos" in html
    assert html.count("<li>") >= 3
    assert FIXED_NOTICE in html
    # Nothing from the explanation: neither what was dropped nor what was verified.
    shown = [
        explanation.verdict.sentence,
        explanation.what_it_is,
        FALSE_QUOTE,
        "options[2]",
        "cita_no_encontrada",
        "90 euros",
        "4 puntos",
        "veinte días",
        WHERE_QUOTE,
        APPEAL_QUOTE,
        "Recurso de reposición",
        *explanation.not_stated,
        *(option.description for option in explanation.options),
    ]
    assert [text for text in shown if text in html] == []
    assert "<details" not in html
    assert "<blockquote" not in html


def test_review_without_issuer_and_with_a_marker_in_it() -> None:
    without = _render_explanation(_review(), SANCTION.model_copy(update={"issuer": None}))
    marked = _render_explanation(
        _review(), SANCTION.model_copy(update={"issuer": "Jefatura de [NOMBRE_1]"})
    )

    assert "La envía" not in without
    assert "[NOMBRE_1]" not in marked
    assert (
        'La envía: Jefatura de <span class="hidden-data">(dato personal oculto)</span>.' in marked
    )


@pytest.mark.parametrize("document_type", [t for t in DocumentType if t is not DocumentType.OTHER])
def test_review_names_every_supported_letter_type(document_type: DocumentType) -> None:
    classification = SANCTION.model_copy(update={"document_type": document_type})

    html = _render_explanation(_review(), classification)

    assert re.search(r"Es <strong>un[a]? [^<]+</strong>\.", html)


def test_review_chosen_by_the_model_hides_its_own_sentence(client: TestClient) -> None:
    sentence = "Revisa la carta: parece que debes pagar 90 euros."
    explanation = EXPLANATION.model_copy(
        update={"verdict": Verdict(action=VerdictAction.REVIEW, sentence=sentence, quote=PAY_QUOTE)}
    )
    _use(FakeLLMClient({Classification: SANCTION, Explanation: explanation}))

    html = client.post("/explicar", data={"texto": LETTER}).text

    assert "<h2>Revisa la carta con calma</h2>" in html
    assert sentence not in html
    assert PAY_QUOTE not in html


def test_quotes_are_native_details() -> None:
    html = _render_explanation(EXPLANATION)

    quotes = re.findall(
        r'<details class="quote">\s*<summary>Lo que dice la carta'
        r'<span class="visually-hidden"> [^<]+</span></summary>\s*'
        r"<blockquote>«(.+?)»</blockquote>\s*"
        r'<div class="quote-actions" data-slot="ver-en-la-carta"></div>\s*</details>',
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

    assert '<span class="badge deadline">Fecha límite: 15 de enero de 2026</span>' in html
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


def _explanation(html: str) -> str:
    """The result without the anonymized letter of «Ver en la carta», which follows it."""
    start = html.index('<article class="explanation">')
    letter = html.find('data-section="tu-carta"', start)
    return html[start : letter if letter != -1 else html.index("</article>", start)]


def _section(html: str, name: str) -> str:
    """The HTML of the block marked `data-section="name"`, up to the next marked block."""
    start = html.index(f'data-section="{name}"')
    following = html.find("data-section=", start + 1)
    return html[start : following if following != -1 else None]


def test_each_quote_has_its_own_accessible_name() -> None:
    explanation = EXPLANATION.model_copy(
        update={"points": QuotedValue(value="0", quote="Puntos: 0")}
    )

    html = _render_explanation(explanation)

    names = re.findall(
        r'<summary>Lo que dice la carta<span class="visually-hidden"> ([^<]+)</span>', html
    )
    assert names == [
        "sobre el veredicto",
        "sobre el importe",
        "sobre los puntos",
        "sobre la opción 1",
        "sobre la opción 2",
        "sobre la opción 3",
        "sobre dónde hacerlo, punto 1",
        "sobre el recurso 1",
    ]


def test_key_figures_only_when_they_exist_and_with_their_quote() -> None:
    html = _render_explanation(EXPLANATION)

    figures = _section(html, "datos-clave")
    assert "Importe de la multa" in figures
    assert '<p class="key-value">90 euros</p>' in figures
    assert "Importe de la multa: 90 euros" in figures
    assert "Puntos del carné" not in figures
    assert "Primera fecha límite" not in html

    bare = _render_explanation(EXPLANATION.model_copy(update={"amount": None}))
    assert 'data-section="datos-clave"' not in bare


def test_options_are_equal_cards_and_doing_nothing_is_dashed() -> None:
    do_nothing = Option(
        description="No hacer nada: la denuncia pasa a ser la sanción.",
        exclusive=True,
        quote="La denuncia surtirá efecto de acto resolutorio",
    )
    explanation = EXPLANATION.model_copy(update={"options": [*EXPLANATION.options[:2], do_nothing]})

    html = _render_explanation(explanation)

    cards = re.findall(r'<li class="([^"]*option-card[^"]*)">', html)
    assert cards == ["card option-card"] * 2 + ["card option-card option-card-idle"]
    idle = html[html.index("option-card-idle") :]
    assert "<strong>No hacer nada:</strong>" in idle
    assert "Ninguna es mejor que otra: depende de tu caso." in html


def test_a_single_option_is_not_a_choice() -> None:
    explanation = EXPLANATION.model_copy(update={"options": EXPLANATION.options[:1]})

    html = _render_explanation(explanation)

    assert '<h2 id="opciones-titulo" class="section-title">Qué puedes hacer</h2>' in html
    assert "elige una" not in html


def test_no_verdict_shows_appeals_and_where_as_optional() -> None:
    explanation = EXPLANATION.model_copy(
        update={
            "verdict": Verdict(
                action=VerdictAction.NO, sentence="No tienes que pagar nada.", quote=PAY_QUOTE
            ),
            "options": [],
            "amount": None,
        }
    )

    html = _render_explanation(explanation)

    assert "<h2>No tienes que hacer nada</h2>" in html
    assert 'class="verdict-head verdict-no"' in html
    optional = html[html.index('data-section="recursos"') : html.index('data-section="no-indica"')]
    assert "Si aun así quieres recurrir" in optional
    assert '<span class="badge">Opcional</span>' in optional
    assert "Es opcional. Con esta carta no lo necesitas." in optional
    assert "Plazo: un mes" in optional
    # Where to do it belongs to the optional appeal, not to a task.
    assert optional.index("Recurso de reposición") < optional.index("Dónde hacerlo")
    assert ">Recursos</h2>" not in html
    assert "Qué puedes hacer" not in html


def test_slots_for_later_actions_are_empty() -> None:
    html = _render_explanation(EXPLANATION)

    assert '<div class="verdict-actions" data-slot="copiar-imprimir"></div>' in html
    slots = html.count('<div class="quote-actions" data-slot="ver-en-la-carta"></div>')
    assert slots == html.count("<details") > 0
    # Nothing that looks usable and does nothing yet.
    assert "<button" not in html
    assert "<a " not in html
    assert "Ver en la carta" not in html


# --- «Ver en la carta» (#108) -----------------------------------------------------------------

LETTER_LINK = re.compile(r'<a class="letter-link" href="#(cita-\d+)" data-letter-quote="\1"')


def _letter(html: str) -> str:
    """The anonymized letter shown in «Ver en la carta»."""
    start = html.index('<div class="letter-text" id="carta-texto">')
    return html[start : html.index("</div>", start)]


def _letter_as_text(html: str) -> str:
    """The letter as plain text: markers back in brackets, tags removed, entities decoded."""
    letter = re.sub(r'<span class="letter-marker">([A-Z]+_\d+)</span>', r"[\1]", _letter(html))
    letter = re.sub(r"<[^>]+>", "", letter.split(">", 1)[1])
    return html_module.unescape(letter)


def test_each_quote_links_to_its_place_in_the_letter(client: TestClient) -> None:
    _fake()

    html = client.post("/explicar", data={"texto": LETTER}).text

    anchors = LETTER_LINK.findall(html)
    # Every quote shown has its link (the dropped one has neither quote nor link).
    assert len(anchors) == html.count("<details") == 6
    letter = _letter(html)
    for anchor in set(anchors):
        assert letter.count(f'id="{anchor}"') == 1
        assert re.search(rf'<mark class="letter-hit" data-quotes="[^"]*\b{anchor}\b', letter)
    # The verdict and the first option cite the same sentence: one place, one anchor.
    assert anchors.count("cita-1") == 2
    assert 'Ver en la carta<span class="visually-hidden"> la cita sobre el veredicto' in html
    assert FALSE_QUOTE not in html


@pytest.mark.parametrize("source", ["texto", "archivo"])
def test_letter_is_the_anonymized_text_sent_to_the_model(client: TestClient, source: str) -> None:
    llm = _fake()
    if source == "texto":
        response = client.post("/explicar", data={"texto": LETTER})
    else:
        pdf = make_text_pdf([LETTER_LINES])
        response = client.post("/explicar", files={"archivo": ("c.pdf", pdf, "application/pdf")})

    html = response.text
    _assert_no_personal_data(html)
    letter = _letter(html)
    for label in ("NOMBRE_1", "DNI_1", "MATRICULA_1"):
        assert f'<span class="letter-marker">{label}</span>' in letter
    # The text the model received (the classification gets it bare), not the original. That
    # it is the very same text is proved in `test_pipeline.py`.
    shown = _letter_as_text(html)
    assert [c.text_length for c in llm.calls if c.schema is Classification] == [len(shown)]
    assert "Hecho denunciado: estacionar en zona prohibida." in shown


def test_letter_text_is_escaped() -> None:
    text = 'Aviso <script>alert("x")</script> & [NOMBRE_1] <b>debe</b> pagar 90 euros.'

    view = letter_view(text, ["[NOMBRE_1] <b>debe</b> pagar 90 euros"])

    assert view is not None
    assert "<script>" not in view.html
    assert "&lt;script&gt;" in view.html
    assert "&lt;b&gt;debe&lt;/b&gt;" in view.html
    assert '<span class="letter-marker">NOMBRE_1</span>' in view.html


def test_overlapping_quotes_share_the_marked_stretch() -> None:
    text = "Puede pagar 45 euros en veinte días naturales desde hoy."
    whole, part = "Puede pagar 45 euros en veinte días naturales", "45 euros en veinte días"

    view = letter_view(text, [whole, part])

    assert view is not None
    assert view.anchors == {whole: "cita-1", part: "cita-2"}
    assert str(view.html) == (
        '<span class="letter-anchor" id="cita-1"></span>'
        '<mark class="letter-hit" data-quotes="cita-1">Puede pagar </mark>'
        '<span class="letter-anchor" id="cita-2"></span>'
        '<mark class="letter-hit" data-quotes="cita-1 cita-2">45 euros en veinte días</mark>'
        '<mark class="letter-hit" data-quotes="cita-1"> naturales</mark> desde hoy.'
    )


def test_a_quote_never_cuts_a_marker() -> None:
    # Marker-aware edges: the mark takes the whole label, never half of it.
    view = letter_view("Titular: [NOMBRE_12] con DNI [DNI_1].", ["[NOMBRE_12] con DNI"])

    assert view is not None
    mark = '<mark class="letter-hit" data-quotes="cita-1">'
    assert f'{mark}<span class="letter-marker">NOMBRE_12</span> con DNI</mark>' in view.html


def test_no_letter_view_without_a_located_quote() -> None:
    assert letter_view("Texto de la carta.", ["Una frase que no está"]) is None
    assert letter_view("Texto de la carta.", []) is None


def test_quotes_of_the_page_in_the_order_shown() -> None:
    explanation = VerifiedExplanation(
        verdict=VerifiedVerdict(action=VerdictAction.YES, sentence="Sí.", quote=PAY_QUOTE),
        what_it_is="Una multa.",
        options=EXPLANATION.options[:2],
        amount=EXPLANATION.amount,
        where=EXPLANATION.where,
        appeals=EXPLANATION.appeals,
    )

    assert shown_quotes(explanation) == [
        PAY_QUOTE,
        "Importe de la multa: 90 euros",
        ALLEGATIONS_QUOTE,
        WHERE_QUOTE,
        APPEAL_QUOTE,
    ]
    assert shown_quotes(_review()) == []


def test_no_letter_where_no_quote_is_shown(client: TestClient) -> None:
    review = EXPLANATION.model_copy(
        update={"verdict": EXPLANATION.verdict.model_copy(update={"quote": FALSE_QUOTE})}
    )
    pages = []
    _use(FakeLLMClient({Classification: SANCTION, Explanation: review}))
    pages.append(client.post("/explicar", data={"texto": LETTER}).text)
    _use(FakeLLMClient({Classification: UNSUPPORTED}))
    pages.append(client.post("/explicar", data={"texto": UNSUPPORTED_LETTER}).text)
    _use(FakeLLMClient({}, error=LLMError("refusal")))
    pages.append(client.post("/explicar", data={"texto": LETTER}).text)

    for html in pages:
        for absent in ("tu-carta", "carta-dialogo", "Ver en la carta", "letter-marker"):
            assert absent not in html
        assert "estacionar en zona prohibida" not in html


def test_letter_is_never_logged(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    _fake()
    caplog.set_level(logging.DEBUG)

    html = client.post("/explicar", data={"texto": LETTER}).text

    assert "estacionar en zona prohibida" in _letter_as_text(html)
    logged = "\n".join(record.getMessage() for record in caplog.records)
    for line in [*LETTER_LINES[5:], "NOMBRE_1", "letter-hit"]:
        assert line not in logged


def test_letter_dialog_is_a_labelled_native_dialog(client: TestClient) -> None:
    _fake()

    html = client.post("/explicar", data={"texto": LETTER}).text

    dialog = html[html.index("<dialog") : html.index("</dialog>")]
    assert 'aria-labelledby="carta-dialogo-titulo"' in dialog
    assert 'id="carta-dialogo-titulo"' in dialog
    assert '<button type="button" class="icon-button" data-letter-close aria-label="Cerrar">' in (
        dialog
    )
    assert "Frase encontrada en tu carta" in dialog
    # Closed and empty: the text is in the section until the script moves it.
    assert "<dialog " in html and " open" not in dialog.split(">", 1)[0]
    assert "carta-texto" not in dialog
    # Without JavaScript the links lead to the letter, at the end of the result.
    assert html.index('data-section="aviso"') < html.index('data-section="tu-carta"')


def test_result_has_no_inline_styles_or_scripts(client: TestClient) -> None:
    _fake()

    response = client.post("/explicar", data={"texto": LETTER})

    html = response.text
    assert " style=" not in html
    assert not re.search(r"\son[a-z]+=", html)
    assert not re.search(r"<script(?![^>]*\ssrc=)", html)
    csp = "Content-Security-Policy"
    assert response.headers[csp] == SECURITY_HEADERS[csp]


def test_letter_script_opens_the_dialog_and_returns_the_focus(client: TestClient) -> None:
    page = client.get("/").text
    script = client.get("/static/letter.js")

    assert '<script src="/static/letter.js" defer></script>' in page
    assert script.status_code == 200
    js = script.text
    assert "showModal()" in js
    # Escape closes a modal dialog natively; every way of closing ends in `close`.
    assert 'addEventListener(\n    "close"' in js
    assert "opener.focus()" in js
    assert "scrollIntoView" in js
    for forbidden in ("fetch", "XMLHttpRequest", "localStorage", "innerHTML"):
        assert forbidden not in js


def test_letter_panel_styles(client: TestClient) -> None:
    css = client.get("/static/style.css").text

    assert ".letter-dialog::backdrop" in css
    assert "width: min(560px, 100%);" in css
    assert ".letter-text {\n  padding: var(--e-6);\n  font-family: var(--fuente-cita);" in css
    mobile = css[css.index("@media (max-width: 640px) {\n  .site-header-inner") :]
    assert ".letter-dialog { width: 100%; }" in mobile


def test_verdict_head_stays_at_the_top_on_mobile(client: TestClient) -> None:
    css = client.get("/static/style.css").text

    mobile = css[css.index("@media (max-width: 640px) {\n  .site-header-inner") :]
    rule = mobile[
        mobile.index(".verdict-head {") : mobile.index("}", mobile.index(".verdict-head {"))
    ]
    assert "position: sticky;" in rule
    assert "top: 0;" in rule
    # Nothing focused or scrolled to is left under it.
    assert "html:has(.verdict-head) { scroll-padding-top:" in mobile


def test_dropped_items_and_trace_are_never_shown(client: TestClient) -> None:
    _fake()

    html = client.post("/explicar", data={"texto": LETTER}).text

    assert FALSE_QUOTE not in html
    for hidden in ("cita_no_encontrada", "dropped", "trace", "options[2]"):
        assert hidden not in html


# --- Critical cases 01 and 02 (docs/corpus/casos-01-02.md), with fixed explanations ----------


def _corpus(case: str) -> str:
    return (EVALS_DIR / "corpus" / f"{case}.txt").read_text(encoding="utf-8")


CASE_01 = Explanation(
    verdict=Verdict(
        action=VerdictAction.YES,
        sentence="Sí: tienes que elegir qué hacer con esta denuncia.",
        quote="Si NO se formulan ALEGACIONES ni se ABONA el importe de la multa en el plazo "
        "indicado, la denuncia se tramitará conforme lo establecido en el artículo 95.4 TRLSV",
    ),
    what_it_is="La notificación de una denuncia de tráfico del Ayuntamiento de Cheste por exceso "
    "de velocidad. Con ella empieza el procedimiento sancionador.",
    options=[
        Option(
            description="Pagar con la reducción del 50%. Termina el procedimiento y ya no "
            "puedes alegar.",
            deadline_text="20 DÍAS NATURALES",
            exclusive=True,
            quote="podrá ABONARLA con el 50% de bonificación en el plazo de 20 DÍAS NATURALES",
        ),
        Option(
            description="Pagar el importe completo, sin descuento.",
            deadline_text="Fecha límite: 23/05/2026",
            exclusive=True,
            quote="Plazo de pago: SIN DESCUENTO | Fecha límite: 23/05/2026",
        ),
        Option(
            description="Presentar alegaciones o pruebas si no estás de acuerdo. Pierdes el "
            "descuento.",
            deadline_text="VEINTE DIAS NATURALES",
            exclusive=True,
            quote="puede presentar ALEGACIONES o proponer o aportar las pruebas oportunas en el "
            "plazo de VEINTE DIAS NATURALES",
        ),
        Option(
            description="Identificar al conductor: obligatorio si no conducías tú. Si no lo "
            "haces, cometes una infracción muy grave.",
            deadline_text="20 DÍAS NATURALES",
            exclusive=True,
            quote="Si usted no era el conductor del vehículo, deberá en un plazo de 20 DÍAS "
            "NATURALES, identificar a la persona conductora",
        ),
        Option(
            description="No hacer nada: la denuncia pasa a ser la sanción. Si no pagas, te la "
            "cobrarán a la fuerza, con recargos e intereses.",
            exclusive=True,
            quote="La denuncia surtirá efecto de acto resolutorio del procedimiento",
        ),
    ],
    amount=QuotedValue(value="100,00€", quote="Importe Multa: 100,00€"),
    points=QuotedValue(value="0", quote="Puntos: 0"),
    where=[
        Channel(
            channel="Sede electrónica del Ayuntamiento de Cheste (para pagar)",
            quote="A través de internet en la sede electrónica del Ayuntamiento de Cheste",
        ),
        Channel(
            channel="Registro General del Ayuntamiento (para alegar o identificar al conductor)",
            quote="sito en el Registro General del Ayuntamiento de Cheste",
        ),
    ],
)

CASE_02 = Explanation(
    verdict=Verdict(
        action=VerdictAction.NO,
        sentence="No: el Ayuntamiento archiva la multa porque hubo un error informático al "
        "grabar la matrícula.",
        quote="NO se prosiga con el expediente sancionador, procediendo al archivo de las "
        "actuaciones sin más trámite",
    ),
    what_it_is="Una resolución que te da la razón: tras tus alegaciones, el Ayuntamiento de "
    "Cheste archiva el expediente. Aunque repite los datos de la denuncia, no te pide nada.",
    appeals=[
        Appeal(
            kind="Recurso de reposición (pedir al mismo organismo que revise su decisión)",
            deadline_text="un mes",
            optional=True,
            quote="recurso de reposición potestativo, en el plazo de un mes",
        ),
        Appeal(
            kind="Recurso contencioso-administrativo (ante un juzgado)",
            deadline_text="dos meses",
            optional=True,
            quote="en el plazo de dos meses a contar desde el día siguiente a la recepción de "
            "la presente notificación",
        ),
    ],
    where=[
        Channel(
            channel="Alcaldía del Ayuntamiento (para el recurso de reposición)",
            quote="ante la Alcaldía de este Ayuntamiento",
        )
    ],
)


def test_case_01_shows_a_choice_between_equal_options(client: TestClient) -> None:
    classification = SANCTION.model_copy(
        update={"document_type": DocumentType.COMPLAINT, "issuer": "Ayuntamiento de Cheste"}
    )
    _use(FakeLLMClient({Classification: classification, Explanation: CASE_01}))

    response = client.post("/explicar", data={"texto": _corpus("caso-01")})

    assert response.status_code == 200
    html = response.text
    assert "<h2>Sí, tienes que hacer algo</h2>" in html
    assert "Qué puedes hacer: elige una" in html
    # Every option survived verification, each in an equal card; doing nothing is dashed.
    cards = re.findall(r'<li class="([^"]*option-card[^"]*)">', html)
    assert cards == ["card option-card"] * 4 + ["card option-card option-card-idle"]
    assert "<strong>Identificar al conductor:</strong>" in html
    assert "(para pagar)" in html
    assert "(para alegar o identificar al conductor)" in html
    assert "infracción muy grave" in html
    figures = _section(html, "datos-clave")
    assert "100,00€" in figures
    assert "Importe Multa: 100,00€" in figures
    assert "Fecha límite: 23/05/2026" in html
    assert "Primera fecha límite" not in html
    # The access credentials of the letter are never quoted; the anonymized letter shows only
    # their marker.
    explanation = _explanation(html)
    assert "Contraseña" not in explanation
    assert "CONTRASENA" not in explanation
    assert '<span class="letter-marker">CONTRASENA_1</span>' in _letter(html)
    assert "Recursos" not in html
    _assert_notices(html)
    assert FIXED_NOTICE in html


def test_case_02_says_nothing_to_do_and_appeals_are_optional(client: TestClient) -> None:
    classification = SANCTION.model_copy(
        update={
            "document_type": DocumentType.FAVORABLE_RESOLUTION,
            "issuer": "Ayuntamiento de Cheste",
        }
    )
    _use(FakeLLMClient({Classification: classification, Explanation: CASE_02}))

    response = client.post("/explicar", data={"texto": _corpus("caso-02")})

    assert response.status_code == 200
    html = response.text
    assert "<h2>No tienes que hacer nada</h2>" in html
    assert 'class="verdict-head verdict-no"' in html
    assert "error informático" in html
    # No amount to pay and no options: the "100€" of page 1 is not a figure of this result.
    assert 'data-section="datos-clave"' not in html
    assert "100" not in _explanation(html)
    assert "Qué puedes hacer" not in html
    # "Un mes" and "dos meses" only as optional appeals.
    optional = _section(html, "recursos")
    assert "Si aun así quieres recurrir" in optional
    assert optional.count('<span class="badge">Opcional</span>') == 2
    assert "Plazo: un mes" in optional
    assert "Plazo: dos meses" in optional
    before = html[: html.index('data-section="recursos"')]
    assert "un mes" not in before
    assert "dos meses" not in before
    _assert_notices(html)
    assert FIXED_NOTICE in html


# --- Unsupported ----------------------------------------------------------------------------


def test_unsupported_letter(client: TestClient) -> None:
    llm = _use(FakeLLMClient({Classification: UNSUPPORTED, Explanation: EXPLANATION}))

    response = client.post("/explicar", data={"texto": UNSUPPORTED_LETTER})

    assert response.status_code == 200
    html = response.text
    assert "aún no está soportado" in html
    assert "recibo del IBI" in html
    assert 'data-section="veredicto"' not in html
    card = _error_card(html)
    assert 'data-section="no-soportado"' in card
    assert "<h2>Todavía no podemos explicar esta carta</h2>" in card
    _assert_form_buttons(card, html)
    assert [call.schema for call in llm.calls] == [Classification]
    _assert_notices(html)
    _assert_no_personal_data(html)


# --- Errors ---------------------------------------------------------------------------------


def _error_card(html: str) -> str:
    """The only error card of a whole page, up to the end of the result section.

    Grey and floating: never in a verdict colour.
    """
    assert html.count("error-card") == 1
    start = html.index('<div class="card card-floating error-card" role="alert"')
    return html[start : html.index("</section>", start)]


def _assert_form_buttons(card: str, page: str) -> None:
    """Links to fields of the form, which is on the page: they work without JavaScript."""
    assert '<a class="btn btn-primary" href="#archivo" data-focus-field="archivo">' in card
    assert '<a class="btn btn-secondary" href="#texto" data-focus-field="texto">' in card
    assert 'id="archivo"' in page
    assert 'id="texto"' in page


def test_llm_failure(client: TestClient) -> None:
    _use(FakeLLMClient({}, error=LLMError("refusal")))

    response = client.post("/explicar", data={"texto": LETTER})

    assert response.status_code == 503
    assert ERROR_MESSAGES[PipelineErrorKind.LLM_FAILURE] in response.text
    card = _error_card(response.text)
    assert 'data-error="fallo_llm"' in card
    assert "<h2>No hemos podido explicar la carta</h2>" in card
    assert "Prueba así" in card
    assert "Probar con otro archivo" not in card
    _assert_notices(response.text)
    _assert_no_personal_data(response.text)


def test_scanned_pdf(client: TestClient) -> None:
    llm = _use(FakeLLMClient({Classification: SANCTION, Explanation: EXPLANATION}))

    response = client.post(
        "/explicar", files={"archivo": ("carta.pdf", make_image_pdf(), "application/pdf")}
    )

    assert response.status_code == 422
    assert ERROR_MESSAGES[PipelineErrorKind.SCANNED_PDF] in response.text
    card = _error_card(response.text)
    assert 'data-error="pdf_escaneado"' in card
    assert "<h2>No podemos leer esta carta</h2>" in card
    assert "sede electrónica o la DEHú" in card
    _assert_form_buttons(card, response.text)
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


# --- Previous result and «Explicar otra carta» (#121) -----------------------------------------

BACK_LINK = (
    '<p class="result-nav"><a class="btn btn-secondary btn-small" href="/">'
    '<span aria-hidden="true">←</span> Explicar otra carta</a></p>'
)


def test_every_verdict_links_back_to_the_empty_form(client: TestClient) -> None:
    review = EXPLANATION.model_copy(
        update={"verdict": EXPLANATION.verdict.model_copy(update={"quote": FALSE_QUOTE})}
    )
    no = EXPLANATION.model_copy(
        update={
            "verdict": Verdict(
                action=VerdictAction.NO, sentence="No tienes que pagar nada.", quote=PAY_QUOTE
            ),
            "options": [],
            "amount": None,
        }
    )
    for explanation, headline in (
        (EXPLANATION, "Sí, tienes que hacer algo"),
        (no, "No tienes que hacer nada"),
        (review, "Revisa la carta con calma"),
    ):
        _use(FakeLLMClient({Classification: SANCTION, Explanation: explanation}))
        for headers in ({}, {"HX-Request": "true"}):
            html = client.post("/explicar", data={"texto": LETTER}, headers=headers).text

            assert f"<h2>{headline}</h2>" in html
            # Once, before the verdict: the first thing of the result.
            assert html.count(BACK_LINK) == 1
            assert html.index(BACK_LINK) < html.index('data-section="veredicto"')


def test_example_and_error_cards_have_no_back_link(client: TestClient) -> None:
    for html in (client.get("/ejemplo").text, _unsupported_page(client), _scanned_page(client)):
        assert "Explicar otra carta" not in html


def test_a_new_request_empties_the_previous_result(client: TestClient) -> None:
    js = client.get("/static/app.js").text

    start = js.index('"htmx:beforeRequest"')
    handler = js[start : js.index("});", start)]
    assert "result.replaceChildren();" in handler
    # The network notice and the focus on the button after a failure stay as they were.
    failure = js[js.index('"htmx:afterRequest"') :]
    assert "networkError.hidden = false;" in failure
    assert "submit.focus();" in failure


def test_back_link_is_not_printed(client: TestClient) -> None:
    css = client.get("/static/style.css").text

    printed = css[css.index("@media print") :]
    assert ".result-nav" in printed[: printed.index("{ display: none !important; }")]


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
    assert "Has enviado muchas cartas seguidas" in _error_card(rejected.text)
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
        patch.setattr(
            "carta_clara.web.app.explain_with_text", partial(explain_with_text, limits=limits)
        )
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
    monkeypatch.setattr(
        "carta_clara.web.app.explain_with_text", partial(explain_with_text, limits=limits)
    )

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


def _review_page(client: TestClient) -> str:
    explanation = EXPLANATION.model_copy(
        update={
            "verdict": Verdict(action=VerdictAction.REVIEW, sentence="Revisa.", quote=PAY_QUOTE)
        }
    )
    _use(FakeLLMClient({Classification: SANCTION, Explanation: explanation}))
    return client.post("/explicar", data={"texto": LETTER}).text


def _unsupported_page(client: TestClient) -> str:
    _use(FakeLLMClient({Classification: UNSUPPORTED}))
    return client.post("/explicar", data={"texto": UNSUPPORTED_LETTER}).text


def _scanned_page(client: TestClient) -> str:
    _fake()
    files = {"archivo": ("carta.pdf", make_image_pdf(), "application/pdf")}
    return client.post("/explicar", files=files).text


def _supported_page(client: TestClient) -> str:
    _fake()
    return client.post("/explicar", data={"texto": LETTER}).text


def _notice_page(client: TestClient) -> str:
    return client.post("/explicar", data={}).text


@pytest.mark.parametrize(
    "page",
    [_supported_page, _review_page, _unsupported_page, _scanned_page, _notice_page],
    ids=["supported", "review", "unsupported", "scanned", "notice"],
)
def test_page_has_nothing_the_content_security_policy_blocks(
    client: TestClient, page: Callable[[TestClient], str]
) -> None:
    html = page(client)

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


# --- Copy and print the result (#68) ---------------------------------------------------------

SUMMARY = re.compile(r"<template data-summary>(.*?)</template>", re.DOTALL)
LIST_PREFIX = re.compile(r"^(?:\d+\. |- )")
LABELS = ("Lo que dice la carta: ", "Importe de la multa: ", "Puntos del carné: ")


def _summary(html: str) -> str:
    """The text «Copiar resumen» copies: what `share.js` reads from the template."""
    (content,) = SUMMARY.findall(html)
    return html_module.unescape(content).strip()


def _visible_text(html: str) -> str:
    """The text of the explanation on screen: no letter, no summary, tags removed."""
    shown = SUMMARY.sub("", _explanation(html))
    # Inline tags join the text around them; any other tag separates it.
    shown = re.sub(r"</?(?:strong|span)\b[^>]*>", "", shown)
    text = html_module.unescape(re.sub(r"<[^>]+>", " ", shown))
    return " ".join(text.split())


def _assert_summary_is_on_screen(html: str) -> None:
    """Every piece of the summary is shown on the page: it adds nothing (labels apart)."""
    visible = _visible_text(html)
    for line in filter(None, (line.strip() for line in _summary(html).splitlines())):
        line = LIST_PREFIX.sub("", line)
        for label in LABELS:
            if line.startswith(label):
                assert label.removesuffix(": ") in visible
                line = line.removeprefix(label)
        assert " ".join(line.split()) in visible, line


def _case(case: str, explanation: Explanation, document_type: DocumentType) -> str:
    classification = SANCTION.model_copy(
        update={"document_type": document_type, "issuer": "Ayuntamiento de Cheste"}
    )
    _use(FakeLLMClient({Classification: classification, Explanation: explanation}))
    with TestClient(app) as test_client:
        return test_client.post("/explicar", data={"texto": _corpus(case)}).text


def test_copied_summary_of_case_01_has_verdict_figures_options_where_and_quotes() -> None:
    html = _case("caso-01", CASE_01, DocumentType.COMPLAINT)

    text = _summary(html)
    assert text.startswith("Sí, tienes que hacer algo\nSí: tienes que elegir")
    assert "Qué puedes hacer: elige una" in text
    assert "Importe de la multa: 100,00€" in text
    assert "Puntos del carné: 0\nLo que dice la carta: «Puntos: 0»" in text
    assert "   Plazo: 20 DÍAS NATURALES" in text
    assert "   Fecha límite: 23/05/2026" in text
    assert "Plazo: Fecha límite" not in text
    for number, option in enumerate(CASE_01.options, start=1):
        assert f"{number}. {option.description}" in text
        assert f"«{option.quote}»" in text
    assert f"«{CASE_01.verdict.quote}»" in text
    where = text[text.index("\nDónde hacerlo\n") :]
    for channel in CASE_01.where:
        assert f"- {channel.channel}\n  Lo que dice la carta: «{channel.quote}»" in where
    assert "Recursos" not in text
    assert text.endswith(FIXED_NOTICE + " Carta Clara no ofrece asesoramiento legal.")
    _assert_summary_is_on_screen(html)


def test_copied_summary_of_case_02_says_nothing_to_do_and_appeals_are_optional() -> None:
    html = _case("caso-02", CASE_02, DocumentType.FAVORABLE_RESOLUTION)

    text = _summary(html)
    assert text.startswith("No tienes que hacer nada\nNo: el Ayuntamiento archiva la multa")
    assert "Qué puedes hacer" not in text
    assert "100" not in text
    # As on screen: the appeals only as optional, and where to do it after them.
    optional = text[text.index("Si aun así quieres recurrir\nEs opcional.") :]
    assert optional.count("\n  Opcional\n") == 2
    assert "  Plazo: un mes" in optional
    assert "  Plazo: dos meses" in optional
    assert "un mes" not in text[: text.index("Si aun así quieres recurrir")]
    assert optional.index("Dónde hacerlo") > optional.rindex("Opcional")
    _assert_summary_is_on_screen(html)


def test_copied_summary_of_review_is_what_the_review_view_shows() -> None:
    html = _render_explanation(_review())

    text = _summary(html)
    assert text.startswith("Revisa la carta con calma")
    assert "Es una resolución sancionadora." in text
    assert "Lo que no hemos podido confirmar" in text
    assert "No hemos encontrado en la carta las frases exactas" in text
    _assert_summary_is_on_screen(html)


def test_copied_summary_has_nothing_from_the_letter_the_trace_or_what_was_dropped(
    client: TestClient,
) -> None:
    _fake()

    html = client.post("/explicar", data={"texto": LETTER}).text

    text = _summary(html)
    # Only quotes the page shows; the letter itself («Tu carta») and the dialog stay out.
    quotes = set(re.findall(r"«([^»]+)»", text))
    on_screen = re.findall(r"<blockquote>«([^»]+)»</blockquote>", _explanation(html))
    assert quotes and quotes <= {html_module.unescape(quote) for quote in on_screen}
    assert "Tu carta" not in text
    for line in ("AYUNTAMIENTO DE PRUEBASVILLA", "Hecho denunciado", "Interesado:", "DNI:"):
        assert line not in text
    for hidden in (FALSE_QUOTE, "options[2]", "cita_no_encontrada", "trace", "dropped"):
        assert hidden not in text
    _assert_no_personal_data(text)
    # The summary sits before the letter, outside its section and the dialog.
    assert html.index("<template data-summary>") < html.index('data-section="tu-carta"')
    assert html.index("<template data-summary>") < html.index("<dialog")


def test_without_javascript_there_are_no_copy_or_print_buttons(client: TestClient) -> None:
    _fake()

    html = client.post("/explicar", data={"texto": LETTER}).text

    assert '<div class="verdict-actions" data-slot="copiar-imprimir"></div>' in html
    for label in ("Copiar resumen", "Imprimir", "Compartir"):
        assert label not in html


def test_share_script_copies_shares_and_prints_without_sending_anything(
    client: TestClient,
) -> None:
    page = client.get("/").text
    script = client.get("/static/share.js")

    assert '<script src="/static/share.js" defer></script>' in page
    assert script.status_code == 200
    js = script.text
    assert 'querySelector("template[data-summary]")' in js
    assert "navigator.clipboard.writeText(summary())" in js
    assert 'typeof navigator.share !== "function"' in js
    assert "window.print()" in js
    assert '"beforeprint"' in js
    assert '"afterprint"' in js
    assert 'setAttribute("role", "status")' in js
    assert '"Copiado"' in js
    assert '"Compartir o copiar resumen"' in js
    assert '"htmx:afterSettle"' in js
    for forbidden in ("fetch", "XMLHttpRequest", "sendBeacon", "localStorage", "innerHTML"):
        assert forbidden not in js


def test_print_stylesheet_shows_only_the_verified_explanation(client: TestClient) -> None:
    css = client.get("/static/style.css").text

    start = css.index("@media print {")
    rule = css[start : css.index("\n}\n", start)]
    hidden = rule[: rule.index("{ display: none !important; }")]
    for selector in (
        ".site-header",
        ".site-footer",
        "main > :not(.result)",
        ".verdict-actions",
        ".quote-actions",
        ".letter-section",
        ".letter-dialog",
    ):
        assert selector in hidden
    assert "animation: none !important; transition: none !important;" in rule
    assert ".verdict-head { position: static; }" in rule
    assert "details.quote::details-content" in rule
    # Room on the sides: with none, the right border of the verdict fell off the page (#111).
    assert ".result { max-width: none; padding: 0 var(--e-1); }" in rule
    # One colour all round: a 1px border came out in a different shade on each side, and head
    # and body overlap so that no notch shows where they meet.
    assert ".verdict-head { border-width: 3px 3px 0; }" in rule
    assert ".verdict-body { margin-top: -3px; border-width: 0 3px 3px; }" in rule


def _rule(css: str, selector: str) -> str:
    """The body of the first top-level rule for exactly `selector`."""
    start = css.index(f"\n{selector} {{") + 1
    return css[start : css.index("}", start)]


@pytest.mark.parametrize("selector", [".hidden-data", ".letter-marker"])
def test_hidden_data_looks_like_a_label(client: TestClient, selector: str) -> None:
    """Grey text on a light grey fill, with a border: the fill alone barely shows on white."""
    rule = _rule(client.get("/static/style.css").text, selector)

    assert "color: var(--texto-3);" in rule
    assert "background: var(--revisar-fondo);" in rule
    assert "border: 1px solid var(--borde-fuerte);" in rule
    assert "border-radius: 4px;" in rule
    assert "padding: 0 var(--e-1);" in rule


def test_deadline_badge_has_no_margin_of_its_own(client: TestClient) -> None:
    """Next to «Opcional» in an appeal, a bottom margin made it shorter and out of line."""
    css = client.get("/static/style.css").text

    assert not re.search(r"(^|[\s,])\.deadline\s*[,{]", css)


def test_on_mobile_the_fixed_bar_has_one_share_button(client: TestClient) -> None:
    css = client.get("/static/style.css").text

    assert ".action-mobile { display: none; }" in css
    mobile = css[css.index("@media (max-width: 640px) {\n  .site-header-inner") :]
    assert ".action-desktop { display: none; }" in mobile
    assert ".action-mobile { display: inline-flex; }" in mobile


# --- Countdown and calendar for an exact date (ADR 009, #109) ---------------------------------


def _with_deadlines(option_deadline: str | None, appeal_deadline: str | None = None) -> str:
    option = EXPLANATION.options[0].model_copy(update={"deadline_text": option_deadline})
    appeal = EXPLANATION.appeals[0].model_copy(update={"deadline_text": appeal_deadline})
    explanation = EXPLANATION.model_copy(update={"options": [option], "appeals": [appeal]})
    return _render_explanation(explanation)


def test_exact_date_marks_the_deadline_and_keeps_it_as_the_letter_says() -> None:
    html = _with_deadlines("Fecha límite: 23/05/2026")

    assert '<span class="badge deadline">Fecha límite: 23/05/2026</span>' in html
    group = re.search(r'<span class="deadline-group"[^>]*>', html)
    assert group
    assert 'data-deadline="2026-05-23"' in group[0]
    assert 'data-deadline-shown="23/05/2026"' in group[0]
    assert 'data-deadline-text="Fecha límite: 23/05/2026"' in group[0]
    assert f'data-deadline-title="{EXPLANATION.options[0].description}"' in group[0]
    # What depends on JavaScript is not in the server's answer.
    for text in ("Añadir al calendario", "Venció", "Quedan", ".ics"):
        assert text not in html


def test_exact_date_in_an_appeal_has_no_countdown() -> None:
    """An appeal is optional: it must never look like a pending deadline (case 02)."""
    html = _with_deadlines(None, "Fecha límite: 14/04/2027")

    assert '<span class="badge deadline">Fecha límite: 14/04/2027</span>' in html
    assert "data-deadline" not in html
    assert "deadline-group" not in html


def test_no_verdict_with_an_exact_appeal_date_has_no_countdown() -> None:
    appeal = EXPLANATION.appeals[0].model_copy(update={"deadline_text": "Hasta el 14/04/2027"})
    explanation = EXPLANATION.model_copy(
        update={
            "verdict": Verdict(
                action=VerdictAction.NO, sentence="No tienes que pagar nada.", quote=PAY_QUOTE
            ),
            "options": [],
            "amount": None,
            "appeals": [appeal],
        }
    )

    html = _render_explanation(explanation)

    assert "<h2>No tienes que hacer nada</h2>" in html
    optional = html[html.index('data-section="recursos"') :]
    assert "Plazo: Hasta el 14/04/2027" in optional
    assert "data-deadline" not in html
    assert "deadline-group" not in html


def test_option_and_appeal_with_the_same_date_only_the_option_counts_down() -> None:
    html = _with_deadlines("Fecha límite: 23/05/2026", "Fecha límite: 23/05/2026")

    assert html.count("data-deadline=") == 1
    options = html[html.index('data-section="opciones"') : html.index('data-section="recursos"')]
    assert 'data-deadline="2026-05-23"' in options


@pytest.mark.parametrize(
    "deadline",
    [
        "veinte días naturales",
        "Del 01/03/2027 al 15/03/2027",
        "Fecha límite: 31/02/2027",
        "Fecha límite: 15 de enero de 2026",
        "20 días naturales desde el 01/03/2027",
    ],
)
def test_relative_or_ambiguous_deadline_has_no_countdown(deadline: str) -> None:
    html = _with_deadlines(deadline, deadline)

    assert "data-deadline" not in html
    assert "deadline-group" not in html
    assert html.count(f"{deadline}</span>") == 2


def test_example_flag_hides_the_countdown_data() -> None:
    option = EXPLANATION.options[0].model_copy(update={"deadline_text": "Fecha límite: 23/05/2026"})
    explanation = EXPLANATION.model_copy(update={"options": [option]})

    html = templates.get_template("_soportado.html").render(
        result=SimpleNamespace(explanation=explanation, classification=SANCTION), example=True
    )

    assert '<span class="badge deadline">Fecha límite: 23/05/2026</span>' in html
    assert "data-deadline" not in html


def test_deadline_script_counts_in_the_browser_and_builds_the_calendar_file(
    client: TestClient,
) -> None:
    page = client.get("/").text
    script = client.get("/static/deadlines.js")

    assert '<script src="/static/deadlines.js" defer></script>' in page
    assert script.status_code == 200
    js = script.text
    assert '"[data-deadline]:not([data-deadline-ready])"' in js
    assert "const SOON_DAYS = 7;" in js
    assert "Venció el ${shown}" in js
    assert '"badge-overdue"' in js
    assert '"badge-warning"' in js
    # Overdue: no calendar button.
    assert "if (days < 0) continue;" in js
    assert "DTSTART;VALUE=DATE:" in js
    assert 'new Blob([content], { type: "text/calendar;charset=utf-8" })' in js
    # Nothing is sent to the server.
    assert "fetch(" not in js
    assert "XMLHttpRequest" not in js
    assert '"htmx:afterSettle"' in js


def test_calendar_button_is_not_printed(client: TestClient) -> None:
    css = client.get("/static/style.css").text

    printed = css[css.index("@media print") :]
    assert ".btn-calendar" in printed[: printed.index("}")]


# --- Motion (#110) ----------------------------------------------------------------------------

MAX_ANIMATION_MS = 1200


def _css_vars(css: str) -> dict[str, str]:
    root = css[css.index(":root {") :]
    root = root[: root.index("\n}")]
    return dict(re.findall(r"(--[\w-]+):\s*([^;]+);", root))


def _ms(value: str, variables: dict[str, str]) -> float:
    """A time as the stylesheet writes it: `400ms`, `.35s`, `var(--d-…)` or `calc(N * var(…))`."""
    value = re.sub(r"var\((--[\w-]+)\)", lambda m: variables[m.group(1)], value.strip())
    factor = 1.0
    if calc := re.fullmatch(r"calc\((\d+(?:\.\d+)?) \* (.+)\)", value):
        factor, value = float(calc.group(1)), calc.group(2)
    number, unit = re.fullmatch(r"(\d*\.?\d+)(ms|s)", value).groups()  # type: ignore[union-attr]
    return factor * float(number) * (1 if unit == "ms" else 1000)


def _rules(css: str) -> list[tuple[str, str]]:
    """Innermost rules as (selector, declarations); media blocks are flattened."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    return [(s.strip(), d) for s, d in re.findall(r"([^{}]+)\{([^{}]*)\}", css)]


def test_no_one_off_animation_lasts_more_than_1_2_s(client: TestClient) -> None:
    css = client.get("/static/style.css").text
    variables = _css_vars(css)

    checked = 0
    for selector, declarations in _rules(css):
        # The waiting screen moves for as long as the wait lasts («Continuo» in the table).
        if selector.startswith(".waiting"):
            continue
        for shorthand in re.findall(r"animation:\s*([^;]+);", declarations):
            for animation in shorthand.split(","):
                if "infinite" in animation or animation.strip().startswith("none"):
                    continue
                duration = re.sub(r"^[\w-]+\s+", "", animation.strip()).split()[0]
                assert _ms(duration, variables) <= MAX_ANIMATION_MS, animation
                checked += 1
    assert checked >= 7


def test_verdict_text_is_never_animated(client: TestClient) -> None:
    """Only the icon moves: reading the verdict is never delayed."""
    css = client.get("/static/style.css").text

    for selector, declarations in _rules(css):
        if re.search(r"verdict-(head|body|sentence)", selector) and "verdict-icon" not in selector:
            assert "animation" not in declarations, selector
            assert "transition" not in declarations, selector


def test_verdict_icon_is_drawn_within_its_time(client: TestClient) -> None:
    css = client.get("/static/style.css").text
    variables = _css_vars(css)

    assert _ms(variables["--d-trazo"], variables) == 500
    assert (
        ".verdict-icon-mark { stroke-dasharray: 1; animation: verdict-draw var(--d-trazo) "
        "ease-out both; }" in css
    )
    assert "@keyframes verdict-draw { from { stroke-dashoffset: 1;" in css
    # The dot of «sí» appears as the stroke ends (500 - 150 ms) and is done with it.
    assert (
        ".verdict-icon-dot { animation: fade-in var(--d-rapida) "
        "calc(var(--d-trazo) - var(--d-rapida)) both; }" in css
    )


@pytest.mark.parametrize(
    ("verdict", "marks"),
    [(VerdictAction.YES, 1), (VerdictAction.NO, 1), (VerdictAction.REVIEW, 2)],
)
def test_every_verdict_icon_mark_has_a_unit_path_length(verdict: VerdictAction, marks: int) -> None:
    """`pathLength` is an SVG attribute, not an inline style: the CSP stays as it is."""
    if verdict is VerdictAction.REVIEW:
        html = _render_explanation(_review())
    else:
        explanation = EXPLANATION.model_copy(
            update={"verdict": EXPLANATION.verdict.model_copy(update={"action": verdict})}
        )
        html = _render_explanation(explanation)

    icon = html[html.index('<svg class="verdict-icon"') :]
    icon = icon[: icon.index("</svg>")]
    assert icon.count('class="verdict-icon-mark" pathLength="1"') == marks
    assert icon.count("verdict-icon-mark") == marks
    assert "style=" not in icon


def test_option_cards_come_in_cascade_with_nth_child(client: TestClient) -> None:
    css = client.get("/static/style.css").text
    variables = _css_vars(css)

    assert ".option-card { animation: card-in var(--d-entrada) ease-out both; }" in css
    assert "@keyframes card-in { from { opacity: 0; transform: translateY(12px); } }" in css
    assert _ms("var(--d-entrada)", variables) == 400
    assert _ms("var(--d-cascada)", variables) == 80
    delays = dict(
        re.findall(r"\.option-list > :nth-child\(([\dn+]+)\) \{ animation-delay: ([^;]+);", css)
    )
    assert list(delays) == ["2", "3", "4", "n+5"]
    assert [_ms(d, variables) for d in delays.values()] == [80, 160, 240, 320]
    # Capped: however many options, the last one is in place well before 1.2 s.
    assert _ms(delays["n+5"], variables) + _ms("var(--d-entrada)", variables) <= MAX_ANIMATION_MS

    html = _render_explanation(EXPLANATION)
    options = html[html.index('data-section="opciones"') :]
    assert re.search(r'<ol class="option-list" role="list">\s*<li class="card option-card', options)


def test_form_fades_into_the_result_with_view_transitions(client: TestClient) -> None:
    html = client.get("/").text
    css = client.get("/static/style.css").text
    form = re.search(r'<form class="letter-form[^>]*>', html)

    assert form is not None
    assert 'hx-swap="innerHTML transition:true"' in form.group(0)
    # Without JavaScript, still a plain form.
    assert 'action="/explicar#resultado" method="post"' in form.group(0)
    assert (
        "::view-transition-old(root), ::view-transition-new(root) "
        "{ animation-duration: var(--d-fundido); }" in css
    )
    assert _ms("var(--d-fundido)", _css_vars(css)) == 250


def test_waiting_screen_stays_until_the_result_has_settled(client: TestClient) -> None:
    """HTMX drops `htmx-request` ~20 ms before `afterSettle`, when `app.js` scrolls to the
    result: the waiting screen must cover that gap, or the form flashes."""
    css = client.get("/static/style.css").text
    js = client.get("/static/app.js").text
    swapping = "body:has(#resultado.htmx-swapping, #resultado.htmx-settling)"

    assert f"{swapping} .waiting-content {{ display: block; }}" in css
    hidden = css[css.index(f"{swapping} .waiting ~ :not(.result),") :]
    hidden = hidden[: hidden.index("}")]
    assert f"{swapping} .waiting ~ .result > *," in hidden
    assert f"{swapping} .site-nav {{ display: none;" in hidden
    # Apart from the `htmx-request` rules: a browser without `:has()` drops only these.
    assert ".waiting.htmx-request .waiting-content { display: block; }" in css
    settle = js[js.index('"htmx:afterSettle"') :]
    assert "result.scrollIntoView();" in settle[: settle.index("\n  });")]


def test_example_figure_animation_waits_until_it_is_seen(client: TestClient) -> None:
    html = client.get("/").text
    css = client.get("/static/style.css").text
    js = client.get("/static/app.js").text
    variables = _css_vars(css)

    # Only the script pauses it: without JavaScript it plays on load.
    assert "is-paused" not in html
    assert '<figure class="example-figure">' in html
    assert ".example-figure.is-paused * { animation-play-state: paused; }" in css
    assert 'figure.classList.add("is-paused");' in js
    assert 'figure.classList.remove("is-paused");' in js
    # Paused only where it can be resumed: without the observer it plays on load.
    guarded = js[js.index('if (figure && "IntersectionObserver" in window) {') :]
    guarded = guarded[: guarded.index("observer.observe(figure);")]
    assert 'figure.classList.add("is-paused");' in guarded
    assert js.count('"is-paused"') == 2
    # Low threshold: a figure taller than the screen still reaches it.
    assert "{ threshold: 0.1 }" in guarded
    assert "observer.disconnect();" in js

    assert ".example-letter, .example-answer > * { animation: card-in var(--d-entrada)" in css
    sweep = re.search(r"animation: mark-sweep (\S+) (\S+) ease-out both;", css)
    assert sweep is not None
    assert _ms(sweep.group(1), variables) + _ms(sweep.group(2), variables) <= MAX_ANIMATION_MS
    delays = re.findall(
        r"\.example-answer > :nth-child\([\dn+]+\) \{ animation-delay: (\S+); \}", css
    )
    assert len(delays) == 4
    assert max(_ms(d, variables) for d in delays) + 400 <= MAX_ANIMATION_MS


def test_dropzone_and_letter_panel_follow_the_motion_table(client: TestClient) -> None:
    css = client.get("/static/style.css").text
    variables = _css_vars(css)

    dropzone = css[css.index(".dropzone {") :]
    dropzone = dropzone[: dropzone.index("}")]
    assert "transition: background-color var(--d-rapida);" in dropzone
    assert _ms("var(--d-rapida)", variables) == 150
    assert ".dropzone:hover, .dropzone-over { background: var(--acento-suave); }" in css
    assert ".dropzone-over { border-style: solid; }" in css
    assert ".letter-dialog[open] { animation: letter-slide .35s ease-out both; }" in css
    assert ".letter-hit.is-current { animation: letter-flash 1.2s .35s ease-out both; }" in css


def test_reduced_motion_also_stops_view_transitions(client: TestClient) -> None:
    css = client.get("/static/style.css").text
    reduced = css[css.index("@media (prefers-reduced-motion: reduce)") :]
    reduced = reduced[: reduced.index("\n}")]

    assert (
        "*, *::before, *::after { animation: none !important; transition: none !important; }"
        in reduced
    )
    assert (
        "::view-transition-group(*), ::view-transition-old(*), ::view-transition-new(*) "
        "{ animation: none !important; }" in reduced
    )
