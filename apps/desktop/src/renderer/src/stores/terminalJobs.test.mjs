/* eslint-disable @typescript-eslint/explicit-function-return-type */
import { createPinia, setActivePinia } from 'pinia'

function assert(condition, message) {
  if (!condition) throw new Error(message)
}

function deferred() {
  let resolve = () => undefined
  const promise = new Promise((next) => {
    resolve = next
  })
  return { promise, resolve }
}

function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' }
  })
}

function readySnapshot() {
  const service = (id) => ({
    id,
    phase: 'ready',
    managed: true,
    port: 0,
    restartAttempt: 0,
    startedAt: 1,
    readyAt: 2,
    exitCode: null,
    errorCode: null,
    message: null
  })
  return {
    generation: 1,
    overall: 'ready',
    businessApi: service('business_api'),
    aiService: service('ai_service'),
    updatedAt: 1
  }
}

function makeJob(id, conversationId, overrides = {}) {
  return {
    id,
    runId: null,
    conversationId,
    status: 'running',
    displayCommand: `任务 ${id}`,
    commandPreview: `npm test -- ${id}`,
    cwdRelative: 'src',
    exitCode: null,
    durationMs: 100,
    canStop: true,
    canRerun: false,
    rerunBlockReason: 'running',
    rerunFromJobId: null,
    createdAt: 1,
    updatedAt: 1,
    startedAt: 1,
    finishedAt: null,
    ...overrides
  }
}

globalThis.window = { setTimeout, clearTimeout, setInterval, clearInterval }
setActivePinia(createPinia())
const { useServicesStore } = await import('./services.ts')
const { formatTerminalTranscript, parseTerminalSseBlock, useTerminalJobsStore } =
  await import('./terminalJobs.ts')
const servicesStore = useServicesStore()
const store = useTerminalJobsStore()
let requestCount = 0

globalThis.fetch = async () => {
  requestCount += 1
  return jsonResponse([])
}
await store.activateConversation('conversation-a')
assert(requestCount === 0, 'Business 未 ready 时不得发送 Terminal 请求')
assert(store.listError.includes('集成未就绪'), 'Business gate 应显示中文提示')

servicesStore.applySnapshot(readySnapshot())
assert(parseTerminalSseBlock(': heartbeat') === null, 'heartbeat comment 不得进入消息状态机')
const parsedSnapshot = parseTerminalSseBlock(
  `event: message\ndata: ${JSON.stringify({
    kind: 'command_jobs_snapshot',
    conversationId: 'conversation-b',
    eventCursor: 10,
    reset: true,
    jobs: [
      makeJob('job-stream', 'conversation-b', {
        cwdRelative: '/private',
        rerunBlockReason: '任务仍在运行。',
        command: '不得进入 Renderer',
        cwd: '/private/workspace',
        pid: 100
      })
    ]
  })}`
)
assert(parsedSnapshot?.eventName === 'message', '真实 message SSE 外层应被正确解析')
const parsedOverflow = parseTerminalSseBlock(
  'event: error\ndata: {"code":"command_job_stream_overflow","message":"恢复输出"}'
)
assert(
  parsedOverflow?.eventName === 'error' &&
    parsedOverflow.data.code === 'command_job_stream_overflow',
  '真实 overflow SSE code 不得被误判为 JSON 格式错误'
)
const requestA = deferred()
const requestB = deferred()
globalThis.fetch = (input) =>
  String(input).includes('conversation-a') ? requestA.promise : requestB.promise
const loadingA = store.activateConversation('conversation-a', true)
const loadingB = store.activateConversation('conversation-b', true)
requestB.resolve(jsonResponse([makeJob('job-b', 'conversation-b')]))
await loadingB
requestA.resolve(jsonResponse([makeJob('job-a', 'conversation-a')]))
await loadingA
assert(store.jobs.length === 1 && store.jobs[0].id === 'job-b', '旧会话 GET 不得串入')

