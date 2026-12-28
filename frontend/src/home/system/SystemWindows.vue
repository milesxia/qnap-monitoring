<script setup>
// The windows under the main figures. The markup is the same for all six design
// languages; the styles below give each its own bars, corners and colours.
import { FAN } from '../../design/shapes.js'
import { formatBytes } from '../../lib/format.js'
import { system } from '../../lib/metrics.js'
import { useWindows } from './windows.js'

const { data, list, temps, fans, cards, volumes, shares, moreShares, network, processes, device } = useWindows()
</script>

<template>
  <div class="wins" aria-label="详细监控">
    <section v-for="(win, index) in list" :key="win.id" class="win" :data-win="win.id" :style="{ '--n': index }">
      <header><h2>{{ win.title }}</h2>
        <span v-if="win.id === 'storage' && system.storage !== null" class="num">已用 {{ Math.round(system.storage) }}%</span>
        <span v-else-if="win.id === 'network'">{{ network.path }}</span><span v-else-if="win.id === 'fans' && fans.length" class="num">{{ fans.length }} 个</span><span v-else-if="win.id === 'cards' && cards.length" class="num">{{ cards.length }} 张</span>
      </header>

      <template v-if="win.id === 'temps'">
        <ul v-if="temps.length" class="wn-rows"><li v-for="row in temps" :key="row.key" :title="row.detail || undefined"><span class="wn-name"><i v-if="row.health" class="sys-lamp" :data-tone="row.health.tone" role="img" :aria-label="`健康：${row.health.label}`"></i>{{ row.label }}<small v-if="row.detail && !row.health" translate="no">{{ row.detail }}</small></span><i class="wn-bar" aria-hidden="true" :class="{ warm: row.warm }"><b :style="{ width: `${row.width}%` }"></b></i><strong class="num">{{ Math.round(row.value) }}<small>°C</small></strong></li></ul>
        <p v-else class="wn-none">还没有读到温度。</p>
      </template>

      <template v-else-if="win.id === 'fans'">
        <ul v-if="fans.length" class="wn-fans"><li v-for="fan in fans" :key="fan.key"><svg class="sys-fan" viewBox="0 0 24 24" aria-hidden="true" :style="{ animationDuration: fan.turn }"><path :d="FAN" /></svg><span>{{ fan.name }}</span><strong class="num">{{ fan.rpm }}<small>转/分</small></strong></li></ul>
        <p v-else class="wn-none">还没有读到风扇转速。</p>
      </template>

      <template v-else-if="win.id === 'cards'">
        <article v-for="card in cards" :key="card.key" class="wn-card"><p class="wn-title"><strong translate="no">{{ card.name }}</strong><span><span>{{ card.kind }}</span><template v-for="part in card.detail" :key="part"> · <span>{{ part }}</span></template></span></p>
          <ul v-if="card.bars.length" class="wn-rows two"><li v-for="bar in card.bars" :key="bar.key"><span class="wn-name">{{ bar.label }}</span><i class="wn-bar" aria-hidden="true"><b :style="{ width: `${bar.width}%` }"></b></i><strong class="num">{{ bar.text }}</strong></li></ul>
          <dl v-if="card.stats.length" class="wn-stats"><div v-for="stat in card.stats" :key="stat.key"><dt>{{ stat.label }}</dt><dd class="num">{{ stat.display }}</dd></div></dl>
          <p v-if="card.message" class="wn-none">{{ card.message }}</p></article>
        <p v-if="!cards.length" class="wn-none"><template v-if="data.pcie_other?.length">没有识别出扩展卡。另有 {{ data.pcie_other.length }} 个机内设备，可以在<RouterLink to="/monitor">监控页</RouterLink>里查看和指定。</template><template v-else>没有插扩展卡。</template></p>
      </template>

      <template v-else-if="win.id === 'storage'">
        <ul v-if="volumes.length" class="wn-volumes"><li v-for="row in volumes" :key="row.key"><p><span translate="no">{{ row.name }}</span><strong class="num">{{ row.text }}</strong></p><i class="wn-bar" role="img" :aria-label="`${row.name} 已用 ${Math.round(row.percent)}%`" :class="{ warm: row.percent >= 90 }"><b :style="{ width: `${row.percent}%` }"></b></i><p class="wn-sub num"><span>已用 {{ row.percent.toFixed(1) }}%</span><span>剩余 {{ formatBytes(row.free) }}</span></p></li></ul>
        <template v-if="shares.length"><h3>共享文件夹</h3><ul class="wn-rows thin"><li v-for="row in shares" :key="row.key"><span class="wn-name" translate="no">{{ row.name }}</span><i class="wn-bar" aria-hidden="true"><b :style="{ width: `${row.width}%` }"></b></i><strong v-if="row.failed" class="bad">统计失败</strong><strong v-else class="num">{{ formatBytes(row.size) }}</strong></li></ul><RouterLink v-if="moreShares" class="wn-more" to="/monitor">另有 {{ moreShares }} 个，在监控页查看</RouterLink></template>
        <p v-else-if="!volumes.length" class="wn-none">还没有读到数据卷。</p>
      </template>

      <ul v-else-if="win.id === 'network'" class="wn-net"><li v-for="row in network.rows" :key="row.key" :class="{ off: !row.up }"><span class="wn-name">{{ row.name }}<small translate="no">{{ row.detail }}</small></span><span class="wn-link">{{ row.state }}</span><span class="num">↓ {{ row.down }}</span><span class="num">↑ {{ row.upload }}</span></li></ul>

      <template v-else-if="win.id === 'processes'">
        <ul v-if="processes.length" class="wn-rows thin"><li v-for="row in processes" :key="row.key"><span class="wn-name" translate="no">{{ row.name }}</span><span class="wn-side num">{{ formatBytes(row.memory) }}</span><strong class="num">{{ row.cpu.toFixed(1) }}<small>%</small></strong></li></ul>
        <p v-else class="wn-none">第一次统计需要一分钟。</p>
      </template>

      <dl v-else-if="win.id === 'device'" class="wn-info"><div v-for="row in device" :key="row.key"><dt>{{ row.label }}</dt><dd class="num" :data-tone="row.tone">{{ row.value }}</dd></div></dl>
    </section>
  </div>
