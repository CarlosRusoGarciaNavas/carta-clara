"""Eval runner (`evals/run_evals.py`) with `FakeLLMClient`: never the real API.

The fake answers are built from each gold, so the runner must report every PRD metric as
met; then single fields are broken on purpose to check each metric and the 🔴 marks.
"""

import json
from datetime import datetime
from pathlib import Path

import pytest
import run_evals
import yaml
from run_evals import (
    CRITICAL,
    OK,
    WARNING,
    EvalReport,
    RecordingLLMClient,
    SentText,
    compare_with_gold,
    cost_usd,
    evaluate_case,
    find_leaks,
    load_cases,
    load_prices,
    quote_similarity,
    render_markdown,
    rescore_file,
    rescore_report,
    run,
    same_deadline,
    write_report,
)

from carta_clara.llm import FakeLLMClient, LLMError, LLMUsage, ModelTier
from carta_clara.prompts import load_prompt
from carta_clara.schemas import (
    Appeal,
    Channel,
    Classification,
    DocumentType,
    Explanation,
    GoldCase,
    Option,
    SupportedResult,
    Verdict,
    VerdictAction,
)
from carta_clara.verify import normalize, quote_in_text

CASES = {gold.id: (gold, text) for gold, text in load_cases()}
PRICES = {"fake-classify": {"input": 1.0, "cache_write": 1.25, "cache_read": 0.1, "output": 2.0}}


def _classification(gold: GoldCase, document_type: DocumentType | None = None) -> Classification:
    return Classification(
        supported=gold.supported,
        document_type=document_type or gold.document_type,
        confidence=0.9,
    )


def _explanation(gold: GoldCase) -> Explanation:
    """The answer the gold expects (descriptions without figures, so none is dropped)."""
    assert gold.verdict.quotes
    return Explanation(
        verdict=Verdict(
            action=gold.verdict.action, sentence="Respuesta esperada.", quote=gold.verdict.quotes[0]
        ),
        what_it_is="Carta de tráfico.",
        options=[
            Option(
                description=" ".join(
                    ["Opción de la carta."]
                    + [f"{d if isinstance(d, str) else d[0]}." for d in option.must_mention]
                ),
                deadline_text=option.deadline_text or option.deadline_date,
                exclusive=option.exclusive,
                quote=option.quote,
            )
            for option in gold.options
            if option.quote
        ],
        appeals=[
            Appeal(
                kind="recurso",
                deadline_text=appeal.deadline_text,
                optional=appeal.optional,
                quote=appeal.quote,
            )
            for appeal in gold.appeals
        ],
    )


def _fake(gold: GoldCase, explanation: Explanation | None = None, **kw: object) -> FakeLLMClient:
    responses = {
        Classification: _classification(gold, **kw),  # type: ignore[arg-type]
        Explanation: explanation or _explanation(gold),
    }
    return FakeLLMClient(responses)  # type: ignore[arg-type]


def _evaluate(case_id: str, explanation: Explanation | None = None, runs: int = 1, **kw: object):
    gold, text = CASES[case_id]
    return evaluate_case(gold, text, _fake(gold, explanation, **kw), runs=runs, prices=PRICES)


# --- Gold answers: every metric met ---------------------------------------------------------


@pytest.mark.parametrize("case_id", ["caso-01", "caso-02"])
def test_gold_answer_meets_every_metric(case_id: str) -> None:
    case = _evaluate(case_id, runs=2)

    assert case.verdict_correct is True
    assert case.stable
    assert case.critical == []
    for result in case.runs:
        assert result.status == "soportado"
        assert result.supported_correct and result.document_type_correct
        assert result.omitted == []
        assert result.leaks == []
        assert result.dropped == {}
        assert result.quotes_shown == result.quotes_shown_verified > 0
        assert result.jargon == result.not_stated_comments == []
        assert result.verdict_quote_decisive is True
    assert case.plain_language_failures == []


def test_whole_corpus_meets_every_metric_with_its_gold_answers() -> None:
    # Checks the gold against the pipeline: every annotated answer passes the verification.
    cases = []
    for gold, text in CASES.values():
        responses: dict[type, object] = {Classification: _classification(gold)}
        if gold.supported:
            responses[Explanation] = _explanation(gold)
        llm = FakeLLMClient(responses)  # type: ignore[arg-type]
        cases.append(evaluate_case(gold, text, llm, runs=1, prices=PRICES))

    assert {c.id: c.critical for c in cases if c.critical} == {}
    assert {c.id: c.runs[0].dropped for c in cases if c.runs[0].dropped} == {}
    assert {c.id: c.runs[0].omitted for c in cases if c.runs[0].omitted} == {}
    assert {c.id: f for c in cases if (f := c.plain_language_failures)} == {}

    report = run_evals.build_report(cases, runs=1, models={"extract": "fake"}, date="2026-12-06")
    assert report.real is not None and report.synthetic is not None
    assert report.real.leaks == report.synthetic.leaks == 0
    assert report.real.classification_accuracy == report.synthetic.classification_accuracy == 1.0
    assert report.real.verdict_accuracy == report.synthetic.verdict_accuracy == 1.0


