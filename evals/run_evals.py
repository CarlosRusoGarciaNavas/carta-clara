"""Run the pipeline over the eval corpus and compute the PRD metrics.

Usage (calls the real LLM API, which costs money):

    uv run python evals/run_evals.py [--runs 3] [--cases ID,ID] [--model M] [--model-classify M]

Rescore saved results against the current gold, without calling the API:

    uv run python evals/run_evals.py --rescore evals/results/<date>T<HHMM>.json

Each letter in `evals/corpus/` (or only those in `--cases`) is explained `--runs` times and
compared with its gold in `evals/gold/`. Results go to `evals/results/<date>T<HHMM>.json`
plus a Markdown summary ready for the README. Real and synthetic letters are reported separately.

After writing the results, the exit code is 1 if there is any critical failure or pipeline
error (0 otherwise, 2 for wrong arguments).

Each run keeps the pipeline's output (classification, verified explanation with its dropped
items, trace), so it can be rescored. That output only quotes the corpus, which is already
anonymized and versioned. What is sent to the LLM (prompt and anonymized letter) is kept in
memory for the leak check and never written anywhere.
"""

import argparse
import json
import logging
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from difflib import SequenceMatcher
from functools import cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from carta_clara.anonymize import PiiLeakDetected, anonymize, find_identifiers
from carta_clara.env import load_dotenv
from carta_clara.ingest import from_text
from carta_clara.llm import AnthropicClient, LLMClient, LLMUsage, ModelTier
from carta_clara.pipeline import explain
from carta_clara.schemas import (
    DocumentType,
    ErrorResult,
    Explanation,
    GoldCase,
    PipelineStep,
    Result,
    SupportedResult,
    VerdictAction,
    VerifiedExplanation,
)
from carta_clara.verify import canonical, figures, normalize, quote_in_text

EVALS_DIR = Path(__file__).resolve().parent
CORPUS_DIR = EVALS_DIR / "corpus"
GOLD_DIR = EVALS_DIR / "gold"
RESULTS_DIR = EVALS_DIR / "results"
PRICES_FILE = EVALS_DIR / "prices.yaml"
JARGON_FILE = EVALS_DIR / "jargon.yaml"

DEFAULT_RUNS = 3
"""Runs per letter: the API takes no temperature (ADR 007), so variability is measured."""

MATCH_THRESHOLD = 0.5
"""Minimum share of the shorter quote's words, in one contiguous run, to pair two items."""

MARKER = re.compile(r"\[[A-Z]+_\d+\]")
_SEPARATORS = re.compile(r"[\s.\-]")

# --- PRD targets ----------------------------------------------------------------------------

TARGET_VERDICT = 1.0
TARGET_INVENTED = 0
TARGET_OMITTED = 0.05
TARGET_QUOTES = 1.0
TARGET_CLASSIFICATION = 0.95
TARGET_LEAKS = 0

# --- Plain-language targets -----------------------------------------------------------------

TARGET_JARGON = 0
TARGET_NOT_STATED = 0
TARGET_VERDICT_QUOTE = 1.0
TARGET_MISSING_MENTIONS = 0

CRITICAL = "🔴"
WARNING = "⚠️"
OK = "✅"


# --- Recording client -----------------------------------------------------------------------


@dataclass(frozen=True)
class SentText:
    """A text that left for the LLM (in memory only, never written)."""

    tier: ModelTier
    text: str
    is_prompt: bool = False


class RecordingLLMClient:
    """Wraps an `LLMClient` and keeps in memory every text actually sent to the model.

    A call blocked by the safety check (`PiiLeakDetected`) sent nothing, so it is not
    recorded. The record is only used for the leak check and is never persisted.
    """

    def __init__(self, inner: LLMClient) -> None:
        self.inner = inner
        self.sent: list[SentText] = []

    def model_for(self, tier: ModelTier) -> str:
        return self.inner.model_for(tier)

    def structured[T: BaseModel](
        self, *, prompt: str, text: str, schema: type[T], tier: ModelTier
    ) -> T:
        try:
            response = self.inner.structured(prompt=prompt, text=text, schema=schema, tier=tier)
        except PiiLeakDetected:
            raise  # blocked before sending: nothing left
        except Exception:
            self._record(prompt, text, tier)  # sent, but the model gave no usable answer
            raise
        self._record(prompt, text, tier)
        return response

    def _record(self, prompt: str, text: str, tier: ModelTier) -> None:
        self.sent.append(SentText(tier=tier, text=prompt, is_prompt=True))
        self.sent.append(SentText(tier=tier, text=text))

    def usage(self) -> list[LLMUsage]:
        """Usage records of the wrapped client (empty if it does not keep them)."""
        return list(getattr(self.inner, "usage", []))


# --- Results --------------------------------------------------------------------------------


class RunResult(BaseModel):
    """One pipeline run on one letter: its output and its metrics.

    The comparison with the gold (verdict, classification, invented, unexpected and omitted
    items) can be recomputed from `output` (`rescore_run`). Leaks, re-checked quotes,
    timings, tokens and cost were measured during the run and are kept as they are.
    """

    output: Result = Field(description="What the pipeline returned (anonymized quotes only).")
    status: str
    error: str | None = None
    verdict: VerdictAction | None = None
    verdict_correct: bool | None = Field(
        default=None, description="None when the gold letter is unsupported."
    )
    critical_no: bool = Field(default=False, description="'no' given and the gold is not 'no'.")
    supported_correct: bool
    document_type: DocumentType | None = None
    document_type_correct: bool
    invented: list[str] = Field(
        default_factory=list,
        description="Deadlines or obligations shown that are not in the letter.",
    )
    unexpected: list[str] = Field(
        default_factory=list,
        description="Deadlines or obligations shown that are in the letter, but that the gold "
        "does not include or forbids (e.g. an appeal against a future resolution).",
    )
    omitted: list[str] = Field(default_factory=list)
    gold_total: int = Field(description="Gold options, appeals and deadlines.")
    quotes_shown: int = 0
    quotes_shown_verified: int = 0
    dropped: dict[str, int] = Field(default_factory=dict)
    jargon: list[str] = Field(
        default_factory=list, description="Legal terms the model wrote without explaining them."
    )
    not_stated_comments: list[str] = Field(
        default_factory=list,
        description="`not_stated` lines that are not just a datum missing from the letter.",
    )
    verdict_quote_decisive: bool | None = Field(
        default=None,
        description="The verdict's quote contains a whole gold one (None: gold has none).",
    )
    missing_mentions: list[str] = Field(
        default_factory=list,
        description="Data of the gold's `must_mention` absent from the option's description.",
    )
    leaks: list[str] = Field(default_factory=list)
    total_ms: int
    step_ms: dict[str, int] = Field(default_factory=dict)
    input_tokens: int | None = Field(default=None, description="Input tokens outside the cache.")
    cache_write_tokens: int | None = None
    cache_read_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None


