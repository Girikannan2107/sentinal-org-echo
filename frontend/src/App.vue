<script setup lang="ts">
import { computed } from "vue";
import { useRoute, useRouter } from "vue-router";
import { LogOut, MessageSquare, Library, FlaskConical, Share2, ListChecks, Gauge, Users, ScrollText, SlidersHorizontal, KeyRound } from "@lucide/vue";
const icons: Record<string, any> = { LogOut, MessageSquare, Library, FlaskConical, Share2, ListChecks, Gauge, Users, ScrollText, SlidersHorizontal, KeyRound };
import { api, session } from "./api";
import { PAGES } from "./router";

const route = useRoute();
const router = useRouter();
const bare = computed(() => route.path === "/login" || !session.user);
const sections = computed(() => {
  const out: Record<string, typeof PAGES[number][]> = {};
  for (const p of PAGES) {
    if (session.user && (p.roles as readonly string[]).includes(session.user.role)) (out[p.section] ||= []).push(p);
  }
  return out;
});
const roleLabel = computed(() => ({ admin: "Admin", editor: "Editor", viewer: "Viewer" } as any)[session.user?.role || ""] || "");
async function logout() {
  await api("/api/auth/logout", { method: "POST" });
  session.user = null;
  router.push("/login");
}
</script>

<template>
  <router-view v-if="bare" />
  <div v-else class="shell">
    <header class="topbar">
      <div class="brandmark"><img src="/logo.svg" width="26" height="26" alt="" /> Sentinel Echo <small>· organisational memory</small></div>
      <div class="spacer" />
      <div class="who">
        <span>{{ session.user?.display_name }}</span><span class="chip amber">{{ roleLabel }}</span>
        <button class="btn sm ghost" style="color:#D4D4D8" @click="logout"><component :is="icons.LogOut" :size="15" /> Sign out</button>
      </div>
    </header>
    <nav class="sidebar">
      <template v-for="(pages, name) in sections" :key="name">
        <div class="section">{{ name }}</div>
        <router-link v-for="p in pages" :key="p.path" :to="p.path">
          <component :is="icons[p.icon]" :size="16" /> {{ p.name }}
        </router-link>
      </template>
      <div class="section">Built on</div>
      <div class="small" style="padding: 0 10px; color: #8B8B93; line-height: 1.6">
        WeKnora pipeline · HippoRAG 2 graph · Supabase Postgres + pgvector · Vercel
      </div>
    </nav>
    <main class="main"><router-view :key="route.path" /></main>
  </div>
</template>
