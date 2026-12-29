<script setup>
// The large card of a connected service: Emby with its library and who is watching,
// MoviePilot with downloads and subscriptions, downloaders with their transfers.
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { apiRequest } from '../lib/api.js'
import { formatBytes, formatRelative } from '../lib/format.js'
import { notify } from '../lib/toast.js'
import { uiLocale } from '../i18n/index.js'
import CardIcon from './CardIcon.vue'
import { usedOfTotal } from './figures.js'

const props = defineProps({ card: { type: Object, required: true }, live: { type: Object, required: true }, url: { type: String, default: '' }, acting: { type: String, default: '' }, target: { type: String, default: '_blank' } })
const emit = defineEmits(['changed', 'open', 'sized'])
const box = ref(null)
let watcher = null
onMounted(() => {
  const measure = () => {
    if (!box.value) return
    const gap = parseFloat(getComputedStyle(box.value.parentElement).columnGap) || 12
    const rows = Math.ceil(box.value.offsetHeight + gap)
    box.value.style.setProperty('--rows', rows)
    if (box.value.offsetHeight) emit('sized', rows)
  }
  measure()
  watcher = new ResizeObserver(measure)
  watcher.observe(box.value)
})
onUnmounted(() => watcher?.disconnect())
const widget = computed(() => props.live.widget)
const broken = reactive(new Set())
const busy = reactive(new Set())
const STATES = { online: ['ok', '在线'], degraded: ['warn', '部分数据没有读到'], offline: ['bad', '连不上'], unknown: ['muted', '正在连接'] }
const state = computed(() => (props.acting ? ['warn', props.acting] : STATES[props.live.state] || STATES.unknown))
const picture = (token) => (token && !broken.has(token) ? `/api/desktop/images/${encodeURIComponent(props.live.instance_id)}/${token}` : '')
const figure = (stat) => {
  if (stat.unit === 'B/s') return `${formatBytes(stat.value)}/s`
  if (stat.unit === 'B') return formatBytes(stat.value)
  return `${Number(stat.value).toLocaleString()}${{ '%': '%', '°C': '°C', ms: ' ms', h: ' h' }[stat.unit] || ''}`
}
const TROUBLE = ['problems', 'offline', 'down_count', 'failed']
const day = (seconds) => new Date(seconds * 1000).toLocaleDateString(uiLocale(), { month: 'numeric', day: 'numeric', weekday: 'short' })
const rowValue = (row) => (typeof row.value === 'number' ? (row.unit === 'B' ? formatBytes(row.value) : `${row.value.toLocaleString()}${row.raw_suffix ? (/^[a-z]/i.test(row.suffix) ? ` ${row.suffix}` : row.suffix) : ''}`) : `${row.value}`)
const spark = computed(() => {
  const { values = [], second = [] } = widget.value.spark || {}
  const top = Math.max(...values, 1)
  return values.map((value, index) => ({ height: Math.max(3, (value / top) * 100), part: value ? Math.min(100, ((second[index] || 0) / value) * 100) : 0 }))
})
const clock = (seconds) => { const total = Math.max(0, Math.round(seconds || 0)); const hours = Math.floor(total / 3600); const rest = `${String(Math.floor((total % 3600) / 60)).padStart(hours ? 2 : 1, '0')}:${String(total % 60).padStart(2, '0')}`; return hours ? `${hours}:${rest}` : rest }
const left = (seconds) => (seconds >= 86400 ? `剩余 ${Math.round(seconds / 86400)} 天` : seconds >= 3600 ? `剩余 ${Math.floor(seconds / 3600)} 小时 ${Math.round((seconds % 3600) / 60)} 分` : `剩余 ${Math.max(1, Math.round(seconds / 60))} 分钟`)
const transferParts = (row) => [row.subtitle, row.down ? `↓ ${formatBytes(row.down)}/s` : row.speed_text ? `↓ ${row.speed_text}${/\/s$/i.test(row.speed_text) ? '' : '/s'}` : '', row.up ? `↑ ${formatBytes(row.up)}/s` : '', row.eta ? left(row.eta) : row.eta_text ? `剩余 ${row.eta_text}` : ''].filter(Boolean)
// Media servers and downloaders say when nothing runs; the others only when they have no list at all.
const nothing = computed(() => !widget.value.sessions?.length && !widget.value.transfers?.length && (widget.value.kind !== 'service' || !['rows', 'notes', 'posters'].some((name) => widget.value[name]?.length)))
const working = computed(() => widget.value.sessions?.some((row) => !row.paused) || widget.value.transfers?.some((row) => row.down || row.speed_text || row.active))

