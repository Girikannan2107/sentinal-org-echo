<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { Plus, Send, GitBranch, ThumbsUp, ThumbsDown, Trash2, ListTree, X } from "@lucide/vue";
import { api, streamChat, stageLabel, MODES, type KB, type Ref, type Stage } from "../api";

interface Msg { id?: string; role: "user" | "assistant"; content: string; refs?: Ref[]; trace?: Stage[]; feedback?: number | null; live?: boolean }
const route = useRoute(); const router = useRouter();
const sessions = ref<any[]>([]); const kbs = ref<KB[]>([]); const current = ref<any | null>(null);
const messages = ref<Msg[]>([]); const query = ref(""); const busy = ref(false); const error = ref("");
const liveStages = ref<Stage[]>([]); const hl = ref<string>(""); const traceOf = ref<Msg | null>(null);
const box = ref<HTMLElement | null>(null);
const SUGGEST = [
  "How did VitalLink fix the telemetry dropouts at night?",
  "Why did VitalLink choose LoRa instead of Wi-Fi?",
  "What should a startup do before building on a partner API?",
];

async function loadList() { sessions.value = (await api("/api/sessions")).sessions; }
async function open(id: string) {
  const s = await api(`/api/sessions/${id}`);
  current.value = s; messages.value = s.messages; scroll();
}
onMounted(async () => {
  try {
    kbs.value = (await api("/api/kbs")).knowledge_bases; await loadList();
    if (route.params.id) await open(route.params.id as string);
  } catch (e: any) { error.value = e.message; }
});
watch(() => route.params.id, async (id) => { if (id && id !== current.value?.id) await open(id as string); if (!id) { current.value = null; messages.value = []; } });
function scroll() { nextTick(() => box.value?.scrollTo({ top: box.value.scrollHeight })); }

const scope = ref<string[]>([]); const mode = ref("hybrid_graph");
watch(current, (s) => { if (s) { scope.value = [...(s.kb_ids || [])]; mode.value = s.mode; } });
async function saveScope() { if (current.value) await api(`/api/sessions/${current.value.id}`, { method: "PATCH", body: { kb_ids: scope.value, mode: mode.value } }); }

async function newChat() { current.value = null; messages.value = []; router.push("/chat"); }
async function send(text?: string) {
  const q = (text ?? query.value).trim(); if (!q || busy.value) return;
  busy.value = true; error.value = ""; query.value = ""; liveStages.value = [];
  try {
    if (!current.value) {
      const r = await api("/api/sessions", { body: { kb_ids: scope.value, mode: mode.value } });
      current.value = { id: r.id, kb_ids: scope.value, mode: mode.value, title: q };
    }
    messages.value.push({ role: "user", content: q });
    const a: Msg = { role: "assistant", content: "", live: true, refs: [] };
    messages.value.push(a); const ai = messages.value.length - 1; scroll();
    for await (const ev of streamChat(current.value.id, q)) {
      const m = messages.value[ai];
      if (ev.type === "stage") liveStages.value.push(ev);
      else if (ev.type === "references") m.refs = ev.references;
      else if (ev.type === "delta") { m.content += ev.text; scroll(); }
      else if (ev.type === "done") { m.content = ev.answer; m.id = ev.message_id; m.trace = ev.trace; m.live = false; }
      else if (ev.type === "error") { error.value = ev.detail; m.live = false; }
    }
    await loadList();
    // Change the URL only after the answer is saved: the view is keyed by path and would remount mid-stream.
    if (route.params.id !== current.value.id) history.replaceState(history.state, "", `/chat/${current.value.id}`);
  } catch (e: any) { error.value = e.message; } finally { busy.value = false; scroll(); }
}
async function fork(m: Msg) {
  const r = await api(`/api/sessions/${current.value.id}/fork`, { body: { message_id: m.id } });
  await loadList(); router.push(`/chat/${r.id}`);
}
async function rate(m: Msg, v: number) { const nv = m.feedback === v ? 0 : v; await api(`/api/messages/${m.id}/feedback`, { body: { value: nv } }); m.feedback = nv || null; }
async function remove(s: any) { if (!confirm(`Delete "${s.title}"?`)) return; await api(`/api/sessions/${s.id}`, { method: "DELETE" }); if (current.value?.id === s.id) newChat(); await loadList(); }

