<script setup lang="ts">
import { onMounted, ref } from "vue";
import { CheckCircle2, CircleDashed } from "@lucide/vue";
import { api, session } from "../api";

const models = ref<any>(null); const cfg = ref<any>(null); const defaults = ref<any>({}); const error = ref(""); const notice = ref("");
const HELP: Record<string, string> = {
  vector_top_k: "Candidates from pgvector", keyword_top_k: "Candidates from BM25", vector_threshold: "Minimum cosine similarity",
  rrf_k: "RRF constant k", rrf_vector_weight: "Weight of the vector list in RRF", rrf_keyword_weight: "Weight of the BM25 list in RRF",
  rerank_top_k: "Passages kept after rerank", link_top_k: "Facts kept after recognition (HippoRAG 2)", ppr_damping: "PageRank damping",
  passage_node_weight: "Reset weight given to dense passage scores", synonym_threshold: "Similarity for a synonym edge",
  graph_weight: "Weight of the graph list when fused with hybrid",
};
onMounted(async () => {
  try { models.value = await api("/api/admin/models"); const s = await api("/api/admin/settings"); cfg.value = s.retrieval; defaults.value = s.defaults; }
  catch (e: any) { error.value = e.message; }
});
async function save() {
  error.value = ""; notice.value = "";
  try {
    const body: any = {}; for (const k of Object.keys(cfg.value)) body[k] = Number(cfg.value[k]);
    cfg.value = (await api("/api/admin/settings", { method: "PUT", body: { retrieval: body } })).retrieval; notice.value = "Saved. Applies to the next search.";
  } catch (e: any) { error.value = e.message; }
}
</script>

<template>
  <div class="pagehead"><div><h1>Models &amp; settings</h1><p>Models are set with environment variables on the server (any OpenAI-compatible endpoint). Without them, every feature has a local fallback.</p></div></div>
  <div v-if="error" class="alert crit" style="margin-bottom:10px">{{ error }}</div>
  <div v-if="notice" class="alert good" style="margin-bottom:10px">{{ notice }}</div>
  <div v-if="models" class="grid g3" style="margin-bottom:14px">
    <div class="card"><div class="row"><component :is="models.chat.configured ? CheckCircle2 : CircleDashed" :size="18" :color="models.chat.configured ? '#15803D' : '#9CA3AF'" /><h2 style="margin:0">Chat model</h2></div>
      <p class="small">{{ models.chat.configured ? models.chat.model : 'Not configured' }}</p><p class="small muted">Fallback: {{ models.chat.fallback }}. Env: <code>LLM_BASE_URL</code>, <code>LLM_API_KEY</code>, <code>LLM_MODEL</code>.</p></div>
    <div class="card"><div class="row"><component :is="models.embedding.semantic ? CheckCircle2 : CircleDashed" :size="18" :color="models.embedding.semantic ? '#15803D' : '#9CA3AF'" /><h2 style="margin:0">Embeddings</h2></div>
      <p class="small mono">{{ models.embedding.signature }}</p><p class="small muted">{{ models.embedding.semantic ? 'Semantic embeddings.' : 'Local hashing embedder: lexical, not semantic. Keyword weight is raised automatically.' }} Env: <code>EMBEDDING_BASE_URL</code>, <code>EMBEDDING_MODEL</code>.</p></div>
    <div class="card"><div class="row"><component :is="models.rerank.configured ? CheckCircle2 : CircleDashed" :size="18" :color="models.rerank.configured ? '#15803D' : '#9CA3AF'" /><h2 style="margin:0">Reranker</h2></div>
      <p class="small">{{ models.rerank.configured ? models.rerank.model : 'Not configured' }}</p><p class="small muted">Without one, the fused order is kept. Env: <code>RERANK_BASE_URL</code>, <code>RERANK_MODEL</code>.</p></div>
  </div>
  <form v-if="cfg" class="card" @submit.prevent="save">
    <h2>Retrieval (workspace-wide)</h2>
    <table class="t"><thead><tr><th>Setting</th><th>Meaning</th><th>Value</th><th>Default</th></tr></thead>
      <tbody><tr v-for="(v, k) in cfg" :key="k"><td class="mono">{{ k }}</td><td class="small muted">{{ HELP[String(k)] }}</td>
        <td><input v-model="cfg[k]" type="number" step="any" style="width:110px" :disabled="session.user?.role !== 'admin'" /></td><td class="mono faint">{{ defaults[k] }}</td></tr></tbody></table>
    <div v-if="session.user?.role === 'admin'" class="row" style="margin-top:12px"><span class="grow" /><button class="btn primary">Save</button></div>
    <p v-else class="small muted">Only admins can change these.</p>
  </form>
</template>
