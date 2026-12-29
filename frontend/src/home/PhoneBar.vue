<script setup>
// The two parts of the home page as tabs, for phones that show one of them at a time. Each tab carries its most
// important figures, so the part that is not on screen stays in view.
import { computed } from 'vue'
import { appearance } from '../lib/appearance.js'
import { services } from '../lib/home.js'
import { system } from '../lib/metrics.js'
import { editActions, homeEditing, phonePart, showPart } from '../lib/systemLayout.js'

const parts = computed(() => (appearance.phoneSwap ? ['services', 'system'] : ['system', 'services']))
const known = (value) => value !== null && value !== undefined
function onKey(event) {
  if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
  event.preventDefault()
  showPart(parts.value[event.key === 'ArrowRight' ? 1 : 0])
  event.currentTarget.querySelector(`[data-part="${phonePart.value}"]`)?.focus()
}
</script>

<template>
  <div class="phone-bar">
    <div class="phone-tabs" role="tablist" aria-label="首页的两部分" @keydown="onKey">
      <button v-for="part in parts" :key="part" type="button" role="tab" :data-part="part" :aria-selected="phonePart === part" :aria-controls="`part-${part}`" :tabindex="phonePart === part ? 0 : -1" @click="showPart(part)">
        <strong>{{ part === 'system' ? '系统' : '容器' }}</strong>
        <small v-if="part === 'system'" class="num"><span v-if="known(system.cpu)">CPU {{ Math.round(system.cpu) }}%</span><span v-if="known(system.temp)">{{ Math.round(system.temp) }}°C</span></small>
        <small v-else class="num"><span>{{ services.running }} 运行</span><span v-if="services.stopped" class="halted">{{ services.stopped }} 停止</span></small>
      </button>
    </div>
    <template v-if="homeEditing"><template v-if="phonePart === 'system'"><button type="button" class="ghost small" @click="editActions.cancel()">取消</button><button type="button" class="primary small" @click="editActions.finish()">完成</button></template></template>
    <button v-else type="button" class="view-chip" title="上下同时显示两部分" @click="appearance.phoneView = 'split'"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="3" width="14" height="18" rx="3" /><path d="M5 12h14" /></svg><span>分屏</span></button>
  </div>
</template>

<style>
.phone-bar { display: flex; align-items: center; gap: 8px; min-width: 0; padding: 4px 0 8px; }
.phone-tabs { flex: 1 1 0; display: grid; grid-template-columns: 1fr 1fr; gap: 4px; min-width: 0; max-width: 560px; padding: 4px; border-radius: min(var(--skin-radius), 22px); background: var(--skin-nav-active); }
.phone-tabs button { display: grid; gap: 1px; justify-items: center; align-content: center; min-width: 0; min-height: 46px; padding: 4px 6px; border: 0; border-radius: min(var(--skin-radius), 18px); background: none; color: var(--skin-muted); font: inherit; cursor: pointer; transition: background .25s, color .25s; }
.phone-tabs button[aria-selected="true"] { background: var(--skin-surface-strong); color: var(--skin-text); box-shadow: 0 1px 4px rgba(0, 0, 0, .12); } .phone-tabs strong { font-size: 15px; font-weight: 600; line-height: 1.25; } .phone-tabs small { display: flex; flex-wrap: wrap; justify-content: center; gap: 0 7px; max-width: 100%; height: 1.3em; overflow: hidden; font-size: 12px; line-height: 1.3; white-space: nowrap; } .phone-tabs .halted { color: var(--bad); }
.view-chip { flex: none; display: inline-flex; align-items: center; gap: 5px; min-height: 44px; padding: 0 12px 0 10px; border: 0; border-radius: min(var(--skin-radius), 22px); background: var(--skin-nav-active); color: var(--skin-text); font: inherit; font-size: 14px; cursor: pointer; } .view-chip svg { width: 18px; height: 18px; fill: none; stroke: currentColor; stroke-width: 2; stroke-linejoin: round; }
.arrange-more { display: flex; justify-content: center; padding: 18px 0 8px; }
@media (max-width: 340px) { .view-chip span { display: none; } .view-chip { padding: 0 12px; } }
</style>
