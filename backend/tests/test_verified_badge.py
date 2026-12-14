from __future__ import annotations

from fastapi.testclient import TestClient

from app.services.agents.llm import LLMReply
from app.services.agents.verify import extract_figures, verify_answer
from tests.conftest import create_transaction, signup
from tests.test_agents import _tool_call, hosted_model  # noqa: F401  (fixture)

SPEND_CALL = {
    "name": "get_category_spending",
    "arguments": {"category": "Food & Dining"},
    "ok": True,
    "result": {"category": "Food & Dining", "amount": 1000.0, "previous_period_amount": 800.0,
               "change_percent": 25.0, "transactions": 2},
}
ENGINE_FACTS = {"category": {"name": "Food & Dining", "amount": "₹1,000.00", "change": "+25.0%"}}


def test_extract_figures_reads_rupees_lakhs_and_percents() -> None:
    values = [(f.value, f.percent) for f in extract_figures("₹1,23,456.50, Rs 500, 1.5 lakh and 12.5%")]
    assert values == [(123456.5, False), (500.0, False), (150000.0, False), (12.5, True)]


def test_grounded_answer_that_agrees_with_the_engine_is_verified() -> None:
    result = verify_answer(
        "You spent ₹1,000.00 on Food & Dining, up 25% from ₹800.",
        "How much on food this month?", [SPEND_CALL], "category_spending", ENGINE_FACTS,
    )
    assert result.status == "verified"
    assert result.figures_checked == 3 and result.engine_agrees is True


def test_a_made_up_figure_is_a_mismatch() -> None:
    result = verify_answer(
        "You spent ₹1,000.00 on food, so about ₹12,000 a year.",
        "How much on food this month?", [SPEND_CALL], "category_spending", ENGINE_FACTS,
    )
    assert result.status == "mismatch"
    assert result.unmatched == ["₹12,000"]


def test_a_calculator_result_makes_the_yearly_figure_grounded() -> None:
    calc = {"name": "calculate", "arguments": {"expression": "1000*12"}, "ok": True,
            "result": {"expression": "1000*12", "result": 12000.0}}
    result = verify_answer(
        "You spent ₹1,000.00 on food, so about ₹12,000 a year.",
        "How much on food this month?", [SPEND_CALL, calc], "category_spending", ENGINE_FACTS,
    )
    assert result.status == "verified"


def test_engine_disagreement_is_a_mismatch() -> None:
    wrong_period = dict(SPEND_CALL, result={**SPEND_CALL["result"], "amount": 640.0})
    result = verify_answer(
        "You spent ₹640.00 on Food & Dining.", "How much on food this month?",
        [wrong_period], "category_spending", ENGINE_FACTS,
    )
    assert result.status == "mismatch"
    assert result.engine_agrees is False and result.engine_figure == "₹1,000.00"


def test_answer_without_figures_is_unchecked() -> None:
    result = verify_answer("An emergency fund comes first.", "What next?", [], "general", {})
    assert result.status == "unchecked"


def test_rounded_lakh_figures_are_allowed() -> None:
    tax = {"name": "estimate_income_tax", "arguments": {"annual_income": 1500000}, "ok": True,
           "result": {"new_regime": {"total_tax": 97500}}}
    result = verify_answer(
        "On ₹15 lakh you would pay about ₹0.98 lakh in the new regime.", "tax on 15 lakh", [tax], None, {},
    )
    assert result.status == "verified"


def test_badge_comes_back_from_the_api_for_engine_answers(client: TestClient) -> None:
    signup(client)
    create_transaction(client, merchant="Swiggy", amount="400.00")
    body = client.post(
        "/api/ai/chat", json={"message": "How much did I spend on Food & Dining this month?"}
    ).json()
    assert body["agent"]["verification"]["status"] == "verified"
    tax = client.post("/api/ai/chat", json={"message": "How much tax on 15 lakh?"}).json()
    assert tax["agent"]["verification"]["status"] == "verified"


def test_badge_flags_a_model_that_does_its_own_maths(client: TestClient, hosted_model) -> None:  # noqa: F811
    signup(client)
    create_transaction(client, merchant="Swiggy", amount="450.00")
    create_transaction(client, merchant="Zomato", amount="550.00")
    hosted_model([
        _tool_call("get_category_spending", '{"category": "Food & Dining"}'),
        LLMReply(content="You spent ₹1,000.00 on Food & Dining, which is ₹33.33 a day."),
    ])
    body = client.post(
        "/api/ai/chat", json={"message": "How much did I spend on Food & Dining this month?"}
    ).json()
    verification = body["agent"]["verification"]
    assert verification["status"] == "mismatch"
    assert verification["unmatched"] == ["₹33.33"]
    assert verification["engine_agrees"] is True


def test_badge_verifies_a_model_answer_that_matches(client: TestClient, hosted_model) -> None:  # noqa: F811
    signup(client)
    create_transaction(client, merchant="Swiggy", amount="450.00")
    create_transaction(client, merchant="Zomato", amount="550.00")
    hosted_model([
        _tool_call("get_category_spending", '{"category": "Food & Dining"}'),
        LLMReply(content="You spent ₹1,000.00 on Food & Dining this month across 2 orders."),
    ])
    body = client.post(
        "/api/ai/chat", json={"message": "How much did I spend on Food & Dining this month?"}
    ).json()
    assert body["agent"]["verification"]["status"] == "verified"
    assert body["agent"]["verification"]["engine_agrees"] is True


def test_figures_quoted_from_the_knowledge_base_are_grounded() -> None:
    source = {"title": "Mutual funds", "snippet": "ELSS has a three-year lock-in; LTCG is 12.5% above 1.25 lakh."}
    result = verify_answer(
        "Long-term gains are taxed at 12.5% above 1.25 lakh.", "What is ELSS?", [], None, {},
        sources=[source],
    )
    assert result.status == "verified"
