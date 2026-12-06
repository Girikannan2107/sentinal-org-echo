<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { Upload, Link2, Type, RotateCw, Trash2, X, Pencil, Plus } from "@lucide/vue";
import { api, fmtDate, stageLabel, tickUntilIdle, type KB } from "../api";

const route = useRoute(); const router = useRouter();
const id = route.params.id as string;
const kb = ref<KB | null>(null); const docs = ref<any[]>([]); const faq = ref<any[]>([]);
const tab = ref("documents"); const error = ref(""); const notice = ref(""); const busy = ref(false);
const open = ref<any | null>(null); const chunks = ref<any[]>([]); const editing = ref<string | null>(null); const draft = ref("");
const adding = ref<"" | "text" | "url">(""); const text = ref({ title: "", content: "" }); const url = ref("");
const faqForm = ref({ id: "", question: "", answer: "", source: "" });
const settings = ref<any>(null); const users = ref<any[]>([]); const members = ref<any[]>([]);
const fileInput = ref<HTMLInputElement | null>(null); const q = ref("");

async function load() {
  try {
    kb.value = await api(`/api/kbs/${id}`);
    settings.value = JSON.parse(JSON.stringify(kb.value!.settings));
    members.value = (kb.value!.members || []).map((m: any) => ({ user_id: m.id, permission: m.permission, name: m.display_name }));
    if (kb.value!.kind === "faq") { faq.value = (await api(`/api/kbs/${id}/faq`)).entries; if (tab.value === "documents") tab.value = "faq"; }
    else docs.value = (await api(`/api/kbs/${id}/documents?q=${encodeURIComponent(q.value)}`)).documents;
  } catch (e: any) { error.value = e.message; }
}
onMounted(async () => {
  await load();
  if (docs.value.some((d) => ["pending", "processing"].includes(d.status))) tickUntilIdle(load);
});
const processing = computed(() => docs.value.filter((d) => ["pending", "processing"].includes(d.status)).length);

async function run(fn: () => Promise<any>, ok?: string) {
  busy.value = true; error.value = ""; notice.value = "";
  try { await fn(); if (ok) notice.value = ok; await load(); if (processing.value) tickUntilIdle(load); }
  catch (e: any) { error.value = e.message; } finally { busy.value = false; }
}
async function upload(ev: Event) {
  const files = Array.from((ev.target as HTMLInputElement).files || []);
  for (const f of files) {
    const form = new FormData(); form.append("file", f);
    await run(() => api(`/api/kbs/${id}/documents`, { form }), `${f.name} added`);
  }
  if (fileInput.value) fileInput.value.value = "";
}
const addText = () => run(async () => { await api(`/api/kbs/${id}/documents/text`, { body: text.value }); adding.value = ""; text.value = { title: "", content: "" }; }, "Text added");
const addUrl = () => run(async () => { await api(`/api/kbs/${id}/documents/url`, { body: { url: url.value } }); adding.value = ""; url.value = ""; }, "Page imported");
async function openDoc(d: any) {
  open.value = await api(`/api/documents/${d.id}`);
  chunks.value = (await api(`/api/documents/${d.id}/chunks`)).chunks;
}
const reprocess = (d: any) => run(() => api(`/api/documents/${d.id}/reprocess`, { method: "POST" }), "Reprocessing");
const remove = (d: any) => confirm(`Delete "${d.title}"? Its chunks and graph facts go with it.`) &&
  run(async () => { await api(`/api/documents/${d.id}`, { method: "DELETE" }); open.value = null; }, "Deleted");
async function saveChunk(c: any) {
  await run(() => api(`/api/chunks/${c.id}`, { method: "PATCH", body: { content: draft.value } }), "Chunk saved, re-embedded and re-linked");
  editing.value = null; if (open.value) await openDoc(open.value);
}
const saveFaq = () => run(async () => {
  const body = { question: faqForm.value.question, answer: faqForm.value.answer, source: faqForm.value.source };
  if (faqForm.value.id) await api(`/api/faq/${faqForm.value.id}`, { method: "PATCH", body });
  else await api(`/api/kbs/${id}/faq`, { body });
  faqForm.value = { id: "", question: "", answer: "", source: "" };
}, "FAQ saved");
const delFaq = (e: any) => confirm("Delete this entry?") && run(() => api(`/api/faq/${e.id}`, { method: "DELETE" }), "Deleted");
const saveSettings = () => run(() => api(`/api/kbs/${id}`, { method: "PATCH", body: {
  settings: { chunk_size: Number(settings.value.chunk_size), chunk_overlap: Number(settings.value.chunk_overlap),
    parent_child: settings.value.parent_child, graph_enabled: settings.value.graph_enabled } } }),
  "Saved. New settings apply to documents added or reprocessed from now on.");
