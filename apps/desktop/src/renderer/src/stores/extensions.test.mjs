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

function readySnapshot(generation = 1, businessPhase = 'ready', updatedAt = generation) {
  const service = (id, phase = 'ready') => ({
    id,
    phase,
    managed: true,
    port: 0,
    restartAttempt: 0,
    startedAt: 1,
    readyAt: phase === 'ready' ? 2 : null,
    exitCode: null,
    errorCode: null,
    message: null
  })
  return {
    generation,
    overall: businessPhase === 'ready' ? 'ready' : 'recovering',
    businessApi: service('business_api', businessPhase),
    aiService: service('ai_service'),
    updatedAt
  }
}

function skill(id) {
  return {
    id,
    revision: 3,
    name: `Skill ${id}`,
    description: '安全描述',
    license: null,
    compatibility: null,
    metadata: {},
    allowedTools: ['read_file'],
    enabled: true,
    version: '1.0.0',
    contentSha256: 'a'.repeat(64),
    validationStatus: 'valid',
    validationErrors: [],
    resourceCount: 0,
    totalBytes: 20,
    createdAt: 1,
    updatedAt: 2,
    instructions: '执行安全操作。',
    resources: []
  }
}

function mcpServer(id) {
  return {
    id,
    name: `MCP ${id}`,
    slug: id,
    transport: 'stdio',
    enabled: false,
    stdio: {
      command: '/private/bin/mcp-server',
      args: ['--stdio'],
      env: {},
      secretEnvNames: ['TOKEN'],
      networkAccess: false
    },
    http: null,
    secretStates: [{ name: 'TOKEN', configured: true }],
    configRevision: 1,
    configSha256: 'b'.repeat(64),
    runtimeStatus: 'unknown',
    negotiatedProtocolVersion: null,
    toolCount: 0,
    resourceCount: 0,
    promptCount: 0,
    lastErrorCode: null,
    lastCheckedAt: null,
    createdAt: 1,
    updatedAt: 2
  }
}

setActivePinia(createPinia())
const { useServicesStore } = await import('./services.ts')
const {
  createSkillIdsRequest,
  createMcpUpdatePayload,
  requiresMcpApprovalConfirmation,
  sanitizeExtensionText,
  useExtensionsStore
} = await import('./extensions.ts')

const projectedStdioCandidate = {
  name: '已改名',
  slug: 'existing-server',
  transport: 'stdio',
  enabled: true,
  stdio: {
    command: 'mcp-server',
    args: [],
    env: { TOKEN_HINT: '********' },
    secretEnvNames: ['TOKEN'],
    networkAccess: false
  },
  http: null,
  secretValues: []
}
const nameOnlyStdio = createMcpUpdatePayload(projectedStdioCandidate, ['name'])
assert(nameOnlyStdio.payload?.name === '已改名', 'stdio 仅改名称必须发送 name')
assert(!('stdio' in nameOnlyStdio.payload), 'stdio 未修改时 PATCH 必须完全省略 stdio')
assert(!('secretValues' in nameOnlyStdio.payload), 'secret 未修改时不得发送 secretValues')
assert(!('clearSecretNames' in nameOnlyStdio.payload), 'secret 未修改时不得发送 clearSecretNames')

const projectedHttpCandidate = {
  ...projectedStdioCandidate,
  transport: 'streamable_http',
  stdio: null,
  http: {
    url: 'https://example.test',
    headers: { Authorization: '********' },
    secretHeaderNames: ['Authorization']
  }
}
const nameOnlyHttp = createMcpUpdatePayload(projectedHttpCandidate, ['name'])
assert(!('http' in nameOnlyHttp.payload), 'HTTP 未修改时 PATCH 必须完全省略 http')

const incompleteRuntimeUpdate = createMcpUpdatePayload(
  {
    ...projectedStdioCandidate,
    stdio: { ...projectedStdioCandidate.stdio, command: '/safe/new-server' }
  },
  ['command']
)
assert(!incompleteRuntimeUpdate.payload, '运行配置未完整重新填写时必须 fail closed')

const explicitStdioUpdate = createMcpUpdatePayload(
  {
    ...projectedStdioCandidate,
    stdio: {
      command: '/safe/new-server',
      args: ['--new'],
      env: { MODE: 'safe' },
      secretEnvNames: ['TOKEN'],
      networkAccess: false
    }
  },
  ['command', 'args', 'env']
)
assert(
  explicitStdioUpdate.payload?.stdio?.command === '/safe/new-server',
  '明确重填后才发送 command'
)
assert(explicitStdioUpdate.payload?.stdio?.args.join(',') === '--new', '明确重填后才发送 args')
assert(!JSON.stringify(explicitStdioUpdate.payload).includes('********'), 'PATCH 不得包含脱敏占位')

