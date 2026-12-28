<script setup>
import { currentLanguage, setLanguage } from '../i18n/index.js'

const language = currentLanguage()

function choose(next) {
  if (next !== language) setLanguage(next)
}
</script>

<template>
  <div class="lang-switch" role="group" aria-label="Language / 界面语言" translate="no">
    <button type="button" :aria-pressed="language === 'zh'" @click="choose('zh')">中文</button>
    <button type="button" :aria-pressed="language === 'en'" @click="choose('en')">English</button>
  </div>
</template>

<style>
.lang-switch { display: inline-flex; gap: 2px; padding: 3px; border: 1px solid var(--skin-border); border-radius: min(var(--control-radius), 10px); }
.lang-switch button { min-height: 28px; padding: 0 10px; border: 0; border-radius: min(var(--control-radius), 7px); background: transparent; color: var(--skin-muted); font-size: 13px; cursor: pointer; }
.lang-switch button[aria-pressed="true"] { background: var(--skin-nav-active); color: var(--skin-text); font-weight: 600; }
.login-card .lang-switch { justify-self: center; margin-top: 4px; }
@media (max-width: 760px) { .lang-switch button { min-height: 40px; } }
</style>
