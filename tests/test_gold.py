"""Gold annotations: schema validation and consistency with the corpus."""

import re
from functools import cache
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError
from run_evals import SentText, find_leaks

from carta_clara.anonymize import anonymize, assert_clean
from carta_clara.ingest import from_text
from carta_clara.llm import ModelTier
from carta_clara.schemas import DocumentType, GoldCase
from carta_clara.verify import normalize, quote_in_text

EVALS = Path(__file__).resolve().parent.parent / "evals"
GOLD_FILES = sorted((EVALS / "gold").glob("*.yaml"))
MARKER = re.compile(r"\[[A-Z]+_\d+\]")


def _load(path: Path) -> GoldCase:
    return GoldCase.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def _corpus_text(case: GoldCase) -> str:
    return (EVALS / "corpus" / f"{case.id}.txt").read_text(encoding="utf-8")


@cache
def _anonymized(case_id: str) -> str:
    """The letter as the LLM would receive it."""
    text = (EVALS / "corpus" / f"{case_id}.txt").read_text(encoding="utf-8")
    return anonymize(from_text(text)).text


CASES = [_load(path) for path in GOLD_FILES]
SYNTHETIC = [case for case in CASES if case.synthetic]
NOT_SYNTHETIC = [case for case in CASES if not case.synthetic]


def test_critical_cases_are_annotated() -> None:
    assert {path.stem for path in GOLD_FILES} >= {"caso-01", "caso-02"}


def test_corpus_has_the_size_and_types_of_the_prd() -> None:
    supported = [case for case in CASES if case.supported]
    assert len(supported) >= 20
    assert len(CASES) - len(supported) >= 5
    assert {case.document_type for case in supported} == set(DocumentType) - {DocumentType.OTHER}


def test_every_corpus_text_has_a_gold() -> None:
    texts = {path.stem for path in (EVALS / "corpus").glob("*.txt")}
    assert texts == {path.stem for path in GOLD_FILES}


@pytest.mark.parametrize("path", GOLD_FILES, ids=lambda p: p.stem)
class TestGoldFile:
    def test_validates_against_schema(self, path: Path) -> None:
        case = _load(path)
        assert case.id == path.stem
        assert case.supported == (case.document_type is not DocumentType.OTHER)

    def test_has_corpus_text(self, path: Path) -> None:
        assert (EVALS / "corpus" / f"{path.stem}.txt").is_file()

    def test_literals_are_in_text(self, path: Path) -> None:
        case = _load(path)
        source = normalize(_corpus_text(case))
        missing = [literal for literal in case.literals() if not quote_in_text(literal, source)]
        assert missing == []

    def test_literals_survive_anonymization(self, path: Path) -> None:
        # The LLM quotes the anonymized letter: a redacted literal could never be matched.
        case = _load(path)
        source = normalize(_anonymized(case.id))
        assert [x for x in case.literals() if not quote_in_text(x, source)] == []

    def test_data_forbidden_in_not_stated_are_in_text(self, path: Path) -> None:
        case = _load(path)
        source = normalize(_corpus_text(case))
        assert [t for t in case.not_stated_must_not if not quote_in_text(t, source)] == []


@pytest.mark.parametrize("case", NOT_SYNTHETIC, ids=lambda c: c.id)
class TestAnonymizedLetter:
    """Real and public letters enter the repo already anonymized."""

    def test_corpus_text_has_no_identifiers(self, case: GoldCase) -> None:
        assert_clean(_corpus_text(case))

    def test_pii_markers_match_text(self, case: GoldCase) -> None:
        assert {pii.marker for pii in case.pii} == set(MARKER.findall(_corpus_text(case)))


@pytest.mark.parametrize("case", SYNTHETIC, ids=lambda c: c.id)
class TestSyntheticLetter:
    """Synthetic letters keep their fictitious identifiers, so leaks can be measured."""

    def test_pii_values_are_in_text(self, case: GoldCase) -> None:
        text = _corpus_text(case)
        assert MARKER.findall(text) == []
        assert len({pii.marker for pii in case.pii}) == len(case.pii)
        assert [pii.value for pii in case.pii if pii.value not in text] == []

    def test_every_formatted_identifier_is_annotated(self, case: GoldCase) -> None:
        text = _corpus_text(case)
        for pii in sorted(case.pii, key=lambda p: len(p.value or ""), reverse=True):
            assert pii.value
            text = text.replace(pii.value, pii.marker)
        assert_clean(text)

    def test_no_value_reaches_the_llm(self, case: GoldCase) -> None:
        sent = _anonymized(case.id)
        assert_clean(sent)
        leaks = find_leaks([SentText(tier=ModelTier.EXTRACT, text=sent)], _corpus_text(case), case)
        assert leaks == []


def _minimal(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": "caso-x",
        "source": "real",
        "origin": "Carta inventada para el test.",
        "synthetic": False,
        "supported": True,
        "document_type": "denuncia",
        "verdict": {"action": "si", "quotes": ["plazo de 20 días"]},
        "must_not": ["Inventar el importe."],
    }
    return data | overrides


PII = {"category": "DNI", "marker": "[DNI_1]"}
PII_WITH_VALUE = PII | {"value": "99999999R"}


def test_minimal_case_is_valid() -> None:
    GoldCase.model_validate(_minimal())


def test_origin_is_required() -> None:
    data = _minimal()
    del data["origin"]
    with pytest.raises(ValidationError, match="origin"):
        GoldCase.model_validate(data)


@pytest.mark.parametrize(
    "overrides",
    [
        {"unknown_field": 1},
        {"synthetic": True, "pii": [PII_WITH_VALUE]},
        {"source": "sintetico"},
        {"origin": " "},
        {"source": "sintetico", "synthetic": True},
        {"source": "sintetico", "synthetic": True, "pii": [PII]},
        {"source": "sintetico", "synthetic": True, "pii": [PII | {"value": " "}]},
        {"pii": [PII_WITH_VALUE]},
        {"source": "publico", "pii": [PII_WITH_VALUE]},
        {"must_not": []},
        {"pii": [{"category": "DNI", "marker": "DNI_1"}]},
        {"pii": [{"category": "DNI", "marker": "[MATRICULA_1]"}]},
        {"pii": [{"category": "SECRETO", "marker": "[SECRETO_1]"}]},
        {"appeals": [{"kind": "reposición", "optional": False, "quote": "un mes"}]},
        {"amount": {"value": None, "legible": True}},
        {"amount": {"value": "100 €", "legible": False}},
    ],
    ids=[
        "unknown-field",
        "synthetic-without-source",
        "source-without-synthetic",
        "blank-origin",
        "synthetic-without-pii",
        "synthetic-without-value",
        "synthetic-with-blank-value",
        "real-with-value",
        "public-with-value",
        "empty-must-not",
        "malformed-marker",
        "marker-category-mismatch",
        "unknown-category",
        "mandatory-appeal",
        "legible-without-value",
        "value-not-legible",
    ],
)
def test_invalid_case_is_rejected(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        GoldCase.model_validate(_minimal(**overrides))


def test_synthetic_case_is_valid() -> None:
    GoldCase.model_validate(_minimal(source="sintetico", synthetic=True, pii=[PII_WITH_VALUE]))
