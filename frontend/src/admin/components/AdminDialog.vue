<script setup>
import { nextTick, onMounted, ref, watch } from 'vue'

const props = defineProps({ open: Boolean, title: { type: String, default: '' }, wide: Boolean, xwide: Boolean })
const emit = defineEmits(['close'])
const dialog = ref(null)

async function sync() {
  await nextTick()
  if (!dialog.value) return
  if (props.open && !dialog.value.open) dialog.value.showModal()
  if (!props.open && dialog.value.open) dialog.value.close()
}

watch(() => props.open, sync)
onMounted(sync)
</script>

<template>
  <dialog ref="dialog" class="admin-dialog" :class="{ wide, xwide }" @cancel.prevent="emit('close')">
    <div class="dialog-body">
      <h2>{{ title }}</h2>
      <slot />
    </div>
  </dialog>
</template>