store.consumeStreamPayload(parsedSnapshot.data)
assert(store.jobs.length === 1 && store.jobs[0].id === 'job-stream', 'reset snapshot 应重建列表')
assert(store.jobs[0].cwdRelative === null, '绝对 cwd 不得进入 Renderer 状态')
assert(
  !('command' in store.jobs[0]) && !('cwd' in store.jobs[0]) && !('pid' in store.jobs[0]),
  'raw command、绝对 cwd 与进程字段不得进入 Renderer 状态'
)
assert(store.jobs[0].rerunBlockReason === '任务仍在运行。', '应显示后端提供的安全不可重跑原因')
assert(
  formatTerminalTranscript({ commandPreview: 'npm test', output: 'ok\n' }) === '$ npm test\nok\n',
  'Terminal 展示应在 UI 层合成命令回显，不能改变原始输出'
)

store.consumeChatCommandEvent(
  {
    kind: 'command_job_started',
    job: makeJob('job-chat', 'conversation-b', { updatedAt: 2 })
  },
  'conversation-b'
)
assert(store.selectedJob?.id === 'job-chat', '聊天命令开始事件应自动聚焦新任务')
store.consumeChatCommandEvent(
  {
    kind: 'command_job_output',
    jobId: 'job-chat',
    output: 'chat-output',
    outputCursor: 11
  },
  'conversation-b'
)
store.consumeChatCommandEvent(
  {
    kind: 'command_job_output',
    jobId: 'job-chat',
    output: 'duplicate',
    outputCursor: 11
  },
  'conversation-b'
)
assert(
  store.jobs.find((job) => job.id === 'job-chat')?.output === 'chat-output',
  '聊天 SSE 的重复 outputCursor 不得重复追加输出'
)

globalThis.fetch = async () =>
  jsonResponse({ jobId: 'job-stream', cursor: 20, output: 'retained-buffer', truncated: true })
store.consumeStreamPayload({
  kind: 'command_job_output',
  conversationId: 'conversation-b',
  eventCursor: 11,
  jobId: 'job-stream',
  output: 'first',
  outputCursor: 5,
  truncated: false
})
store.consumeStreamPayload({
  kind: 'command_job_output',
  conversationId: 'conversation-b',
  eventCursor: 11,
  jobId: 'job-stream',
  output: 'duplicate',
  outputCursor: 14,
  truncated: false
})
assert(
  store.jobs.find((job) => job.id === 'job-stream')?.output === 'first',
  '重复 eventCursor 不得重复输出'
)

store.consumeStreamPayload({
  kind: 'command_job_output',
  conversationId: 'conversation-b',
  eventCursor: 12,
  jobId: 'job-stream',
  output: 'same-cursor',
  outputCursor: 5,
  truncated: false
})
assert(
  store.jobs.find((job) => job.id === 'job-stream')?.output === 'first',
  '重复 outputCursor 不得追加'
)
assert(store.eventCursor === 12, '已消费事件仍应推进 eventCursor')

store.consumeStreamPayload({
  kind: 'command_job_output',
  conversationId: 'conversation-b',
  eventCursor: 13,
  jobId: 'job-stream',
  output: 'tail-chunk',
  outputCursor: 20,
  truncated: true
})
await new Promise((resolve) => setTimeout(resolve, 0))
assert(
  store.jobs.find((job) => job.id === 'job-stream')?.output === 'retained-buffer' &&
    store.jobs.find((job) => job.id === 'job-stream')?.truncated,
  'truncated SSE chunk 必须通过 cursor=0 GET 重建保留区'
)

store.consumeStreamPayload({
  kind: 'command_job_status',
  conversationId: 'conversation-b',
  eventCursor: 14,
  job: makeJob('job-stream', 'conversation-b', {
    status: 'succeeded',
    canStop: false,
    canRerun: true,
    rerunBlockReason: null,
    updatedAt: 2,
    finishedAt: 2
  })
})

