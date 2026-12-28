<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { apiGet, apiPost, apiRequest } from '../../lib/api.js'
import { confirmAction } from '../../lib/confirm.js'
import { formatDateTime } from '../../lib/format.js'
import { useSession } from '../../lib/session.js'
import { notify } from '../../lib/toast.js'
import AdminDialog from '../components/AdminDialog.vue'

// Field definitions per channel kind. `secret` fields are never sent back by
// the server; leaving one blank while editing keeps the stored value.
const KINDS = {
  telegram: {
    label: 'Telegram',
    hint: '先用 @BotFather 创建机器人得到 Token，再把机器人拉进群或私聊它一次，用 @userinfobot 等方式查到 Chat ID。',
    fields: [
      { key: 'bot_token', label: 'Bot Token', secret: true, required: true, placeholder: '123456789:AA…' },
      { key: 'chat_id', label: 'Chat ID', required: true, placeholder: '例如 -1001234567890 或 @频道名' },
      { key: 'api_base', label: 'API 地址（可选）', placeholder: 'https://api.telegram.org', wide: true, help: '国内网络无法直连 Telegram 时，填写可用的反向代理地址，必须是 HTTPS。' },
      { key: 'interactive', label: '按钮和命令', options: [['false', '关闭'], ['true', '开启']], help: '开启后可以在 Telegram 里发“状态”“容器”“日志 名称”等命令，容器告警带“查看和操作”按钮。同一个机器人不能同时被别的程序（例如 Docker-Panel）用来接收消息。' },
      { key: 'allow_actions', label: '允许操作容器', options: [['false', '不允许'], ['true', '允许（每次都要确认）']] },
      { key: 'allowed_chat_ids', label: '允许发命令的 Chat ID（可选）', wide: true, placeholder: '留空就是上面的 Chat ID；多个用逗号分隔', help: '只接受这些聊天里的命令，别的聊天发来的消息会被忽略。频道（@名称）不能发命令。' },
    ],
  },
  wecom: {
    label: '企业微信',
    hint: '在企业微信群里添加“群机器人”，复制它的 Webhook 地址。',
    fields: [{ key: 'webhook_url', label: 'Webhook 地址', secret: true, required: true, wide: true, placeholder: 'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=…' }],
  },
  wecom_app: {
    label: '企业微信应用',
    hint: '在企业微信管理后台“应用管理 → 自建”创建应用，得到 AgentId 和 Secret；企业 ID 在“我的企业”页面最下面。告警会以应用消息发出。想在企业微信里发命令，还要在应用的“接收消息 → 设置 API 接收”里填保存后显示的回调地址，以及同样的 Token 和 EncodingAESKey；企业微信要求这个地址能从外网访问，并在应用里配置“企业可信 IP”。',
    fields: [
      { key: 'corp_id', label: '企业 ID', required: true, placeholder: 'ww 开头' },
      { key: 'agent_id', label: 'AgentId', required: true, placeholder: '1000002' },
      { key: 'secret', label: 'Secret', secret: true, required: true, wide: true },
      { key: 'to_user', label: '告警发给', placeholder: '@all，或成员账号，多个用 | 分隔' },
      { key: 'allow_actions', label: '允许操作容器', options: [['false', '不允许'], ['true', '允许（每次都要确认）']] },
      { key: 'token', label: 'Token（接收消息用，可选）', secret: true },
      { key: 'encoding_aes_key', label: 'EncodingAESKey（接收消息用，可选）', secret: true, wide: true },
      { key: 'allowed_users', label: '允许发命令的成员（可选）', wide: true, placeholder: '成员账号，多个用逗号分隔；留空则应用可见范围内的成员都可以' },
    ],
  },
  dingtalk: {
    label: '钉钉',
    hint: '在钉钉群里添加“自定义机器人”。安全设置推荐选择“加签”并填写下面的密钥；如果选择“自定义关键词”，请把关键词设为 QNAP。',
    fields: [
      { key: 'webhook_url', label: 'Webhook 地址', secret: true, required: true, wide: true, placeholder: 'https://oapi.dingtalk.com/robot/send?access_token=…' },
      { key: 'secret', label: '加签密钥（可选）', secret: true, wide: true, placeholder: 'SEC 开头' },
    ],
  },
  feishu: {
    label: '飞书 / Lark',
    hint: '在飞书群里添加“自定义机器人”，复制 Webhook 地址；如果开启了“签名校验”，把密钥一并填上。',
    fields: [
      { key: 'webhook_url', label: 'Webhook 地址', secret: true, required: true, wide: true, placeholder: 'https://open.feishu.cn/open-apis/bot/v2/hook/…' },
      { key: 'secret', label: '签名校验密钥（可选）', secret: true, wide: true },
    ],
  },
  email: {
    label: '邮件',
    hint: 'QQ 邮箱、163 邮箱等需要先在邮箱设置里开启 SMTP 服务，并使用“授权码”作为密码，而不是登录密码。',
    fields: [
      { key: 'smtp_host', label: 'SMTP 服务器', required: true, placeholder: 'smtp.qq.com' },
      { key: 'security', label: '加密方式', options: [['ssl', 'SSL（端口 465）'], ['starttls', 'STARTTLS（端口 587）'], ['none', '不加密（仅限局域网中继）']] },
      { key: 'smtp_port', label: '端口（可选）', type: 'number', placeholder: '按加密方式自动选择' },
      { key: 'username', label: '用户名（可选）', placeholder: '通常是完整邮箱地址' },
      { key: 'password', label: '密码或授权码', secret: true },
      { key: 'from_addr', label: '发件人', required: true, placeholder: 'me@qq.com' },
      { key: 'to_addrs', label: '收件人', required: true, wide: true, placeholder: '多个地址用逗号分隔，最多 10 个' },
    ],
  },
}

