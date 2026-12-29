<script setup>
// One look at everything the panel reads, and a text to pass on when something is missing.
import { computed, reactive, ref } from 'vue'
import { apiGet } from '../lib/api.js'
import { reportText, selfCheck, troubles } from '../lib/selfCheck.js'
import { notify } from '../lib/toast.js'

const props = defineProps({ version: { type: String, default: '' } })
const sections = ref([])
const model = ref('')
const state = reactive({ busy: false, error: '', text: '' })
const count = computed(() => troubles(sections.value))
const optional = (path) => apiGet(path).catch(() => null)

async function run() {
  state.busy = true
  state.text = ''
  try {
    const [summary, diagnostics, figures, desktop, panels] = await Promise.all([apiGet('/api/dashboard/summary'), optional('/api/system/diagnostics'), optional('/api/dashboard/figures'), optional('/api/desktop?fresh=true'), optional('/api/integrations/panels')])
    sections.value = selfCheck({ summary, diagnostics, figures, desktop, panels: panels?.items })
    model.value = summary.device?.model || ''
    state.error = ''
  } catch (failure) {
    state.error = failure.message
  } finally {
    state.busy = false
  }
}
async function copy() {
  const text = reportText(`QNAP Monitoring ${props.version}, ${model.value}`, sections.value)
  try {
    await navigator.clipboard.writeText(text)
    notify('已复制，可以直接粘贴给帮你排查的人')
  } catch {
    state.text = text // browsers only allow copying over HTTPS; the text can be selected by hand
  }
}
const selectAll = (event) => event.target.select()
</script>

<template>
  <section class="panel sc"><div class="panel-title"><h2>自检</h2><span class="sc-acts"><button v-if="sections.length" type="button" class="ghost small" @click="copy">复制报告</button><button type="button" class="primary small" :disabled="state.busy" @click="run">{{ state.busy ? '正在检查' : sections.length ? '重新检查' : '开始检查' }}</button></span></div>
    <p class="muted">逐项列出面板读到的温度、风扇、存储、显卡、容器和服务，缺什么、怎么补都写在旁边。报告里没有地址、名称和密钥。</p>
    <p v-if="state.error" class="error-box">{{ state.error }}</p>
    <p v-if="sections.length && !state.error" class="sc-sum" :data-tone="count ? 'warn' : 'ok'" role="status"><template v-if="count">{{ count }} 项需要看一下</template><template v-else>全部正常</template></p>
    <textarea v-if="state.text" class="sc-text" rows="10" readonly aria-label="自检报告" :value="state.text" @focus="selectAll"></textarea>
    <div v-for="section in sections" :key="section.title" class="sc-part"><h3>{{ section.title }}</h3>
      <ul><li v-for="(row, index) in section.rows" :key="index" :data-tone="row.tone"><i aria-hidden="true"></i><span class="sc-label">{{ row.label }}</span><span class="sc-value num">{{ row.value }}</span><small v-if="row.note">{{ row.note }}</small></li></ul>
    </div>
  </section>
</template>

<style>
.sc-acts { display: inline-flex; gap: 8px; } .sc-sum { margin: 14px 0 0; font-weight: 600; } .sc-sum[data-tone="ok"] { color: var(--ok); } .sc-sum[data-tone="warn"] { color: var(--bad); }
.sc-text { width: 100%; margin-top: 12px; font: 13px/1.6 var(--font-mono); }
.sc-part { margin-top: 20px; } .sc-part h3 { margin-bottom: 6px; font-size: 15px; font-weight: 600; } .sc-part ul { margin: 0; padding: 0; list-style: none; }
.sc-part li { display: grid; grid-template-columns: 10px minmax(0, 210px) minmax(0, 1fr); gap: 2px 12px; align-items: baseline; padding: 9px 0; font-size: 15px; } .sc-part li + li { border-top: 1px solid var(--skin-border-soft); }
.sc-part i { width: 9px; height: 9px; border-radius: 50%; background: var(--skin-border); } .sc-part [data-tone="ok"] i { background: var(--ok); } .sc-part [data-tone="warn"] i, .sc-part [data-tone="bad"] i { background: var(--bad); }
.sc-label { color: var(--skin-muted); } .sc-value { overflow-wrap: anywhere; } .sc-part small { grid-column: 3; font-size: 14px; line-height: 1.55; color: var(--skin-muted); }
@media (max-width: 760px) { .sc-part li { grid-template-columns: 10px minmax(0, 1fr); } .sc-value, .sc-part small { grid-column: 2; } }
</style>