let rerunCount = 0
const rerunBodies = []
globalThis.fetch = async (_input, init = {}) => {
  rerunCount += 1
  rerunBodies.push(JSON.parse(String(init.body)))
  if (rerunCount === 1) throw new Error('response lost')
  return jsonResponse(
    makeJob('job-rerun', 'conversation-b', {
      rerunFromJobId: 'job-stream',
      updatedAt: 3
    }),
    201
  )
}
store.beginRerunConfirmation('job-stream')
const responseLostRequestId = store.rerunConfirmation.requestId
const firstConfirmation = await store.confirmRerun()
assert(!firstConfirmation && rerunCount === 1, '响应丢失后不得自动重放 rerun POST')
assert(
  store.rerunConfirmation.requestId === responseLostRequestId,
  '响应丢失后必须保留当前 operation requestId'
)
const rerunCreated = await store.confirmRerun()
assert(rerunCreated && rerunCount === 2, '第二次人工确认应复用同一 rerun operation')
assert(
  rerunBodies.every((body) => Object.keys(body).sort().join(',') === 'confirmed,requestId'),
  'rerun 不得提交 command 或 cwd'
)
assert(
  rerunBodies[0].requestId === responseLostRequestId &&
    rerunBodies[1].requestId === responseLostRequestId,
  '失败后的手动重试必须发送相同 requestId'
)
assert(store.selectedJob.id === 'job-rerun', 'rerun 成功后应选择新任务')
assert(store.rerunConfirmation === null, 'rerun 成功后应清除确认 operation')

store.beginRerunConfirmation('job-stream')
const requestIdAfterSuccess = store.rerunConfirmation.requestId
assert(requestIdAfterSuccess !== responseLostRequestId, '成功后的新操作必须生成新 requestId')
store.cancelRerunConfirmation()
assert(store.rerunConfirmation === null, '用户取消后应清除确认 operation')
store.beginRerunConfirmation('job-stream')
assert(
  store.rerunConfirmation.requestId !== requestIdAfterSuccess,
  '取消后的新操作必须生成新 requestId'
)
store.cancelRerunConfirmation()

globalThis.fetch = async () => {
  rerunCount += 1
  throw new Error('network')
}
store.consumeStreamPayload({
  kind: 'command_job_status',
  conversationId: 'conversation-b',
  eventCursor: 15,
  job: makeJob('job-stream', 'conversation-b', {
    status: 'succeeded',
    canStop: false,
    canRerun: true,
    rerunBlockReason: null,
    updatedAt: 4
  })
})
await store.rerunJob('job-stream', '00000000-0000-4000-8000-000000000002')
assert(rerunCount === 3, '写请求失败后不得自动重放')

const errorCases = [
  [400, 'invalid_command_job_rerun_request', '无效'],
  [403, 'command_job_rerun_denied', '拒绝'],
  [404, 'command_job_not_found', '不存在'],
  [409, 'command_job_workspace_changed', '变化'],
  [503, 'sandbox_unavailable', '沙箱']
]
for (const [index, [status, code, expectedText]] of errorCases.entries()) {
  let postCount = 0
  globalThis.fetch = async (_input, init = {}) => {
    if (init.method === 'POST') {
      postCount += 1
      return jsonResponse({ code, message: code, detail: null }, status)
    }
    return jsonResponse([
      makeJob('job-stream', 'conversation-b', {
        status: 'succeeded',
        canStop: false,
        canRerun: true,
        rerunBlockReason: null,
        updatedAt: 5
      })
    ])
  }
  await store.rerunJob(
    'job-stream',
    `00000000-0000-4000-8000-${String(index + 10).padStart(12, '0')}`
  )
  assert(store.operationError.includes(expectedText), `${status}/${code} 应显示中文恢复提示`)
  assert(postCount === 1, `${status}/${code} 写请求不得自动重放`)
}