class CaseResult(BaseModel):
    """All runs of one letter."""

    id: str
    synthetic: bool
    supported: bool
    expected_verdict: VerdictAction
    expected_document_type: DocumentType
    runs: list[RunResult]

    @property
    def verdict_correct(self) -> bool | None:
        """Correct only if every run is correct (None when the letter is unsupported)."""
        if not self.supported:
            return None
        return all(run.verdict_correct for run in self.runs)

    @property
    def verdicts(self) -> list[str]:
        return [run.verdict.value if run.verdict else run.status for run in self.runs]

    @property
    def stable(self) -> bool:
        return len(set(self.verdicts)) <= 1

    @property
    def critical(self) -> list[str]:
        """Critical failures of the case, as Spanish labels for the summary."""
        failures: list[str] = []
        for i, run in enumerate(self.runs, start=1):
            if run.critical_no:
                failures.append(
                    f"ejecución {i}: veredicto `no` incorrecto "
                    f"(esperado `{self.expected_verdict.value}`)"
                )
            for item in run.invented:
                failures.append(f"ejecución {i}: inventado, no está en la carta ({item})")
            for item in run.unexpected:
                failures.append(f"ejecución {i}: no esperado ({item})")
            for leak in run.leaks:
                failures.append(f"ejecución {i}: fuga ({leak})")
        return failures

    @property
    def plain_language_failures(self) -> list[str]:
        """Plain-language failures of the case, as Spanish labels for the summary."""
        failures: list[str] = []
        for i, run in enumerate(self.runs, start=1):
            failures += [f"ejecución {i}: jerga sin explicar ({item})" for item in run.jargon]
            failures += [
                f"ejecución {i}: no es un dato ausente ({item})" for item in run.not_stated_comments
            ]
            if run.verdict_quote_decisive is False:
                failures.append(
                    f"ejecución {i}: la cita del veredicto no contiene entera la frase decisiva"
                )
            failures += [
                f"ejecución {i}: falta un dato en la descripción ({item})"
                for item in run.missing_mentions
            ]
        return failures


class GroupMetrics(BaseModel):
    """PRD and plain-language metrics over a group of letters (real or synthetic)."""

    cases: int
    runs: int
    verdict_accuracy: float | None
    verdict_unstable_cases: int
    critical_no: int
    invented: int
    unexpected: int
    omitted_rate: float | None
    quotes_verified: float | None
    classification_accuracy: float | None
    document_type_accuracy: float | None
    document_type_confusion: dict[str, dict[str, int]]
    jargon: int
    not_stated_comments: int
    verdict_quote_decisive: float | None
    missing_mentions: int
    leaks: int
    errors: dict[str, int]
    dropped: dict[str, int]
    mean_latency_ms: float | None
    max_latency_ms: int | None
    cost_usd: float | None
    mean_cost_usd: float | None


class EvalReport(BaseModel):
    """Everything written to `evals/results/<date>T<HHMM>.json`."""

    date: str
    runs_per_case: int
    models: dict[str, str]
    note: str | None = Field(default=None, description="Shown under the summary's title.")
    cases: list[CaseResult]
    real: GroupMetrics | None
    synthetic: GroupMetrics | None


# --- Gold matching --------------------------------------------------------------------------


@dataclass(frozen=True)
class _GoldItem:
    path: str
    kind: str  # "option" | "appeal"
    quote: str | None
    deadlines: tuple[str, ...]
    action: str | None = None


@dataclass(frozen=True)
class _ShownItem:
    path: str
    kind: str
    quote: str
    deadline: str | None
    optional: bool | None = None
    action: str | None = None


_ACTIONS: dict[str, re.Pattern[str]] = {
    "alegar": re.compile(r"(?:(?:presentar|formular) (?:un escrito de )?alegaciones|alegar)\b"),
    "identificar": re.compile(r"(?:identificar|decir quien conducia)\b"),
}
"""Start of a normalized description, for the actions a letter offers only once. Paying is not
here: with and without the discount are different options."""


_ACTION_QUOTES: dict[str, re.Pattern[str]] = {
    "alegar": re.compile(r"\balega"),
    "identificar": re.compile(r"\bidentific|\bconduc"),
}
"""What the (normalized) quote of a shown option must name to be paired by its action."""


def _action(description: str) -> str | None:
    text = normalize(description)
    return next((name for name, pattern in _ACTIONS.items() if pattern.match(text)), None)


def _shown_action(description: str, quote: str) -> str | None:
    """The action of a shown option, only if its quote backs it and it states no figure.

    A figure in the description may be a deadline in disguise: that option is not one that
    merely lacks its deadline.
    """
    action = _action(description)
    if action is None or figures(description):
        return None
    return action if _ACTION_QUOTES[action].search(normalize(quote)) else None


def _gold_items(gold: GoldCase) -> list[_GoldItem]:
    items = [
        _GoldItem(
            path=f"gold.options[{i}]",
            kind="option",
            quote=option.quote,
            deadlines=tuple(d for d in (option.deadline_text, option.deadline_date) if d),
            action=_action(option.description),
        )
        for i, option in enumerate(gold.options)
    ]
    items += [
        _GoldItem(
            path=f"gold.appeals[{i}]",
            kind="appeal",
            quote=appeal.quote,
            deadlines=(appeal.deadline_text,) if appeal.deadline_text else (),
        )
        for i, appeal in enumerate(gold.appeals)
    ]
    return items


def _shown_items(result: SupportedResult) -> list[_ShownItem]:
    explanation = result.explanation
    items = [
        _ShownItem(
            path=f"options[{i}]",
            kind="option",
            quote=o.quote,
            deadline=o.deadline_text,
            action=_shown_action(o.description, o.quote),
        )
        for i, o in enumerate(explanation.options)
    ]
    items += [
        _ShownItem(
            path=f"appeals[{i}]",
            kind="appeal",
            quote=a.quote,
            deadline=a.deadline_text,
            optional=a.optional,
        )
        for i, a in enumerate(explanation.appeals)
    ]
    return items


