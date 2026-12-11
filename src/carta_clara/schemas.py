"""Pydantic data models shared across the pipeline."""

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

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

    supported: bool = Field(
        description="True solo si es una carta de tráfico soportada (tipo distinto de 'otro')."
    )
    document_type: DocumentType = Field(description="Tipo de carta.")
    issuer: str | None = Field(
        default=None,
        description="Organismo emisor tal como aparece en la carta; null si no se identifica.",
    )
    letter_kind: str | None = Field(
        default=None,
        description="Solo si el tipo es 'otro': qué es la carta en pocas palabras; si no, null.",
    )
    confidence: float = Field(ge=0.0, le=1.0, description="Seguridad en el tipo, entre 0 y 1.")


# --- Step 4: structured explanation --------------------------------------------------------


class Verdict(_Model):
    """Answer to "do I have to do something?"."""

    action: VerdictAction = Field(
        description="'si' si hay que actuar, 'no' si no, 'revisar' ante cualquier duda."
    )
    sentence: str = Field(description="Frase breve en lenguaje claro con el veredicto.")
    quote: Quote


class Option(_Model):
    """An action the recipient can take.

    `quote` goes first on purpose: the model fills the fields in order, so it writes the
    description with the quote already chosen and puts fewer figures that are not in it.
    """

    quote: Quote
    description: str = Field(
        description="Qué implica elegirla, en lenguaje claro. Sin cifras que no estén en `quote`."
    )
    deadline_text: str | None = Field(
        default=None, description="Plazo tal como lo expresa la carta, sin calcular fechas."
    )
    exclusive: bool = Field(description="True si esta opción excluye a las demás.")


class QuotedValue(_Model):
    """A value (amount, points) as written in the letter."""

    value: str = Field(description="Valor tal como aparece en la carta, p. ej. '100 €'.")
    quote: Quote


class Channel(_Model):
    """Where or how to carry out an action."""

    channel: str = Field(
        description="Dónde o cómo hacerlo y, entre paréntesis, para qué, p. ej. 'Registro General "
        "(para pedir que revisen la multa)'. Sin nombres de recursos ('reposición')."
    )
    quote: Quote


class Appeal(_Model):
    """An available appeal."""

    kind: str = Field(
        description="Tipo de recurso, con una explicación breve entre paréntesis, p. ej. "
        "'reposición (pedir al mismo organismo que revise su decisión)'."
    )
    deadline_text: str | None = Field(
        default=None, description="Plazo tal como lo expresa la carta, sin calcular fechas."
    )
    optional: bool = Field(description="Siempre true: recurrir es opcional en cualquier carta.")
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
        default_factory=list,
        description="Datos relevantes que no están en la carta: una frase «La carta no indica…» "
        "por dato, sin cifras ni comentarios.",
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
    """Why an item was dropped: by verification, or by a product rule after extraction."""

    QUOTE_NOT_FOUND = "cita_no_encontrada"
    VALUE_NOT_IN_QUOTE = "valor_fuera_de_cita"
    FIGURE_NOT_IN_QUOTE = "cifra_fuera_de_cita"
    """An option's description, a channel or an appeal's kind has a figure that is not in
    the item's quote."""
    FIGURE_NOT_IN_LETTER = "cifra_fuera_de_carta"
    """The verdict sentence, `what_it_is` or a `not_stated` line has a figure that is not in
    the letter."""
    NO_VERIFIED_OPTIONS = "sin_opciones_verificadas"
    """A `si` verdict with no verified option left to back it (all dropped, or none given)."""
    APPEAL_IN_COMPLAINT = "recurso_en_denuncia"
    """An appeal in a `denuncia`: there is no resolution to appeal yet, so any appeal the
    letter mentions is against a future act, not a current deadline."""
    APPEAL_IN_OPTIONS = "recurso_en_opciones"
    """An option that is an appeal: removed from `options` (and moved to `appeals` if it was
    not already there)."""
    DO_NOTHING_OUTSIDE_COMPLAINT = "no_hacer_nada_fuera_de_denuncia"
    """"Doing nothing" as an option in a letter that is not a `denuncia`: there it is not a
    choice, only the consequence of not doing what the letter demands."""


