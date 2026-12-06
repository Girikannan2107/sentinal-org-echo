<script setup lang="ts">
import { onMounted, ref } from "vue";
import { ShieldCheck, ShieldAlert } from "@lucide/vue";
import { api, fmtDate } from "../api";

const entries = ref<any[]>([]); const chain = ref<any>(null); const error = ref("");
onMounted(async () => { try { const r = await api("/api/admin/audit"); entries.value = r.entries; chain.value = r.chain; } catch (e: any) { error.value = e.message; } });
</script>

<template>
  <div class="pagehead"><div><h1>Audit log</h1><p>Every change to users, knowledge bases, documents, settings and keys. Each entry carries the hash of the one before it, so an edited row breaks the chain.</p></div></div>
  <div v-if="error" class="alert crit">{{ error }}</div>
  <div v-if="chain" class="alert" :class="chain.ok ? 'good' : 'crit'" style="margin-bottom:14px;display:flex;gap:8px;align-items:center">
    <component :is="chain.ok ? ShieldCheck : ShieldAlert" :size="16" />
    <span v-if="chain.ok">Hash chain verified: {{ chain.entries }} entries, none altered.</span>
    <span v-else>The chain breaks at entry {{ chain.broken_at }}: a row was changed or removed.</span>
  </div>
  <div class="card"><table class="t">
    <thead><tr><th>#</th><th>When</th><th>Who</th><th>Action</th><th>Target</th><th>Detail</th></tr></thead>
    <tbody><tr v-for="e in entries" :key="e.id"><td class="mono faint">{{ e.id }}</td><td class="small muted" style="white-space:nowrap">{{ fmtDate(e.at) }}</td>
      <td>{{ e.actor }}</td><td><span class="chip brand">{{ e.action }}</span></td><td class="mono small">{{ (e.target || '').slice(0, 12) }}</td>
      <td class="mono small muted">{{ JSON.stringify(e.detail) }}</td></tr></tbody></table></div>
</template>
