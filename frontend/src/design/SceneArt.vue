<script setup>
import { computed } from 'vue'
import { SCENE_COLORS, STARS } from './scenes.js'

const props = defineProps({ scene: { type: String, default: 'hills' }, scheme: { type: String, default: 'dark' } })
const colors = computed(() => (SCENE_COLORS[props.scene] || SCENE_COLORS.hills)[props.scheme === 'light' ? 'light' : 'dark'])
const fog = computed(() => (props.scheme === 'light' ? '#ffffff' : '#cfe3ea'))
const id = `sc-${Math.random().toString(36).slice(2, 8)}`
</script>

<template>
  <svg class="scene" viewBox="0 0 1440 900" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
    <defs>
      <radialGradient :id="`${id}-sun`"><stop offset="0" :stop-color="colors[6]" stop-opacity=".75" /><stop offset="1" :stop-color="colors[6]" stop-opacity="0" /></radialGradient>
      <radialGradient :id="`${id}-fog`"><stop offset="0" :stop-color="fog" stop-opacity=".34" /><stop offset="1" :stop-color="fog" stop-opacity="0" /></radialGradient>
    </defs>
    <rect width="1440" height="900" :fill="colors[0]" />
    <g v-if="scene === 'night' && scheme !== 'light'" fill="#ffffff"><circle v-for="(star, index) in STARS" :key="index" class="scene-star" :cx="star.x" :cy="star.y" :r="star.r" :style="{ animationDelay: star.delay }" /></g>
    <g class="scene-sun"><circle class="scene-glow" cx="430" cy="176" r="190" :fill="`url(#${id}-sun)`" /><circle cx="430" cy="176" r="32" :fill="colors[6]" /></g>
    <path class="scene-a" style="animation-duration: 24s" d="M-120 420 L60 350 L190 400 L330 290 L480 385 L640 270 L800 380 L980 300 L1160 400 L1330 320 L1560 410 V900 H-120Z" :fill="colors[1]" />
    <ellipse class="scene-a" style="animation-duration: 11s" cx="380" cy="470" rx="560" ry="70" :fill="`url(#${id}-fog)`" />
    <path class="scene-b" style="animation-duration: 19s" d="M-120 560 L90 450 L280 540 L500 430 L730 550 L960 460 L1170 560 L1340 490 L1560 540 V900 H-120Z" :fill="colors[2]" />
    <ellipse class="scene-b" style="animation-duration: 13s" cx="1040" cy="610" rx="620" ry="80" :fill="`url(#${id}-fog)`" />
    <path class="scene-a" style="animation-duration: 15s" d="M-120 700 C160 640 360 700 600 660 C860 610 1100 720 1560 640 V900 H-120Z" :fill="colors[3]" />
    <path class="scene-a" style="animation-duration: 7s" d="M-120 772 q60 -16 120 0 t120 0 t120 0 t120 0 t120 0 t120 0 t120 0 t120 0 t120 0 t120 0 t120 0 t120 0 t120 0 t120 0 V900 H-120Z" :fill="colors[4]" />
    <path class="scene-b" style="animation-duration: 9s" d="M-120 822 q80 -20 160 0 t160 0 t160 0 t160 0 t160 0 t160 0 t160 0 t160 0 t160 0 t160 0 t160 0 V900 H-120Z" :fill="colors[5]" />
  </svg>
</template>

<style>
.scene-a { animation: scene-a 20s ease-in-out infinite alternate; }
.scene-b { animation: scene-b 20s ease-in-out infinite alternate; }
.scene-sun { animation: scene-rise 60s ease-in-out infinite alternate; }
.scene-glow { transform-origin: 430px 176px; animation: scene-glow 9s ease-in-out infinite; }
.scene-star { animation: scene-star 4s ease-in-out infinite; }
@keyframes scene-a { to { transform: translateX(100px); } }
@keyframes scene-b { to { transform: translateX(-110px); } }
@keyframes scene-rise { to { transform: translateY(-26px); } }
@keyframes scene-glow { 50% { transform: scale(1.18); opacity: .65; } }
@keyframes scene-star { 50% { opacity: .2; } }
</style>
