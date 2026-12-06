<script setup lang="ts">
import { onMounted, ref } from "vue";
import { UserPlus } from "@lucide/vue";
import { api, fmtDate } from "../api";

const users = ref<any[]>([]); const error = ref(""); const notice = ref(""); const adding = ref(false);
const form = ref({ username: "", display_name: "", role: "viewer", password: "" });
async function load() { users.value = (await api("/api/admin/users")).users; }
onMounted(load);
async function act(fn: () => Promise<any>, ok: string) { error.value = ""; notice.value = ""; try { await fn(); notice.value = ok; await load(); } catch (e: any) { error.value = e.message; } }
const create = () => act(async () => { await api("/api/admin/users", { body: form.value }); adding.value = false; form.value = { username: "", display_name: "", role: "viewer", password: "" }; }, "User created");
const patch = (u: any, body: any) => act(() => api(`/api/admin/users/${u.id}`, { method: "PATCH", body }), "Saved");
</script>

<template>
  <div class="pagehead">
    <div><h1>Users</h1><p>Roles: admins manage everything; editors create and change knowledge bases they own or are members of; viewers only read.</p></div>
    <div class="actions"><button class="btn primary" @click="adding = true"><UserPlus :size="15" /> Add user</button></div>
  </div>
  <div v-if="error" class="alert crit" style="margin-bottom:10px">{{ error }}</div>
  <div v-if="notice" class="alert good" style="margin-bottom:10px">{{ notice }}</div>
  <div class="card"><table class="t">
    <thead><tr><th>User</th><th>Role</th><th>Memberships</th><th>Status</th><th>Created</th></tr></thead>
    <tbody><tr v-for="u in users" :key="u.id">
      <td><strong>{{ u.display_name }}</strong><div class="small mono muted">{{ u.username }}</div></td>
      <td><select :value="u.role" :disabled="u.demo" @change="(e: any) => patch(u, { role: e.target.value })"><option>admin</option><option>editor</option><option>viewer</option></select></td>
      <td class="mono">{{ u.memberships }}</td>
      <td><span v-if="u.demo" class="chip amber">SAMPLE demo account</span>
        <button v-else class="btn sm" :class="{ danger: !u.disabled }" @click="patch(u, { disabled: !u.disabled })">{{ u.disabled ? 'Enable' : 'Disable' }}</button></td>
      <td class="small muted">{{ fmtDate(u.created_at) }}</td></tr></tbody></table></div>
  <div v-if="adding" class="overlay" @click.self="adding = false">
    <form class="dialog grid" style="gap:10px" @submit.prevent="create">
      <h2>Add user</h2>
      <div class="grid g2"><label class="field">Username <input v-model="form.username" required pattern="[a-z0-9._-]+" /></label>
        <label class="field">Display name <input v-model="form.display_name" required /></label></div>
      <div class="grid g2"><label class="field">Role <select v-model="form.role"><option>viewer</option><option>editor</option><option>admin</option></select></label>
        <label class="field">Password (10+ characters) <input v-model="form.password" type="password" required minlength="10" autocomplete="new-password" /></label></div>
      <div class="row"><span class="grow" /><button type="button" class="btn" @click="adding = false">Cancel</button><button class="btn primary">Create</button></div>
    </form>
  </div>
</template>
