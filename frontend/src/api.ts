// Thin API client. The session is an HttpOnly cookie; nothing secret lives in JavaScript.
import { reactive } from "vue";

export interface User { id: string; username: string; display_name: string; role: "admin" | "editor" | "viewer" }
export interface KB {
  id: string; name: string; description: string; kind: "document" | "faq"; visibility: "workspace" | "restricted";
  sample: boolean; owner: string; documents: number; processing: number; failed: number; chunks: number;
  entities: number; facts: number; writable: boolean; settings: any; members?: any[];
}
export interface Hit {
  id: string; document_id: string | null; kb_id: string; title: string; content: string; chunk_type: string;
  score: number; scores: Record<string, number>; rank: number; document: string; metadata?: any;
}
export interface Stage { stage: string; ms: number; count?: number; detail?: string; facts?: { text: string; score: number }[]; graph?: any; query?: string }
export interface Ref { n: number; chunk_id: string; document_id: string | null; document: string; title: string; content: string; answer?: string; type: string; scores: Record<string, number>; score: number }

export const MODES = [
  { id: "hybrid_graph", label: "Hybrid + graph", hint: "WeKnora hybrid fused with HippoRAG 2" },
  { id: "hybrid", label: "Hybrid", hint: "Vector + BM25, weighted RRF (WeKnora)" },
  { id: "graph", label: "Graph", hint: "HippoRAG 2: facts → Personalized PageRank" },
  { id: "keyword", label: "Keyword", hint: "BM25 on Postgres full-text search" },
  { id: "vector", label: "Vector", hint: "pgvector cosine" },
] as const;

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

export const session = reactive<{ user: User | null; ready: boolean }>({ user: null, ready: false });

export async function api<T = any>(path: string, opts: { method?: string; body?: any; form?: FormData } = {}): Promise<T> {
  const init: RequestInit = { method: opts.method || (opts.body || opts.form ? "POST" : "GET"), credentials: "same-origin" };
  if (opts.form) init.body = opts.form;
  else if (opts.body !== undefined) { init.body = JSON.stringify(opts.body); init.headers = { "Content-Type": "application/json" }; }
  const r = await fetch(path, init);
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`;
    try {
      const j = await r.json();
      msg = typeof j.detail === "string" ? j.detail : Array.isArray(j.detail) ? j.detail.map((d: any) => `${d.loc?.slice(-1)[0]}: ${d.msg}`).join("; ") : msg;
    } catch { /* not JSON */ }
    if (r.status === 401 && !path.startsWith("/api/auth/")) session.user = null;
    throw new ApiError(r.status, msg);
  }
  return r.json();
}

/** Server-sent events from POST /api/sessions/:id/chat. */
export async function* streamChat(sessionId: string, query: string): AsyncGenerator<any> {
  const r = await fetch(`/api/sessions/${sessionId}/chat`, {
    method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ query }),
  });
  if (!r.ok || !r.body) {
    let msg = `${r.status}`;
    try { msg = (await r.json()).detail; } catch { /* ignore */ }
    throw new ApiError(r.status, msg);
  }
  const reader = r.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const chunk = buf.slice(0, i); buf = buf.slice(i + 2);
      if (chunk.startsWith("data: ")) yield JSON.parse(chunk.slice(6));
    }
  }
}

export function fmtDate(s: string | null | undefined): string {
  if (!s) return "";
  const d = new Date(s);
  return d.toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}

export function stageLabel(s: string): string {
  return ({
    load_history: "Load history", query_understand: "Understand query", vector_search: "Vector search",
    keyword_search: "Keyword search (BM25)", entity_search: "Entity search (HippoRAG 2)", fusion: "Fusion (RRF)",
    chunk_rerank: "Rerank", chunk_merge: "Merge chunks", filter_top_k: "Top passages", parse: "Parse",
    chunk: "Chunk", embed: "Embed", graph: "Graph (OpenIE)", synonyms: "Synonym edges", ready: "Ready",
  } as Record<string, string>)[s] || s;
}

// While documents are processing, keep asking the server to continue (Vercel has no background workers).
let ticking = false;
export async function tickUntilIdle(onProgress?: () => void): Promise<void> {
  if (ticking) return;
  ticking = true;
  try {
    for (let i = 0; i < 200; i++) {
      const r = await api<{ pending: number }>("/api/jobs/tick", { method: "POST" });
      onProgress?.();
      if (!r.pending) break;
      await new Promise((res) => setTimeout(res, 1200));
    }
  } finally { ticking = false; }
}
