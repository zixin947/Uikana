import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
// @ts-expect-error 聚焦测试由 Node 直接加载真实 store，需要显式扩展名；Vite 可正常解析。
import { useServicesStore } from './services.ts'

export type PermissionRuleScope = 'conversation' | 'workspace'
export type PermissionRuleMatchType = 'literal' | 'glob'
export type PermissionRuleDecision = 'allow' | 'ask' | 'deny'
export type PermissionRuleCreatedFrom = 'user' | 'approval'
export type ToolApprovalMode = 'ask' | 'auto' | 'yolo' | 'plan'
export type ToolAuditStatus = 'started' | 'succeeded' | 'failed' | 'denied' | 'approved' | 'expired'
export type ToolAuditRecordType = 'tool_execution' | 'approval_decision'
export type ToolAuditEventName = 'started' | 'done' | 'approval_resolved'
export type ToolAuditDecisionScope = 'once' | 'conversation' | 'workspace'

export interface ToolPermissionRule {
  id: string
  conversationId: string | null
  workspaceId: string | null
  scope: PermissionRuleScope
  toolName: string
  subject: string
  matchType: PermissionRuleMatchType
  decision: PermissionRuleDecision
  createdFrom: PermissionRuleCreatedFrom
  createdAt: number
  updatedAt: number
}

export interface CreatePermissionRuleInput {
  scope: PermissionRuleScope
  toolName: string
  subject: string
  matchType: PermissionRuleMatchType
  decision: PermissionRuleDecision
}

export interface ToolAuditEvent {
  id: string
  recordType: ToolAuditRecordType
  event: ToolAuditEventName
  runId: string | null
  conversationId: string | null
  workspaceId: string | null
  approvalId: string | null
  relativePath: string | null
  toolName: string
  decision: PermissionRuleDecision | null
  decisionScope: ToolAuditDecisionScope | null
  mode: ToolApprovalMode
  status: ToolAuditStatus
  errorCode: string | null
  byteCount: number | null
  contentSha256: string | null
  createdAt: number
}

export interface ToolAuditFilters {
  conversationId: string | null
  toolName: string
  relativePath: string
  status: ToolAuditStatus | null
  mode: ToolApprovalMode | null
  createdFrom: number | null
  createdTo: number | null
}

interface ToolPermissionRulesOut {
  rules: ToolPermissionRule[]
}

interface ToolAuditEventsOut {
  items: ToolAuditEvent[]
  nextCursor: string | null
}

interface ApiErrorBody {
  code?: string
}

interface RequestToken {
  contextGeneration: number
  conversationId: string
}

const businessApiBaseUrl = 'http://127.0.0.1:8000'
const defaultAuditFilters: ToolAuditFilters = {
  conversationId: null,
  toolName: '',
  relativePath: '',
  status: null,
  mode: null,
  createdFrom: null,
  createdTo: null
}