const explicitHttpUpdate = createMcpUpdatePayload(
  {
    ...projectedHttpCandidate,
    http: {
      url: 'https://new.example.test/mcp',
      headers: { Accept: 'application/json' },
      secretHeaderNames: ['Authorization']
    }
  },
  ['url', 'headers']
)
assert(
  explicitHttpUpdate.payload?.http?.headers.Accept === 'application/json',
  '明确重填后才发送 headers'
)
assert(
  !JSON.stringify(explicitHttpUpdate.payload).includes('********'),
  'HTTP PATCH 不得包含星号占位'
)

const explicitSecretUpdate = createMcpUpdatePayload(
  { ...projectedStdioCandidate, secretValues: [{ name: 'TOKEN', value: 'replacement' }] },
  ['secretValues']
)
assert(
  explicitSecretUpdate.payload?.secretValues?.[0].value === 'replacement',
  '明确替换才发送 secretValues'
)
const explicitSecretClear = createMcpUpdatePayload(
  projectedStdioCandidate,
  ['clearSecretNames'],
  ['TOKEN']
)
assert(
  explicitSecretClear.payload?.clearSecretNames?.[0] === 'TOKEN',
  '明确清除才发送 clearSecretNames'
)
const servicesStore = useServicesStore()
const store = useExtensionsStore()

let requestCount = 0
globalThis.fetch = async () => {
  requestCount += 1
  return jsonResponse({ items: [], nextCursor: null })
}
await store.activateGlobalRegistry()
assert(requestCount === 0, 'Business 未 ready 时不得发送扩展请求')
assert(store.loadError.includes('启动'), '服务门禁必须显示简体中文启动状态')

globalThis.fetch = async (input) => {
  const url = new URL(String(input))
  if (url.pathname.endsWith('/skills')) {
    return jsonResponse({ items: [skill('skill-1')], nextCursor: 'opaque+/skills==' })
  }
  return jsonResponse({ items: [mcpServer('server-1')], nextCursor: 'opaque+/mcp==' })
}
servicesStore.applySnapshot(readySnapshot())
await store.syncServiceState(true, servicesStore.readyCycle, 1)
assert(store.skills.length === 1 && store.mcpServers.length === 1, '应消费真实 Skills/MCP 列表')
assert(store.skillNextCursor === 'opaque+/skills==', 'Skill cursor 必须保持不透明')
assert(store.mcpNextCursor === 'opaque+/mcp==', 'MCP cursor 必须保持不透明')

let receivedSkillCursor = null
globalThis.fetch = async (input) => {
  const url = new URL(String(input))
  receivedSkillCursor = url.searchParams.get('cursor')
  return jsonResponse({ items: [skill('skill-2')], nextCursor: null })
}
await store.loadMoreSkills()
assert(receivedSkillCursor === 'opaque+/skills==', 'Skill cursor 必须原样回传')
assert(store.skills.length === 2, 'Skill 增量分页不得覆盖已有项')

let globalReloadCount = 0
globalThis.fetch = async () => {
  globalReloadCount += 1
  return jsonResponse({ items: [], nextCursor: null })
}
await store.activateGlobalRegistry()
assert(globalReloadCount === 0, '全局注册表已加载后不得因 workspace 切换重复请求')

const staleSkills = deferred()
const staleMcp = deferred()
let globalLoadPhase = 'stale'
globalThis.fetch = async (input) => {
  const url = new URL(String(input))
  if (globalLoadPhase === 'stale') {
    return url.pathname.endsWith('/skills') ? staleSkills.promise : staleMcp.promise
  }
  return url.pathname.endsWith('/skills')
    ? jsonResponse({ items: [skill('skill-b')], nextCursor: null })
    : jsonResponse({ items: [mcpServer('server-b')], nextCursor: null })
}
const staleLoad = store.activateGlobalRegistry(true)
globalLoadPhase = 'current'
await store.activateGlobalRegistry(true)
staleSkills.resolve(jsonResponse({ items: [skill('skill-a')], nextCursor: null }))
staleMcp.resolve(jsonResponse({ items: [mcpServer('server-a')], nextCursor: null }))
await staleLoad
assert(store.skills[0]?.id === 'skill-b', '旧 generation 的 Skill 响应必须静默丢弃')
assert(store.mcpServers[0]?.id === 'server-b', '旧 generation 的 MCP 响应必须静默丢弃')

