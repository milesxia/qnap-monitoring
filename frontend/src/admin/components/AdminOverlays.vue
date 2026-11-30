<script setup>
import { confirmState, settleConfirm } from '../../lib/confirm.js'
import { toasts } from '../../lib/toast.js'
import AdminDialog from './AdminDialog.vue'
</script>

<template>
  <AdminDialog :open="confirmState.open" :title="confirmState.title" @close="settleConfirm(false)">
    <p v-if="confirmState.message">{{ confirmState.message }}</p>
    <div class="admin-actions admin-dialog-actions">
      <button type="button" class="admin-button" @click="settleConfirm(false)">取消</button>
      <button type="button" class="admin-button" :class="confirmState.danger ? 'danger' : 'primary'" @click="settleConfirm(true)">{{ confirmState.confirmLabel }}</button>
    </div>
  </AdminDialog>
  <div class="admin-toasts" aria-live="polite">
    <p v-for="item in toasts" :key="item.id" class="admin-toast" :data-tone="item.tone">{{ item.message }}</p>
  </div>
</template>
