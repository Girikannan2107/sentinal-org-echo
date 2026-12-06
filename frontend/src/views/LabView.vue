<script setup lang="ts">
import { onMounted, ref } from "vue";
import { Search } from "@lucide/vue";
import { api, stageLabel, MODES, type Hit, type KB } from "../api";

const query = ref("Why did VitalLink choose LoRa instead of Wi-Fi?");
const kbs = ref<KB[]>([]); const one = ref(""); const topK = ref(8);
const results = ref<Record<string, any> | null>(null); const busy = ref(false); const error = ref("");
const focus = ref<string>("");
onMounted(async () => { kbs.value = (await api("/api/kbs")).knowledge_bases; });
async function run() {
  busy.value = true; error.value = "";
  try { results.value = (await api("/api/search/compare", { body: { query: query.value, kb_ids: one.value ? [one.value] : null, top_k: topK.value } })).results; }
  catch (e: any) { error.value = e.message; } finally { busy.value = false; }
}
const section = (h: Hit) => h.title.startsWith(h.document) ? h.title.slice(h.document.length).replace(/^\s*›\s*/, "") || h.document : h.title;
const graphFacts = () => results.value?.hybrid_graph?.trace?.find((t: any) => t.stage === "entity_search");
</script>

<template>
  <div class="pagehead">
    <div><h1>Retrieval Lab</h1><p>One question, five retrievers side by side. Hover a passage to see where it ranks in the others.</p></div>
  </div>
  <form class="card row wrap" style="margin-bottom:14px" @submit.prevent="run">
    <input v-model="query" class="grow" style="min-width:320px" placeholder="Ask something" />
    <select v-model="topK"><option v-for="k in [5, 8, 10, 20]" :key="k" :value="k">Top {{ k }}</option></select>
    <select v-model="one" style="max-width:240px"><option value="">All knowledge bases I can read</option>
      <option v-for="k in kbs" :key="k.id" :value="k.id">{{ k.name }}</option></select>
    <button class="btn primary" :disabled="busy"><Search :size="15" /> {{ busy ? 'Searching…' : 'Compare' }}</button>
  </form>
  <div v-if="error" class="alert crit">{{ error }}</div>
  <template v-if="results">
    <div v-if="graphFacts()?.facts?.length" class="card" style="margin-bottom:12px">
      <h3>HippoRAG 2: facts recognised for this question (seeds for Personalized PageRank)</h3>
      <div class="row wrap"><span v-for="f in graphFacts().facts" :key="f.text" class="chip violet">{{ f.text }} · {{ f.score }}</span></div>
    </div>
    <div class="lab">
      <div v-for="m in MODES" :key="m.id" class="grid" style="gap:8px;align-content:start">
        <div class="card" style="padding:10px 12px">
          <strong>{{ m.label }}</strong><div class="small muted">{{ m.hint }}</div>
          <div class="small mono faint">{{ results[m.id].ms }} ms · {{ results[m.id].hits.length }} hits</div>
          <div v-if="results[m.id].note" class="small" style="color:var(--warn)">{{ results[m.id].note }}</div>
        </div>
        <div v-for="h in (results[m.id].hits as Hit[])" :key="h.id" class="hit" :class="{ target: focus === h.id }"
             @mouseenter="focus = h.id" @mouseleave="focus = ''">
          <div class="row"><span class="mono faint">#{{ h.rank }}</span><strong class="grow" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">{{ h.document || 'FAQ' }}</strong>
            <span class="mono small">{{ h.score.toFixed(3) }}</span></div>
          <div class="small faint ellipsis">{{ section(h) }}</div>
          <div class="small" style="margin-top:3px;color:#374151">{{ h.content.replace(/^#+\s*/gm, "").slice(0, 150) }}…</div>
        </div>
        <details class="small muted"><summary>Trace</summary>
          <div v-for="(t, i) in results[m.id].trace" :key="i">{{ stageLabel(t.stage) }} · {{ t.count }} · {{ t.ms }} ms</div></details>
      </div>
    </div>
  </template>
  <div v-else class="card empty">Ask a question to compare vector, BM25, hybrid RRF, graph PPR and the fused mode.</div>
</template>
