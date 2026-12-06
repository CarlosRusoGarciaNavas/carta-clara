"""Gold annotations: schema validation and consistency with the anonymized corpus."""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from carta_clara.anonymize import assert_clean
from carta_clara.schemas import GoldCase
from carta_clara.verify import normalize, quote_in_text

EVALS = Path(__file__).resolve().parent.parent / "evals"
GOLD_FILES = sorted((EVALS / "gold").glob("*.yaml"))
MARKER = re.compile(r"\[[A-Z]+_\d+\]")


def _load(path: Path) -> GoldCase:
    return GoldCase.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def _corpus_text(case: GoldCase) -> str:
    return (EVALS / "corpus" / f"{case.id}.txt").read_text(encoding="utf-8")


def test_critical_cases_are_annotated() -> None:
    assert {path.stem for path in GOLD_FILES} >= {"caso-01", "caso-02"}


@pytest.mark.parametrize("path", GOLD_FILES, ids=lambda p: p.stem)
class TestGoldFile:
    def test_validates_against_schema(self, path: Path) -> None:
        case = _load(path)
        assert case.id == path.stem

    def test_has_corpus_text(self, path: Path) -> None:
        assert (EVALS / "corpus" / f"{path.stem}.txt").is_file()

    def test_corpus_text_has_no_identifiers(self, path: Path) -> None:
        assert_clean(_corpus_text(_load(path)))

    def test_pii_markers_match_text(self, path: Path) -> None:
        case = _load(path)
        assert {pii.marker for pii in case.pii} == set(MARKER.findall(_corpus_text(case)))

    def test_literals_are_in_text(self, path: Path) -> None:
        case = _load(path)
        source = normalize(_corpus_text(case))
        missing = [literal for literal in case.literals() if not quote_in_text(literal, source)]
        assert missing == []

    def test_data_forbidden_in_not_stated_are_in_text(self, path: Path) -> None:
        case = _load(path)
        source = normalize(_corpus_text(case))
        assert [t for t in case.not_stated_must_not if not quote_in_text(t, source)] == []


def _minimal(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": "caso-x",
        "source": "real",
        "synthetic": False,
        "supported": True,
        "document_type": "denuncia",
        "verdict": {"action": "si", "quotes": ["plazo de 20 días"]},
        "must_not": ["Inventar el importe."],
    }
    return data | overrides


def test_minimal_case_is_valid() -> None:
    GoldCase.model_validate(_minimal())


@pytest.mark.parametrize(
    "overrides",
    [
        {"unknown_field": 1},
        {"synthetic": True},
        {"source": "sintetico"},
        {"must_not": []},
        {"pii": [{"category": "DNI", "marker": "DNI_1"}]},
        {"pii": [{"category": "DNI", "marker": "[MATRICULA_1]"}]},
        {"pii": [{"category": "SECRETO", "marker": "[SECRETO_1]"}]},
        {"amount": {"value": None, "legible": True}},
        {"amount": {"value": "100 €", "legible": False}},
    ],
    ids=[
        "unknown-field",
        "synthetic-without-source",
        "source-without-synthetic",
        "empty-must-not",
        "malformed-marker",
        "marker-category-mismatch",
        "unknown-category",
        "legible-without-value",
        "value-not-legible",
    ],
)
def test_invalid_case_is_rejected(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        GoldCase.model_validate(_minimal(**overrides))


def test_synthetic_case_is_valid() -> None:
    GoldCase.model_validate(_minimal(source="sintetico", synthetic=True))
