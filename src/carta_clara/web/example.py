"""The example letter (#69, ADR 008): an invented fine with a precomputed answer.

The letter (`example/carta.txt`) is invented, from a fictitious town hall, and its personal
data are already markers. Its explanation (`example/explicacion.json`) is written by hand.
The result goes through the same product rules and the same `verify` as a real letter, so
only what verification keeps is shown. Nothing here calls the model.
"""

import json
from functools import cache
from pathlib import Path

from carta_clara.extract import (
    drop_complaint_appeals,
    drop_do_nothing_options,
    move_appeal_options,
)
from carta_clara.schemas import (
    Classification,
    DroppedItem,
    Explanation,
    SupportedResult,
    Trace,
)
from carta_clara.verify import verify

_EXAMPLE_DIR = Path(__file__).resolve().parent / "example"


@cache
def example_letter() -> str:
    """The text of the example letter, with its personal data already as markers."""
    return (_EXAMPLE_DIR / "carta.txt").read_text(encoding="utf-8")


def example_explanation() -> tuple[Classification, Explanation]:
    """The hand-written classification and explanation, before any check."""
    data = json.loads((_EXAMPLE_DIR / "explicacion.json").read_text(encoding="utf-8"))
    return (
        Classification.model_validate(data["classification"]),
        Explanation.model_validate(data["explanation"]),
    )


def apply_rules(
    explanation: Explanation, classification: Classification
) -> tuple[Explanation, list[DroppedItem]]:
    """The product rules the pipeline applies after extraction, in the same order."""
    document_type = classification.document_type
    explanation, idle = drop_do_nothing_options(explanation, document_type)
    explanation, moved = move_appeal_options(explanation)
    explanation, dropped = drop_complaint_appeals(explanation, document_type)
    return explanation, [*idle, *moved, *dropped]


@cache
def example_result() -> SupportedResult:
    """The result shown for the example letter: what the pipeline would return for it."""
    classification, explanation = example_explanation()
    explanation, _ = apply_rules(explanation, classification)
    return SupportedResult(
        classification=classification,
        explanation=verify(explanation, example_letter()),
        trace=Trace(),
    )
