<script setup>
import { computed } from 'vue'
import { DEFAULTS, DESIGNS, MOTIONS, SCHEMES, TILE_SIZES } from '../design/designs.js'
import { appearance, scheme } from '../lib/appearance.js'
import LanguageSwitch from '../components/LanguageSwitch.vue'
import DesignThumb from './DesignThumb.vue'
import WallpaperPanel from './WallpaperPanel.vue'

const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
const PLACES = [['left', '左边'], ['right', '右边'], ['top', '上面'], ['bottom', '下面']]
const place = computed({
  get: () => (appearance.homeDirection === 'row' ? (appearance.homeSwap ? 'right' : 'left') : (appearance.homeSwap ? 'bottom' : 'top')),
  set: (value) => Object.assign(appearance, { homeDirection: ['left', 'right'].includes(value) ? 'row' : 'column', homeSwap: ['right', 'bottom'].includes(value) }),
})
</script>

<template>
  <div>
    <div class="designs" role="group" aria-label="设计语言">
      <button v-for="item in DESIGNS" :key="item.id" type="button" :aria-pressed="appearance.design === item.id" @click="appearance.design = item.id"><DesignThumb :design="item.id" :scheme="scheme" /><strong>{{ item.name }}</strong><small>{{ item.summary }}</small></button>
    </div>
    <section class="panel setting-rows">
      <div class="setting-row"><span><strong>明暗</strong><small>每款设计都有浅色和深色。</small></span><div class="segmented" role="group" aria-label="明暗"><button v-for="[id, name] in SCHEMES" :key="id" type="button" :aria-pressed="appearance.scheme === id" @click="appearance.scheme = id">{{ name }}</button></div></div>
      <div class="setting-row"><span><strong>动效</strong><small v-if="reduced">系统开启了“减少动态效果”，所以现在都是静止的。</small><small v-else>标准：框、线条和背景都会动。柔和：只有曲线和指示灯会动。</small></span><div class="segmented" role="group" aria-label="动效"><button v-for="[id, name] in MOTIONS" :key="id" type="button" :aria-pressed="appearance.motion === id" @click="appearance.motion = id">{{ name }}</button></div></div>
      <div class="setting-row"><span><strong>系统数据放在哪一边</strong><small>两边的比例可以在首页拖动中间的分隔线调整。手机上总是上下两半，各自滑动。</small></span><div class="segmented" role="group" aria-label="系统数据放在哪一边"><button v-for="[id, name] in PLACES" :key="id" type="button" :aria-pressed="place === id" @click="place = id">{{ name }}</button></div></div>
      <div class="setting-row"><span><strong>格子大小</strong><small>格子越小，一行放得越多。</small></span><div class="segmented" role="group" aria-label="格子大小"><button v-for="[id, name] in TILE_SIZES" :key="id" type="button" :aria-pressed="appearance.tileSize === id" @click="appearance.tileSize = id">{{ name }}</button></div></div>
      <div v-if="appearance.homeSplit !== DEFAULTS.homeSplit" class="setting-row"><span><strong>两边的比例</strong><small>现在系统数据占 {{ appearance.homeSplit }}%。</small></span><button type="button" class="ghost" @click="appearance.homeSplit = DEFAULTS.homeSplit">恢复默认</button></div>
      <div class="setting-row"><span><strong>语言</strong><small>只影响这个浏览器。</small></span><LanguageSwitch /></div>
    </section>
    <section v-if="appearance.design === 'glass'" class="panel"><div class="panel-title"><h2>壁纸</h2></div><WallpaperPanel /></section>
  </div>
</template>

<style>
.designs { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(250px, 46%), 1fr)); gap: 14px; margin-bottom: 18px; }
.designs button { display: block; padding: 8px 8px 14px; border: 0; border-radius: min(var(--skin-radius), 22px); background: var(--skin-surface); color: inherit; text-align: left; box-shadow: 0 0 0 1px var(--skin-border-soft); transition: transform .35s var(--ease-pop), box-shadow .2s; } .designs button:hover { transform: translateY(-3px); } .designs button[aria-pressed="true"] { box-shadow: 0 0 0 3px var(--skin-accent); }
.designs svg { width: 100%; border-radius: min(var(--skin-radius), 15px); } .designs strong, .designs small { display: block; padding: 0 8px; } .designs strong { margin-top: 10px; font-size: 16px; } .designs small { color: var(--skin-muted); font-size: 14px; }
@media (max-width: 760px) { .designs small { font-size: 13px; } }
</style>