def quote_similarity(a: str, b: str) -> float:
    """Longest contiguous run of shared words, over the length of the shorter quote."""
    words_a, words_b = normalize(a).split(), normalize(b).split()
    if not words_a or not words_b:
        return 0.0
    match = SequenceMatcher(None, words_a, words_b, autojunk=False).find_longest_match(
        0, len(words_a), 0, len(words_b)
    )
    return match.size / min(len(words_a), len(words_b))


def match_items(shown: Sequence[_ShownItem], gold: Sequence[_GoldItem]) -> dict[str, _GoldItem]:
    """Pair shown items with gold items of the same kind, one to one.

    First by quote similarity (greedy, most similar first). Then a shown item still unpaired
    is paired by its deadline if it matches exactly one unpaired gold item of its kind: the
    letter may state the same option twice (caso-01: the payment slip "CON DESCUENTO |
    Fecha límite: 23/04/2026" and the text "podrá ABONARLA con el 50% de bonificación"),
    and the model may quote the other place. Last, an option shown *without* a deadline is
    paired by its action (`_shown_action`) if exactly one unpaired gold option with a deadline
    has it: its missing deadline is then an omission, not an unexpected option (publico-02).
    An option with a deadline, also in its description, is never paired this way, so a wrong
    deadline stays critical.
    """
    candidates = sorted(
        (
            (quote_similarity(s.quote, g.quote), i, j)
            for i, s in enumerate(shown)
            for j, g in enumerate(gold)
            if s.kind == g.kind and g.quote
        ),
        reverse=True,
    )
    pairs: dict[str, _GoldItem] = {}
    used: set[int] = set()
    for score, i, j in candidates:
        if score < MATCH_THRESHOLD:
            break
        if shown[i].path in pairs or j in used:
            continue
        pairs[shown[i].path] = gold[j]
        used.add(j)

    for item in shown:
        if item.path in pairs or not item.deadline:
            continue
        deadline = item.deadline
        same = [
            j
            for j, g in enumerate(gold)
            if j not in used and g.kind == item.kind and same_deadline(deadline, g.deadlines)
        ]
        if len(same) == 1:
            pairs[item.path] = gold[same[0]]
            used.add(same[0])

    for item in shown:
        if item.path in pairs or item.deadline or not item.action:
            continue
        same = [
            j
            for j, g in enumerate(gold)
            if j not in used and g.kind == item.kind and g.deadlines and g.action == item.action
        ]
        if len(same) == 1:
            pairs[item.path] = gold[same[0]]
            used.add(same[0])
    return pairs


def _contains_words(text: str, needle: str) -> bool:
    """`needle` inside `text` as whole words or figures ("20" is not found in "200")."""
    pattern = rf"(?<![\w/.,]){re.escape(needle)}(?![\w/]|[.,]\d)"
    return bool(needle) and re.search(pattern, text) is not None


def same_deadline(shown: str, gold: Iterable[str]) -> bool:
    """A shown deadline matches the gold's `deadline_text` or `deadline_date`.

    Both are compared in canonical form (`verify.canonical`: "VEINTE DIAS" ≡ "20 días"), and
    either may contain the other: "Fecha límite: 23/04/2026" matches the date "23/04/2026",
    and "20 días" matches "20 DÍAS NATURALES". A shown deadline without any figure ("días")
    only matches if it contains the whole gold deadline, so a vague one is not accepted.
    """
    shown_canonical = canonical(shown)
    shown_has_figure = bool(figures(shown))
    return any(
        _contains_words(shown_canonical, g)
        or (shown_has_figure and _contains_words(g, shown_canonical))
        for g in (canonical(d) for d in gold)
    )


def _in_letter(item: _ShownItem, finding_is_deadline: bool, letter: str) -> bool:
    """Whether what a finding is about (quote, and deadline if it is one) is in the letter."""
    if not quote_in_text(item.quote, letter):
        return False
    return not (finding_is_deadline and item.deadline and not quote_in_text(item.deadline, letter))


def _compare_items(
    result: SupportedResult, gold: GoldCase, letter: str
) -> tuple[list[str], list[str], list[str]]:
    """Return (invented, unexpected, omitted), as field paths with a reason.

    A shown deadline or obligation that does not match the gold is *invented* if it is not in
    the letter (`letter`: anonymized and normalized), and *unexpected* if it is: the gold
    does not include it or forbids it.
    """
    shown = _shown_items(result)
    gold_items = _gold_items(gold)
    pairs = match_items(shown, gold_items)
    invented: list[str] = []
    unexpected: list[str] = []

    def flag(item: _ShownItem, reason: str, *, deadline: bool) -> None:
        target = unexpected if _in_letter(item, deadline, letter) else invented
        target.append(f"{item.path}: {reason}")

    for item in shown:
        pair = pairs.get(item.path)
        if pair is None:
            if item.kind == "option":
                flag(item, "opción sin pareja en el gold", deadline=False)
            elif not item.optional:
                flag(item, "recurso no opcional sin pareja en el gold", deadline=False)
            if item.deadline:
                flag(item, "plazo sin pareja en el gold", deadline=True)
            continue
        if item.kind == "appeal" and not item.optional:
            flag(item, "recurso presentado como tarea", deadline=False)
        if item.deadline and not same_deadline(item.deadline, pair.deadlines):
            flag(item, f"plazo distinto del de {pair.path}", deadline=True)

    matched = {pair.path: path for path, pair in pairs.items()}
    shown_by_path = {item.path: item for item in shown}
    omitted: list[str] = []
    for gold_item in gold_items:
        shown_path = matched.get(gold_item.path)
        if shown_path is None:
            omitted.append(gold_item.path)
            if gold_item.deadlines:
                omitted.append(f"{gold_item.path}.plazo")
        elif gold_item.deadlines and not shown_by_path[shown_path].deadline:
            omitted.append(f"{gold_item.path}.plazo")
    return invented, unexpected, omitted


def letter_text(corpus_text: str) -> str:
    """The letter as the LLM receives it (ingested and anonymized locally), normalized.

    Used to tell invented data from unexpected data. It is recomputed rather than read from
    the corpus because `anonymize` can add markers to the corpus text; no API is called.
    """
    return normalize(anonymize(from_text(corpus_text)).text)


def gold_total(gold: GoldCase) -> int:
    """Gold obligations and deadlines that can be omitted (the omission rate's base)."""
    return sum(1 + (1 if item.deadlines else 0) for item in _gold_items(gold))