export const usePermissionAuditStore = defineStore('permissionAudit', () => {
  const servicesStore = useServicesStore()
  const activeConversationId = ref('')
  const activeWorkspaceId = ref<string | null>(null)
  const rules = ref<ToolPermissionRule[]>([])
  const isLoadingRules = ref(false)
  const rulesError = ref('')
  const createRuleError = ref('')
  const ruleMutationError = ref('')
  const isCreatingRule = ref(false)
  const deletingRuleId = ref<string | null>(null)
  const highlightedRuleId = ref<string | null>(null)

  const auditEvents = ref<ToolAuditEvent[]>([])
  const appliedAuditFilters = ref<ToolAuditFilters>({ ...defaultAuditFilters })
  const nextAuditCursor = ref<string | null>(null)
  const isLoadingAudit = ref(false)
  const isLoadingMoreAudit = ref(false)
  const auditError = ref('')
  const auditIntegrationUnavailable = ref(false)
  const selectedAuditEventId = ref<string | null>(null)

  let contextGeneration = 0
  let auditGeneration = 0
  let rulesRequestId = 0
  let auditRequestId = 0
  let mutationRequestId = 0
  let rulesController: AbortController | null = null
  let auditController: AbortController | null = null
  const mutationControllers = new Set<AbortController>()

  const integrationReady = computed(() => servicesStore.canLoadBusinessData)
  const selectedAuditEvent = computed(
    () => auditEvents.value.find((event) => event.id === selectedAuditEventId.value) ?? null
  )
  const conversationRules = computed(() =>
    rules.value.filter((rule) => rule.scope === 'conversation')
  )
  const workspaceRules = computed(() => rules.value.filter((rule) => rule.scope === 'workspace'))
  const hasMoreAudit = computed(() => Boolean(nextAuditCursor.value))

  function activate(conversationId: string, workspaceId: string | null): void {
    if (activeConversationId.value === conversationId && activeWorkspaceId.value === workspaceId) {
      return
    }

    invalidateContext()
    activeConversationId.value = conversationId
    activeWorkspaceId.value = workspaceId
    rules.value = []
    auditEvents.value = []
    appliedAuditFilters.value = {
      ...defaultAuditFilters,
      conversationId: conversationId || null
    }
    nextAuditCursor.value = null
    selectedAuditEventId.value = null
    isLoadingRules.value = false
    isLoadingAudit.value = false
    isLoadingMoreAudit.value = false
    isCreatingRule.value = false
    deletingRuleId.value = null
    clearErrors()
  }

  function deactivate(): void {
    invalidateContext()
    activeConversationId.value = ''
    activeWorkspaceId.value = null
    isLoadingRules.value = false
    isLoadingAudit.value = false
    isLoadingMoreAudit.value = false
    isCreatingRule.value = false
    deletingRuleId.value = null
  }

  async function loadRules(): Promise<void> {
    const token = getBusinessToken()
    if (!token) return
    rulesController?.abort()
    const controller = new AbortController()
    rulesController = controller
    const requestId = ++rulesRequestId
    isLoadingRules.value = true
    rulesError.value = ''

    try {
      const data = await requestJson<ToolPermissionRulesOut>(
        `/api/v1/conversations/${encodeURIComponent(token.conversationId)}/tool-permission-rules`,
        { signal: controller.signal }
      )
      if (!isCurrentRulesRequest(token, requestId, controller)) return
      rules.value = Array.isArray(data.rules)
        ? data.rules.map(normalizeRule).filter((rule): rule is ToolPermissionRule => Boolean(rule))
        : []
      rulesError.value = ''
    } catch (error) {
      if (!isCurrentRulesRequest(token, requestId, controller) || isAbortError(error)) return
      rulesError.value = getRuleReadError(error)
    } finally {
      if (isCurrentRulesRequest(token, requestId, controller)) isLoadingRules.value = false
      if (rulesController === controller) rulesController = null
    }
  }

  async function createRule(input: CreatePermissionRuleInput): Promise<boolean> {
    const token = getBusinessToken()
    if (!token || isCreatingRule.value || deletingRuleId.value) return false
    const validationError = validateRuleInput(input, activeWorkspaceId.value)
    if (validationError) {
      createRuleError.value = validationError
      return false
    }

    const controller = new AbortController()
    mutationControllers.add(controller)
    const requestId = ++mutationRequestId
    isCreatingRule.value = true
    createRuleError.value = ''
    highlightedRuleId.value = null

    try {
      const rule = normalizeRule(
        await requestJson<ToolPermissionRule>(
          `/api/v1/conversations/${encodeURIComponent(token.conversationId)}/tool-permission-rules`,
          {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(normalizeRuleInput(input)),
            signal: controller.signal
          }
        )
      )
      if (!rule || !isCurrentMutation(token, requestId, controller)) return false
      rules.value = [rule, ...rules.value.filter((item) => item.id !== rule.id)]
      highlightedRuleId.value = rule.id
      return true
    } catch (error) {
      if (!isCurrentMutation(token, requestId, controller) || isAbortError(error)) return false
      if (error instanceof ApiRequestError && error.code === 'tool_permission_rule_exists') {
        createRuleError.value = '相同规则已存在，已刷新并定位现有规则。'
        await loadRules()
        if (isCurrentToken(token)) highlightedRuleId.value = findMatchingRuleId(input)
        return false
      }
      createRuleError.value = getRuleWriteError(error, '创建规则失败，请保留输入后重试。')
      return false
    } finally {
      const isCurrent = isCurrentMutation(token, requestId, controller)
      mutationControllers.delete(controller)
      if (isCurrent) isCreatingRule.value = false
    }
  }

  async function deleteRule(ruleId: string): Promise<boolean> {
    const token = getBusinessToken()
    if (!token || deletingRuleId.value || isCreatingRule.value) return false
    const controller = new AbortController()
    mutationControllers.add(controller)
    const requestId = ++mutationRequestId
    deletingRuleId.value = ruleId
    ruleMutationError.value = ''

    try {
      await requestJson<{ ok: true }>(
        `/api/v1/tool-permission-rules/${encodeURIComponent(ruleId)}`,
        { method: 'DELETE', signal: controller.signal }
      )
      if (!isCurrentMutation(token, requestId, controller)) return false
      rules.value = rules.value.filter((rule) => rule.id !== ruleId)
      if (highlightedRuleId.value === ruleId) highlightedRuleId.value = null
      return true
    } catch (error) {
      if (!isCurrentMutation(token, requestId, controller) || isAbortError(error)) return false
      if (error instanceof ApiRequestError && error.code === 'tool_permission_rule_not_found') {
        ruleMutationError.value = '该规则已不存在，已刷新规则列表。'
        await loadRules()
        return false
      }
      ruleMutationError.value = getRuleWriteError(error, '删除规则失败，请稍后重试。')
      return false
    } finally {
      const isCurrent = isCurrentMutation(token, requestId, controller)
      mutationControllers.delete(controller)
      if (isCurrent) deletingRuleId.value = null
    }
  }

  async function refreshAudit(filters: ToolAuditFilters): Promise<void> {
    const token = getBusinessToken()
    if (!token) return
    const normalizedFilters = normalizeAuditFilters(filters)
    const validationError = validateAuditFilters(normalizedFilters)
    if (validationError) {
      auditError.value = validationError
      return
    }

    auditController?.abort()
    auditGeneration += 1
    const generation = auditGeneration
    const controller = new AbortController()
    auditController = controller
    const requestId = ++auditRequestId
    isLoadingAudit.value = true
    isLoadingMoreAudit.value = false
    auditError.value = ''

    try {
      const data = await requestJson<ToolAuditEventsOut>(buildAuditPath(normalizedFilters), {
        signal: controller.signal
      })
      if (!isCurrentAuditRequest(token, generation, requestId, controller)) return
      auditEvents.value = normalizeAuditEvents(data.items)
      appliedAuditFilters.value = normalizedFilters
      nextAuditCursor.value = typeof data.nextCursor === 'string' ? data.nextCursor : null
      selectedAuditEventId.value = null
      auditIntegrationUnavailable.value = false
    } catch (error) {
      if (!isCurrentAuditRequest(token, generation, requestId, controller) || isAbortError(error))
        return
      if (error instanceof ApiRequestError && error.code === 'invalid_tool_audit_cursor') {
        nextAuditCursor.value = null
      }
      auditError.value = getAuditError(error)
      auditIntegrationUnavailable.value = isAuditIntegrationUnavailable(error)
    } finally {
      if (isCurrentAuditRequest(token, generation, requestId, controller))
        isLoadingAudit.value = false
      if (auditController === controller) auditController = null
    }
  }

  async function loadMoreAudit(): Promise<void> {
    const token = getBusinessToken()
    const cursor = nextAuditCursor.value
    if (!token || !cursor || isLoadingAudit.value || isLoadingMoreAudit.value) return
    const generation = auditGeneration
    const controller = new AbortController()
    auditController = controller
    const requestId = ++auditRequestId
    isLoadingMoreAudit.value = true
    auditError.value = ''

    try {
      const data = await requestJson<ToolAuditEventsOut>(
        buildAuditPath(appliedAuditFilters.value, cursor),
        { signal: controller.signal }
      )
      if (!isCurrentAuditRequest(token, generation, requestId, controller)) return
      const knownIds = new Set(auditEvents.value.map((event) => event.id))
      auditEvents.value = [
        ...auditEvents.value,
        ...normalizeAuditEvents(data.items).filter((event) => !knownIds.has(event.id))
      ]
      nextAuditCursor.value = typeof data.nextCursor === 'string' ? data.nextCursor : null
    } catch (error) {
      if (!isCurrentAuditRequest(token, generation, requestId, controller) || isAbortError(error))
        return
      if (error instanceof ApiRequestError && error.code === 'invalid_tool_audit_cursor') {
        nextAuditCursor.value = null
      }
      auditError.value = getAuditError(error)
      auditIntegrationUnavailable.value = isAuditIntegrationUnavailable(error)
    } finally {
      if (isCurrentAuditRequest(token, generation, requestId, controller))
        isLoadingMoreAudit.value = false
      if (auditController === controller) auditController = null
    }
  }

  function selectAuditEvent(eventId: string | null): void {
    selectedAuditEventId.value = eventId
  }

  function clearErrors(): void {
    rulesError.value = ''
    createRuleError.value = ''
    ruleMutationError.value = ''
    auditError.value = ''
    auditIntegrationUnavailable.value = false
  }

  function invalidateContext(): void {
    contextGeneration += 1
    auditGeneration += 1
    rulesRequestId += 1
    auditRequestId += 1
    mutationRequestId += 1
    rulesController?.abort()
    auditController?.abort()
    rulesController = null
    auditController = null
    mutationControllers.forEach((controller) => controller.abort())
    mutationControllers.clear()
  }

  function getBusinessToken(): RequestToken | null {
    if (!servicesStore.canLoadBusinessData) {
      const message = '集成未就绪，请等待本地业务服务恢复。'
      rulesError.value = message
      auditError.value = message
      return null
    }
    if (!activeConversationId.value) {
      const message = '请先选择一个会话。'
      rulesError.value = message
      auditError.value = message
      return null
    }
    return {
      contextGeneration,
      conversationId: activeConversationId.value
    }
  }

  function isCurrentToken(token: RequestToken): boolean {
    return (
      token.contextGeneration === contextGeneration &&
      token.conversationId === activeConversationId.value
    )
  }

  function isCurrentRulesRequest(
    token: RequestToken,
    requestId: number,
    controller: AbortController
  ): boolean {
    return isCurrentToken(token) && requestId === rulesRequestId && rulesController === controller
  }

  function isCurrentAuditRequest(
    token: RequestToken,
    generation: number,
    requestId: number,
    controller: AbortController
  ): boolean {
    return (
      isCurrentToken(token) &&
      generation === auditGeneration &&
      requestId === auditRequestId &&
      auditController === controller
    )
  }

  function isCurrentMutation(
    token: RequestToken,
    requestId: number,
    controller: AbortController
  ): boolean {
    return (
      isCurrentToken(token) &&
      requestId === mutationRequestId &&
      mutationControllers.has(controller)
    )
  }

  function findMatchingRuleId(input: CreatePermissionRuleInput): string | null {
    const normalized = normalizeRuleInput(input)
    return (
      rules.value.find(
        (rule) =>
          rule.scope === normalized.scope &&
          rule.toolName === normalized.toolName &&
          rule.subject === normalized.subject &&
          rule.matchType === normalized.matchType &&
          rule.decision === normalized.decision
      )?.id ?? null
    )
  }

  return {
    activeConversationId,
    activeWorkspaceId,
    rules,
    conversationRules,
    workspaceRules,
    isLoadingRules,
    rulesError,
    createRuleError,
    ruleMutationError,
    isCreatingRule,
    deletingRuleId,
    highlightedRuleId,
    auditEvents,
    appliedAuditFilters,
    nextAuditCursor,
    hasMoreAudit,
    isLoadingAudit,
    isLoadingMoreAudit,
    auditError,
    auditIntegrationUnavailable,
    selectedAuditEventId,
    selectedAuditEvent,
    integrationReady,
    activate,
    deactivate,
    loadRules,
    createRule,
    deleteRule,
    refreshAudit,
    loadMoreAudit,
    selectAuditEvent,
    clearErrors
  }
})

