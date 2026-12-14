"""The "verified" badge: an answer is verified when two independent checks agree.

Our Part 1 benchmark (FinQA, E3) found that when two answering methods agree,
the answer is right far more often (82.6% against 71.0% overall), so agreement
is a useful signal to show users. FinSight runs two checks on every answer:

1. Grounding: every rupee amount and percentage in the answer must match a
   number that a tool returned, the user typed, or the engine calculated. A
   model that does arithmetic in its head, or misreads a tool result, fails.
2. Engine agreement: for questions FinSight's rule-based engine can answer by
   itself (category totals, cash flow, merchant totals, goals, what-ifs), the
   engine computes its own headline figure separately, and that figure must
   appear in the answer.

The badge is ``verified`` when every figure is grounded and the engine, where
it applies, agrees; ``mismatch`` when a figure cannot be traced or the engine
disagrees; and ``unchecked`` when the answer states no figures.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

MONEY_PATTERN = re.compile(
    r"(?:₹|rs\.?|inr)\s*(-?\d[\d,]*(?:\.\d+)?)\s*(lakhs?|lacs?|crores?|cr\b|k\b)?"
    r"|(-?\d[\d,]*(?:\.\d+)?)\s*(lakhs?|lacs?|crores?)\b",
    re.IGNORECASE,
)
PERCENT_PATTERN = re.compile(r"(-?\d+(?:\.\d+)?)\s*%")
NUMBER_PATTERN = re.compile(r"-?\d[\d,]*(?:\.\d+)?")

# Tools that work only from the question's own numbers (tax slabs, EMI and SIP
# formulas, scam rules, reference text). The engine's ledger headline is about
# the user's records, so it is not compared against these answers.
CALCULATOR_TOOLS = frozenset(
    {"estimate_income_tax", "loan_emi", "sip_calculator", "check_scam_message", "search_knowledge", "calculate"}
)

# Where the engine keeps its headline figure for each intent it can answer.
ENGINE_HEADLINES: dict[str, list[tuple[str, str]]] = {
    "category_spending": [("category", "amount")],
    "comparison": [("category", "amount"), ("cash_flow", "expenses")],
    "total_spending": [("total_spending", "amount")],
    "income_total": [("income", "amount")],
    "cash_flow": [("cash_flow", "net"), ("cash_flow", "expenses"), ("cash_flow", "income")],
    "top_category": [("top_category", "amount")],
    "merchant": [("merchant", "total")],
    "goal_status": [("goal", "saved"), ("goal", "remaining")],
    "scenario": [("hypothetical_scenario", "total_saving"), ("hypothetical_scenario", "monthly_saving")],
}


@dataclass
class Figure:
    text: str
    value: float
    rounded: bool = False  # written as "1.2 lakh", so compare loosely
    percent: bool = False


@dataclass
class Verification:
    status: str  # verified | mismatch | unchecked
    figures_checked: int = 0
    figures_matched: int = 0
    unmatched: list[str] = field(default_factory=list)
    engine_figure: str | None = None
    engine_agrees: bool | None = None
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "figures_checked": self.figures_checked,
            "figures_matched": self.figures_matched,
            "unmatched": self.unmatched,
            "engine_figure": self.engine_figure,
            "engine_agrees": self.engine_agrees,
            "note": self.note,
        }


def _to_float(text: str) -> float:
    return float(text.replace(",", ""))


def _scale(unit: str | None) -> float:
    unit = (unit or "").lower()
    if unit.startswith(("lakh", "lac")):
        return 100_000
    if unit.startswith("cr"):
        return 10_000_000
    if unit == "k":
        return 1_000
    return 1


def extract_figures(text: str) -> list[Figure]:
    figures: list[Figure] = []
    for match in MONEY_PATTERN.finditer(text):
        number, unit = (match.group(1), match.group(2)) if match.group(1) else (match.group(3), match.group(4))
        scale = _scale(unit)
        figures.append(Figure(text=match.group(0).strip(), value=_to_float(number) * scale, rounded=scale > 1))
    for match in PERCENT_PATTERN.finditer(text):
        figures.append(Figure(text=match.group(0), value=float(match.group(1)), percent=True))
    return figures


def _numbers_in(value: Any) -> Iterable[float]:
    """Every number inside a tool result, argument or engine fact."""
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, (int, float)):
        yield float(value)
    elif isinstance(value, str):
        for figure in extract_figures(value):
            yield figure.value
        for match in NUMBER_PATTERN.finditer(value):
            try:
                yield _to_float(match.group(0))
            except ValueError:
                continue
    elif isinstance(value, dict):
        for item in value.values():
            yield from _numbers_in(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _numbers_in(item)


def _matches(figure: Figure, known: Iterable[float]) -> bool:
    for number in known:
        candidates = [number]
        if figure.percent and abs(number) <= 1:
            candidates.append(number * 100)  # 0.18 stated as 18%
        for candidate in candidates:
            tolerance = 0.02 * abs(candidate) if figure.rounded else max(0.011, 0.0005 * abs(candidate))
            if figure.percent:
                tolerance = max(tolerance, 0.051)  # 12.34% written as 12.3%
            if abs(abs(figure.value) - abs(candidate)) <= tolerance:
                return True
            # Whole-rupee rounding of a paise amount, e.g. ₹4,050 for 4,049.60.
            if not figure.percent and figure.value == round(figure.value) and abs(figure.value - candidate) < 1:
                return True
    return False


def engine_headline(intent: str | None, facts: dict[str, Any]) -> list[str]:
    headlines = []
    for section, key in ENGINE_HEADLINES.get(intent or "", []):
        value = (facts.get(section) or {}).get(key) if isinstance(facts.get(section), dict) else None
        if isinstance(value, str) and value:
            headlines.append(value)
    return headlines


def verify_answer(
    answer_text: str,
    question: str,
    tool_calls: list[dict[str, Any]],
    engine_intent: str | None,
    engine_facts: dict[str, Any],
    engine_text: str | None = None,
    sources: Iterable[dict[str, Any]] = (),
) -> Verification:
    figures = extract_figures(answer_text)
    if not figures:
        return Verification(status="unchecked", note="The answer states no amounts to check.")

    known: list[float] = []
    for call in tool_calls:
        known.extend(_numbers_in(call.get("result")))
        known.extend(_numbers_in(call.get("arguments")))
    known.extend(_numbers_in(engine_facts))
    known.extend(_numbers_in(question))
    if engine_text:
        known.extend(_numbers_in(engine_text))
    # Figures quoted from the knowledge base trace to a cited source.
    for source in sources:
        known.extend(_numbers_in(source.get("snippet")))

    unmatched = [f.text for f in figures if not _matches(f, known)]
    result = Verification(
        status="verified",
        figures_checked=len(figures),
        figures_matched=len(figures) - len(unmatched),
        unmatched=unmatched[:6],
    )

    headlines = engine_headline(engine_intent, engine_facts)
    ledger_tools = [c for c in tool_calls if c.get("name") not in CALCULATOR_TOOLS]
    if headlines and ledger_tools:
        stated = [f for f in figures if not f.percent]
        result.engine_figure = headlines[0]
        result.engine_agrees = any(
            _matches(figure, [next(iter(_numbers_in(headline)), float("nan"))])
            for headline in headlines
            for figure in stated
        )

    if unmatched:
        result.status = "mismatch"
        result.note = "Some figures could not be traced to a calculation: " + ", ".join(unmatched[:3]) + "."
    elif result.engine_agrees is False:
        result.status = "mismatch"
        result.note = (
            f"FinSight's engine calculated {result.engine_figure} for this question separately, and the "
            "answer does not state it. The answer may cover a different period or category."
        )
    elif result.engine_agrees:
        result.note = (
            f"All {len(figures)} figures trace to calculations, and FinSight's engine independently got "
            f"{result.engine_figure}."
        )
    else:
        result.note = f"All {len(figures)} figures trace to FinSight's calculators and your records."
    return result