// Server error codes, from validation and from sending.
const ERRORS = {
  invalid_telegram_config: 'Bot Token 或 Chat ID 格式不正确。',
  invalid_telegram_api_base: 'API 地址必须是不带参数的 HTTPS 地址。',
  invalid_telegram_allowed_chats: '允许发命令的 Chat ID 只能是数字，最多 10 个；Chat ID 是 @频道名时必须单独填写。',
  invalid_wecom_app_config: '企业 ID、AgentId、Secret 或接收人格式不正确。',
  invalid_wecom_app_callback: 'Token 应为 1 到 32 位字母或数字，EncodingAESKey 应为 43 位字母或数字，两个要一起填。',
  wecom_app_rejected: '企业微信拒绝了消息，请检查 Secret、AgentId、应用可见范围和“企业可信 IP”。',
  invalid_wecom_webhook: '企业微信 Webhook 地址不正确，应以 https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key= 开头。',
  invalid_dingtalk_webhook: '钉钉 Webhook 地址不正确，应以 https://oapi.dingtalk.com/robot/send?access_token= 开头。',
  invalid_dingtalk_secret: '钉钉加签密钥应以 SEC 开头。',
  invalid_feishu_webhook: '飞书 Webhook 地址不正确，应以 https://open.feishu.cn/open-apis/bot/v2/hook/ 开头。',
  invalid_feishu_secret: '飞书签名校验密钥格式不正确。',
  invalid_smtp_host: 'SMTP 服务器地址不正确。',
  invalid_smtp_port: 'SMTP 端口不正确。',
  invalid_smtp_security: '加密方式不正确。',
  invalid_smtp_credentials: '用户名或密码包含不允许的字符。',
  smtp_plaintext_auth_refused: '不加密的连接上不能发送邮箱密码，请改用 SSL 或 STARTTLS。',
  invalid_email_address: '发件人或收件人地址不正确，收件人最多 10 个。',
  invalid_channel_name: '请填写 1 到 80 个字符的名称。',
  unknown_channel: '规则中引用了已经删除的渠道，请刷新后重试。',
  quiet_window_requires_start_and_end: '免打扰时段需要同时填写开始和结束时间。',
  invalid_quiet_window: '免打扰时间格式不正确。',
  invalid_timezone: '时区不正确。',
  telegram_rejected: 'Telegram 拒绝了消息，请检查 Chat ID，并确认机器人已加入该群或已被私聊过。',
  wecom_rejected: '企业微信拒绝了消息，请检查 Webhook 地址是否仍然有效。',
  dingtalk_rejected: '钉钉拒绝了消息。常见原因是加签密钥不对，或者开启了关键词但消息里没有该关键词。',
  feishu_rejected: '飞书拒绝了消息。常见原因是签名校验密钥不对，或者设置了 IP 白名单。',
  smtp_auth_failed: '邮箱登录失败，请检查用户名和授权码。',
  smtp_connect_failed: '无法连接 SMTP 服务器，请检查地址、端口和网络。',
  smtp_tls_failed: '与 SMTP 服务器建立加密连接失败，请检查加密方式和端口是否匹配。',
  smtp_starttls_unsupported: '这台 SMTP 服务器不支持 STARTTLS，请改用 SSL。',
  smtp_recipient_refused: '收件人被邮件服务器拒绝。',
  smtp_error: '邮件服务器返回了错误。',
  timeout: '连接超时，请检查网络。',
  network_error: '网络错误，面板无法访问该服务。',
  invalid_response: '服务返回了无法识别的响应。',
  http_401: '认证失败（HTTP 401），请检查 Token。',
  http_404: '地址不存在（HTTP 404），请检查 Token 或 Webhook。',
  notification_secret_unavailable: '无法解密渠道配置，可能是数据目录中的密钥文件被更换过。请重新填写这个渠道。',
}
const STATUS = { delivered: ['ok', '已送达'], pending: ['pending', '等待发送'], retry: ['warn', '等待重试'], sending: ['pending', '发送中'], failed: ['error', '失败'] }
const GROUPS = [
  ['容器与镜像', ['container.', 'image.', 'compose.', 'docker.']],
  ['定时任务与备份', ['schedule.', 'backup.']],
  ['远程节点', ['agent.']],
  ['集成服务', ['integration.']],
]
const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'Asia/Shanghai'