globalThis.fetch = async () =>
  jsonResponse({
    conversationId: 'conversation-1',
    disabledSkillIds: [],
    disabledMcpServerIds: [],
    revision: 1,
    updatedAt: 1
  })
await store.activateConversationOverrides('conversation-1')
assert(store.overridesKnown, '会话扩展例外必须由 GET 重建')

const pendingOverridePut = deferred()
let overridePutBody = null
globalThis.fetch = async (_input, init = {}) => {
  overridePutBody = JSON.parse(String(init.body))
  return pendingOverridePut.promise
}
const pendingOverrideSave = store.toggleSkillDisabled('skill-b')
assert(store.isSavingOverrides, '会话扩展 PUT 期间必须显示保存状态')
assert(store.disabledSkillIds.length === 0, 'PUT 成功前不得乐观更新禁用列表')
pendingOverridePut.resolve(
  jsonResponse({
    conversationId: 'conversation-1',
    disabledSkillIds: ['skill-b'],
    disabledMcpServerIds: [],
    revision: 2,
    updatedAt: 2
  })
)
assert(await pendingOverrideSave, '会话扩展 PUT 成功后应更新本地状态')
assert(overridePutBody.expectedRevision === 1, '会话扩展 PUT 必须携带 expectedRevision')
assert(store.disabledSkillIds.join(',') === 'skill-b', 'PUT 成功后才应用禁用 Skill')

let conflictPutCount = 0
let conflictGetCount = 0
globalThis.fetch = async (_input, init = {}) => {
  if (init.method === 'PUT') {
    conflictPutCount += 1
    return jsonResponse(
      { detail: { code: 'extension_overrides_revision_conflict', message: 'stale internal' } },
      409
    )
  }
  conflictGetCount += 1
  return jsonResponse({
    conversationId: 'conversation-1',
    disabledSkillIds: [],
    disabledMcpServerIds: [],
    revision: 3,
    updatedAt: 3
  })
}
assert(!(await store.toggleSkillDisabled('skill-b')), '409 不得伪造成保存成功')
assert(conflictPutCount === 1, '会话扩展写失败不得自动重放 PUT')
assert(conflictGetCount === 1, 'revision 冲突必须只用 GET 重建最新状态')
assert(store.disabledSkillIds.length === 0 && store.overridesRevision === 3, '409 后采用服务端状态')

const staleConversationA = deferred()
globalThis.fetch = async (input) => {
  const url = new URL(String(input))
  if (url.pathname.includes('conversation-a')) return staleConversationA.promise
  return jsonResponse({
    conversationId: 'conversation-b',
    disabledSkillIds: ['skill-b'],
    disabledMcpServerIds: ['server-b'],
    revision: 4,
    updatedAt: 4
  })
}
const staleOverrideLoad = store.activateConversationOverrides('conversation-a')
await store.activateConversationOverrides('conversation-b')
staleConversationA.resolve(
  jsonResponse({
    conversationId: 'conversation-a',
    disabledSkillIds: [],
    disabledMcpServerIds: [],
    revision: 9,
    updatedAt: 9
  })
)
await staleOverrideLoad
assert(store.activeConversationId === 'conversation-b', '旧会话 override 响应不得切回旧上下文')
assert(store.disabledSkillIds.join(',') === 'skill-b', '旧会话 override 不得污染当前禁用列表')

globalThis.fetch = async () =>
  jsonResponse({
    conversationId: 'conversation-1',
    disabledSkillIds: [],
    disabledMcpServerIds: [],
    revision: 5,
    updatedAt: 5
  })
await store.activateConversationOverrides('conversation-1')

let generationRegistryReads = 0
let generationOverrideReads = 0
globalThis.fetch = async (input) => {
  const url = new URL(String(input))
  if (url.pathname.endsWith('/extension-overrides')) {
    generationOverrideReads += 1
    return jsonResponse({
      conversationId: 'conversation-1',
      disabledSkillIds: [],
      disabledMcpServerIds: [],
      revision: 6,
      updatedAt: 6
    })
  }
  generationRegistryReads += 1
  return url.pathname.endsWith('/skills')
    ? jsonResponse({ items: [skill('skill-b')], nextCursor: null })
    : jsonResponse({ items: [mcpServer('server-b')], nextCursor: null })
}
servicesStore.applySnapshot(readySnapshot(2, 'ready', 2))
await store.syncServiceState(true, servicesStore.readyCycle, 2)
assert(generationRegistryReads === 2, 'ready→ready generation 变化必须重建全局列表')
assert(generationOverrideReads === 1, 'ready→ready generation 变化必须重建当前会话例外')
assert(store.overridesRevision === 6, '新服务 generation 的 override GET 必须成为当前真值')

