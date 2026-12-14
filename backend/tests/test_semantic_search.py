from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.config import settings
from app.models import EmbeddingCache
from app.services import embeddings
from app.services.knowledge import retrieve_knowledge
from app.services.search import BM25, tokenize
from tests.conftest import create_transaction, signup

# A tiny stand-in for a real embedding model: each text maps onto three
# "concepts", so "coffee" is close to "Third Wave Coffee Roasters" and "Blue
# Tokai" even though Blue Tokai shares no word with the query.
CONCEPTS = {
    "cafe": ["coffee", "cafe", "blue tokai", "third wave", "starbucks", "latte"],
    "ride": ["uber", "ola", "rapido", "ride", "cab", "taxi"],
    "grocery": ["bigbasket", "grocer", "blinkit", "zepto", "vegetable"],
}


def _fake_vector(text: str) -> list[float]:
    lowered = text.lower()
    vector = [
        1.0 if any(word in lowered for word in words) else 0.0 for words in CONCEPTS.values()
    ]
    return [*vector, 0.0 if any(vector) else 1.0]  # last slot: "about something else"


@pytest.fixture()
def fake_hosted_embeddings(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    calls: list[int] = []

    def fake_embed(texts: list[str]) -> list[list[float]]:
        calls.append(len(texts))
        return [_fake_vector(text) for text in texts]

    monkeypatch.setattr(settings, "embedding_api_key", "test-key")
    monkeypatch.setattr(settings, "embedding_provider", "auto")
    monkeypatch.setattr(embeddings, "_hosted_embed", fake_embed)
    return calls


def test_tokenize_stems_plurals_and_drops_stopwords() -> None:
    assert tokenize("How much did I spend on groceries and rides?") == ["grocery", "ride"]


def test_bm25_ranks_the_matching_document_first() -> None:
    scores = BM25(["Uber ride to office", "BigBasket weekly groceries", "Rent for May"]).scores(
        "grocery order"
    )
    assert scores.index(max(scores)) == 1
    assert scores[0] == 0 and scores[2] == 0


def test_knowledge_retrieval_without_a_model_uses_bm25(db) -> None:
    assert embeddings.embedding_backend() == "none"
    hits = retrieve_knowledge(db, "Someone called me about a digital arrest")
    assert hits and hits[0].title == "Common financial scams in India"
    assert retrieve_knowledge(db, "What is the capital of France") == []


def test_knowledge_retrieval_finds_tax_and_investing_articles(db) -> None:
    assert retrieve_knowledge(db, "tax on 15 lakh salary in the new regime")[0].title.startswith(
        "Income tax regimes"
    )
    assert retrieve_knowledge(db, "Should I start a SIP?")[0].title == "Mutual funds and SIPs"


def _seed_ledger(client: TestClient) -> None:
    create_transaction(client, merchant="Third Wave Coffee Roasters", amount="320.00")
    create_transaction(client, merchant="Blue Tokai", amount="280.00")
    create_transaction(client, merchant="Uber", slug="transport", amount="450.00")
    create_transaction(client, merchant="Uber", slug="transport", amount="150.00")
    create_transaction(client, merchant="BigBasket", slug="groceries", amount="1200.00")


def test_smart_search_by_keyword_sums_every_match(client: TestClient) -> None:
    signup(client)
    _seed_ledger(client)
    response = client.get("/api/transactions/smart-search", params={"q": "uber rides"})
    assert response.status_code == 200
    body = response.json()
    assert body["method"] == "BM25 keyword search"
    assert body["total_matches"] == 2
    assert body["expense_total"] == 600.0
    assert body["matched_merchants"] == ["Uber"]
    assert {hit["matched_by"] for hit in body["hits"]} == {"keywords"}


def test_smart_search_never_returns_another_users_rows(client: TestClient) -> None:
    signup(client)
    _seed_ledger(client)
    client.post("/api/auth/logout")
    signup(client, email="bob@example.com", name="Bob")
    body = client.get("/api/transactions/smart-search", params={"q": "uber"}).json()
    assert body["total_matches"] == 0
    assert body["hits"] == []


def test_smart_search_by_meaning_with_an_embedding_model(
    client: TestClient, db, fake_hosted_embeddings: list[int]
) -> None:
    signup(client)
    _seed_ledger(client)
    body = client.get("/api/transactions/smart-search", params={"q": "coffee"}).json()
    assert body["method"].startswith("dense (hosted:")
    merchants = {hit["merchant"]: hit["matched_by"] for hit in body["hits"]}
    # "Blue Tokai" shares no word with "coffee" and is found by meaning only.
    assert merchants == {
        "Third Wave Coffee Roasters": "meaning and keywords",
        "Blue Tokai": "meaning",
    }
    assert body["expense_total"] == 600.0

    cached = db.scalar(select(func.count()).select_from(EmbeddingCache))
    assert cached == 5  # the query plus four distinct merchant labels
    first_calls = len(fake_hosted_embeddings)
    client.get("/api/transactions/smart-search", params={"q": "coffee"})
    assert len(fake_hosted_embeddings) == first_calls  # everything came from the cache


def test_provider_failure_falls_back_to_keywords(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    signup(client)
    _seed_ledger(client)

    def broken(texts: list[str]) -> list[list[float]]:
        raise RuntimeError("quota exceeded")

    monkeypatch.setattr(settings, "embedding_api_key", "test-key")
    monkeypatch.setattr(embeddings, "_hosted_embed", broken)
    body = client.get("/api/transactions/smart-search", params={"q": "uber"}).json()
    assert body["method"] == "BM25 keyword search"
    assert body["total_matches"] == 2


def test_knowledge_retrieval_uses_dense_similarity_when_available(
    db, fake_hosted_embeddings: list[int]
) -> None:
    # With the fake model, "latte" matches nothing in the knowledge base by
    # meaning, so nothing should be returned even though BM25 is not used.
    assert retrieve_knowledge(db, "latte") == []
    assert fake_hosted_embeddings, "the dense model should have been called"
