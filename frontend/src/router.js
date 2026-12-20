import { createRouter, createWebHistory } from 'vue-router'
import DashboardApp from './App.vue'
import { ADMIN_MODULES } from './admin/modules.js'

// The admin shell is split into its own chunks so the dashboard bundle
// does not grow.
const AdminShell = () => import('./admin/AdminShell.vue')
const AdminOverview = () => import('./admin/AdminOverview.vue')
const AdminModulePending = () => import('./admin/AdminModulePending.vue')
const MODULE_PAGES = {
  docker: () => import('./admin/pages/DockerPage.vue'),
  nodes: () => import('./admin/pages/NodesPage.vue'),
  users: () => import('./admin/pages/UsersPage.vue'),
  notifications: () => import('./admin/pages/NotificationsPage.vue'),
  system: () => import('./admin/pages/SystemPage.vue'),
  security: () => import('./admin/pages/SecurityPage.vue'),
  compose: () => import('./admin/pages/ComposePage.vue'),
  navigation: () => import('./admin/pages/NavigationPage.vue'),
  integrations: () => import('./admin/pages/IntegrationsPage.vue'),
  automation: () => import('./admin/pages/AutomationPage.vue'),
  mounts: () => import('./admin/pages/MountsPage.vue'),
  logs: () => import('./admin/pages/LogsPage.vue'),
  homesettings: () => import('./admin/pages/HomeSettingsPage.vue'),
}

export const routes = [
  { path: '/', name: 'dashboard', component: DashboardApp },
  {
    path: '/admin',
    component: AdminShell,
    children: [
      { path: '', name: 'admin-overview', component: AdminOverview, meta: { title: '概览' } },
      ...ADMIN_MODULES.map((module) => ({
        path: module.path,
        name: `admin-${module.key}`,
        component: MODULE_PAGES[module.page || module.key] || AdminModulePending,
        props: module.section ? { section: module.section } : false,
        meta: { title: module.title, moduleKey: module.key },
      })),
    ],
  },
  { path: '/display/:token', name: 'display-claim', component: () => import('./DisplayClaim.vue') },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

export default createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior: () => ({ top: 0 }),
})
