<script setup>
// The layer behind everything, one per design language. It never carries
// information, so "soft" motion keeps it still.
import { appearance } from '../lib/appearance.js'
import Wallpaper from './Wallpaper.vue'
import { scallop } from './shapes.js'

const shapeA = scallop(200, 200, 170, 18, 9)
const shapeB = scallop(200, 200, 176, 14, 12)
// Light running along the ruled lines of 栅格.
const pulses = [72, 24, 384, 504, 648, 984, 840, 1416, 888, 1752].map((at, index) => ({
  across: index % 2 === 0,
  style: { [index % 2 === 0 ? 'top' : 'left']: `${at}px`, animationDelay: `${-index * 2.3}s`, animationDuration: `${9 + (index % 3) * 3}s` },
}))
</script>

<template>
  <div class="backdrop" aria-hidden="true" :data-kind="appearance.design">
    <Wallpaper v-if="appearance.design === 'glass'" />
    <template v-else-if="appearance.design === 'blocks'">
      <svg class="bd-turn" viewBox="0 0 400 400" style="left: -120px; bottom: -160px; width: 560px; height: 560px"><path :d="shapeA" fill="var(--blob-1)" /></svg>
      <svg class="bd-turn back" viewBox="0 0 400 400" style="right: -160px; top: -200px; width: 640px; height: 640px"><path :d="shapeB" fill="var(--blob-2)" /></svg>
      <div class="bd-blob"></div>
    </template>
    <template v-else-if="appearance.design === 'type'"><i class="bd-glow one"></i><i class="bd-glow two"></i><i class="bd-glow three"></i></template>
    <template v-else-if="appearance.design === 'dots'"><i class="bd-lattice"></i><i class="bd-ripple"></i></template>
    <template v-else-if="appearance.design === 'grid'"><i class="bd-rules"></i><i v-for="(pulse, index) in pulses" :key="index" :class="pulse.across ? 'bd-across' : 'bd-down'" :style="pulse.style"></i></template>
    <div v-else class="bd-window"><i></i><i></i><i></i><i></i></div>
  </div>
</template>

<style>
.backdrop > * { position: absolute; }
.bd-turn { animation: turn 44s linear infinite; }
.bd-turn.back { animation: turn 60s linear infinite reverse; }
.bd-blob { left: 46%; bottom: -160px; width: 420px; height: 420px; border-radius: 60% 40% 55% 45% / 50% 60% 40% 50%; background: var(--blob-3); animation: morph 14s ease-in-out infinite; }
.bd-glow { border-radius: 50%; }
.bd-glow.one { left: -160px; top: -200px; width: 820px; height: 820px; background: radial-gradient(closest-side, var(--glow-1), transparent); animation: bd-glow-1 24s ease-in-out infinite alternate; }
.bd-glow.two { left: 260px; bottom: -340px; width: 900px; height: 900px; background: radial-gradient(closest-side, var(--glow-2), transparent); animation: bd-glow-2 31s ease-in-out infinite alternate; }
.bd-glow.three { right: -220px; top: -160px; width: 860px; height: 860px; background: radial-gradient(closest-side, var(--glow-3), transparent); animation: bd-glow-3 27s ease-in-out infinite alternate; }
@keyframes bd-glow-1 { to { transform: translate(240px, 180px) scale(1.15); } }
@keyframes bd-glow-2 { to { transform: translate(-220px, -200px) scale(.9); } }
@keyframes bd-glow-3 { to { transform: translate(-260px, 240px); } }
.bd-lattice, .bd-ripple { inset: 0; background-size: 16px 16px; background-image: radial-gradient(var(--lattice) 1.6px, transparent 2px); }
.bd-ripple { background-image: radial-gradient(var(--ripple) 1.8px, transparent 2.3px); -webkit-mask: radial-gradient(closest-side, transparent 45%, #000 72%, transparent) 700px 60px / 900px 900px no-repeat; mask: radial-gradient(closest-side, transparent 45%, #000 72%, transparent) 700px 60px / 900px 900px no-repeat; animation: bd-ripple 13s linear infinite; }
@keyframes bd-ripple { from { -webkit-mask-position: -900px -900px; mask-position: -900px -900px; } to { -webkit-mask-position: 120vw 100vh; mask-position: 120vw 100vh; } }
.bd-rules { inset: 0; background-image: linear-gradient(var(--rule) 1px, transparent 1px), linear-gradient(90deg, var(--rule) 1px, transparent 1px); background-size: 24px 24px; }
.bd-across { left: 0; width: 160px; height: 1px; background: linear-gradient(90deg, transparent, var(--line)); animation: bd-across 9s linear infinite; }
.bd-down { top: 0; width: 1px; height: 160px; background: linear-gradient(transparent, var(--line)); animation: bd-down 9s linear infinite; }
@keyframes bd-across { from { transform: translateX(-160px); } to { transform: translateX(100vw); } }
@keyframes bd-down { from { transform: translateY(-160px); } to { transform: translateY(100vh); } }
.bd-window { left: -500px; top: -300px; width: 1700px; height: max(1600px, 150vh); animation: bd-window 48s ease-in-out infinite alternate; transform: rotate(24deg); }
.bd-window i { position: absolute; top: 0; bottom: 0; background: var(--beam); }
.bd-window i:nth-child(1) { left: 160px; width: 150px; } .bd-window i:nth-child(2) { left: 340px; width: 150px; } .bd-window i:nth-child(3) { left: 520px; width: 150px; } .bd-window i:nth-child(4) { left: 860px; width: 230px; }
@keyframes bd-window { from { transform: rotate(24deg) translateX(-160px); } to { transform: rotate(24deg) translateX(min(900px, 60vw)); } }
</style>