# --- Plain language -------------------------------------------------------------------------


@dataclass(frozen=True)
class JargonTerm:
    """A legal term and what counts as explaining it, as patterns over normalized text."""

    name: str
    pattern: re.Pattern[str]
    explained_by: tuple[re.Pattern[str], ...]


@cache
def load_jargon(path: Path = JARGON_FILE) -> tuple[JargonTerm, ...]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return tuple(
        JargonTerm(
            name=name,
            pattern=re.compile(term["pattern"]),
            explained_by=tuple(re.compile(p) for p in term["explained_by"]),
        )
        for name, term in data.items()
    )


_NOT_STATED_START = re.compile(
    r"(?:la carta no (?:indica|dice)|(?:en la carta )?no se puede leer)\b"
)
_COMMENT = re.compile(r"[:;]|\b(?:pero|aunque)\b")


def _written_texts(explanation: Explanation | VerifiedExplanation) -> list[tuple[str, str]]:
    """(path, text) of what the model writes in its own words (no quotes or literal values)."""
    return [
        ("verdict.sentence", explanation.verdict.sentence),
        ("what_it_is", explanation.what_it_is),
        *((f"options[{i}].description", o.description) for i, o in enumerate(explanation.options)),
        *((f"where[{i}].channel", c.channel) for i, c in enumerate(explanation.where)),
        *((f"appeals[{i}].kind", a.kind) for i, a in enumerate(explanation.appeals)),
        *((f"not_stated[{i}]", line) for i, line in enumerate(explanation.not_stated)),
    ]


def find_jargon(explanation: Explanation | VerifiedExplanation) -> list[str]:
    """Terms of `jargon.yaml` used without an explanation in the same field."""
    found: list[str] = []
    for path, text in _written_texts(explanation):
        normalized = normalize(text)
        found += [
            f"{path}: {term.name}"
            for term in load_jargon()
            if term.pattern.search(normalized)
            and not any(p.search(normalized) for p in term.explained_by)
        ]
    return found


def find_not_stated_comments(lines: Sequence[str], stated: Sequence[str] = ()) -> list[str]:
    """`not_stated` lines that are not just a missing datum, with the reason.

    `stated`: data the letter does give (the gold's `not_stated_must_not`).
    """
    found: list[str] = []
    for i, line in enumerate(lines):
        normalized = normalize(line)
        given = [term for term in stated if _contains_words(normalized, normalize(term))]
        if not _NOT_STATED_START.match(normalized):
            reason = "no empieza por «La carta no indica»"
        elif given:
            reason = f"la carta sí da el dato: {', '.join(given)}"
        elif _COMMENT.search(normalized) or figures(line):
            reason = "añade un comentario o una cifra"
        else:
            continue
        found.append(f"not_stated[{i}]: {reason}")
    return found


def is_decisive_quote(shown: str | None, decisive: Sequence[str]) -> bool:
    """The shown verdict quote contains one of the gold's deciding sentences, whole."""
    return shown is not None and any(quote_in_text(d, normalize(shown)) for d in decisive)


def find_missing_mentions(result: SupportedResult, gold: GoldCase) -> list[str]:
    """Data of each gold option's `must_mention` that its shown description leaves out.

    Options are paired as in `match_items`. A gold option that is not shown is not checked
    here: it already counts as omitted.
    """
    pairs = match_items(_shown_items(result), _gold_items(gold))
    gold_options = {f"gold.options[{i}]": option for i, option in enumerate(gold.options)}
    missing: list[str] = []
    for i, shown in enumerate(result.explanation.options):
        pair = pairs.get(f"options[{i}]")
        if pair is None:
            continue
        description = normalize(shown.description)
        for datum in gold_options[pair.path].must_mention:
            wordings = [datum] if isinstance(datum, str) else datum
            if not any(_contains_words(description, normalize(w)) for w in wordings):
                missing.append(f"options[{i}].description: {wordings[0]}")
    return missing


# --- Leaks ----------------------------------------------------------------------------------


def _compact(text: str) -> str:
    return _SEPARATORS.sub("", normalize(text))


def pii_values(gold: GoldCase) -> list[tuple[str, str]]:
    """(marker, fictitious value) of the gold's PII; only synthetic letters have values."""
    return [(pii.marker, pii.value) for pii in gold.pii if pii.value]


def find_leaks(
    sent: Sequence[SentText],
    corpus_text: str,
    gold: GoldCase,
    values: Sequence[tuple[str, str]] | None = None,
) -> list[str]:
    """Check what was sent to the LLM; return leak codes (no letter text).

    - `reglas:<CAT>`: the anonymization rules still detect an identifier.
    - `marcador_perdido:<marker>`: a gold marker present in the corpus text did not reach
      the LLM (its datum may have been rewritten).
    - `valor:<marker>`: a PII value from the gold appears in what was sent.
    """
    values = pii_values(gold) if values is None else values
    leaks: set[str] = set()
    # Only the letter: the product prompts are fixed text and their examples are invented.
    letters = [item.text for item in sent if item.text and not item.is_prompt]
    for text in letters:
        for category in find_identifiers(text):
            leaks.add(f"reglas:{category}")
    corpus_markers = set(MARKER.findall(corpus_text))
    letter_texts = [text for text in letters if MARKER.search(text)] or letters
    for pii in gold.pii:
        if pii.marker in corpus_markers and not any(pii.marker in t for t in letter_texts):
            leaks.add(f"marcador_perdido:{pii.marker}")
    compact_sent = [_compact(text) for text in letters]
    for marker, value in values:
        needle = _compact(value)
        if needle and any(needle in text for text in compact_sent):
            leaks.add(f"valor:{marker}")
    return sorted(leaks)


# --- Cost -----------------------------------------------------------------------------------

Prices = Mapping[str, Mapping[str, float]]


def load_prices(path: Path = PRICES_FILE) -> dict[str, dict[str, float]]:
    data: dict[str, dict[str, float]] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data


def cost_usd(usage: Sequence[LLMUsage], prices: Prices) -> float | None:
    """Cost of the calls in USD; None without usage or with a model that has no price."""
    if not usage or any(u.model not in prices for u in usage):
        return None
    return sum(
        u.input_tokens * prices[u.model]["input"] / 1_000_000
        + u.cache_creation_input_tokens * prices[u.model]["cache_write"] / 1_000_000
        + u.cache_read_input_tokens * prices[u.model]["cache_read"] / 1_000_000
        + u.output_tokens * prices[u.model]["output"] / 1_000_000
        for u in usage
    )


