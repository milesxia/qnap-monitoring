// Home page settings shared by everyone (title, slogan, clock, search, engines),
// and small signals between the shell and the home page.
import { reactive } from 'vue'
import { apiGet } from './api.js'

export const DEFAULT_HERO = { slogan: true, time: true, date: true, seconds: false, search: true }
export const home = reactive({ page_title: '', slogan: '', hero: { ...DEFAULT_HERO }, search_engines: [], default_engine: '', group_bar: false, docker_panel_profile: null })
// `request` goes up when someone asks for the full-screen display; `on` while it runs.
export const display = reactive({ on: false, request: 0 })
// Cards on the home page, for the search box, and how many containers run.
export const services = reactive({ cards: [], running: 0, stopped: 0, stoppedNames: [], known: false })

export function applyHome(data) {
  home.page_title = data?.page_title || ''
  home.slogan = data?.slogan || ''
  home.hero = { ...DEFAULT_HERO, ...(data?.hero || {}) }
  home.search_engines = Array.isArray(data?.search_engines) ? data.search_engines : []
  home.default_engine = data?.default_engine || home.search_engines[0]?.id || ''
  home.group_bar = Boolean(data?.group_bar)
  if (data && 'docker_panel_profile' in data) home.docker_panel_profile = data.docker_panel_profile || null
}

export async function loadHome() {
  try {
    applyHome(await apiGet('/api/home/settings'))
  } catch {
    // The defaults are fine until the next visit.
  }
}
