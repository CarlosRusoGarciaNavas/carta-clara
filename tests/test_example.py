"""The example letter (#69): invented, verified by code, and never sent to the model."""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from carta_clara.anonymize import assert_clean
from carta_clara.llm import FakeLLMClient
from carta_clara.schemas import DocumentType, VerdictAction
from carta_clara.verify import quote_spans, verify
from carta_clara.web.app import app, get_llm, shown_quotes
from carta_clara.web.example import (
    apply_rules,
    example_explanation,
    example_letter,
    example_result,
)
from carta_clara.web.protection import RATE_LIMIT, DailyLimiter
from carta_clara.web.summary import MARKER

EVALS_DIR = Path(__file__).resolve().parents[1] / "evals"


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


# --- The letter and its explanation -------------------------------------------------------


def test_explanation_passes_the_product_rules_and_verification() -> None:
    classification, explanation = example_explanation()
    after_rules, dropped_by_rules = apply_rules(explanation, classification)
    verified = verify(after_rules, example_letter())

    assert dropped_by_rules == []
    assert verified.dropped_items == []
    assert verified.verdict.action is VerdictAction.YES
    assert verified.verdict.quote == explanation.verdict.quote
    assert verified.options == explanation.options
    assert verified.amount == explanation.amount
    assert verified.points == explanation.points
    assert verified.where == explanation.where
    assert classification.document_type is DocumentType.COMPLAINT
    assert example_result().explanation == verified


def test_every_quote_is_located_in_the_letter() -> None:
    quotes = shown_quotes(example_result().explanation)

    assert set(quote_spans(quotes, example_letter())) == set(quotes)


def test_letter_is_invented_and_already_anonymized() -> None:
    letter = example_letter()
    corpus = [path.read_text(encoding="utf-8") for path in (EVALS_DIR / "corpus").glob("*.txt")]
    quotes = shown_quotes(example_result().explanation)

    assert "Villanueva del Ejemplo" in letter
    assert_clean(letter)
    assert set(MARKER.findall(letter)) == {
        "[NOMBRE_1]",
        "[DNI_1]",
        "[DIRECCION_1]",
        "[MATRICULA_1]",
        "[EXPEDIENTE_1]",
    }
    assert corpus
    assert not [quote for quote in quotes if any(quote in text for text in corpus)]


# --- The page -------------------------------------------------------------------------------


def test_example_never_calls_the_model_nor_counts_for_the_limits(client: TestClient) -> None:
    llm = FakeLLMClient({})
    app.dependency_overrides[get_llm] = lambda: llm
    app.state.daily_limiter = DailyLimiter(1)

    for _ in range(3):
        assert client.get("/ejemplo").status_code == 200

    assert llm.calls == []
    assert app.state.daily_limiter.take()


def test_example_does_not_use_the_rate_limit(client: TestClient) -> None:
    for _ in range(RATE_LIMIT + 1):
        assert client.get("/ejemplo").status_code == 200

    assert client.post("/explicar", data={"texto": ""}).status_code != 429


def test_example_works_without_javascript(client: TestClient) -> None:
    """A plain link from the home page to a whole page with the result in place."""
    home = client.get("/").text
    page = client.get("/ejemplo").text
    result = page[page.index('id="resultado"') : page.index("</section>", page.index("<article"))]

    assert 'href="/ejemplo#resultado"' in home
    assert "<html" in page
    assert "Sí, tienes que hacer algo" in result
    assert "Importe de la multa" in result
    assert 'id="tu-carta"' in page


def test_example_shows_its_banner_only_on_its_own_page(client: TestClient) -> None:
    page = client.get("/ejemplo").text
    banner = re.search(r'<p class="example-banner" role="note">(.*?)</p>', page, re.DOTALL)

    assert banner
    assert "<strong>Carta de ejemplo.</strong> Una multa inventada" in banner[1]
    assert page.index("example-banner") < page.index('class="explanation"')
    assert "example-banner" not in client.get("/").text


def test_example_has_no_countdown(client: TestClient) -> None:
    """Its dates are invented (ADR 009): only the deadline as the letter says it."""
    page = client.get("/ejemplo").text

    assert "15/03/2027" in page
    for text in ("Añadir al calendario", "Venció", "quedan", ".ics"):
        assert text not in page
    # The countdown is built by `deadlines.js` from this attribute: without it, there is none.
    assert "data-deadline" not in page
    assert "deadline-group" not in page