function normalizeRuleInput(input: CreatePermissionRuleInput): CreatePermissionRuleInput {
  return {
    scope: input.scope,
    toolName: input.toolName.trim(),
    subject: input.subject.trim(),
    matchType: input.matchType,
    decision: input.decision
  }
}

function validateRuleInput(input: CreatePermissionRuleInput, workspaceId: string | null): string {
  const normalized = normalizeRuleInput(input)
  if (!normalized.toolName || normalized.toolName.length > 64)
    return '工具名称需为 1 到 64 个字符。'
  if (!normalized.subject) return '规则对象不能为空。'
  if (normalized.scope === 'workspace' && !workspaceId)
    return '当前会话未绑定工作区，不能创建工作区规则。'
  return ''
}

function normalizeRule(source: ToolPermissionRule): ToolPermissionRule | null {
  if (!source || typeof source.id !== 'string') return null
  if (!isRuleScope(source.scope) || !isRuleMatchType(source.matchType)) return null
  if (!isRuleDecision(source.decision) || !isRuleCreatedFrom(source.createdFrom)) return null
  return {
    id: source.id,
    conversationId: typeof source.conversationId === 'string' ? source.conversationId : null,
    workspaceId: typeof source.workspaceId === 'string' ? source.workspaceId : null,
    scope: source.scope,
    toolName: typeof source.toolName === 'string' ? source.toolName : '',
    subject: typeof source.subject === 'string' ? source.subject : '',
    matchType: source.matchType,
    decision: source.decision,
    createdFrom: source.createdFrom,
    createdAt: Number(source.createdAt) || 0,
    updatedAt: Number(source.updatedAt) || 0
  }
}

