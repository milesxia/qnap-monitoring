// Applies the signed-in user's theme to whichever part of the app is open:
// the admin scope under /admin, the dashboard scope everywhere else. The
// wallpaper lives in one fixed layer behind the app, outside Vue.
import { apiGet } from '../lib/api.js'
import { createEffect } from './effects.js'
import { animates, effectiveWallpaper, normalizeTheme, paletteColors, themeVariables, wallpaperUrl } from './theme.js'
import './theme.css'

const VARS = ['--skin-accent', '--skin-accent-hover', '--skin-blur', '--skin-radius', '--skin-surface', '--skin-surface-strong', '--skin-sidebar']
const RELOAD_AFTER_MS = 60000
const state = { theme: normalizeTheme(null), scope: 'dashboard', preview: null, loadedAt: 0, key: '', layer: null, effect: null, video: null, motion: false }
let reducedQuery = null
let mobileQuery = null

function root() {
  return document.documentElement
}

function current() {
  return state.preview || state.theme[state.scope]
}

function ensureLayer() {
  if (state.layer?.isConnected) return state.layer
  const layer = document.createElement('div')
  layer.id = 'qm-wallpaper'
  layer.setAttribute('aria-hidden', 'true')
  layer.innerHTML = '<div class="qm-wp-content"></div><div class="qm-wp-dim"></div>'
  document.body.prepend(layer)
  state.layer = layer
  return layer
}

function clearContent() {
  state.effect?.destroy()
  state.effect = null
  state.video?.pause()
  state.video = null
  const content = state.layer?.querySelector('.qm-wp-content')
  if (content) content.replaceChildren()
}

function removeLayer() {
  clearContent()
  state.layer?.remove()
  state.layer = null
  state.key = ''
  delete root().dataset.wallpaper
}

function build(content, wallpaper, colors, motion) {
  const url = wallpaper.kind === 'url' ? wallpaper.url : wallpaperUrl(wallpaper.asset)
  if ((wallpaper.kind === 'image' || wallpaper.kind === 'url') && url) {
    const media = document.createElement('div')
    media.className = 'qm-wp-media'
    media.style.backgroundImage = `url("${url}")`
    content.append(media)
  } else if (wallpaper.kind === 'video' && url) {
    const video = document.createElement('video')
    video.className = 'qm-wp-media'
    video.muted = true
    video.loop = true
    video.playsInline = true
    video.setAttribute('playsinline', '')
    video.preload = motion ? 'auto' : 'metadata'
    // Still videos show their first frame, which iOS only paints with a start time.
    video.src = motion ? url : `${url}#t=0.1`
    content.append(video)
    state.video = video
    if (motion) video.play().catch(() => {})
  } else if (wallpaper.kind === 'gradient') {
    const gradient = document.createElement('div')
    gradient.className = `qm-wp-gradient${motion ? '' : ' still'}`
    colors.forEach((color, index) => gradient.style.setProperty(`--wp-c${index + 1}`, color))
    content.append(gradient)
  } else if (wallpaper.kind === 'particles' || wallpaper.kind === 'stars') {
    const canvas = document.createElement('canvas')
    canvas.className = 'qm-wp-canvas'
    content.append(canvas)
    state.effect = createEffect(wallpaper.kind, canvas, colors)
    if (motion && document.visibilityState === 'visible') state.effect.start()
    else state.effect.still()
  }
}

function renderWallpaper(chosen, accent, force) {
  const wallpaper = effectiveWallpaper(chosen, mobileQuery?.matches)
  if (wallpaper.kind === 'none') {
    removeLayer()
    return
  }
  const motion = animates({ wallpaper, reducedMotion: reducedQuery?.matches, mobile: mobileQuery?.matches })
  const colors = paletteColors(wallpaper.palette, accent)
  const layer = ensureLayer()
  root().dataset.wallpaper = wallpaper.kind
  layer.style.setProperty('--wp-dim', String(wallpaper.dim / 100))
  layer.style.setProperty('--wp-blur', `${wallpaper.blur}px`)
  const key = JSON.stringify([wallpaper.kind, wallpaper.asset, wallpaper.url, colors, motion])
  if (key === state.key && !force) return
  clearContent()
  state.key = key
  state.motion = motion
  build(layer.querySelector('.qm-wp-content'), wallpaper, colors, motion)
}

export function applyTheme(force = false) {
  if (typeof document === 'undefined') return
  const scope = current()
  const element = root()
  for (const name of VARS) element.style.removeProperty(name)
  const computed = getComputedStyle(element)
  const base = {
    surface: computed.getPropertyValue('--skin-surface').trim(),
    surfaceStrong: computed.getPropertyValue('--skin-surface-strong').trim(),
    sidebar: computed.getPropertyValue('--skin-sidebar').trim(),
  }
  for (const [name, value] of Object.entries(themeVariables(scope, base))) element.style.setProperty(name, value)
  element.dataset.iconShape = scope.icon_shape || 'rounded'
  renderWallpaper(scope.wallpaper, scope.accent || computed.getPropertyValue('--skin-accent').trim(), force)
}

export async function reloadTheme() {
  state.loadedAt = Date.now()
  try {
    const data = await apiGet('/api/auth/appearance')
    state.theme = normalizeTheme(data?.preferences?.theme)
  } catch {
    state.theme = normalizeTheme(null)
  }
  applyTheme()
  return state.theme
}

export function getTheme() {
  return JSON.parse(JSON.stringify(state.theme))
}

export function setTheme(theme) {
  state.theme = normalizeTheme(theme)
  state.loadedAt = Date.now()
  applyTheme()
}

// Signed out: back to the plain skin.
export function resetTheme() {
  state.theme = normalizeTheme(null)
  state.preview = null
  applyTheme()
}

export function previewTheme(scope) {
  state.preview = scope
  applyTheme()
}

export function clearPreview() {
  if (!state.preview) return
  state.preview = null
  applyTheme()
}

function setScope(scope) {
  if (scope === state.scope) return
  state.scope = scope
  applyTheme()
}

function onVisibility() {
  const visible = document.visibilityState === 'visible'
  if (state.motion) {
    if (visible) {
      state.effect?.start()
      state.video?.play().catch(() => {})
    } else {
      state.effect?.stop()
      state.video?.pause()
    }
  }
  if (visible && Date.now() - state.loadedAt > RELOAD_AFTER_MS && !state.preview) reloadTheme()
}

export function initTheme(router) {
  reducedQuery = window.matchMedia('(prefers-reduced-motion: reduce)')
  mobileQuery = window.matchMedia('(max-width: 760px)')
  reducedQuery.addEventListener('change', () => applyTheme(true))
  mobileQuery.addEventListener('change', () => applyTheme(true))
  document.addEventListener('visibilitychange', onVisibility)
  // The dashboard and the admin switch skins by setting data-skin; the
  // opacity override depends on the skin's own surface colours.
  new MutationObserver(() => applyTheme()).observe(root(), { attributes: true, attributeFilter: ['data-skin'] })
  state.scope = window.location.pathname.startsWith('/admin') ? 'admin' : 'dashboard'
  router.afterEach((to) => setScope(to.path.startsWith('/admin') ? 'admin' : 'dashboard'))
  reloadTheme()
}
