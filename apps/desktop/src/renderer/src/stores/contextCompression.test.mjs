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

function settings(conversationId, revision = 3) {
  return {
    conversationId,
    strategy: 'hybrid',
    autoEnabled: true,
    summarizerModel: null,
    revision,
    activeSnapshotId: null,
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

console.log('contextCompression tests passed: 16 assertions')
