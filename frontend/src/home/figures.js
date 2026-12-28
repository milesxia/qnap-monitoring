// Everything the six system panels print, so they differ only in how they draw it.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { uiLocale } from '../i18n/index.js'
import { home, services } from '../lib/home.js'
import { series, summary, system } from '../lib/metrics.js'

const UNITS = ['B/s', 'KB/s', 'MB/s', 'GB/s']
export function rateParts(value) {
  if (value === null || value === undefined) return ['—', '']
  let size = Math.max(0, Number(value))
  let unit = 0
  while (size >= 1000 && unit < UNITS.length - 1) {
    size /= 1024
    unit += 1
  }
  return [size >= 100 || unit === 0 ? String(Math.round(size)) : size.toFixed(1), UNITS[unit]]
}
const CAPACITY = ['B', 'KB', 'MB', 'GB', 'TB', 'PB']
export function capacityParts(value) {
  if (value === null || value === undefined) return ['—', '']
  let size = Number(value)
  let unit = 0
  while (size >= 1000 && unit < CAPACITY.length - 1) {
    size /= 1024
    unit += 1
  }
  return [size >= 100 || Number.isInteger(size) ? String(Math.round(size)) : size.toFixed(1), CAPACITY[unit]]
}
// "13.5 / 21.8 TB", or both units when they differ.
export function usedOfTotal(used, total) {
  if (used === null || used === undefined || !total) return '—'
  const [a, unitA] = capacityParts(used)
  const [b, unitB] = capacityParts(total)
  return unitA === unitB ? `${a} / ${b} ${unitB}` : `${a} ${unitA} / ${b} ${unitB}`
}
const whole = (value) => (value === null || value === undefined ? '—' : String(Math.round(value)))
const tenth = (value) => (value === null || value === undefined ? '—' : Number(value).toFixed(1))

export function useFigures() {
  const now = ref(new Date())
  let timer = 0
  const restart = () => {
    window.clearInterval(timer)
    now.value = new Date()
    timer = window.setInterval(() => { now.value = new Date() }, home.hero.seconds ? 1000 : 5000)
  }
  watch(() => home.hero.seconds, restart)
  onMounted(restart)
  onBeforeUnmount(() => window.clearInterval(timer))

  const figures = computed(() => {
    const s = system.value
    return {
      cpu: whole(s.cpu), memory: tenth(s.memory), temp: whole(s.temp), fan: s.fan === null ? '—' : String(Math.round(s.fan)), hasFan: s.fan !== null,
      down: rateParts(s.rx), up: rateParts(s.tx), storage: whole(s.storage), storageText: usedOfTotal(s.storageUsed, s.storageTotal), memoryText: usedOfTotal(s.memoryUsed, s.memoryTotal),
      disks: s.disks.map((disk, index) => ({ ...disk, text: disk.temp === null ? disk.health.label : `${Math.round(disk.temp)} °C`, short: disk.temp === null ? '—' : `${Math.round(disk.temp)}°`, delay: `${index * -0.7}s` })),
    }
  })
  const time = computed(() => (home.hero.time ? now.value.toLocaleTimeString(uiLocale(), { hour: '2-digit', minute: '2-digit', ...(home.hero.seconds ? { second: '2-digit' } : {}), hour12: false }) : ''))
  const date = computed(() => (home.hero.date ? now.value.toLocaleDateString(uiLocale(), { month: 'long', day: 'numeric', weekday: 'long' }) : ''))
  // One sentence about the containers; names the stopped one when there is only one.
  const state = computed(() => {
    if (!services.known) return ''
    if (!services.stopped) return `${services.running} 个容器都在运行`
    return `${services.running} 个在运行，${services.stopped} 个已停止`
  })
  const tick = computed(() => Number(summary.value?.server_time || 0))
  return { s: system, f: figures, series, time, date, state, tick, now }
}
