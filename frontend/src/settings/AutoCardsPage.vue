<script setup>
import AddressPanel from '../admin/components/AddressPanel.vue'
import AutoCardsPanel from '../admin/components/AutoCardsPanel.vue'
import ProtectedContainersPanel from '../admin/components/ProtectedContainersPanel.vue'
</script>

<template>
  <div class="panels"><div class="panel"><AutoCardsPanel /></div><div class="panel"><AddressPanel /></div><div class="panel"><ProtectedContainersPanel /></div></div>
</template>

<style>
.panels .drawer-section, .panels .drawer-section > :first-child { margin-top: 0; }
</style>
