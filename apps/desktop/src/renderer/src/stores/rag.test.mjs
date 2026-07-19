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

function flushAsync() {
  return new Promise((resolve) => setTimeout(resolve, 0))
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

function settings(model) {
  return {
    enabled: true,
    embeddingProvider: 'online',
    onlineBaseUrl: 'https://example.invalid/v1',
    onlineModel: model,
    embeddingDimensions: 1024,
    hasOnlineApiKey: true,
    localModelId: null,
    localModelStatus: 'not_downloaded',
    localModelBytes: null,
    defaultConversationEnabled: true,
    topK: 20,
    scoreThreshold: 0.35,
    maxContextChars: 24000,
    chunkerVersion: 'v1',
    updatedAt: '2026-07-17T00:00:00Z'
  }
}

function status() {
  return {
    availability: 'ready',
    reasonCode: null,
    activeWorkspaceId: null,
    globalGeneration: null,
    workspaceGeneration: null,
    queuedTaskCount: 0,
    runningTask: null,
    indexedFileCount: 1,
    indexedChunkCount: 2,
    limits: { maxFiles: 50000, maxChunks: 500000 },
    updatedAt: '2026-07-17T00:00:00Z'
  }
}

function source(id) {
  return {
    id,
    scope: 'global',
    displayName: `${id}.md`,
    mediaType: 'text/markdown',
    size: 12,
    contentSha256: 'a'.repeat(64),
    status: 'indexed',
    errorCode: null,
    createdAt: '2026-07-17T00:00:00Z',
    updatedAt: '2026-07-17T00:00:00Z'
  }
}

function task(id, scope = 'global', taskStatus = 'queued') {
  return {
    id,
    kind: 'rebuild',
    scope,
    workspaceId: scope === 'workspace' ? 'workspace-1' : null,
    generationId: 'generation-1',
    status: taskStatus,
    progress: {
      phase: taskStatus === 'running' ? 'indexing' : 'queued',
      scannedFiles: 2,
      indexedFiles: 1,
      skippedFiles: 0,
      chunks: 3,
      bytes: 42,
      totalEstimate: 4
    },
    checkpoint: null,
    errorCode: null,
    errorMessage: null,
    resumable: false,
    createdAt: '2026-07-17T00:00:00Z',
    startedAt: null,
    finishedAt: null,
    updatedAt: '2026-07-17T00:00:00Z'
  }
}

function citation(overrides = {}) {
  return {
    citationId: 'citation-1',
    sourceId: 'source-1',
    sourceScope: 'workspace',
    displayName: '设计说明.md',
    relativePath: 'docs/设计说明.md',
    page: null,
    lineStart: 2,
    lineEnd: 4,
    section: '背景',
    chunkId: 'chunk-1',
    contentSha256: 'b'.repeat(64),
    score: 0.9,
    excerpt: '安全摘要',
    ...overrides
  }
}

setActivePinia(createPinia())
const { useServicesStore } = await import('./services.ts')
const { canStartChatGeneration, formatRagCitationLocation, sanitizeCitationText, useRagStore } =
  await import('./rag.ts')
const servicesStore = useServicesStore()
const store = useRagStore()

let requestCount = 0
globalThis.fetch = async () => {
  requestCount += 1
  return jsonResponse({})
}
await store.loadControlPlane()
assert(requestCount === 0, 'Business 未 ready 时不得发送 RAG 请求')
assert(store.loadError.includes('本地业务服务'), 'Business 门禁必须显示中文恢复提示')

servicesStore.applySnapshot(readySnapshot())
globalThis.fetch = async (input) => {
  const url = new URL(String(input))
  if (url.pathname.endsWith('/rag/settings')) return jsonResponse(settings('initial-model'))
  if (url.pathname.endsWith('/rag/status')) return jsonResponse(status())
  if (url.pathname.endsWith('/rag/sources')) {
    return jsonResponse({ items: [source('source-1')], nextCursor: 'opaque+/cursor==' })
  }
  return jsonResponse({ items: [], nextCursor: null })
}
await store.loadControlPlane()
assert(store.settings?.onlineModel === 'initial-model', '应读取真实 RAG 设置')
assert(store.sourceNextCursor === 'opaque+/cursor==', '来源 cursor 必须保留为不透明字符串')

let receivedCursor = null
globalThis.fetch = async (input) => {
  const url = new URL(String(input))
  receivedCursor = url.searchParams.get('cursor')
  return jsonResponse({ items: [source('source-2')], nextCursor: null })
}
await store.loadMoreSources()
assert(receivedCursor === 'opaque+/cursor==', '来源 cursor 必须原样回传')
assert(store.sources.map((item) => item.id).join(',') === 'source-1,source-2', '来源增量页应合并')

const oldSettings = deferred()
let settingsRequest = 0
globalThis.fetch = async (input) => {
  const url = new URL(String(input))
  if (url.pathname.endsWith('/rag/settings')) {
    settingsRequest += 1
    return settingsRequest === 1 ? oldSettings.promise : jsonResponse(settings('new-model'))
  }
  if (url.pathname.endsWith('/rag/status')) return jsonResponse(status())
  return jsonResponse({ items: [], nextCursor: null })
}
const oldLoad = store.loadControlPlane()
const newLoad = store.loadControlPlane()
await newLoad
oldSettings.resolve(jsonResponse(settings('old-model')))
await oldLoad
assert(store.settings?.onlineModel === 'new-model', '旧 generation 响应不得覆盖新状态')

const lateSettingsGet = deferred()
let settingsWriteCount = 0
globalThis.fetch = async (input, init = {}) => {
  const url = new URL(String(input))
  if (url.pathname.endsWith('/rag/settings')) {
    if (init.method === 'PUT') {
      settingsWriteCount += 1
      return jsonResponse(settings('saved-model'))
    }
    return lateSettingsGet.promise
  }
  if (url.pathname.endsWith('/rag/status')) return jsonResponse(status())
  return jsonResponse({ items: [], nextCursor: null })
}
const staleSettingsLoad = store.loadControlPlane()
await flushAsync()
assert(store.isLoading, '旧 settings GET 应保持挂起以覆盖并发场景')
const savedSettings = await store.saveSettings({
  enabled: true,
  embeddingProvider: 'online',
  onlineBaseUrl: null,
  onlineModel: 'saved-model',
  embeddingDimensions: 1024,
  localModelId: null,
  defaultConversationEnabled: true,
  topK: 20,
  scoreThreshold: 0.35,
  maxContextChars: 24000
})
assert(savedSettings && settingsWriteCount === 1, 'settings PUT 应只执行一次并取得 owner')
lateSettingsGet.resolve(jsonResponse(settings('stale-model')))
await staleSettingsLoad
assert(store.settings?.onlineModel === 'saved-model', '旧 GET 晚到不得覆盖已完成的 PUT')
assert(!store.isSavingSettings && !store.settingsError, '旧 GET 不得重置 PUT loading/error 状态')

let pickerCallCount = 0
let sourcePostCount = 0
globalThis.window = {
  api: {
    knowledge: {
      selectFiles: async () => {
        pickerCallCount += 1
        return []
      }
    }
  }
}
globalThis.fetch = async () => {
  sourcePostCount += 1
  return jsonResponse(source('unexpected'))
}
await store.selectGlobalSources()
assert(pickerCallCount === 1, '添加来源必须调用真实 window.api.knowledge.selectFiles')
assert(sourcePostCount === 0, '文件选择取消后不得发送导入请求')
assert(!store.sourceError, '文件选择取消应静默返回')

let importedBody = null
globalThis.window.api.knowledge.selectFiles = async () => [
  {
    path: '/Users/private/Documents/知识.md',
    name: '知识.md',
    size: 12,
    mediaType: 'text/markdown'
  }
]
globalThis.fetch = async (input, init = {}) => {
  const url = new URL(String(input))
  if (url.pathname.endsWith('/rag/sources') && init.method === 'POST') {
    sourcePostCount += 1
    importedBody = JSON.parse(String(init.body))
    return jsonResponse(source('source-imported'), 201)
  }
  if (url.pathname.endsWith('/rag/status')) return jsonResponse(status())
  return jsonResponse({ items: [], nextCursor: null })
}
await store.selectGlobalSources()
await flushAsync()
assert(sourcePostCount === 1, '选择文件后每个来源只能提交一次 POST')
assert(importedBody.localPath === '/Users/private/Documents/知识.md', '选择路径只用于冻结导入请求')
assert(!JSON.stringify(store.sources).includes('/Users/private'), '来源路径不得进入 Pinia 业务状态')

const reindexBodies = []
let cancelPostCount = 0
globalThis.fetch = async (input, init = {}) => {
  const url = new URL(String(input))
  if (url.pathname.endsWith('/rag/reindex') && init.method === 'POST') {
    const body = JSON.parse(String(init.body))
    reindexBodies.push(body)
    return jsonResponse(task(`task-${body.scope}`, body.scope), 202)
  }
  if (url.pathname.endsWith('/cancel') && init.method === 'POST') {
    cancelPostCount += 1
    return jsonResponse(task('task-workspace', 'workspace', 'cancelled'))
  }
  if (url.pathname.endsWith('/rag/status')) return jsonResponse(status())
  if (url.pathname.endsWith('/rag/sources')) {
    return jsonResponse({ items: [source('source-runtime')], nextCursor: null })
  }
  return jsonResponse({ items: [task('task-runtime', 'workspace', 'running')], nextCursor: null })
}
await store.reindex('global')
await flushAsync()
await store.reindex('workspace', 'workspace-1')
await flushAsync()
assert(reindexBodies.length === 2, '全局与工作区重建必须各发送一次写请求')
assert(
  reindexBodies[0].scope === 'global' && reindexBodies[0].workspaceId === null,
  '全局重建请求字段必须符合冻结契约'
)
assert(
  reindexBodies[1].scope === 'workspace' && reindexBodies[1].workspaceId === 'workspace-1',
  '工作区重建必须携带当前 workspaceId'
)
await store.cancelTask('task-workspace')
await flushAsync()
assert(cancelPostCount === 1, '取消任务失败或成功都不得自动重放 POST')
assert(
  store.tasks.some((item) => item.id === 'task-runtime'),
  '写入后应通过 GET 恢复任务事实状态'
)
assert(
  store.sources.some((item) => item.id === 'source-runtime'),
  '任务对账应刷新来源索引状态'
)

let conflictPostCount = 0
globalThis.fetch = async (_input, init = {}) => {
  if (init.method === 'POST') conflictPostCount += 1
  return jsonResponse({ detail: { code: 'rag_generation_conflict', message: 'stale' } }, 409)
}
await store.reindex('global')
assert(conflictPostCount === 1, '409 后不得自动重放重建请求')
assert(store.taskError.includes('代次已经变化'), '409 应提示刷新状态后重试')

let limitPostCount = 0
globalThis.fetch = async (_input, init = {}) => {
  if (init.method === 'POST') limitPostCount += 1
  return jsonResponse({ code: 'rag_scale_limit_exceeded' }, 413)
}
await store.reindex('global')
assert(limitPostCount === 1, '达到限额后不得自动重放重建请求')
assert(store.taskError.includes('50,000'), '限额错误必须显示冻结的中文恢复提示')

let modelPostCount = 0
globalThis.fetch = async (_input, init = {}) => {
  if (init.method === 'POST') modelPostCount += 1
  return jsonResponse({ code: 'rag_local_model_unavailable' }, 409)
}
await store.downloadLocalModel('unsupported-model', 'main')
assert(modelPostCount === 1, '本地模型下载失败不得自动重放')
assert(store.taskError.includes('没有已验证'), '本地模型不可用必须显示冻结中文提示')

const settingA = deferred()
const settingB = deferred()
globalThis.fetch = (input) =>
  String(input).includes('conversation-a') ? settingA.promise : settingB.promise
const savingA = store.saveConversationEnabled('conversation-a', true)
store.cancelConversationSetting()
const savingB = store.saveConversationEnabled('conversation-b', false)
settingB.resolve(
  jsonResponse({ conversationId: 'conversation-b', enabled: false, updatedAt: '2026-07-17' })
)
assert(await savingB, '新会话设置请求应可独立成功')
settingA.resolve(
  jsonResponse({ conversationId: 'conversation-a', enabled: true, updatedAt: '2026-07-17' })
)
assert(!(await savingA), '旧会话请求完成后必须静默丢弃')
assert(
  !store.isSavingConversationSetting && !store.conversationError,
  '旧 finally 不得污染新会话状态'
)

const pendingRagSetting = deferred()
globalThis.fetch = async () => pendingRagSetting.promise
const savingGateSetting = store.saveConversationEnabled('conversation-gate', true)
await flushAsync()
let gatedMessageMutations = 0
let gatedChatPosts = 0
function attemptGenerationEntry() {
  if (
    !canStartChatGeneration({
      isGenerating: false,
      isSavingToolSettings: false,
      isSavingConversationSetting: store.isSavingConversationSetting
    })
  )
    return
  gatedMessageMutations += 1
  gatedChatPosts += 1
}
attemptGenerationEntry()
attemptGenerationEntry()
attemptGenerationEntry()
assert(gatedMessageMutations === 0, 'RAG 设置保存期间三个生成入口均不得修改消息')
assert(gatedChatPosts === 0, 'RAG 设置保存期间三个生成入口均不得发送 chat POST')
pendingRagSetting.resolve(
  jsonResponse({ conversationId: 'conversation-gate', enabled: true, updatedAt: '2026-07-17' })
)
assert(await savingGateSetting, 'RAG 设置 PUT 完成后应解除生成门禁')
attemptGenerationEntry()
assert(gatedMessageMutations === 1 && gatedChatPosts === 1, 'PUT 完成后应允许生成入口继续')

const started = {
  kind: 'rag_retrieval_started',
  requestId: 'request-1',
  conversationId: 'conversation-1',
  scopes: ['workspace', 'global']
}
assert(store.consumeSseEvent(started, 'conversation-1', 'message-1'), '应消费 RAG started')
store.consumeSseEvent(started, 'conversation-1', 'message-1')
store.consumeSseEvent(
  {
    kind: 'rag_retrieval_completed',
    requestId: 'request-1',
    retrievalId: 'retrieval-1',
    used: true,
    citations: [citation()],
    candidateCount: 3,
    injectedChunkCount: 1,
    elapsedMs: 8
  },
  'conversation-1',
  'message-1'
)
store.consumeSseEvent(
  {
    kind: 'rag_retrieval_degraded',
    requestId: 'request-1',
    code: 'rag_service_unavailable',
    retryable: true
  },
  'conversation-1',
  'message-1'
)
assert(store.retrievalsByRequestId['request-1'].status === 'completed', '首个终态必须获胜')
assert(store.citationsByMessageId['message-1'].length === 1, 'completed 应关联消息引用')

store.consumeSseEvent(
  {
    kind: 'rag_retrieval_started',
    requestId: 'request-mismatched',
    conversationId: 'conversation-old',
    scopes: ['workspace']
  },
  'conversation-new',
  'message-new'
)
assert(!store.retrievalsByRequestId['request-mismatched'], '旧会话 started 不得串入新会话')

store.consumeSseEvent(
  {
    kind: 'rag_retrieval_started',
    requestId: 'request-owned',
    conversationId: 'conversation-old',
    scopes: ['global']
  },
  'conversation-old',
  'message-old'
)
store.consumeSseEvent(
  {
    kind: 'rag_retrieval_completed',
    requestId: 'request-owned',
    used: true,
    citations: [citation()]
  },
  'conversation-new',
  'message-new'
)
assert(
  store.retrievalsByRequestId['request-owned'].status === 'retrieving',
  '旧 requestId 的终态不得被新会话接管'
)

store.consumeSseEvent(
  {
    kind: 'rag_retrieval_completed',
    requestId: 'request-2',
    used: false,
    citations: [citation()]
  },
  'conversation-1',
  'message-2'
)
assert(store.citationsByMessageId['message-2'].length === 0, 'used=false 不得恢复引用')

const restored = store.restoreMessageCitations('message-history', [
  citation({
    displayName: '/Users/private/secret.txt',
    relativePath: '/Users/private/secret.txt',
    excerpt: '中'.repeat(260)
  })
])
assert(restored[0].relativePath === null, '绝对路径不得进入引用 UI 状态')
assert(restored[0].displayName === 'secret.txt', '引用文件名必须去除绝对路径')
assert(restored[0].excerpt.length === 240, '引用摘要必须限制为 240 字符')
const sanitizedExcerpt = store.restoreMessageCitations('message-sensitive', [
  citation({ excerpt: '路径 /Users/private/secret.txt api_key=sk-private-value' })
])[0].excerpt
assert(!sanitizedExcerpt.includes('/Users/private'), '引用摘要不得渲染绝对路径')
assert(!sanitizedExcerpt.includes('sk-private-value'), '引用摘要不得渲染常见密钥值')
const hostileCitation = store.restoreMessageCitations('message-hostile-paths', [
  citation({
    section: '背景 /Users/alice/private.md 与 /etc/passwd',
    excerpt:
      '来源 /Volumes/Data/archive.txt，Windows C:\\Users\\alice\\secret.txt，UNC \\\\server\\share\\private.txt，网络 //server/share/private.txt；保留 docs/说明.md 与第 2 页。'
  })
])[0]
const hostileLocation = formatRagCitationLocation(hostileCitation)
for (const secretPath of [
  '/Users/alice',
  '/etc/passwd',
  '/Volumes/Data',
  'C:\\Users',
  'server\\share'
]) {
  assert(
    !`${hostileLocation} ${hostileCitation.excerpt}`.includes(secretPath),
    `${secretPath} 不得进入引用 UI 文本`
  )
}
assert(!hostileCitation.excerpt.includes('//server/share'), '正斜杠 UNC 路径不得进入引用 UI 文本')
assert(hostileCitation.excerpt.includes('docs/说明.md'), '正常工作区相对路径不得被误删')
assert(hostileCitation.excerpt.includes('第 2 页'), '正常页码文本不得被误删')
assert(
  sanitizeCitationText('正常中文 docs/说明.md 第 3-4 行') === '正常中文 docs/说明.md 第 3-4 行',
  '安全中文、相对路径与行号必须保持原样'
)
const reviewerPathExamples = [
  'path=/Users/alice/secret.txt',
  '中文紧邻/Volumes/Data/secret.txt',
  'UNC=\\\\server\\share\\secret.txt'
]
for (const example of reviewerPathExamples) {
  const sanitized = sanitizeCitationText(example)
  assert(sanitized?.includes('[路径已隐藏]'), `${example} 必须识别并隐藏绝对路径`)
  assert(!sanitized?.includes('secret.txt'), `${example} 不得保留绝对路径正文`)
}
assert(
  sanitizeCitationText('相对路径 docs/说明.md') === '相对路径 docs/说明.md',
  '正常相对路径必须保留'
)
assert(
  sanitizeCitationText('第 8 页，第 10-12 行') === '第 8 页，第 10-12 行',
  '页码和行号不得误伤'
)
assert(
  formatRagCitationLocation(
    citation({ relativePath: 'docs/知识.md', lineStart: 2, lineEnd: 4 })
  ) === 'docs/知识.md · 第 2-4 行 · 背景',
  '文本引用应显示安全相对路径和行号'
)
assert(
  formatRagCitationLocation(
    citation({ relativePath: null, page: 3, lineStart: null, lineEnd: null, section: null })
  ) === '第 3 页',
  'PDF 引用应显示 1-based 页码'
)
assert(store.consumeNextRagMode() === undefined, '默认发送不得增加 ragMode')
store.setDisableNextRetrieval(true)
assert(store.consumeNextRagMode() === 'disabled', '本次不检索应只消费一次')
assert(store.consumeNextRagMode() === undefined, '一次性关闭不得影响后续发送')

let writeCount = 0
globalThis.fetch = async () => {
  writeCount += 1
  return jsonResponse(
    {
      code: 'upstream_bad_gateway',
      message: 'Connection refused at http://127.0.0.1:8001/internal/rag'
    },
    502
  )
}
await store.saveSettings({
  enabled: true,
  embeddingProvider: 'online',
  onlineBaseUrl: null,
  onlineModel: 'model',
  embeddingDimensions: 1024,
  localModelId: null,
  defaultConversationEnabled: true,
  topK: 20,
  scoreThreshold: 0.35,
  maxContextChars: 24000
})
assert(writeCount === 1, '写请求失败后不得自动重放')
assert(!store.settingsError.includes('502'), '不得向用户显示裸 502')
assert(store.settingsError.includes('集成未就绪'), '502 应映射为固定中文未就绪提示')
assert(!store.settingsError.includes('127.0.0.1'), '502 不得回显内部地址与端口')
assert(!store.settingsError.includes('Connection refused'), '502 不得回显英文诊断')
assert(store.integrationUnavailable, '通用 502 必须进入集成未就绪态')

globalThis.fetch = async () =>
  jsonResponse(
    {
      detail: {
        code: 'upstream_timeout',
        message: 'Timed out while calling http://127.0.0.1:8001/internal/rag/status'
      }
    },
    503
  )
await store.loadControlPlane()
assert(store.integrationUnavailable, '通用 503 必须进入集成未就绪态')
assert(store.loadError.includes('集成未就绪'), '通用 503 必须映射为固定中文未就绪提示')
assert(!store.loadError.includes('127.0.0.1'), '503 不得回显内部地址与端口')
assert(!store.loadError.includes('Timed out'), '503 不得回显英文诊断')
assert(store.settings?.onlineModel === 'saved-model', '503 不得用假数据覆盖现有只读状态')

console.log('rag store focused tests passed')
