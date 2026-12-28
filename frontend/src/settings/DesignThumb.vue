<script setup>
// A small drawing of each design language, in the scheme in use.
import { computed } from 'vue'
import { SCENE_COLORS } from '../design/scenes.js'

const props = defineProps({ design: { type: String, required: true }, scheme: { type: String, default: 'dark' } })
const light = computed(() => props.scheme === 'light')
const hills = computed(() => SCENE_COLORS.hills[props.scheme === 'light' ? 'light' : 'dark'])
const pick = (day, night) => (light.value ? day : night)
const cells = (x, y, cols, rows, w, h, gap) => Array.from({ length: cols * rows }, (_, index) => ({ x: x + (index % cols) * (w + gap), y: y + Math.floor(index / cols) * (h + gap), w, h }))
const dots = Array.from({ length: 44 }, (_, index) => ({ x: 14 + (index % 11) * 5.4, y: 14 + Math.floor(index / 11) * 5.4, on: (index * 7 + Math.floor(index / 11)) % 3 !== 0 }))
</script>

<template>
  <svg viewBox="0 0 200 104" aria-hidden="true">
    <template v-if="design === 'glass'">
      <rect width="200" height="104" :fill="hills[0]" /><circle cx="58" cy="24" r="6" :fill="hills[6]" /><path d="M0 60L50 40L90 56L140 34L200 58V104H0Z" :fill="hills[2]" /><path d="M0 88q12 -5 25 0t25 0t25 0t25 0t25 0t25 0t25 0t25 0V104H0Z" :fill="hills[5]" />
      <rect x="10" y="7" width="180" height="11" rx="5.500" fill="#ffffff" fill-opacity=".4" /><rect v-for="(cell, index) in [...cells(10, 34, 1, 2, 60, 26, 5), ...cells(78, 34, 4, 3, 24, 16, 5)]" :key="index" :x="cell.x" :y="cell.y" :width="cell.w" :height="cell.h" rx="5" :fill="pick('#ffffff', '#15303f')" :fill-opacity="pick(.85, .8)" />
    </template>
    <template v-else-if="design === 'blocks'">
      <rect width="200" height="104" :fill="pick('#f4f6f0', '#151a14')" /><rect x="8" y="8" width="16" height="88" rx="8" :fill="pick('#dfe7d8', '#2b342a')" /><rect x="30" y="8" width="56" height="26" rx="12" :fill="pick('#1f5a3c', '#a5dcb8')" /><circle cx="43" cy="53" r="13" :fill="pick('#a43c1f', '#ffb59f')" /><rect x="60" y="40" width="26" height="26" rx="9" :fill="pick('#f5e08a', '#3c3411')" /><rect x="30" y="72" width="56" height="24" rx="11" :fill="pick('#cde4fb', '#1d3247')" />
      <rect x="92" y="8" width="100" height="26" rx="9" :fill="pick('#ffd8cc', '#47271e')" /><rect x="92" y="39" width="62" height="26" rx="9" :fill="pick('#cbebc6', '#1f3a23')" /><rect x="159" y="39" width="33" height="26" rx="9" :fill="pick('#e5dcfa', '#322a49')" /><rect x="92" y="70" width="100" height="26" rx="9" :fill="pick('#ffdfb5', '#432f14')" />
    </template>
    <template v-else-if="design === 'type'">
      <rect width="200" height="104" :fill="pick('#e4eaf0', '#0e1115')" /><rect x="12" y="14" width="34" height="11" rx="2" :fill="pick('#10151b', '#f3f5f8')" /><rect x="12" y="30" width="50" height="11" rx="2" :fill="pick('#10151b', '#f3f5f8')" /><rect x="10" y="52" width="60" height="26" rx="8" :fill="pick('#ffffff', '#1f252c')" /><path d="M10 72q8 -14 16 -6t14 -4t16 2t14 -8" fill="none" :stroke="pick('#0b57b0', '#7db4f5')" stroke-width="3" />
      <rect x="66" y="88" width="68" height="10" rx="5" :fill="pick('#ffffff', '#1f252c')" /><rect x="80" y="8" width="110" height="34" rx="9" :fill="pick('#ffffff', '#1a1f25')" /><rect x="80" y="47" width="110" height="34" rx="9" :fill="pick('#ffffff', '#1a1f25')" /><rect v-for="(color, index) in ['#7b5bb5', '#3f8f57', '#2f7fb5', '#b57a1f', '#4a62c4', '#c05a86', '#2b7bb8', '#3a8a8f', '#5c8a34', '#b5483f']" :key="index" :x="88 + (index % 5) * 20" :y="index < 5 ? 18 : 57" width="14" height="14" rx="5" :fill="color" />
    </template>
    <template v-else-if="design === 'dots'">
      <rect width="200" height="104" :fill="pick('#ececea', '#0c0c0d')" /><circle v-for="(dot, index) in dots" :key="index" :cx="dot.x" :cy="dot.y" r="2" :fill="dot.on ? pick('#111112', '#f2f2f0') : pick('#d0d0cc', '#333336')" /><rect x="10" y="40" width="62" height="24" rx="8" :fill="pick('#fafaf9', '#1d1d20')" /><rect x="10" y="70" width="62" height="24" rx="8" :fill="pick('#fafaf9', '#1d1d20')" />
      <rect v-for="(cell, index) in cells(82, 10, 4, 3, 23, 24, 6)" :key="`c${index}`" :x="cell.x" :y="cell.y" :width="cell.w" :height="cell.h" rx="7" :fill="index === 5 ? pick('#111112', '#f2f2f0') : pick('#fafaf9', '#1d1d20')" />
    </template>
    <template v-else-if="design === 'grid'">
      <rect width="200" height="104" :fill="pick('#ffffff', '#0d1318')" /><rect width="200" height="11" :fill="pick('#14263a', '#23303c')" /><path d="M8 36L16 26L26 32L38 22L52 34L64 27L72 31M8 60L20 58L34 61L50 57L72 60M8 88L18 76L30 84L44 72L58 86L72 78" fill="none" :stroke="pick('#1c5c9c', '#77b3ec')" stroke-width="1.5" /><path d="M8 18H72V96H8ZM8 42H72M8 68H72M82 18H192V96H82ZM82 44H192M82 70H192M109 18V96M137 18V96M164 18V96" fill="none" :stroke="pick('#a9b4be', '#435160')" stroke-width="1" />
    </template>
    <template v-else>
      <rect width="200" height="104" :fill="pick('#cdd1d2', '#24282a')" /><rect x="10" y="10" width="62" height="84" rx="5" :fill="pick('#1f2223', '#131516')" /><path d="M20 34a14 14 0 0 1 20 0M44 34a14 14 0 0 1 20 0" fill="none" stroke="#d9dddd" stroke-width="1.5" /><path d="M30 42L26 28M54 42L57 28M18 58H64M18 58" stroke="#ff8a3c" stroke-width="2" /><circle cx="26" cy="78" r="9" fill="#3f4546" /><circle cx="56" cy="78" r="9" fill="#3f4546" /><circle cx="26" cy="78" r="2.500" fill="#d9dddd" /><circle cx="56" cy="78" r="2.500" fill="#d9dddd" />
      <rect v-for="(cell, index) in cells(82, 10, 4, 3, 23, 23, 6)" :key="index" :x="cell.x" :y="cell.y" :width="cell.w" :height="cell.h" rx="3" :fill="pick('#f7f8f8', '#3c4244')" />
    </template>
  </svg>
</template>