def test_unredacted_synthetic_letter_counts_as_a_leak() -> None:
    gold, text = CASES["sintetico-01"]
    leaks = find_leaks([SentText(tier=ModelTier.EXTRACT, text=text)], text, gold)

    assert {f"valor:{pii.marker}" for pii in gold.pii} <= set(leaks)


def test_full_run_report_has_no_critical_failures() -> None:
    gold_1, _ = CASES["caso-01"]
    gold_2, _ = CASES["caso-02"]
    cases = [
        evaluate_case(gold, text, _fake(gold), runs=1, prices=PRICES)
        for gold, text in (CASES["caso-01"], CASES["caso-02"])
    ]
    report = run_evals.build_report(cases, runs=1, models={"extract": "fake"}, date="2026-12-05")

    assert report.synthetic is None
    real = report.real
    assert real is not None
    assert real.verdict_accuracy == 1.0
    assert real.invented == real.unexpected == real.leaks == real.critical_no == 0
    assert real.omitted_rate == 0.0
    assert real.quotes_verified == real.classification_accuracy == 1.0
    markdown = render_markdown(report)
    assert markdown.count(CRITICAL) == 1  # only in the legend
    assert f"{OK} Ninguno" in markdown
    assert {gold_1.id, gold_2.id} <= {case.id for case in report.cases}


# --- Critical failures ----------------------------------------------------------------------


def test_wrong_no_verdict_is_critical_and_marked_red() -> None:
    gold, _ = CASES["caso-01"]
    explanation = _explanation(gold).model_copy(
        update={
            "verdict": Verdict(
                action=VerdictAction.NO,
                sentence="No hay que hacer nada.",
                quote=gold.verdict.quotes[0],
            )
        }
    )
    case = _evaluate("caso-01", explanation)

    assert case.runs[0].critical_no
    assert case.verdict_correct is False
    report = run_evals.build_report([case], runs=1, models={}, date="2026-12-05")
    markdown = render_markdown(report)
    assert f"{CRITICAL} **caso-01** — ejecución 1: veredicto `no` incorrecto" in markdown


@pytest.mark.parametrize("case_id", ["caso-02", "sintetico-06"])
def test_appeal_shown_as_a_task_is_unexpected(case_id: str) -> None:
    # `extract` always marks appeals as optional, so the flag is put back into the output to
    # test the scoring, in a favorable resolution and in a sanction.
    gold, text = CASES[case_id]
    output = _evaluate(case_id).runs[0].output
    assert isinstance(output, SupportedResult)
    appeals = list(output.explanation.appeals)
    appeals[0] = appeals[0].model_copy(update={"optional": False})
    explanation = output.explanation.model_copy(update={"appeals": appeals})
    shown = output.model_copy(update={"explanation": explanation})

    invented, unexpected, _ = run_evals._compare_items(shown, gold, run_evals.letter_text(text))

    assert invented == []
    assert unexpected == ["appeals[0]: recurso presentado como tarea"]


def test_appeal_of_favorable_resolution_as_an_option_is_unexpected() -> None:
    gold, _ = CASES["caso-02"]
    explanation = _explanation(gold)
    explanation.options.append(
        Option(
            description="Acción de la carta.",  # not recognized by `move_appeal_options`
            deadline_text=gold.appeals[0].deadline_text,
            exclusive=True,
            quote=gold.appeals[0].quote,
        )
    )
    # A "si" verdict is not needed: an option alone is an unexpected obligation.
    case = _evaluate("caso-02", explanation)
    result = case.runs[0]

    # Everything shown is in the letter (it passed verification): unexpected, not invented.
    assert result.invented == []
    assert result.unexpected == [
        "options[0]: opción sin pareja en el gold",
        "options[0]: plazo sin pareja en el gold",
    ]
    markdown = render_markdown(run_evals.build_report([case], runs=1, models={}, date="d"))
    assert f"{CRITICAL} **caso-02** — ejecución 1: no esperado (options[0]" in markdown


_FUTURE_APPEAL = Appeal(
    kind="contencioso-administrativo",
    deadline_text="dos meses",
    optional=True,
    quote="posibilidad de interponer contencioso - administrativo ante el Juzgado "
    "competente en el plazo de dos meses desde la fecha del pago",
)


def test_unappealable_appeal_in_complaint_is_unexpected() -> None:
    # The baseline's critical failure: an optional appeal against the future resolution,
    # with its term, in a complaint whose gold has no appeals. The pipeline now drops it
    # (`drop_complaint_appeals`), so it is put back into the output to test the scoring.
    gold, text = CASES["caso-01"]
    assert quote_in_text(_FUTURE_APPEAL.quote, normalize(text))
    output = _evaluate("caso-01", _explanation(gold)).runs[0].output
    assert isinstance(output, SupportedResult)
    explanation = output.explanation.model_copy(update={"appeals": [_FUTURE_APPEAL]})
    shown = output.model_copy(update={"explanation": explanation})

    invented, unexpected, _ = run_evals._compare_items(shown, gold, run_evals.letter_text(text))

    assert invented == []
    assert unexpected == ["appeals[0]: plazo sin pareja en el gold"]


