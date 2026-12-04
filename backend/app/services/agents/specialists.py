"""The specialist agents and the router that picks one for each question.

Our Part 2 benchmark (TAT-QA, E4) found that a router in front of specialist
agents matched a single agent's accuracy while using about 22% fewer tokens,
because each specialist sees only the few tools it needs. The router is
rules first: a question that clearly belongs to one specialist costs no model
call at all. Only unclear questions are sent to the model to classify.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from app.services.agents.llm import ProviderConfig, Usage, chat


@dataclass(frozen=True)
class Specialist:
    id: str
    label: str
    description: str
    tools: tuple[str, ...]
    instructions: str


SPECIALISTS: dict[str, Specialist] = {
    s.id: s
    for s in [
        Specialist(
            "spending",
            "Spending analyst",
            "Where your money went: categories, merchants, cash flow, subscriptions and unusual charges.",
            ("get_cash_flow", "get_category_spending", "get_top_categories", "search_my_transactions",
             "get_recurring_payments", "get_unusual_transactions", "get_accounts", "calculate"),
            "You analyse the user's recorded spending and income. Use search_my_transactions for merchants "
            "or things (coffee, cabs, Netflix) and get_category_spending for named categories. Compare with "
            "the previous period when it helps.",
        ),
        Specialist(
            "budgets",
            "Budget and goals coach",
            "Budgets at risk, savings goals, and what-if cuts to reach them.",
            ("get_budgets", "get_goals", "simulate_category_cut", "get_cash_flow",
             "get_category_spending", "calculate", "search_knowledge"),
            "You coach the user on budgets and savings goals. Say which budgets are over or projected to go "
            "over, how far each goal is, and one realistic change, using simulate_category_cut for what-ifs.",
        ),
        Specialist(
            "investments",
            "Investment guide",
            "SIPs, mutual funds, loans and EMIs, net worth and long-term planning (education, not advice).",
            ("sip_calculator", "loan_emi", "get_accounts", "get_goals", "get_cash_flow",
             "calculate", "search_knowledge"),
            "You explain investing and borrowing with calculators. Never recommend a specific stock or fund, "
            "never promise returns, and state the return you assumed. Suggest a SEBI-registered adviser for "
            "personal advice.",
        ),
        Specialist(
            "tax",
            "Tax helper",
            "Indian income tax: new versus old regime, deductions and monthly tax.",
            ("estimate_income_tax", "get_cash_flow", "search_my_transactions", "calculate", "search_knowledge"),
            "You estimate Indian income tax with estimate_income_tax and compare both regimes. If the user "
            "gives no income, ask for it or offer to use recorded income from get_cash_flow over the last 12 "
            "months. Say it is an estimate, not filing advice.",
        ),
        Specialist(
            "scams",
            "Scam shield",
            "Checks suspicious calls, messages and links, and explains what to do after a fraud.",
            ("check_scam_message", "search_knowledge", "get_unusual_transactions", "search_my_transactions"),
            "You protect the user from fraud. Run check_scam_message on any message, call or offer they "
            "describe, explain the red flags plainly, and give the 1930 helpline and cybercrime.gov.in when "
            "money may be lost. Be direct when something is a scam.",
        ),
        Specialist(
            "general",
            "Finance educator",
            "General money questions, definitions and how FinSight works.",
            ("search_knowledge", "calculate", "get_cash_flow"),
            "You answer general personal-finance questions from the knowledge base in simple language.",
        ),
    ]
}

ROUTE_RULES: list[tuple[str, str]] = [
    ("scams", r"scam|fraud|phish|otp|digital arrest|suspicious (call|message|link|sms)|kyc (update|expired)"
              r"|lottery|anydesk|cyber ?crime|\b1930\b|fake|hacked|someone (called|messaged)"),
    ("tax", r"\btax|itr\b|80c|80d|regime|tds|hra|deduction|form 16"),
    ("investments", r"\bsip\b|mutual fund|invest|\bemi\b|loan|interest rate|retire|corpus|index fund|elss"
                    r"|stock|equity|ppf|\bfd\b|fixed deposit|net worth|compound"),
    ("budgets", r"budget|goal|on track|save (more|for)|saving for|cut .* by|what if|reduce|overspend|limit"),
    ("spending", r"spen[dt]|expense|cash ?flow|income|salary|merchant|subscription|recurring|unusual"
                 r"|where (is|does|did) my money|categor|transaction|paid|bought|swiggy|zomato|uber|amazon"
                 r"|balance|account|credit card"),
]


def route_by_rules(question: str) -> tuple[str | None, list[str]]:
    """Return a confident specialist id, or None with the candidate ids."""
    text = question.lower()
    matches = [sid for sid, pattern in ROUTE_RULES if re.search(pattern, text)]
    if len(matches) == 1:
        return matches[0], matches
    if len(matches) > 1:
        # Safety first: anything that smells like fraud goes to the scam shield.
        if "scams" in matches:
            return "scams", matches
        # "Spending" words (salary, income, account) are generic; a more
        # specific domain alongside them wins.
        specific = [sid for sid in matches if sid != "spending"]
        if len(specific) == 1:
            return specific[0], matches
        return None, matches
    return None, []


def route_with_model(
    provider: ProviderConfig, question: str, context_hint: str, usage: Usage
) -> str | None:
    menu = "\n".join(f"- {s.id}: {s.description}" for s in SPECIALISTS.values())
    reply = chat(
        provider,
        [
            {
                "role": "system",
                "content": "Pick the one specialist best suited to answer the user's message. Reply with JSON "
                '{"specialist": "<id>"} only.\n' + menu,
            },
            {"role": "user", "content": (context_hint + "\n\n" if context_hint else "") + question},
        ],
        max_tokens=40,
        temperature=0.0,
        usage=usage,
        json_mode=True,
    )
    match = re.search(r'"specialist"\s*:\s*"([a-z]+)"', reply.content) or re.search(
        r"\b(" + "|".join(SPECIALISTS) + r")\b", reply.content
    )
    if match and match.group(1) in SPECIALISTS:
        return match.group(1)
    try:
        choice = json.loads(reply.content).get("specialist")
    except (ValueError, AttributeError):
        return None
    return choice if choice in SPECIALISTS else None