servicesStore.applySnapshot(readySnapshot(2, 'starting', 3))
await store.syncServiceState(false, servicesStore.readyCycle, 2)
assert(store.skills.length === 0 && store.mcpServers.length === 0, '服务失效必须清空 registry 真值')
assert(!store.overridesKnown, '服务失效必须使当前会话 override 进入未知状态')

let recoveryRegistryReads = 0
let recoveryOverrideReads = 0
globalThis.fetch = async (input) => {
  const url = new URL(String(input))
  if (url.pathname.endsWith('/extension-overrides')) {
    recoveryOverrideReads += 1
    return jsonResponse({
      conversationId: 'conversation-1',
      disabledSkillIds: [],
      disabledMcpServerIds: [],
      revision: 7,
      updatedAt: 7
    })
  }
  recoveryRegistryReads += 1
  return url.pathname.endsWith('/skills')
    ? jsonResponse({ items: [skill('skill-b')], nextCursor: null })
    : jsonResponse({ items: [mcpServer('server-b')], nextCursor: null })
}
servicesStore.applySnapshot(readySnapshot(2, 'ready', 4))
await store.syncServiceState(true, servicesStore.readyCycle, 2)
assert(recoveryRegistryReads === 2, 'false→true 恢复必须重新 GET 全局列表')
assert(recoveryOverrideReads === 1, 'false→true 恢复必须重新 GET 当前会话例外')
assert(store.skills[0]?.id === 'skill-b' && store.overridesRevision === 7, '恢复后采用新 GET 真值')

const delayedSkillList = deferred()
let delayedSkillPostCount = 0
globalThis.fetch = async (input, init = {}) => {
  const url = new URL(String(input))
  if (url.pathname === '/api/v1/skills' && init.method === 'POST') {
    delayedSkillPostCount += 1
    return jsonResponse(skill('skill-created'), 201)
  }
  if (url.pathname === '/api/v1/skills' && !init.method) return delayedSkillList.promise
  if (url.pathname.endsWith('/resources')) return jsonResponse({ items: [], nextCursor: null })
  if (url.pathname === '/api/v1/skills/skill-created') return jsonResponse(skill('skill-created'))
  return jsonResponse({ items: [mcpServer('server-b')], nextCursor: null })
}
const delayedRegistryLoad = store.activateGlobalRegistry(true)
const createdDuringRead = await store.createSkill({
  name: '并发创建',
  description: '',
  instructions: '保持新写入。',
  license: null,
  compatibility: null,
  metadata: {},
  allowedTools: [],
  enabled: true
})
delayedSkillList.resolve(jsonResponse({ items: [skill('skill-stale')], nextCursor: null }))
await delayedRegistryLoad
assert(createdDuringRead?.id === 'skill-created', '并发 POST 应成功返回新 Skill')
assert(delayedSkillPostCount === 1, '写请求不得因并发 GET 自动重放')
assert(
  store.skills.some((item) => item.id === 'skill-created'),
  '成功 POST 真值必须保留'
)
assert(!store.skills.some((item) => item.id === 'skill-stale'), '迟到 GET 不得覆盖成功 POST')

globalThis.fetch = async (input) => {
  const url = new URL(String(input))
  return url.pathname.endsWith('/skills')
    ? jsonResponse({ items: [skill('skill-b')], nextCursor: null })
    : jsonResponse({ items: [mcpServer('server-b')], nextCursor: null })
}
await store.activateGlobalRegistry(true)

globalThis.fetch = async (input) => {
  const url = new URL(String(input))
  if (url.pathname.endsWith('/resources')) {
    return jsonResponse({
      items: [
        { relativePath: 'docs/说明.md', mediaType: 'text/markdown', size: 16, binary: false }
      ],
      nextCursor: 'opaque-resource=='
    })
  }
  return jsonResponse(skill('skill-b'))
}
await store.selectSkill('skill-b')
assert(store.selectedSkillDetail?.revision === 3, 'Skill 详情必须保留公开 revision')
assert(store.selectedSkillResources.length === 1, 'Skill 资源必须从 public resources API 重建')

