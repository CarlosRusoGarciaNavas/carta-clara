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
    EvalReport,
    RecordingLLMClient,
    SentText,
    compare_with_gold,
    cost_usd,
    evaluate_case,
    find_leaks,
    load_cases,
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
PRICES = {"fake-classify": {"input": 1.0, "output": 2.0}}


def _classification(gold: GoldCase, document_type: DocumentType | None = None) -> Classification:
    return Classification(
        supported=gold.supported,
        document_type=document_type or gold.document_type,
        confidence=0.9,
    )


def _explanation(gold: GoldCase) -> Explanation:
    """The answer the gold expects (descriptions without figures, so none is dropped)."""
    assert gold.verdict.quote is not None
    return Explanation(
        verdict=Verdict(
            action=gold.verdict.action, sentence="Respuesta esperada.", quote=gold.verdict.quote
        ),
        what_it_is="Carta de tráfico.",
        options=[
            Option(
                description="Opción de la carta.",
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
                action=VerdictAction.NO, sentence="No hay que hacer nada.", quote=gold.verdict.quote
            )
        }
    )
    case = _evaluate("caso-01", explanation)

    assert case.runs[0].critical_no
    assert case.verdict_correct is False
    report = run_evals.build_report([case], runs=1, models={}, date="2026-12-05")
    markdown = render_markdown(report)
    assert f"{CRITICAL} **caso-01** — ejecución 1: veredicto `no` incorrecto" in markdown


def test_appeals_of_favorable_resolution_as_tasks_are_unexpected() -> None:
    gold, _ = CASES["caso-02"]
    explanation = _explanation(gold)
    explanation.appeals[0] = explanation.appeals[0].model_copy(update={"optional": False})
    explanation.options.append(
        Option(
            description="Recurrir.",
            deadline_text=gold.appeals[0].deadline_text,
            exclusive=True,
            quote=gold.appeals[0].quote,
        )
    )
    # Misclassified as a sanction, so `extract` does not force the appeals to optional.
    # A "si" verdict is not needed: an option alone is an unexpected obligation.
    case = _evaluate("caso-02", explanation, document_type=DocumentType.SANCTION_RESOLUTION)
    result = case.runs[0]

    # Everything shown is in the letter (it passed verification): unexpected, not invented.
    assert result.invented == []
    assert result.unexpected == [
        "options[0]: opción sin pareja en el gold",
        "options[0]: plazo sin pareja en el gold",
        "appeals[0]: recurso opcional presentado como tarea",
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
            description="Recurrir.",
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
        review = Verdict(action=VerdictAction.REVIEW, sentence="Revisa.", quote=gold.verdict.quote)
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
    assert first.explanation.verdict.quote == CASES["caso-01"][0].verdict.quote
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
        data = gold.model_dump(mode="json", exclude_none=True)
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
