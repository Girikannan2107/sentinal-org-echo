<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { Plus, Lock, Globe, FileText, HelpCircle, Share2 } from "@lucide/vue";
import { api, session, type KB } from "../api";

const list = ref<KB[]>([]); const error = ref(""); const creating = ref(false);
const form = ref({ name: "", description: "", kind: "document", visibility: "restricted" });
const router = useRouter();
async function load() { try { list.value = (await api("/api/kbs")).knowledge_bases; } catch (e: any) { error.value = e.message; } }
onMounted(load);
async function create() {
  try {
    const r = await api("/api/kbs", { body: form.value });
    creating.value = false; router.push(`/kbs/${r.id}`);
  } catch (e: any) { error.value = e.message; }
}
</script>

<template>
  <div class="pagehead">
    <div><h1>Knowledge bases</h1><p>Document and FAQ bases. You see the ones that are workspace-wide or shared with you.</p></div>
    <div class="actions"><button v-if="session.user?.role !== 'viewer'" class="btn primary" @click="creating = true"><Plus :size="16" /> New knowledge base</button></div>
  </div>
  <div v-if="error" class="alert crit">{{ error }}</div>
  <div class="grid g3">
    <router-link v-for="kb in list" :key="kb.id" :to="`/kbs/${kb.id}`" class="card" style="color:inherit;text-decoration:none;display:grid;gap:10px">
      <div class="row">
        <component :is="kb.kind === 'faq' ? HelpCircle : FileText" :size="18" color="#1E3A5F" />
        <strong class="grow">{{ kb.name }}</strong>
        <span class="chip" :class="kb.visibility === 'workspace' ? 'good' : 'warn'">
          <component :is="kb.visibility === 'workspace' ? Globe : Lock" :size="11" /> {{ kb.visibility === 'workspace' ? 'Workspace' : 'Restricted' }}
        </span>
      </div>
      <div class="small muted" style="min-height:38px">{{ kb.description || "No description" }}</div>
      <div class="row small muted wrap">
        <span v-if="kb.kind === 'document'"><b class="mono">{{ kb.documents }}</b> documents</span>
        <span><b class="mono">{{ kb.chunks }}</b> {{ kb.kind === 'faq' ? 'entries' : 'chunks' }}</span>
        <span v-if="kb.kind === 'document'"><Share2 :size="11" /> <b class="mono">{{ kb.entities }}</b> entities · <b class="mono">{{ kb.facts }}</b> facts</span>
      </div>
      <div class="row small">
        <span v-if="kb.processing" class="chip brand">{{ kb.processing }} processing</span>
        <span v-if="kb.failed" class="chip crit">{{ kb.failed }} failed</span>
        <span v-if="kb.sample" class="chip">SAMPLE</span>
        <span class="chip" :class="kb.writable ? 'brand' : ''">{{ kb.writable ? 'You can edit' : 'Read only' }}</span>
      </div>
    </router-link>
  </div>

  <div v-if="creating" class="overlay" @click.self="creating = false">
    <form class="dialog grid" style="gap:12px" @submit.prevent="create">
      <h2>New knowledge base</h2>
      <label class="field">Name <input v-model="form.name" required minlength="2" /></label>
      <label class="field">Description <textarea v-model="form.description" rows="2" /></label>
      <div class="grid g2">
        <label class="field">Type
          <select v-model="form.kind"><option value="document">Documents</option><option value="faq">FAQ</option></select></label>
        <label class="field">Who can read
          <select v-model="form.visibility"><option value="restricted">Restricted: owner and members</option><option value="workspace">Workspace: everyone</option></select></label>
      </div>
      <div class="row"><span class="grow" /><button type="button" class="btn" @click="creating = false">Cancel</button><button class="btn primary">Create</button></div>
    </form>
  </div>
</template>
