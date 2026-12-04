"""Step 4: structured extraction with the intermediate model (ADR 002)."""

from carta_clara.llm import LLMClient, ModelTier
from carta_clara.prompts import load_prompt
from carta_clara.schemas import AnonymizedDocument, Classification, DocumentType, Explanation

PROMPT = load_prompt("extract")


def build_input(doc: AnonymizedDocument, classification: Classification) -> str:
    """User message for the model: the classified type (and issuer) followed by the letter."""
    header = [f"Tipo de carta (clasificación previa): {classification.document_type.value}"]
    if classification.issuer:
        header.append(f"Emisor: {classification.issuer}")
    return "\n".join([*header, "", "Carta:", "<carta>", doc.text, "</carta>"])


def extract(doc: AnonymizedDocument, classification: Classification, llm: LLMClient) -> Explanation:
    """Ask the intermediate model for the plain-language explanation of `doc`.

    Only for supported letters. Quotes are not checked here: that is step 5 (`verify`).
    Appeals against a favorable resolution are always marked optional, whatever the model
    says: they are never a pending task.
    """
    if not classification.supported:
        raise ValueError("extract() only accepts letters classified as supported")
    result = llm.structured(
        prompt=PROMPT,
        text=build_input(doc, classification),
        schema=Explanation,
        tier=ModelTier.EXTRACT,
    )
    if classification.document_type is DocumentType.FAVORABLE_RESOLUTION and any(
        not appeal.optional for appeal in result.appeals
    ):
        appeals = [appeal.model_copy(update={"optional": True}) for appeal in result.appeals]
        result = result.model_copy(update={"appeals": appeals})
    return result
