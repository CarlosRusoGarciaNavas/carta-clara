"""Pydantic data models shared across the pipeline."""

from enum import StrEnum
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Quote = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1),
    Field(description="Cita literal de la carta que respalda este dato. Obligatoria."),
]
"""A literal quote from the letter; required and non-empty."""


class VerdictAction(StrEnum):
    """Does the recipient have to do something?"""

    YES = "si"
    NO = "no"
    REVIEW = "revisar"


class DocumentType(StrEnum):
    """Kind of traffic-sanction letter (or `otro` when unsupported)."""

    COMPLAINT = "denuncia"
    SANCTION_RESOLUTION = "resolucion_sancionadora"
    FAVORABLE_RESOLUTION = "resolucion_estimatoria"
    DRIVER_IDENTIFICATION_REQUEST = "requerimiento_identificacion"
    OTHER = "otro"


class SourceKind(StrEnum):
    """Where the document text came from."""

    PDF = "pdf"
    TEXT = "texto"


class _Model(BaseModel):
    """Base model: unknown fields are rejected."""

    model_config = ConfigDict(extra="forbid")


# --- Step 1: ingestion ---------------------------------------------------------------------


class Document(_Model):
    """Normalized text of the letter plus metadata."""

    text: str = Field(repr=False)
    source: SourceKind
    page_count: int | None = Field(default=None, ge=1)


# --- Step 2: anonymization -----------------------------------------------------------------


class AnonymizedDocument(_Model):
    """Text with personal data replaced by markers such as `[NOMBRE_1]`.

    Only marker counts per category are kept, never the original values.
    """

    text: str = Field(repr=False)
    entity_counts: dict[str, int] = Field(default_factory=dict)


# --- Step 3: classification ----------------------------------------------------------------


class Classification(_Model):
    """Whether the letter is supported and what kind it is."""

    supported: bool
    document_type: DocumentType
    issuer: str | None = None
    confidence: float = Field(ge=0.0, le=1.0)


# --- Step 4: structured explanation --------------------------------------------------------


class Verdict(_Model):
    """Answer to "do I have to do something?"."""

    action: VerdictAction = Field(
        description="'si' si hay que actuar, 'no' si no, 'revisar' ante cualquier duda."
    )
    sentence: str = Field(description="Frase breve en lenguaje claro con el veredicto.")
    quote: Quote


class Option(_Model):
    """An action the recipient can take."""

    description: str
    deadline_text: str | None = Field(
        default=None, description="Plazo tal como lo expresa la carta, sin calcular fechas."
    )
    exclusive: bool = Field(description="True si esta opción excluye a las demás.")
    quote: Quote


class QuotedValue(_Model):
    """A value (amount, points) as written in the letter."""

    value: str = Field(description="Valor tal como aparece en la carta, p. ej. '100 €'.")
    quote: Quote


class Channel(_Model):
    """Where or how to carry out an action."""

    channel: str
    quote: Quote


class Appeal(_Model):
    """An available appeal."""

    kind: str = Field(description="Tipo de recurso, p. ej. 'reposición'.")
    deadline_text: str | None = Field(
        default=None, description="Plazo tal como lo expresa la carta, sin calcular fechas."
    )
    optional: bool = Field(
        description="True si el recurso es opcional (p. ej. resolución favorable)."
    )
    quote: Quote


class Explanation(_Model):
    """Plain-language explanation of a supported letter."""

    verdict: Verdict
    what_it_is: str = Field(description="Qué es la carta y por qué se ha recibido.")
    options: list[Option] = Field(default_factory=list)
    amount: QuotedValue | None = None
    points: QuotedValue | None = None
    where: list[Channel] = Field(default_factory=list)
    appeals: list[Appeal] = Field(default_factory=list)
    not_stated: list[str] = Field(
        default_factory=list, description="Datos relevantes que la carta no indica."
    )

    @classmethod
    def json_schema(cls) -> dict[str, Any]:
        """Return the JSON Schema used as the LLM's structured output.

        Pydantic copies class docstrings (English) into `description`; they are replaced
        with the Spanish descriptions the LLM should read.
        """
        schema = cls.model_json_schema()
        schema["description"] = _SCHEMA_DESCRIPTIONS[cls.__name__]
        for name, definition in schema.get("$defs", {}).items():
            definition["description"] = _SCHEMA_DESCRIPTIONS[name]
        return schema


# --- Step 5: quote verification ------------------------------------------------------------


class VerifiedVerdict(_Model):
    """Verdict after verification; `quote` is None when its quote was dropped."""

    action: VerdictAction
    sentence: str
    quote: str | None


class DropReason(StrEnum):
    """Why an item was dropped during verification."""

    QUOTE_NOT_FOUND = "cita_no_encontrada"
    VALUE_NOT_IN_QUOTE = "valor_fuera_de_cita"


class DroppedItem(_Model):
    """An item removed because it could not be verified against the letter.

    Kept in memory only (for the response trace and evals); never logged.
    """

    field: str = Field(description="Path of the dropped item, e.g. 'options[1]' or 'verdict'.")
    quote: str = Field(repr=False)
    reason: DropReason


class VerifiedExplanation(_Model):
    """Explanation where every remaining quote exists in the letter."""

    verdict: VerifiedVerdict
    what_it_is: str
    options: list[Option] = Field(default_factory=list)
    amount: QuotedValue | None = None
    points: QuotedValue | None = None
    where: list[Channel] = Field(default_factory=list)
    appeals: list[Appeal] = Field(default_factory=list)
    not_stated: list[str] = Field(default_factory=list)
    dropped_items: list[DroppedItem] = Field(default_factory=list)


_SCHEMA_DESCRIPTIONS: dict[str, str] = {
    "Explanation": "Explicación en lenguaje claro de una carta soportada.",
    "Verdict": "Respuesta a «¿tengo que hacer algo?».",
    "VerdictAction": "'si' si hay que actuar, 'no' si no, 'revisar' ante cualquier duda.",
    "Option": "Acción que puede tomar quien recibe la carta.",
    "QuotedValue": "Valor (importe, puntos) tal como aparece en la carta.",
    "Channel": "Dónde o cómo realizar una acción.",
    "Appeal": "Recurso disponible.",
}
"""Spanish descriptions for the LLM-facing JSON Schema, keyed by model name."""
