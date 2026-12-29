// How the system side of the home page is arranged: which windows, in which order and how wide, and which of the
// main figures. Wide screens and phones each have their own; a phone follows the wide one until it is changed there.
import { computed, ref } from 'vue'
import { appearance } from './appearance.js'
import { FIGURES, WINDOW_IDS } from '../design/designs.js'

export const homeEditing = ref(false)
export const screenKind = ref('wide')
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

// Puts parts of different heights into columns without holes: each goes to the highest free place, in order. A column
// has two halves; a narrow part takes one, and the next narrow one goes beside it. One that
// stays alone gets the whole column with `fill`. `parts` are { span, height }.
export function packParts(parts, columns, gap, fill = false) {
  const ends = Array(columns * 2).fill(0)
  let open = -1 // the free half beside a narrow part
  const places = parts.map(({ span, height }) => {
    const width = Math.min(span, ends.length)
    let at = 0
    let top = Infinity
    if (width === 1 && open >= 0) {
      at = open
      top = ends[at]
    } else {
      for (let start = 0; start + width <= ends.length; start += 2) {
        const need = Math.max(...ends.slice(start, start + Math.max(width, 2)))
        if (need < top) [at, top] = [start, need]
      }
    }
    for (let unit = at; unit < at + width; unit += 1) ends[unit] = top + height + gap
    if (width === 1 && open !== at) {
      open = at + 1
      ends[open] = top // its partner starts level with it
    } else open = -1
    return { unit: at, width, top }
  })
  if (fill) places.forEach((place) => { if (place.width === 1 && !places.some((other) => other !== place && other.width === 1 && other.top === place.top && other.unit === (place.unit ^ 1))) place.width = 2 })
  return { places, height: Math.max(0, ...ends) - (parts.length ? gap : 0) }
}

// Where the two halves are. Phones and upright tablets always have one above the other.
export const PLACES = { wide: [['left', '系统在左'], ['right', '容器在左'], ['top', '系统在上'], ['bottom', '容器在上']], phone: [['top', '系统在上'], ['bottom', '容器在上']] }
export function placeOf(kind) {
  if (kind === 'phone') return appearance.phoneSwap ? 'bottom' : 'top'
  return appearance.homeDirection === 'row' ? (appearance.homeSwap ? 'right' : 'left') : (appearance.homeSwap ? 'bottom' : 'top')
}
export function setPlace(kind, place) {
  if (kind === 'phone') appearance.phoneSwap = place === 'bottom'
  else Object.assign(appearance, { homeDirection: ['left', 'right'].includes(place) ? 'row' : 'column', homeSwap: ['right', 'bottom'].includes(place) })
}
export const swapped = computed(() => (screenKind.value === 'phone' ? appearance.phoneSwap : appearance.homeSwap))
export function swapSides() {
  if (screenKind.value === 'phone') appearance.phoneSwap = !appearance.phoneSwap
  else appearance.homeSwap = !appearance.homeSwap
}

// Cancelling an edit puts everything of it back.
const PARTS = ['systemLayout', 'homeDirection', 'homeSwap', 'phoneSwap']
export const keepArrangement = () => JSON.parse(JSON.stringify(Object.fromEntries(PARTS.map((key) => [key, appearance[key]]))))
export const restoreArrangement = (kept) => Object.assign(appearance, kept)
