import { createRouter, createWebHistory } from 'vue-router'
import AppShell from './shell/AppShell.vue'
import HomePage from './home/HomePage.vue'
import { CONTAINER_PAGES, OLD_ADDRESSES, SETTINGS } from './shell/nav.js'

// Only the home page is in the first download; everything else loads when opened.
const PAGES = {
  docker: () => import('./admin/pages/DockerPage.vue'),
  compose: () => import('./admin/pages/ComposePage.vue'),
  automation: () => import('./admin/pages/AutomationPage.vue'),
  navigation: () => import('./admin/pages/NavigationPage.vue'),
  integrations: () => import('./admin/pages/IntegrationsPage.vue'),
  notifications: () => import('./admin/pages/NotificationsPage.vue'),
  users: () => import('./admin/pages/UsersPage.vue'),
  security: () => import('./admin/pages/SecurityPage.vue'),
  mounts: () => import('./admin/pages/MountsPage.vue'),
  logs: () => import('./admin/pages/LogsPage.vue'),
  system: () => import('./settings/SystemPage.vue'),
  status: () => import('./admin/AdminOverview.vue'),
  history: () => import('./settings/HistoryPage.vue'),
  appearance: () => import('./settings/AppearancePage.vue'),
  homeOptions: () => import('./settings/HomeOptionsPage.vue'),
  autoCards: () => import('./settings/AutoCardsPage.vue'),
}

// Older pages are one long sheet; the others bring their own panels.
const SHEETS = new Set(['automation', 'navigation', 'integrations', 'notifications', 'users', 'security', 'mounts', 'logs', 'status'])
const child = (item) => ({
  path: item.path,
  component: PAGES[item.page],
  props: item.props ? { ...item.props } : false,
  meta: { title: item.title, role: item.role, sheet: SHEETS.has(item.page) },
})

export const routes = [
  {
    path: '/',
    component: AppShell,
    children: [
      { path: '', name: 'home', component: HomePage, meta: { title: '首页', home: true }, beforeEnter: (to) => {
        // App shortcuts of earlier versions opened /?page=history.
        if (to.query.page === 'history') return { path: '/monitor', query: { range: '24h' } }
        if (to.query.open === 'settings') return '/settings'
        return true
      } },
      { path: 'monitor', component: () => import('./monitor/MonitorPage.vue'), meta: { title: '监控' } },
      { path: 'containers', component: () => import('./shell/ContainersLayout.vue'), meta: { role: 'operator' }, children: CONTAINER_PAGES.map(child) },
      { path: 'nodes', component: () => import('./shell/NodesLayout.vue'), meta: { title: '节点', role: 'operator' } },
      { path: 'settings', component: () => import('./shell/SettingsLayout.vue'), redirect: '/settings/appearance', children: SETTINGS.flatMap((section) => section.pages).map(child) },
      { path: 'account', component: () => import('./settings/AccountPage.vue'), meta: { title: '我的账号' } },
    ],
  },
  { path: '/display/:token', component: () => import('./DisplayClaim.vue') },
  ...Object.entries(OLD_ADDRESSES).map(([path, redirect]) => ({ path, redirect: (to) => ({ path: redirect, query: to.query }) })),
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

export default createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior: (to, from, saved) => saved || { top: 0 },
})