const { hasRole } = useSession()
const isAdmin = computed(() => hasRole('admin'))
const tab = ref('channels')
const channels = ref([])
const loaded = ref(false)
const error = ref('')
const testing = ref({})
const listening = ref({})
const sender = ref({})
const senderFailing = computed(() => sender.value.last_error && Date.now() / 1000 - sender.value.last_error_at < 1800)
const LISTEN_ERRORS = { conflict: '另一个程序正在用这个机器人接收消息', unauthorized: 'Bot Token 无效', timeout: '连不上 Telegram', network_error: '连不上 Telegram' }

function callbackUrl(item) {
  return `${window.location.origin}/api/notifications/wecom/${item.channel_id}/callback`
}

function listenState(item) {
  if (item.kind !== 'telegram' || !item.enabled || item.config?.interactive !== true) return null
  const state = listening.value[item.channel_id]
  if (!state) return { tone: 'pending', label: '正在连接' }
  if (state.state === 'listening') return { tone: 'ok', label: '正在接收命令' }
  return { tone: 'error', label: LISTEN_ERRORS[state.error] || '接收命令出错' }
}

async function loadListening() {
  if (!isAdmin.value) return
  try {
    const status = await apiGet('/api/notifications/interactive-status')
    listening.value = status?.telegram || {}
    sender.value = status?.sender || {}
  } catch {
    listening.value = {}
  }
}
const form = reactive({ open: false, channel_id: null, kind: 'telegram', name: '', enabled: true, values: {}, has: {}, busy: false, error: '' })
const rules = reactive({ labels: {}, types: [], rows: {}, loaded: false, dirty: false, saving: false, error: '' })
const deliveries = reactive({ items: [], loaded: false, error: '' })

const channelName = computed(() => Object.fromEntries(channels.value.map((item) => [item.channel_id, item.name])))
const groupedTypes = computed(() => GROUPS.map(([title, prefixes]) => [title, rules.types.filter((type) => prefixes.some((prefix) => type.startsWith(prefix)))])
  .concat([['其他', rules.types.filter((type) => !GROUPS.some(([, prefixes]) => prefixes.some((prefix) => type.startsWith(prefix))))]])
  .filter(([, types]) => types.length))

function explain(code) {
  if (!code) return ''
  if (ERRORS[code]) return ERRORS[code]
  if (/^http_\d+$/.test(code)) return `服务返回 HTTP ${code.slice(5)}。`
  return code
}

