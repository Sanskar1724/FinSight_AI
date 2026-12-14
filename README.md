# Feature: multi-agent assistant with specialist agents and finance tools

This branch holds only the code for the multi-agent assistant of [FinSight AI](https://github.com/Sanskar1724/FinSight_AI). It reached `main` through [PR #4](https://github.com/Sanskar1724/FinSight_AI/pull/4) and [PR #7](https://github.com/Sanskar1724/FinSight_AI/pull/7). The full app lives on `main`, and the files here are the versions on `main`.

## What it does

- **Router in front of 6 specialists:** spending analyst, budget and goals coach, investment guide, tax helper, scam shield and finance educator. Clear questions are routed by rules at no model cost; unclear ones are routed by the model. Our Part 2 benchmark (TAT-QA, E4) found this matches a single agent's accuracy with about 22% fewer tokens.
- **16 finance tools:** cash flow, category and merchant spending, top categories, budgets, goals, accounts, recurring payments, unusual charges, what-if cuts, an exact calculator, FY 2026-27 income tax (new and old regime), SIP and EMI calculators, scam check and knowledge search. Every figure comes from a tool, not the model's memory.
- **Free providers:** `AI_PROVIDER=gemini` or `groq` with a free key. Without a key, the on-server engine answers with the same tools.
- **Private mode:** a local model through Ollama (`LOCAL_AI_BASE_URL`), so nothing leaves the server.
- **Safety:** guarantees and specific stock or fund picks are refused, and a provider failure falls back to the engine.

## Files

| Area | File |
| --- | --- |
| Agents | `backend/app/services/agents/llm.py`, `specialists.py`, `tools.py`, `orchestrator.py`, `__init__.py` |
| API | `backend/app/api/routes/ai.py`, `backend/app/schemas.py`, `backend/app/services/ai_service.py`, `backend/app/core/config.py` |
| Storage | `backend/app/models.py`, `backend/alembic/versions/a2d4f6b8c0e1_add_ai_message_meta.py` |
| Embeddings hook | `backend/app/services/embeddings.py` |
| UI | `frontend/src/pages/assistant.tsx`, `frontend/src/lib/types.ts` |
| Tests | `backend/tests/test_agents.py` |
| Docs and settings | `docs/API.md`, `docs/ARCHITECTURE.md`, `docs/DEPLOYMENT.md`, `backend/.env.example`, `render.yaml` |

## Settings

`AI_PROVIDER` (`deterministic`, `gemini`, `groq`, `openai` or `compatible`), `AI_API_KEY`, `AI_MODEL`, `LOCAL_AI_BASE_URL`, `LOCAL_AI_MODEL`, `AGENT_MAX_STEPS`.

These files need the rest of the app to run, so use `main` for that.
