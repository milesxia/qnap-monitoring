import { apiGet } from './api.js'

const FINISHED = new Set(['succeeded', 'completed', 'failed', 'cancelled', 'expired'])
const sleep = (ms) => new Promise((resolve) => window.setTimeout(resolve, ms))

// Local Docker actions return a queued task; poll it until it settles.
export async function waitForDockerTask(task, { timeoutMs = 60000 } = {}) {
  const id = task?.id ?? task?.task_id
  if (id === undefined || id === null) throw new Error('服务器没有返回任务编号。')
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    const data = await apiGet(`/api/docker/tasks/${id}`)
    const current = data?.task || data
    if (FINISHED.has(current?.status)) return current
    await sleep(1000)
  }
  throw new Error('任务在 60 秒内没有完成，请稍后刷新查看结果。')
}

// SSH nodes answer directly. Agent nodes answer with a queued job that the
// Agent picks up on its next poll; wait for it and return the job result.
export async function waitForAgentJob(nodeId, response, { timeoutMs = 45000 } = {}) {
  if (!response?.job_id) return response
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    const job = await apiGet(`/api/nodes/${nodeId}/agent/jobs/${response.job_id}`)
    if (FINISHED.has(job?.status)) {
      if (job.status === 'succeeded' || job.status === 'completed') return job.result || {}
      throw new Error(`Agent 任务没有完成（${job.status}${job.error_code ? '，' + job.error_code : ''}）。`)
    }
    await sleep(1500)
  }
  throw new Error('Agent 在 45 秒内没有返回结果，请确认它仍在线。')
}