// Turn "[1]" and "[1, 3]" into clickable chips; everything else is escaped text.
function parts(text: string): { t: string; n?: number }[] {
  const out: { t: string; n?: number }[] = []; let last = 0;
  for (const m of text.matchAll(/\[(\d+(?:\s*,\s*\d+)*)\]/g)) {
    out.push({ t: text.slice(last, m.index) });
    for (const n of m[1].split(",")) out.push({ t: "", n: Number(n) });
    last = (m.index || 0) + m[0].length;
  }
  out.push({ t: text.slice(last) }); return out;
}
function focusRef(m: Msg, n: number) { const r = m.refs?.find((x) => x.n === n); if (r) { hl.value = r.chunk_id; document.getElementById(`ref-${r.chunk_id}`)?.scrollIntoView({ block: "nearest", behavior: "smooth" }); } }
const LABEL: Record<string, string> = { vector: "vector", keyword: "BM25", graph: "graph" };
function ranks(r: Ref) {
  return Object.keys(LABEL).filter((k) => r.scores?.[`${k}_rank`] != null)
    .map((k) => ({ k, label: LABEL[k], rank: Math.round(r.scores[`${k}_rank`]), s: Number(r.scores[k] ?? 0).toFixed(3) }));
}
// Chunk titles start with the file name; the reference row already shows it.
const section = (r: Ref) => r.title.startsWith(r.document) ? r.title.slice(r.document.length).replace(/^\s*›\s*/, "") : r.title;
const kbName = (id: string) => kbs.value.find((k) => k.id === id)?.name || "";
const scopeLabel = computed(() => scope.value.length ? `${scope.value.length} selected` : "All I can read");
const showScope = ref(false);
</script>

