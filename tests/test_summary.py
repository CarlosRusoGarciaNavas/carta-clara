"""Tests of the text that «Copiar resumen» copies (#68): a pure function, no LLM involved.

The letters behind these explanations are invented: no real person's data.
"""

from carta_clara.schemas import (
    Appeal,
    Channel,
    Classification,
    DocumentType,
    DroppedItem,
    DropReason,
    Option,
    QuotedValue,
    VerdictAction,
    VerifiedExplanation,
    VerifiedVerdict,
)
from carta_clara.web.summary import (
    FIXED_NOTICE,
    NOT_CONFIRMED,
    NOT_CONFIRMED_TITLE,
    deadline_label,
    summary_text,
)

PAY = "podrá ABONARLA con el 50% de bonificación en el plazo de 20 DÍAS NATURALES"
FULL = "Plazo de pago: SIN DESCUENTO | Fecha límite: 23/05/2026"
ALLEGE = "puede presentar ALEGACIONES en el plazo de VEINTE DIAS NATURALES"
IDENTIFY = "deberá identificar a la persona conductora en el plazo de 20 DÍAS NATURALES"
VERDICT = "Si NO se formulan ALEGACIONES ni se ABONA el importe de la multa en el plazo indicado"
AMOUNT = "Importe Multa: 100,00€"
WHERE = "en la sede electrónica del Ayuntamiento de Pruebasvilla"
APPEAL = "podrá interponer recurso de reposición en el plazo de un mes"
DROPPED = "Deberá presentarse en la Jefatura en el plazo de tres días"

COMPLAINT = Classification(
    supported=True,
    document_type=DocumentType.COMPLAINT,
    issuer="Ayuntamiento de Pruebasvilla",
    confidence=0.95,
)

YES = VerifiedExplanation(
    verdict=VerifiedVerdict(
        action=VerdictAction.YES,
        sentence="Sí: tienes que elegir qué hacer con esta denuncia.",
        quote=VERDICT,
    ),
    what_it_is="Una denuncia de tráfico por exceso de velocidad.",
    options=[
        Option(
            description="Pagar con la reducción del 50%. Ya no puedes alegar.",
            deadline_text="20 DÍAS NATURALES",
            exclusive=True,
            quote=PAY,
        ),
        Option(
            description="Pagar el importe completo.",
            deadline_text="Fecha límite: 23/05/2026",
            exclusive=True,
            quote=FULL,
        ),
        Option(
            description="Presentar alegaciones si no estás de acuerdo.",
            deadline_text="VEINTE DIAS NATURALES",
            exclusive=True,
            quote=ALLEGE,
        ),
    ],
    amount=QuotedValue(value="100,00€", quote=AMOUNT),
    points=QuotedValue(value="0", quote="Puntos: 0"),
    where=[Channel(channel="Sede electrónica del Ayuntamiento.", quote=WHERE)],
    appeals=[
        Appeal(kind="Recurso de reposición", deadline_text="un mes", optional=True, quote=APPEAL)
    ],
    not_stated=["La carta no indica el lugar exacto de la infracción."],
    dropped_items=[
        DroppedItem(field="options[3]", quote=DROPPED, reason=DropReason.QUOTE_NOT_FOUND)
    ],
)


def test_summary_of_a_yes_verdict() -> None:
    assert summary_text(YES, COMPLAINT) == "\n".join(
        [
            "Sí, tienes que hacer algo",
            "Sí: tienes que elegir qué hacer con esta denuncia.",
            f"Lo que dice la carta: «{VERDICT}»",
            "",
            "Importe de la multa: 100,00€",
            f"Lo que dice la carta: «{AMOUNT}»",
            "",
            "Puntos del carné: 0",
            "Lo que dice la carta: «Puntos: 0»",
            "",
            "Qué puedes hacer: elige una",
            "Ninguna es mejor que otra: depende de tu caso.",
            "1. Pagar con la reducción del 50%. Ya no puedes alegar.",
            "   Plazo: 20 DÍAS NATURALES",
            f"   Lo que dice la carta: «{PAY}»",
            "2. Pagar el importe completo.",
            "   Fecha límite: 23/05/2026",
            f"   Lo que dice la carta: «{FULL}»",
            "3. Presentar alegaciones si no estás de acuerdo.",
            "   Plazo: VEINTE DIAS NATURALES",
            f"   Lo que dice la carta: «{ALLEGE}»",
            "",
            "Dónde hacerlo",
            "- Sede electrónica del Ayuntamiento.",
            f"  Lo que dice la carta: «{WHERE}»",
            "",
            "Recursos",
            "Solo si no estás de acuerdo con la carta. No es una tarea pendiente.",
            "- Recurso de reposición",
            "  Opcional",
            "  Plazo: un mes",
            f"  Lo que dice la carta: «{APPEAL}»",
            "",
            FIXED_NOTICE,
        ]
    )


def test_summary_leaves_out_what_it_is_what_is_not_stated_and_anything_dropped() -> None:
    text = summary_text(YES, COMPLAINT)

    # Dropped by verification: never shown, never copied.
    assert DROPPED not in text
    assert "options[3]" not in text
    assert "cita_no_encontrada" not in text
    # «Qué es esta carta» and «La carta no indica…» are not part of the summary.
    for left_out in (YES.what_it_is, YES.not_stated[0]):
        assert left_out not in text


