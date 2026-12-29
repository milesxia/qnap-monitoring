// Start, stop and restart, the same way from the home page and from the container page.
import { apiPost } from './api.js'
import { confirmAction } from './confirm.js'
import { waitForAgentJob, waitForDockerTask } from './jobs.js'
import { notify } from './toast.js'

export const ACTIONS = { start: '启动', stop: '停止', restart: '重启' }
export const ACTION_NOTES = { stop: '容器停止后，它提供的服务将无法访问。', restart: '容器会先停止再启动，期间服务短暂中断。' }
export const ACTING = { start: '正在启动', stop: '正在停止', restart: '正在重启' }

export const isRunning = (state) => ['running', 'paused', 'restarting'].includes(state)

export async function confirmContainerAction(name, action) {
  if (action === 'start') return true
  return confirmAction({ title: `${ACTIONS[action]}容器 ${name}？`, message: ACTION_NOTES[action], confirmLabel: ACTIONS[action], danger: action === 'stop' })
}

// Runs a confirmed action on a container of this NAS or of another node and says how it went.
export async function runContainerAction({ node_id: node = 'local', id, name }, action) {
  try {
    if (node === 'local') {
      const task = await waitForDockerTask((await apiPost(`/api/docker/containers/${id}/${action}`))?.task, { timeoutMs: 120000 })
      if (task.status !== 'succeeded') throw new Error(task.error_message || task.status)
    } else {
      await waitForAgentJob(node, await apiPost(`/api/nodes/${node}/docker/containers/${id}/actions/${action}`, { confirm: true }))
    }
    notify(`${ACTIONS[action]} ${name}：完成`, 'ok')
    return true
  } catch (failure) {
    notify(`${ACTIONS[action]} ${name}失败：${failure.message}`, 'error')
    return false
  }
}