store.consumeStreamPayload({
  kind: 'command_jobs_snapshot',
  conversationId: 'conversation-b',
  eventCursor: 16,
  reset: true,
  jobs: [
    makeJob('job-output-a', 'conversation-b', {
      status: 'succeeded',
      canStop: false,
      canRerun: true,
      rerunBlockReason: null
    }),
    makeJob('job-output-b', 'conversation-b', {
      status: 'succeeded',
      canStop: false,
      canRerun: true,
      rerunBlockReason: null
    })
  ]
})
store.beginRerunConfirmation('job-output-a')
const firstTargetRequestId = store.rerunConfirmation.requestId
store.beginRerunConfirmation('job-output-b')
assert(
  store.rerunConfirmation.jobId === 'job-output-b' &&
    store.rerunConfirmation.requestId !== firstTargetRequestId,
  '切换 rerun 目标 job 必须生成新 requestId'
)
store.cancelRerunConfirmation()
const outputA = deferred()
const outputB = deferred()
globalThis.fetch = (input) =>
  String(input).includes('job-output-a') ? outputA.promise : outputB.promise
const loadingOutputA = store.loadOutput('job-output-a', 0)
const loadingOutputB = store.loadOutput('job-output-b', 0)
outputB.resolve(jsonResponse({ jobId: 'job-output-b', cursor: 2, output: 'B\n', truncated: false }))
await loadingOutputB
outputA.resolve(jsonResponse({ jobId: 'job-output-a', cursor: 2, output: 'A\n', truncated: false }))
await loadingOutputA
assert(
  store.jobs.find((job) => job.id === 'job-output-a')?.output === 'A\n' &&
    store.jobs.find((job) => job.id === 'job-output-b')?.output === 'B\n',
  '不同任务的 output 请求 ownership 不得互相判旧'
)

let truncatedReadCount = 0
globalThis.fetch = async (input) => {
  truncatedReadCount += 1
  return String(input).includes('cursor=0')
    ? jsonResponse({ jobId: 'job-output-a', cursor: 4, output: 'full', truncated: true })
    : jsonResponse({ jobId: 'job-output-a', cursor: 4, output: 'C', truncated: true })
}
await store.loadOutput('job-output-a', 2)
assert(truncatedReadCount === 2, '非零 cursor 返回 truncated 时必须从 cursor=0 重建')
assert(
  store.jobs.find((job) => job.id === 'job-output-a')?.output === 'full',
  '截断恢复必须使用服务端完整保留区替换本地输出'
)

let overflowListReads = 0
let overflowOutputReads = 0
const overflowJob = makeJob('job-overflow', 'conversation-overflow')
globalThis.fetch = async (input) => {
  const url = String(input)
  if (url.includes('/stream?')) {
    const frame = new TextEncoder().encode(
      'event: error\ndata: {"code":"command_job_stream_overflow","message":"请恢复"}\n\n'
    )
    return new Response(
      new ReadableStream({
        start(controller) {
          controller.enqueue(frame)
          controller.close()
        }
      }),
      { status: 200, headers: { 'Content-Type': 'text/event-stream' } }
    )
  }
  if (url.includes('/output?')) {
    overflowOutputReads += 1
    return jsonResponse({ jobId: overflowJob.id, cursor: 2, output: 'ok', truncated: false })
  }
  if (url.endsWith(`/command-jobs/${overflowJob.id}`)) return jsonResponse(overflowJob)
  overflowListReads += 1
  return jsonResponse([overflowJob])
}
await store.activateConversation('conversation-overflow', true)
await store.openPanel()
await new Promise((resolve) => setTimeout(resolve, 20))
assert(store.streamError.includes('恢复'), 'overflow 应保留冻结中文恢复语义')
assert(overflowListReads >= 3, 'overflow 后必须重新 GET 任务列表')
assert(overflowOutputReads >= 2, 'overflow 后必须重新 GET running job 输出对账')
store.closePanel()

store.consumeStreamPayload({
  kind: 'command_job_status',
  conversationId: 'conversation-overflow',
  eventCursor: 1,
  job: makeJob('job-overflow', 'conversation-overflow', {
    status: 'succeeded',
    canStop: false,
    canRerun: true,
    rerunBlockReason: null,
    updatedAt: 2
  })
})
store.beginRerunConfirmation('job-overflow')
assert(store.rerunConfirmation !== null, '测试前应建立 rerun 确认 operation')
await store.activateConversation('conversation-overflow', true)
assert(store.rerunConfirmation === null, '新 generation 必须清除旧 rerun 确认 operation')