async function loadChannels() {
  try {
    channels.value = (await apiGet('/api/notifications/channels'))?.items || []
    loadListening()
    error.value = ''
  } catch (failure) {
    error.value = failure.message
  } finally {
    loaded.value = true
  }
}

async function loadRules() {
  try {
    const data = await apiGet('/api/notifications/rules')
    rules.labels = data.event_labels || {}
    rules.types = data.event_types || []
    const existing = Object.fromEntries((data.items || []).map((item) => [item.event_type, item]))
    rules.rows = Object.fromEntries(rules.types.map((type) => {
      const item = existing[type]
      return [type, {
        enabled: item ? item.enabled : false,
        channel_ids: item ? [...item.channel_ids] : [],
        cooldown_minutes: Math.round((item?.cooldown_seconds ?? 300) / 60),
        quiet_start: item?.quiet_start || '',
        quiet_end: item?.quiet_end || '',
        timezone: item?.timezone || timezone,
      }]
    }))
    rules.dirty = false
    rules.error = ''
  } catch (failure) {
    rules.error = failure.message
  } finally {
    rules.loaded = true
  }
}

async function loadDeliveries() {
  try {
    deliveries.items = (await apiGet('/api/notifications/deliveries?limit=100'))?.items || []
    deliveries.error = ''
  } catch (failure) {
    deliveries.error = failure.message
  } finally {
    deliveries.loaded = true
  }
}

function showTab(key) {
  tab.value = key
  if (key === 'rules' && !rules.loaded) loadRules()
  if (key === 'deliveries') loadDeliveries()
}

function refresh() {
  loadChannels()
  if (tab.value === 'rules') loadRules()
  if (tab.value === 'deliveries') loadDeliveries()
}

function blankValues(kind) {
  return Object.fromEntries(KINDS[kind].fields.map((field) => [field.key, field.options ? field.options[0][0] : '']))
}

function openCreate() {
  Object.assign(form, { open: true, channel_id: null, kind: 'telegram', name: '', enabled: true, values: blankValues('telegram'), has: {}, busy: false, error: '' })
}

function changeKind(kind) {
  form.kind = kind
  form.values = blankValues(kind)
}

function openEdit(item) {
  const config = item.config || {}
  const values = blankValues(item.kind)
  const has = {}
  for (const field of KINDS[item.kind]?.fields || []) {
    if (field.secret) has[field.key] = Boolean(config[`has_${field.key}`])
    else if (config[field.key] !== undefined) values[field.key] = Array.isArray(config[field.key]) ? config[field.key].join(', ') : String(config[field.key])
  }
  Object.assign(form, { open: true, channel_id: item.channel_id, kind: item.kind, name: item.name, enabled: Boolean(item.enabled), values, has, busy: false, error: '' })
}

async function submitForm() {
  form.busy = true
  form.error = ''
  const config = { ...form.values }
  if (config.smtp_port === '') delete config.smtp_port
  else if (config.smtp_port !== undefined) config.smtp_port = Number(config.smtp_port)
  const body = { kind: form.kind, name: form.name.trim(), enabled: form.enabled, config }
  try {
    if (form.channel_id) await apiRequest(`/api/notifications/channels/${form.channel_id}`, { method: 'PUT', body })
    else await apiPost('/api/notifications/channels', body)
    notify(form.channel_id ? `已保存 ${body.name}` : `已添加 ${body.name}，建议发送一条测试消息`, 'ok')
    form.open = false
    form.values = {}
    await loadChannels()
  } catch (failure) {
    form.error = explain(failure.message)
  } finally {
    form.busy = false
  }
}

async function sendTest(item) {
  testing.value = { ...testing.value, [item.channel_id]: true }
  try {
    await apiPost(`/api/notifications/channels/${item.channel_id}/test`)
    notify(`测试消息已发送到 ${item.name}`, 'ok')
  } catch (failure) {
    notify(`${item.name} 发送失败：${explain(failure.message)}`, 'error')
  } finally {
    const next = { ...testing.value }
    delete next[item.channel_id]
    testing.value = next
  }
}

