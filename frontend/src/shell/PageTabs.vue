<script setup>
import { RouterLink, useRoute } from 'vue-router'
import { useActiveInView } from './activeInView.js'

defineProps({ tabs: { type: Array, required: true }, label: { type: String, required: true } })
const route = useRoute()
const bar = useActiveInView()
</script>

<template>
  <nav ref="bar" class="page-tabs" :aria-label="label">
    <RouterLink v-for="tab in tabs" :key="tab.to" :to="tab.to" :class="{ on: route.path === tab.to }" :aria-current="route.path === tab.to ? 'page' : undefined">{{ tab.title }}</RouterLink>
  </nav>
</template>
