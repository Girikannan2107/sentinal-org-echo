<script setup lang="ts">
import { onMounted, ref } from "vue";
import { RotateCw } from "@lucide/vue";
import { api, fmtDate, stageLabel, tickUntilIdle } from "../api";

const docs = ref<any[]>([]); const counts = ref<any>({}); const error = ref(""); const open = ref<string>("");
async function load() { try { const r = await api("/api/jobs"); docs.value = r.documents; counts.value = r.counts; } catch (e: any) { error.value = e.message; } }
onMounted(async () => { await load(); if (counts.value.pending || counts.value.processing) tickUntilIdle(load); });
const chip = (s: string) => ({ ready: "good", failed: "crit", processing: "brand" } as any)[s] || "";
</script>

<template>
  <div class="pagehead">
    <div><h1>Task queue</h1><p>Parsing, chunking, embedding and graph building for every document you can read. On Vercel, work runs in short resumable steps while this page is open.</p></div>
    <div class="actions"><button class="btn" @click="tickUntilIdle(load)"><RotateCw :size="15" /> Continue processing</button></div>
  </div>
  <div class="grid g4" style="margin-bottom:14px">
    <div v-for="s in ['pending', 'processing', 'ready', 'failed']" :key="s" class="card"><div class="stat">{{ counts[s] || 0 }}</div><div class="stat-label" style="text-transform:capitalize">{{ s }}</div></div>
  </div>
  <div v-if="error" class="alert crit">{{ error }}</div>
  <div class="card">
    <table class="t">
      <thead><tr><th>Document</th><th>Knowledge base</th><th>Status</th><th>Steps</th><th>Updated</th></tr></thead>
      <tbody>
        <template v-for="d in docs" :key="d.id">
          <tr style="cursor:pointer" @click="open = open === d.id ? '' : d.id">
            <td>{{ d.title }}</td><td class="small muted">{{ d.kb_name }}</td>
            <td><span class="chip" :class="chip(d.status)">{{ d.status === 'processing' ? stageLabel(d.stage) : d.status }}</span>
              <div v-if="d.error" class="small" style="color:var(--crit)">{{ d.error }}</div></td>
            <td class="small mono">{{ (d.timeline || []).length }} · {{ (d.timeline || []).reduce((a: number, t: any) => a + (t.ms || 0), 0) }} ms</td>
            <td class="small muted">{{ fmtDate(d.updated_at || d.created_at) }}</td>
          </tr>
          <tr v-if="open === d.id"><td colspan="5">
            <div class="stages"><div v-for="(t, i) in d.timeline" :key="i" class="stage"><span class="dot" :class="{ g: t.stage === 'graph' || t.stage === 'synonyms', a: t.stage === 'embed' }" />
              <div><strong>{{ stageLabel(t.stage) }}</strong> <span class="muted">{{ t.detail }}</span></div><span class="mono faint">{{ t.ms }} ms</span></div></div>
          </td></tr>
        </template>
      </tbody>
    </table>
  </div>
</template>