async function toggle(row) {
  const key = JSON.stringify(row.action)
  if (busy.has(key)) return
  busy.add(key)
  try {
    await apiRequest(`/api/integrations/instances/${props.live.instance_id}/actions/${row.paused ? 'resume' : 'pause'}`, { method: 'POST', body: { payload: row.action } })
    await apiRequest(`/api/integrations/instances/${props.live.instance_id}/refresh`, { method: 'POST', body: {} })
    emit('changed')
  } catch (error) {
    notify(`没有成功：${error.message}`, 'error')
  } finally {
    busy.delete(key)
  }
}
</script>

<template>
  <article ref="box" class="sp" :class="{ working }" :data-kind="widget.kind">
    <span v-if="working" class="tile-frame m-frame" aria-hidden="true"><svg><rect x="1" y="1" pathLength="100" /></svg></span>
    <component :is="url ? 'a' : 'header'" class="sp-head" :href="url || undefined" :target="url ? target : undefined" rel="noopener noreferrer" :draggable="false" @click="emit('open', $event)"><CardIcon :card="card" :size="36" /><strong class="tile-name" translate="no">{{ card.title }}</strong><span class="sp-state" :data-tone="state[0]">{{ state[1] }}</span></component>
    <p v-if="widget.error" class="sp-error">{{ widget.error }}</p>
    <p v-if="widget.alert && !widget.error" class="sp-error">{{ widget.alert }}</p>
    <dl v-if="widget.stats?.length" class="sp-stats" :data-count="widget.stats.length" :class="{ many: widget.stats.length > 4 }" :style="{ '--count': widget.stats.length, '--half': Math.ceil(widget.stats.length / 2) }"><div v-for="stat in widget.stats" :key="stat.key" :class="{ on: ['active_sessions', 'down', 'downloads', 'running', 'pending'].includes(stat.key) && stat.value > 0, bad: TROUBLE.includes(stat.key) && stat.value > 0 }"><dt>{{ stat.label }}</dt><dd class="num">{{ figure(stat) }}</dd></div></dl>

    <ul v-if="widget.sessions?.length" class="sp-list" :class="{ square: widget.square }"><li v-for="(row, index) in widget.sessions" :key="index"><img v-if="picture(row.image)" :src="picture(row.image)" alt="" loading="lazy" @error="broken.add(row.image)" /><i v-else class="sp-blank" translate="no" aria-hidden="true">{{ row.title.slice(0, 1) }}</i>
      <div><p class="sp-title"><strong translate="no">{{ row.title }}</strong><span v-if="row.paused">已暂停</span><span v-else-if="row.transcoding" class="warn">转码中</span><span v-else-if="row.music">正在听</span><span v-else>直接播放</span></p><p v-if="row.subtitle" class="sp-sub" translate="no">{{ row.subtitle }}</p><p class="sp-sub"><span translate="no">{{ [row.user, row.device].filter(Boolean).join(' · ') }}</span><span v-if="row.runtime_seconds" class="num">{{ clock(row.position_seconds) }} / {{ clock(row.runtime_seconds) }}</span></p><i v-if="row.percent !== null && row.percent !== undefined" class="sp-bar" :class="{ still: row.paused }"><b :style="{ width: `${row.percent}%` }"></b></i></div></li></ul>
    <ul v-if="widget.transfers?.length" class="sp-list"><li v-for="(row, index) in widget.transfers" :key="index" :class="{ plain: widget.kind !== 'moviepilot' }"><template v-if="widget.kind === 'moviepilot'"><img v-if="picture(row.image)" :src="picture(row.image)" alt="" loading="lazy" @error="broken.add(row.image)" /><i v-else class="sp-blank" translate="no" aria-hidden="true">{{ row.title.slice(0, 1) }}</i></template>
      <div><p class="sp-title"><strong translate="no">{{ row.title }}</strong><span class="num">{{ row.paused ? '已暂停' : row.seeding ? '做种' : row.warn ? '有问题' : row.percent === null ? '' : `${row.percent}%` }}</span></p><p class="sp-sub parts num"><span v-for="part in transferParts(row)" :key="part">{{ part }}</span><span v-if="row.paused && !transferParts(row).length">已完成 {{ row.percent }}%</span></p><i v-if="row.percent !== null && !row.seeding" class="sp-bar" :class="{ still: row.paused || !(row.down || row.speed_text || row.active) }"><b :style="{ width: `${row.percent}%` }"></b></i></div>
      <button v-if="row.action && widget.can_control" type="button" class="sp-do" :disabled="busy.has(JSON.stringify(row.action))" :aria-label="row.paused ? `继续 ${row.title}` : `暂停 ${row.title}`" :title="row.paused ? '继续' : '暂停'" @click="toggle(row)"><svg viewBox="0 0 24 24" aria-hidden="true"><path :d="row.paused ? 'M8 5v14l11-7z' : 'M7 5h4v14H7zM13 5h4v14h-4z'" /></svg></button></li></ul>
    <div v-if="spark.length > 1" class="sp-spark" aria-hidden="true"><i v-for="(bar, index) in spark" :key="index" :style="{ height: `${bar.height}%` }"><b :style="{ height: `${bar.part}%` }"></b></i></div>
    <template v-if="widget.rows?.length"><h3>{{ widget.rows_label }}</h3><ul class="sp-rows"><li v-for="(row, index) in widget.rows" :key="index" :class="{ barred: typeof row.percent === 'number' }"><i v-if="row.tone" class="sys-lamp" :data-tone="row.tone" aria-hidden="true"></i><span class="sp-what"><span translate="no">{{ row.title }}</span><small v-if="row.subtitle">{{ row.subtitle }}</small></span><strong v-if="row.value !== undefined && row.value !== null && row.value !== ''" :data-tone="row.tone"><span class="num">{{ rowValue(row) }}</span><template v-if="row.suffix && !row.raw_suffix"> <span>{{ row.suffix }}</span></template></strong><i v-if="typeof row.percent === 'number'" class="sp-bar still"><b :style="{ width: `${row.percent}%` }"></b></i></li></ul></template>
    <p v-if="nothing && !widget.error && widget.empty" class="sp-empty">{{ live.observed_at ? widget.empty : '正在读取，几秒后显示' }}</p>

    <template v-if="widget.posters?.length"><h3>{{ widget.posters_label }}</h3><ul class="sp-posters" :class="{ square: widget.square }" tabindex="0" :aria-label="widget.posters_label"><li v-for="(row, index) in widget.posters" :key="index"><img v-if="picture(row.image)" :src="picture(row.image)" alt="" loading="lazy" @error="broken.add(row.image)" /><i v-else class="sp-blank" translate="no" aria-hidden="true">{{ row.title.slice(0, 1) }}</i><strong translate="no">{{ row.title }}</strong><small>{{ row.subtitle }}</small><small v-if="row.time">{{ day(row.time) }}</small></li></ul></template>
    <template v-if="widget.notes?.length"><h3>{{ widget.notes_label }}</h3><ul class="sp-notes"><li v-for="(row, index) in widget.notes" :key="index"><i class="sys-lamp" :data-tone="row.tone" role="img" :aria-label="row.tone === 'ok' ? '成功' : '失败'"></i><span translate="no">{{ row.title }} {{ row.subtitle }}</span><small>{{ formatRelative(row.time) }}</small></li></ul></template>
    <div v-if="widget.storage" class="sp-store"><p><span>{{ widget.storage.label || '媒体库空间' }}</span><span class="num">{{ usedOfTotal(widget.storage.used, widget.storage.total) }}</span></p><i class="sp-bar still"><b :style="{ width: `${(widget.storage.used / widget.storage.total) * 100}%` }"></b></i></div>
  </article>
