/* eslint-disable @typescript-eslint/explicit-function-return-type */
import { createPinia, setActivePinia } from 'pinia'

let assertionCount = 0
function assert(condition, message) {
  assertionCount += 1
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

function settings(conversationId, revision = 3) {
  return {
    conversationId,
    strategy: 'hybrid',
    autoEnabled: true,
    summarizerModel: null,
    revision,
    activeSnapshotId: conversationId === 'poll' ? 'poll-1' : null,
    lastCompactedAt: null,
    pendingReason: null,
    updatedAt: 1
  }
}

function compression(id, conversationId, status = 'queued') {
  return {
    id,
    conversationId,
    status,
    strategy: 'hybrid',
    trigger: 'manual',
    strength: 'standard',
    revision: 1,
    sourceFromMessageId: null,
    sourceThroughMessageId: 'msg-1',
    sourceMessageCount: 12,
    sourceSha256: 'a'.repeat(64),
    summarySha256: null,
    tokenCountMethod: 'estimated',
    counterVersion: 'v1',
    contextWindowTokens: 100000,
    tokensBefore: 80000,
    tokensAfter: null,
    compressionRatio: null,
    recentRawTurns: 5,
    keyMessageIds: [],
    memoryGenerationId: null,
    memoryStatus: 'unavailable',
    errorCode: null,
    createdAt: 1,
    updatedAt: 1,
    finishedAt: null
  }
}

function timelineEvent(id = 'ctxc-1') {
  return {
    id: `event-${id}`,
    type: 'context_compacted',
    compressionId: id,
    trigger: 'manual',
    strategy: 'hybrid',
    strength: 'standard',
    tokensBefore: 80000,
    tokensAfter: 40000,
    compressionRatio: 0.5,
    afterMessageId: 'msg-1',
    createdAt: 2
  }
}

setActivePinia(createPinia())
const { useServicesStore } = await import('./services.ts')
const { isCompactCommand, useContextCompressionStore } = await import('./contextCompression.ts')
const servicesStore = useServicesStore()
const store = useContextCompressionStore()

assert(isCompactCommand('/compact'), '精确 /compact 应命中')
assert(isCompactCommand('  /compact\n'), 'trim 后精确 /compact 应命中')
assert(!isCompactCommand('/compact now'), '带参数命令不得拦截')

let requestCount = 0
globalThis.fetch = async () => {
  requestCount += 1
  return jsonResponse({})
}
await store.activateConversation('conversation-a', [], true)
assert(requestCount === 0, 'Business 未 ready 时不得请求压缩 API')
assert(store.integrationUnavailable, '未 ready 应进入可恢复状态')

servicesStore.applySnapshot(readySnapshot())
globalThis.fetch = async (input) => {
  const url = new URL(String(input))
  if (url.pathname.endsWith('/context-compression-settings')) {
    return jsonResponse(settings('conversation-a'))
  }
  return jsonResponse({ items: [compression('ctxc-1', 'conversation-a')], nextCursor: null })
}
await store.activateConversation('conversation-a', [timelineEvent(), timelineEvent()], true)
assert(store.settings?.strategy === 'hybrid', '默认契约设置应从真实 GET 恢复')
assert(store.timelineEvents.length === 1, '历史 contextEvents 应按 compressionId 幂等')
assert(Object.keys(store.activities).length === 1, '列表任务应恢复到内存状态')

store.consumeSseEvent(
  {
    kind: 'context_compaction_started',
    compressionId: 'ctxc-2',
    trigger: 'auto_threshold',
    strategy: 'hybrid',
    strength: 'aggressive'
  },
  'conversation-a'
)
store.consumeSseEvent(
  {
    kind: 'context_compaction_completed',
    compressionId: 'ctxc-2',
    strategy: 'hybrid',
    strength: 'aggressive',
    timelineEvent: timelineEvent('ctxc-2')
  },
  'conversation-a'
)
store.consumeSseEvent(
  {
    kind: 'context_compaction_completed',
    compressionId: 'ctxc-2',
    strategy: 'hybrid',
    strength: 'aggressive',
    timelineEvent: timelineEvent('ctxc-2')
  },
  'conversation-a'
)
assert(store.activities['ctxc-2']?.status === 'succeeded', 'completed 应更新同一任务')
assert(store.timelineEvents.length === 2, '重复 SSE 不得重复插入时间线事件')

let manualBody = null
globalThis.fetch = async (input, init = {}) => {
  const url = new URL(String(input))
  if (init.method === 'POST') {
    manualBody = JSON.parse(String(init.body))
    return jsonResponse(compression('ctxc-manual', 'conversation-a'), 202)
  }
  if (url.pathname.endsWith('/context-compression-settings')) {
    return jsonResponse(settings('conversation-a'))
  }
  return jsonResponse({ items: [] })
}
assert(await store.requestManualCompression(), '手动压缩应接受真实 202 响应')
assert(manualBody.expectedSettingsRevision === 3, '手动压缩必须携带设置 revision')
assert(typeof manualBody.requestId === 'string', '手动压缩必须携带 requestId')
assert(!('strategy' in manualBody) && !('snapshotId' in manualBody), '不得越权发送压缩细节')

const lateSettings = deferred()
globalThis.fetch = async (input) => {
  const url = new URL(String(input))
  if (
    url.pathname.includes('conversation-a') &&
    url.pathname.endsWith('/context-compression-settings')
  ) {
    return lateSettings.promise
  }
  if (url.pathname.endsWith('/context-compression-settings')) {
    return jsonResponse(settings('conversation-b', 5))
  }
  return jsonResponse({ items: [] })
}
const oldActivation = store.activateConversation('conversation-a', [], true)
const newActivation = store.activateConversation('conversation-b', [], true)
await newActivation
lateSettings.resolve(jsonResponse(settings('conversation-a', 99)))
await oldActivation
assert(store.settings?.conversationId === 'conversation-b', '旧会话迟到 GET 不得串入新会话')

globalThis.fetch = async () => jsonResponse({ message: 'internal 127.0.0.1:8001 unavailable' }, 503)
await store.activateConversation('conversation-c', [], true)
assert(store.integrationUnavailable, '503 应标记集成未就绪')
assert(!store.loadError.includes('127.0.0.1'), '503 不得回显内部地址')

// 假时钟直接驱动真实 Pinia store，不启动服务、不等待真实两分钟。
const originalSetTimeout = globalThis.setTimeout
const originalClearTimeout = globalThis.clearTimeout
const originalNow = Date.now
const originalSignalTimeout = AbortSignal.timeout
let now = 1_000_000
let timerId = 0
const timers = new Map()
globalThis.setTimeout = (callback, delay) => {
  const id = ++timerId
  timers.set(id, { callback, at: now + delay })
  return id
}
globalThis.clearTimeout = (id) => timers.delete(id)
Date.now = () => now

async function flush() {
  for (let index = 0; index < 80; index += 1) await Promise.resolve()
}

async function advance(milliseconds) {
  const end = now + milliseconds
  while (true) {
    const next = [...timers.entries()]
      .filter(([, timer]) => timer.at <= end)
      .sort((left, right) => left[1].at - right[1].at)[0]
    if (!next) break
    now = next[1].at
    timers.delete(next[0])
    next[1].callback()
    await flush()
  }
  now = end
  await flush()
}

function memoryEvent(id, memoryStatus, conversationId = 'poll') {
  return {
    kind: 'context_memory_status',
    conversationId,
    compressionId: id,
    memoryStatus,
    code: memoryStatus === 'degraded' ? 'context_memory_degraded' : null,
    message: '不得直接显示的服务消息'
  }
}

try {
  let listCalls = 0
  let nextStatus = 'queued'
  globalThis.fetch = async (input) => {
    const url = new URL(String(input))
    if (url.pathname.endsWith('/context-compression-settings'))
      return jsonResponse(settings('poll'))
    assert(url.searchParams.get('limit') === '20', '轮询列表必须固定 limit=20')
    listCalls += 1
    return jsonResponse({
      items: [{ ...compression('poll-1', 'poll', nextStatus), updatedAt: now }]
    })
  }
  await store.activateConversation('poll', [], true)
  await advance(1999)
  assert(listCalls === 1, '两秒前不应轮询')
  nextStatus = 'succeeded'
  await advance(1)
  assert(listCalls === 2 && store.activities['poll-1'].status === 'succeeded', 'GET 应收敛至终态')
  await advance(20_000)
  assert(listCalls === 2, '完成后应停止轮询')

  store.consumeSseEvent(memoryEvent('poll-1', 'degraded'), 'poll')
  store.consumeSseEvent(memoryEvent('poll-1', 'degraded'), 'poll')
  assert(store.activities['poll-1'].status === 'succeeded', '记忆降级不能把压缩成功改成失败')
  assert(
    store.memoryNotice.includes('结构化摘要') && !store.memoryNotice.includes('滑窗'),
    '记忆降级文案不声称滑窗'
  )
  const delayed = deferred()
  let lateSignal
  globalThis.fetch = async (_input, init) => {
    listCalls += 1
    lateSignal = init.signal
    return delayed.promise
  }
  await advance(2000)
  const pendingCount = listCalls
  await advance(20_000)
  assert(listCalls === pendingCount, '慢请求期间不得重叠下一轮')
  store.consumeSseEvent(memoryEvent('poll-1', 'ready'), 'poll')
  delayed.resolve(
    jsonResponse({
      items: [
        { ...compression('poll-1', 'poll', 'succeeded'), memoryStatus: 'degraded', updatedAt: now }
      ]
    })
  )
  await flush()
  assert(store.memoryStatuses['poll-1'] === 'ready', '旧 GET 不得覆盖请求期间收到的 ready SSE')
  assert(!store.memoryNotice, 'ready 必须清除记忆降级提示')
  assert(!lateSignal.aborted, '正常结束无需伪造取消')

  let failuresCount = 0
  store.consumeSseEvent(memoryEvent('poll-1', 'degraded'), 'poll')
  globalThis.fetch = async () => {
    failuresCount += 1
    return jsonResponse({ message: 'internal 127.0.0.1:8000' }, 503)
  }
  await advance(2000)
  assert(
    failuresCount === 1 && store.reconciliationError.includes('集成未就绪'),
    '失败必须显示可恢复状态'
  )
  await advance(9999)
  assert(failuresCount === 1, '失败后十秒前不得重试')
  await advance(1)
  assert(failuresCount === 2, '失败后应退避十秒')
  await advance(108_000)
  assert(store.pollingStopped, '连续两分钟后必须停止')
  const stoppedCount = failuresCount
  await advance(20_000)
  store.consumeSseEvent(memoryEvent('poll-1', 'degraded'), 'poll')
  await advance(20_000)
  assert(failuresCount === stoppedCount, '重复 SSE 不得自动重启已截止轮询')

  let refreshCalls = 0
  globalThis.fetch = async (input) => {
    refreshCalls += 1
    if (String(input).endsWith('/context-compression-settings'))
      return jsonResponse(settings('poll'))
    return jsonResponse({
      items: [
        { ...compression('poll-1', 'poll', 'succeeded'), memoryStatus: 'ready', updatedAt: now }
      ]
    })
  }
  await store.retryLoad()
  assert(refreshCalls === 2 && !store.pollingStopped, '手动刷新仅重读 GET 并重新开启有界窗口')
  store.setForeground(false)
  store.setForeground(true)
  store.setForeground(true)
  await flush()
  assert(refreshCalls === 4, '恢复前台仅执行一次 settings/list GET')

  for (let index = 0; index < 15; index += 1) {
    store.consumeSseEvent(
      {
        kind: 'context_compaction_started',
        compressionId: `missing-${index}`,
        strategy: 'hybrid',
        trigger: 'manual',
        strength: 'standard'
      },
      'poll'
    )
  }
  let detailCalls = 0
  let concurrent = 0
  let maxConcurrent = 0
  globalThis.fetch = async (input) => {
    concurrent += 1
    maxConcurrent = Math.max(maxConcurrent, concurrent)
    await Promise.resolve()
    concurrent -= 1
    const url = new URL(String(input))
    if (url.pathname.endsWith('/context-compression-settings'))
      return jsonResponse(settings('poll'))
    if (url.searchParams.has('limit')) return jsonResponse({ items: [] })
    detailCalls += 1
    return jsonResponse({
      ...compression(url.pathname.split('/').at(-1), 'poll', 'succeeded'),
      updatedAt: now
    })
  }
  await advance(2000)
  assert(detailCalls === 10 && maxConcurrent === 1, '每轮详情最多十个且串行')
  assert(Object.keys(store.activities).length === 16, 'GET/SSE 只更新同 ID，不重复活动')

  const staleList = deferred()
  let staleSignal
  globalThis.fetch = async (_input, init) => {
    staleSignal = init.signal
    return staleList.promise
  }
  await advance(2000)
  store.setForeground(false)
  assert(staleSignal.aborted && !store.isReconciling, '切后台必须取消在途对账')
  staleList.resolve(jsonResponse({ items: [compression('must-not-appear', 'poll')] }))
  await flush()
  assert(!store.activities['must-not-appear'], '取消后迟到响应不得回写')
  const backgroundCalls = detailCalls
  await advance(4000)
  assert(detailCalls === backgroundCalls, '后台不得发起新请求')

  await store.activateConversation('', [], true)
  assert(timers.size === 0, '卸载/清空会话必须清理所有调度定时器')
  store.setForeground(true)

  let lifecycleGets = 0
  globalThis.fetch = async (input) => {
    lifecycleGets += 1
    if (String(input).endsWith('/context-compression-settings'))
      return jsonResponse(settings('poll'))
    return jsonResponse({
      items: [
        {
          ...compression('poll-1', 'poll', 'succeeded'),
          memoryStatus: 'ready',
          tokensAfter: 40000,
          compressionRatio: 0.5,
          updatedAt: now
        }
      ]
    })
  }
  await store.activateConversation('poll', [], true)
  assert(store.timelineEvents.length === 1, '无 SSE 的成功任务必须从 GET 恢复一条时间线')
  store.restoreTimelineEvents('poll', [timelineEvent('poll-1')])
  assert(store.timelineEvents.length === 1, '历史与 GET 恢复按 compressionId 去重')
  const stableGets = lifecycleGets
  servicesStore.applySnapshot({ ...readySnapshot(), updatedAt: 2 })
  await flush()
  assert(lifecycleGets === stableGets, '重复服务快照不得重复发起 GET')

  const serviceLate = deferred()
  let serviceSignal
  globalThis.fetch = async (_input, init) => {
    serviceSignal = init.signal
    return serviceLate.promise
  }
  store.consumeSseEvent(memoryEvent('poll-1', 'degraded'), 'poll')
  await advance(2000)
  const unavailable = readySnapshot()
  unavailable.generation = 2
  unavailable.overall = 'failed'
  unavailable.businessApi.phase = 'failed'
  servicesStore.applySnapshot(unavailable)
  assert(serviceSignal.aborted && !store.isReconciling, '服务异常必须取消旧请求')
  serviceLate.resolve(jsonResponse({ items: [compression('wrong-service', 'poll')] }))
  await flush()
  assert(!store.activities['wrong-service'], '旧服务响应不得覆盖当前状态')
  let restoredGets = 0
  globalThis.fetch = async (input) => {
    restoredGets += 1
    if (String(input).endsWith('/context-compression-settings'))
      return jsonResponse(settings('poll'))
    return jsonResponse({
      items: [
        { ...compression('poll-1', 'poll', 'succeeded'), memoryStatus: 'ready', updatedAt: now }
      ]
    })
  }
  servicesStore.applySnapshot({ ...readySnapshot(), generation: 3 })
  await flush()
  assert(restoredGets === 2, '服务恢复只发起一轮只读 GET')

  store.consumeSseEvent(memoryEvent('poll-1', 'degraded'), 'poll')
  const deadlineRequest = deferred()
  let deadlineSignal
  globalThis.fetch = async (_input, init) => {
    deadlineSignal = init.signal
    return deadlineRequest.promise
  }
  await advance(2000)
  await advance(118_000)
  assert(store.pollingStopped && deadlineSignal.aborted, '两分钟硬截止必须取消仍在途的请求')
  deadlineRequest.resolve(jsonResponse({ items: [compression('after-deadline', 'poll')] }))
  await flush()
  assert(!store.activities['after-deadline'], '截止后迟到响应必须静默丢弃')

  function completeWithDegraded(id, conversationId) {
    store.consumeSseEvent({ kind: 'context_compaction_started', compressionId: id }, conversationId)
    store.consumeSseEvent(
      { kind: 'context_compaction_completed', compressionId: id },
      conversationId
    )
    store.consumeSseEvent(memoryEvent(id, 'degraded', conversationId), conversationId)
  }

  const initialSettings = deferred()
  let initialLists = 0
  let initialDetails = 0
  globalThis.fetch = async (input) => {
    const url = new URL(String(input))
    if (url.pathname.endsWith('/context-compression-settings')) return initialSettings.promise
    if (url.searchParams.has('limit')) {
      initialLists += 1
      return jsonResponse({ items: [] })
    }
    initialDetails += 1
    return jsonResponse({
      ...compression('initial-sse', 'initial-race', 'succeeded'),
      memoryStatus: 'degraded',
      updatedAt: now
    })
  }
  const initialActivation = store.activateConversation('initial-race', [], true)
  await flush()
  completeWithDegraded('initial-sse', 'initial-race')
  assert(store.settings === null, '首次设置 GET 未完成时不得伪造设置对象')
  assert(store.memoryNotice.includes('降级'), '首次 GET 未完成时也应展示 SSE 记忆降级')
  await advance(2000)
  assert(
    initialLists === 2 && initialDetails === 1,
    '设置未加载时应继续轮询并查询当前 SSE 快照详情'
  )
  initialSettings.resolve(jsonResponse(settings('initial-race')))
  await initialActivation
  assert(
    store.settings.activeSnapshotId === 'initial-sse',
    '首次迟到 GET 的空快照不得覆盖较新的 SSE 激活事实'
  )
  assert(
    store.activities['initial-sse'].status === 'succeeded' &&
      store.memoryStatuses['initial-sse'] === 'degraded' &&
      store.memoryNotice.includes('降级'),
    '迟到 GET 合并后应保留成功活动和记忆降级提示'
  )
  await advance(2000)
  assert(initialLists === 3 && initialDetails === 2, '首次 GET 结束后降级轮询应持续')

  const switchedSettings = deferred()
  let switchedSignal
  let nextConversationGets = 0
  globalThis.fetch = async (input, init) => {
    const url = new URL(String(input))
    if (url.pathname.includes('/switch-race/')) {
      if (url.pathname.endsWith('/context-compression-settings')) {
        switchedSignal = init.signal
        return switchedSettings.promise
      }
      return jsonResponse({ items: [] })
    }
    nextConversationGets += 1
    if (url.pathname.endsWith('/context-compression-settings'))
      return jsonResponse(settings('after-switch'))
    return jsonResponse({ items: [] })
  }
  const switchedActivation = store.activateConversation('switch-race', [], true)
  await flush()
  completeWithDegraded('switch-sse', 'switch-race')
  await store.activateConversation('after-switch', [], true)
  assert(switchedSignal.aborted, '切会话必须取消首次未完成的设置请求')
  switchedSettings.resolve(jsonResponse(settings('switch-race')))
  await switchedActivation
  completeWithDegraded('switch-sse', 'switch-race')
  assert(
    store.settings.conversationId === 'after-switch' &&
      store.settings.activeSnapshotId === null &&
      !store.memoryNotice &&
      !store.activities['switch-sse'],
    '旧 GET 与旧会话 SSE 不得带入激活快照、活动或降级提示'
  )
  await advance(4000)
  assert(nextConversationGets === 2, '切会话必须清除旧 SSE 快照的轮询归属')

  let historyGets = 0
  globalThis.fetch = async (input) => {
    historyGets += 1
    if (String(input).endsWith('/context-compression-settings'))
      return jsonResponse({ ...settings('memory-history'), activeSnapshotId: 'current-ready' })
    return jsonResponse({
      items: [
        {
          ...compression('current-ready', 'memory-history', 'succeeded'),
          memoryStatus: 'ready'
        },
        {
          ...compression('old-degraded', 'memory-history', 'superseded'),
          memoryStatus: 'degraded'
        },
        {
          ...compression('old-succeeded', 'memory-history', 'succeeded'),
          memoryStatus: 'degraded'
        }
      ]
    })
  }
  await store.activateConversation('memory-history', [], true)
  assert(!store.memoryNotice, '当前 ready 快照不应显示历史 degraded 提示')
  await advance(20000)
  assert(historyGets === 2, '历史 superseded/succeeded 的 degraded 不得触发轮询')
  store.consumeSseEvent(memoryEvent('old-degraded', 'degraded', 'memory-history'), 'memory-history')
  await advance(20000)
  assert(historyGets === 2 && !store.memoryNotice, '历史快照迟到 SSE 不得恢复降级提示或轮询')
  store.consumeSseEvent(
    { kind: 'context_compaction_completed', compressionId: 'old-degraded' },
    'memory-history'
  )
  assert(
    store.settings.activeSnapshotId === 'current-ready' &&
      store.activities['old-degraded'].status === 'superseded',
    '历史完成事件重放不得重新激活已替代快照'
  )

  // 独立驱动请求超时，验证手动 POST 不使用只读请求的 30 秒预算。
  AbortSignal.timeout = (milliseconds) => {
    const controller = new AbortController()
    setTimeout(() => controller.abort(new DOMException('请求超时', 'TimeoutError')), milliseconds)
    return controller.signal
  }
  const longManual = deferred()
  let manualSignal
  let manualPosts = 0
  let recoveryGets = 0
  globalThis.fetch = async (input, init = {}) => {
    if (init.method === 'POST') {
      manualPosts += 1
      manualSignal = init.signal
      return new Promise((resolve, reject) => {
        init.signal.addEventListener('abort', () => reject(init.signal.reason), { once: true })
        longManual.promise.then(resolve, reject)
      })
    }
    recoveryGets += 1
    if (String(input).endsWith('/context-compression-settings'))
      return jsonResponse({ ...settings('memory-history'), activeSnapshotId: 'current-ready' })
    return jsonResponse({ items: [] })
  }
  const longRequest = store.requestManualCompression()
  await advance(31_000)
  assert(!manualSignal.aborted && store.isManualCompressing, '超过 30 秒的合法手动压缩仍应等待')
  await advance(79_000)
  assert(!manualSignal.aborted, '手动请求应覆盖既有 110 秒内部执行预算')
  longManual.resolve(jsonResponse(compression('long-manual', 'memory-history', 'succeeded')))
  assert(await longRequest, '110 秒完成的手动压缩应正常接受')
  assert(manualPosts === 1 && recoveryGets === 0, '合法长请求不应重复 POST 或提前对账')

  globalThis.fetch = async (input, init = {}) => {
    if (init.method === 'POST') {
      manualPosts += 1
      return new Promise((_resolve, reject) => {
        init.signal.addEventListener('abort', () => reject(init.signal.reason), { once: true })
      })
    }
    recoveryGets += 1
    if (String(input).endsWith('/context-compression-settings'))
      return jsonResponse({ ...settings('memory-history'), activeSnapshotId: 'current-ready' })
    return jsonResponse({ items: [] })
  }
  const uncertainRequest = store.requestManualCompression()
  await advance(120_000)
  assert(!(await uncertainRequest), '执行预算耗尽应报告结果未确认')
  assert(store.manualError.includes('尚未确认'), '结果不确定时应提示查询状态')
  assert(manualPosts === 2 && recoveryGets === 2, '超时后仅 GET 设置和任务，不自动重发 POST')
} finally {
  await store.activateConversation('', [], true)
  globalThis.setTimeout = originalSetTimeout
  globalThis.clearTimeout = originalClearTimeout
  Date.now = originalNow
  AbortSignal.timeout = originalSignalTimeout
  store.$dispose()
}

console.log(`contextCompression tests passed: ${assertionCount} assertions`)