def test_appeal_in_complaint_never_reaches_the_scoring() -> None:
    gold, _ = CASES["caso-01"]
    explanation = _explanation(gold)
    explanation.appeals = [_FUTURE_APPEAL]

    result = _evaluate("caso-01", explanation).runs[0]

    assert isinstance(result.output, SupportedResult)
    assert result.output.explanation.appeals == []
    assert result.unexpected == []


def test_flags_not_in_the_letter_are_invented() -> None:
    # Verification never lets such data through; the metric still tells them apart.
    gold, _ = CASES["caso-02"]
    explanation = _explanation(gold)
    explanation.options.append(
        Option(
            description="Acción de la carta.",  # not recognized by `move_appeal_options`
            deadline_text=gold.appeals[0].deadline_text,
            exclusive=True,
            quote=gold.appeals[0].quote,
        )
    )
    output = _evaluate("caso-02", explanation).runs[0].output

    fields = compare_with_gold(output, gold, normalize("Otra carta sin esas frases."))

    assert fields["unexpected"] == []
    assert fields["invented"] == [
        "options[0]: opción sin pareja en el gold",
        "options[0]: plazo sin pareja en el gold",
    ]


def test_wrong_deadline_in_the_letter_is_unexpected() -> None:
    gold, _ = CASES["caso-01"]
    explanation = _explanation(gold)
    # "50%" is in the option's quote (so it passes verification) but it is not a deadline.
    explanation.options[0] = explanation.options[0].model_copy(update={"deadline_text": "50%"})
    result = _evaluate("caso-01", explanation).runs[0]

    assert result.invented == []
    assert result.unexpected == ["options[0]: plazo distinto del de gold.options[0]"]


def test_option_quoting_the_payment_slip_is_paired_by_its_date() -> None:
    # Seen with the real API: the discounted payment is quoted from the payment slip, not
    # from the text the gold quotes; its written due date still identifies it.
    gold, _ = CASES["caso-01"]
    explanation = _explanation(gold)
    explanation.options[0] = explanation.options[0].model_copy(
        update={
            "deadline_text": "Fecha límite: 23/04/2026",
            "quote": "Plazo de pago: CON DESCUENTO | Fecha límite: 23/04/2026",
        }
    )
    result = _evaluate("caso-01", explanation).runs[0]

    assert result.invented == result.unexpected == result.omitted == []


def _publico_02_with_allegations(**update: object) -> run_evals.RunResult:
    """publico-02 with the allegations quoted from the sentence that has no deadline."""
    gold, _ = CASES["publico-02"]
    explanation = _explanation(gold)
    explanation.options[1] = explanation.options[1].model_copy(
        update={
            "description": "Presentar alegaciones si no estás de acuerdo.",
            "quote": "Puede presentar alegaciones y proponer o aportar pruebas mediante un escrito",
            "deadline_text": None,
            **update,
        }
    )
    return _evaluate("publico-02", explanation).runs[0]


def test_option_without_its_deadline_is_an_omission_not_unexpected() -> None:
    result = _publico_02_with_allegations()

    assert result.invented == result.unexpected == []
    assert result.omitted == ["gold.options[1].plazo"]


def test_option_with_another_deadline_is_still_critical() -> None:
    result = _publico_02_with_allegations(
        quote="que puede ser recusado en el plazo de 10 días", deadline_text="10 días"
    )

    assert "options[1]: opción sin pareja en el gold" in result.unexpected
    assert "options[1]: plazo sin pareja en el gold" in result.unexpected


@pytest.mark.parametrize(
    "update",
    [
        # The wrong deadline is in the description, not in `deadline_text`.
        {
            "description": "Presentar alegaciones en el plazo de 10 días.",
            "quote": "que puede ser recusado en el plazo de 10 días",
        },
        # The quote is about something else.
        {"quote": "Le hacemos llegar el documento de pago adjunto"},
    ],
)
def test_option_with_hidden_deadline_or_unrelated_quote_is_still_critical(
    update: dict[str, object],
) -> None:
    result = _publico_02_with_allegations(**update)

    assert result.unexpected == ["options[1]: opción sin pareja en el gold"]


def test_payment_without_deadline_is_not_paired_by_its_action() -> None:
    result = _publico_02_with_allegations(
        description="Pagar la multa sin descuento.", quote="podrá abonar la multa, sin descuento"
    )

    assert result.unexpected == ["options[1]: opción sin pareja en el gold"]


def test_shared_deadline_alone_does_not_pair() -> None:
    # "20 DÍAS NATURALES" is the deadline of two gold options: it cannot tell them apart.
    gold = [
        run_evals._GoldItem("gold.options[0]", "option", "pagar con bonificación", ("20 días",)),
        run_evals._GoldItem("gold.options[1]", "option", "identificar al conductor", ("20 días",)),
        run_evals._GoldItem("gold.options[2]", "option", "pagar sin descuento", ("23/05/2026",)),
    ]
    shown = [
        run_evals._ShownItem("options[0]", "option", "otra cita", "20 DÍAS NATURALES"),
        run_evals._ShownItem("options[1]", "option", "otra cita", "Fecha límite: 23/05/2026"),
    ]

    pairs = run_evals.match_items(shown, gold)

    assert {path: g.path for path, g in pairs.items()} == {"options[1]": "gold.options[2]"}