</template>

<style>
/* Rows of one pixel: every card takes as many as it is high, so that a short one leaves no hole beside a tall one. */
.svc-panels { display: grid; grid-template-columns: repeat(var(--cards, 1), minmax(0, 1fr)); grid-auto-rows: 1px; grid-auto-flow: dense; align-items: start; column-gap: var(--tile-gap); } .svc-panels > * { grid-row-end: span var(--rows, 300); } .svc-panels > .beside { align-content: start; }
.sp { container-type: inline-size; position: relative; min-width: 0; padding: 16px 18px 18px; border-radius: var(--tile-radius); background: var(--skin-surface); color: var(--skin-text); font-size: 14px; }
.sp-head { display: flex; align-items: center; gap: 12px; color: inherit; text-decoration: none; } .sp-head .tile-name { flex: 1; font-size: 16px; } .sp-state { flex: none; font-size: 13px; color: var(--skin-muted); } .sp-state[data-tone="ok"] { color: var(--ok); } .sp-state[data-tone="warn"], .sp-state[data-tone="bad"], .sp-error { color: var(--bad); }
.sp-error { margin-top: 10px; }
.sp-stats { display: grid; grid-template-columns: repeat(var(--count), minmax(0, 1fr)); gap: 1px; margin-top: 14px; border-radius: min(var(--tile-radius), 16px); background: var(--skin-border-soft); overflow: hidden; } .sp-stats div { min-width: 0; padding: 9px 6px 8px; background: var(--sp-cell, var(--skin-nav-active)); text-align: center; } .sp-stats dt { font-size: 12px; color: var(--skin-muted); } .sp-stats dd { overflow: hidden; text-overflow: ellipsis; font-size: 16px; font-weight: 600; line-height: 1.35; white-space: nowrap; } .sp-stats .on dd { color: var(--sp-on, var(--skin-accent)); }
@container (max-width: 470px) { .sp-stats.many { grid-template-columns: repeat(var(--half), minmax(0, 1fr)); } .sp-stats.many:is([data-count="5"], [data-count="7"]) > :last-child { grid-column: span 2; } } @container (max-width: 310px) { .sp-stats { grid-template-columns: repeat(var(--half), minmax(0, 1fr)); } } .sp[data-kind="download"] .sp-stats { grid-template-columns: repeat(6, minmax(0, 1fr)); } .sp[data-kind="download"] .sp-stats div { grid-column: span 2; } .sp[data-kind="download"] .sp-stats div:nth-child(-n + 2) { grid-column: span 3; } .sp ul { margin: 0; padding: 0; list-style: none; } .sp h3 { margin: 18px 0 10px; font-size: 13px; font-weight: 500; color: var(--skin-muted); }
.sp-list { display: grid; gap: 14px; margin-top: 16px !important; } .sp-list li { display: grid; grid-template-columns: 44px minmax(0, 1fr); align-items: center; gap: 12px; } .sp-list li.plain { grid-template-columns: minmax(0, 1fr) auto; } .sp-list img, .sp-list .sp-blank { width: 44px; height: 62px; border-radius: 7px; object-fit: cover; }
.sp-blank { display: grid; place-items: center; background: var(--track); color: var(--skin-muted); font-style: normal; font-size: 20px; }
.sp-title { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; } .sp-title strong { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 600; } .sp-title span { flex: none; font-size: 12px; color: var(--skin-muted); } .sp-title .warn { color: var(--bad); }
.sp-sub { display: flex; justify-content: space-between; gap: 10px; min-height: 18px; font-size: 13px; line-height: 1.4; color: var(--skin-muted); white-space: pre; overflow: hidden; } .sp-sub > :first-child { min-width: 0; overflow: hidden; text-overflow: ellipsis; } .sp-sub.parts { justify-content: flex-start; } .sp-sub.parts > * { flex: none; } .sp-sub.parts > :last-child { flex: 0 1 auto; overflow: hidden; text-overflow: ellipsis; }
.sp-bar { display: block; height: 5px; margin-top: 6px; border-radius: 3px; background: var(--track); overflow: hidden; } .sp-bar b { display: block; position: relative; height: 100%; border-radius: inherit; background: var(--sp-on, var(--line)); overflow: hidden; transition: width 1.6s ease; } .sp-bar:not(.still) b::after { content: ""; position: absolute; inset: 0; background: linear-gradient(90deg, transparent, rgba(255, 255, 255, .6), transparent); animation: sys-sheen 2.6s ease-in-out infinite; } .sp-bar.still b { opacity: .7; }
.sp-do { display: grid; place-items: center; width: 40px; height: 40px; border: 0; border-radius: 50%; background: var(--sp-cell, var(--skin-nav-active)); color: inherit; } .sp-do svg { width: 18px; height: 18px; fill: currentColor; } .sp-do:hover:not(:disabled) { background: var(--skin-accent); color: var(--on-accent); }
.sp[data-kind="download"] .sp-stats[data-count="4"] div { grid-column: span 3; } .sp[data-kind="download"] .sp-stats[data-count="3"] div:nth-child(3) { grid-column: 1 / -1; } .sp-stats .bad dd { color: var(--bad); }
.sp-rows { display: grid; gap: 9px; } .sp-rows li { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 9px; min-width: 0; } .sp-what { flex: 1 1 0; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; } .sp-what small { margin-left: 8px; font-size: 12px; color: var(--skin-muted); } .sp-rows strong .num + span { margin-left: 4px; } .sp-rows strong { flex: none; font-weight: 600; } .sp-rows strong[data-tone="bad"], .sp-rows strong[data-tone="warn"] { color: var(--bad); } .sp-rows strong[data-tone="muted"] { font-weight: 400; color: var(--skin-muted); } .sp-rows .sp-bar { flex: 1 0 100%; margin-top: 0; }
.sp-spark { display: flex; align-items: flex-end; gap: 2px; height: 58px; margin-top: 16px; } .sp-spark i { flex: 1; min-width: 0; display: flex; align-items: flex-end; border-radius: 2px 2px 0 0; background: var(--track); overflow: hidden; transition: height 1.2s ease; } .sp-spark b { width: 100%; background: var(--sp-on, var(--line)); }
.sp-empty { margin-top: 14px; color: var(--skin-muted); }
.sp-posters { display: flex; gap: 10px; margin: 0 -18px !important; padding: 0 18px 4px !important; overflow-x: auto; scrollbar-width: thin; scroll-snap-type: x proximity; } .sp-posters li { flex: none; width: 74px; scroll-snap-align: start; scroll-margin-left: 18px; } .sp-posters img, .sp-posters .sp-blank { width: 74px; height: 108px; border-radius: 9px; object-fit: cover; } .sp-posters strong, .sp-posters small { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; } .sp-posters strong { margin-top: 6px; font-size: 13px; font-weight: 500; } .sp-posters small { font-size: 12px; color: var(--skin-muted); }
.sp-posters.square img, .sp-posters.square .sp-blank { height: 74px; } .sp-list.square img, .sp-list.square .sp-blank { height: 44px; }
.sp-notes { display: grid; gap: 7px; } .sp-notes li { display: flex; align-items: center; gap: 9px; } .sp-notes span { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; } .sp-notes small { flex: none; font-size: 12px; color: var(--skin-muted); }
.sp-store { margin-top: 18px; } .sp-store p { display: flex; justify-content: space-between; font-size: 13px; color: var(--skin-muted); }

