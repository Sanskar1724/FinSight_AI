"""Search over the knowledge base and the signed-in user's own transactions.

Lexical ranking is Okapi BM25. When a dense embedding model is available
(see ``app.services.embeddings``), it is used as well: knowledge chunks are
ranked by cosine similarity, and transactions are matched by meaning, so a
search for "coffee" also finds "Third Wave" or "Blue Tokai" rows.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import Category, Transaction
from app.services.embeddings import dot, embed_texts, embedding_model_name

TOKEN_PATTERN = re.compile(r"[a-z0-9][a-z0-9']*")
STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for", "from",
    "how", "i", "if", "in", "is", "it", "me", "my", "of", "on", "or", "should", "so",
    "that", "the", "their", "them", "this", "to", "was", "we", "what", "when", "where",
    "which", "who", "why", "will", "with", "you", "your", "much", "many", "did", "spend",
    "spent", "spending", "pay", "paid", "money", "all", "show", "find", "list",
}
MAX_TRANSACTIONS = 5000
MAX_DENSE_LABELS = 400


def _stem(token: str) -> str:
    """A light plural and -ing stemmer, enough for merchant and category words."""
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 4 and token.endswith(("sses", "xes", "zes", "ches", "shes")):
        return token[:-2]
    if len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
        return token[:-1]
    if len(token) > 5 and token.endswith("ing"):
        return token[:-3]
    return token


def tokenize(text: str) -> list[str]:
    return [_stem(token) for token in TOKEN_PATTERN.findall(text.lower()) if token not in STOPWORDS]


class BM25:
    """Okapi BM25 over a small in-memory corpus."""

    def __init__(self, documents: Sequence[str], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self.docs = [Counter(tokenize(document)) for document in documents]
        self.lengths = [sum(doc.values()) for doc in self.docs]
        self.avg_length = (sum(self.lengths) / len(self.lengths)) if self.lengths else 0.0
        frequency: Counter[str] = Counter()
        for doc in self.docs:
            frequency.update(doc.keys())
        total = len(self.docs)
        self.idf = {
            term: math.log(1 + (total - count + 0.5) / (count + 0.5))
            for term, count in frequency.items()
        }

    def scores(self, query: str) -> list[float]:
        terms = set(tokenize(query))
        results: list[float] = []
        for doc, length in zip(self.docs, self.lengths):
            score = 0.0
            for term in terms:
                count = doc.get(term)
                if not count:
                    continue
                denominator = count + self.k1 * (
                    1 - self.b + self.b * length / (self.avg_length or 1.0)
                )
                score += self.idf.get(term, 0.0) * count * (self.k1 + 1) / denominator
            results.append(score)
        return results


def dense_scores(db: Session, query: str, documents: Sequence[str]) -> list[float] | None:
    """Cosine similarity of the query to each document, or None without a model."""
    if embedding_model_name() is None or not documents:
        return None
    vectors = embed_texts(db, [query, *documents])
    if vectors is None:
        return None
    query_vector = vectors[0]
    return [dot(query_vector, vector) for vector in vectors[1:]]


def search_method() -> str:
    model = embedding_model_name()
    return f"dense ({model}) with BM25" if model else "BM25 keyword search"


# ---------- transactions ----------


@dataclass
class TransactionHit:
    id: int
    occurred_on: date
    merchant: str
    category: str
    type: str
    amount: Decimal
    notes: str | None
    score: float
    matched_by: str


@dataclass
class TransactionSearchResult:
    query: str
    method: str
    hits: list[TransactionHit] = field(default_factory=list)
    total_matches: int = 0
    expense_total: Decimal = Decimal("0.00")
    income_total: Decimal = Decimal("0.00")
    matched_merchants: list[str] = field(default_factory=list)


def _label(merchant: str, category: str) -> str:
    return f"{merchant} ({category})"


def search_transactions(
    db: Session,
    user_id: int,
    query: str,
    start: date | None = None,
    end: date | None = None,
    limit: int = 20,
) -> TransactionSearchResult:
    """Find the user's transactions that match a free-text query.

    Totals are summed over every match (not only the returned ``hits``), in
    code, so a caller never has to add amounts up itself.
    """
    statement = (
        select(Transaction, Category.name)
        .join(Category, Transaction.category_id == Category.id)
        .where(Transaction.user_id == user_id)
    )
    if start is not None:
        statement = statement.where(Transaction.occurred_on >= start)
    if end is not None:
        statement = statement.where(Transaction.occurred_on <= end)
    rows = db.execute(
        statement.order_by(Transaction.occurred_on.desc(), Transaction.id.desc()).limit(MAX_TRANSACTIONS)
    ).all()
    result = TransactionSearchResult(query=query, method=search_method())
    if not rows or not tokenize(query):
        return result

    texts = [
        " ".join(
            part
            for part in (txn.merchant, category, txn.notes or "", txn.payment_method or "")
            if part
        )
        for txn, category in rows
    ]
    lexical = BM25(texts).scores(query)

    # Dense matching runs on distinct merchant labels, which are far fewer than
    # transactions, so the embedding cost stays small.
    label_scores: dict[str, float] = {}
    labels: list[str] = []
    seen: set[str] = set()
    for txn, category in rows:
        label = _label(txn.merchant, category)
        if label not in seen:
            seen.add(label)
            labels.append(label)
    labels = labels[:MAX_DENSE_LABELS]
    dense = dense_scores(db, query, labels)
    if dense is not None:
        label_scores = dict(zip(labels, dense))
    else:
        result.method = "BM25 keyword search"

    threshold = settings.semantic_min_similarity
    scored: list[tuple[float, str, Transaction, str]] = []
    top_lexical = max(lexical) if lexical else 0.0
    for (txn, category), lexical_score in zip(rows, lexical):
        dense_score = label_scores.get(_label(txn.merchant, category), 0.0)
        lexical_norm = lexical_score / top_lexical if top_lexical else 0.0
        if dense_score >= threshold and lexical_score > 0:
            scored.append((max(dense_score, lexical_norm), "meaning and keywords", txn, category))
        elif dense_score >= threshold:
            scored.append((dense_score, "meaning", txn, category))
        elif lexical_score > 0:
            scored.append((lexical_norm, "keywords", txn, category))
    scored.sort(key=lambda item: (item[0], item[2].occurred_on), reverse=True)

    result.total_matches = len(scored)
    merchants: Counter[str] = Counter()
    for _, _, txn, _ in scored:
        amount = Decimal(str(txn.amount))
        if txn.type == "expense":
            result.expense_total += amount
        elif txn.type == "income":
            result.income_total += amount
        merchants[txn.merchant] += 1
    result.matched_merchants = [name for name, _ in merchants.most_common(8)]
    for score, how, txn, category in scored[:limit]:
        result.hits.append(
            TransactionHit(
                id=txn.id,
                occurred_on=txn.occurred_on,
                merchant=txn.merchant,
                category=category,
                type=txn.type,
                amount=Decimal(str(txn.amount)),
                notes=txn.notes,
                score=round(score, 4),
                matched_by=how,
            )
        )
    return result