def test_swapped_appeals_are_paired_by_quote() -> None:
    gold, _ = CASES["caso-02"]
    explanation = _explanation(gold)
    explanation.appeals.reverse()
    result = _evaluate("caso-02", explanation).runs[0]

    assert result.invented == result.unexpected == result.omitted == []


@pytest.mark.parametrize(
    ("shown", "gold"),
    [
        ("Fecha límite: 23/04/2026", ["20 DÍAS NATURALES", "23/04/2026"]),
        ("23/04/2026", ["20 DÍAS NATURALES", "23/04/2026"]),
        ("veinte días naturales", ["20 DÍAS NATURALES"]),
        ("20 días", ["20 DÍAS NATURALES"]),
        ("el plazo de un mes", ["un mes"]),
    ],
)
def test_deadline_matches_gold_date_or_duration(shown: str, gold: list[str]) -> None:
    assert same_deadline(shown, gold)


@pytest.mark.parametrize(
    ("shown", "gold"),
    [
        ("30 días naturales", ["20 DÍAS NATURALES", "23/04/2026"]),
        ("200 días", ["20 DÍAS NATURALES"]),
        ("23/04/2027", ["23/04/2026"]),
        ("dos meses", ["un mes"]),
        ("días", ["20 DÍAS NATURALES"]),
        ("naturales", ["20 DÍAS NATURALES"]),
    ],
)
def test_different_deadline_does_not_match(shown: str, gold: list[str]) -> None:
    assert not same_deadline(shown, gold)


def test_missing_options_are_omitted() -> None:
    gold, _ = CASES["caso-01"]
    explanation = _explanation(gold)
    explanation.options = explanation.options[:3]
    result = _evaluate("caso-01", explanation).runs[0]

    # Options 3 (identify the driver, with a deadline) and 4 (do nothing) are missing.
    assert result.omitted == ["gold.options[3]", "gold.options[3].plazo", "gold.options[4]"]
    assert result.gold_total == 9


def test_quote_similarity_uses_longest_shared_run() -> None:
    assert quote_similarity("en el plazo de un mes", "recurso en el plazo de un mes") == 1.0
    assert quote_similarity("pagar la multa", "presentar alegaciones") == 0.0


# --- Plain language -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "terms"),
    [
        # Seen with the real API before #67.
        ("Solo podrás ir al contencioso-administrativo.", ["contencioso-administrativo"]),
        ("La sanción es firme y renuncias a alegar.", ["firme"]),
        ("Si no pagas, se cobrará por apremio con recargos e intereses.", ["apremio"]),
        ("Se estiman tus alegaciones y se archiva el expediente.", ["estimar"]),
        ("recurso de reposición potestativo", ["reposición", "potestativo"]),
        ("El agente no ratifica la denuncia.", ["ratificar"]),
        # Explained in the same field, or plain words.
        ("recurso contencioso-administrativo (pedir a un juez que revise la decisión)", []),
        ("recurso de reposición (pedir al mismo organismo que revise su decisión)", []),
        ("La sanción es firme, es decir, definitiva.", []),
        ("Te dan la razón y la multa se archiva. Lleva la firma del alcalde.", []),
    ],
)
def test_unexplained_jargon_is_found(text: str, terms: list[str]) -> None:
    gold, _ = CASES["caso-02"]
    explanation = _explanation(gold).model_copy(update={"what_it_is": text})

    assert run_evals.find_jargon(explanation) == [f"what_it_is: {term}" for term in terms]


def test_jargon_is_looked_for_in_every_written_text_but_not_in_quotes() -> None:
    gold, _ = CASES["caso-01"]
    explanation = _explanation(gold)
    assert run_evals.find_jargon(explanation) == []  # its quotes do have jargon
    assert "resolutorio" in explanation.options[4].quote

    explanation.verdict.sentence = "Hay apremio."
    explanation.options[1].description = "Hay apremio."
    explanation.where = [Channel(channel="Oficina de apremio", quote="q")]
    explanation.appeals = [Appeal(kind="apremio", optional=True, quote="q")]
    explanation.not_stated = ["La carta no indica el apremio."]

    assert run_evals.find_jargon(explanation) == [
        "verdict.sentence: apremio",
        "options[1].description: apremio",
        "where[0].channel: apremio",
        "appeals[0].kind: apremio",
        "not_stated[0]: apremio",
    ]


