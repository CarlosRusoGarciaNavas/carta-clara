"""Tests for the pipeline data models."""

import copy
import json
from typing import Any

import pytest
from pydantic import ValidationError

from carta_clara.schemas import (
    AnonymizedDocument,
    Classification,
    Document,
    DocumentType,
    Explanation,
    SourceKind,
    Verdict,
    VerdictAction,
)

# Fictional, anonymized example inspired by case 02 (favorable resolution).
VALID_EXPLANATION: dict[str, Any] = {
    "verdict": {
        "action": "no",
        "sentence": "No tienes que hacer nada: el expediente se archiva.",
        "quote": "procediendo al archivo de las actuaciones sin más trámite",
    },
    "what_it_is": "Resolución que archiva el expediente sancionador [EXPEDIENTE_1].",
    "options": [
        {
            "description": "No hacer nada.",
            "deadline_text": None,
            "exclusive": False,
            "quote": "NO se prosiga con el expediente sancionador",
        }
    ],
    "amount": None,
    "points": None,
    "where": [{"channel": "Sede electrónica del Ayuntamiento", "quote": "sede electrónica"}],
    "appeals": [
        {
            "kind": "reposición",
            "deadline_text": "un mes",
            "optional": True,
            "quote": "recurso potestativo de reposición en el plazo de un mes",
        }
    ],
    "not_stated": [],
}


def _without(data: dict[str, Any], *path: str | int) -> dict[str, Any]:
    """Return a deep copy of `data` with the key at `path` removed."""
    result = copy.deepcopy(data)
    target: Any = result
    for key in path[:-1]:
        target = target[key]
    del target[path[-1]]
    return result


def test_valid_explanation_json_is_accepted() -> None:
    explanation = Explanation.model_validate_json(json.dumps(VALID_EXPLANATION))
    assert explanation.verdict.action is VerdictAction.NO
    assert explanation.appeals[0].optional is True


def test_minimal_explanation_is_accepted() -> None:
    data = {
        "verdict": {"action": "revisar", "sentence": "Revisa la carta.", "quote": "texto"},
        "what_it_is": "Carta de tráfico.",
    }
    explanation = Explanation.model_validate(data)
    assert explanation.options == []
    assert explanation.amount is None


@pytest.mark.parametrize(
    "path",
    [
        ("verdict", "quote"),
        ("options", 0, "quote"),
        ("where", 0, "quote"),
        ("appeals", 0, "quote"),
    ],
)
def test_missing_quote_is_rejected(path: tuple[str | int, ...]) -> None:
    with pytest.raises(ValidationError):
        Explanation.model_validate(_without(VALID_EXPLANATION, *path))


def test_missing_quote_in_amount_is_rejected() -> None:
    data = copy.deepcopy(VALID_EXPLANATION)
    data["amount"] = {"value": "100 €"}
    with pytest.raises(ValidationError):
        Explanation.model_validate(data)


@pytest.mark.parametrize("quote", ["", "   "])
def test_empty_quote_is_rejected(quote: str) -> None:
    data = copy.deepcopy(VALID_EXPLANATION)
    data["verdict"]["quote"] = quote
    with pytest.raises(ValidationError):
        Explanation.model_validate(data)


@pytest.mark.parametrize("action", ["quizas", "sí", "yes", ""])
def test_invalid_verdict_action_is_rejected(action: str) -> None:
    data = copy.deepcopy(VALID_EXPLANATION)
    data["verdict"]["action"] = action
    with pytest.raises(ValidationError):
        Explanation.model_validate(data)


def test_unknown_field_is_rejected() -> None:
    data = copy.deepcopy(VALID_EXPLANATION)
    data["deadline_date"] = "2026-12-31"
    with pytest.raises(ValidationError):
        Explanation.model_validate(data)


def test_valid_classification_is_accepted() -> None:
    classification = Classification.model_validate(
        {
            "supported": True,
            "document_type": "resolucion_estimatoria",
            "issuer": "Ayuntamiento",
            "confidence": 0.9,
        }
    )
    assert classification.document_type is DocumentType.FAVORABLE_RESOLUTION


@pytest.mark.parametrize(
    ("field", "value"), [("document_type", "multa_hacienda"), ("confidence", 1.5)]
)
def test_invalid_classification_is_rejected(field: str, value: object) -> None:
    data = {"supported": True, "document_type": "denuncia", "issuer": None, "confidence": 0.5}
    data[field] = value
    with pytest.raises(ValidationError):
        Classification.model_validate(data)


def test_explanation_json_schema_is_exported() -> None:
    schema = Explanation.json_schema()
    json.dumps(schema)  # must be serializable

    defs = schema["$defs"]
    for name in ("Verdict", "Option", "QuotedValue", "Channel", "Appeal"):
        assert "quote" in defs[name]["required"], name
        assert defs[name]["additionalProperties"] is False
    assert defs["VerdictAction"]["enum"] == ["si", "no", "revisar"]
    assert "verdict" in schema["required"]


def test_explanation_json_schema_uses_spanish_descriptions() -> None:
    schema = Explanation.json_schema()
    descriptions = [schema["description"]] + [d["description"] for d in schema["$defs"].values()]
    for docstring in (Explanation.__doc__, Verdict.__doc__, VerdictAction.__doc__):
        assert docstring not in descriptions
    assert schema["description"].startswith("Explicación")


def test_document_text_is_hidden_from_repr() -> None:
    secret = "texto de la carta"
    assert secret not in repr(Document(text=secret, source=SourceKind.TEXT))
    assert secret not in repr(AnonymizedDocument(text=secret))