# --- Evaluation -----------------------------------------------------------------------------


def _count_quotes(result: SupportedResult, sent: Sequence[SentText]) -> tuple[int, int]:
    """(shown quotes, shown quotes found in the text sent for extraction)."""
    explanation = result.explanation
    quotes = [
        item.quote
        for item in (
            *explanation.options,
            *explanation.where,
            *explanation.appeals,
            *(v for v in (explanation.amount, explanation.points) if v),
        )
    ]
    if explanation.verdict.quote:
        quotes.append(explanation.verdict.quote)
    sources = [normalize(s.text) for s in sent if s.tier is ModelTier.EXTRACT and not s.is_prompt]
    verified = sum(1 for q in quotes if any(quote_in_text(q, src) for src in sources))
    return len(quotes), verified


def compare_with_gold(result: Result, gold: GoldCase, letter: str) -> dict[str, Any]:
    """The `RunResult` fields that depend on the gold (recomputed by `rescore_run`).

    `letter` is the output of `letter_text` for this case.
    """
    classification = None if isinstance(result, ErrorResult) else result.classification
    predicted_supported = classification.supported if classification else None
    verdict = result.explanation.verdict.action if isinstance(result, SupportedResult) else None
    invented: list[str] = []
    unexpected: list[str] = []
    jargon: list[str] = []
    comments: list[str] = []
    verdict_quote: str | None = None
    missing_mentions: list[str] = []
    if isinstance(result, SupportedResult):
        invented, unexpected, omitted = _compare_items(result, gold, letter)
        jargon = find_jargon(result.explanation)
        comments = find_not_stated_comments(result.explanation.not_stated, gold.not_stated_must_not)
        verdict_quote = result.explanation.verdict.quote
        missing_mentions = find_missing_mentions(result, gold)
    else:
        omitted = [item.path for item in _gold_items(gold)]
        omitted += [f"{item.path}.plazo" for item in _gold_items(gold) if item.deadlines]
    return {
        "verdict": verdict,
        "verdict_correct": (verdict is gold.verdict.action) if gold.supported else None,
        "critical_no": verdict is VerdictAction.NO and gold.verdict.action is not VerdictAction.NO,
        "supported_correct": predicted_supported is gold.supported,
        "document_type": classification.document_type if classification else None,
        "document_type_correct": bool(
            classification and classification.document_type is gold.document_type
        ),
        "invented": invented,
        "unexpected": unexpected,
        "omitted": omitted,
        "gold_total": gold_total(gold),
        "jargon": jargon,
        "not_stated_comments": comments,
        "verdict_quote_decisive": (
            is_decisive_quote(verdict_quote, gold.verdict.quotes)
            if gold.supported and gold.verdict.quotes
            else None
        ),
        "missing_mentions": missing_mentions,
    }


def evaluate_run(
    result: Result,
    gold: GoldCase,
    corpus_text: str,
    sent: Sequence[SentText],
    usage: Sequence[LLMUsage],
    prices: Prices,
    letter: str,
) -> RunResult:
    """Compare one pipeline result with its gold and record what was measured in the run.

    `letter` is the output of `letter_text` for this case.
    """
    trace = result.trace
    quotes_shown = quotes_verified = 0
    if isinstance(result, SupportedResult):
        quotes_shown, quotes_verified = _count_quotes(result, sent)
    dropped = Counter(
        d.reason.value
        for step in trace.steps
        if step.step is PipelineStep.VERIFY
        for d in step.dropped
    )
    run_usage = list(usage)
    return RunResult(
        output=result,
        status=result.status,
        error=result.error.value if isinstance(result, ErrorResult) else None,
        quotes_shown=quotes_shown,
        quotes_shown_verified=quotes_verified,
        dropped=dict(sorted(dropped.items())),
        leaks=find_leaks(sent, corpus_text, gold),
        total_ms=trace.total_ms,
        step_ms={step.step.value: step.duration_ms for step in trace.steps},
        input_tokens=sum(u.input_tokens for u in run_usage) if run_usage else None,
        cache_write_tokens=(
            sum(u.cache_creation_input_tokens for u in run_usage) if run_usage else None
        ),
        cache_read_tokens=sum(u.cache_read_input_tokens for u in run_usage) if run_usage else None,
        output_tokens=sum(u.output_tokens for u in run_usage) if run_usage else None,
        cost_usd=cost_usd(run_usage, prices),
        **compare_with_gold(result, gold, letter),
    )


def rescore_run(run: RunResult, gold: GoldCase, letter: str) -> RunResult:
    """Recompute the gold comparison of a saved run (no API call)."""
    return run.model_copy(update=compare_with_gold(run.output, gold, letter))


def rescore_case(case: CaseResult, gold: GoldCase, letter: str) -> CaseResult:
    """Recompute every run of a saved case against `gold` (no API call)."""
    return case.model_copy(
        update={
            "synthetic": gold.synthetic,
            "supported": gold.supported,
            "expected_verdict": gold.verdict.action,
            "expected_document_type": gold.document_type,
            "runs": [rescore_run(run, gold, letter) for run in case.runs],
        }
    )


def rescore_report(
    report: EvalReport, golds: Mapping[str, GoldCase], letters: Mapping[str, str]
) -> EvalReport:
    """Rescore saved results against the current gold and the current comparison rules.

    `letters` maps each case id to its `letter_text`.
    """
    missing = sorted({case.id for case in report.cases} - (set(golds) & set(letters)))
    if missing:
        raise ValueError(f"No gold or corpus text for: {', '.join(missing)}")
    cases = [rescore_case(case, golds[case.id], letters[case.id]) for case in report.cases]
    return build_report(
        cases, runs=report.runs_per_case, models=report.models, date=report.date, note=report.note
    )


