<script setup>
// What a connection test found: each step, a code to pass on, a remedy, and an address that does work.
import { notify } from '../lib/toast.js'

const props = defineProps({ report: { type: Object, required: true }, busy: { type: Boolean, default: false } })
const emit = defineEmits(['adopt'])
const MARK = { ok: '正常', bad: '没有通过', part: '缺一部分' }

async function copy() {
  // The address stays private; the port and the code are what tell the reason.
  const { report } = props
  const steps = report.steps.map((step) => `${step.label}: ${MARK[step.state]}${step.key === 'port' ? ` ${step.detail}` : ''}${step.ms === null ? '' : ` ${step.ms} ms`}`)
  const text = [report.ok ? 'OK' : report.error_code, report.message, report.request, ...steps, report.route ? `route: ${report.route}` : '', report.better ? `better: ${report.better.accepted ? 'yes' : 'key refused'}` : '', report.partial?.length ? `partial: ${report.partial.join(', ')}` : ''].filter(Boolean).join('\n').replace(/\b\d{1,3}(?:\.\d{1,3}){3}\b/g, '***')
  try {
    await navigator.clipboard.writeText(text)
    notify('已复制测试结果')
  } catch {
    notify('浏览器不允许复制，请直接截图', 'error')
  }
}
</script>

<template>
  <div class="cr" :data-tone="report.ok ? 'ok' : 'bad'" :role="report.ok ? 'status' : 'alert'">
    <p class="cr-head"><strong>{{ report.ok ? '连接正常' : report.message }}</strong><span v-if="report.ok && report.version" class="num" translate="no">{{ report.version }}</span><span v-if="!report.ok" class="cr-code"><span>错误码</span> <code translate="no">{{ report.error_code }}</code></span></p>
    <ol class="cr-steps"><li v-for="step in report.steps" :key="step.key" :data-state="step.state"><i aria-hidden="true"></i><span>{{ step.label }}</span><b v-if="step.detail" class="num" translate="no">{{ step.detail }}</b><em>{{ MARK[step.state] }}</em><small v-if="step.ms !== null" class="num">{{ step.ms }} ms</small></li></ol>
    <p v-if="report.request && !report.ok" class="cr-asked"><span>请求</span> <code translate="no">{{ report.request }}</code></p>
    <p v-if="report.hint" class="cr-hint">{{ report.hint }}</p>
    <p v-if="report.ok && report.partial?.length" class="cr-hint">能连接，只是有几项数据没有读到，面板会显示其余的，并每分钟重试。</p>
    <div v-if="report.better" class="cr-better"><p><span>{{ report.better.accepted ? '换成这个地址可以连上：' : '这个地址有回应，但不接受现在的密钥：' }}</span> <code translate="no">{{ report.better.url }}</code></p><button type="button" class="admin-button primary small" :disabled="busy" @click="emit('adopt', report.better)">{{ report.better.accepted ? '改用它并连接' : '改用它' }}</button></div>
    <button v-if="!report.ok" type="button" class="cr-copy" @click="copy">复制测试结果</button>
  </div>
</template>

<style>
.cr { display: grid; gap: 12px; padding: 16px 18px; border-radius: min(var(--skin-radius), 16px); background: var(--skin-surface-strong); font-size: 14px; line-height: 1.55; }
.cr-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 14px; } .cr-head strong { font-size: 15px; font-weight: 600; } .cr[data-tone="ok"] .cr-head strong { color: var(--ok); } .cr[data-tone="bad"] .cr-head strong { color: var(--bad); }
.cr code { font-family: var(--font-mono); font-size: 13px; overflow-wrap: anywhere; } .cr-code code { font-weight: 600; }
.cr-steps { display: flex; flex-wrap: wrap; gap: 8px 22px; margin: 0; padding: 0; list-style: none; } .cr-steps li { display: flex; align-items: baseline; gap: 7px; } .cr-steps b { font-weight: 500; } .cr-steps em { font-style: normal; color: var(--skin-muted); } .cr-steps small { color: var(--skin-muted); }
.cr-steps i { align-self: center; width: 8px; height: 8px; border-radius: 50%; background: var(--ok); } .cr-steps [data-state="bad"] i, .cr-steps [data-state="part"] i { background: var(--bad); } .cr-steps [data-state="bad"] em { color: var(--bad); }
.cr-asked { color: var(--skin-muted); } .cr-better { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px 18px; padding-top: 12px; border-top: 1px solid var(--skin-border-soft); } .cr-better p { min-width: 0; flex: 1 1 220px; }
.cr-copy { justify-self: start; min-height: 32px; padding: 0; border: 0; background: none; color: var(--skin-muted); font: inherit; font-size: 13px; text-decoration: underline; text-underline-offset: 3px; cursor: pointer; }
@media (max-width: 760px) { .cr-steps { display: grid; } .cr-copy { min-height: 44px; } .cr-better .admin-button { min-height: 44px; } }
</style>
