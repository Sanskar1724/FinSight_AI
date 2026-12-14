# Feature: conversation memory for the assistant

This branch holds only the code for the assistant's conversation memory in [FinSight AI](https://github.com/Sanskar1724/FinSight_AI). It reached `main` through [PR #5](https://github.com/Sanskar1724/FinSight_AI/pull/5) and [PR #7](https://github.com/Sanskar1724/FinSight_AI/pull/7). The full app lives on `main`, and the files here are the versions on `main`.

## What it does

- **Plain transcript memory:** the last few question-and-answer pairs (`AI_MEMORY_TURNS`, default 6) go back to the model on every turn. Our Part 2 benchmark (ConvFinQA, E5) found the plain transcript beat a structured ledger and no memory (64.4% against 58.6% and 53.7%).
- **Follow-ups without a model:** a short follow-up such as "and last month?", "what about groceries?" or "and for 3 years?" is rewritten into a full question from the previous one, replacing only the period, category, loan term or rate it changes.
- **Stays with the same specialist:** a follow-up goes to the specialist that answered before.

## Files

| Area | File |
| --- | --- |
| Memory | `backend/app/services/agents/memory.py` |
| Agent | `backend/app/services/agents/orchestrator.py` |
| API | `backend/app/api/routes/ai.py`, `backend/app/schemas.py`, `backend/app/core/config.py` |
| UI | `frontend/src/pages/assistant.tsx`, `frontend/src/lib/types.ts` |
| Tests | `backend/tests/test_conversation_memory.py` |
| Docs | `docs/ARCHITECTURE.md` |

These files need the rest of the app to run, so use `main` for that.