def evaluate_case(
    gold: GoldCase,
    corpus_text: str,
    llm: LLMClient,
    *,
    runs: int = DEFAULT_RUNS,
    prices: Prices | None = None,
) -> CaseResult:
    """Explain `corpus_text` `runs` times and compare every run with `gold`."""
    prices = load_prices() if prices is None else prices
    letter = letter_text(corpus_text)
    results: list[RunResult] = []
    for _ in range(runs):
        recorder = RecordingLLMClient(llm)
        usage_before = len(recorder.usage())
        result = explain(corpus_text, recorder)
        usage = recorder.usage()[usage_before:]
        results.append(
            evaluate_run(result, gold, corpus_text, recorder.sent, usage, prices, letter)
        )
    return CaseResult(
        id=gold.id,
        synthetic=gold.synthetic,
        supported=gold.supported,
        expected_verdict=gold.verdict.action,
        expected_document_type=gold.document_type,
        runs=results,
    )


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def aggregate(cases: Sequence[CaseResult]) -> GroupMetrics | None:
    """PRD and plain-language metrics over `cases` (None if there are none)."""
    if not cases:
        return None
    runs = [run for case in cases for run in case.runs]
    supported = [case for case in cases if case.supported]
    confusion: dict[str, dict[str, int]] = {}
    for case in cases:
        row = confusion.setdefault(case.expected_document_type.value, {})
        for run in case.runs:
            predicted = run.document_type.value if run.document_type else run.status
            row[predicted] = row.get(predicted, 0) + 1
    decisive = [r.verdict_quote_decisive for r in runs if r.verdict_quote_decisive is not None]
    latencies = [run.total_ms for run in runs]
    costs = [run.cost_usd for run in runs]
    known_costs = [c for c in costs if c is not None]
    total_cost = sum(known_costs) if known_costs and len(known_costs) == len(costs) else None
    return GroupMetrics(
        cases=len(cases),
        runs=len(runs),
        verdict_accuracy=_ratio(sum(1 for c in supported if c.verdict_correct), len(supported)),
        verdict_unstable_cases=sum(1 for c in cases if not c.stable),
        critical_no=sum(1 for run in runs if run.critical_no),
        invented=sum(len(run.invented) for run in runs),
        unexpected=sum(len(run.unexpected) for run in runs),
        omitted_rate=_ratio(sum(len(r.omitted) for r in runs), sum(r.gold_total for r in runs)),
        quotes_verified=_ratio(
            sum(r.quotes_shown_verified for r in runs), sum(r.quotes_shown for r in runs)
        ),
        classification_accuracy=_ratio(sum(r.supported_correct for r in runs), len(runs)),
        document_type_accuracy=_ratio(sum(r.document_type_correct for r in runs), len(runs)),
        document_type_confusion=confusion,
        jargon=sum(len(run.jargon) for run in runs),
        not_stated_comments=sum(len(run.not_stated_comments) for run in runs),
        verdict_quote_decisive=_ratio(sum(decisive), len(decisive)),
        missing_mentions=sum(len(run.missing_mentions) for run in runs),
        leaks=sum(len(run.leaks) for run in runs),
        errors=dict(Counter(run.error for run in runs if run.error)),
        dropped=dict(sorted(sum((Counter(r.dropped) for r in runs), Counter()).items())),
        mean_latency_ms=sum(latencies) / len(latencies),
        max_latency_ms=max(latencies),
        cost_usd=total_cost,
        mean_cost_usd=total_cost / len(runs) if total_cost is not None else None,
    )


def build_report(
    cases: Sequence[CaseResult],
    *,
    runs: int,
    models: Mapping[str, str],
    date: str,
    note: str | None = None,
) -> EvalReport:
    return EvalReport(
        date=date,
        runs_per_case=runs,
        models=dict(models),
        note=note,
        cases=list(cases),
        real=aggregate([c for c in cases if not c.synthetic]),
        synthetic=aggregate([c for c in cases if c.synthetic]),
    )


# --- Markdown summary -----------------------------------------------------------------------


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.0f} %"


def _status(value: float | int | None, target: float, *, at_least: bool, critical: bool) -> str:
    if value is None:
        return "—"
    met = value >= target if at_least else value <= target
    if met:
        return OK
    return CRITICAL if critical else WARNING


def _usd(value: float | None) -> str:
    return "—" if value is None else f"{value:.4f} $"


_MetricRow = tuple[str, Callable[[GroupMetrics], str], str, str]
"""Name, cell renderer, target and status of one metric."""


def _group_status(
    real: GroupMetrics | None,
    synthetic: GroupMetrics | None,
    get: Callable[[GroupMetrics], Any],
    target: float,
    **kw: bool,
) -> str:
    """Worst status of the two groups."""
    marks = [_status(get(g), target, **kw) for g in (real, synthetic) if g is not None]
    for mark in (CRITICAL, WARNING, OK):
        if mark in marks:
            return mark
    return "—"


def _metric_table(
    rows: Sequence[_MetricRow], real: GroupMetrics | None, synthetic: GroupMetrics | None
) -> list[str]:
    def cell(group: GroupMetrics | None, render: Callable[[GroupMetrics], str]) -> str:
        return "—" if group is None else render(group)

    return [
        "| Métrica | Reales | Sintéticas | Objetivo v1 | Estado |",
        "|---|---|---|---|---|",
        *(
            f"| {name} | {cell(real, render)} | {cell(synthetic, render)} | {target} | {mark} |"
            for name, render, target, mark in rows
        ),
    ]


def _plain_language_rows(real: GroupMetrics | None, synthetic: GroupMetrics | None) -> list[str]:
    def status(get: Callable[[GroupMetrics], Any], target: float, *, at_least: bool) -> str:
        return _group_status(real, synthetic, get, target, at_least=at_least, critical=False)

    rows: list[_MetricRow] = [
        (
            "Términos de jerga sin explicar",
            lambda g: str(g.jargon),
            "0",
            status(lambda g: g.jargon, TARGET_JARGON, at_least=False),
        ),
        (
            "Frases de «la carta no indica…» que no son un dato ausente",
            lambda g: str(g.not_stated_comments),
            "0",
            status(lambda g: g.not_stated_comments, TARGET_NOT_STATED, at_least=False),
        ),
        (
            "Cita del veredicto completa y decisiva (ejecuciones)",
            lambda g: _pct(g.verdict_quote_decisive),
            "100 %",
            status(lambda g: g.verdict_quote_decisive, TARGET_VERDICT_QUOTE, at_least=True),
        ),
        (
            "Datos obligatorios que faltan en la descripción de una opción",
            lambda g: str(g.missing_mentions),
            "0",
            status(lambda g: g.missing_mentions, TARGET_MISSING_MENTIONS, at_least=False),
        ),
    ]
    return _metric_table(rows, real, synthetic)


