// The signed-in user's appearance: design language, light or dark, motion and
// the home page split. Saved with the account, cached in the browser so the
// next visit (and the sign-in page) starts in the right look.
import { computed, reactive, ref, watch } from 'vue'
import { apiGet, apiRequest } from './api.js'
import { DEFAULTS, normalizeAppearance } from '../design/designs.js'

const CACHE = 'qm.appearance'
export const appearance = reactive({ ...DEFAULTS, ...readCache() })
const systemDark = ref(false)
const reducedMotion = ref(false)
let applyingRemote = false
let updatedAt = 0
let timer = 0
let signedIn = false

export const scheme = computed(() => (appearance.scheme === 'auto' ? (systemDark.value ? 'dark' : 'light') : appearance.scheme))
export const motion = computed(() => (reducedMotion.value ? 'off' : appearance.motion))

function readCache() {
  try {
    return normalizeAppearance(JSON.parse(window.localStorage.getItem(CACHE) || 'null'))
  } catch {
    return {}
  }
}

function writeCache() {
  try { window.localStorage.setItem(CACHE, JSON.stringify(appearance)) } catch { /* private window */ }
}

function apply() {
  const root = document.documentElement
  root.dataset.design = appearance.design
  root.dataset.scheme = scheme.value
  root.dataset.motion = motion.value
  root.dataset.tile = appearance.tileSize
  root.style.colorScheme = scheme.value
  const colour = getComputedStyle(root).getPropertyValue('--skin-bg').trim()
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', colour || '#325b74')
}

export function initAppearance() {
  const dark = window.matchMedia('(prefers-color-scheme: dark)')
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)')
  systemDark.value = dark.matches
  reducedMotion.value = reduced.matches
  dark.addEventListener('change', (event) => { systemDark.value = event.matches })
  reduced.addEventListener('change', (event) => { reducedMotion.value = event.matches })
  // Nothing moves while the tab is in the background.
  const pause = () => { document.documentElement.toggleAttribute('data-paused', document.visibilityState !== 'visible') }
  document.addEventListener('visibilitychange', () => {
    pause()
    if (signedIn && document.visibilityState === 'visible') loadAppearance()
  })
  pause()
  apply()
  watch([appearance, scheme, motion], () => {
    apply()
    writeCache()
    if (signedIn && !applyingRemote) {
      window.clearTimeout(timer)
      timer = window.setTimeout(save, 300)
    }
  }, { deep: true, flush: 'sync' })
}

async function save() {
  timer = 0
  try {
    const result = await apiRequest('/api/auth/appearance', { method: 'PUT', body: { preferences: { ...appearance } } })
    updatedAt = Number(result?.updated_at || updatedAt)
  } catch (error) {
    console.warn('appearance not saved', error)
  }
}

// Called after sign-in and whenever the tab comes back: another device may have changed it.
export async function loadAppearance() {
  signedIn = true
  if (timer) return
  try {
    const remote = await apiGet('/api/auth/appearance')
    const stamp = Number(remote?.updated_at || 0)
    if (!remote?.configured || (updatedAt && stamp <= updatedAt)) return
    updatedAt = stamp
    applyingRemote = true
    Object.assign(appearance, normalizeAppearance(remote.preferences))
    applyingRemote = false
  } catch (error) {
    console.warn('appearance not loaded', error)
  }
}

export function forgetAppearance() {
  signedIn = false
  updatedAt = 0
  window.clearTimeout(timer)
  timer = 0
}