let resourceCursor = null
globalThis.fetch = async (input) => {
  const url = new URL(String(input))
  resourceCursor = url.searchParams.get('cursor')
  return jsonResponse({
    items: [{ relativePath: 'docs/more.md', mediaType: 'text/markdown', size: 8, binary: false }],
    nextCursor: null
  })
}
await store.loadMoreSkillResources()
assert(resourceCursor === 'opaque-resource==', 'Skill resource cursor 必须原样回传')
assert(store.selectedSkillResources.length === 2, 'Skill resource 分页必须增量合并')

store.toggleConversationSkill('conversation-1', 'skill-b')
assert(
  store.selectedSkillIds('conversation-1').join(',') === 'skill-b',
  'Skill picker 应保存当前会话的显式内存选择'
)
assert(
  JSON.stringify(createSkillIdsRequest([])) === JSON.stringify({ skillIds: [] }),
  '自动发现模式必须显式发送空 skillIds'
)
assert(
  createSkillIdsRequest(['skill-b', 'skill-b']).skillIds.join(',') === 'skill-b',
  '显式 Skill picker 请求应去重并发送 skillIds'
)

let writeCount = 0
let revisionBody = null
globalThis.fetch = async (_input, init = {}) => {
  writeCount += 1
  revisionBody = JSON.parse(String(init.body))
  return jsonResponse(
    { detail: { code: 'skill_revision_conflict', message: 'stale internal' } },
    409
  )
}
await store.updateSkill('skill-b', { description: '用户草稿' })
assert(writeCount === 1, '409 写请求不得自动重放')
assert(revisionBody.expectedRevision === 3, 'Skill PATCH 必须携带最近一次 GET 的 expectedRevision')
assert(
  store.skillError.includes('重新加载') && store.skillError.includes('另存为'),
  '409 应提供冲突恢复路径'
)

globalThis.fetch = async () =>
  jsonResponse({ detail: { message: 'Connection refused http://127.0.0.1:8001' } }, 503)
await store.activateGlobalRegistry(true)
assert(store.integrationUnavailable, '503 必须进入集成未就绪态')
assert(store.loadError.includes('集成未就绪'), '503 必须显示固定中文提示')
assert(!store.loadError.includes('127.0.0.1'), '503 不得回显内部地址')
assert(store.skills.length === 0 && store.mcpServers.length === 0, '接口未就绪时不得注入假数据')
assert(
  store.selectedSkillIds('conversation-1').length === 0,
  '不可用或旧全局 Skill 不得进入聊天请求'
)

const secretValue = 'secret-never-store'
globalThis.fetch = async (_input, init = {}) => {
  if (init.method !== 'POST') return jsonResponse(mcpServer('server-secret'))
  const body = JSON.parse(String(init.body))
  assert(body.secretValues[0].value === secretValue, 'secret 只允许进入单次写请求')
  assert(!('workspacePath' in body), 'MCP public request body 不得提交 workspacePath')
  assert(!('secret' in body), 'MCP public request body 不得发明 raw secret 字段')
  return jsonResponse(mcpServer('server-secret'), 201)
}
await store.createMcpServer({
  name: 'Secret MCP',
  slug: 'secret-mcp',
  transport: 'stdio',
  enabled: false,
  stdio: {
    command: '/private/bin/server',
    args: [],
    env: {},
    secretEnvNames: ['TOKEN'],
    networkAccess: false
  },
  http: null,
  secretValues: [{ name: 'TOKEN', value: secretValue }]
})
assert(!JSON.stringify(store.$state).includes(secretValue), 'secret value 不得进入 Pinia 状态')
assert(store.mcpServers[0].runtimeStatus === 'unknown', '前端不得伪造 connected 状态')

let mcpRuntimeBody = null
globalThis.fetch = async (_input, init = {}) => {
  mcpRuntimeBody = JSON.parse(String(init.body))
  return jsonResponse(
    {
      serverId: 'server-secret',
      runtimeStatus: 'connected',
      negotiatedProtocolVersion: '2025-06-18',
      toolCount: 2,
      resourceCount: 1,
      promptCount: 0,
      errorCode: null
    },
    202
  )
}
await store.testMcpServer('server-secret', 'workspace-runtime')
assert(
  JSON.stringify(mcpRuntimeBody) === JSON.stringify({ workspaceId: 'workspace-runtime' }),
  'stdio test 只发送当前 workspace 作为运行上下文'
)
assert(store.mcpServers[0].runtimeStatus === 'connected', '仅真实 probe 响应可更新连接状态')
assert(store.mcpServers[0].toolCount === 2, 'probe 能力数量应合并到内存状态')

