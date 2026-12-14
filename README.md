# Fix: refuse stock tips and tidy smart search results

This branch holds only the files of a small fix to [FinSight AI](https://github.com/Sanskar1724/FinSight_AI). It was merged into `main` in [PR #8](https://github.com/Sanskar1724/FinSight_AI/pull/8). The full app lives on `main`, and the files here are the versions that were merged.

## Fixes

- **Stock tips are refused:** "Which stock will double guaranteed?", "best shares to buy" and "a fund with guaranteed returns" now get the safety refusal instead of a request for more detail.
- **Smart search hint:** when smart search finds results but the plain list is empty, a one-line hint replaces the "No matching transactions" box.
- **Test isolation:** tests clear the per-user AI request counts, which leaked between tests.

## Files

| File | Change |
| --- | --- |
| `backend/app/services/ai_context.py` | Stock tip and guarantee rules in the safety guard |
| `backend/tests/test_agents.py` | 3 new tests |
| `backend/tests/conftest.py` | Clears AI request counts between tests |
| `frontend/src/pages/transactions.tsx` | Smart search hint |