async function loadUsers() { if (!users.value.length) users.value = (await api("/api/users/directory")).users; }
const saveMembers = () => run(() => api(`/api/kbs/${id}/members`, { method: "PUT", body: { members: members.value.map(({ user_id, permission }) => ({ user_id, permission })) } }), "Members saved");
const delKb = () => confirm(`Delete the knowledge base "${kb.value?.name}" and everything in it?`) &&
  run(async () => { await api(`/api/kbs/${id}`, { method: "DELETE" }); router.push("/kbs"); });
function statusChip(s: string) { return ({ ready: "good", failed: "crit", processing: "brand", pending: "" } as any)[s]; }
function size(n: number) { return n > 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1e3))} KB`; }
</script>

<template>
  <div v-if="kb">
    <div class="pagehead">
      <div>
        <div class="small muted"><router-link to="/kbs">Knowledge bases</router-link> /</div>
        <h1>{{ kb.name }}</h1>
        <p>{{ kb.description }}</p>
      </div>
      <div class="actions">
        <span class="chip" :class="kb.visibility === 'workspace' ? 'good' : 'warn'">{{ kb.visibility === 'workspace' ? 'Workspace' : 'Restricted' }}</span>
        <span class="chip">{{ kb.kind === 'faq' ? 'FAQ base' : 'Document base' }}</span>
      </div>
    </div>
    <div class="grid g4" style="margin-bottom:16px">
      <div class="card"><div class="stat">{{ kb.kind === 'faq' ? faq.length : kb.documents }}</div><div class="stat-label">{{ kb.kind === 'faq' ? 'FAQ entries' : 'Documents' }}</div></div>
      <div class="card"><div class="stat">{{ kb.chunks }}</div><div class="stat-label">Searchable chunks</div></div>
      <div class="card"><div class="stat">{{ kb.entities }}</div><div class="stat-label">Graph entities</div></div>
      <div class="card"><div class="stat">{{ kb.facts }}</div><div class="stat-label">Graph facts (triples)</div></div>
    </div>
    <div class="tabs">
      <button v-if="kb.kind === 'document'" :class="{ on: tab === 'documents' }" @click="tab = 'documents'">Documents</button>
      <button v-if="kb.kind === 'faq'" :class="{ on: tab === 'faq' }" @click="tab = 'faq'">FAQ entries</button>
      <button :class="{ on: tab === 'settings' }" @click="tab = 'settings'">Settings</button>
      <button :class="{ on: tab === 'members' }" @click="tab = 'members'; loadUsers()">Members</button>
    </div>
    <div v-if="error" class="alert crit" style="margin-bottom:10px">{{ error }}</div>
    <div v-if="notice" class="alert good" style="margin-bottom:10px">{{ notice }}</div>

    <section v-if="tab === 'documents'" class="card">
      <div class="row" style="margin-bottom:12px">
        <input v-model="q" placeholder="Filter by title" style="width:260px" @keyup.enter="load" />
        <span v-if="processing" class="chip brand">{{ processing }} processing…</span>
        <span class="grow" />
        <template v-if="kb.writable">
          <input ref="fileInput" type="file" multiple hidden accept=".pdf,.docx,.pptx,.xlsx,.csv,.md,.txt,.html,.htm,.json,.eml" @change="upload" />
          <button class="btn primary" :disabled="busy" @click="fileInput?.click()"><Upload :size="15" /> Upload files</button>
          <button class="btn" @click="adding = 'text'"><Type :size="15" /> Paste text</button>
          <button class="btn" @click="adding = 'url'"><Link2 :size="15" /> Import link</button>
        </template>
      </div>
      <table class="t">
        <thead><tr><th>Document</th><th>Status</th><th>Chunks</th><th>Size</th><th>Added</th><th /></tr></thead>
        <tbody>
          <tr v-for="d in docs" :key="d.id">
            <td><a href="#" @click.prevent="openDoc(d)">{{ d.title }}</a>
              <div class="small faint">{{ d.source_type.toUpperCase() }}<span v-if="d.pages"> · {{ d.pages }} pages</span><span v-for="t in d.tags" :key="t"> · {{ t }}</span></div></td>
            <td><span class="chip" :class="statusChip(d.status)">{{ d.status === 'ready' ? 'Ready' : d.status === 'failed' ? 'Failed' : stageLabel(d.stage) }}</span>
              <div v-if="d.error" class="small" style="color:var(--crit);max-width:260px">{{ d.error }}</div>
              <div v-if="d.status === 'processing' && d.progress?.chunks" class="bar" style="width:120px;margin-top:4px"><i :style="{ width: `${100 * (d.progress.embedded || 0) / d.progress.chunks}%` }" /></div></td>
            <td class="mono">{{ d.chunks }}</td>
            <td class="small muted">{{ size(d.size_bytes) }}</td>
            <td class="small muted">{{ fmtDate(d.created_at) }}<div>{{ d.created_by }}</div></td>
            <td style="text-align:right;white-space:nowrap" v-if="kb.writable">
              <button class="btn sm ghost" title="Reprocess" @click="reprocess(d)"><RotateCw :size="14" /></button>
              <button class="btn sm ghost danger" title="Delete" @click="remove(d)"><Trash2 :size="14" /></button></td>
          </tr>
          <tr v-if="!docs.length"><td colspan="6" class="empty">No documents yet.</td></tr>
        </tbody>
      </table>
    </section>

    <section v-if="tab === 'faq'" class="grid" style="grid-template-columns: 1fr 360px; align-items:start">
      <div class="card">
        <table class="t"><thead><tr><th>Question</th><th>Answer</th><th>Source</th><th /></tr></thead>
          <tbody>
            <tr v-for="e in faq" :key="e.id"><td><strong>{{ e.question }}</strong></td><td>{{ e.answer }}</td><td class="small muted">{{ e.source }}</td>
              <td style="white-space:nowrap" v-if="kb.writable"><button class="btn sm ghost" @click="faqForm = { ...e }"><Pencil :size="14" /></button>
                <button class="btn sm ghost danger" @click="delFaq(e)"><Trash2 :size="14" /></button></td></tr>
            <tr v-if="!faq.length"><td colspan="4" class="empty">No entries yet.</td></tr>
          </tbody></table>
      </div>
      <form v-if="kb.writable" class="card grid" style="gap:10px" @submit.prevent="saveFaq">
        <h2><Plus :size="15" /> {{ faqForm.id ? 'Edit entry' : 'New entry' }}</h2>
        <label class="field">Question <input v-model="faqForm.question" required minlength="5" /></label>
        <label class="field">Answer <textarea v-model="faqForm.answer" rows="4" required /></label>
        <label class="field">Source document (shown with the answer) <input v-model="faqForm.source" /></label>
        <div class="row"><span class="grow" /><button v-if="faqForm.id" type="button" class="btn" @click="faqForm = { id: '', question: '', answer: '', source: '' }">Cancel</button><button class="btn primary" :disabled="busy">Save</button></div>
      </form>
    </section>

    <section v-if="tab === 'settings' && settings" class="grid g2" style="align-items:start">
      <form class="card grid" style="gap:12px" @submit.prevent="saveSettings">
        <h2>Parsing and chunking (WeKnora)</h2>
        <div class="grid g2">
          <label class="field">Chunk size (characters) <input v-model="settings.chunk_size" type="number" min="100" max="8000" :disabled="!kb.writable" /></label>
          <label class="field">Overlap (characters) <input v-model="settings.chunk_overlap" type="number" min="0" max="2000" :disabled="!kb.writable" /></label>
        </div>
        <label class="row small"><input v-model="settings.parent_child" type="checkbox" :disabled="!kb.writable" /> Parent-child chunks: search small chunks, give the model their larger parent</label>
        <label class="row small"><input v-model="settings.graph_enabled" type="checkbox" :disabled="!kb.writable" /> Build the HippoRAG 2 graph (entities, facts, synonym edges)</label>
        <p class="small muted" style="margin:0">Separators, in order: paragraph, line, sentence end, space. Tables and code blocks are never cut. Defaults follow WeKnora: 512 / 80.</p>
        <div class="row" v-if="kb.writable"><button type="button" class="btn danger" @click="delKb"><Trash2 :size="14" /> Delete knowledge base</button><span class="grow" /><button class="btn primary" :disabled="busy">Save settings</button></div>
      </form>
      <div class="card">
        <h2>Retrieval</h2>
        <p class="small muted">Retrieval settings (top-k, RRF weights, PageRank damping) are workspace-wide: see <router-link to="/settings">Models &amp; settings</router-link>.</p>
        <table class="t small"><tbody>
          <tr v-for="(v, k) in settings.retrieval" :key="k"><td class="mono">{{ k }}</td><td class="mono">{{ v }}</td></tr></tbody></table>
      </div>
    </section>

    <section v-if="tab === 'members'" class="card" style="max-width:760px">
      <h2>Who can read and change this knowledge base</h2>
      <p class="small muted">{{ kb.visibility === 'workspace' ? 'Everyone in the workspace can read it.' : 'Only the owner, admins and the members below can read it.' }}
        Write access also needs the editor or admin role. Search filters by this list inside the database query.</p>
      <table class="t"><tbody>
        <tr v-for="(m, i) in members" :key="m.user_id"><td>{{ m.name || users.find((u) => u.id === m.user_id)?.display_name }}</td>
          <td><select v-model="m.permission" :disabled="!kb.writable"><option value="read">Read</option><option value="write">Write</option></select></td>
          <td v-if="kb.writable"><button class="btn sm ghost danger" @click="members.splice(i, 1)"><X :size="14" /></button></td></tr>
        <tr v-if="!members.length"><td class="muted">No members.</td></tr></tbody></table>
      <div v-if="kb.writable" class="row" style="margin-top:12px">
        <select class="grow" @change="(e: any) => { const u = users.find((x) => x.id === e.target.value); if (u && !members.some((m) => m.user_id === u.id)) members.push({ user_id: u.id, permission: 'read', name: u.display_name }); e.target.value = ''; }">
          <option value="">Add a person…</option><option v-for="u in users" :key="u.id" :value="u.id">{{ u.display_name }} ({{ u.role }})</option></select>
        <button class="btn primary" :disabled="busy" @click="saveMembers">Save members</button>
      </div>
    </section>

    <div v-if="adding" class="overlay" @click.self="adding = ''">
      <form v-if="adding === 'text'" class="dialog grid" style="gap:10px" @submit.prevent="addText">
        <h2>Paste text</h2>
        <label class="field">Title <input v-model="text.title" required /></label>
        <label class="field">Text (Markdown headings keep sections together) <textarea v-model="text.content" rows="10" required minlength="20" /></label>
        <div class="row"><span class="grow" /><button type="button" class="btn" @click="adding = ''">Cancel</button><button class="btn primary" :disabled="busy">Add</button></div>
      </form>
      <form v-else class="dialog grid" style="gap:10px" @submit.prevent="addUrl">
        <h2>Import a web page</h2>
        <label class="field">Link <input v-model="url" type="url" placeholder="https://…" required /></label>
        <p class="small muted" style="margin:0">Only public http(s) pages. Private and local network addresses are refused, and each redirect is checked again.</p>
        <div class="row"><span class="grow" /><button type="button" class="btn" @click="adding = ''">Cancel</button><button class="btn primary" :disabled="busy">Import</button></div>
      </form>
    </div>

    <aside v-if="open" class="drawer">
      <div class="row"><h2 class="grow" style="margin:0">{{ open.title }}</h2><button class="btn sm ghost" @click="open = null"><X :size="16" /></button></div>
      <div class="row small muted wrap" style="margin:6px 0 14px"><span class="chip" :class="statusChip(open.status)">{{ open.status }}</span>
        <span>{{ open.source_type.toUpperCase() }}</span><span v-if="open.source_url"><a :href="open.source_url" target="_blank" rel="noopener">source</a></span><span>{{ chunks.length }} chunks</span></div>
      <h3>Processing timeline</h3>
      <div class="stages card" style="margin-bottom:16px">
        <div v-for="(t, i) in open.timeline" :key="i" class="stage"><span class="dot" :class="{ g: t.stage === 'graph', a: t.stage === 'embed' }" />
          <div><strong>{{ stageLabel(t.stage) }}</strong> <span class="muted">{{ t.detail }}</span></div><span class="mono faint">{{ t.ms }} ms</span></div>
      </div>
      <h3>Chunks</h3>
      <div class="grid" style="gap:8px">
        <div v-for="c in chunks" :key="c.id" class="card" style="padding:10px 12px">
          <div class="row small muted"><span class="mono">#{{ c.ord }}</span><span class="chip" :class="c.chunk_type === 'parent' ? 'violet' : ''">{{ c.chunk_type }}</span>
            <span class="grow">{{ c.title }}</span><span v-if="c.facts" class="chip violet">{{ c.facts }} facts</span><span v-if="c.revision" class="chip amber">rev {{ c.revision }}</span>
            <span class="mono faint">{{ c.start_char }}–{{ c.end_char }}</span>
            <button v-if="open.writable && c.chunk_type !== 'parent'" class="btn sm ghost" @click="editing = c.id; draft = c.content"><Pencil :size="13" /></button></div>
          <div v-if="editing === c.id" class="grid" style="gap:6px;margin-top:6px"><textarea v-model="draft" rows="6" />
            <div class="row"><span class="grow" /><button class="btn sm" @click="editing = null">Cancel</button><button class="btn sm primary" @click="saveChunk(c)">Save revision</button></div></div>
          <div v-else class="passage" style="margin-top:6px">{{ c.content }}</div>
        </div>
      </div>
    </aside>
  </div>
  <div v-else-if="error" class="alert crit">{{ error }}</div>
</template>