let capabilityCursor = null
let capabilityWorkspaceId = null
globalThis.fetch = async (input) => {
  const url = new URL(String(input))
  capabilityCursor = url.searchParams.get('cursor')
  capabilityWorkspaceId = url.searchParams.get('workspaceId')
  return jsonResponse({
    items: [
      {
        id: capabilityCursor ? 'tool-2' : 'tool-1',
        name: capabilityCursor ? '第二工具' : '第一工具',
        description: '安全摘要',
        type: 'tool',
        inputSchema: { type: 'object' }
      }
    ],
    nextCursor: capabilityCursor ? null : 'opaque-capability=='
  })
}
await store.loadMcpCapabilities('server-secret', 'tool', 'workspace-runtime')
await store.loadMoreMcpCapabilities('server-secret', 'tool', 'workspace-runtime')
assert(capabilityCursor === 'opaque-capability==', 'MCP capability cursor 必须原样回传')
assert(capabilityWorkspaceId === 'workspace-runtime', '能力分页必须保留 stdio 运行上下文')
assert(store.mcpCapabilities['server-secret'].tool.length === 2, 'MCP 能力分页必须增量合并')

let mcpWriteAttempts = 0
globalThis.fetch = async () => {
  mcpWriteAttempts += 1
  return jsonResponse(
    { detail: { code: 'mcp_secret_missing', message: 'TOKEN missing at /Users/private' } },
    422
  )
}
await store.updateMcpServer('server-secret', { enabled: true })
assert(mcpWriteAttempts === 1, 'MCP 422 写请求不得自动重放')
assert(store.mcpError.includes('缺少必需密钥'), 'MCP 422 必须显示固定中文恢复提示')
assert(!store.mcpError.includes('/Users'), 'MCP 错误不得回显绝对路径')

mcpWriteAttempts = 0
globalThis.fetch = async () => {
  mcpWriteAttempts += 1
  return jsonResponse(
    { detail: { code: 'mcp_schema_changed', message: 'stale private projection' } },
    409
  )
}
await store.updateMcpServer('server-secret', { name: '冲突名称' })
assert(mcpWriteAttempts === 1, 'MCP 409 保存失败不得自动重放')
assert(store.mcpError.includes('重新审批'), 'MCP 409 必须显示固定中文恢复提示')

mcpWriteAttempts = 0
globalThis.fetch = async () => {
  mcpWriteAttempts += 1
  return jsonResponse(
    { detail: { code: 'mcp_runtime_unavailable', message: 'http://127.0.0.1:8001 down' } },
    503
  )
}
await store.testMcpServer('server-secret')
assert(mcpWriteAttempts === 1, 'MCP 503 写请求不得自动重放')
assert(store.mcpError.includes('集成未就绪'), 'MCP 503 必须显示固定中文提示')
assert(!store.mcpError.includes('127.0.0.1'), 'MCP 503 不得回显内部地址')

const activated = {
  kind: 'skill_activated',
  runId: 'run-1',
  skillId: 'skill-b',
  name: 'feedback-synthesis',
  source: 'auto'
}
assert(store.consumeSseEvent(activated, 'conversation-1'), '应消费 skill_activated')
store.consumeSseEvent(activated, 'conversation-1')
assert(store.activitiesByConversation['conversation-1'].length === 1, '重复 Skill SSE 不得重复活动')

store.consumeSseEvent(
  {
    kind: 'extension_install_started',
    runId: 'run-1',
    toolCallId: 'install-skill-1',
    extensionType: 'skill',
    message: '正在校验并导入 Skill。'
  },
  'conversation-1'
)
store.consumeSseEvent(
  {
    kind: 'extension_install_succeeded',
    runId: 'run-1',
    toolCallId: 'install-skill-1',
    extensionType: 'skill',
    skill: {
      id: 'skill-agent',
      revision: 1,
      name: 'Agent Skill',
      description: '由 Agent 安装',
      enabled: true,
      allowedTools: ['read_file'],
      contentSha256: 'sha256',
      validationStatus: 'valid',
      validationErrors: [],
      resourceCount: 0,
      totalBytes: 100,
      createdAt: 1,
      updatedAt: 1
    },
    message: 'Skill 已安装到全局扩展库。'
  },
  'conversation-1'
)
assert(
  store.skills.some((item) => item.id === 'skill-agent'),
  'Skill 安装成功 SSE 必须更新全局 Skill 列表'
)
assert(
  store.activitiesByConversation['conversation-1'].find(
    (item) => item.id === 'run-1:extension-install:install-skill-1'
  )?.status === 'completed',
  'Skill 安装活动必须从 running 合并更新为 completed'
)

