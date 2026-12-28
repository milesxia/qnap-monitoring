<script setup>
// Search box over any page: finds cards by name, otherwise searches the web.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { apiGet } from '../lib/api.js'
import { home, services } from '../lib/home.js'
import { pickUrl } from '../home/layout.js'
import CardIcon from '../home/CardIcon.vue'
import { SETTINGS } from './nav.js'
import { useSession } from '../lib/session.js'
import { search } from './search.js'
import { translate } from '../i18n/index.js'

const { hasRole } = useSession()
const router = useRouter()
const query = ref('')
const active = ref(0)
const input = ref(null)
const engineId = ref('')
const engines = computed(() => home.search_engines)
const engine = computed(() => engines.value.find((item) => item.id === engineId.value) || engines.value.find((item) => item.id === home.default_engine) || engines.value[0] || null)

const results = computed(() => {
  const words = query.value.trim().toLowerCase()
  if (!words) return []
  const cards = services.cards.filter((card) => String(card.title || '').toLowerCase().includes(words)).slice(0, 6)
    .map((card) => ({ kind: 'card', key: card.card_id, title: card.title, card, url: pickUrl(card, window.location.hostname) }))
  const pages = SETTINGS.flatMap((section) => section.pages.map((page) => ({ ...page, section: section.title })))
    .filter((page) => (!page.role || hasRole(page.role)) && [page.title, translate(page.title), page.section].some((name) => String(name).toLowerCase().includes(words))).slice(0, 4)
    .map((page) => ({ kind: 'page', key: page.path, title: page.title, section: page.section, to: `/settings/${page.path}` }))
  const web = engine.value ? [{ kind: 'web', key: 'web', title: query.value.trim() }] : []
  return [...cards, ...pages, ...web]
})

function pickEngine(id) {
  engineId.value = id
  try { window.localStorage.setItem('qm.search.engine', id) } catch { /* not remembered */ }
}

function close() {
  search.open = false
}

function go(item) {
  if (!item) return
  if (item.kind === 'page') router.push(item.to)
  else {
    const url = item.kind === 'card' ? item.url : engine.value.url.replaceAll('{query}', encodeURIComponent(item.title))
    if (url) window.open(url, '_blank', 'noopener,noreferrer')
  }
  close()
}

function onInputKey(event) {
  const count = results.value.length
  if (event.key === 'Escape') close()
  else if (event.key === 'ArrowDown' && count) { event.preventDefault(); active.value = (active.value + 1) % count }
  else if (event.key === 'ArrowUp' && count) { event.preventDefault(); active.value = (active.value - 1 + count) % count }
}

function onKey(event) {
  if (event.key !== '/' || event.ctrlKey || event.metaKey || event.altKey || search.open) return
  if (event.target.closest?.('input, textarea, select, [contenteditable], dialog')) return
  event.preventDefault()
  search.open = true
}

watch(query, () => { active.value = 0 })
watch(() => search.open, async (open) => {
  if (!open) return
  query.value = ''
  await nextTick()
  input.value?.focus()
  if (!services.cards.length) {
    try { services.cards = (await apiGet('/api/desktop')).cards || [] } catch { /* the web search still works */ }
  }
})
onMounted(() => {
  try { engineId.value = window.localStorage.getItem('qm.search.engine') || '' } catch { /* default engine */ }
  document.addEventListener('keydown', onKey)
})
onBeforeUnmount(() => document.removeEventListener('keydown', onKey))
</script>

<template>
  <div v-if="search.open" class="palette-backdrop" @pointerdown.self="close">
    <form class="palette" role="search" @submit.prevent="go(results[active])">
      <div class="palette-field">
        <input ref="input" v-model="query" type="search" enterkeyhint="search" autocomplete="off" placeholder="搜索服务、网址、设置或网页" aria-label="搜索" @keydown="onInputKey" />
        <select v-if="engines.length > 1" :value="engine?.id" aria-label="搜索引擎" translate="no" @change="pickEngine($event.target.value)"><option v-for="item in engines" :key="item.id" :value="item.id">{{ item.name }}</option></select>
      </div>
      <ul v-if="results.length" class="palette-results" role="listbox" aria-label="搜索结果">
        <li v-for="(item, index) in results" :key="item.kind + item.key" role="option" :aria-selected="index === active">
          <button type="button" :class="{ on: index === active }" @pointerenter="active = index" @click="go(item)">
            <template v-if="item.kind === 'card'"><CardIcon :card="item.card" :size="28" /><span translate="no">{{ item.title }}</span></template>
            <template v-else-if="item.kind === 'page'"><span class="palette-kind">设置</span><span>{{ item.title }}</span><small v-if="item.section !== item.title">{{ item.section }}</small></template>
            <template v-else><span class="palette-kind" translate="no">{{ engine.name }}</span><span translate="no">{{ item.title }}</span></template>
          </button>
        </li>
      </ul>
    </form>
  </div>
</template>
