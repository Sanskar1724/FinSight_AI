"""Conversation memory: the recent chat transcript, fed back on every turn.

Our Part 2 benchmark (ConvFinQA, E5) compared no memory, a structured
ledger of past answers and the plain transcript. The plain transcript scored
best (64.4% against 58.6% and 53.7%), and it doubled accuracy on full
conversations, so the app keeps it simple: the last few turns go to the model
as chat messages.

Without a model, the engine cannot read a transcript, so a short follow-up
such as "and last month?" is rewritten into a full question from the previous
one, replacing only the period or category the follow-up changes.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Sequence

from app.models import AiMessage
from app.services.ai_context import CATEGORY_ALIASES, detect_category

PERIOD_PATTERN = re.compile(
    r"\b(this|current|last|previous) (month|week|year)('s)?\b|\blast \d+ (days|months)\b"
    r"|\bpast (week|\d+ (days|months))\b|\byear to date\b|\bytd\b|\b(three|six) months\b",
    re.IGNORECASE,
)
FOLLOW_UP_PATTERN = re.compile(
    r"^(and|but|also|what about|how about|same for|same but|ok(ay)?|then|so)\b|^(in|for|during) (last|this|the)\b"
    r"|\b(it|that|those|this one|them|same)\b",
    re.IGNORECASE,
)
# Loan and SIP terms a follow-up can change ("and for 3 years?", "at 8%?").
TERM_PATTERNS = [
    re.compile(r"\b(for|over|in)?\s*\d+(?:\.\d+)?\s*(years?|yrs?|months?)\b", re.IGNORECASE),
    re.compile(r"\b(at|@)?\s*\d+(?:\.\d+)?\s*(%|percent|per cent)", re.IGNORECASE),
]
MAX_CONTENT_CHARS = 1500


@dataclass
class Memory:
    history: list[dict[str, str]] = field(default_factory=list)
    previous_question: str | None = None
    previous_specialist: str | None = None

    @property
    def empty(self) -> bool:
        return not self.history


def load_memory(messages: Sequence[AiMessage], max_turns: int) -> Memory:
    """The last ``max_turns`` question-and-answer pairs, oldest first."""
    memory = Memory()
    recent = [m for m in messages if m.role in {"user", "assistant"}][-max_turns * 2 :]
    for message in recent:
        content = message.content
        if len(content) > MAX_CONTENT_CHARS:
            content = content[:MAX_CONTENT_CHARS].rsplit(" ", 1)[0] + " ..."
        memory.history.append({"role": message.role, "content": content})
        if message.role == "user":
            memory.previous_question = message.content
        elif message.meta_json:
            try:
                meta: dict[str, Any] = json.loads(message.meta_json)
            except ValueError:
                continue
            memory.previous_specialist = meta.get("specialist") or memory.previous_specialist
    return memory


def is_follow_up(question: str, standalone: bool) -> bool:
    """A follow-up opens like one ("and ...", "what about ...") or points back
    ("that", "it"), or is a short question that cannot be answered alone."""
    words = re.findall(r"[a-z0-9']+", question.lower())
    if not words:
        return False
    if FOLLOW_UP_PATTERN.search(question.strip()):
        return True
    return len(words) <= 6 and not standalone


def _strip_category(text: str, category: Any) -> str:
    terms = [category.name] + [alias for alias, slug in CATEGORY_ALIASES.items() if slug == category.slug]
    for term in sorted(terms, key=len, reverse=True):
        text = re.sub(re.escape(term), "", text, flags=re.IGNORECASE)
    return text


def resolve_follow_up(
    question: str, previous_question: str | None, categories: list, standalone: bool = False
) -> str:
    """Rewrite a short follow-up into a standalone question for the engine."""
    if not previous_question or not is_follow_up(question, standalone):
        return question
    base = previous_question.rstrip(" ?.!")
    if PERIOD_PATTERN.search(question):
        base = PERIOD_PATTERN.sub("", base)
    for pattern in TERM_PATTERNS:
        if pattern.search(question):
            base = pattern.sub("", base)
    new_category = detect_category(question, categories)
    old_category = detect_category(previous_question, categories)
    if new_category is not None and old_category is not None and new_category.id != old_category.id:
        base = _strip_category(base, old_category)
    follow = re.sub(r"^(and|but|also|what about|how about|same for|same but|ok(ay)?|then|so)\b[,\s]*", "",
                    question.strip(), flags=re.IGNORECASE).rstrip(" ?.!")
    return re.sub(r"\s{2,}", " ", f"{base} {follow}?").strip()