store.consumeSseEvent(
  {
    kind: 'extension_install_succeeded',
    runId: 'run-1',
    toolCallId: 'install-mcp-1',
    extensionType: 'mcp',
    mcpServer: {
      id: 'server-agent',
      name: 'Agent MCP',
      slug: 'agent-mcp',
      transport: 'stdio',
      enabled: false,
      stdio: {
        command: '/usr/bin/env',
        args: [],
        env: {},
        secretEnvNames: [],
        networkAccess: false
      },
      http: null,
      secretStates: [],
      configRevision: 1,
      configSha256: 'sha256',
      runtimeStatus: 'unknown',
      negotiatedProtocolVersion: null,
      toolCount: 0,
      resourceCount: 0,
      promptCount: 0,
      lastErrorCode: null,
      lastCheckedAt: null,
      createdAt: 1,
      updatedAt: 1
    },
    message: 'MCP 服务已注册为停用状态，请确认配置后手动启用。'
  },
  'conversation-1'
)
assert(
  store.mcpServers.some((item) => item.id === 'server-agent' && item.enabled === false),
  'MCP 注册成功 SSE 必须写入全局 MCP 列表且保持停用'
)

store.consumeSseEvent(
  {
    kind: 'tool_call_started',
    runId: 'run-1',
    toolCallId: 'tool-call-1',
    provider: 'mcp',
    mcpServerId: 'server-secret',
    mcpServerName: 'Server https://example.test/path?token=secret',
    mcpOriginalToolName: 'lookup /Users/alice/private.txt',
    args: { token: 'raw-argument-secret' }
  },
  'conversation-1'
)
store.consumeSseEvent(
  {
    kind: 'tool_call_done',
    runId: 'run-1',
    toolCallId: 'tool-call-1',
    provider: 'mcp',
    mcpServerName: 'Server https://example.test/path?token=secret',
    mcpOriginalToolName: 'lookup',
    result: { ok: true, value: 'raw-result-secret' }
  },
  'conversation-1'
)
assert(
  store.activitiesByConversation['conversation-1'].find((item) => item.kind === 'mcp_tool')
    ?.status === 'completed',
  'MCP started/done 应合并为同一活动并进入完成态'
)
const safeActivityState = JSON.stringify(store.activitiesByConversation['conversation-1'])
assert(!safeActivityState.includes('raw-argument-secret'), 'MCP 活动不得保存 raw args')
assert(!safeActivityState.includes('raw-result-secret'), 'MCP 活动不得保存 raw result')
assert(!safeActivityState.includes('/Users/alice'), 'MCP 活动不得显示绝对路径')
assert(!safeActivityState.includes('token=secret'), 'MCP 活动不得显示 URL query')

assert(requiresMcpApprovalConfirmation('mcp', 'yolo'), 'YOLO 下的 MCP 审批必须进入二次确认')
assert(!requiresMcpApprovalConfirmation('mcp', 'ask'), '询问模式已有正常审批，不得误加第二层确认')
assert(!requiresMcpApprovalConfirmation('builtin', 'yolo'), '内置工具不得误进 MCP 二次确认')
assert(
  !sanitizeExtensionText('path=/Volumes/Data/private.txt token=secret', 'MCP').includes('/Volumes'),
  'MCP 安全摘要必须清理绝对路径'
)
assert(
  !sanitizeExtensionText('https://example.test/path?token=secret', 'MCP').includes('token=secret'),
  'MCP 安全摘要必须清理 URL query'
)
const approvalConsumed = store.consumeSseEvent(
  {
    kind: 'approval_requested',
    runId: 'run-1',
    approvalId: 'approval-1',
    provider: 'mcp',
    mcpServerName: 'Safe Server',
    mcpOriginalToolName: 'destructive-write',
    args: { value: 'approval-raw-secret' }
  },
  'conversation-1'
)
assert(!approvalConsumed, 'MCP approval 活动消费后仍必须交给 chat approval 状态机')
assert(
  !JSON.stringify(store.activitiesByConversation['conversation-1']).includes('approval-raw-secret'),
  'MCP approval 活动不得保存 raw args'
)
store.resolveMcpApprovalActivity('conversation-1', 'run-1', 'approval-1', false)
assert(
  store.activitiesByConversation['conversation-1'].find((item) => item.kind === 'mcp_approval')
    ?.status === 'failed',
  '审批拒绝必须更新 MCP 活动状态'
)