function normalizeAuditFilters(filters: ToolAuditFilters): ToolAuditFilters {
  return {
    conversationId: filters.conversationId || null,
    toolName: filters.toolName.trim(),
    relativePath: filters.relativePath.trim(),
    status: filters.status,
    mode: filters.mode,
    createdFrom: Number.isFinite(filters.createdFrom) ? filters.createdFrom : null,
    createdTo: Number.isFinite(filters.createdTo) ? filters.createdTo : null
  }
}

function validateAuditFilters(filters: ToolAuditFilters): string {
  if (filters.toolName.length > 64) return '工具名称不能超过 64 个字符。'
  if (filters.relativePath && !isSafeRelativePath(filters.relativePath))
    return '请输入工作区内的相对路径，不能包含绝对路径或上级目录。'
  if (
    filters.createdFrom !== null &&
    filters.createdTo !== null &&
    filters.createdTo < filters.createdFrom
  ) {
    return '结束时间不能早于开始时间。'
  }
  return ''
}

function buildAuditPath(filters: ToolAuditFilters, cursor?: string): string {
  const query = new URLSearchParams()
  if (filters.conversationId) query.set('conversationId', filters.conversationId)
  if (filters.toolName) query.set('toolName', filters.toolName)
  if (filters.relativePath) query.set('relativePath', filters.relativePath)
  if (filters.status) query.set('status', filters.status)
  if (filters.mode) query.set('mode', filters.mode)
  if (filters.createdFrom !== null) query.set('createdFrom', String(filters.createdFrom))
  if (filters.createdTo !== null) query.set('createdTo', String(filters.createdTo))
  query.set('limit', '50')
  if (cursor) query.set('cursor', cursor)
  return `/api/v1/tool-audit-events?${query.toString()}`
}

