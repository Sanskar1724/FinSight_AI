# Feature: verified badge for assistant answers

This branch holds only the code for the verified badge in [FinSight AI](https://github.com/Sanskar1724/FinSight_AI). It reached `main` through [PR #6](https://github.com/Sanskar1724/FinSight_AI/pull/6) and [PR #7](https://github.com/Sanskar1724/FinSight_AI/pull/7). The full app lives on `main`, and the files here are the versions on `main`.

## What it does

Every assistant answer gets one of three badges:

- **Verified:** every rupee amount and percentage traces to a tool result, the question, the user's records or a cited knowledge-base source, and, for ledger questions, FinSight's engine independently got the same headline figure.
- **Mismatch:** a figure cannot be traced, or the engine disagrees. The answer still shows, with a note naming the figures.
- **Unchecked:** the answer states no amounts.

Our Part 1 benchmark (FinQA, E3) found that when two methods agree, the answer is right far more often (82.6% against 71.0%), which is why agreement drives the badge. Calculator answers (tax, EMI, SIP) are checked against their calculator, not against an unrelated ledger total.

## Files

| Area | File |
| --- | --- |
| Checks | `backend/app/services/agents/verify.py` |
| Agent | `backend/app/services/agents/orchestrator.py` |
| API | `backend/app/api/routes/ai.py`, `backend/app/schemas.py` |
| UI | `frontend/src/pages/assistant.tsx`, `frontend/src/lib/types.ts` |
| Tests | `backend/tests/test_verified_badge.py` |
| Docs | `docs/ARCHITECTURE.md` |

These files need the rest of the app to run, so use `main` for that.