class DroppedItem(_Model):
    """An item removed because it could not be verified or breaks a product rule.

    Kept in memory only (for the response trace and evals); never logged.
    """

    field: str = Field(
        description="Path of the dropped item, e.g. 'options[1]', 'verdict', "
        "'verdict.sentence', 'what_it_is' or 'not_stated[0]'."
    )
    quote: str = Field(
        repr=False, description="The item's quote; for 'what_it_is' and 'not_stated', its text."
    )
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


# --- Pipeline: result and trace ------------------------------------------------------------


class PipelineStep(StrEnum):
    """One of the five pipeline steps."""

    INGEST = "ingesta"
    ANONYMIZE = "anonimizacion"
    CLASSIFY = "clasificacion"
    EXTRACT = "extraccion"
    VERIFY = "verificacion"


class PipelineErrorKind(StrEnum):
    """Typed reason why the pipeline could not produce an answer."""

    SCANNED_PDF = "pdf_escaneado"
    FILE_TOO_LARGE = "fichero_demasiado_grande"
    TOO_MANY_PAGES = "demasiadas_paginas"
    INVALID_PDF = "pdf_invalido"
    PDF_TIMEOUT = "pdf_sin_tiempo"
    PDF_OUT_OF_MEMORY = "pdf_sin_memoria"
    SERVER_BUSY = "servidor_ocupado"
    EMPTY_TEXT = "texto_vacio"
    TEXT_TOO_LONG = "texto_demasiado_largo"
    PII_LEAK = "fuga_detectada"
    LLM_FAILURE = "fallo_llm"


class DroppedSummary(_Model):
    """A dropped item as recorded in the trace: its path and reason, never its text."""

    field: str
    reason: DropReason


class StepTrace(_Model):
    """Metrics of one step. Holds no free text, so it can never carry letter text."""

    step: PipelineStep
    duration_ms: int = Field(ge=0)
    model: str | None = None
    entity_counts: dict[str, int] = Field(default_factory=dict)
    dropped: list[DroppedSummary] = Field(default_factory=list)
    error: PipelineErrorKind | None = None


class Trace(_Model):
    """Per-step trace of one pipeline run, for evals and logs (no letter text)."""

    steps: list[StepTrace] = Field(default_factory=list)
    total_ms: int = Field(default=0, ge=0)
    source: SourceKind | None = None
    page_count: int | None = None
    text_length: int | None = None


class SupportedResult(_Model):
    """A supported letter with its verified explanation."""

    status: Literal["soportado"] = "soportado"
    classification: Classification
    explanation: VerifiedExplanation
    trace: Trace


class UnsupportedResult(_Model):
    """A letter the v1 does not cover; `message` is the notice shown to the user."""

    status: Literal["no_soportado"] = "no_soportado"
    classification: Classification
    message: str
    trace: Trace


class ErrorResult(_Model):
    """The pipeline stopped; `message` is a fixed Spanish notice without letter text."""

    status: Literal["error"] = "error"
    error: PipelineErrorKind
    message: str
    trace: Trace


Result = Annotated[SupportedResult | UnsupportedResult | ErrorResult, Field(discriminator="status")]
"""Outcome of `pipeline.explain`, discriminated by `status`."""


# --- Evals: gold annotations ---------------------------------------------------------------


class GoldSource(StrEnum):
    """Origin of a corpus letter."""

    REAL = "real"
    PUBLIC = "publico"
    TEU = "teu"
    SYNTHETIC = "sintetico"


class GoldVerdict(_Model):
    """Expected verdict and the sentences that decide it."""

    action: VerdictAction
    quotes: list[str] = Field(
        default_factory=list,
        description="Equally valid deciding sentences: the shown quote must contain one whole.",
    )


class GoldOption(_Model):
    """An expected option. `quote` is None when the letter text has no legible quote."""

    description: str
    deadline_text: str | None = None
    deadline_date: str | None = Field(
        default=None, description="Explicit due date exactly as written, never calculated."
    )
    amount: str | None = None
    exclusive: bool
    mandatory: bool = False
    quote: str | None = None
    must_mention: list[str | Annotated[list[str], Field(min_length=1)]] = Field(
        default_factory=list,
        description="Data the shown description must include; a list gives equivalent wordings.",
    )


