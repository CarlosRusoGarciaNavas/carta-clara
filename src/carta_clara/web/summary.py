"""Plain-text summary of a result, for «Copiar resumen» and «Compartir» (#68).

Built on the server from the same data as the result page, never from the page itself: it
holds only what the page shows of the verified explanation. Never the letter («Tu carta»), the
trace or anything dropped by verification. The page carries it in an inert `<template>` and
`share.js` copies or shares it, so nothing is sent to the server.
"""

import re

from carta_clara.schemas import (
    Appeal,
    Channel,
    Classification,
    DocumentType,
    Option,
    VerdictAction,
    VerifiedExplanation,
)

MARKER = re.compile(r"\[[A-Z]+_\d+\]")
"""An anonymization marker (`[NOMBRE_1]`, `[REFERENCIA_2]`) inside a verified quote."""

HIDDEN_DATA = "(dato personal oculto)"
"""What a marker is shown as: the person does not need to know the marker scheme."""

HEADLINES: dict[VerdictAction, str] = {
    VerdictAction.YES: "Sí, tienes que hacer algo",
    VerdictAction.NO: "No tienes que hacer nada",
    VerdictAction.REVIEW: "Revisa la carta con calma",
}
"""The verdict as the result page states it."""

DOCUMENT_TYPES: dict[DocumentType, str] = {
    DocumentType.COMPLAINT: "una denuncia de tráfico",
    DocumentType.SANCTION_RESOLUTION: "una resolución sancionadora",
    DocumentType.FAVORABLE_RESOLUTION: "una resolución estimatoria",
    DocumentType.DRIVER_IDENTIFICATION_REQUEST: "un requerimiento para identificar al conductor",
}
"""What the `revisar` view says the letter is («Lo que sí sabemos»)."""

FIXED_NOTICE = (
    "Comprueba siempre las fechas e importes en la carta original. "
    "Carta Clara no ofrece asesoramiento legal."
)

QUOTE_LABEL = "Lo que dice la carta"

REVIEW_SENTENCE = (
    "No hemos podido confirmar con las propias palabras de la carta qué tienes que hacer ni "
    "hasta cuándo. Preferimos no decirte nada antes que decirte algo equivocado."
)
NOT_CONFIRMED_TITLE = "Lo que no hemos podido confirmar"
NOT_CONFIRMED = (
    "No hemos encontrado en la carta las frases exactas que confirman qué tienes que hacer, "
    "los plazos o los importes. Por eso no te mostramos ninguno."
)
REVIEW_STEPS = (
    "Busca en la carta las palabras «plazo», «importe» y «recurso».",
    "Si no lo ves claro, llama al organismo que la envía. Su teléfono suele estar al pie de la "
    "carta.",
    "No lo dejes para más tarde: las cartas de multas suelen tener plazos cortos.",
)


def plain_markers(text: str) -> str:
    """Each anonymization marker written as the page shows it."""
    return MARKER.sub(HIDDEN_DATA, text)


def deadline_label(text: str) -> str:
    """A deadline as the letter says it; "Plazo:" only when it does not already say what it is."""
    return text if text.lower().startswith("fecha límite") else f"Plazo: {text}"


def options_title(explanation: VerifiedExplanation) -> str:
    """The heading of the options: a choice only when more than one option excludes the rest."""
    exclusive = [option for option in explanation.options if option.exclusive]
    return "Qué puedes hacer: elige una" if len(exclusive) > 1 else "Qué puedes hacer"


def _quote(text: str) -> str:
    return f"{QUOTE_LABEL}: «{plain_markers(text)}»"


def _option(option: Option, number: int) -> list[str]:
    lines = [f"{number}. {option.description}"]
    if option.deadline_text:
        lines.append(f"   {deadline_label(option.deadline_text)}")
    lines.append(f"   {_quote(option.quote)}")
    return lines


def _where(channels: list[Channel], heading: str = "Dónde hacerlo") -> list[str]:
    lines = ["", heading]
    for channel in channels:
        lines += [f"- {channel.channel}", f"  {_quote(channel.quote)}"]
    return lines


def _appeals(appeals: list[Appeal], heading: str, note: str) -> list[str]:
    """Each appeal as the page shows it: always «Opcional», never a pending task."""
    lines = ["", heading, note]
    for appeal in appeals:
        lines += [f"- {appeal.kind}", "  Opcional"]
        if appeal.deadline_text:
            lines.append(f"  {deadline_label(appeal.deadline_text)}")
        lines.append(f"  {_quote(appeal.quote)}")
    return lines


def _review(classification: Classification) -> list[str]:
    """Only the fixed texts and the classification, as `_resultado_revisar.html` shows them."""
    lines = [HEADLINES[VerdictAction.REVIEW], REVIEW_SENTENCE, "", "Lo que sí sabemos"]
    lines.append(f"- Es {DOCUMENT_TYPES[classification.document_type]}.")
    if classification.issuer:
        lines.append(f"- La envía: {plain_markers(classification.issuer)}.")
    lines += ["", NOT_CONFIRMED_TITLE, NOT_CONFIRMED]
    lines += ["", "Qué te recomendamos"]
    lines += [f"{number}. {step}" for number, step in enumerate(REVIEW_STEPS, start=1)]
    return lines


def summary_text(explanation: VerifiedExplanation, classification: Classification) -> str:
    """The result as plain text: verdict, key figures, options, where and appeals, with quotes.

    With the texts, order and numbering of the page (`_soportado.html`). For `revisar`, only
    what that view shows: nothing from the explanation.
    """
    action = explanation.verdict.action
    if action is VerdictAction.REVIEW:
        return "\n".join([*_review(classification), "", FIXED_NOTICE])

    lines = [HEADLINES[action], explanation.verdict.sentence]
    if explanation.verdict.quote:
        lines.append(_quote(explanation.verdict.quote))
    if explanation.amount:
        lines += ["", f"Importe de la multa: {explanation.amount.value}"]
        lines.append(_quote(explanation.amount.quote))
    if explanation.points:
        lines += ["", f"Puntos del carné: {explanation.points.value}"]
        lines.append(_quote(explanation.points.quote))

    exclusive = [option for option in explanation.options if option.exclusive]
    others = [option for option in explanation.options if not option.exclusive]
    if explanation.options:
        lines += ["", options_title(explanation)]
        if len(exclusive) > 1:
            lines.append("Ninguna es mejor que otra: depende de tu caso.")
        for number, option in enumerate(exclusive, start=1):
            lines += _option(option, number)
        if others and exclusive:
            lines.append("Además:")
        for number, option in enumerate(others, start=len(exclusive) + 1):
            lines += _option(option, number)

    if action is VerdictAction.NO and explanation.appeals:
        # Nothing to do: appealing is only an option, and where to do it belongs to it.
        lines += _appeals(
            explanation.appeals,
            "Si aun así quieres recurrir",
            "Es opcional. Con esta carta no lo necesitas.",
        )
        if explanation.where:
            lines += _where(explanation.where)
    else:
        if explanation.where:
            lines += _where(explanation.where)
        if explanation.appeals:
            lines += _appeals(
                explanation.appeals,
                "Recursos",
                "Solo si no estás de acuerdo con la carta. No es una tarea pendiente.",
            )

    return "\n".join([*lines, "", FIXED_NOTICE])
