<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { Play } from "@lucide/vue";
import { api, fmtDate, session, MODES } from "../api";

const runs = ref<any[]>([]); const busy = ref(false); const error = ref(""); const pick = ref(0);
async function load() { runs.value = (await api("/api/eval/runs")).runs; }
onMounted(load);
async function run() {
  busy.value = true; error.value = "";
  try { await api("/api/eval/run", { method: "POST" }); await load(); pick.value = 0; } catch (e: any) { error.value = e.message; } finally { busy.value = false; }
}
const r = computed(() => runs.value[pick.value]?.results);
const best = computed(() => r.value ? Math.max(...Object.values(r.value.retrieval).map((x: any) => x["recall@5"] || 0)) : 0);
</script>

<template>
  <div class="pagehead">
    <div><h1>Evaluation</h1><p>The SAMPLE question set: retrieval per mode, answer behaviour and the permission leak test. Numbers are reported as measured.</p></div>
    <div class="actions">
      <select v-if="runs.length > 1" v-model="pick"><option v-for="(x, i) in runs" :key="x.id" :value="i">{{ fmtDate(x.created_at) }} · {{ x.actor }}</option></select>
      <button v-if="session.user?.role === 'admin'" class="btn primary" :disabled="busy" @click="run"><Play :size="15" /> {{ busy ? 'Running… (about a minute)' : 'Run evaluation' }}</button>
    </div>
  </div>
  <div v-if="error" class="alert crit">{{ error }}</div>
  <div v-if="!r" class="card empty">No runs yet.<span v-if="session.user?.role === 'admin'"> Press "Run evaluation".</span><span v-else> An admin can start one.</span></div>
  <template v-else>
    <div class="grid g4" style="margin-bottom:14px">
      <div class="card"><div class="stat">{{ best }}%</div><div class="stat-label">Best recall@5 across modes</div></div>
      <div class="card"><div class="stat">{{ r.answers.evidence_decision }}%</div><div class="stat-label">Answered vs. declined correctly</div></div>
      <div class="card"><div class="stat">{{ r.answers.key_fact }}%</div><div class="stat-label">Answers containing the key fact</div></div>
      <div class="card"><div class="stat" :style="{ color: r.leaks.leaks ? 'var(--crit)' : 'var(--good)' }">{{ r.leaks.leaks }} / {{ r.leaks.checks }}</div><div class="stat-label">Permission leaks / checks</div></div>
    </div>
    <div class="card" style="margin-bottom:14px">
      <h2>Retrieval by mode</h2>
      <table class="t"><thead><tr><th>Mode</th><th>Questions</th><th>Recall@5</th><th>Hit@5</th><th>MRR</th><th>ms / query</th><th>Missed</th></tr></thead>
        <tbody><tr v-for="m in MODES" :key="m.id"><template v-if="r.retrieval[m.id]">
          <td><strong>{{ m.label }}</strong><div class="small muted">{{ m.hint }}</div></td>
          <td class="mono">{{ r.retrieval[m.id].questions }}</td>
          <td><div class="row"><div class="bar" style="width:90px"><i :style="{ width: r.retrieval[m.id]['recall@5'] + '%' }" /></div><span class="mono">{{ r.retrieval[m.id]['recall@5'] }}</span></div></td>
          <td class="mono">{{ r.retrieval[m.id]['hit@5'] }}</td><td class="mono">{{ r.retrieval[m.id].mrr }}</td><td class="mono">{{ r.retrieval[m.id].ms_per_query }}</td>
          <td class="small">{{ r.retrieval[m.id].missed.join(', ') || '—' }}</td></template></tr></tbody></table>
    </div>
    <div class="grid g2">
      <div class="card"><h2>Setup of this run</h2><table class="t small"><tbody>
        <tr><td>Embedder</td><td class="mono">{{ r.embedder }}</td></tr>
        <tr><td>Answer writer</td><td>{{ r.answers.writer }}</td></tr>
        <tr><td>Graph facts</td><td class="mono">{{ r.graph_facts.facts }} ({{ r.graph_facts.llm_facts }} from a chat model)</td></tr>
        <tr><td>Wrong answers</td><td>{{ r.answers.wrong.join(', ') || '—' }}</td></tr>
        <tr><td>Duration</td><td class="mono">{{ r.seconds }} s</td></tr></tbody></table></div>
      <div class="card"><h2>Leak test</h2><p class="small muted">Every demo user searches a probe from every ready document in every mode. A leak is any hit from a knowledge base that user cannot read.</p>
        <p class="small">{{ r.leaks.users }} users × {{ r.leaks.documents }} documents × {{ r.leaks.modes }} modes = {{ r.leaks.checks }} searches.</p>
        <div v-for="(x, i) in r.leaks.examples" :key="i" class="alert crit small">{{ x.user }} saw {{ x.document }} in {{ x.mode }}</div></div>
    </div>
  </template>
</template>