def test_deadlines_are_copied_as_the_letter_says_them() -> None:
    assert deadline_label("VEINTE DIAS NATURALES") == "Plazo: VEINTE DIAS NATURALES"
    assert deadline_label("Fecha límite: 23/05/2026") == "Fecha límite: 23/05/2026"
    assert deadline_label("fecha límite: 23/05/2026") == "fecha límite: 23/05/2026"


def test_options_that_do_not_exclude_the_rest_keep_the_numbering_of_the_page() -> None:
    identify = Option(
        description="Identificar al conductor si no conducías tú.",
        deadline_text="20 DÍAS NATURALES",
        exclusive=False,
        quote=IDENTIFY,
    )
    explanation = YES.model_copy(update={"options": [*YES.options[:2], identify]})

    text = summary_text(explanation, COMPLAINT)

    assert "Qué puedes hacer: elige una\n" in text
    assert "\nAdemás:\n3. Identificar al conductor si no conducías tú.\n" in text


def test_a_single_option_is_not_a_choice() -> None:
    explanation = YES.model_copy(update={"options": YES.options[:1]})

    text = summary_text(explanation, COMPLAINT)

    assert "\nQué puedes hacer\n1. Pagar" in text
    assert "elige una" not in text
    assert "Ninguna es mejor" not in text
    assert "Además:" not in text


def test_a_no_verdict_has_its_appeals_as_optional_and_then_where() -> None:
    explanation = VerifiedExplanation(
        verdict=VerifiedVerdict(
            action=VerdictAction.NO,
            sentence="No: el Ayuntamiento archiva la multa.",
            quote="procediendo al archivo de las actuaciones",
        ),
        what_it_is="Una resolución que te da la razón.",
        appeals=[
            Appeal(kind="Reposición", deadline_text="un mes", optional=True, quote=APPEAL),
            Appeal(kind="Contencioso", optional=True, quote="ante el juzgado"),
        ],
        where=[Channel(channel="Alcaldía del Ayuntamiento.", quote=WHERE)],
    )

    text = summary_text(explanation, COMPLAINT)

    assert text == "\n".join(
        [
            "No tienes que hacer nada",
            "No: el Ayuntamiento archiva la multa.",
            "Lo que dice la carta: «procediendo al archivo de las actuaciones»",
            "",
            "Si aun así quieres recurrir",
            "Es opcional. Con esta carta no lo necesitas.",
            "- Reposición",
            "  Opcional",
            "  Plazo: un mes",
            f"  Lo que dice la carta: «{APPEAL}»",
            "- Contencioso",
            "  Opcional",
            "  Lo que dice la carta: «ante el juzgado»",
            "",
            "Dónde hacerlo",
            "- Alcaldía del Ayuntamiento.",
            f"  Lo que dice la carta: «{WHERE}»",
            "",
            FIXED_NOTICE,
        ]
    )


def test_markers_are_copied_as_the_page_shows_them() -> None:
    explanation = YES.model_copy(
        update={"amount": QuotedValue(value="100,00€", quote="[NOMBRE_1] debe 100,00€")}
    )

    text = summary_text(explanation, COMPLAINT)

    assert "«(dato personal oculto) debe 100,00€»" in text
    assert "NOMBRE_1" not in text


def test_review_copies_only_fixed_texts_and_the_classification() -> None:
    explanation = YES.model_copy(
        update={
            "verdict": VerifiedVerdict(
                action=VerdictAction.REVIEW, sentence="Quizá debas pagar 100,00€.", quote=None
            )
        }
    )
    classification = COMPLAINT.model_copy(update={"issuer": "Ayuntamiento de [LUGAR_1]"})

    text = summary_text(explanation, classification)

    assert text.startswith("Revisa la carta con calma\nNo hemos podido confirmar")
    assert "- Es una denuncia de tráfico.\n- La envía: Ayuntamiento de (dato personal oculto)." in (
        text
    )
    assert "1. Busca en la carta las palabras «plazo», «importe» y «recurso»." in text
    # What could not be confirmed, between what is known and the steps, as on the page.
    assert f"\n\n{NOT_CONFIRMED_TITLE}\n{NOT_CONFIRMED}\n\nQué te recomendamos\n" in text
    assert text.index("Lo que sí sabemos") < text.index(NOT_CONFIRMED_TITLE)
    assert text.endswith(FIXED_NOTICE)
    # Nothing from the explanation: not its sentence, figures, options or quotes.
    for hidden in (
        "Quizá",
        "100,00€",
        "Pagar",
        "Puntos",
        "Recursos",
        "Opcional",
        "Lo que dice la carta",
        VERDICT,
        WHERE,
        APPEAL,
        DROPPED,
    ):
        assert hidden not in text


def test_review_without_issuer() -> None:
    explanation = YES.model_copy(
        update={
            "verdict": VerifiedVerdict(action=VerdictAction.REVIEW, sentence="Revisa.", quote=None)
        }
    )

    text = summary_text(explanation, COMPLAINT.model_copy(update={"issuer": None}))

    assert "La envía" not in text
