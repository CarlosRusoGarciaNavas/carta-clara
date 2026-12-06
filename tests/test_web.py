"""API tests of the web app with `FakeLLMClient`: never the real API.

The real pipeline runs (ingestion, anonymization, verification); only the model is fake.
Every letter below is invented: no real person's data.
"""

import base64
import hashlib
from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pdf_factory import make_image_pdf, make_text_pdf

from carta_clara.llm import FakeLLMClient, LLMError
from carta_clara.ner import build_analyzer
from carta_clara.pipeline import ERROR_MESSAGES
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

LEGAL_NOTICE = "No es asesoramiento legal."
PRIVACY_NOTICE = "los datos personales se eliminan antes de procesarla"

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


def test_static_assets_are_served(client: TestClient) -> None:
    assert client.get("/static/style.css").status_code == 200
    assert client.get("/static/htmx.min.js").status_code == 200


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
    assert "Sí, tienes que hacer algo" in html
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
    assert "Sí, tienes que hacer algo" in response.text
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
    assert "<html" in page.text
    assert 'data-section="veredicto"' in page.text
