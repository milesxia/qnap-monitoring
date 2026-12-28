<script setup>
import { computed } from 'vue'
import { RouterLink, RouterView, useRoute } from 'vue-router'
import { useSession } from '../lib/session.js'
import { useActiveInView } from './activeInView.js'
import { SETTINGS } from './nav.js'
import PageTabs from './PageTabs.vue'

const route = useRoute()
const bar = useActiveInView()
const { hasRole } = useSession()
const may = (page) => !page.role || hasRole(page.role)
const sections = computed(() => SETTINGS.map((section) => ({ ...section, pages: section.pages.filter(may) })).filter((section) => section.pages.length))
const current = computed(() => sections.value.find((section) => section.pages.some((page) => route.path === `/settings/${page.path}`)))
const tabs = computed(() => (current.value?.pages || []).map((page) => ({ title: page.title, to: `/settings/${page.path}` })))
</script>

<template>
  <div class="wrap settings admin-root">
    <nav v-if="sections.length > 1" ref="bar" class="settings-nav" aria-label="设置分类">
      <RouterLink v-for="section in sections" :key="section.key" :to="`/settings/${section.pages[0].path}`" :class="{ on: current?.key === section.key }" :aria-current="current?.key === section.key ? 'page' : undefined">{{ section.title }}</RouterLink>
    </nav>
    <div class="settings-body">
      <header class="page-head"><h1>{{ current?.title || '设置' }}</h1><PageTabs v-if="tabs.length > 1" :tabs="tabs" :label="current.title" /></header>
      <RouterView v-slot="{ Component, route: here }"><component :is="Component" :key="here.path" :class="{ sheet: here.meta.sheet }" /></RouterView>
    </div>
  </div>
</template>