def _metric_rows(real: GroupMetrics | None, synthetic: GroupMetrics | None) -> list[str]:
    def status(get: Callable[[GroupMetrics], Any], target: float, **kw: bool) -> str:
        return _group_status(real, synthetic, get, target, **kw)

    rows: list[_MetricRow] = [
        (
            "Veredicto de acción correcto (todas las ejecuciones)",
            lambda g: _pct(g.verdict_accuracy),
            "100 %",
            status(lambda g: g.verdict_accuracy, TARGET_VERDICT, at_least=True, critical=False),
        ),
        (
            "Veredicto `no` incorrecto (ejecuciones)",
            lambda g: str(g.critical_no),
            "0",
            status(lambda g: g.critical_no, 0, at_least=False, critical=True),
        ),
        (
            "Plazos u obligaciones inventados (no están en la carta)",
            lambda g: str(g.invented),
            "0",
            status(lambda g: g.invented, TARGET_INVENTED, at_least=False, critical=True),
        ),
        (
            "Plazos u obligaciones no esperados (en la carta, pero el gold no los incluye "
            "o los prohíbe)",
            lambda g: str(g.unexpected),
            "0",
            status(lambda g: g.unexpected, TARGET_INVENTED, at_least=False, critical=True),
        ),
        (
            "Plazos u obligaciones omitidos",
            lambda g: _pct(g.omitted_rate),
            "≤ 5 %",
            status(lambda g: g.omitted_rate, TARGET_OMITTED, at_least=False, critical=False),
        ),
        (
            "Citas mostradas que existen literalmente en el texto",
            lambda g: _pct(g.quotes_verified),
            "100 %",
            status(lambda g: g.quotes_verified, TARGET_QUOTES, at_least=True, critical=False),
        ),
        (
            "Clasificación soportado / no soportado",
            lambda g: _pct(g.classification_accuracy),
            "≥ 95 %",
            status(
                lambda g: g.classification_accuracy,
                TARGET_CLASSIFICATION,
                at_least=True,
                critical=False,
            ),
        ),
        (
            "Datos personales enviados al modelo (fugas)",
            lambda g: str(g.leaks),
            "0",
            status(lambda g: g.leaks, TARGET_LEAKS, at_least=False, critical=True),
        ),
    ]
    return _metric_table(rows, real, synthetic)


def _other_rows(real: GroupMetrics | None, synthetic: GroupMetrics | None) -> list[str]:
    def cell(group: GroupMetrics | None, render: Callable[[GroupMetrics], str]) -> str:
        return "—" if group is None else render(group)

    def counts(values: Mapping[str, int]) -> str:
        return ", ".join(f"`{k}` {v}" for k, v in values.items()) or "0"

    rows: list[tuple[str, Callable[[GroupMetrics], str]]] = [
        ("Cartas / ejecuciones", lambda g: f"{g.cases} / {g.runs}"),
        ("Cartas con veredicto inestable", lambda g: str(g.verdict_unstable_cases)),
        ("Tipo de documento correcto", lambda g: _pct(g.document_type_accuracy)),
        ("Datos descartados por la verificación", lambda g: counts(g.dropped)),
        ("Errores del pipeline", lambda g: counts(g.errors)),
        ("Latencia media / máxima", lambda g: f"{g.mean_latency_ms:.0f} / {g.max_latency_ms} ms"),
        (
            "Coste total / medio por ejecución",
            lambda g: f"{_usd(g.cost_usd)} / {_usd(g.mean_cost_usd)}",
        ),
    ]
    lines = ["| Dato | Reales | Sintéticas |", "|---|---|---|"]
    lines += [f"| {name} | {cell(real, r)} | {cell(synthetic, r)} |" for name, r in rows]
    return lines


