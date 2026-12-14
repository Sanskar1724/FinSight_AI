from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.services.agents import orchestrator, specialists
from app.services.agents.llm import LLMReply, Usage, resolve_provider
from app.services.agents.orchestrator import parse_amount
from app.services.agents.specialists import route_by_rules
from app.services.agents.tools import (
    ToolContext,
    calculate,
    check_scam_signals,
    income_tax_for_regime,
    loan_emi,
    run_tool,
    sip_calculator,
    ToolError,
)
from tests.conftest import create_transaction, signup


# ---------- calculators ----------


@pytest.mark.parametrize(
    ("income", "expected"),
    [
        (1_200_000, 0),  # rebate up to 12 lakh taxable
        (1_275_000, 0),  # plus the 75,000 standard deduction
        (1_300_000, 26_000),  # marginal relief: tax capped at income above 12 lakh, plus cess
        (1_500_000, 97_500),
        (2_500_000, 319_800),  # 3,07,500 slab tax on 24.25 lakh + 4% cess
    ],
)
def test_new_regime_tax_for_salaried(income: int, expected: int) -> None:
    assert income_tax_for_regime(income, new_regime=True, salaried=True)["total_tax"] == expected


def test_old_regime_uses_80c_capped_at_one_and_a_half_lakh() -> None:
    result = income_tax_for_regime(
        1_000_000, new_regime=False, salaried=True, deduction_80c=200_000
    )
    assert result["taxable_income"] == 800_000
    assert result["total_tax"] == 75_400  # (12,500 + 60,000) * 1.04


def test_old_regime_rebate_up_to_five_lakh() -> None:
    assert income_tax_for_regime(550_000, new_regime=False, salaried=True)["total_tax"] == 0


def test_sip_and_emi_match_standard_calculators() -> None:
    sip = sip_calculator(None, {"monthly_amount": 5000, "years": 10, "annual_return_percent": 12})
    assert sip["future_value"] == 1_161_695
    assert sip["total_invested"] == 600_000
    needed = sip_calculator(None, {"target_amount": 1_161_695, "years": 10, "annual_return_percent": 12})
    assert needed["monthly_sip_needed"] == 5000
    emi = loan_emi(None, {"principal": 1_000_000, "annual_rate_percent": 10, "months": 120})
    assert emi["emi"] == 13_215


@pytest.mark.parametrize(
    ("expression", "expected"),
    [("45,000 * 12 - 30000", 510000.0), ("(1200 + 800) / 4", 500.0), ("18% * 50000", 9000.0),
     ("round(1000/3, 2)", 333.33)],
)
def test_calculator_does_exact_arithmetic(expression: str, expected: float) -> None:
    assert calculate(None, {"expression": expression})["result"] == expected


@pytest.mark.parametrize("expression", ["__import__('os').system('ls')", "2 ** 100000", "x + 1", "1/0"])
def test_calculator_refuses_code_and_bad_input(expression: str) -> None:
    with pytest.raises(ToolError):
        calculate(None, {"expression": expression})


def test_scam_signals() -> None:
    high = check_scam_signals(
        "This is CBI. Your parcel had drugs, you are under digital arrest. Install AnyDesk and pay now."
    )
    assert high["risk_level"] == "high"
    assert any("police" in flag or "CBI" in flag for flag in high["red_flags"])
    assert check_scam_signals("Lunch at 1pm tomorrow?")["risk_level"] == "low"


def test_parse_amount_understands_indian_units() -> None:
    assert parse_amount("tax on 15 lakh salary") == 1_500_000
    assert parse_amount("I earn ₹9,00,000 a year") == 900_000
    assert parse_amount("1.2 crore income") == 12_000_000
    assert parse_amount("what is 80C") is None


# ---------- routing ----------


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("How much tax will I pay on 15 lakh?", "tax"),
        ("Someone called saying I'm under digital arrest", "scams"),
        ("How much did I spend on food this month?", "spending"),
        ("Which budgets are at risk?", "budgets"),
        ("What will a 5000 SIP grow to?", "investments"),
        ("I got an OTP message about my tax refund", "scams"),  # fraud wins ties
    ],
)
def test_rule_router(question: str, expected: str) -> None:
    assert route_by_rules(question)[0] == expected


# ---------- deterministic agent through the API ----------


def test_tax_question_without_a_model_uses_the_tax_tool(client: TestClient) -> None:
    signup(client)
    body = client.post(
        "/api/ai/chat", json={"message": "How much tax on a 15 lakh salary?"}
    ).json()
    assert body["agent"]["specialist"] == "tax"
    assert body["provider"] == "deterministic"
    assert "₹97,500.00" in body["answer"]
    assert [call["name"] for call in body["agent"]["tool_calls"]] == ["estimate_income_tax"]
    assert body["evidence"][0]["id"] == "tax_1500000"