async function toggleChannel(item) {
  if (!item.config) {
    notify(explain('notification_secret_unavailable'), 'error')
    return
  }
  const body = { kind: item.kind, name: item.name, enabled: !item.enabled, config: Object.fromEntries(Object.entries(item.config).filter(([key]) => !key.startsWith('has_'))) }
  try {
    await apiRequest(`/api/notifications/channels/${item.channel_id}`, { method: 'PUT', body })
    notify(body.enabled ? `已启用 ${item.name}` : `已暂停 ${item.name}`, 'ok')
  } catch (failure) {
    notify(`修改失败：${explain(failure.message)}`, 'error')
  }
  await loadChannels()
}

async function deleteChannel(item) {
  const ok = await confirmAction({ title: `删除渠道 ${item.name}？`, message: '告警规则中对它的引用会一并移除，尚未发出的消息不会再发送。', confirmLabel: '删除', danger: true })
  if (!ok) return
  try {
    await apiRequest(`/api/notifications/channels/${item.channel_id}`, { method: 'DELETE' })
    notify(`已删除 ${item.name}`, 'ok')
  } catch (failure) {
    notify(`删除失败：${explain(failure.message)}`, 'error')
  }
  await loadChannels()
  if (rules.loaded) loadRules()
}

function toggleRuleChannel(type, channelId) {
  const row = rules.rows[type]
  row.channel_ids = row.channel_ids.includes(channelId) ? row.channel_ids.filter((id) => id !== channelId) : [...row.channel_ids, channelId]
  if (row.channel_ids.length && !row.enabled) row.enabled = true
  rules.dirty = true
}

async function saveRules() {
  rules.saving = true
  rules.error = ''
  const body = rules.types.map((type) => {
    const row = rules.rows[type]
    return {
      event_type: type,
      enabled: row.enabled,
      channel_ids: row.channel_ids,
      cooldown_seconds: Math.max(0, Math.min(1440, Number(row.cooldown_minutes) || 0)) * 60,
      quiet_start: row.quiet_start || null,
      quiet_end: row.quiet_end || null,
      timezone: row.timezone || timezone,
    }
  })
  try {
    await apiRequest('/api/notifications/rules', { method: 'PUT', body })
    notify('已保存告警规则', 'ok')
    await loadRules()
  } catch (failure) {
    rules.error = explain(failure.message)
  } finally {
    rules.saving = false
  }
}

onMounted(loadChannels)
</script>