<template>
  <div class="chat">
    <div class="sessions">
      <button class="btn primary" style="width:100%;justify-content:center;margin-bottom:10px" @click="newChat"><Plus :size="15" /> New chat</button>
      <div v-for="s in sessions" :key="s.id" class="row" style="gap:2px">
        <router-link :to="`/chat/${s.id}`" class="grow" :class="{ on: current?.id === s.id }">
          <GitBranch v-if="s.forked_from" :size="11" /> {{ s.title }}</router-link>
        <button class="btn sm ghost" title="Delete" @click="remove(s)"><Trash2 :size="12" /></button>
      </div>
      <div v-if="!sessions.length" class="small muted" style="padding:8px">No conversations yet.</div>
    </div>

    <div class="convo">
      <div class="row wrap" style="padding-bottom:10px;border-bottom:1px solid var(--line);margin-bottom:8px">
        <div style="position:relative">
          <button class="btn sm" @click="showScope = !showScope">Knowledge: {{ scopeLabel }}</button>
          <div v-if="showScope" class="card" style="position:absolute;top:34px;left:0;z-index:20;width:320px;max-height:340px;overflow:auto;display:grid;gap:6px">
            <div class="small muted">Leave all unticked to search everything you can read.</div>
            <label v-for="k in kbs" :key="k.id" class="row small"><input v-model="scope" type="checkbox" :value="k.id" @change="saveScope" /> {{ k.name }}
              <span class="chip" style="margin-left:auto">{{ k.kind }}</span></label>
          </div>
        </div>
        <select v-model="mode" class="small" @change="saveScope"><option v-for="m in MODES" :key="m.id" :value="m.id">{{ m.label }}: {{ m.hint }}</option></select>
        <span class="grow" />
        <span v-for="id in scope.slice(0, 3)" :key="id" class="chip brand">{{ kbName(id) }}</span>
      </div>

      <div ref="box" class="messages" @click="showScope = false">
        <div v-if="!messages.length" class="empty" style="padding-top:60px">
          <img src="/logo.svg" width="46" alt="" />
          <h2 style="margin-top:10px">Ask the hub's memory</h2>
          <p class="muted">Answers cite the passages they use. Questions are searched only in knowledge bases you can read.</p>
          <div class="grid" style="max-width:520px;margin:16px auto 0;gap:8px">
            <button v-for="s in SUGGEST" :key="s" class="btn" style="justify-content:flex-start;white-space:normal;text-align:left" @click="send(s)">{{ s }}</button>
          </div>
        </div>
        <template v-for="(m, i) in messages" :key="i">
          <div v-if="m.role === 'user'" class="msg user">{{ m.content }}</div>
          <div v-else class="msg assistant">
            <div v-if="m.live && !m.content" class="stages small">
              <div v-for="(s, j) in liveStages" :key="j" class="stage"><span class="dot" :class="{ g: s.stage === 'entity_search' }" />
                <div>{{ stageLabel(s.stage) }} <span class="muted">{{ s.count != null ? `· ${s.count}` : '' }} {{ s.detail }}</span></div><span class="mono faint">{{ s.ms }} ms</span></div>
              <div class="muted">Working…</div>
            </div>
            <div style="white-space:pre-wrap"><template v-for="(p, j) in parts(m.content)" :key="j"><span v-if="p.n" class="cite" @click="focusRef(m, p.n)">{{ p.n }}</span><template v-else>{{ p.t }}</template></template></div>
            <div v-if="m.refs?.length" class="refs">
              <div v-for="r in m.refs" :id="`ref-${r.chunk_id}`" :key="r.chunk_id" class="ref" :class="{ hl: hl === r.chunk_id }">
                <div class="row" style="min-width:0"><span class="cite">{{ r.n }}</span>
                  <strong class="ellipsis" style="max-width:45%">{{ r.document || 'FAQ' }}</strong>
                  <span class="small faint ellipsis grow">{{ section(r) }}</span>
                  <span v-for="x in ranks(r)" :key="x.k" class="chip" :class="x.k === 'graph' ? 'violet' : ''" :title="`${x.k} score ${x.s}`">{{ x.label }} #{{ x.rank }}</span></div>
                <div class="small muted" style="margin-top:4px">{{ r.type === 'faq' ? `Q: ${r.content} — A: ${r.answer}` : r.content.replace(/^#+\s*/gm, "").slice(0, 320) + (r.content.length > 320 ? '…' : '') }}</div>
              </div>
            </div>
            <div v-if="!m.live && m.id" class="row small" style="margin-top:8px">
              <button class="btn sm ghost" :class="{ primary: m.feedback === 1 }" title="Helpful" @click="rate(m, 1)"><ThumbsUp :size="13" /></button>
              <button class="btn sm ghost" :class="{ primary: m.feedback === -1 }" title="Not helpful" @click="rate(m, -1)"><ThumbsDown :size="13" /></button>
              <button class="btn sm ghost" title="Start a new conversation from here" @click="fork(m)"><GitBranch :size="13" /> Fork from here</button>
              <button v-if="m.trace" class="btn sm ghost" @click="traceOf = m"><ListTree :size="13" /> Pipeline trace</button>
            </div>
          </div>
        </template>
        <div v-if="error" class="alert crit">{{ error }}</div>
      </div>

      <form class="composer" @submit.prevent="send()">
        <textarea v-model="query" placeholder="Ask a question about the hub's documents…" @keydown.enter.exact.prevent="send()" />
        <button class="btn primary" :disabled="busy || !query.trim()"><Send :size="15" /> Ask</button>
      </form>
    </div>

    <aside v-if="traceOf" class="drawer">
      <div class="row"><h2 class="grow" style="margin:0">Pipeline trace</h2><button class="btn sm ghost" @click="traceOf = null"><X :size="16" /></button></div>
      <p class="small muted">WeKnora's chat pipeline stages, with HippoRAG 2 entity search beside chunk search.</p>
      <div class="stages card">
        <div v-for="(s, j) in traceOf.trace" :key="j" class="stage"><span class="dot" :class="{ g: s.stage === 'entity_search', a: s.stage === 'fusion' }" />
          <div><strong>{{ stageLabel(s.stage) }}</strong> <span class="muted">{{ s.count != null ? `${s.count} ·` : '' }} {{ s.detail }}</span>
            <div v-if="s.query" class="small">Search query: <code>{{ s.query }}</code></div>
            <div v-if="s.facts?.length" class="small" style="margin-top:4px">Facts linked to the query:
              <div v-for="f in s.facts" :key="f.text" class="chip violet" style="margin:2px">{{ f.text }} · {{ f.score }}</div></div></div>
          <span class="mono faint">{{ s.ms }} ms</span></div>
      </div>
    </aside>
  </div>
</template>
