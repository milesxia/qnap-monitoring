<script setup>
// "20 个在运行，3 个已停止": leads to the stopped ones for people who can start them.
import { computed } from 'vue'
import { services } from '../lib/home.js'
import { useSession } from '../lib/session.js'

defineProps({ text: { type: String, required: true } })
const { hasRole, user } = useSession()
const leads = computed(() => services.stopped > 0 && hasRole('operator') && !user?.value?.display)
</script>

<template>
  <RouterLink v-if="leads" class="count-link" :to="{ path: '/containers', query: { state: 'stopped' } }">{{ text }}</RouterLink>
  <span v-else>{{ text }}</span>
</template>
