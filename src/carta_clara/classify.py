"""Step 3: classify the document as supported or not (small model, ADR 002)."""

import re

from carta_clara.llm import LLMClient, ModelTier
from carta_clara.prompts import load_prompt
from carta_clara.schemas import AnonymizedDocument, Classification, DocumentType
from carta_clara.verify import normalize, quote_in_text

PROMPT = load_prompt("classify")

UNSUPPORTED_BASE = "Este tipo de carta aún no está soportado."

_MARKER = re.compile(r"\[[A-Z]+_\d+\]")
"""Anonymization marker, same pattern as in `ner.py`."""


def classify(doc: AnonymizedDocument, llm: LLMClient) -> Classification:
    """Ask the small model what kind of letter `doc` is.

    `supported` is derived from `document_type` so both always agree: when the model
    contradicts itself, the type wins. The issuer is kept only if it appears literally in
    the letter (same normalization as quote verification) and holds no anonymization
    marker; otherwise it was inferred (e.g. from the recipient's address) or names a
    person, and is dropped.
    """
    result = llm.structured(
        prompt=PROMPT, text=doc.text, schema=Classification, tier=ModelTier.CLASSIFY
    )
    updates: dict[str, object] = {}
    supported = result.document_type is not DocumentType.OTHER
    if result.supported != supported:
        updates["supported"] = supported
    if result.issuer is not None and not _issuer_in_letter(result.issuer, doc.text):
        updates["issuer"] = None
    return result.model_copy(update=updates) if updates else result


def _issuer_in_letter(issuer: str, text: str) -> bool:
    """True if `issuer` is literally in `text` and contains no marker such as `[NOMBRE_1]`."""
    return _MARKER.search(issuer) is None and quote_in_text(issuer, normalize(text))


def unsupported_message(classification: Classification) -> str:
    """Spanish notice for an unsupported letter, with its kind and issuer when known."""
    parts = [UNSUPPORTED_BASE]
    if classification.letter_kind:
        parts.append(f"Parece: {classification.letter_kind}.")
    if classification.issuer:
        parts.append(f"Emisor: {classification.issuer}.")
    return " ".join(parts)
