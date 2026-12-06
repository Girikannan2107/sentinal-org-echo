<p align="center"><img src="frontend/public/logo.svg" width="72" alt="Sentinel Echo logo" /></p>

<h1 align="center">Sentinel Echo</h1>

<p align="center">
An organisational memory for a college incubation hub.<br/>
<b>WeKnora's</b> document pipeline, re-implemented, with <b>HippoRAG 2's</b> graph memory mapped onto it.<br/>
Deployed on <b>Vercel</b> with <b>Supabase</b> Postgres + pgvector.
</p>

<p align="center"><img src="docs/images/chat.png" alt="Ask: a streamed answer with numbered citations and the passages behind them" width="100%" /></p>

> All documents, people and companies in this repository are **SAMPLE data**: fictional, written for testing.

## Contents

- [What it does](#what-it-does)
- [How it was built: WeKnora first, then HippoRAG 2](#how-it-was-built-weknora-first-then-hipporag-2)
- [Screenshots](#screenshots)
- [Architecture](#architecture)
- [Tech stack](#tech-stack)
- [Run it locally](#run-it-locally)
- [Deploy: Supabase + Vercel](#deploy-supabase--vercel)
- [Configuration](#configuration)
- [Evaluation](#evaluation)
- [Security and permissions](#security-and-permissions)
- [Project layout](#project-layout)
- [Limits and known gaps](#limits-and-known-gaps)
- [Credits](#credits)

## What it does

A hub collects decision records, mentor notes, pilot reports and policies from many startups. Sentinel Echo turns them into knowledge bases you can ask questions of, and it only ever searches what the person asking is allowed to read.

- **Knowledge bases** of documents or FAQ entries, each workspace-wide or restricted to members.
- **Upload** PDF, DOCX, PPTX, XLSX, CSV, Markdown, text, HTML, JSON and e-mail files, paste text, or import a public web page.
- **Ask** in a chat that streams its answer, cites numbered passages, and shows a timed trace of every pipeline stage. You can fork a conversation from any answer.
- **Retrieval Lab** runs one question through five retrievers side by side: vector, BM25, hybrid, graph and hybrid + graph.
- **Knowledge graph** explorer: the entities and facts extracted from each passage, synonym edges, and the passages behind them.
- **Task queue** with a per-document processing timeline (parse → chunk → embed → graph).
- **Chunk editing** with revisions; an edited chunk is re-embedded and its graph facts rebuilt.
- **Evaluation page**: recall, hit rate and MRR per mode, answer behaviour, and a permission leak test, run from the browser.
- **Admin:** users and roles, a tamper-evident audit log, model status, retrieval settings, and scoped API keys for `/api/v1/search`.
- **No keys needed to try it.** Without a chat model, embeddings or reranker, every feature falls back to a local method and says so on screen.

## How it was built: WeKnora first, then HippoRAG 2

**Step 1. Replicate WeKnora.** [WeKnora](https://github.com/Tencent/WeKnora) (Tencent, MIT) is a document-understanding and RAG framework. Its main ideas were rebuilt here in Python and Vue, without copying its code:

| WeKnora idea | Here |
|---|---|
| Knowledge bases (document and FAQ) with their own settings | `knowledge_bases.kind`, `settings` (chunk size, overlap, parent-child, graph on/off) |
| Multi-format parsing | `parsing.py`: PDF, DOCX, PPTX, XLSX/CSV → Markdown tables, HTML, JSON, EML |
| Chunker: 512 chars, 80 overlap, separator ladder, tables and code kept whole, heading paths, parent-child | `chunker.py` |
| Hybrid retrieval: vector + keyword, fused with RRF | `retrieval/core.py`: pgvector cosine, BM25 on Postgres full-text search, weighted RRF (k = 60, 0.7 / 0.3) |
| Chat pipeline as named stages | `pipeline.py`: `load_history → query_understand → chunk_search (+ entity_search) → fusion → chunk_rerank → chunk_merge → filter_top_k → chat_completion` |
| Optional reranker | `retrieval/rerank.py`: any Jina/Cohere-style `/rerank` endpoint |
| FAQ entries answered directly | FAQ chunks keep their answer; a close question match returns it with its source |
| Processing timeline and task queue | `documents.timeline`, the Task queue page |
| Conversation fork | `POST /api/sessions/{id}/fork` |

**Step 2. Map HippoRAG 2 onto it.** [HippoRAG 2](https://github.com/OSU-NLP-Group/HippoRAG) (OSU NLP, MIT) gives a RAG system a long-term memory: a graph of the facts in the corpus, walked with Personalized PageRank. Its parts became a sixth WeKnora stage, `entity_search`, and new graph tables:

| HippoRAG 2 idea | Here |
|---|---|
| OpenIE: entities and (subject, predicate, object) triples from each passage | `openie.py`: a chat model whose reply is validated (every entity must occur in the passage), or a rule-based extractor |
| Phrase nodes, passage nodes, context edges | `entities`, `chunks`, `entity_mentions` |
| Synonym edges between similar entities | `synonym_edges`: embedding similarity ≥ 0.8 |
| Query-to-triple linking, then recognition memory | Top 20 facts by similarity; a chat model filters irrelevant ones, otherwise the top 5 are kept |
| Seeds: entity weight = fact score ÷ passages it appears in; passage nodes get 0.05 × dense score | `retrieval/graph.py` |
| Personalized PageRank (damping 0.5) | Sparse SciPy matrix, cached per knowledge-base version |

`hybrid_graph`, the default mode, fuses WeKnora's hybrid list with HippoRAG's graph list (graph weight 0.5). The Retrieval Lab shows each list on its own.

**Step 3. Sentra's look.** The interface follows the Sentra layout and palette: a near-black top bar, a charcoal sidebar with section labels, warm grey pages, white cards, navy primary actions and amber highlights.

**Additions beyond both projects:** permission filtering inside every SQL query, a leak test, a hash-chained audit log, chunk revisions, scoped API keys, SSRF-safe URL import, the Retrieval Lab, and an evaluation page.

## Screenshots

| | |
|---|---|
| **Ask**: streamed answer, citations, per-retriever ranks<br/><img src="docs/images/chat.png" /> | **Pipeline trace**: every stage timed, facts linked to the query<br/><img src="docs/images/chat-trace.png" /> |
| **Retrieval Lab**: five retrievers, side by side<br/><img src="docs/images/retrieval-lab.png" /> | **Knowledge graph**: entities, facts, synonyms, passages<br/><img src="docs/images/knowledge-graph.png" /> |
| **Knowledge bases**: workspace and restricted<br/><img src="docs/images/knowledge-bases.png" /> | **Documents**: processing timeline and editable chunks<br/><img src="docs/images/document-timeline.png" /> |
| **Evaluation**: per mode, answers, leak test<br/><img src="docs/images/evaluation.png" /> | **Task queue**<br/><img src="docs/images/task-queue.png" /> |
| **Models & settings**<br/><img src="docs/images/settings.png" /> | **Audit log**: hash chain verified<br/><img src="docs/images/audit-log.png" /> |
| **Users and roles**<br/><img src="docs/images/users.png" /> | **API keys**<br/><img src="docs/images/api-keys.png" /> |
| **Sign in** with SAMPLE demo accounts<br/><img src="docs/images/login.png" /> | **Documents in a knowledge base**<br/><img src="docs/images/kb-documents.png" /> |

## Architecture

<img src="docs/images/architecture.png" alt="Architecture: Vue app on the Vercel CDN, a FastAPI Python function, Supabase Postgres with pgvector" width="100%" />

- **One deployment.** Vercel serves the built Vue app from its CDN, and `api/index.py` runs the FastAPI app as a Python function. `/api/*` is rewritten to the function, and every other path falls back to the single-page app.
- **One database.** Supabase Postgres holds everything: rows, vectors (`pgvector`), full-text indexes (`tsvector` + GIN) and the graph tables. There is no separate vector store, search engine or graph database.
- **No background workers.** Ingestion is resumable: each request does at most `INGEST_BUDGET_S` seconds of work (40 on Vercel) and leaves a row lease. While anything is processing, the web app calls `POST /api/jobs/tick`.
- **Pooler-safe.** Prepared statements are off and locks are transaction-scoped, so Supabase's transaction pooler (port 6543) works.

## Tech stack

| Layer | Choice |
|---|---|
| Frontend | Vue 3, Vue Router, TypeScript, Vite 6, `@lucide/vue` icons, plain CSS (Sentra palette) |
| API | Python 3.11+, FastAPI, Pydantic 2, server-sent events for chat |
| Retrieval | pgvector cosine, BM25 on Postgres FTS (k1 1.2, b 0.75), weighted RRF, SciPy sparse Personalized PageRank |
| Parsing | pypdf, python-docx, python-pptx, openpyxl, BeautifulSoup |
| Database | Supabase Postgres + `vector`; psycopg 3 with a small connection pool |
| Models (optional) | Any OpenAI-compatible chat and embeddings API; Jina/Cohere-style rerank |
| Hosting | Vercel (static build + Python function) |
| Tests | pytest (API and unit, on a real Postgres), Playwright for screenshots |

## Run it locally

You need Python 3.11+, Node 20+ and a Postgres with the `vector` extension. A Docker one-liner:

```bash
docker run -d --name soe-pg -e POSTGRES_PASSWORD=postgres -p 5432:5432 pgvector/pgvector:pg16
```

```bash
createdb -h 127.0.0.1 -U postgres soe_dev
```

```bash
cp .env.example .env
```

```bash
make install
```

Then start the API and the web app in two terminals (load `.env` into your shell first, for example with `set -a; . ./.env; set +a`):

```bash
make dev-api
```

```bash
make dev-web
```

Open http://localhost:5173. The schema and the SAMPLE data are created on the first request. Sign in with one of the demo accounts on the sign-in page: `admin`, `manager`, `mentor`, `founder`, `paykirana` or `guest`. Their password is `DEMO_PASSWORD`, which defaults to `sentinel2026`.

| Command | What it does |
|---|---|
| `make test` | 30 API and unit tests against a throw-away schema |
| `make eval` | Runs the SAMPLE evaluation and leak test and writes `docs/EVALUATION.md` |
| `make build` | Type-checks and builds the web app |

## Deploy: Supabase + Vercel

**1. Supabase**
1. Create a project at [supabase.com](https://supabase.com).
2. In **Database → Extensions**, enable **vector**.
3. In **Connect**, copy the **Transaction pooler** connection string (port `6543`) and put your database password into it.

You do not need to run any SQL: the app applies `backend/migrations/001_init.sql` on first start. See [`supabase/README.md`](supabase/README.md).

**2. Vercel**
1. Import this repository at [vercel.com/new](https://vercel.com/new). `vercel.json` already sets the build (`frontend/` → `frontend/dist`), the Python function and the rewrites, so leave *Framework preset* on **Other**.
2. Add the environment variables:

   | Name | Value |
   |---|---|
   | `DATABASE_URL` | the Supabase pooler URI |
   | `SESSION_SECRET` | a long random string: `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
   | `DEMO_PASSWORD` | a password for the SAMPLE accounts (do not leave the default on a public URL) |
   | optional | `LLM_*`, `EMBEDDING_*`, `RERANK_*` (see below) |

3. Deploy, then open the URL. The first request creates the schema and seeds the SAMPLE data, and the browser finishes processing the documents. Watch it on **Task queue**.

To start without demo data, set `AUTO_SEED_DEMO=false`. To hide the demo accounts on the sign-in page, set `SHOW_DEMO_LOGINS=false`.

## Configuration

Every setting is listed in [`.env.example`](.env.example).

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | none | Postgres (`POSTGRES_URL` is also read, as set by the Vercel–Supabase integration) |
| `SESSION_SECRET` | random in development | Signs session cookies; required in production |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | unset | Chat model for answers, query rewriting, OpenIE and fact recognition |
| `EMBEDDING_BASE_URL`, `EMBEDDING_API_KEY`, `EMBEDDING_MODEL`, `EMBEDDING_DIM` | unset → `hashing-v1:384` | Embeddings. Vectors are stored with the model's signature, so changing models never mixes spaces; reprocess the documents afterwards. |
| `RERANK_BASE_URL`, `RERANK_API_KEY`, `RERANK_MODEL` | unset | Reranker |
| `MAX_UPLOAD_MB` | 8 | Upload size limit |
| `INGEST_BUDGET_S` | 40 on Vercel | Seconds of ingestion per request |
| `URL_IMPORT_ALLOWLIST` | any public host | Restrict "Import link" to these hosts |

Retrieval numbers (top-k, RRF weights, PageRank damping, synonym threshold, graph weight) are edited on **Models & settings** and stored in the database.

## Evaluation

`make eval` runs 24 SAMPLE questions, each asked as a particular demo user. 20 have an answer in documents that user may read; 4 do not and should be declined. The latest run, with no model keys (local hashing embedder, rule-based OpenIE, extractive answers):

| Mode | Recall@5 | Hit@5 | MRR | Missed |
|---|---|---|---|---|
| Keyword (BM25) | **100.0** | **100** | **0.917** | none |
| Hybrid (WeKnora) | 95.0 | 95 | 0.897 | q11 |
| Hybrid + graph (default) | 87.5 | 90 | 0.850 | q07, q11 |
| Graph (HippoRAG 2) | 78.3 | 85 | 0.623 | q07, q11, h07 |
| Vector | 76.7 | 85 | 0.783 | q07, q11, h07 |

- Answered vs. declined correctly: **95.8%** of 24.
- Answers containing the expected key fact: **45%** of 20.
- Permission leak test: **0 leaks in 540 searches** (6 users × 29 documents × 5 modes).
- Full report: [docs/EVALUATION.md](docs/EVALUATION.md).

**How to read this.** These questions are short and share words with their documents, and without a semantic embedder the "vector" signal is lexical too. So plain BM25 wins here, and adding the graph (built by a rule-based extractor) costs recall. That matches what HippoRAG's authors report: the graph helps multi-hop questions with good embeddings and an LLM extractor, not keyword look-ups on a small corpus. Set `EMBEDDING_*` and `LLM_*`, then re-run `make eval` to measure that setup. The extractive answer writer is a fallback. Its key-fact score is low because it quotes sentences rather than composing an answer.

### Multi-hop benchmark

`scripts/bench_multihop.py` runs the app as it ships, with no model keys, on the three multi-hop sets used by HippoRAG 2. Each set has 1,000 questions over the corpora the HippoRAG authors publish, and the metric is passage recall@k with gold passages chosen as in HippoRAG's `main.py`. It does real ingestion into Postgres and calls the unchanged `retrieval.search`. Only the synonym step is computed in bulk with NumPy, and it is checked against the original before every run. Results: [docs/BENCHMARK_MULTIHOP.json](docs/BENCHMARK_MULTIHOP.json).

| Mode | MuSiQue R@2 / R@5 | 2Wiki R@2 / R@5 | HotpotQA R@2 / R@5 | ms per query |
|---|---|---|---|---|
| Keyword (BM25) | **35.2** / **45.6** | **57.8** / **67.0** | **58.5** / **75.2** | 79–112 |
| Hybrid (WeKnora) | 27.0 / 41.5 | 49.1 / 63.0 | 48.3 / 67.2 | 95–144 |
| Hybrid + graph (default) | 15.3 / 18.4 | 41.6 / 50.1 | 41.2 / 53.3 | 197–330 |
| Vector | 8.6 / 11.2 | 30.3 / 37.1 | 30.6 / 39.5 | 35–78 |
| Graph (HippoRAG 2) | 6.2 / 10.8 | 20.5 / 37.8 | 18.4 / 39.7 | 128–236 |

Without keys, keyword search wins on every set, and the default mode (hybrid + graph) is well below it. The graph is built by a rule-based extractor and the vectors are lexical hashes, so these numbers are far below HippoRAG 2's published results with an LLM and neural embeddings. Indexing took 10–27 minutes per set on one machine (6,119–11,656 passages). This run is not a claim against HippoRAG 2's or WeKnora's published numbers.

## Security and permissions

- **Filtering before retrieval.** `access.readable_kbs()` computes, in SQL, the knowledge bases a user may read (workspace, owned, member, or admin). Vector search, BM25, the graph walk, fact linking and the model prompt only ever receive those ids. Nothing is filtered after the fact.
- **Roles:** admin, editor (creates and changes knowledge bases they own or have write access to) and viewer (read only).
- **Documents are data.** Passages are wrapped in `<document>` tags that cannot be closed early, and the system prompt tells the model to ignore instructions inside them. Model output is validated: JSON shape, citation numbers in range, OpenIE entities that really occur in the text.
- **Sign-in:** PBKDF2 password hashes, HMAC-signed HttpOnly cookies, and a lockout after 5 failed attempts.
- **API keys** are shown once and stored as SHA-256 hashes.
- **Link import** refuses non-HTTP schemes and private, loopback and link-local addresses, and re-checks every redirect.
- **Audit log** entries are hash-chained; the audit page verifies the chain.

## Project layout

```
api/index.py              Vercel entry point → backend/sentinel/main.py
backend/migrations/       SQL schema (pgvector, FTS, graph tables)
backend/sentinel/
  main.py                 FastAPI routes
  access.py               who can read and write what (SQL)
  parsing.py chunker.py   WeKnora parsing and chunking
  embeddings.py llm.py    model clients with local fallbacks
  ingest.py               resumable parse → chunk → embed → graph → synonyms
  openie.py               HippoRAG OpenIE (validated LLM or rule-based)
  retrieval/              core (vector, BM25, RRF), graph (PPR), rerank, modes
  pipeline.py             WeKnora chat stages, citations, extractive fallback
  evaluate.py seed.py     evaluation + leak test, SAMPLE data
backend/tests/            pytest suite
frontend/src/             Vue app (views/, api.ts, styles.css)
data/sample/              SAMPLE documents and evaluation questions
docs/                     screenshots, architecture, evaluation report
vercel.json               build, function and rewrites
```

## Limits and known gaps

- Without model keys, answers are extracts rather than written answers, and the graph comes from a rule-based extractor.
- Processing large PDFs on Vercel takes several `tick` calls; it continues only while a browser keeps the app open (or anything else that calls `/api/jobs/tick`).
- Scanned PDFs (images without text) are refused; there is no OCR.
- The graph is rebuilt per knowledge base in memory for each new version, which suits hub-sized collections (thousands of passages), not millions.

## Credits

- [WeKnora](https://github.com/Tencent/WeKnora), MIT: pipeline design, chunking defaults, hybrid retrieval and stage names.
- [HippoRAG 2](https://github.com/OSU-NLP-Group/HippoRAG), MIT: *From RAG to Memory: Non-Parametric Continual Learning for Large Language Models* (Gutiérrez et al., 2025).
- Sentra: interface layout and palette.

Both pipelines are re-implemented from their papers and documentation; no source code was copied. See [NOTICE.md](NOTICE.md).
