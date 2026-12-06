import { createRouter, createWebHistory } from "vue-router";
import { api, session } from "./api";

// One table: path, page, who may open it. The sidebar is built from the same list.
export const PAGES = [
  { path: "/chat", name: "Ask", icon: "MessageSquare", section: "Workspace", roles: ["admin", "editor", "viewer"], component: () => import("./views/ChatView.vue") },
  { path: "/kbs", name: "Knowledge bases", icon: "Library", section: "Workspace", roles: ["admin", "editor", "viewer"], component: () => import("./views/KBListView.vue") },
  { path: "/lab", name: "Retrieval Lab", icon: "FlaskConical", section: "Workspace", roles: ["admin", "editor", "viewer"], component: () => import("./views/LabView.vue") },
  { path: "/graph", name: "Knowledge graph", icon: "Share2", section: "Workspace", roles: ["admin", "editor", "viewer"], component: () => import("./views/GraphView.vue") },
  { path: "/tasks", name: "Task queue", icon: "ListChecks", section: "Workspace", roles: ["admin", "editor", "viewer"], component: () => import("./views/TasksView.vue") },
  { path: "/evaluation", name: "Evaluation", icon: "Gauge", section: "Admin", roles: ["admin", "editor", "viewer"], component: () => import("./views/EvalView.vue") },
  { path: "/admin/users", name: "Users", icon: "Users", section: "Admin", roles: ["admin"], component: () => import("./views/UsersView.vue") },
  { path: "/admin/audit", name: "Audit log", icon: "ScrollText", section: "Admin", roles: ["admin"], component: () => import("./views/AuditView.vue") },
  { path: "/settings", name: "Models & settings", icon: "SlidersHorizontal", section: "Admin", roles: ["admin", "editor", "viewer"], component: () => import("./views/SettingsView.vue") },
  { path: "/keys", name: "API keys", icon: "KeyRound", section: "Admin", roles: ["admin", "editor", "viewer"], component: () => import("./views/KeysView.vue") },
] as const;

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/", redirect: "/chat" },
    { path: "/login", component: () => import("./views/LoginView.vue"), meta: { public: true } },
    { path: "/kbs/:id", component: () => import("./views/KBDetailView.vue") },
    { path: "/chat/:id", component: () => import("./views/ChatView.vue") },
    ...PAGES.map((p) => ({ path: p.path, component: p.component, meta: { roles: p.roles } })),
    { path: "/:rest(.*)*", redirect: "/chat" },
  ],
});

router.beforeEach(async (to) => {
  if (!session.ready) {
    try { session.user = (await api("/api/auth/me")).user; } catch { session.user = null; }
    session.ready = true;
  }
  if (to.meta.public) return session.user ? "/chat" : true;
  if (!session.user) return { path: "/login", query: to.fullPath !== "/" ? { next: to.fullPath } : {} };
  const roles = to.meta.roles as readonly string[] | undefined;
  if (roles && !roles.includes(session.user.role)) return "/chat";
  return true;
});
