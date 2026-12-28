<script setup>
import { computed } from 'vue'
import { FAN, scallop, turnSeconds } from '../../design/shapes.js'
import { useFigures } from '../figures.js'

const { s, f, series, state, now } = useFigures()
const flower = scallop(200, 200, 176, 14, 12)
const cookie = scallop(200, 200, 170, 18, 9)
const wavy = `M0 10${Array.from({ length: 16 }, (_, index) => ` q15 ${index % 2 ? 14 : -14} 30 0`).join('')}`
const hello = computed(() => { const hour = now.value.getHours(); return hour < 5 ? '夜深了' : hour < 11 ? '早上好' : hour < 14 ? '中午好' : hour < 18 ? '下午好' : '晚上好' })
// The bars are the last measurements of the download rate; every fourth is the upload rate.
const bars = computed(() => {
  const rx = series.rx.slice(-18)
  const tx = series.tx.slice(-18)
  const top = Math.max(200000, ...rx, ...tx)
  return Array.from({ length: 18 }, (_, index) => {
    const up = index % 4 === 3
    const value = (up ? tx : rx)[index - (18 - rx.length)] ?? 0
    return { up, height: `${Math.round(12 + Math.sqrt(value / top) * 80)}px`, delay: `${-index * 0.13}s`, time: `${0.9 + (index % 5) * 0.17}s`, busy: value > top * 0.02 }
  })
})
</script>

<template>
  <section class="sys sys-blocks" aria-label="系统运行数据">
    <header><svg class="bk-turn m-frame" viewBox="0 0 400 400" aria-hidden="true"><path :d="cookie" /></svg><h1><span>{{ hello }}</span><small>{{ state || s.device }}</small></h1></header>
    <div class="bk cpu"><svg class="bk-flower" viewBox="0 0 400 400" aria-hidden="true" :style="{ animationDuration: `${Math.max(3, 24 - (s.cpu || 0) * 0.22)}s` }"><path :d="flower" /></svg><p><strong class="num">{{ f.cpu }}%</strong><span>CPU</span></p></div>
    <div class="bk mem"><span>内存</span><strong class="num">{{ f.memory }}%</strong><div class="bk-wave" aria-hidden="true"><i :style="{ width: `${s.memory || 0}%` }"><svg viewBox="0 0 480 20" preserveAspectRatio="none"><path :d="wavy" /></svg></i><b></b></div></div>
    <div class="bk net"><p class="num"><strong>↓ {{ f.down[0] }}<small>{{ f.down[1] }}</small></strong><strong>↑ {{ f.up[0] }}<small>{{ f.up[1] }}</small></strong></p><div class="bk-bars" aria-hidden="true"><i v-for="(bar, index) in bars" :key="index" :class="{ up: bar.up, still: !bar.busy }" :style="{ height: bar.height, animationDelay: bar.delay, animationDuration: bar.time }"></i></div></div>
    <div class="bk heat"><div><span>温度</span><strong class="num">{{ f.temp }}°C</strong><span v-if="f.hasFan" class="num">{{ f.fan }} 转/分</span></div><svg v-if="f.hasFan" class="sys-fan" viewBox="0 0 24 24" aria-hidden="true" :style="{ animationDuration: `${turnSeconds(s.fan)}s` }"><path :d="FAN" /></svg></div>
    <div class="bk disk"><span>硬盘</span><ul class="num" :class="{ many: f.disks.length > 4 }"><li v-for="disk in f.disks" :key="disk.id" :title="`硬盘 ${disk.id}：${disk.health.label}`"><i :data-tone="disk.health.tone" :style="{ animationDelay: disk.delay }"></i>{{ disk.short }}</li></ul><p v-if="!f.disks.length">没有读到硬盘</p></div>
    <div class="bk pool"><p><span>存储</span><strong class="num">{{ f.storageText }}</strong></p><div v-if="s.storage !== null" class="bk-wave" aria-hidden="true"><i :style="{ width: `${s.storage}%` }"><svg viewBox="0 0 480 20" preserveAspectRatio="none"><path :d="wavy" /></svg></i><b></b></div><p v-else>正在统计，第一次需要几分钟</p></div>
  </section>
</template>