<template>
  <div class="module-page">
    <section class="page-strip">
      <p class="page-lead">{{ loaded ? (channels.length ? `${channels.length} 个通知渠道，${channels.filter((item) => item.enabled).length} 个启用中。` : '还没有通知渠道。') : '正在读取通知渠道…' }}</p>
      <div class="admin-actions">
        <button v-if="isAdmin && tab === 'channels'" type="button" class="admin-button primary" @click="openCreate">添加渠道</button>
        <button v-if="isAdmin && tab === 'rules'" type="button" class="admin-button primary" :disabled="!rules.dirty || rules.saving" @click="saveRules">{{ rules.saving ? '正在保存' : '保存规则' }}</button>
        <button type="button" class="admin-button" @click="refresh">刷新</button>
      </div>
    </section>
    <div class="admin-toolbar">
      <div class="admin-segmented" role="tablist" aria-label="通知">
        <button type="button" role="tab" :aria-selected="tab === 'channels'" @click="showTab('channels')">渠道</button>
        <button type="button" role="tab" :aria-selected="tab === 'rules'" @click="showTab('rules')">告警规则</button>
        <button type="button" role="tab" :aria-selected="tab === 'deliveries'" @click="showTab('deliveries')">发送记录</button>
      </div>
    </div>

    <template v-if="tab === 'channels'">
      <p v-if="error" class="admin-error">{{ error }}</p>
      <p v-if="isAdmin && senderFailing" class="admin-error">通知发送程序最近出错（{{ sender.failures }} 次），通知可能没有发出去。错误：<span translate="no">{{ sender.last_error }}</span></p>
      <div class="admin-table-wrap">
        <table class="admin-table">
          <thead><tr><th>名称</th><th>类型</th><th>状态</th><th class="hide-narrow">更新于</th><th><span class="sr-only">操作</span></th></tr></thead>
          <tbody>
            <tr v-for="item in channels" :key="item.channel_id">
              <td><strong>{{ item.name }}</strong><span v-if="isAdmin && item.kind === 'wecom_app' && item.config?.has_token" class="cell-sub mono callback-url">回调地址：{{ callbackUrl(item) }}</span></td>
              <td>{{ KINDS[item.kind]?.label || item.kind }}</td>
              <td><span class="tone-label" :data-tone="item.enabled ? 'ok' : 'muted'">{{ item.enabled ? '启用' : '已暂停' }}</span><span v-if="listenState(item)" class="tone-label listen-state" :data-tone="listenState(item).tone">{{ listenState(item).label }}</span></td>
              <td class="hide-narrow">{{ formatDateTime(item.updated_at) }}</td>
              <td class="cell-actions">
                <div v-if="isAdmin" class="row-actions">
                  <button type="button" class="admin-button small" :disabled="testing[item.channel_id]" @click="sendTest(item)">{{ testing[item.channel_id] ? '正在发送' : '发送测试' }}</button>
                  <button type="button" class="admin-button small" @click="openEdit(item)">编辑</button>
                  <button type="button" class="admin-button small" @click="toggleChannel(item)">{{ item.enabled ? '暂停' : '启用' }}</button>
                  <button type="button" class="admin-button small danger" @click="deleteChannel(item)">删除</button>
                </div>
              </td>
            </tr>
            <tr v-if="loaded && !channels.length && !error"><td colspan="5" class="admin-empty">{{ isAdmin ? '添加一个渠道，告警才能送达。支持 Telegram、企业微信（群机器人或自建应用）、钉钉、飞书和邮件。' : '还没有通知渠道，请联系管理员添加。' }}</td></tr>
          </tbody>
        </table>
      </div>
    </template>

    <template v-else-if="tab === 'rules'">
      <p class="admin-hint">为每类事件选择要发送到的渠道。冷却时间内同一类事件只发送一次；免打扰时段内的消息会推迟到时段结束后发送。</p>
      <p v-if="rules.error" class="admin-error">{{ rules.error }}</p>
      <p v-if="rules.loaded && !channels.length" class="admin-hint">还没有通知渠道，先在“渠道”分页添加一个。</p>
      <section v-for="[title, types] in groupedTypes" :key="title" class="ledger-group">
        <h2>{{ title }}</h2>
        <ul class="rule-list">
          <li v-for="type in types" :key="type">
            <label class="form-check rule-name"><input v-model="rules.rows[type].enabled" type="checkbox" :disabled="!isAdmin" @change="rules.dirty = true" /> {{ rules.labels[type] || type }}</label>
            <div class="chip-row">
              <button v-for="item in channels" :key="item.channel_id" type="button" class="rule-chip" :aria-pressed="rules.rows[type].channel_ids.includes(item.channel_id)" :disabled="!isAdmin" @click="toggleRuleChannel(type, item.channel_id)">{{ item.name }}</button>
            </div>
            <div class="rule-timing">
              <label>冷却 <input v-model.number="rules.rows[type].cooldown_minutes" class="admin-input" type="number" min="0" max="1440" :disabled="!isAdmin" @input="rules.dirty = true" /> 分钟</label>
              <label>免打扰 <input v-model="rules.rows[type].quiet_start" class="admin-input" type="time" :disabled="!isAdmin" @input="rules.dirty = true" /> 至 <input v-model="rules.rows[type].quiet_end" class="admin-input" type="time" :disabled="!isAdmin" @input="rules.dirty = true" /></label>
            </div>
          </li>
        </ul>
      </section>
    </template>

    <template v-else>
      <p v-if="deliveries.error" class="admin-error">{{ deliveries.error }}</p>
      <div class="admin-table-wrap">
        <table class="admin-table">
          <thead><tr><th>时间</th><th>事件</th><th>渠道</th><th>状态</th><th class="hide-narrow">说明</th></tr></thead>
          <tbody>
            <tr v-for="item in deliveries.items" :key="item.delivery_id">
              <td>{{ formatDateTime(item.created_at) }}</td>
              <td>{{ rules.labels[item.event_type] || item.event_type }}</td>
              <td>{{ channelName[item.channel_id] || '已删除的渠道' }}</td>
              <td><span class="tone-label" :data-tone="(STATUS[item.status] || ['muted'])[0]">{{ (STATUS[item.status] || [null, item.status])[1] }}</span><span v-if="item.attempt_count > 1" class="cell-sub">已尝试 {{ item.attempt_count }} 次</span></td>
              <td class="hide-narrow">{{ item.status === 'delivered' ? `送达于 ${formatDateTime(item.delivered_at)}` : explain(item.error_code) }}</td>
            </tr>
            <tr v-if="deliveries.loaded && !deliveries.items.length && !deliveries.error"><td colspan="5" class="admin-empty">还没有发送记录。</td></tr>
          </tbody>
        </table>
      </div>
    </template>

    <AdminDialog :open="form.open" :title="form.channel_id ? `编辑 ${form.name}` : '添加通知渠道'" wide @close="form.open = false">
      <p>{{ KINDS[form.kind].hint }}</p>
      <form class="form-grid" @submit.prevent="submitForm">
        <label class="form-field">类型
          <select :value="form.kind" class="admin-select" :disabled="Boolean(form.channel_id)" @change="changeKind($event.target.value)">
            <option v-for="(kind, key) in KINDS" :key="key" :value="key">{{ kind.label }}</option>
          </select>
        </label>
        <label class="form-field">名称<input v-model="form.name" class="admin-input" required maxlength="80" :placeholder="`例如：家庭${KINDS[form.kind].label}`" /></label>
        <template v-for="field in KINDS[form.kind].fields" :key="field.key">
          <label class="form-field" :class="{ wide: field.wide }">{{ field.label }}
            <select v-if="field.options" v-model="form.values[field.key]" class="admin-select">
              <option v-for="[value, text] in field.options" :key="value" :value="value">{{ text }}</option>
            </select>
            <input v-else v-model="form.values[field.key]" class="admin-input" :class="{ mono: field.secret }" :type="field.type || (field.secret ? 'password' : 'text')"
              :required="field.required && !(field.secret && form.has[field.key])" autocomplete="off" spellcheck="false"
              :placeholder="field.secret && form.has[field.key] ? '已设置，留空则保持不变' : field.placeholder || ''" />
            <span v-if="field.help" class="cell-sub">{{ field.help }}</span>
          </label>
        </template>
        <label class="form-check wide"><input v-model="form.enabled" type="checkbox" /> 启用这个渠道</label>
        <p v-if="form.error" class="admin-error wide">{{ form.error }}</p>
        <div class="admin-actions admin-dialog-actions wide">
          <button type="button" class="admin-button" @click="form.open = false">取消</button>
          <button type="submit" class="admin-button primary" :disabled="form.busy">{{ form.busy ? '正在保存' : '保存' }}</button>
        </div>
      </form>
    </AdminDialog>
  </div>
