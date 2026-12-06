<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { api, type KB } from "../api";

const route = useRoute(); const router = useRouter();
const kbs = ref<KB[]>([]); const kbId = ref(""); const stats = ref<any>(null); const top = ref<any[]>([]);
const q = ref(""); const found = ref<any[]>([]); const entity = ref<any>(null); const sub = ref<any>(null); const error = ref("");

async function overview() {
  try {
    const r = await api(`/api/graph/overview${kbId.value ? `?kb_id=${kbId.value}` : ""}`);
    stats.value = r.stats; top.value = r.top_entities;
    if (!route.query.e && top.value[0]) router.replace({ query: { e: top.value[0].id } });
  } catch (e: any) { error.value = e.message; }
}
onMounted(async () => { kbs.value = (await api("/api/kbs")).knowledge_bases.filter((k: KB) => k.kind === "document"); await overview(); if (route.query.e) show(route.query.e as string); });
watch(kbId, overview);
watch(() => route.query.e, (e) => e && show(e as string));
async function search() { found.value = q.value.trim() ? (await api(`/api/graph/entities?q=${encodeURIComponent(q.value)}${kbId.value ? `&kb_id=${kbId.value}` : ""}`)).entities : []; }
async function show(id: string) {
  try { [entity.value, sub.value] = await Promise.all([api(`/api/graph/entities/${id}`), api(`/api/graph/subgraph?entity_id=${id}`)]); }
  catch (e: any) { error.value = e.message; }
}
const go = (id: string) => router.push({ query: { e: id } });

// Radial layout: the entity in the middle, neighbours on a circle.
const W = 640, H = 380;
const layout = computed(() => {
  if (!sub.value) return { nodes: [], edges: [] };
  const others = sub.value.nodes.filter((n: any) => n.id !== sub.value.centre);
  const pos: Record<string, { x: number; y: number }> = { [sub.value.centre]: { x: W / 2, y: H / 2 } };
  others.forEach((n: any, i: number) => {
    const a = (2 * Math.PI * i) / Math.max(1, others.length) - Math.PI / 2;
    pos[n.id] = { x: W / 2 + Math.cos(a) * 240, y: H / 2 + Math.sin(a) * 145 };
  });
  return {
    nodes: sub.value.nodes.map((n: any) => ({ ...n, ...pos[n.id], centre: n.id === sub.value.centre })),
    edges: Object.values(sub.value.edges.reduce((acc: Record<string, any>, e: any) => {
      // one line per pair of entities; several facts between them share it
      const key = [e.source, e.target].sort().join("|");
      if (acc[key]) { if (!acc[key].labels.includes(e.label)) acc[key].labels.push(e.label); }
      else acc[key] = { ...e, labels: [e.label] };
      return acc;
    }, {})).map((e: any) => {
      const centre = sub.value.centre, far = e.source === centre ? e.target : e.source;
      const a = pos[centre] && pos[far] ? pos[centre] : pos[e.source], b = pos[far] || pos[e.target];
      return { ...e, a, b, label: e.labels.join(" · "), lx: a && b ? a.x + 0.58 * (b.x - a.x) : 0, ly: a && b ? a.y + 0.58 * (b.y - a.y) : 0 };
    }).filter((e: any) => e.a && e.b),
  };
});
</script>

