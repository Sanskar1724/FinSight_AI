# AI core release: fixes found while testing the assistant end to end

This branch brought the four stacked AI features (smart search, multi-agent assistant, conversation memory, verified badge) onto `main` in [PR #7](https://github.com/Sanskar1724/FinSight_AI/pull/7), and fixed what end-to-end testing found. It now holds only those fixes. The full app lives on `main`.

## Fixes

- **EMI and SIP answers without a model:** the investment guide runs the EMI and SIP calculators on the on-server engine, so "EMI on a 10 lakh loan at 9% for 5 years" gives ₹20,758 a month instead of general reading.
- **Loan follow-ups:** "and for 3 years?" or "what about at 8%?" replaces the old loan term or rate.
- **Fewer false badge warnings:** figures quoted from the knowledge base count as sourced, and tax, EMI and SIP answers are no longer compared with an unrelated ledger total.

## Files

| File | Change |
| --- | --- |
| `backend/app/services/agents/orchestrator.py` | EMI and SIP answers, sources passed to the badge |
| `backend/app/services/agents/memory.py` | Loan term and rate follow-ups |
| `backend/app/services/agents/verify.py` | Knowledge-base figures, calculator answers |
| `backend/tests/test_agents.py`, `test_conversation_memory.py`, `test_verified_badge.py` | 5 new tests |

All 188 backend tests pass, and the frontend lint, typecheck and build pass.