:root[data-design="glass"] .sp { box-shadow: var(--skin-shadow); }
:root[data-design="blocks"] .sp { --sp-cell: color-mix(in srgb, var(--cell) 62%, var(--skin-surface)); --sp-on: var(--deep); background: var(--cell); } :root[data-design="blocks"] .sp strong, :root[data-design="blocks"] .sp dd { font-weight: 700; } :root[data-design="blocks"] .sp .sp-bar { height: 9px; border-radius: 5px; } :root[data-design="blocks"] .sp :is(dt, small, h3, .sp-sub, .sp-empty, .sp-state:not([data-tone="bad"])) { color: color-mix(in srgb, var(--skin-text) 78%, transparent); }
:root[data-design="type"] .sp { background: var(--cell); } :root[data-design="type"] .sp-head .tile-name { font-size: 19px; font-weight: 700; } :root[data-design="type"] .sp .tile-frame { inset: 0; width: auto; height: auto; margin: 0; } :root[data-design="type"] .sp .tile-frame rect { rx: calc(var(--tile-radius) - 1px); stroke-width: 2.5; stroke-dasharray: 16 84; } :root[data-design="type"] .sp-bar { height: 8px; border-radius: 4px; }
:root[data-design="dots"] .sp.working { background: var(--skin-surface); } :root[data-design="dots"] .sp { --sp-on: var(--skin-text); } :root[data-design="dots"] .sp-stats .on dd { color: var(--skin-accent); } :root[data-design="dots"] .sp .tile-frame rect { stroke: var(--skin-accent); } :root[data-design="dots"] .sp strong, :root[data-design="dots"] .sp dd { font-weight: 500; }
:root[data-design="grid"] .sp { padding: 12px; box-shadow: 0 0 0 1px var(--skin-border); } :root[data-design="grid"] .sp :is(img, .sp-blank, .sp-stats, .sp-bar, .sp-do) { border-radius: 0; } :root[data-design="grid"] .sp-posters { margin: 0 -12px !important; padding: 0 12px 4px !important; } :root[data-design="grid"] .sp-stats { --sp-cell: var(--skin-surface); box-shadow: 0 0 0 1px var(--skin-border); background: var(--skin-border); }
:root[data-design="keys"] .sp { box-shadow: 0 1px 0 var(--key-hi) inset, 0 3px 0 var(--key-low), 0 5px 8px rgba(0, 0, 0, .16); } :root[data-design="keys"] .sp-stats { border-radius: 6px; } :root[data-design="keys"] .sp-do { border-radius: 8px; box-shadow: 0 2px 0 var(--key-low); }
</style>