@pytest.mark.parametrize(
    ("line", "reason"),
    [
        # Seen with the real API before #67.
        (
            "La carta no indica cuántos puntos se pierden: figura 0 puntos.",
            "la carta sí da el dato: puntos",
        ),
        ("La carta indica 0 puntos en la denuncia.", "no empieza por «La carta no indica»"),
        ("La carta no indica el horario, pero hay un teléfono.", "añade un comentario o una cifra"),
        ("La carta no indica qué pasa tras 30 días.", "añade un comentario o una cifra"),
        ("La carta no indica el horario del Registro.", None),
    ],
)
def test_not_stated_comments_are_found(line: str, reason: str | None) -> None:
    found = run_evals.find_not_stated_comments([line], ["puntos"])

    assert found == ([f"not_stated[0]: {reason}"] if reason else [])


@pytest.mark.parametrize(
    ("case_id", "quote", "decisive"),
    [
        # Cut at the PDF's line break; the start of the sentence; the end without the "NO".
        (
            "caso-02",
            "Estimar lo solicitado por el interesado, de conformidad a la NO ratificación el",
            False,
        ),
        ("caso-02", "Estimar lo solicitado por el interesado", False),
        ("caso-02", "procediendo al archivo de las actuaciones sin más trámite", False),
        (
            "caso-02",
            "por tanto que NO se prosiga con el expediente\nsancionador, procediendo al archivo "
            "de las actuaciones sin más trámite.",
            True,
        ),
        # The second deciding sentence the gold accepts, whole and cut short.
        (
            "caso-01",
            "La denuncia surtirá efecto de acto resolutorio del procedimiento y podrá ejecutarse "
            "la sanción",
            True,
        ),
        ("caso-01", "La denuncia surtirá efecto", False),
        # One of the options, not what decides that there is something to do.
        (
            "caso-01",
            "podrá ABONARLA con el 50% de bonificación en el plazo de 20 DÍAS NATURALES",
            False,
        ),
    ],
)
def test_verdict_quote_must_contain_the_deciding_sentence(
    case_id: str, quote: str, decisive: bool
) -> None:
    gold, text = CASES[case_id]
    assert quote_in_text(normalize(quote), normalize(text))
    explanation = _explanation(gold)
    explanation.verdict = explanation.verdict.model_copy(update={"quote": quote})

    assert _evaluate(case_id, explanation).runs[0].verdict_quote_decisive is decisive


def test_verdict_quote_without_answer_or_gold_quote() -> None:
    gold, text = CASES["caso-02"]
    failed = evaluate_case(
        gold, text, FakeLLMClient({}, error=LLMError("fallo")), runs=1, prices=PRICES
    )
    assert failed.runs[0].verdict_quote_decisive is False

    no_quote = gold.model_copy(update={"verdict": gold.verdict.model_copy(update={"quotes": []})})
    fields = compare_with_gold(failed.runs[0].output, no_quote, "")
    assert fields["verdict_quote_decisive"] is None


def test_missing_mentions_are_found_in_the_paired_option() -> None:
    gold, _ = CASES["caso-01"]
    explanation = _explanation(gold)
    explanation.options[0].description = "Pagar con descuento. Ya no puedes alegar."  # equivalent
    explanation.options[3].description = "Identificar al conductor, con una multa mayor."
    explanation.options[4].description = "No hacer nada. Después podrás recurrir ante un juez."
    explanation.options.reverse()  # paired by quote, not by position

    assert _evaluate("caso-01", explanation).runs[0].missing_mentions == [
        "options[0].description: recargos",
        "options[1].description: infracción muy grave",
    ]


def test_omitted_option_is_not_also_a_missing_mention() -> None:
    gold, _ = CASES["caso-01"]
    explanation = _explanation(gold)
    explanation.options.pop()

    result = _evaluate("caso-01", explanation).runs[0]

    assert result.omitted == ["gold.options[4]"]
    assert result.missing_mentions == []


def test_summary_shows_the_plain_language_metrics() -> None:
    gold, _ = CASES["caso-01"]
    explanation = _explanation(gold)
    explanation.options[4].description = "No hacer nada."
    explanation.what_it_is = "Una sanción firme."
    explanation.not_stated = ["La carta no indica los puntos: figura 0 puntos."]
    explanation.verdict = explanation.verdict.model_copy(update={"quote": "Importe Multa: 100,00€"})
    case = _evaluate("caso-01", explanation)

    markdown = render_markdown(run_evals.build_report([case], runs=1, models={}, date="d"))

    section = markdown.split("## Lenguaje claro")[1].split("## Otros datos")[0]
    for row in (
        "| Términos de jerga sin explicar | 1 | — | 0 | ⚠️ |",
        "| Frases de «la carta no indica…» que no son un dato ausente | 1 | — | 0 | ⚠️ |",
        "| Cita del veredicto completa y decisiva (ejecuciones) | 0 % | — | 100 % | ⚠️ |",
        "| Datos obligatorios que faltan en la descripción de una opción | 1 | — | 0 | ⚠️ |",
        "ejecución 1: falta un dato en la descripción (options[4].description: recargos)",
        "ejecución 1: jerga sin explicar (what_it_is: firme)",
        "ejecución 1: no es un dato ausente (not_stated[0]: la carta sí da el dato: puntos)",
        "ejecución 1: la cita del veredicto no contiene entera la frase decisiva",
    ):
        assert row in section
    assert case.critical == []  # plain language is never a critical failure


