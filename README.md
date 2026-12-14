# Feature: semantic search and a larger finance knowledge base

This branch holds only the code for the smart search feature of [FinSight AI](https://github.com/Sanskar1724/FinSight_AI). It reached `main` through [PR #3](https://github.com/Sanskar1724/FinSight_AI/pull/3) and [PR #7](https://github.com/Sanskar1724/FinSight_AI/pull/7). The full app lives on `main`, and the files here are the versions on `main`.

## What it does

- **Smart search over transactions:** search by meaning, so "coffee and snacks" also finds Third Wave Coffee. Each result says whether it matched by keywords or by meaning, with totals for money in and out.
- **Three search methods, best available first:** a free hosted embeddings API (Gemini `gemini-embedding-001`) when `EMBEDDING_API_KEY` is set, then a small local model (`BAAI/bge-small-en-v1.5` via fastembed) if installed, then BM25 keyword search. Our Part 1 benchmark (FiQA) showed embeddings beat keyword search by a wide margin; bge-m3 itself is too big for Render's free 512 MB plan.
- **Embedding cache:** embeddings are stored in the database so each text is embedded once.
- **Bigger knowledge base:** more articles on Indian tax, SIPs, loans, credit scores, insurance and scams for the assistant to cite.

## Files

| Area | File |
| --- | --- |
| Embeddings and cache | `backend/app/services/embeddings.py`, `backend/alembic/versions/f1c6d8a3e5b7_add_embedding_cache.py`, `backend/app/models.py` |
| Search | `backend/app/services/search.py`, `backend/app/services/knowledge.py` |
| API | `backend/app/api/routes/transactions.py` (`GET /api/transactions/smart-search?q=`), `backend/app/schemas.py`, `backend/app/core/config.py` |
| Knowledge base | `backend/app/seed_data.py` |
| Settings | `backend/.env.example`, `render.yaml` |
| UI | `frontend/src/components/smart-search-panel.tsx`, `frontend/src/pages/transactions.tsx`, `frontend/src/lib/types.ts` |
| Tests | `backend/tests/test_semantic_search.py` |
| Docs | `docs/API.md`, `docs/ARCHITECTURE.md`, `docs/DEPLOYMENT.md` |

## Settings

`EMBEDDING_PROVIDER` (`auto`, `hosted`, `local` or `none`), `EMBEDDING_API_KEY`, `EMBEDDING_MODEL`, `EMBEDDING_DIMENSIONS`. Without a key, search falls back to BM25 and still works.

These files need the rest of the app to run, so use `main` for that.
