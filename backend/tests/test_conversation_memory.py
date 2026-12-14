from __future__ import annotations

from datetime import date

from fastapi.testclient import TestClient

from app.services.agents.llm import LLMReply
from app.services.agents.memory import is_follow_up, resolve_follow_up
from app.services.finance import add_months
from app.services.ledger import category_map
from tests.conftest import create_transaction, signup
from tests.test_agents import ScriptedModel, hosted_model  # noqa: F401  (fixture)

FOOD = "How much did I spend on Food & Dining this month?"


def test_follow_up_detection() -> None:
    assert is_follow_up("and last month?", standalone=False)
    assert is_follow_up("What about groceries?", standalone=False)
    assert is_follow_up("Is that a scam?", standalone=True)  # points back with "that"
    assert not is_follow_up("How much tax on 15 lakh?", standalone=True)
    assert not is_follow_up("Which of my budgets are at risk of going over?", standalone=True)


def test_follow_up_rewrites_period_and_category(db) -> None:
    categories = list(category_map(db).values())
    assert resolve_follow_up("and last month?", FOOD, categories) == (
        "How much did I spend on Food & Dining last month?"
    )
    rewritten = resolve_follow_up("What about groceries?", FOOD, categories)
    assert "Food & Dining" not in rewritten and "groceries" in rewritten.lower()
    assert resolve_follow_up("and last month?", None, categories) == "and last month?"


def test_follow_up_is_answered_from_the_transcript_without_a_model(client: TestClient) -> None:
    signup(client)
    last_month = add_months(date.today().replace(day=1), -1)
    create_transaction(client, merchant="Swiggy", amount="400.00")
    create_transaction(client, merchant="Zomato", amount="700.00", occurred_on=last_month.isoformat())

    first = client.post("/api/ai/chat", json={"message": FOOD}).json()
    assert "₹400.00" in first["answer"]
    follow = client.post(
        "/api/ai/chat", json={"message": "and last month?", "session_id": first["session_id"]}
    ).json()
    assert "₹700.00" in follow["answer"]
    assert follow["agent"]["resolved_question"] == "How much did I spend on Food & Dining last month?"
    assert follow["agent"]["memory_turns"] == 1
    assert follow["agent"]["specialist"] == "spending"
    assert follow["agent"]["route_method"] == "conversation"


def test_a_new_conversation_has_no_memory(client: TestClient) -> None:
    signup(client)
    client.post("/api/ai/chat", json={"message": FOOD})
    fresh = client.post("/api/ai/chat", json={"message": "and last month?"}).json()
    assert fresh["agent"]["memory_turns"] == 0
    assert fresh["agent"]["resolved_question"] is None


def test_the_model_receives_the_transcript(client: TestClient, hosted_model) -> None:  # noqa: F811
    signup(client)
    model: ScriptedModel = hosted_model([
        LLMReply(content="You spent ₹0.00 on Food & Dining this month."),
        LLMReply(content="Last month you spent ₹0.00 too."),
    ])
    first = client.post("/api/ai/chat", json={"message": FOOD}).json()
    client.post("/api/ai/chat", json={"message": "and last month?", "session_id": first["session_id"]})

    sent = model.requests[-1]["messages"]
    roles = [m["role"] for m in sent]
    assert roles == ["system", "user", "assistant", "user"]
    assert sent[1]["content"] == FOOD
    assert sent[2]["content"].startswith("You spent ₹0.00")
    assert sent[3]["content"] == "and last month?"
    # The follow-up kept its specialist without spending a routing call.
    assert len(model.requests) == 2


def test_memory_is_limited_to_recent_turns(client: TestClient, hosted_model, monkeypatch) -> None:  # noqa: F811
    from app.core.config import settings

    monkeypatch.setattr(settings, "ai_memory_turns", 2)
    signup(client)
    model = hosted_model([LLMReply(content=f"Answer {i}.") for i in range(4)])
    session_id = None
    for i in range(4):
        body = client.post(
            "/api/ai/chat", json={"message": f"How much did I spend on food in turn {i}?", "session_id": session_id}
        ).json()
        session_id = body["session_id"]
    sent = model.requests[-1]["messages"]
    assert len(sent) == 1 + 2 * 2 + 1  # system, two remembered pairs, the new question
    assert body["agent"]["memory_turns"] == 2


def test_follow_up_replaces_the_loan_term_and_rate(db) -> None:
    categories = list(category_map(db).values())
    emi = "What is the EMI on a 10 lakh loan at 9% for 5 years?"
    assert resolve_follow_up("And for 3 years?", emi, categories) == (
        "What is the EMI on a 10 lakh loan at 9% for 3 years?"
    )
    assert resolve_follow_up("what about at 8%?", emi, categories) == (
        "What is the EMI on a 10 lakh loan for 5 years at 8%?"
    )