</template>

<style>
.wins { --win-gap: 14px; --bar: 8px; display: grid; grid-template-columns: repeat(auto-fit, minmax(min(330px, 100%), 1fr)); align-items: start; gap: var(--win-gap); margin-top: var(--win-gap); }
.win { min-width: 0; padding: 18px 20px 20px; border-radius: 26px; background: var(--skin-surface); font-size: 15px; }
.win > header { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; margin-bottom: 12px; } .win h2 { min-width: 0; overflow-wrap: anywhere; font-size: 15px; font-weight: 600; } .win > header span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--win-muted, var(--skin-muted)); font-size: 13px; }
.win h3 { margin: 18px 0 8px; font-size: 13px; font-weight: 500; color: var(--win-muted, var(--skin-muted)); }
.win small { margin-left: 3px; font-size: 12px; font-weight: 400; color: var(--win-muted, var(--skin-muted)); }
.win ul { margin: 0; padding: 0; list-style: none; }
.wn-rows { display: grid; gap: 11px; } .wn-rows li { display: grid; grid-template-columns: 112px minmax(0, 1fr) auto; align-items: center; gap: 12px; min-height: 22px; } .wn-rows.two li { grid-template-columns: var(--two, 40px) minmax(0, 1fr) auto; } .wn-rows.thin li { grid-template-columns: minmax(80px, 38%) minmax(0, 1fr) auto; } .wn-rows.thin { gap: 7px; font-size: 14px; }
.wn-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; } .wn-name small { display: block; margin: 0; overflow: hidden; text-overflow: ellipsis; line-height: 1.35; }
/* a lamp beside the disk's name */ .wn-name .sys-lamp { display: inline-block; margin-right: 7px; } .wn-rows strong { min-width: 44px; text-align: right; font-weight: 600; white-space: nowrap; } .wn-rows strong.bad { color: var(--bad); } .wn-more { display: inline-flex; align-items: center; min-height: 32px; margin-top: 4px; font-size: 13px; color: inherit; text-decoration: underline; text-underline-offset: 3px; } .wn-side { text-align: right; color: var(--win-muted, var(--skin-muted)); }
.wn-bar { display: block; height: var(--bar); border-radius: calc(var(--bar) / 2); background: var(--win-track, var(--track)); overflow: hidden; } .wn-bar b { display: block; height: 100%; min-width: var(--bar); border-radius: inherit; background: var(--win-line, var(--line)); transition: width 1.6s ease; } .wn-bar.warm b { background: var(--bad); }
.wn-fans { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(150px, 100%), 1fr)); gap: 12px 16px; } .wn-fans li { display: grid; grid-template-columns: 34px minmax(0, 1fr); gap: 0 11px; align-items: center; } .wn-fans svg { grid-row: span 2; width: 34px; height: 34px; fill: var(--win-line, var(--line)); } .wn-fans span { font-size: 13px; line-height: 1.35; color: var(--win-muted, var(--skin-muted)); } .wn-fans strong { font-size: 18px; line-height: 1.25; font-weight: 600; }
.wn-card + .wn-card { margin-top: 16px; padding-top: 16px; border-top: 1px solid var(--win-rule, var(--skin-border-soft)); } .wn-title { margin-bottom: 10px; line-height: 1.4; } .wn-title strong { display: block; font-weight: 600; } .wn-title span { font-size: 13px; color: var(--win-muted, var(--skin-muted)); }
.wn-stats { display: grid; grid-template-columns: repeat(auto-fill, minmax(76px, 1fr)); gap: 10px 8px; margin-top: 14px; } .wn-stats dt { font-size: 12px; color: var(--win-muted, var(--skin-muted)); } .wn-stats dd { font-size: 14px; font-weight: 600; white-space: nowrap; }
.wn-volumes { display: grid; gap: 16px; } .wn-volumes p { display: flex; justify-content: space-between; gap: 12px; } .wn-volumes strong { font-weight: 600; white-space: nowrap; } .wn-volumes .wn-bar { --bar: 12px; margin: 7px 0 5px; } .wn-sub { font-size: 13px; color: var(--win-muted, var(--skin-muted)); }
.wn-net { display: grid; gap: 10px; } .wn-net li { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 0 12px; } .wn-net li > span { font-size: 13px; } .wn-net .wn-name { grid-row: span 2; font-size: 15px; } .wn-net li > .num { grid-column: 2; display: none; } .wn-net li:not(.off) { grid-template-columns: minmax(0, 1fr) auto auto; } .wn-net li:not(.off) .wn-link { grid-column: 2 / -1; text-align: right; } .wn-net li:not(.off) > .num { display: block; grid-column: auto; } .wn-link { color: var(--win-muted, var(--skin-muted)); } .wn-net .off { opacity: .6; } .wn-net .off .wn-link { grid-row: 1; }
.wn-info { display: grid; gap: 8px; font-size: 14px; } .wn-info div { display: flex; justify-content: space-between; gap: 16px; } .wn-info dt { flex: none; color: var(--win-muted, var(--skin-muted)); } .wn-info dd { text-align: right; } .wn-info dd[data-tone="bad"] { color: var(--bad); }
.wn-none { font-size: 14px; color: var(--win-muted, var(--skin-muted)); } .wn-none a { margin: 0 3px; }