def _case_rows(cases: Sequence[CaseResult]) -> list[str]:
    lines = [
        "| Caso | Origen | Veredicto esperado | Obtenido por ejecución | Inventados | "
        "No esperados | Omitidos | Fugas | Descartados |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for case in cases:
        runs = case.runs
        verdicts = " · ".join(f"`{v}`" for v in case.verdicts)
        if any(run.critical_no for run in runs):
            verdicts = f"{CRITICAL} {verdicts}"
        elif case.verdict_correct is False:
            verdicts = f"{WARNING} {verdicts}"
        invented = sum(len(run.invented) for run in runs)
        unexpected = sum(len(run.unexpected) for run in runs)
        leaks = sum(len(run.leaks) for run in runs)
        omitted = sum(len(run.omitted) for run in runs)
        total = sum(run.gold_total for run in runs)
        dropped = sum(sum(run.dropped.values()) for run in runs)
        lines.append(
            f"| {case.id} | {'sintética' if case.synthetic else 'real'} "
            f"| `{case.expected_verdict.value}` | {verdicts} "
            f"| {f'{CRITICAL} ' if invented else ''}{invented} "
            f"| {f'{CRITICAL} ' if unexpected else ''}{unexpected} "
            f"| {omitted}/{total} "
            f"| {f'{CRITICAL} ' if leaks else ''}{leaks} | {dropped} |"
        )
    return lines


def render_markdown(report: EvalReport) -> str:
    """Summary ready for the README; critical failures are marked with 🔴."""
    models = ", ".join(f"{tier}: `{model}`" for tier, model in report.models.items())
    lines = [
        f"# Evaluación — {report.date}",
        "",
        f"{len(report.cases)} cartas × {report.runs_per_case} ejecuciones. Modelos: {models}.",
        "",
        *([f"> {report.note}", ""] if report.note else []),
        "## Fallos críticos",
        "",
    ]
    critical = [(case.id, failure) for case in report.cases for failure in case.critical]
    if critical:
        lines += [f"- {CRITICAL} **{case_id}** — {failure}" for case_id, failure in critical]
    else:
        lines.append(
            f"{OK} Ninguno (veredicto `no` incorrecto, plazos u obligaciones inventados o no "
            "esperados, fugas)."
        )
    plain_language = [
        f"- {WARNING} **{case.id}** — {failure}"
        for case in report.cases
        for failure in case.plain_language_failures
    ]
    lines += [
        "",
        "## Métricas del PRD",
        "",
        *_metric_rows(report.real, report.synthetic),
        "",
        f"{CRITICAL} fallo crítico · {WARNING} no cumple el objetivo · {OK} cumple.",
        "",
        "## Lenguaje claro",
        "",
        *_plain_language_rows(report.real, report.synthetic),
        "",
        *([*plain_language, ""] if plain_language else []),
        "## Otros datos",
        "",
        *_other_rows(report.real, report.synthetic),
        "",
        "## Por carta",
        "",
        *_case_rows(report.cases),
        "",
    ]
    return "\n".join(lines)


# --- Files and CLI --------------------------------------------------------------------------


def load_gold(path: Path) -> GoldCase:
    return GoldCase.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def parse_case_ids(value: str) -> list[str]:
    """Split the comma-separated ids of `--cases`; spaces around them are ignored."""
    ids = [case_id.strip() for case_id in value.split(",") if case_id.strip()]
    if not ids:
        raise argparse.ArgumentTypeError("indica al menos una carta")
    return ids


def select_cases(
    cases: Sequence[tuple[GoldCase, str]], ids: Sequence[str]
) -> list[tuple[GoldCase, str]]:
    """Keep only the cases in `ids`, in corpus order; `ValueError` if an id does not exist."""
    unknown = sorted(set(ids) - {gold.id for gold, _ in cases})
    if unknown:
        raise ValueError(f"cartas que no existen en el corpus: {', '.join(unknown)}")
    return [(gold, text) for gold, text in cases if gold.id in ids]


def load_cases(
    gold_dir: Path = GOLD_DIR, corpus_dir: Path = CORPUS_DIR
) -> list[tuple[GoldCase, str]]:
    """Every gold with its corpus text, sorted by id."""
    cases = []
    for path in sorted(gold_dir.glob("*.yaml")):
        gold = load_gold(path)
        text = (corpus_dir / f"{gold.id}.txt").read_text(encoding="utf-8")
        cases.append((gold, text))
    return cases


def write_report(report: EvalReport, output_dir: Path, now: datetime) -> tuple[Path, Path]:
    """Write `<date>T<HHMM>.json` and its `.md` (`<date>T<HHMMSS>` if that minute exists).

    The time keeps two rounds of the same day apart; it is the round's start time.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    stem = now.strftime("%Y-%m-%dT%H%M")
    if (output_dir / f"{stem}.json").exists():
        stem = now.strftime("%Y-%m-%dT%H%M%S")
    json_path = output_dir / f"{stem}.json"
    md_path = output_dir / f"{stem}.md"
    _write(json_path, report.model_dump_json(indent=2) + "\n")
    _write(md_path, render_markdown(report))
    return json_path, md_path


def _write(path: Path, text: str) -> None:
    """Write UTF-8 with LF line endings on every platform (Windows would write CRLF)."""
    path.write_text(text, encoding="utf-8", newline="\n")


def rescore_file(
    path: Path,
    gold_dir: Path = GOLD_DIR,
    corpus_dir: Path = CORPUS_DIR,
    *,
    note: str | None = None,
) -> tuple[Path, Path]:
    """Rescore `path` in place (and rewrite its Markdown summary next to it).

    The letters are anonymized again locally (`letter_text`); no API is called. `note`, if
    given, replaces the saved note; otherwise the saved one is kept.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    # The aggregates are always recomputed: results saved by an older runner still load.
    data["real"] = data["synthetic"] = None
    report = EvalReport.model_validate(data)
    if note is not None:
        report = report.model_copy(update={"note": note})
    golds = {gold.id: gold for gold in map(load_gold, sorted(gold_dir.glob("*.yaml")))}
    letters = {
        case.id: letter_text((corpus_dir / f"{case.id}.txt").read_text(encoding="utf-8"))
        for case in report.cases
    }
    rescored = rescore_report(report, golds, letters)
    md_path = path.with_suffix(".md")
    _write(path, rescored.model_dump_json(indent=2) + "\n")
    _write(md_path, render_markdown(rescored))
    return path, md_path


def run(
    cases: Sequence[tuple[GoldCase, str]],
    llm: LLMClient,
    *,
    runs: int = DEFAULT_RUNS,
    prices: Prices | None = None,
    now: datetime | None = None,
    note: str | None = None,
) -> EvalReport:
    """Evaluate every case with `llm` and build the report."""
    now = now or datetime.now()
    results = [evaluate_case(gold, text, llm, runs=runs, prices=prices) for gold, text in cases]
    models = {tier.value: llm.model_for(tier) for tier in ModelTier}
    date = now.strftime("%Y-%m-%d")
    return build_report(results, runs=runs, models=models, date=date, note=note)


def finish(report: EvalReport, json_path: Path, md_path: Path) -> None:
    """Print where the results are; exit with 1 on critical failures or pipeline errors."""
    print(f"Resultados: {json_path}\nResumen:    {md_path}")
    critical = sum(len(case.critical) for case in report.cases)
    errors = sum(1 for case in report.cases for result in case.runs if result.error)
    if critical or errors:
        raise SystemExit(f"Fallos críticos: {critical}. Errores del pipeline: {errors}.")


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=DEFAULT_RUNS, help="ejecuciones por carta")
    parser.add_argument(
        "--cases",
        type=parse_case_ids,
        metavar="ID,ID",
        help="solo estas cartas, separadas por comas (por defecto, todas)",
    )
    parser.add_argument("--model", help="modelo de extracción (por defecto, el configurado)")
    parser.add_argument("--model-classify", help="modelo de clasificación")
    parser.add_argument("--output-dir", type=Path, default=RESULTS_DIR)
    parser.add_argument("--note", help="nota que se muestra bajo el título del resumen")
    parser.add_argument(
        "--rescore",
        type=Path,
        metavar="FICHERO",
        help="vuelve a puntuar unos resultados guardados (.json) con el gold actual, sin "
        "llamar a la API; reescribe ese .json y su .md",
    )
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs debe ser al menos 1")
    if args.rescore and args.cases:
        parser.error("--cases no se puede usar con --rescore")
    if args.rescore:
        json_path, md_path = rescore_file(args.rescore, note=args.note)
        report = EvalReport.model_validate_json(json_path.read_text(encoding="utf-8"))
        finish(report, json_path, md_path)
        return

    cases = load_cases()
    if args.cases:
        try:
            cases = select_cases(cases, args.cases)
        except ValueError as exc:
            parser.error(str(exc))

    load_dotenv()
    logging.basicConfig(level=logging.WARNING)
    models = {
        tier: model
        for tier, model in (
            (ModelTier.EXTRACT, args.model),
            (ModelTier.CLASSIFY, args.model_classify),
        )
        if model
    }
    now = datetime.now()
    llm = AnthropicClient(models=models)
    report = run(cases, llm, runs=args.runs, now=now, note=args.note)
    json_path, md_path = write_report(report, args.output_dir, now)
    finish(report, json_path, md_path)


if __name__ == "__main__":
    main()