store.consumeSseEvent(
  {
    kind: 'mcp_server_degraded',
    runId: 'run-1',
    serverId: 'server-secret',
    serverName: 'Safe Server',
    code: 'mcp_timeout',
    retryable: true
  },
  'conversation-1'
)
assert(
  store.activitiesByConversation['conversation-1'].some(
    (item) => item.kind === 'mcp_degraded' && item.detail.includes('其他工具仍可继续')
  ),
  'MCP degraded 应使用安全中文摘要且不阻断其他工具'
)
assert(store.mcpServers[0].runtimeStatus === 'degraded', 'MCP degraded SSE 必须更新运行态投影')

let refreshPostCount = 0
globalThis.fetch = async (_input, init = {}) => {
  if (init.method && init.method !== 'GET') refreshPostCount += 1
  return jsonResponse({ items: [], nextCursor: null })
}
await store.refreshGlobalRegistry()
assert(refreshPostCount === 0, '刷新与恢复只能重建 GET，不得自动重放写请求')

setActivePinia(createPinia())
const freshServices = useServicesStore()
const freshStore = useExtensionsStore()
let freshGetCount = 0
globalThis.fetch = async (input, init = {}) => {
  const url = new URL(String(input))
  if (init.method === 'PATCH') {
    freshGetCount += 1
    return jsonResponse(
      { detail: { code: 'skill_revision_conflict', message: 'late write conflict' } },
      409
    )
  }
  freshGetCount += 1
  if (url.pathname === '/api/v1/skills') {
    return jsonResponse({ items: [skill('skill-global')], nextCursor: null })
  }
  if (url.pathname === '/api/v1/mcp-servers') {
    return jsonResponse({ items: [mcpServer('server-global')], nextCursor: null })
  }
  if (url.pathname.endsWith('/extension-overrides')) {
    return url.pathname.includes('conversation-new')
      ? jsonResponse({
          conversationId: 'conversation-new',
          disabledSkillIds: [],
          disabledMcpServerIds: [],
          revision: 1,
          updatedAt: 10
        })
      : jsonResponse({
          conversationId: 'conversation-reload',
          disabledSkillIds: ['skill-global'],
          disabledMcpServerIds: ['server-global'],
          revision: 8,
          updatedAt: 8
        })
  }
  return jsonResponse(skill('skill-global'))
}
freshServices.applySnapshot(readySnapshot(20, 'ready', 20))
await freshStore.syncServiceState(true, freshServices.readyCycle, 20)
await freshStore.activateConversationOverrides('conversation-reload', true, true)
assert(
  freshStore.skills[0]?.id === 'skill-global' && freshStore.mcpServers[0]?.id === 'server-global',
  '页面刷新后必须由 global GET 重建 Skills/MCP 列表'
)
assert(
  freshStore.disabledSkillIds.join(',') === 'skill-global' &&
    freshStore.disabledMcpServerIds.join(',') === 'server-global' &&
    freshStore.overridesRevision === 8,
  '页面刷新后必须由 conversation override GET 恢复会话临时关闭'
)
freshStore.toggleConversationSkill('conversation-reload', 'skill-global')
assert(
  freshStore.selectedSkillIds('conversation-reload').length === 0,
  '显式 skillIds 不能绕过当前会话 disabled Skill'
)
const failedGlobalWrite = await freshStore.updateSkill('skill-global', { enabled: false })
assert(!failedGlobalWrite, '全局 Skill 409 写失败不得伪成功')
assert(freshStore.skills[0]?.enabled, '全局写失败不得改变已确认 enabled 状态')
assert(freshGetCount >= 4, '刷新恢复测试必须命中真实 GET 与单次失败写请求')

await freshStore.activateConversationOverrides('conversation-new', true, true)
assert(freshStore.disabledSkillIds.length === 0, '新会话默认没有 disabled Skill 例外')
freshStore.toggleConversationSkill('conversation-new', 'skill-global')
assert(
  freshStore.selectedSkillIds('conversation-new').join(',') === 'skill-global',
  '新会话/branch 默认全部全局 enabled Skill 可显式选择'
)

console.log('extensions store focused tests passed')