def test_rescore_adds_the_plain_language_metrics_to_older_results(tmp_path: Path) -> None:
    json_path = _saved_report(tmp_path)
    data = json.loads(json_path.read_text(encoding="utf-8"))
    fields = ("jargon", "not_stated_comments", "verdict_quote_decisive", "missing_mentions")
    for holder in [data["real"], *(run_ for case in data["cases"] for run_ in case["runs"])]:
        for field in fields:
            del holder[field]
    json_path.write_text(json.dumps(data), encoding="utf-8")

    rescore_file(json_path)

    report = EvalReport.model_validate_json(json_path.read_text(encoding="utf-8"))
    assert report.real is not None
    assert report.real.jargon == report.real.not_stated_comments == 0
    assert report.real.verdict_quote_decisive == 1.0


# --- Leaks ----------------------------------------------------------------------------------


def test_leaks_detected_in_text_sent_to_llm() -> None:
    gold, text = CASES["caso-02"]
    sent = [SentText(tier=ModelTier.CLASSIFY, text=text.replace("[NOMBRE_1]", "Ana Ficticia"))]
    sent.append(SentText(tier=ModelTier.EXTRACT, text="DNI: 12345678Z"))

    leaks = find_leaks(sent, text, gold, values=[("[NOMBRE_1]", "Ana Ficticia")])

    assert leaks == ["marcador_perdido:[NOMBRE_1]", "reglas:DNI", "valor:[NOMBRE_1]"]


def test_pii_value_found_despite_separators() -> None:
    gold, text = CASES["caso-02"]
    sent = [SentText(tier=ModelTier.EXTRACT, text=text + "\nMatrícula 1234-BCD")]

    assert "valor:[MATRICULA_1]" in find_leaks(
        sent, text, gold, values=[("[MATRICULA_1]", "1234 BCD")]
    )


def test_clean_text_has_no_leaks() -> None:
    gold, text = CASES["caso-01"]
    assert find_leaks([SentText(tier=ModelTier.EXTRACT, text=text)], text, gold) == []


def test_recorder_keeps_sent_texts_but_not_blocked_ones() -> None:
    gold, _ = CASES["caso-02"]
    recorder = RecordingLLMClient(_fake(gold))
    recorder.structured(
        prompt="p", text="texto limpio", schema=Classification, tier=ModelTier.CLASSIFY
    )
    with pytest.raises(Exception, match="DNI"):
        recorder.structured(
            prompt="p", text="DNI: 12345678Z", schema=Classification, tier=ModelTier.CLASSIFY
        )

    assert [s.text for s in recorder.sent] == ["p", "texto limpio"]

    failing = RecordingLLMClient(FakeLLMClient({}, error=LLMError("fallo")))
    with pytest.raises(LLMError):
        failing.structured(
            prompt="p", text="enviado", schema=Classification, tier=ModelTier.CLASSIFY
        )
    assert [s.text for s in failing.sent] == ["p", "enviado"]


# --- Stability, classification, cost --------------------------------------------------------


class _AlternatingClient(FakeLLMClient):
    """Gives "si" and "revisar" on alternate extractions (an unstable model), with usage."""

    def __init__(self, gold: GoldCase) -> None:
        review = Verdict(
            action=VerdictAction.REVIEW, sentence="Revisa.", quote=gold.verdict.quotes[0]
        )
        self._answers = [
            _explanation(gold),
            _explanation(gold).model_copy(update={"verdict": review}),
        ]
        self._extractions = 0
        super().__init__({Classification: _classification(gold), Explanation: self._answers[0]})
        self.usage: list[LLMUsage] = []

    def structured(self, *, prompt, text, schema, tier):  # type: ignore[no-untyped-def]
        self.usage.append(
            LLMUsage(
                tier=tier, model="fake-classify", input_tokens=1000, output_tokens=500, latency_ms=1
            )
        )
        if schema is Explanation:
            self._responses[Explanation] = self._answers[self._extractions % 2]
            self._extractions += 1
        return super().structured(prompt=prompt, text=text, schema=schema, tier=tier)


def test_unstable_verdict_fails_the_case_and_cost_is_summed() -> None:
    gold, text = CASES["caso-01"]
    case = evaluate_case(gold, text, _AlternatingClient(gold), runs=2, prices=PRICES)

    assert case.verdicts == ["si", "revisar"]
    assert not case.stable
    assert case.verdict_correct is False
    assert case.critical == []  # "revisar" is never a critical failure
    # Two calls per run: 2 × (1000 × 1 $ + 500 × 2 $) / 1M.
    assert case.runs[0].cost_usd == pytest.approx(0.004)
    assert case.runs[0].input_tokens == 2000


def test_wrong_document_type_is_reported() -> None:
    case = _evaluate("caso-02", document_type=DocumentType.SANCTION_RESOLUTION)
    assert not case.runs[0].document_type_correct
    assert case.runs[0].supported_correct


