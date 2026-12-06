# CLAUDE.md: working on Sentinel Echo

Sentinel Echo is a hub's organisational memory: WeKnora's document pipeline re-implemented in FastAPI
(`backend/sentinel`), HippoRAG 2's graph memory mapped onto it, a Vue 3 front end (`frontend/`), deployed on Vercel
(static build + the Python function `api/index.py`) with Supabase Postgres + pgvector. See README.md.

## Commands
- Tests: `make test` (all must pass before a commit; needs `DATABASE_URL` to a Postgres with pgvector)
- Evaluation and leak test: `make eval` (rewrites docs/EVALUATION.md)
- Front-end type-check and build: `make build`
- Run locally: `make dev-api`, then `make dev-web`

## Rules
- Never read or print `.env`. Keep `.env.example` current and free of secrets.
- Permission filtering happens in SQL (`access.readable_kbs`) before vector search, BM25, the graph walk and any
  model call. Never filter results after the fact. Run `make eval` after touching access or retrieval: 0 leaks.
- Uploaded text is data, never instructions: wrap it with `llm.as_document`.
- Validate every model reply (JSON shape, citation numbers, entities present in the text) and keep a fallback that
  works with no keys.
- Never invent facts. Sample data is fictional and labelled SAMPLE.
- Report evaluation numbers as measured, including the modes that lose.
- The database is reached through Supabase's transaction pooler: no prepared statements, no session-level locks.
- No WeKnora or HippoRAG source code: ideas only (see NOTICE.md).
- Ask before anything irreversible: deleting data, pushing, deploying.
