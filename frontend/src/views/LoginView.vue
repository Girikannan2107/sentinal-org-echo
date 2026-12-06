<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { api, session } from "../api";

const username = ref(""); const password = ref(""); const error = ref(""); const busy = ref(false);
const demo = ref<{ username: string; display_name: string; role: string; password: string }[]>([]);
const router = useRouter(); const route = useRoute();
onMounted(async () => { try { demo.value = (await api("/api/auth/demo")).accounts; } catch (e: any) { error.value = e.message; } });
async function submit() {
  busy.value = true; error.value = "";
  try {
    session.user = (await api("/api/auth/login", { body: { username: username.value, password: password.value } })).user;
    router.push((route.query.next as string) || "/chat");
  } catch (e: any) { error.value = e.message; } finally { busy.value = false; }
}
function pick(a: { username: string; password: string }) { username.value = a.username; password.value = a.password; }
</script>

<template>
  <div class="login">
    <section class="hero">
      <div class="row"><img src="/logo.svg" width="38" height="38" alt="" /><strong style="font-size:17px;color:#fff">Sentinel Echo</strong></div>
      <div>
        <h1>The organisational memory<br />of your incubation hub.</h1>
        <p style="color:#A1A1AA;max-width:470px">A WeKnora-style knowledge base with a HippoRAG 2 memory graph, on Supabase and Vercel.
          Every answer cites its sources, and every search is limited to what your role may read.</p>
        <ul>
          <li>Upload PDF, Word, PowerPoint, Excel, CSV, HTML, e-mail or a web link</li>
          <li>Hybrid search: pgvector + BM25 on Postgres, fused with reciprocal rank fusion</li>
          <li>Entity graph with Personalized PageRank for multi-hop questions</li>
          <li>Retrieval Lab and a built-in evaluation with a leak test</li>
        </ul>
      </div>
      <p class="small" style="color:#71717A">All documents, people and startups in the demo are SAMPLE data.</p>
    </section>
    <section class="form">
      <form class="card" style="width:min(430px,92vw);padding:26px" @submit.prevent="submit">
        <h2 style="font-size:18px">Sign in</h2>
        <div class="grid" style="gap:10px;margin:14px 0">
          <label class="field">Username <input v-model="username" autocomplete="username" required /></label>
          <label class="field">Password <input v-model="password" type="password" autocomplete="current-password" required /></label>
          <div v-if="error" class="alert crit">{{ error }}</div>
          <button class="btn primary" :disabled="busy" style="justify-content:center">{{ busy ? "Signing in…" : "Sign in" }}</button>
        </div>
        <template v-if="demo.length">
          <div class="small muted" style="margin:14px 0 8px">Demo accounts (SAMPLE workspace) — click to fill</div>
          <div class="demo-acc">
            <button v-for="a in demo" :key="a.username" type="button" @click="pick(a)">
              <strong>{{ a.username }}</strong> <span class="chip" :class="a.role === 'admin' ? 'amber' : a.role === 'editor' ? 'brand' : ''">{{ a.role }}</span>
              <div class="small muted">{{ a.display_name }}</div>
            </button>
          </div>
          <div class="small faint" style="margin-top:8px">Password for every demo account: <code>{{ demo[0].password }}</code></div>
        </template>
      </form>
    </section>
  </div>
</template>