function normalizeAuditEvents(source: ToolAuditEvent[]): ToolAuditEvent[] {
  if (!Array.isArray(source)) return []
  const seen = new Set<string>()
  return source.map(normalizeAuditEvent).filter((event): event is ToolAuditEvent => {
    if (!event || seen.has(event.id)) return false
    seen.add(event.id)
    return true
  })
}

function normalizeAuditEvent(source: ToolAuditEvent): ToolAuditEvent | null {
  if (!source || typeof source.id !== 'string' || typeof source.toolName !== 'string') return null
  if (!isAuditRecordType(source.recordType) || !isAuditEventName(source.event)) return null
  if (!isToolApprovalMode(source.mode) || !isAuditStatus(source.status)) return null
  return {
    id: source.id,
    recordType: source.recordType,
    event: source.event,
    runId: toNullableString(source.runId),
    conversationId: toNullableString(source.conversationId),
    workspaceId: toNullableString(source.workspaceId),
    approvalId: toNullableString(source.approvalId),
    relativePath:
      typeof source.relativePath === 'string' && isSafeRelativePath(source.relativePath)
        ? source.relativePath
        : null,
    toolName: source.toolName,
    decision: isRuleDecision(source.decision) ? source.decision : null,
    decisionScope: isDecisionScope(source.decisionScope) ? source.decisionScope : null,
    mode: source.mode,
    status: source.status,
    errorCode: toNullableString(source.errorCode),
    byteCount: Number.isFinite(source.byteCount) ? Number(source.byteCount) : null,
    contentSha256:
      typeof source.contentSha256 === 'string' && /^[a-f0-9]{64}$/.test(source.contentSha256)
        ? source.contentSha256
        : null,
    createdAt: Number(source.createdAt) || 0
  }
}

