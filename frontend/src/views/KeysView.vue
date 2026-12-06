<script setup lang="ts">
import { onMounted, ref } from "vue";
import { KeyRound, Trash2 } from "@lucide/vue";
import { api, fmtDate, session } from "../api";

const keys = ref<any[]>([]); const name = ref(""); const scope = ref("read"); const fresh = ref(""); const error = ref("");
async function load() { keys.value = (await api("/api/keys")).keys; }
onMounted(load);
async function create() { error.value = ""; try { fresh.value = (await api("/api/keys", { body: { name: name.value, scope: scope.value } })).key; name.value = ""; await load(); } catch (e: any) { error.value = e.message; } }
async function revoke(k: any) { if (confirm(`Revoke "${k.name}"?`)) { await api(`/api/keys/${k.id}`, { method: "DELETE" }); await load(); } }
const origin = location.origin;
</script>

<template>
  <div class="pagehead"><div><h1>API keys</h1><p>Search from scripts and other tools. A key sees exactly what you can see; only its hash is stored.</p></div></div>
  <div v-if="error" class="alert crit" style="margin-bottom:10px">{{ error }}</div>
  <div v-if="fresh" class="alert warn" style="margin-bottom:10px">Copy this key now; it is not shown again: <code style="user-select:all">{{ fresh }}</code></div>
  <div class="grid" style="grid-template-columns: 1fr 380px; align-items:start">
    <div class="card"><table class="t"><thead><tr><th>Name</th><th>Key</th><th>Scope</th><th>Last used</th><th>Created</th><th /></tr></thead>
      <tbody><tr v-for="k in keys" :key="k.id"><td>{{ k.name }}</td><td class="mono">{{ k.prefix }}…</td><td><span class="chip">{{ k.scope }}</span></td>
        <td class="small muted">{{ fmtDate(k.last_used) || 'never' }}</td><td class="small muted">{{ fmtDate(k.created_at) }}</td>
        <td><button class="btn sm ghost danger" @click="revoke(k)"><Trash2 :size="14" /></button></td></tr>
        <tr v-if="!keys.length"><td colspan="6" class="empty">No keys.</td></tr></tbody></table></div>
    <div class="grid" style="gap:14px">
      <form class="card grid" style="gap:10px" @submit.prevent="create">
        <h2><KeyRound :size="15" /> New key</h2>
        <label class="field">Name <input v-model="name" required minlength="2" placeholder="e.g. Notebook" /></label>
        <label class="field">Scope <select v-model="scope"><option value="read">read</option><option value="write" :disabled="session.user?.role === 'viewer'">write</option></select></label>
        <button class="btn primary">Create key</button>
      </form>
      <div class="card"><h3>Example</h3>
        <pre class="passage mono" style="font-size:11.5px">curl -s {{ origin }}/api/v1/search \
  -H "X-API-Key: soe_…" \
  -H "Content-Type: application/json" \
  -d '{"query": "LoRa vs Wi-Fi", "mode": "hybrid_graph"}'</pre></div>
    </div>
  </div>
</template>
