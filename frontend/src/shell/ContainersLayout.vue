<script setup>
import { RouterView } from 'vue-router'
import { CONTAINER_PAGES, PATHS } from './nav.js'
import PageTabs from './PageTabs.vue'

const tabs = CONTAINER_PAGES.map((item) => ({ title: item.title, to: PATHS[item.key] }))
</script>

<template>
  <div class="wrap admin-root">
    <header class="page-head"><h1>容器</h1><PageTabs :tabs="tabs" label="容器" /></header>
    <RouterView v-slot="{ Component, route }"><component :is="Component" :key="route.path" :class="{ sheet: route.meta.sheet }" /></RouterView>
  </div>
</template>
