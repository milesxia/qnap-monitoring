<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'

const props = defineProps({ node: { type: Object, required: true } })
const emit = defineEmits(['close', 'need-step-up'])

const CLOSE_REASONS = {
  1000: '会话已结束。',
  1005: '会话已结束。空闲 15 分钟或连续使用 1 小时后会自动断开。',
  1006: '连接意外中断，可能是网络问题或面板已重启。',
  1013: '终端暂时不可用：同时打开的终端已达 5 个，或远程节点服务尚未就绪。',
  4401: '没有权限打开终端，或登录已失效。',
  4403: '浏览器来源不被允许，请通过面板自己的地址访问。',
}

const host = ref(null)
const state = ref('connecting')
let term = null
let fit = null
let socket = null
let observer = null
const encoder = new TextEncoder()

function sendResize() {
  if (socket?.readyState === WebSocket.OPEN && term) {
    socket.send(JSON.stringify({ type: 'resize', cols: term.cols, rows: term.rows }))
  }
}

function connect() {
  state.value = 'connecting'
  term.reset()
  const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws'
  socket = new WebSocket(`${scheme}://${window.location.host}/api/nodes/${encodeURIComponent(props.node.node_id)}/terminal`)
  socket.binaryType = 'arraybuffer'
  socket.onopen = () => {
    state.value = 'open'
    fit.fit()
    sendResize()
    term.focus()
  }
  socket.onmessage = (event) => {
    term.write(typeof event.data === 'string' ? event.data : new Uint8Array(event.data))
  }
  socket.onclose = (event) => {
    state.value = 'closed'
    if (event.code === 4428) {
      emit('need-step-up')
      return
    }
    const reason = CLOSE_REASONS[event.code] || `连接已关闭（代码 ${event.code}）。`
    term.write(`\r\n\x1b[2m[${reason}]\x1b[0m\r\n`)
  }
}

onMounted(() => {
  term = new Terminal({
    cursorBlink: true,
    fontSize: 13,
    fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
    scrollback: 5000,
    theme: { background: '#0b1220', foreground: '#e5e7eb', cursor: '#60a5fa' },
  })
  fit = new FitAddon()
  term.loadAddon(fit)
  term.open(host.value)
  fit.fit()
  term.onData((data) => {
    if (socket?.readyState === WebSocket.OPEN) socket.send(encoder.encode(data))
  })
  observer = new ResizeObserver(() => {
    try {
      fit.fit()
      sendResize()
    } catch {
      // The overlay is being hidden.
    }
  })
  observer.observe(host.value)
  connect()
})

onBeforeUnmount(() => {
  observer?.disconnect()
  if (socket) {
    if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'close' }))
    socket.onclose = null
    socket.close()
  }
  term?.dispose()
})
</script>

<template>
  <div class="terminal-overlay" role="dialog" aria-modal="true" :aria-label="`${node.name} 的终端`">
    <header class="terminal-bar">
      <strong>{{ node.name }}</strong>
      <span class="tone-label" :data-tone="state === 'open' ? 'ok' : state === 'connecting' ? 'pending' : 'muted'">{{ state === 'open' ? '已连接' : state === 'connecting' ? '正在连接' : '已断开' }}</span>
      <span class="cell-sub grow">空闲 15 分钟或连续使用 1 小时后会自动断开。连接 QNAP 时，登录后可能先出现 Console Management 菜单，按提示输入 Q 即可进入命令行。</span>
      <button v-if="state === 'closed'" type="button" class="admin-button small" @click="connect">重新连接</button>
      <button type="button" class="admin-button small" @click="emit('close')">关闭终端</button>
    </header>
    <div ref="host" class="terminal-host"></div>
  </div>
</template>

<style>
.terminal-overlay { position: fixed; inset: 0; z-index: 50; display: flex; flex-direction: column; background: #0b1220; }
.terminal-bar { display: flex; align-items: center; flex-wrap: wrap; gap: 8px 14px; padding: 10px 16px; border-bottom: 1px solid var(--skin-border-soft); background: var(--skin-surface-strong); color: var(--skin-text); }
.terminal-host { flex: 1; min-height: 0; padding: 8px 10px; }
</style>
