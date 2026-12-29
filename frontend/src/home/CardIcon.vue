<script setup>
// A card's icon: the user's text or picture, a built-in app shape on its brand
// colour, or its initials on the colour of what it is for.
import { computed, ref, watch } from 'vue'
import { initials, textIcon } from '../lib/cardExtras.js'
import { iconUrl } from '../lib/icons.js'
import { GLYPHS, readableOn } from './glyphs.js'

const props = defineProps({ card: { type: Object, default: null }, size: { type: Number, default: 40 } })
const failed = ref(false)
watch(() => props.card?.icon_ref, () => { failed.value = false })
const text = computed(() => textIcon(props.card))
const look = computed(() => props.card?.look || {})
const letters = computed(() => initials(props.card?.title || props.card?.name))
const own = computed(() => Boolean(props.card?.icon_ref) && !String(props.card.icon_ref).startsWith('builtin:') && !failed.value)
const color = computed(() => text.value?.color || look.value.color || '#5b6b78')
</script>

<template>
  <span class="card-icon" :class="{ picture: own && !text }" :style="{ '--size': `${size}px`, '--icon': color, '--on-icon': readableOn(color) }" aria-hidden="true">
    <span v-if="text" class="card-icon-text" translate="no" :data-len="Array.from(text.text).length">{{ text.text }}</span>
    <img v-else-if="own" :src="iconUrl(card.icon_ref)" alt="" loading="lazy" draggable="false" @error="failed = true" />
    <i v-else-if="look.shape" class="card-icon-shape" :style="{ '--shape': `url(/api/navigation/icons/assets/builtin/${encodeURIComponent(look.shape)})` }"></i>
    <span v-else-if="letters" class="card-icon-text" translate="no" :data-len="letters.length">{{ letters }}</span>
    <svg v-else viewBox="0 0 24 24"><path :d="GLYPHS[look.glyph] || GLYPHS.container" /></svg>
  </span>
</template>

<style>
.card-icon { flex: none; display: grid; place-items: center; width: var(--size); height: var(--size); border-radius: calc(var(--size) * .3); background: var(--icon); color: var(--on-icon); overflow: hidden; }
.card-icon.picture { background: none; }
.card-icon img { width: 100%; height: 100%; object-fit: contain; }
.card-icon svg { width: 56%; height: 56%; fill: none; stroke: currentColor; stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; }
.card-icon-shape { width: 56%; height: 56%; background: currentColor; -webkit-mask: var(--shape) center / contain no-repeat; mask: var(--shape) center / contain no-repeat; }
.card-icon-text { font-size: calc(var(--size) * .42); font-weight: 700; line-height: 1.1; white-space: nowrap; }
.card-icon-text[data-len="3"] { font-size: calc(var(--size) * .3); }
.card-icon-text[data-len="4"] { font-size: calc(var(--size) * .25); }
</style>