:root:lang(en) .wins { --two: 88px; }
:root[data-design="glass"] .win { box-shadow: var(--skin-shadow); }
:root[data-design="blocks"] .wins { --win-gap: 12px; --bar: 14px; } :root[data-design="blocks"] .win { --win-muted: color-mix(in srgb, var(--skin-text) 78%, transparent); --win-line: var(--d2); --win-track: color-mix(in srgb, var(--d2) 24%, transparent); --win-rule: color-mix(in srgb, var(--d2) 26%, transparent); padding: 22px 24px 24px; border-radius: 40px; background: var(--t2); font-weight: 500; } :root[data-design="blocks"] .win h2, :root[data-design="blocks"] .win strong { font-weight: 700; } :root[data-design="blocks"] .win h2 { font-size: 17px; }
:root[data-design="blocks"] .win:nth-child(4n + 1) { --win-line: var(--d3); --win-track: color-mix(in srgb, var(--d3) 24%, transparent); background: var(--t3); border-radius: 40px 14px 40px 40px; } :root[data-design="blocks"] .win:nth-child(4n + 2) { --win-line: var(--d5); --win-track: color-mix(in srgb, var(--d5) 24%, transparent); background: var(--t5); } :root[data-design="blocks"] .win:nth-child(4n + 3) { --win-line: var(--d1); --win-track: color-mix(in srgb, var(--d1) 24%, transparent); background: var(--t1); border-radius: 40px 40px 14px 40px; } :root[data-design="blocks"] .win:nth-child(4n) { --win-line: var(--d7); --win-track: color-mix(in srgb, var(--d7) 24%, transparent); background: var(--t7); }
:root[data-design="type"] .wins { --win-gap: 18px; --bar: 14px; } :root[data-design="type"] .win { padding: 20px 24px 24px; border-radius: 30px; } :root[data-design="type"] .win h2 { font-size: 20px; font-weight: 700; } :root[data-design="type"] .win strong { font-weight: 700; }
:root[data-design="dots"] .wins { --win-gap: 12px; --bar: 8px; } :root[data-design="dots"] .win { padding: 20px 24px 22px; border-radius: 28px; } :root[data-design="dots"] .win h2, :root[data-design="dots"] .win strong { font-weight: 500; } :root[data-design="dots"] .wn-bar, :root[data-design="dots"] .wn-volumes .wn-bar { --bar: 8px; border-radius: 0; background: radial-gradient(circle, var(--dot-off) 0 3px, transparent 3.4px) 0 0 / 10px 8px; } :root[data-design="dots"] .wn-bar b { border-radius: 0; background: radial-gradient(circle, var(--skin-text) 0 3px, transparent 3.4px) 0 0 / 10px 8px; } :root[data-design="dots"] .wn-bar.warm b { background: radial-gradient(circle, var(--bad) 0 3px, transparent 3.4px) 0 0 / 10px 8px; } :root[data-design="dots"] .wn-fans svg { fill: var(--skin-text); }
:root[data-design="grid"] .wins { --win-gap: 16px; --bar: 10px; } :root[data-design="grid"] .win { padding: 0; border: 1px solid var(--skin-border); border-top: 2px solid var(--skin-text); border-radius: 0; font-size: 14px; } :root[data-design="grid"] .win > header { margin: 0; padding: 10px 12px; border-bottom: 1px solid var(--skin-border); } :root[data-design="grid"] .win h2 { font-size: 14px; } :root[data-design="grid"] .win > :not(header) { padding: 12px; } :root[data-design="grid"] .win h3 { margin: 0; padding: 10px 12px 0 !important; border-top: 1px solid var(--skin-border); } :root[data-design="grid"] .win strong { font-weight: 500; } :root[data-design="grid"] .wn-bar, :root[data-design="grid"] .wn-bar b { border-radius: 0; } :root[data-design="grid"] .wn-bar b { background: repeating-linear-gradient(115deg, rgba(255, 255, 255, .34) 0 6px, transparent 6px 16px) var(--line); } :root[data-design="grid"] .wn-bar.warm b { background: var(--bad); } :root[data-design="grid"] .wn-card + .wn-card { margin: 0; border-color: var(--skin-border); }
:root[data-design="keys"] .wins { --win-gap: 16px; --bar: 6px; } :root[data-design="keys"] .win { --win-muted: #c6caca; --win-line: #ff8a3c; --win-track: #191c1d; --win-rule: #565c5d; --bad: #ff6a5c; border-radius: 14px; background: var(--panel); color: #f0f1f1; box-shadow: 0 10px 26px rgba(0, 0, 0, .22); } :root[data-design="keys"] .win h2, :root[data-design="keys"] .win strong { font-weight: 500; } :root[data-design="keys"] .wn-bar { border-radius: 3px; box-shadow: inset 0 1px 2px rgba(0, 0, 0, .6); } :root[data-design="keys"] .wn-volumes .wn-bar { --bar: 9px; }
@container (max-width: 330px) { .wn-rows.two li { grid-template-columns: minmax(0, 1fr) auto; } .wn-rows.two .wn-bar { grid-column: 1 / -1; order: 3; } .wn-rows li { grid-template-columns: 76px minmax(0, 1fr) auto; gap: 8px; } }
</style>