</template>

<style scoped>
.rule-list { margin: 0; padding: 0; list-style: none; border-top: 1px solid var(--skin-border); }
.rule-list li { display: grid; grid-template-columns: minmax(150px, 220px) minmax(0, 1fr) auto; align-items: center; gap: 8px 16px; padding: 10px 4px; border-bottom: 1px solid var(--skin-border-soft); }
.rule-name { font-weight: 600; }
.callback-url { display: block; margin-top: 4px; overflow-wrap: anywhere; user-select: all; }
.listen-state { margin-left: 6px; }
.rule-chip { min-height: 28px; padding: 0 10px; border: 1px solid var(--skin-border); border-radius: min(var(--control-radius), 14px); background: transparent; color: var(--skin-muted); font-size: 13px; }
.rule-chip[aria-pressed="true"] { border-color: var(--skin-accent); background: color-mix(in srgb, var(--skin-accent) 18%, transparent); color: var(--skin-text); }
.rule-timing { display: flex; flex-wrap: wrap; gap: 6px 14px; color: var(--skin-muted); font-size: 13px; }
.rule-timing label { display: inline-flex; align-items: center; gap: 6px; white-space: nowrap; }
.rule-timing .admin-input { min-height: 30px; padding: 0 6px; }
.rule-timing input[type="number"] { width: 64px; }
@media (max-width: 860px) {
  .rule-list li { grid-template-columns: minmax(0, 1fr); }
}
</style>