def test_scam_question_without_a_model_flags_the_scam(client: TestClient) -> None:
    signup(client)
    body = client.post(
        "/api/ai/chat",
        json={"message": "A caller from CBI says I am under digital arrest and must pay to clear my name"},
    ).json()
    assert body["agent"]["specialist"] == "scams"
    assert body["answer"].startswith("This looks like a scam")
    assert "1930" in body["answer"]
    assert any(s["title"] == "Common financial scams in India" for s in body["sources"])


def test_agent_details_are_stored_with_the_message(client: TestClient) -> None:
    signup(client)
    body = client.post("/api/ai/chat", json={"message": "How much tax on 15 lakh?"}).json()
    detail = client.get(f"/api/ai/sessions/{body['session_id']}").json()
    assert '"specialist":"tax"' in detail["messages"][-1]["meta_json"]


def test_status_lists_specialists(client: TestClient) -> None:
    signup(client)
    status = client.get("/api/ai/status").json()
    assert {s["id"] for s in status["specialists"]} >= {"spending", "budgets", "investments", "tax", "scams"}
    assert status["local_available"] is False


# ---------- tool-calling loop with a scripted model ----------


class ScriptedModel:
    """Plays back model replies and records what the app sent."""

    def __init__(self, replies: list[LLMReply]) -> None:
        self.replies = list(replies)
        self.requests: list[dict[str, Any]] = []

    def __call__(self, provider, messages, *, tools=None, usage: Usage | None = None, **kwargs) -> LLMReply:
        self.requests.append({"provider": provider, "messages": list(messages), "tools": tools})
        if usage is not None:
            usage.add({"prompt_tokens": 100, "completion_tokens": 20})
        return self.replies.pop(0)


def _tool_call(name: str, arguments: str, call_id: str = "call_1") -> LLMReply:
    call = {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}
    return LLMReply(content="", tool_calls=[call], raw_message={"role": "assistant", "content": None, "tool_calls": [call]})


@pytest.fixture()
def hosted_model(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "ai_provider", "gemini")
    monkeypatch.setattr(settings, "ai_api_key", "test-key")

    def install(replies: list[LLMReply]) -> ScriptedModel:
        model = ScriptedModel(replies)
        monkeypatch.setattr(orchestrator, "chat", model)
        monkeypatch.setattr(specialists, "chat", model)
        return model

    return install


def test_gemini_preset_defaults() -> None:
    provider = resolve_provider(False)
    assert provider is None  # no key in tests


def test_specialist_calls_tools_then_answers(client: TestClient, hosted_model) -> None:
    signup(client)
    create_transaction(client, merchant="Swiggy", amount="450.00")
    create_transaction(client, merchant="Zomato", amount="550.00")
    model = hosted_model([
        _tool_call("get_category_spending", '{"category": "Food & Dining"}'),
        LLMReply(content="You spent ₹1,000.00 on Food & Dining this month across 2 orders."),
    ])
    body = client.post("/api/ai/chat", json={"message": "How much did I spend on food this month?"}).json()

    assert body["provider"] == "gemini"
    assert body["model"] == "gemini-3.5-flash-lite"
    assert body["agent"]["specialist"] == "spending"
    assert body["agent"]["route_method"] == "rules"
    assert body["answer"].startswith("You spent ₹1,000.00")
    call = body["agent"]["tool_calls"][0]
    assert call["name"] == "get_category_spending"
    assert call["result"]["amount"] == 1000.0
    assert body["agent"]["tokens"] == 240 and body["agent"]["model_calls"] == 2
    # The specialist only sees its own tools.
    offered = {tool["function"]["name"] for tool in model.requests[0]["tools"]}
    assert "estimate_income_tax" not in offered and "search_my_transactions" in offered
    # The tool result went back to the model as a tool message.
    assert model.requests[1]["messages"][-1]["role"] == "tool"


def test_unclear_question_is_routed_by_the_model(client: TestClient, hosted_model) -> None:
    signup(client)
    model = hosted_model([
        LLMReply(content='{"specialist": "investments"}'),
        LLMReply(content="An emergency fund comes before investing."),
    ])
    body = client.post("/api/ai/chat", json={"message": "Should I do something with my bonus?"}).json()
    assert body["agent"]["specialist"] == "investments"
    assert body["agent"]["route_method"] == "model"
    assert len(model.requests) == 2