function isSafeRelativePath(path: string): boolean {
  const normalized = path.replace(/\\/g, '/')
  if (!normalized || normalized.startsWith('/') || /^[a-zA-Z]:\//.test(normalized)) return false
  return !normalized.split('/').some((segment) => segment === '..')
}

async function requestJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  useServicesStore().assertBusinessReady()
  let response: Response
  try {
    response = await fetch(`${businessApiBaseUrl}${path}`, init)
  } catch (error) {
    if (isAbortError(error)) throw error
    throw new ApiRequestError(0, 'network_error')
  }

  let data: unknown = null
  try {
    data = await response.json()
  } catch {
    data = null
  }
  if (!response.ok) {
    const body = data as ApiErrorBody | null
    throw new ApiRequestError(response.status, body?.code ?? 'unknown_error')
  }
  return data as T
}

class ApiRequestError extends Error {
  readonly status: number
  readonly code: string

  constructor(status: number, code: string) {
    super(code)
    this.name = 'ApiRequestError'
    this.status = status
    this.code = code
  }
}

function getRuleReadError(error: unknown): string {
  if (error instanceof ApiRequestError) {
    if (error.code === 'conversation_not_found') return '当前会话已不存在，请返回会话列表。'
    if (error.status === 503) return '规则服务暂不可用，已保留上次结果，可手动重试。'
  }
  return '读取权限规则失败，已保留上次结果，可手动重试。'
}

function getRuleWriteError(error: unknown, fallback: string): string {
  if (error instanceof ApiRequestError) {
    if (error.code === 'workspace_required') return '当前会话未绑定工作区，无法创建工作区规则。'
    if (error.code === 'local_store_unavailable')
      return '规则存储暂不可用，输入已保留，请手动重试。'
    if (error.code === 'conversation_not_found') return '当前会话已不存在，未执行规则写入。'
  }
  return fallback
}

function getAuditError(error: unknown): string {
  if (isAuditIntegrationUnavailable(error)) return '权限与审计集成未就绪。'
  if (error instanceof ApiRequestError) {
    const messages: Record<string, string> = {
      invalid_tool_audit_filter: '审计筛选条件无效，请修改后重试。',
      invalid_tool_audit_cursor: '审计游标已失效，请重新加载第一页。',
      conversation_not_found: '筛选的会话已不存在，请返回当前会话。',
      tool_audit_unavailable: '审计记录暂不可用，已保留当前列表，可手动重试。'
    }
    return messages[error.code] ?? '读取工具审计失败，已保留当前列表，可手动重试。'
  }
  return '读取工具审计失败，已保留当前列表，可手动重试。'
}

function isAuditIntegrationUnavailable(error: unknown): boolean {
  return (
    error instanceof ApiRequestError &&
    (error.status === 404 || error.status === 501 || error.code === 'integration_not_ready')
  )
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError'
}

function toNullableString(value: unknown): string | null {
  return typeof value === 'string' ? value : null
}

function isRuleScope(value: unknown): value is PermissionRuleScope {
  return value === 'conversation' || value === 'workspace'
}

function isRuleMatchType(value: unknown): value is PermissionRuleMatchType {
  return value === 'literal' || value === 'glob'
}

function isRuleDecision(value: unknown): value is PermissionRuleDecision {
  return value === 'allow' || value === 'ask' || value === 'deny'
}

function isRuleCreatedFrom(value: unknown): value is PermissionRuleCreatedFrom {
  return value === 'user' || value === 'approval'
}

function isToolApprovalMode(value: unknown): value is ToolApprovalMode {
  return value === 'ask' || value === 'auto' || value === 'yolo' || value === 'plan'
}

function isAuditStatus(value: unknown): value is ToolAuditStatus {
  return ['started', 'succeeded', 'failed', 'denied', 'approved', 'expired'].includes(String(value))
}

function isAuditRecordType(value: unknown): value is ToolAuditRecordType {
  return value === 'tool_execution' || value === 'approval_decision'
}

function isAuditEventName(value: unknown): value is ToolAuditEventName {
  return value === 'started' || value === 'done' || value === 'approval_resolved'
}

function isDecisionScope(value: unknown): value is ToolAuditDecisionScope {
  return value === 'once' || value === 'conversation' || value === 'workspace'
}
