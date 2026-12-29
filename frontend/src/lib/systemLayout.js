// How the system side of the home page is arranged: which windows, in which order and how wide, and which of the
// main figures. Wide screens and phones each have their own; a phone follows the wide one until it is changed there.
import { computed, ref, shallowRef } from 'vue'
import { appearance } from './appearance.js'
import { FIGURES, WINDOW_IDS } from '../design/designs.js'

export const homeEditing = ref(false)
export const screenKind = ref('wide')
// Set by the containers' side, which keeps the edit; the system side can be the only one on a phone's screen.
export const editActions = shallowRef({ start() {}, finish() {}, cancel() {} })
export const SIZES = [['narrow', '窄'], ['auto', '标准'], ['wide', '整宽']]
export const FIGURE_NAMES = { time: '时间', cpu: 'CPU', memory: '内存', heat: '温度', storage: '存储', network: '网络' }
// Only these designs show how full the storage is among the main figures.
export const figuresOf = (design) => FIGURES.filter((id) => id !== 'storage' || ['type', 'dots', 'keys'].includes(design))

const arrangement = computed(() => appearance.systemLayout[screenKind.value] || appearance.systemLayout.wide)
export const shownWindows = computed(() => arrangement.value.order)
export const hiddenWindows = computed(() => WINDOW_IDS.filter((id) => !arrangement.value.order.includes(id)))
export const windowSize = (id) => arrangement.value.sizes[id] || 'auto'
export const figureShown = (id) => !arrangement.value.hidden.includes(id)
export const someHidden = computed(() => arrangement.value.hidden.length > 0)

function change(edit) {
  const next = JSON.parse(JSON.stringify(arrangement.value))
  edit(next)
  appearance.systemLayout = { ...appearance.systemLayout, [screenKind.value]: next }
}
export const resizeWindow = (id, size) => change((next) => { if (size === 'auto') delete next.sizes[id]; else next.sizes[id] = size })
export const hideWindow = (id) => change((next) => { next.order = next.order.filter((item) => item !== id) })
export const showWindow = (id) => change((next) => { if (!next.order.includes(id)) next.order = id === 'main' ? [id, ...next.order] : [...next.order, id] })
export const toggleFigure = (id) => change((next) => { next.hidden = next.hidden.includes(id) ? next.hidden.filter((item) => item !== id) : [...next.hidden, id] })
export function moveWindow(id, to) {
  const from = arrangement.value.order.indexOf(id)
  if (from < 0 || to < 0 || to >= arrangement.value.order.length || from === to) return
  change((next) => { next.order.splice(from, 1); next.order.splice(to, 0, id) })
}
export function resetSystem() {
  appearance.systemLayout = screenKind.value === 'phone' ? { ...appearance.systemLayout, phone: null } : { ...appearance.systemLayout, wide: { order: [...WINDOW_IDS], sizes: {}, hidden: [] } }
}

// Where the two halves are. Phones and upright tablets have one above the other, or show one at a time.
export const PLACES = { wide: [['left', '系统在左'], ['right', '容器在左'], ['top', '系统在上'], ['bottom', '容器在上']], phone: [['top', '系统在上'], ['bottom', '容器在上'], ['system', '单屏，先看系统'], ['services', '单屏，先看容器']] }
export function placeOf(kind) {
  if (kind === 'phone') return appearance.phoneView === 'single' ? (appearance.phoneSwap ? 'services' : 'system') : (appearance.phoneSwap ? 'bottom' : 'top')
  return appearance.homeDirection === 'row' ? (appearance.homeSwap ? 'right' : 'left') : (appearance.homeSwap ? 'bottom' : 'top')
}
export function setPlace(kind, place) {
  if (kind === 'phone') Object.assign(appearance, { phoneSwap: ['bottom', 'services'].includes(place), phoneView: ['system', 'services'].includes(place) ? 'single' : 'split' })
  else Object.assign(appearance, { homeDirection: ['left', 'right'].includes(place) ? 'row' : 'column', homeSwap: ['right', 'bottom'].includes(place) })
}
export const swapped = computed(() => (screenKind.value === 'phone' ? appearance.phoneSwap : appearance.homeSwap))
export function swapSides() {
  if (screenKind.value === 'phone') appearance.phoneSwap = !appearance.phoneSwap
  else appearance.homeSwap = !appearance.homeSwap
}

// Cancelling an edit puts everything of it back.
const PARTS = ['systemLayout', 'homeDirection', 'homeSwap', 'phoneSwap', 'phoneView']
export const keepArrangement = () => JSON.parse(JSON.stringify(Object.fromEntries(PARTS.map((key) => [key, appearance[key]]))))
export const restoreArrangement = (kept) => Object.assign(appearance, kept)

// One part at a time: which one is on screen. The first one after opening the page, then the one last looked at.
const PART = 'qm-phone-part'
const stored = () => { try { const part = sessionStorage.getItem(PART); return ['system', 'services'].includes(part) ? part : '' } catch { return '' } }
const chosen = ref(stored())
export const phonePart = computed(() => chosen.value || (appearance.phoneSwap ? 'services' : 'system'))
export function showPart(part) {
  chosen.value = part
  try { sessionStorage.setItem(PART, part) } catch { /* private window */ }
}
