"""Step 4: structured extraction with the intermediate model (ADR 002)."""

from carta_clara.llm import LLMClient, ModelTier
from carta_clara.prompts import load_prompt
from carta_clara.schemas import (
    AnonymizedDocument,
    Classification,
    DocumentType,
    DroppedItem,
    DropReason,
    Explanation,
)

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


def drop_complaint_appeals(
    explanation: Explanation, document_type: DocumentType
) -> tuple[Explanation, list[DroppedItem]]:
    """Remove every appeal from a `denuncia` and return what was removed.

    A complaint is not a resolution: there is nothing to appeal yet. The appeals it mentions
    (after paying, or once the complaint becomes the sanction) are against a future act, so
    showing them would present a deadline that does not apply now. Other types are untouched.
    """
    if document_type is not DocumentType.COMPLAINT or not explanation.appeals:
        return explanation, []
    dropped = [
        DroppedItem(
            field=f"appeals[{i}]", quote=appeal.quote, reason=DropReason.APPEAL_IN_COMPLAINT
        )
        for i, appeal in enumerate(explanation.appeals)
    ]
    return explanation.model_copy(update={"appeals": []}), dropped
