<script setup>
// Which half goes where, as small pictures: the lines are the system figures, the dots the containers.
import { computed } from 'vue'
import { PLACES, placeOf, setPlace } from '../lib/systemLayout.js'

const props = defineProps({ kind: { type: String, default: 'wide' } })
const place = computed(() => placeOf(props.kind))
const FRAMES = { left: [[3, 3, 13, 22], [18, 3, 19, 22]], right: [[24, 3, 13, 22], [3, 3, 19, 22]], top: [[3, 3, 34, 9], [3, 14, 34, 11]], bottom: [[3, 16, 34, 9], [3, 3, 34, 11]] }
const PHONE = { top: [[3, 3, 14, 10], [3, 15, 14, 10]], bottom: [[3, 15, 14, 10], [3, 3, 14, 10]], system: [[3, 6, 14, 19], null], services: [null, [3, 6, 14, 19]] }
const frames = (id) => (props.kind === 'phone' ? PHONE : FRAMES)[id]
const lines = (frame) => (frame ? drawLines(frame) : '')
const dots = (frame) => (frame ? drawDots(frame) : '')
const drawLines = ([x, y, w, h]) => Array.from({ length: Math.floor((h - 3) / 4) }, (_, index) => `M${x + 3} ${y + 4 + index * 4}h${w - 6}`).join('')
const drawDots = ([x, y, w, h]) => { let path = ''; for (let row = 0; row < Math.floor((h - 1) / 5); row += 1) for (let column = 0; column < Math.floor((w - 1) / 5); column += 1) path += `M${x + 2.5 + column * 5} ${y + 2.5 + row * 5}h2.6v2.6h-2.6z`; return path }
</script>

<template>
  <div class="places" role="group" aria-label="系统和容器的位置"><button v-for="[id, name] in PLACES[kind]" :key="id" type="button" :aria-pressed="place === id" @click="setPlace(kind, id)">
    <svg :viewBox="kind === 'phone' ? '0 0 20 28' : '0 0 40 28'" aria-hidden="true"><rect v-for="(frame, index) in frames(id).filter(Boolean)" :key="index" :x="frame[0]" :y="frame[1]" :width="frame[2]" :height="frame[3]" rx="2.5" /><path v-if="['system', 'services'].includes(id)" class="tab" d="M4 3h5M11 3h5" /><path class="ln" :d="lines(frames(id)[0])" /><path class="dt" :d="dots(frames(id)[1])" /></svg><span>{{ name }}</span></button></div>
</template>

<style>
.places { display: flex; flex-wrap: wrap; gap: 8px; } .places button { display: flex; align-items: center; gap: 9px; min-height: 44px; padding: 6px 14px 6px 8px; border: 0; border-radius: min(var(--skin-radius), 14px); background: var(--skin-nav-active); color: inherit; font: inherit; font-size: 14px; cursor: pointer; }
.places button[aria-pressed="true"] { box-shadow: inset 0 0 0 2px var(--skin-accent); font-weight: 600; } .places svg { height: 30px; } .places rect { fill: var(--skin-surface-strong); stroke: var(--skin-border); stroke-width: 1; } .places .ln { fill: none; stroke: var(--skin-accent); stroke-width: 1.6; stroke-linecap: round; } .places .dt { fill: var(--skin-muted); } .places .tab { fill: none; stroke: var(--skin-border); stroke-width: 2; stroke-linecap: round; }
</style>