class GoldAmount(_Model):
    """Expected amount; `value` is None when the letter does not state it legibly."""

    value: str | None
    legible: bool
    quote: str | None = None

    @model_validator(mode="after")
    def _value_matches_legibility(self) -> "GoldAmount":
        if self.legible != (self.value is not None):
            raise ValueError("'value' must be set if and only if 'legible' is true")
        return self


class GoldAppeal(_Model):
    """An appeal the letter mentions. Appealing is always optional."""

    kind: str
    deadline_text: str | None = None
    optional: Literal[True]
    quote: str


GOLD_PII_CATEGORIES = frozenset(
    {
        "DNI",
        "NIE",
        "IBAN",
        "EMAIL",
        "TELEFONO",
        "MATRICULA",
        "EXPEDIENTE",
        "CSV",
        "CP",
        "USUARIO",
        "CONTRASENA",
        "REFERENCIA",
        "NOMBRE",
        "DIRECCION",
        "AGENTE",
        "DECRETO",
        "RESOLUCION",
        "MODELO",
    }
)
"""Categories of `anonymize.py` plus those redacted by hand (payment references, names,
addresses, and the details that identify a real case: agent, decree and resolution numbers,
vehicle model)."""


class GoldPii(_Model):
    """A personal identifier of the letter.

    Letters that are not synthetic record only its marker in the anonymized text. Synthetic
    letters also record its fictitious `value`, as written in the letter, to measure leaks.
    """

    category: str
    marker: Annotated[str, StringConstraints(pattern=r"^\[[A-Z]+_\d+\]$")]
    value: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] | None = None

    @model_validator(mode="after")
    def _marker_matches_category(self) -> "GoldPii":
        if self.category not in GOLD_PII_CATEGORIES:
            raise ValueError(f"unknown PII category: {self.category}")
        if not self.marker.startswith(f"[{self.category}_"):
            raise ValueError("marker does not match its category")
        return self


class GoldCase(_Model):
    """Hand-annotated expected answer for one corpus letter (`evals/gold/<id>.yaml`)."""

    id: Annotated[str, StringConstraints(pattern=r"^[a-z0-9\-]+$")]
    source: GoldSource
    origin: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] = Field(
        description="Where the letter comes from: URL and date, or what it was written from."
    )
    synthetic: bool
    supported: bool
    complete: bool = Field(
        default=True, description="False if the corpus text lacks pages of the original letter."
    )
    document_type: DocumentType
    verdict: GoldVerdict
    options: list[GoldOption] = Field(default_factory=list)
    amount: GoldAmount | None = None
    appeals: list[GoldAppeal] = Field(default_factory=list)
    must_not: list[str] = Field(min_length=1)
    not_stated_must_not: list[str] = Field(
        default_factory=list,
        description="Data the letter does give, as it names them: `not_stated` cannot list them.",
    )
    pii: list[GoldPii] = Field(default_factory=list)

    @model_validator(mode="after")
    def _synthetic_matches_source(self) -> "GoldCase":
        if self.synthetic != (self.source is GoldSource.SYNTHETIC):
            raise ValueError("'synthetic' must be true if and only if source is 'sintetico'")
        return self

    @model_validator(mode="after")
    def _pii_values_only_if_synthetic(self) -> "GoldCase":
        """A real value must never enter the repo; a fictitious one is needed to find leaks."""
        if self.synthetic:
            if not self.pii or any(pii.value is None for pii in self.pii):
                raise ValueError("a synthetic letter needs 'pii', each with its 'value'")
        elif any(pii.value is not None for pii in self.pii):
            raise ValueError("'pii.value' is only allowed in synthetic letters")
        return self

    def literals(self) -> list[str]:
        """Every quote and literal value (deadline, date, amount) that must be in the letter."""
        candidates: list[str | None] = [*self.verdict.quotes]
        if self.amount:
            candidates += [self.amount.value, self.amount.quote]
        for option in self.options:
            candidates += [option.quote, option.deadline_text, option.deadline_date, option.amount]
        for appeal in self.appeals:
            candidates += [appeal.quote, appeal.deadline_text]
        return [literal for literal in candidates if literal]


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