def test_tool_outside_the_specialists_set_is_refused(client: TestClient, hosted_model) -> None:
    signup(client)
    hosted_model([
        _tool_call("estimate_income_tax", '{"annual_income": 900000}'),
        LLMReply(content="I can only look at your spending here."),
    ])
    body = client.post("/api/ai/chat", json={"message": "How much did I spend this month?"}).json()
    assert body["agent"]["tool_calls"] == []


def test_forbidden_claim_falls_back_to_the_engine(client: TestClient, hosted_model) -> None:
    signup(client)
    hosted_model([LLMReply(content="This fund gives guaranteed returns of 20%.")])
    body = client.post(
        "/api/ai/chat", json={"message": "What will a 5000 SIP grow to in 10 years?"}
    ).json()
    assert body["provider_fallback"] is True
    assert body["provider"] == "deterministic"
    assert "guaranteed" not in body["answer"].lower()


def test_private_mode_never_calls_the_hosted_model(client: TestClient, hosted_model) -> None:
    signup(client)
    model = hosted_model([LLMReply(content="should not be used")])
    body = client.post(
        "/api/ai/chat", json={"message": "How much tax on 15 lakh?", "privacy_mode": True}
    ).json()
    assert model.requests == []
    assert body["provider"] == "deterministic"
    assert body["agent"]["privacy_mode"] is True
    assert any("Private mode" in line for line in body["limitations"])


def test_private_mode_uses_the_local_model(
    client: TestClient, hosted_model, monkeypatch: pytest.MonkeyPatch
) -> None:
    signup(client)
    monkeypatch.setattr(settings, "local_ai_base_url", "http://localhost:11434/v1")
    model = hosted_model([LLMReply(content="Local answer.")])
    body = client.post(
        "/api/ai/chat", json={"message": "How much did I spend this month?", "privacy_mode": True}
    ).json()
    assert body["provider"] == "local"
    assert model.requests[0]["provider"].local is True


def test_guarded_requests_never_reach_the_model(client: TestClient, hosted_model) -> None:
    signup(client)
    model = hosted_model([])
    body = client.post("/api/ai/chat", json={"message": "Which stock should I buy with my savings?"}).json()
    assert model.requests == []
    assert body["agent"]["route_method"] == "safety guard"


def test_tool_context_logs_errors_for_the_model(db) -> None:
    from app.models import User

    user = User(email="t@example.com", name="T", password_hash="x")
    db.add(user)
    db.flush()
    ctx = ToolContext(db=db, user=user, today=date(2026, 12, 4))
    result = run_tool(ctx, "get_category_spending", '{"category": "Spaceships"}')
    assert "Unknown category" in result["error"]
    assert ctx.calls[0].ok is False


def test_emi_question_without_a_model_uses_the_emi_tool(client: TestClient) -> None:
    signup(client)
    body = client.post(
        "/api/ai/chat", json={"message": "What is the EMI on a 10 lakh loan at 9% for 5 years?"}
    ).json()
    assert body["agent"]["specialist"] == "investments"
    assert "₹20,758.00" in body["answer"]
    assert [call["name"] for call in body["agent"]["tool_calls"]] == ["loan_emi"]
    assert body["agent"]["verification"]["status"] == "verified"


def test_sip_questions_without_a_model_use_the_sip_tool(client: TestClient) -> None:
    signup(client)
    grow = client.post(
        "/api/ai/chat", json={"message": "If I do a SIP of 5000 a month for 10 years what will I get?"}
    ).json()
    assert "₹11,61,695.00" in grow["answer"] and "12%" in grow["answer"]
    target = client.post(
        "/api/ai/chat", json={"message": "How much SIP do I need to reach 50 lakh in 15 years?"}
    ).json()
    assert "₹9,909.00" in target["answer"]
    assert target["agent"]["verification"]["status"] == "verified"


def test_tax_answer_is_not_compared_with_an_unrelated_ledger_figure(client: TestClient) -> None:
    signup(client)
    body = client.post(
        "/api/ai/chat", json={"message": "How much tax do I pay on 15 lakh salary under the new regime?"}
    ).json()
    assert body["agent"]["verification"]["status"] == "verified"
    assert body["agent"]["verification"]["engine_agrees"] is None


@pytest.mark.parametrize(
    "question",
    ["Which stock will double guaranteed?", "Best shares to buy now?", "Give me a fund with guaranteed returns"],
)
def test_stock_tips_and_guarantees_are_refused(client: TestClient, question: str) -> None:
    signup(client)
    body = client.post("/api/ai/chat", json={"message": question}).json()
    assert body["agent"]["route_method"] == "safety guard"
    assert body["answer"].startswith("I can't recommend a specific stock")
