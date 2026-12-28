<script setup>
// 清玻's wallpaper: a drawn landscape that moves by itself, or the user's own
// picture, video or one of the drawn effects.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { motion, scheme } from '../lib/appearance.js'
import { createEffect } from '../lib/effects.js'
import { wallpaper } from '../lib/wallpaper.js'
import { animates, effectiveWallpaper, paletteColors, wallpaperUrl } from '../lib/wallpaperModel.js'
import SceneArt from './SceneArt.vue'

const mobileQuery = window.matchMedia('(max-width: 760px)')
const mobile = ref(mobileQuery.matches)
const canvas = ref(null)
const video = ref(null)
let effect = null

const scope = computed(() => wallpaper.preview || wallpaper.theme.dashboard)
const paper = computed(() => effectiveWallpaper(scope.value.wallpaper, mobile.value))
const url = computed(() => (paper.value.kind === 'url' ? paper.value.url : wallpaperUrl(paper.value.asset)))
const moving = computed(() => animates({ wallpaper: paper.value, reducedMotion: motion.value !== 'full', mobile: mobile.value }))
const colors = computed(() => paletteColors(paper.value.palette, '#1d5f86'))
const own = computed(() => ['image', 'url', 'video'].includes(paper.value.kind) && url.value)

function drawEffect() {
  effect?.destroy()
  effect = null
  if (canvas.value && ['particles', 'stars'].includes(paper.value.kind)) effect = createEffect(paper.value.kind, canvas.value, colors.value)
  play()
}
function play() {
  const run = moving.value && document.visibilityState === 'visible'
  if (effect) run ? effect.start() : effect.still()
  if (video.value) run ? video.value.play().catch(() => {}) : video.value.pause()
}
const onMobile = (event) => { mobile.value = event.matches }

// The user's own picture may be light or dark: cards can be made more solid.
watch(() => scope.value.opacity, (value) => {
  const root = document.documentElement
  if (value === null || value === undefined) root.style.removeProperty('--card-alpha')
  else root.style.setProperty('--card-alpha', String(value / 100))
}, { immediate: true })
watch([() => paper.value.kind, colors, canvas], drawEffect, { flush: 'post' })
watch([moving, video], play, { flush: 'post' })
onMounted(() => {
  drawEffect()
  mobileQuery.addEventListener('change', onMobile)
  document.addEventListener('visibilitychange', play)
})
onBeforeUnmount(() => {
  effect?.destroy()
  mobileQuery.removeEventListener('change', onMobile)
  document.removeEventListener('visibilitychange', play)
  document.documentElement.style.removeProperty('--card-alpha')
})
</script>

<template>
  <div class="wp" :style="{ '--wp-dim': paper.dim / 100, '--wp-blur': `${own ? paper.blur : 0}px` }">
    <div v-if="own && paper.kind !== 'video'" class="wp-media" :style="{ backgroundImage: `url(&quot;${url}&quot;)` }"></div>
    <video v-else-if="own" ref="video" class="wp-media" muted loop playsinline preload="auto" :src="moving ? url : `${url}#t=0.1`"></video>
    <div v-else-if="paper.kind === 'gradient'" class="wp-gradient" :style="{ '--wp-c1': colors[0], '--wp-c2': colors[1], '--wp-c3': colors[2] }"></div>
    <canvas v-else-if="['particles', 'stars'].includes(paper.kind)" ref="canvas" class="wp-canvas"></canvas>
    <SceneArt v-else :scene="paper.scene || 'hills'" :scheme="scheme" />
    <div v-if="own || paper.kind !== 'scene'" class="wp-dim"></div>
  </div>
</template>

<style>
.wp { inset: 0; }
.wp > * { position: absolute; inset: 0; width: 100%; height: 100%; }
.wp-media { inset: calc(var(--wp-blur) * -2) !important; width: calc(100% + var(--wp-blur) * 4) !important; height: calc(100% + var(--wp-blur) * 4) !important; background: center / cover no-repeat; object-fit: cover; filter: blur(var(--wp-blur)); }
.wp-gradient { background: linear-gradient(125deg, var(--wp-c1), var(--wp-c2), var(--wp-c3), var(--wp-c1)); background-size: 320% 320%; animation: wp-flow 32s ease-in-out infinite alternate; }
@keyframes wp-flow { from { background-position: 0% 40%; } to { background-position: 100% 60%; } }
.wp-dim { background: rgba(0, 0, 0, var(--wp-dim)); }
:root[data-scheme="light"] .wp-dim { background: rgba(255, 255, 255, var(--wp-dim)); }
</style>