<style>
.sys-blocks { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.sys-blocks header { position: relative; grid-column: span 2; min-height: 156px; display: flex; align-items: center; padding: 26px 28px; border-radius: 44px; background: var(--skin-accent); color: var(--on-accent); overflow: hidden; }
.sys-blocks h1 { position: relative; font-size: clamp(26px, 9cqi, 36px); line-height: 1.25; font-weight: 700; }
.sys-blocks h1 span, .sys-blocks h1 small { display: block; }
.sys-blocks h1 small { margin-top: 4px; font-size: .62em; font-weight: 600; }
.bk-turn { position: absolute; right: -46px; top: -30px; width: 210px; height: 210px; fill: color-mix(in srgb, var(--on-accent) 14%, var(--skin-accent)); animation: turn 44s linear infinite; }
.bk { min-width: 0; font-size: 16px; font-weight: 500; }
.bk strong { font-weight: 700; line-height: 1; }
.bk.cpu { position: relative; min-height: 196px; display: grid; place-items: center; border-radius: 40px; background: var(--t1); }
.bk-flower { position: absolute; inset: 0; margin: auto; width: min(176px, 92%); height: min(176px, 92%); fill: var(--d1); animation: turn 18s linear infinite; }
.bk.cpu p { position: relative; text-align: center; color: var(--on-deep); } .bk.cpu strong { display: block; font-size: 40px; } .bk.cpu span { font-size: 15px; }
.bk.mem { min-height: 196px; padding: 24px 22px; border-radius: 40px 40px 14px 40px; background: var(--t4); }
.bk.mem strong { display: block; margin-top: 10px; font-size: clamp(30px, 10cqi, 40px); }
.bk-wave { display: flex; align-items: center; gap: 6px; height: 20px; margin-top: 16px; }
.bk-wave i { flex: none; min-width: 24px; height: 20px; overflow: hidden; transition: width 1.8s ease; }
.bk-wave svg { width: 480px; height: 20px; fill: none; stroke: var(--d4); stroke-width: 6; stroke-linecap: round; animation: sys-flow 7s linear infinite; }
.bk-wave b { flex: 1; height: 6px; border-radius: 3px; background: color-mix(in srgb, var(--d4) 28%, transparent); }
.bk.net { grid-column: span 2; min-height: 142px; display: flex; gap: 20px; padding: 20px 24px; border-radius: 40px; background: var(--t2); }
.bk.net p { flex: none; min-width: 128px; display: grid; align-content: center; gap: 12px; } .bk.net strong { font-size: 25px; white-space: nowrap; } .bk.net small { margin-left: 5px; font-size: 14px; font-weight: 500; }
.bk-bars { flex: 1; min-width: 0; display: flex; align-items: center; justify-content: space-between; overflow: hidden; }
.bk-bars i { width: 8px; border-radius: 4px; background: var(--d2); animation: bk-bar 1.2s ease-in-out infinite; transition: height 1.6s ease; } .bk-bars i.up { background: var(--d7); } .bk-bars i.still { animation: none; }
@keyframes bk-bar { 50% { transform: scaleY(.45); } }
.bk.heat, .bk.disk { min-height: 148px; padding: 20px; background: var(--t3); border-radius: 40px 14px 40px 40px; }
.bk.heat { display: flex; justify-content: space-between; } .bk.heat strong { display: block; margin: 8px 0 14px; font-size: 32px; } .bk.heat .sys-fan { width: 58px; height: 58px; fill: var(--d3); }
.bk.heat div span:last-child:not(:first-child) { font-size: 14px; }
.bk.disk { display: flex; flex-direction: column; justify-content: space-between; border-radius: 40px; background: var(--t5); }
.bk.disk ul { display: flex; gap: 4px clamp(4px, 5cqi, 18px); padding: 0; list-style: none; font-size: 13px; text-align: center; }
.bk.disk ul.many { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 6px 2px; } .bk.disk ul.many i { width: 18px; height: 14px; margin-bottom: 1px; } .bk.disk ul.many li { line-height: 17px; font-size: 12px; }
.bk.disk i { display: block; width: 26px; height: 42px; margin: 0 auto 4px; border-radius: 13px; background: var(--d5); transform-origin: 50% 100%; animation: bk-pop 1.8s ease-in-out infinite; } .bk.disk i[data-tone="warn"], .bk.disk i[data-tone="bad"] { background: var(--bad); }
@keyframes bk-pop { 50% { transform: scaleY(.76); } }
.bk.pool { grid-column: span 2; padding: 20px 24px; border-radius: 14px 40px 40px 40px; background: var(--t7); } .bk.pool p { display: flex; justify-content: space-between; } .bk.pool .bk-wave { margin-top: 12px; } .bk.pool svg { stroke: var(--d7); } .bk.pool b { background: color-mix(in srgb, var(--d7) 28%, transparent); }
</style>