<template>
  <div class="pagehead">
    <div><h1>Knowledge graph</h1><p>HippoRAG 2 memory: entities and facts extracted from each passage (OpenIE), joined by synonym edges. Retrieval walks it with Personalized PageRank.</p></div>
    <div class="actions"><select v-model="kbId"><option value="">All knowledge bases I can read</option><option v-for="k in kbs" :key="k.id" :value="k.id">{{ k.name }}</option></select></div>
  </div>
  <div v-if="error" class="alert crit">{{ error }}</div>
  <div v-if="stats" class="grid g4" style="margin-bottom:14px">
    <div class="card"><div class="stat">{{ stats.entities }}</div><div class="stat-label">Entities (phrase nodes)</div></div>
    <div class="card"><div class="stat">{{ stats.facts }}</div><div class="stat-label">Facts · {{ stats.llm_facts }} from the chat model, the rest rule-based</div></div>
    <div class="card"><div class="stat">{{ stats.synonym_edges }}</div><div class="stat-label">Synonym edges (embedding similarity ≥ threshold)</div></div>
    <div class="card"><div class="stat">{{ stats.mentions }}</div><div class="stat-label">Entity → passage links</div></div>
  </div>
  <div class="grid" style="grid-template-columns: 280px 1fr; align-items:start">
    <div class="card" style="display:grid;gap:8px">
      <input v-model="q" placeholder="Find an entity" @input="search" />
      <template v-if="found.length"><a v-for="e in found" :key="e.id" href="#" @click.prevent="go(e.id)">{{ e.name }}</a><hr style="border:0;border-top:1px solid var(--line);width:100%" /></template>
      <div class="small muted">Most connected</div>
      <a v-for="e in top" :key="e.id" href="#" class="row small" @click.prevent="go(e.id)"><span class="grow">{{ e.name }}</span><span class="mono faint">{{ e.passages }}p · {{ e.facts }}f</span></a>
      <div v-if="!top.length" class="small muted">No entities yet. They appear once documents finish the graph stage.</div>
    </div>
    <div v-if="entity" class="grid" style="gap:14px">
      <div class="card">
        <h2>{{ entity.name }}</h2>
        <svg :viewBox="`0 0 ${W} ${H}`" style="width:100%;background:#FAFAF9;border-radius:8px;border:1px solid var(--line)">
          <g v-for="(e, i) in layout.edges" :key="i">
            <line :x1="e.a.x" :y1="e.a.y" :x2="e.b.x" :y2="e.b.y" :stroke="e.kind === 'synonym' ? '#CD881A' : '#94A3B8'" :stroke-dasharray="e.kind === 'synonym' ? '5 4' : ''" stroke-width="1.4" />
            <text :x="e.lx" :y="e.ly - 5" font-size="10" fill="#4B5563" text-anchor="middle" paint-order="stroke" stroke="#FAFAF9" stroke-width="4">{{ e.label.slice(0, 34) }}</text>
          </g>
          <g v-for="n in layout.nodes" :key="n.id" style="cursor:pointer" @click="go(n.id)">
            <circle :cx="n.x" :cy="n.y" :r="n.centre ? 11 : 7" :fill="n.centre ? '#1E3A5F' : '#6D4BD8'" />
            <text :x="n.x" :y="n.y + (n.centre ? 26 : 20)" font-size="11.5" :font-weight="n.centre ? 700 : 500" fill="#111827" text-anchor="middle">{{ n.name }}</text>
          </g>
        </svg>
        <div class="small muted" style="margin-top:6px">Grey: fact (subject → predicate → object). Amber dashed: synonym edge. Click a node to move.</div>
      </div>
      <div class="grid g2" style="align-items:start">
        <div class="card"><h3>Facts ({{ entity.facts.length }})</h3>
          <div v-for="(f, i) in entity.facts" :key="i" class="small" style="padding:4px 0;border-bottom:1px solid #F1F1F3">
            <a href="#" @click.prevent="go(f.subject_id)">{{ f.subject }}</a> <span class="muted">{{ f.predicate }}</span> <a href="#" @click.prevent="go(f.object_id)">{{ f.object }}</a>
            <span class="chip" :class="f.source === 'llm' ? 'violet' : ''" style="margin-left:4px">{{ f.source }}</span></div>
          <div v-if="entity.synonyms.length" style="margin-top:10px"><h3>Synonyms</h3>
            <span v-for="s in entity.synonyms" :key="s.id" class="chip amber" style="margin:2px;cursor:pointer" @click="go(s.id)">{{ s.name }} · {{ s.score }}</span></div>
        </div>
        <div class="card"><h3>Passages that mention it ({{ entity.passages.length }})</h3>
          <div v-for="p in entity.passages" :key="p.id" class="small" style="padding:6px 0;border-bottom:1px solid #F1F1F3"><strong>{{ p.title }}</strong><div class="muted">{{ p.preview }}…</div></div></div>
      </div>
    </div>
  </div>
</template>
