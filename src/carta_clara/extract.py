"""Step 4: structured extraction with the intermediate model (ADR 002)."""

import re

from carta_clara.llm import LLMClient, ModelTier
from carta_clara.prompts import load_prompt
from carta_clara.schemas import (
    AnonymizedDocument,
    Appeal,
    Classification,
    DocumentType,
    DroppedItem,
    DropReason,
    Explanation,
    Option,
)
from carta_clara.verify import normalize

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
    Appeals are always marked optional, whatever the type of letter and whatever the model
    says: nobody has to appeal, so an appeal is never a pending task.
    """
    if not classification.supported:
        raise ValueError("extract() only accepts letters classified as supported")
    result = llm.structured(
        prompt=PROMPT,
        text=build_input(doc, classification),
        schema=Explanation,
        tier=ModelTier.EXTRACT,
    )
    if any(not appeal.optional for appeal in result.appeals):
        appeals = [appeal.model_copy(update={"optional": True}) for appeal in result.appeals]
        result = result.model_copy(update={"appeals": appeals})
    return result


_APPEAL_ACTION = re.compile(
    r"(?:recurrir|(?:(?:presentar|interponer|formular|poner) )?(?:directamente )?"
    r"(?:(?:un|el|los) )?recursos?)\b"
)
"""Start of a normalized description whose action is to appeal."""

_PLAIN_APPEAL_ACTION = re.compile(
    r"(?:pedir|solicitar)\b.*\brevis|(?:ir|acudir|reclamar)\b.*\b(?:juez|jueza|juzgados?)\b"
)
"""The same action in plain words; it only counts if the quote names an appeal and neither the
quote nor the description speaks of allegations ("ver el apartado alegaciones y recursos")."""

_APPEAL_WORD = re.compile(r"\brecurs(?:o|os)\b|\brecurrir\b")

_ALLEGATIONS = re.compile(r"\balega")

_APPEAL_KINDS: dict[str, re.Pattern[str]] = {
    "reposicion": re.compile(r"\breposicion\b"),
    "contencioso": re.compile(r"\bcontencios[oa]|\bjuez\b|\bjueza\b"),
    "alzada": re.compile(r"\balzada\b"),
}


def _is_appeal(option: Option) -> bool:
    description = normalize(option.description)
    if _APPEAL_ACTION.match(description):
        return True
    quote = normalize(option.quote)
    return (
        _PLAIN_APPEAL_ACTION.match(description) is not None
        and _APPEAL_WORD.search(quote) is not None
        and _ALLEGATIONS.search(f"{description} {quote}") is None
    )


def _appeal_kinds(text: str) -> set[str]:
    normalized = normalize(text)
    return {kind for kind, pattern in _APPEAL_KINDS.items() if pattern.search(normalized)}


def move_appeal_options(explanation: Explanation) -> tuple[Explanation, list[DroppedItem]]:
    """Take the appeals out of `options` and return what was taken out.

    An option is an appeal if its description *starts* with that action: the quote of a
    legitimate option (paying, allegations) may mention an appeal. If every kind of appeal it
    names is already in `appeals` it is a duplicate and is dropped; otherwise (a missing or
    unrecognized kind) it becomes an appeal, so none is lost.
    """
    options: list[Option] = []
    appeals = list(explanation.appeals)
    dropped: list[DroppedItem] = []
    for i, option in enumerate(explanation.options):
        if not _is_appeal(option):
            options.append(option)
            continue
        dropped.append(
            DroppedItem(
                field=f"options[{i}]", quote=option.quote, reason=DropReason.APPEAL_IN_OPTIONS
            )
        )
        named = _appeal_kinds(f"{option.description} {option.quote}")
        known = {kind for appeal in appeals for kind in _appeal_kinds(appeal.kind)}
        if not named or not named <= known:
            appeals.append(
                Appeal(
                    kind=option.description,
                    deadline_text=option.deadline_text,
                    optional=True,
                    quote=option.quote,
                )
            )
    if not dropped:
        return explanation, []
    return explanation.model_copy(update={"options": options, "appeals": appeals}), dropped


_DO_NOTHING = re.compile(r"(?:no hacer nada|si no haces nada)\b")
"""Start of a normalized description whose "action" is to do nothing."""


def is_do_nothing(description: str) -> bool:
    """Whether an option's description is "do nothing" (also used by the web to mark it)."""
    return _DO_NOTHING.match(normalize(description)) is not None


def drop_do_nothing_options(
    explanation: Explanation, document_type: DocumentType
) -> tuple[Explanation, list[DroppedItem]]:
    """Remove "do nothing" from the options unless the letter is a `denuncia`.

    In a complaint it is a real choice (the procedure goes on by itself). In a resolution or a
    request to identify the driver it would present not complying as one more alternative.
    """
    if document_type is DocumentType.COMPLAINT:
        return explanation, []
    options: list[Option] = []
    dropped: list[DroppedItem] = []
    for i, option in enumerate(explanation.options):
        if is_do_nothing(option.description):
            dropped.append(
                DroppedItem(
                    field=f"options[{i}]",
                    quote=option.quote,
                    reason=DropReason.DO_NOTHING_OUTSIDE_COMPLAINT,
                )
            )
        else:
            options.append(option)
    if not dropped:
        return explanation, []
    return explanation.model_copy(update={"options": options}), dropped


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