def test_cost_includes_cache_writes_and_reads() -> None:
    usage = [
        LLMUsage(
            tier=ModelTier.CLASSIFY,
            model="fake-classify",
            input_tokens=1000,
            output_tokens=500,
            latency_ms=1,
            cache_creation_input_tokens=2000,
            cache_read_input_tokens=10_000,
        )
    ]
    # (1000 × 1 $ + 2000 × 1.25 $ + 10 000 × 0.1 $ + 500 × 2 $) / 1M.
    assert cost_usd(usage, PRICES) == pytest.approx(0.0055)


def test_every_price_has_the_four_kinds_of_token() -> None:
    for prices in load_prices().values():
        assert set(prices) == {"input", "cache_write", "cache_read", "output"}


def test_cost_unknown_without_usage_or_price() -> None:
    usage = [LLMUsage(ModelTier.EXTRACT, "otro", 10, 10, 1)]
    assert cost_usd([], PRICES) is None
    assert cost_usd(usage, PRICES) is None


# --- Output ---------------------------------------------------------------------------------


def _saved_report(tmp_path: Path) -> Path:
    cases = [CASES["caso-01"], CASES["caso-02"]]
    reports = [
        run([case], _fake(case[0]), runs=2, prices=PRICES, now=datetime(2026, 12, 5))
        for case in cases
    ]
    report = run_evals.build_report(
        [*reports[0].cases, *reports[1].cases],
        runs=2,
        models=reports[0].models,
        date=reports[0].date,
    )
    json_path, _ = write_report(report, tmp_path, datetime(2026, 12, 5, 10, 0, 0))
    return json_path


def test_report_files_are_named_by_date_and_time(tmp_path: Path) -> None:
    json_path = _saved_report(tmp_path)
    report = EvalReport.model_validate_json(json_path.read_text(encoding="utf-8"))
    again, md_again = write_report(report, tmp_path, datetime(2026, 12, 5, 10, 0, 1))

    later, _ = write_report(report, tmp_path, datetime(2026, 12, 5, 14, 30, 0))

    assert json_path.name == "2026-12-05T1000.json"
    assert (tmp_path / "2026-12-05T1000.md").is_file()
    assert (again.name, md_again.name) == ("2026-12-05T100001.json", "2026-12-05T100001.md")
    assert later.name == "2026-12-05T1430.json"
    for path in (json_path, json_path.with_suffix(".md")):
        assert b"\r" not in path.read_bytes()  # LF on every platform


def test_saved_runs_keep_the_output_but_not_what_was_sent(tmp_path: Path) -> None:
    output = _saved_report(tmp_path).read_text(encoding="utf-8")
    report = EvalReport.model_validate_json(output)

    first = report.cases[0].runs[0].output
    assert isinstance(first, SupportedResult)
    assert first.explanation.verdict.quote == CASES["caso-01"][0].verdict.quotes[0]
    # Neither the prompts nor the whole letter (what was sent to the LLM) are written.
    for prompt in (load_prompt("classify"), load_prompt("extract")):
        longest_line = max(prompt.splitlines(), key=len)
        assert json.dumps(longest_line)[1:-1] not in output
    for _, text in CASES.values():
        assert json.dumps(text)[1:-1] not in output


def test_rescore_reproduces_metrics_without_calling_the_llm(tmp_path: Path) -> None:
    json_path = _saved_report(tmp_path)
    before = json_path.read_text(encoding="utf-8")

    rescore_file(json_path)

    assert json_path.read_text(encoding="utf-8") == before
    assert (
        CRITICAL
        not in json_path.with_suffix(".md").read_text(encoding="utf-8").split("## Métricas")[0]
    )


def test_rescore_uses_the_current_gold(tmp_path: Path) -> None:
    json_path = _saved_report(tmp_path)
    gold_dir = tmp_path / "gold"
    gold_dir.mkdir()
    for gold, _ in CASES.values():
        data = gold.model_dump(mode="json")
        if gold.id == "caso-02":
            data["verdict"]["action"] = "si"  # the saved "no" is now a critical failure
        (gold_dir / f"{gold.id}.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")

    rescore_file(json_path, gold_dir)

    report = EvalReport.model_validate_json(json_path.read_text(encoding="utf-8"))
    case_02 = next(case for case in report.cases if case.id == "caso-02")
    assert all(run_.critical_no for run_ in case_02.runs)
    assert report.real is not None and report.real.critical_no == 2
    markdown = json_path.with_suffix(".md").read_text(encoding="utf-8")
    assert f"{CRITICAL} **caso-02** — ejecución 1: veredicto `no` incorrecto" in markdown


def test_rescore_requires_a_gold_for_every_case(tmp_path: Path) -> None:
    report = EvalReport.model_validate_json(_saved_report(tmp_path).read_text(encoding="utf-8"))
    with pytest.raises(ValueError, match="caso-02"):
        rescore_report(report, {"caso-01": CASES["caso-01"][0]}, {"caso-01": "", "caso-02": ""})


