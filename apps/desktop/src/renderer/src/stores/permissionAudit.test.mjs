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

function rule(id, conversationId, toolName = 'read_file') {
  return {
    id,
    conversationId,
    workspaceId: null,
    scope: 'conversation',
    toolName,
    subject: 'src',
    matchType: 'literal',
    decision: 'allow',
    createdFrom: 'user',
    createdAt: 1,
    updatedAt: 1
  }
}

function auditEvent(id, toolName, relativePath = 'src/main.ts') {
  return {
    id,
    recordType: 'tool_execution',
    event: 'done',
    runId: null,
    conversationId: 'conversation-b',
    workspaceId: null,
    approvalId: null,
    relativePath,
    toolName,
    decision: 'allow',
    decisionScope: null,
    mode: 'ask',
    status: 'succeeded',
    errorCode: null,
    byteCount: 12,
    contentSha256: 'a'.repeat(64),
    createdAt: 1
  }
}

setActivePinia(createPinia())
const { useServicesStore } = await import('./services.ts')
const { usePermissionAuditStore } = await import('./permissionAudit.ts')
const servicesStore = useServicesStore()
const store = usePermissionAuditStore()
let requests = []

globalThis.fetch = async (input, init) => {
  requests.push([input, init])
  return jsonResponse({})
}

store.activate('conversation-a', null)
await store.loadRules()
assert(requests.length === 0, 'Business 未 ready 时不得发送请求')
assert(store.rulesError.includes('集成未就绪'), 'Business 门禁应显示中文集成提示')

servicesStore.applySnapshot(readySnapshot())
const requestA = deferred()
const requestB = deferred()
globalThis.fetch = (input) => {
  requests.push([input])
  return String(input).includes('conversation-a') ? requestA.promise : requestB.promise
}

const loadingA = store.loadRules()
store.activate('conversation-b', null)
const loadingB = store.loadRules()
requestB.resolve(jsonResponse({ rules: [rule('rule-b', 'conversation-b')] }))
await loadingB
requestA.resolve(jsonResponse({ rules: [rule('rule-a', 'conversation-a')] }))
await loadingA
assert(store.rules.length === 1 && store.rules[0].id === 'rule-b', '旧会话规则不得串入')

const oldAudit = deferred()
const newAudit = deferred()
let auditRequestIndex = 0
globalThis.fetch = (input) => {
  requests.push([input])
  auditRequestIndex += 1
  return auditRequestIndex === 1 ? oldAudit.promise : newAudit.promise
}
const filters = {
  conversationId: 'conversation-b',
  toolName: 'old_tool',
  relativePath: '',
  status: null,
  mode: null,
  createdFrom: null,
  createdTo: null
}
const loadingOldAudit = store.refreshAudit(filters)
const loadingNewAudit = store.refreshAudit({ ...filters, toolName: 'new_tool' })
newAudit.resolve(
  jsonResponse({ items: [auditEvent('audit-new', 'new_tool')], nextCursor: 'opaque+/cursor==' })
)
await loadingNewAudit
oldAudit.resolve(jsonResponse({ items: [auditEvent('audit-old', 'old_tool')], nextCursor: null }))
await loadingOldAudit
assert(
  store.auditEvents.length === 1 && store.auditEvents[0].id === 'audit-new',
  '旧筛选响应不得覆盖新结果'
)

let receivedCursor = null
globalThis.fetch = async (input) => {
  const url = new URL(String(input))
  receivedCursor = url.searchParams.get('cursor')
  return jsonResponse({
    items: [auditEvent('audit-new', 'new_tool'), auditEvent('audit-next', 'new_tool', '/private')],
    nextCursor: null
  })
}
await store.loadMoreAudit()
assert(receivedCursor === 'opaque+/cursor==', 'cursor 必须原样回传')
assert(store.auditEvents.length === 2, '增量页应按 id 去重')
assert(store.auditEvents[1].relativePath === null, '绝对路径不得进入审计状态')

globalThis.fetch = async () =>
  jsonResponse({ items: [auditEvent('audit-stable', 'new_tool')], nextCursor: 'expired-cursor' })
await store.refreshAudit({ ...filters, toolName: 'new_tool' })
let invalidCursorRequests = 0
globalThis.fetch = async () => {
  invalidCursorRequests += 1
  return jsonResponse({ code: 'invalid_tool_audit_cursor' }, 400)
}
await store.loadMoreAudit()
assert(invalidCursorRequests === 1, '失效 cursor 不得自动重试')
assert(!store.hasMoreAudit, '失效 cursor 应清空并引导重载第一页')
assert(store.auditEvents[0].id === 'audit-stable', '失效 cursor 不得清空当前列表')

let postCount = 0
let refreshCount = 0
globalThis.fetch = async (_input, init = {}) => {
  if (init.method === 'POST') {
    postCount += 1
    return jsonResponse({ code: 'tool_permission_rule_exists' }, 409)
  }
  refreshCount += 1
  return jsonResponse({ rules: [rule('existing-rule', 'conversation-b')] })
}
const created = await store.createRule({
  scope: 'conversation',
  toolName: 'read_file',
  subject: 'src',
  matchType: 'literal',
  decision: 'allow'
})
assert(!created, '409 不得伪装创建成功')
assert(postCount === 1 && refreshCount === 1, '409 只能刷新 GET，不得重放 POST')
assert(store.highlightedRuleId === 'existing-rule', '409 刷新后应定位已有规则')

globalThis.fetch = async (_input, init = {}) => {
  if (init.method === 'POST') postCount += 1
  throw new Error('network')
}
await store.createRule({
  scope: 'conversation',
  toolName: 'write_file',
  subject: 'src/output.txt',
  matchType: 'literal',
  decision: 'ask'
})
assert(postCount === 2, '写请求失败后不得自动重放')
