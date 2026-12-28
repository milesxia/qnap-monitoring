<script setup>
import { computed } from 'vue'
import FlowChart from '../components/FlowChart.vue'
import CardIcon from './CardIcon.vue'
import { describeTile } from './tile.js'

const props = defineProps({
  card: { type: Object, default: null }, container: { type: Object, default: null }, live: { type: Object, default: null }, node: { type: Object, default: null },
  site: { type: Boolean, default: false }, chart: { type: Boolean, default: false }, history: { type: Array, default: () => [] }, tick: { type: Number, default: 0 }, iconSize: { type: Number, default: 40 }, wide: { type: Boolean, default: false },
})
const info = computed(() => describeTile(props))
const values = computed(() => info.value.spark || props.history)
defineExpose({ info })
</script>

<template>
  <template v-if="site"><CardIcon :card="card" :size="26" /><strong class="tile-name" translate="no">{{ card?.title }}</strong></template>
  <template v-else>
    <span v-if="info.active" class="tile-frame m-frame" aria-hidden="true"><svg><rect x="1" y="1" pathLength="100" /></svg></span>
    <span class="tile-top">
      <CardIcon :card="card" :size="iconSize" />
      <span v-if="info.lead" class="tile-lead num">{{ info.lead }}</span>
      <span v-else-if="info.cpu || info.memory" class="tile-use num"><span v-if="info.cpu" title="CPU">{{ info.cpu }}</span><span v-if="info.memory" title="内存">{{ info.memory }}</span></span>
    </span>
    <span v-if="chart" class="tile-chart"><FlowChart v-if="!info.stopped" :values="values" :points="24" :height="26" :width="1.4" :floor="2" :tick="tick" :interval="15000" /><i v-else></i></span>
    <span class="tile-text">
      <strong class="tile-name" translate="no">{{ card?.title }}</strong>
      <span class="tile-state"><i class="tile-lamp" :data-tone="info.state.tone" aria-hidden="true"></i><span class="tile-label" :data-tone="info.state.tone">{{ info.state.label }}</span><template v-if="wide"><span v-for="part in info.detail" :key="part" class="tile-extra">{{ part }}</span><span v-if="info.lead && info.cpu && !info.detail.length" class="tile-extra">CPU {{ info.cpu }}</span></template></span>
    </span>
  </template>
</template>
