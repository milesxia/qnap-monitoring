<script setup>
// Time charts with axes, legend and tooltip. The chart library loads with the first one.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { localizeChart, uiLocale } from '../i18n/index.js'
import { appearance, motion, scheme } from '../lib/appearance.js'
import { niceRateMax } from '../lib/chart.js'
import { formatBytes } from '../lib/format.js'
import { formatBitsRate } from '../monitor/pcie.js'

const props = defineProps({
  series: { type: Array, required: true }, // [{ name, data: [[time, value]] }]
  unit: { type: String, default: '' }, min: { type: Number, default: null }, max: { type: Number, default: null },
  label: { type: String, required: true },
})
const el = ref(null)
let chart = null
let observer = null
let gone = false
const empty = computed(() => !props.series.some((item) => item.data.length))
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim()

function axisText(value) {
  if (props.unit === '%') return `${Math.round(value)}%`
  if (props.unit === '°C') return `${Math.round(value)}°`
  if (props.unit === 'B/s') return `${formatBytes(value)}/s`
  const short = new Intl.NumberFormat(uiLocale(), { notation: 'compact', maximumFractionDigits: 1 }).format(value)
  if (props.unit === 'bit/s') return formatBitsRate(value)
  return props.unit === 'W' ? `${short} W` : short
}
const valueText = (value) => (value === null || value === undefined ? '—' : props.unit === 'B/s' ? `${formatBytes(value)}/s` : props.unit === '%' || props.unit === '°C' ? `${Number(value).toFixed(1)}${props.unit === '%' ? '%' : ' °C'}` : axisText(value))

function option() {
  const text = css('--skin-muted')
  const grid = css('--skin-border-soft')
  const palette = scheme.value === 'dark' ? ['--line', '--line-2'].map(css).concat(['#a6d98c', '#d7a6f0', '#f09fb0', '#8fd6d0', '#e6d37a', '#b4b9f2']) : ['--line', '--line-2'].map(css).concat(['#3f7a2a', '#7b3fa0', '#b03555', '#1f7a75', '#7a6100', '#4a50b0'])
  const single = props.series.length <= 2
  const top = props.unit === 'B/s' ? niceRateMax(props.series.flatMap((item) => item.data.map((point) => point[1])), 1024) : props.max
  return {
    animation: motion.value === 'full', animationDuration: 700, animationDurationUpdate: 300, animationEasing: 'cubicOut',
    color: palette, textStyle: { fontFamily: css('--font') },
    grid: { left: 6, right: 12, top: single ? 34 : 44, bottom: 4, containLabel: true },
    legend: { type: 'scroll', top: 0, left: 0, icon: 'roundRect', itemWidth: 14, itemHeight: 4, textStyle: { color: text, fontSize: 13 }, pageTextStyle: { color: text }, pageIconColor: text },
    tooltip: { trigger: 'axis', confine: true, backgroundColor: css('--skin-surface-strong'), borderColor: css('--skin-border'), textStyle: { color: css('--skin-text'), fontSize: 13 }, axisPointer: { lineStyle: { color: css('--skin-border') } }, valueFormatter: valueText },
    xAxis: { type: 'time', axisLine: { lineStyle: { color: grid } }, axisTick: { show: false }, axisLabel: { color: text, fontSize: 12, hideOverlap: true }, splitLine: { show: false } },
    yAxis: { type: 'value', min: props.min ?? undefined, max: top ?? undefined, interval: props.unit === 'B/s' ? top / 4 : undefined, axisLabel: { color: text, fontSize: 12, formatter: axisText }, splitLine: { lineStyle: { color: grid } } },
    series: props.series.map((item, index) => ({ name: item.name, type: 'line', smooth: 0.25, showSymbol: item.data.length === 1, connectNulls: true, data: item.data, lineStyle: { width: 2 }, areaStyle: single && index === 0 ? { opacity: 0.12 } : undefined })),
  }
}
async function draw() {
  if (!chart) {
    const { default: echarts } = await import('../lib/echarts.js')
    if (gone || !el.value) return
    if (!chart) chart = localizeChart(echarts.init(el.value))
  }
  chart.setOption(option(), true)
}
watch(() => [props.series, props.unit, scheme.value, appearance.design], draw)
onMounted(() => {
  draw()
  observer = new ResizeObserver(() => chart?.resize())
  observer.observe(el.value)
})
onBeforeUnmount(() => {
  gone = true
  observer?.disconnect()
  chart?.dispose()
})
</script>

<template>
  <div class="linechart"><div ref="el" role="img" :aria-label="label"></div><p v-if="empty">这段时间没有数据</p></div>
</template>

<style>
.linechart { position: relative; }
.linechart > div { width: 100%; height: 230px; }
.linechart > p { position: absolute; inset: 0; display: grid; place-items: center; color: var(--skin-muted); font-size: 14px; }
</style>
