-- Sentinel Echo schema. Runs on Supabase Postgres (pgvector) and any Postgres 14+ with the vector extension.
-- Applied automatically at startup (schema_migrations), or by hand in the Supabase SQL editor.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS users (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  username      text NOT NULL UNIQUE,
  display_name  text NOT NULL,
  password_hash text NOT NULL,
  role          text NOT NULL CHECK (role IN ('admin', 'editor', 'viewer')),
  disabled      boolean NOT NULL DEFAULT false,
  demo          boolean NOT NULL DEFAULT false,
  failed_logins int NOT NULL DEFAULT 0,
  locked_until  timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS api_keys (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name       text NOT NULL,
  prefix     text NOT NULL,
  key_hash   text NOT NULL UNIQUE,
  scope      text NOT NULL DEFAULT 'read' CHECK (scope IN ('read', 'write')),
  last_used  timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);

-- Knowledge bases (WeKnora): document or FAQ bases, each with its own chunking / retrieval / graph settings.
CREATE TABLE IF NOT EXISTS knowledge_bases (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name        text NOT NULL,
  description text NOT NULL DEFAULT '',
  kind        text NOT NULL DEFAULT 'document' CHECK (kind IN ('document', 'faq')),
  visibility  text NOT NULL DEFAULT 'restricted' CHECK (visibility IN ('workspace', 'restricted')),
  owner_id    uuid REFERENCES users(id) ON DELETE SET NULL,
  settings    jsonb NOT NULL DEFAULT '{}'::jsonb,
  sample      boolean NOT NULL DEFAULT false,
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS kb_members (
  kb_id      uuid NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
  user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  permission text NOT NULL DEFAULT 'read' CHECK (permission IN ('read', 'write')),
  PRIMARY KEY (kb_id, user_id)
);

CREATE TABLE IF NOT EXISTS documents (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  kb_id        uuid NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
  title        text NOT NULL,
  source_type  text NOT NULL,
  source_url   text,
  size_bytes   int NOT NULL DEFAULT 0,
  content_hash text NOT NULL,
  content      text,
  pages        int NOT NULL DEFAULT 0,
  status       text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'processing', 'ready', 'failed')),
  stage        text NOT NULL DEFAULT 'queued',
  error        text,
  progress     jsonb NOT NULL DEFAULT '{}'::jsonb,
  timeline     jsonb NOT NULL DEFAULT '[]'::jsonb,
  tags         text[] NOT NULL DEFAULT '{}',
  lease_until  timestamptz,
  created_by   uuid REFERENCES users(id) ON DELETE SET NULL,
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS documents_kb ON documents (kb_id);
CREATE INDEX IF NOT EXISTS documents_status ON documents (status) WHERE status IN ('pending', 'processing');

-- Chunks: text, parent and FAQ chunks. Keyword search uses the generated tsvector, vector search pgvector.
CREATE TABLE IF NOT EXISTS chunks (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  kb_id       uuid NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
  document_id uuid REFERENCES documents(id) ON DELETE CASCADE,
  ord         int NOT NULL DEFAULT 0,
  chunk_type  text NOT NULL DEFAULT 'text' CHECK (chunk_type IN ('text', 'parent', 'faq')),
  parent_id   uuid REFERENCES chunks(id) ON DELETE CASCADE,
  title       text NOT NULL DEFAULT '',
  content     text NOT NULL,
  start_char  int NOT NULL DEFAULT 0,
  end_char    int NOT NULL DEFAULT 0,
  metadata    jsonb NOT NULL DEFAULT '{}'::jsonb,
  embedding   vector,
  embed_model text,
  graph_done  boolean NOT NULL DEFAULT false,
  revision    int NOT NULL DEFAULT 0,
  tsv         tsvector GENERATED ALWAYS AS (to_tsvector('english', coalesce(title, '') || ' ' || content)) STORED,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS chunks_kb ON chunks (kb_id);
CREATE INDEX IF NOT EXISTS chunks_doc ON chunks (document_id, ord);
CREATE INDEX IF NOT EXISTS chunks_tsv ON chunks USING gin (tsv);

CREATE TABLE IF NOT EXISTS chunk_revisions (
  id         bigserial PRIMARY KEY,
  chunk_id   uuid NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
  revision   int NOT NULL,
  content    text NOT NULL,
  edited_by  uuid REFERENCES users(id) ON DELETE SET NULL,
  edited_at  timestamptz NOT NULL DEFAULT now()
);

-- HippoRAG 2 knowledge graph: entity (phrase) nodes, fact triples, passage mentions and synonym edges.
CREATE TABLE IF NOT EXISTS entities (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  kb_id       uuid NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
  name        text NOT NULL,
  norm        text NOT NULL,
  embedding   vector,
  embed_model text,
  synonyms_done boolean NOT NULL DEFAULT false,
  UNIQUE (kb_id, norm)
);

CREATE TABLE IF NOT EXISTS facts (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  kb_id       uuid NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
  chunk_id    uuid NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
  subject_id  uuid NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
  predicate   text NOT NULL,
  object_id   uuid NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
  text        text NOT NULL,
  source      text NOT NULL DEFAULT 'heuristic',
  embedding   vector,
  embed_model text
);
CREATE INDEX IF NOT EXISTS facts_kb ON facts (kb_id);
CREATE INDEX IF NOT EXISTS facts_chunk ON facts (chunk_id);

CREATE TABLE IF NOT EXISTS entity_mentions (
  entity_id uuid NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
  chunk_id  uuid NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
  kb_id     uuid NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
  PRIMARY KEY (entity_id, chunk_id)
);
CREATE INDEX IF NOT EXISTS mentions_kb ON entity_mentions (kb_id);

CREATE TABLE IF NOT EXISTS synonym_edges (
  kb_id uuid NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
  a_id  uuid NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
  b_id  uuid NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
  score real NOT NULL,
  PRIMARY KEY (a_id, b_id)
);

-- Chat
CREATE TABLE IF NOT EXISTS sessions (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title      text NOT NULL DEFAULT 'New chat',
  kb_ids     uuid[] NOT NULL DEFAULT '{}',
  mode       text NOT NULL DEFAULT 'hybrid_graph',
  forked_from uuid REFERENCES sessions(id) ON DELETE SET NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS messages (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  session_id uuid NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  role       text NOT NULL CHECK (role IN ('user', 'assistant')),
  content    text NOT NULL,
  refs       jsonb NOT NULL DEFAULT '[]'::jsonb,
  trace      jsonb NOT NULL DEFAULT '[]'::jsonb,
  feedback   smallint,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS messages_session ON messages (session_id, created_at);

-- Governance
CREATE TABLE IF NOT EXISTS audit_log (
  id        bigserial PRIMARY KEY,
  at        timestamptz NOT NULL DEFAULT now(),
  actor     text NOT NULL,
  action    text NOT NULL,
  target    text NOT NULL DEFAULT '',
  detail    jsonb NOT NULL DEFAULT '{}'::jsonb,
  prev_hash text NOT NULL,
  hash      text NOT NULL
);

CREATE TABLE IF NOT EXISTS app_settings (
  key   text PRIMARY KEY,
  value jsonb NOT NULL
);

CREATE TABLE IF NOT EXISTS eval_runs (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  created_at timestamptz NOT NULL DEFAULT now(),
  actor      text NOT NULL,
  dataset    text NOT NULL,
  results    jsonb NOT NULL
);
