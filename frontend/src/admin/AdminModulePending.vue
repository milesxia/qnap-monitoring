<script setup>
import { computed } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import { moduleByKey } from './modules.js'

const route = useRoute()
const mod = computed(() => moduleByKey[route.meta?.moduleKey])
</script>

<template>
  <section v-if="mod" class="admin-pending">
    <p class="admin-lead">{{ mod.summary }}</p>
    <p>这个页面会在 T08.1 第 2 阶段接入，后端已有 {{ mod.endpoints }} 个接口可用。现在可以在<RouterLink to="/admin">概览</RouterLink>中查看它的运行状态。</p>
    <p v-if="mod.hint">{{ mod.hint }}</p>
  </section>
</template>