def test_note_is_shown_and_kept_when_rescoring(tmp_path: Path) -> None:
    json_path = _saved_report(tmp_path)

    rescore_file(json_path, note="Línea base preliminar.")
    rescore_file(json_path)

    assert EvalReport.model_validate_json(json_path.read_text(encoding="utf-8")).note == (
        "Línea base preliminar."
    )
    assert "> Línea base preliminar." in json_path.with_suffix(".md").read_text(encoding="utf-8")


def test_prompts_are_not_checked_for_leaks() -> None:
    gold, text = CASES["caso-02"]
    sent = [
        SentText(tier=ModelTier.EXTRACT, text="Ejemplo: DNI 12345678Z", is_prompt=True),
        SentText(tier=ModelTier.EXTRACT, text=text),
    ]
    assert find_leaks(sent, text, gold) == []


def test_rescore_accepts_aggregates_from_an_older_runner(tmp_path: Path) -> None:
    json_path = _saved_report(tmp_path)
    data = json.loads(json_path.read_text(encoding="utf-8"))
    del data["real"]["unexpected"]  # field added after the first saved results
    json_path.write_text(json.dumps(data), encoding="utf-8")

    rescore_file(json_path)

    report = EvalReport.model_validate_json(json_path.read_text(encoding="utf-8"))
    assert report.real is not None and report.real.unexpected == 0


# --- Choosing the letters (--cases) -----------------------------------------------------------


def _main_with(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fake: FakeLLMClient, *args: str
) -> None:
    """Run the CLI once per letter with a fake LLM, writing to `tmp_path`."""
    monkeypatch.setattr(run_evals, "load_dotenv", lambda: None)
    monkeypatch.setattr(run_evals, "AnthropicClient", lambda **_: fake)
    run_evals.main(["--runs", "1", "--output-dir", str(tmp_path), *args])


def _run_main(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *args: str) -> list[str]:
    """Run the CLI with a failing LLM and return the ids of the evaluated letters."""
    with pytest.raises(SystemExit):
        _main_with(monkeypatch, tmp_path, FakeLLMClient({}, error=LLMError("fake")), *args)
    (path,) = tmp_path.glob("*.json")
    return [case["id"] for case in json.loads(path.read_text(encoding="utf-8"))["cases"]]


def test_cases_option_runs_only_those_letters(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ids = _run_main(monkeypatch, tmp_path, "--cases", "caso-02, caso-01")
    assert ids == ["caso-01", "caso-02"]


def test_without_cases_option_every_letter_runs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert _run_main(monkeypatch, tmp_path) == list(CASES)


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--cases", "caso-01,caso-99"], "cartas que no existen en el corpus: caso-99"),
        (["--cases", " , "], "indica al menos una carta"),
        (["--cases", "caso-01", "--rescore", "x.json"], "--cases no se puede usar con --rescore"),
    ],
)
def test_bad_cases_option_fails_before_creating_the_client(
    args: list[str],
    message: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def no_client(**_: object) -> None:
        pytest.fail("the LLM client must not be created")

    monkeypatch.setattr(run_evals, "AnthropicClient", no_client)
    with pytest.raises(SystemExit) as exit_info:
        run_evals.main(args)
    assert exit_info.value.code == 2
    assert message in capsys.readouterr().err


# --- Exit code ------------------------------------------------------------------------------


def _wrong_no(gold: GoldCase) -> FakeLLMClient:
    verdict = Verdict(
        action=VerdictAction.NO, sentence="No hay que hacer nada.", quote=gold.verdict.quotes[0]
    )
    return _fake(gold, _explanation(gold).model_copy(update={"verdict": verdict}))


def test_exit_is_clean_without_critical_failures_or_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    gold, _ = CASES["caso-01"]
    # Plain-language warnings do not fail the round.
    explanation = _explanation(gold).model_copy(update={"not_stated": ["Comentario suelto."]})
    _main_with(monkeypatch, tmp_path, _fake(gold, explanation), "--cases", gold.id)

    (md_path,) = tmp_path.glob("*.md")
    assert WARNING in md_path.read_text(encoding="utf-8").split("## Lenguaje claro")[1]


@pytest.mark.parametrize(
    ("fake", "message"),
    [
        (_wrong_no(CASES["caso-01"][0]), "Fallos críticos: 1. Errores del pipeline: 0."),
        (
            FakeLLMClient({}, error=LLMError("fake")),
            "Fallos críticos: 0. Errores del pipeline: 1.",
        ),
    ],
    ids=["critical", "pipeline-error"],
)
def test_exit_fails_after_writing_the_results(
    fake: FakeLLMClient, message: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with pytest.raises(SystemExit) as exit_info:
        _main_with(monkeypatch, tmp_path, fake, "--cases", "caso-01")

    # A string code is printed to stderr and the process exits with 1.
    assert exit_info.value.code == message
    (json_path,) = tmp_path.glob("*.json")
    assert json_path.with_suffix(".md").read_text(encoding="utf-8").startswith("# Evaluación")

    with pytest.raises(SystemExit) as exit_info:
        run_evals.main(["--rescore", str(json_path)])
    assert exit_info.value.code == message
