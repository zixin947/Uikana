import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { useServicesStore } from './services'

export type FileChangeStatus = 'pending' | 'accepted' | 'rejected' | 'reverted'
export type FileChangeDecision = 'accepted' | 'rejected' | 'reverted'
export type ToolStepStatus = 'running' | 'succeeded' | 'failed'
type AgentRunStatus =
  | 'running'
  | 'waiting_approval'
  | 'waiting_host'
  | 'completed'
  | 'failed'
  | 'interrupted'
  | 'cancelled'
type FileChangeContextToken = { generation: number; conversationId: string }

export interface FileSnapshotMeta {
  exists: boolean
  sha256: string | null
  size: number
  encoding: 'utf-8' | null
  binary: boolean
  truncated: boolean
  contentAvailable: boolean
}

export interface AgentFileChange {
  id: string
  runId: string
  conversationId: string
  toolCallId: string
  toolName: 'write_file' | 'edit_file'
  relativePath: string
  projectTitle?: string
  sequence: number
  previousChangeId: string | null
  status: FileChangeStatus
  revision: number
  actionable: boolean
  blockedByChangeId: string | null
  before: FileSnapshotMeta
  after: FileSnapshotMeta
  expectedSha256?: string | null
  allowedDecisions?: FileChangeDecision[]
  createdAt: number
  updatedAt: number
  decidedAt: number | null
}

export interface AgentFileChangeDetail extends AgentFileChange {
  beforeContent: string | null
  afterContent: string | null
  diffAvailable: boolean
}

export interface ToolStep {
  id: string
  eventId: string
  runId: string
  conversationId: string
  toolCallId: string
  toolName: string
  relativePath: string | null
  status: ToolStepStatus
  revision: number
  message: string | null
  updatedAt: number
}

export interface FileChangeSummary {
  pending: number
  accepted: number
  rejected: number
  reverted: number
  total: number
}

interface AgentFileChangesOut {
  runId: string
  items: AgentFileChange[]
  nextCursor?: string | null
  summary: FileChangeSummary
}

export interface ConversationAgentRun {
  id: string
  conversationId: string
  triggerMessageId: string | null
  status: AgentRunStatus
  hasFileChanges: boolean
  fileChangeSummary: FileChangeSummary
  fileChangeRecoveryRequired: boolean
  createdAt: number
  updatedAt: number
  finishedAt: number | null
}

interface ConversationAgentRunsOut {
  conversationId: string
  items: ConversationAgentRun[]
  nextCursor: string | null
}

interface BulkDecisionResult {
  changeId: string
  ok: boolean
  change?: AgentFileChange | null
  error?: { code?: string; message?: string } | null
}

interface BulkDecisionOut {
  runId: string
  decision: FileChangeDecision
  atomic: false
  results: BulkDecisionResult[]
  summary: { requested: number; succeeded: number; failed: number }
}

interface ApiErrorPayload {
  code?: string
  message?: string
  detail?: unknown
  details?: unknown
}

class FileChangeApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code: string
  ) {
    super(message)
  }
}

const businessApiBaseUrl = 'http://127.0.0.1:8000'
const publicKinds = new Set([
  'file_change_detected',
  'file_change_snapshot',
  'file_change_decision_required',
  'tool_step_started',
  'tool_step_succeeded',
  'tool_step_failed'
])

export const useFileChangesStore = defineStore('file-changes', () => {
  const focusPath = ref('')
  const servicesStore = useServicesStore()
  const activeConversationId = ref('')
  const knownRunIdsByConversation = ref<Record<string, string[]>>({})
  const changesById = ref<Record<string, AgentFileChange>>({})
  const changeOrder = ref<string[]>([])
  const detailsById = ref<Record<string, AgentFileChangeDetail>>({})
  const detailLoadingIds = ref<string[]>([])
  const detailErrors = ref<Record<string, string>>({})
  const decisionLoadingIds = ref<string[]>([])
  const decisionErrors = ref<Record<string, string>>({})
  const toolStepsById = ref<Record<string, ToolStep>>({})
  const toolStepOrder = ref<string[]>([])
  const runSummaries = ref<Record<string, FileChangeSummary>>({})
  const discoveredRunsById = ref<Record<string, ConversationAgentRun>>({})
  const recoveryRequiredRunIds = ref<string[]>([])
  const isDiscoveringRuns = ref(false)
  const discoveryError = ref('')
  const listLoadingCount = ref(0)
  const activeBulkOperationId = ref('')
  const listError = ref('')
  const integrationStatus = ref<'unknown' | 'ready' | 'not_ready'>('unknown')
  const processedEventIds = new Set<string>()
  const eventRevisions = new Map<string, number>()
  let contextGeneration = 0
  let operationSequence = 0
  const activeControllers = new Set<AbortController>()
  let activeRunListRequests = 0
  const runListWaiters: Array<() => void> = []
  const decisionOperationIds = new Map<string, string>()

  const activeChanges = computed(() =>
    changeOrder.value.map((id) => changesById.value[id]).filter(Boolean)
  )
  const activeToolSteps = computed(() =>
    toolStepOrder.value.map((id) => toolStepsById.value[id]).filter(Boolean)
  )
  const recoveryRequiredRuns = computed(() =>
    recoveryRequiredRunIds.value
      .map((runId) => discoveredRunsById.value[runId])
      .filter((run): run is ConversationAgentRun => Boolean(run))
  )
  const isLoadingList = computed(() => isDiscoveringRuns.value || listLoadingCount.value > 0)
  const isBulkUpdating = computed(() => Boolean(activeBulkOperationId.value))
  const summary = computed<FileChangeSummary>(() => {
    const result: FileChangeSummary = {
      pending: 0,
      accepted: 0,
      rejected: 0,
      reverted: 0,
      total: 0
    }
    for (const change of activeChanges.value) {
      result[change.status] += 1
      result.total += 1
    }
    return result
  })

  async function activateConversation(conversationId: string): Promise<void> {
    const conversationChanged = activeConversationId.value !== conversationId
    contextGeneration += 1
    for (const controller of activeControllers) controller.abort()
    activeControllers.clear()
    releaseAllRunListWaiters()
    activeConversationId.value = conversationId
    isDiscoveringRuns.value = false
    listLoadingCount.value = 0
    detailsById.value = {}
    detailLoadingIds.value = []
    detailErrors.value = {}
    decisionLoadingIds.value = []
    decisionErrors.value = {}
    decisionOperationIds.clear()
    activeBulkOperationId.value = ''
    listError.value = ''
    discoveryError.value = ''
    integrationStatus.value = 'unknown'

    if (conversationChanged) {
      focusPath.value = ''
      changesById.value = {}
      changeOrder.value = []
      toolStepsById.value = {}
      toolStepOrder.value = []
      runSummaries.value = {}
      discoveredRunsById.value = {}
      recoveryRequiredRunIds.value = []
      processedEventIds.clear()
      eventRevisions.clear()
    }

    if (conversationId && servicesStore.canLoadBusinessData) {
      await discoverConversationRuns(captureToken())
    }
  }

  async function registerRun(runId: string, conversationId: string, load = false): Promise<void> {
    if (!runId || !conversationId) return
    const wasKnown = (knownRunIdsByConversation.value[conversationId] ?? []).includes(runId)
    knownRunIdsByConversation.value[conversationId] = [
      ...new Set([...(knownRunIdsByConversation.value[conversationId] ?? []), runId])
    ]
    if (load && !wasKnown && conversationId === activeConversationId.value) {
      await loadRunChanges(runId, true)
    }
  }

  async function refreshActiveRuns(): Promise<void> {
    const conversationId = activeConversationId.value
    if (!conversationId) return
    await activateConversation(conversationId)
  }

  async function discoverConversationRuns(token: FileChangeContextToken): Promise<void> {
    if (!isTokenActive(token)) return
    const controller = createController()
    isDiscoveringRuns.value = true
    discoveryError.value = ''
    listError.value = ''

    try {
      const discovered = new Map<string, ConversationAgentRun>()
      const seenCursors = new Set<string>()
      let cursor: string | null = null

      do {
        const query = new URLSearchParams({ hasFileChanges: 'true', limit: '100' })
        if (cursor !== null) query.set('cursor', cursor)
        const data = await requestJson<ConversationAgentRunsOut>(
          `/api/v1/conversations/${encodeURIComponent(token.conversationId)}/agent-runs?${query.toString()}`,
          { signal: controller.signal, cache: 'no-store' },
          '发现会话文件修改运行记录失败'
        )
        if (!isTokenActive(token)) return
        if (data.conversationId !== token.conversationId) {
          throw new FileChangeApiError(
            '运行记录所属会话不一致，已忽略响应。',
            0,
            'context_mismatch'
          )
        }

        for (const value of data.items) {
          const run = normalizeConversationAgentRun(value)
          if (run && run.conversationId === token.conversationId) discovered.set(run.id, run)
        }

        const nextCursor = typeof data.nextCursor === 'string' ? data.nextCursor : null
        if (nextCursor !== null && seenCursors.has(nextCursor)) {
          throw new FileChangeApiError('运行记录分页游标重复，已停止刷新。', 0, 'cursor_loop')
        }
        if (nextCursor !== null) seenCursors.add(nextCursor)
        cursor = nextCursor
      } while (cursor !== null)

      if (!isTokenActive(token)) return
      const runs = [...discovered.values()]
      discoveredRunsById.value = Object.fromEntries(runs.map((run) => [run.id, run]))
      recoveryRequiredRunIds.value = runs
        .filter((run) => run.fileChangeRecoveryRequired)
        .map((run) => run.id)
      knownRunIdsByConversation.value[token.conversationId] = [
        ...new Set([
          ...(knownRunIdsByConversation.value[token.conversationId] ?? []),
          ...runs.map((run) => run.id)
        ])
      ]
      integrationStatus.value = 'ready'

      await loadDiscoveredRunChanges(
        runs.filter((run) => run.fileChangeSummary.total > 0),
        token
      )
    } catch (error) {
      if (!isTokenActive(token) || isAbortError(error)) return
      discoveryError.value = getReadableError(error, '发现会话文件修改运行记录失败')
      if (isIntegrationNotReady(error)) integrationStatus.value = 'not_ready'
    } finally {
      releaseController(controller)
      if (isTokenActive(token)) isDiscoveringRuns.value = false
    }
  }

  async function loadDiscoveredRunChanges(
    runs: ConversationAgentRun[],
    token: FileChangeContextToken
  ): Promise<void> {
    if (!runs.length || !isTokenActive(token)) return
    let nextIndex = 0
    const workerCount = Math.min(4, runs.length)

    async function worker(): Promise<void> {
      while (isTokenActive(token)) {
        const index = nextIndex
        nextIndex += 1
        if (index >= runs.length) return
        await loadRunChanges(runs[index].id, true, token)
      }
    }

    await Promise.all(Array.from({ length: workerCount }, () => worker()))
  }

  async function loadRunChanges(
    runId: string,
    replaceRun = false,
    sourceToken?: FileChangeContextToken
  ): Promise<void> {
    const token = sourceToken ?? captureToken()
    if (!isTokenActive(token)) return
    if (!(await acquireRunListSlot(token))) return
    const controller = createController()
    if (listLoadingCount.value === 0) listError.value = ''
    listLoadingCount.value += 1

    try {
      const collected: AgentFileChange[] = []
      let cursor: string | null = null
      const seenCursors = new Set<string>()
      let lastSummary: FileChangeSummary | null = null
      do {
        const query = new URLSearchParams({ limit: '200' })
        if (cursor !== null) query.set('cursor', cursor)
        const data = await requestJson<AgentFileChangesOut>(
          `/api/v1/agent-runs/${encodeURIComponent(runId)}/file-changes?${query.toString()}`,
          { signal: controller.signal },
          '读取文件修改记录失败'
        )
        if (!isTokenActive(token)) return
        collected.push(...data.items)
        const nextCursor = typeof data.nextCursor === 'string' ? data.nextCursor : null
        if (nextCursor !== null && seenCursors.has(nextCursor)) {
          throw new FileChangeApiError('文件修改分页游标重复，已停止刷新。', 0, 'cursor_loop')
        }
        if (nextCursor !== null) seenCursors.add(nextCursor)
        cursor = nextCursor
        lastSummary = data.summary
      } while (cursor !== null)

      if (!isTokenActive(token)) return
      if (replaceRun) delete runSummaries.value[runId]
      for (const item of collected) upsertChange(item, true)
      if (lastSummary) runSummaries.value[runId] = lastSummary
      integrationStatus.value = 'ready'
    } catch (error) {
      if (!isTokenActive(token) || isAbortError(error)) return
      handleListError(error)
    } finally {
      releaseController(controller)
      releaseRunListSlot()
      if (isTokenActive(token)) listLoadingCount.value = Math.max(0, listLoadingCount.value - 1)
    }
  }

  async function loadChangeDetail(runId: string, changeId: string, force = false): Promise<void> {
    if (!force && detailsById.value[changeId]) return
    const token = captureToken()
    const controller = createController()
    setArrayFlag(detailLoadingIds, changeId, true)
    delete detailErrors.value[changeId]

    try {
      const detail = await requestJson<AgentFileChangeDetail>(
        `/api/v1/agent-runs/${encodeURIComponent(runId)}/file-changes/${encodeURIComponent(changeId)}`,
        { signal: controller.signal, cache: 'no-store' },
        '读取文件修改详情失败'
      )
      if (!isTokenActive(token)) return
      const normalized = normalizeDetail(detail)
      if (!normalized || normalized.conversationId !== token.conversationId) return
      detailsById.value[changeId] = normalized
      upsertChange(normalized, true)
      integrationStatus.value = 'ready'
    } catch (error) {
      if (!isTokenActive(token) || isAbortError(error)) return
      if (isIntegrationNotReady(error)) integrationStatus.value = 'not_ready'
      detailErrors.value[changeId] = getReadableError(error, '读取文件修改详情失败')
    } finally {
      releaseController(controller)
      if (isTokenActive(token)) setArrayFlag(detailLoadingIds, changeId, false)
    }
  }

  async function decideChange(
    change: AgentFileChange,
    decision: FileChangeDecision
  ): Promise<void> {
    if (!canApplyDecision(change, decision)) return
    const expectedSha256 = change.after.sha256
    if (!expectedSha256) {
      decisionErrors.value[change.id] = '缺少文件版本摘要，已阻止操作。'
      return
    }

    const token = captureToken()
    if (decisionOperationIds.has(change.id)) return
    const operationId = createOperationId(token)
    const controller = createController()
    decisionOperationIds.set(change.id, operationId)
    setArrayFlag(decisionLoadingIds, change.id, true)
    delete decisionErrors.value[change.id]

    try {
      const updated = await requestJson<AgentFileChange>(
        `/api/v1/agent-runs/${encodeURIComponent(change.runId)}/file-changes/${encodeURIComponent(change.id)}`,
        {
          method: 'PATCH',
          headers: jsonHeaders(),
          signal: controller.signal,
          body: JSON.stringify({
            decision,
            expectedSha256,
            idempotencyKey: createIdempotencyKey(change.id, decision)
          })
        },
        '更新文件修改状态失败'
      )
      if (!isTokenActive(token)) return
      upsertChange(updated, true)
      delete detailsById.value[change.id]
    } catch (error) {
      if (!isTokenActive(token) || isAbortError(error)) return
      decisionErrors.value[change.id] = getReadableError(error, '更新文件修改状态失败')
      if (error instanceof FileChangeApiError && error.status === 409) {
        const conflictMessage = decisionErrors.value[change.id]
        await reloadAfterConflict(change.runId, change.id, token)
        if (isTokenActive(token)) decisionErrors.value[change.id] = conflictMessage
      }
      if (isIntegrationNotReady(error)) integrationStatus.value = 'not_ready'
    } finally {
      releaseController(controller)
      if (isTokenActive(token) && decisionOperationIds.get(change.id) === operationId) {
        decisionOperationIds.delete(change.id)
        setArrayFlag(decisionLoadingIds, change.id, false)
      }
    }
  }

  async function decideBulk(
    runId: string,
    changes: AgentFileChange[],
    decision: FileChangeDecision
  ): Promise<void> {
    const eligible = changes.filter(
      (change) => canApplyDecision(change, decision) && change.after.sha256
    )
    if (!eligible.length || isBulkUpdating.value) return
    const token = captureToken()
    const operationId = createOperationId(token)
    const controller = createController()
    activeBulkOperationId.value = operationId

    try {
      const data = await requestJson<BulkDecisionOut>(
        `/api/v1/agent-runs/${encodeURIComponent(runId)}/file-changes`,
        {
          method: 'PATCH',
          headers: jsonHeaders(),
          signal: controller.signal,
          body: JSON.stringify({
            decision,
            items: eligible.map((change) => ({
              changeId: change.id,
              expectedSha256: change.after.sha256,
              idempotencyKey: createIdempotencyKey(change.id, decision)
            }))
          })
        },
        '批量更新文件修改状态失败'
      )
      if (!isTokenActive(token)) return
      for (const result of data.results) {
        if (result.ok && result.change) {
          upsertChange(result.change, true)
          delete decisionErrors.value[result.changeId]
          delete detailsById.value[result.changeId]
        } else {
          decisionErrors.value[result.changeId] =
            result.error?.message || translateErrorCode(result.error?.code) || '此项操作失败。'
        }
      }
    } catch (error) {
      if (!isTokenActive(token) || isAbortError(error)) return
      listError.value = getReadableError(error, '批量更新文件修改状态失败')
      if (error instanceof FileChangeApiError && error.status === 409)
        await loadRunChanges(runId, true, token)
      if (isIntegrationNotReady(error)) integrationStatus.value = 'not_ready'
    } finally {
      releaseController(controller)
      if (isTokenActive(token) && activeBulkOperationId.value === operationId) {
        activeBulkOperationId.value = ''
      }
    }
  }

  function upsertToolStep(
    payload: Record<string, unknown>,
    conversationId: string,
    kind: string
  ): void {
    const runId = String(payload.runId ?? '')
    const toolCallId = String(payload.toolCallId ?? '')
    if (!runId || !toolCallId) return
    const id = `${runId}:${toolCallId}`
    const existing = toolStepsById.value[id]
    const status: ToolStepStatus =
      kind === 'tool_step_failed'
        ? 'failed'
        : kind === 'tool_step_succeeded'
          ? 'succeeded'
          : 'running'
    toolStepsById.value[id] = {
      id,
      eventId: String(payload.eventId ?? ''),
      runId,
      conversationId,
      toolCallId,
      toolName: String(payload.toolName ?? existing?.toolName ?? '工具步骤'),
      relativePath: stringOrNull(payload.relativePath) ?? existing?.relativePath ?? null,
      status,
      revision: Number(payload.revision ?? existing?.revision ?? 0) || 0,
      message: stringOrNull(payload.message ?? payload.error) ?? existing?.message ?? null,
      updatedAt: Number(payload.updatedAt ?? payload.createdAt ?? Date.now()) || Date.now()
    }
    if (!toolStepOrder.value.includes(id)) toolStepOrder.value.push(id)
  }

  function consumeSseEvent(
    payload: Record<string, unknown>,
    fallbackConversationId: string
  ): boolean {
    const kind = String(payload.kind ?? '')
    if (!publicKinds.has(kind)) return false
    const eventId = String(payload.eventId ?? '')
    if (!eventId || processedEventIds.has(eventId)) return true
    const conversationId = String(payload.conversationId ?? fallbackConversationId)
    if (conversationId !== activeConversationId.value) return true
    const runId = String(payload.runId ?? '')
    if (runId) void registerRun(runId, conversationId)

    const revision = Number(payload.revision ?? 0) || 0
    const changeId = String(payload.changeId ?? '')
    const revisionKey = changeId
      ? `${changeId}:${kind}`
      : `${runId}:${payload.toolCallId ?? ''}:${kind}`
    if (revision <= (eventRevisions.get(revisionKey) ?? -1)) return true
    processedEventIds.add(eventId)
    eventRevisions.set(revisionKey, revision)

    if (kind.startsWith('tool_step_')) {
      upsertToolStep(payload, conversationId, kind)
      return true
    }
    if (!changeId || !runId) return true
    applyFileChangeEvent(payload, conversationId, runId, changeId, kind)
    return true
  }

  function applyFileChangeEvent(
    payload: Record<string, unknown>,
    conversationId: string,
    runId: string,
    changeId: string,
    kind: string
  ): void {
    const existing = changesById.value[changeId]
    const base = existing ?? createChangeShell(payload, conversationId, runId, changeId)
    if (!base) return
    const next: AgentFileChange = {
      ...base,
      revision: Math.max(base.revision, Number(payload.revision) || 0)
    }

    if (kind === 'file_change_detected') {
      next.status = normalizeStatus(payload.status)
      next.relativePath = normalizeRelativePath(payload.relativePath)
      next.projectTitle = stringOrNull(payload.projectTitle) ?? next.projectTitle
      next.sequence = Number(payload.sequence ?? next.sequence) || next.sequence
      next.createdAt = Number(payload.createdAt ?? next.createdAt) || next.createdAt
    } else if (kind === 'file_change_snapshot') {
      next.before = normalizeSnapshot(payload.before)
      next.after = normalizeSnapshot(payload.after)
    } else if (kind === 'file_change_decision_required') {
      next.expectedSha256 = stringOrNull(payload.expectedSha256)
      next.allowedDecisions = normalizeDecisions(payload.allowedDecisions)
    }
    upsertChange(next, true)
  }

  function upsertChange(value: unknown, force = false): void {
    const change = normalizeChange(value)
    if (!change || change.conversationId !== activeConversationId.value) return
    const existing = changesById.value[change.id]
    if (existing && change.revision < existing.revision) return
    if (!force && existing && change.revision === existing.revision) return
    changesById.value[change.id] = change
    if (!changeOrder.value.includes(change.id)) changeOrder.value.push(change.id)
    changeOrder.value.sort((leftId, rightId) => {
      const left = changesById.value[leftId]
      const right = changesById.value[rightId]
      return left.runId.localeCompare(right.runId) || left.sequence - right.sequence
    })
  }

  function captureToken(): FileChangeContextToken {
    return { generation: contextGeneration, conversationId: activeConversationId.value }
  }

  function createOperationId(token: FileChangeContextToken): string {
    operationSequence += 1
    return `${token.generation}:${operationSequence}`
  }

  function isTokenActive(token: FileChangeContextToken): boolean {
    return (
      token.generation === contextGeneration && token.conversationId === activeConversationId.value
    )
  }

  function createController(): AbortController {
    const controller = new AbortController()
    activeControllers.add(controller)
    return controller
  }

  function releaseController(controller: AbortController): void {
    activeControllers.delete(controller)
  }

  async function acquireRunListSlot(token: FileChangeContextToken): Promise<boolean> {
    while (activeRunListRequests >= 4) {
      await new Promise<void>((resolve) => runListWaiters.push(resolve))
      if (!isTokenActive(token)) return false
    }
    if (!isTokenActive(token)) return false
    activeRunListRequests += 1
    return true
  }

  function releaseRunListSlot(): void {
    activeRunListRequests = Math.max(0, activeRunListRequests - 1)
    runListWaiters.shift()?.()
  }

  function releaseAllRunListWaiters(): void {
    for (const resolve of runListWaiters.splice(0)) resolve()
  }

  function handleListError(error: unknown): void {
    if (isIntegrationNotReady(error)) {
      integrationStatus.value = 'not_ready'
      listError.value = '文件修改审查集成未就绪，当前无法加载真实变更记录。'
      return
    }
    listError.value = getReadableError(error, '读取文件修改记录失败')
  }

  async function reloadAfterConflict(
    runId: string,
    changeId: string,
    token: FileChangeContextToken
  ): Promise<void> {
    if (!isTokenActive(token)) return
    await loadRunChanges(runId, true, token)
    if (!isTokenActive(token)) return
    await loadChangeDetail(runId, changeId, true)
  }

  return {
    focusPath,
    activeConversationId,
    knownRunIdsByConversation,
    activeChanges,
    activeToolSteps,
    recoveryRequiredRuns,
    summary,
    detailsById,
    detailLoadingIds,
    detailErrors,
    decisionLoadingIds,
    decisionErrors,
    isLoadingList,
    isDiscoveringRuns,
    isBulkUpdating,
    listError,
    discoveryError,
    integrationStatus,
    activateConversation,
    registerRun,
    refreshActiveRuns,
    discoverConversationRuns,
    loadRunChanges,
    loadChangeDetail,
    decideChange,
    decideBulk,
    consumeSseEvent
  }
})

function createChangeShell(
  payload: Record<string, unknown>,
  conversationId: string,
  runId: string,
  changeId: string
): AgentFileChange | null {
  const relativePath = normalizeRelativePath(payload.relativePath)
  if (!relativePath) return null
  const emptySnapshot = normalizeSnapshot(undefined)
  return {
    id: changeId,
    runId,
    conversationId,
    toolCallId: String(payload.toolCallId ?? ''),
    toolName: payload.toolName === 'edit_file' ? 'edit_file' : 'write_file',
    relativePath,
    sequence: Number(payload.sequence ?? 0) || 0,
    previousChangeId: null,
    status: normalizeStatus(payload.status),
    revision: Number(payload.revision ?? 0) || 0,
    actionable: true,
    blockedByChangeId: null,
    before: emptySnapshot,
    after: emptySnapshot,
    createdAt: Number(payload.createdAt ?? Date.now()) || Date.now(),
    updatedAt: Date.now(),
    decidedAt: null
  }
}

function normalizeChange(value: unknown): AgentFileChange | null {
  if (!isRecord(value)) return null
  const id = String(value.id ?? value.changeId ?? '')
  const runId = String(value.runId ?? '')
  const conversationId = String(value.conversationId ?? '')
  const relativePath = normalizeRelativePath(value.relativePath)
  if (!id || !runId || !conversationId || !relativePath) return null
  return {
    id,
    runId,
    conversationId,
    toolCallId: String(value.toolCallId ?? ''),
    toolName: value.toolName === 'edit_file' ? 'edit_file' : 'write_file',
    relativePath,
    ...(typeof value.projectTitle === 'string' ? { projectTitle: value.projectTitle } : {}),
    sequence: Number(value.sequence ?? 0) || 0,
    previousChangeId: stringOrNull(value.previousChangeId),
    status: normalizeStatus(value.status),
    revision: Number(value.revision ?? 0) || 0,
    actionable: value.actionable !== false,
    blockedByChangeId: stringOrNull(value.blockedByChangeId),
    before: normalizeSnapshot(value.before),
    after: normalizeSnapshot(value.after),
    expectedSha256: stringOrNull(value.expectedSha256),
    allowedDecisions: normalizeDecisions(value.allowedDecisions),
    createdAt: Number(value.createdAt ?? 0) || 0,
    updatedAt: Number(value.updatedAt ?? 0) || 0,
    decidedAt: value.decidedAt === null ? null : Number(value.decidedAt ?? 0) || null
  }
}

function normalizeDetail(value: unknown): AgentFileChangeDetail | null {
  const change = normalizeChange(value)
  if (!change || !isRecord(value)) return null
  return {
    ...change,
    beforeContent: typeof value.beforeContent === 'string' ? value.beforeContent : null,
    afterContent: typeof value.afterContent === 'string' ? value.afterContent : null,
    diffAvailable: value.diffAvailable === true
  }
}

function normalizeConversationAgentRun(value: unknown): ConversationAgentRun | null {
  if (!isRecord(value) || !isRecord(value.fileChangeSummary)) return null
  const id = String(value.id ?? '')
  const conversationId = String(value.conversationId ?? '')
  const status = normalizeAgentRunStatus(value.status)
  if (!id || !conversationId || !status) return null
  const sourceSummary = value.fileChangeSummary
  const fileChangeSummary: FileChangeSummary = {
    pending: normalizeCount(sourceSummary.pending),
    accepted: normalizeCount(sourceSummary.accepted),
    rejected: normalizeCount(sourceSummary.rejected),
    reverted: normalizeCount(sourceSummary.reverted),
    total: normalizeCount(sourceSummary.total)
  }
  return {
    id,
    conversationId,
    triggerMessageId: stringOrNull(value.triggerMessageId),
    status,
    hasFileChanges: value.hasFileChanges === true,
    fileChangeSummary,
    fileChangeRecoveryRequired: value.fileChangeRecoveryRequired === true,
    createdAt: Number(value.createdAt ?? 0) || 0,
    updatedAt: Number(value.updatedAt ?? 0) || 0,
    finishedAt: value.finishedAt === null ? null : Number(value.finishedAt ?? 0) || null
  }
}

function normalizeAgentRunStatus(value: unknown): AgentRunStatus | null {
  return value === 'running' ||
    value === 'waiting_approval' ||
    value === 'waiting_host' ||
    value === 'completed' ||
    value === 'failed' ||
    value === 'cancelled' ||
    value === 'interrupted'
    ? value
    : null
}

function normalizeCount(value: unknown): number {
  const count = Number(value ?? 0)
  return Number.isFinite(count) && count > 0 ? Math.floor(count) : 0
}

function normalizeSnapshot(value: unknown): FileSnapshotMeta {
  const source = isRecord(value) ? value : {}
  return {
    exists: source.exists === true,
    sha256: stringOrNull(source.sha256),
    size: Number(source.size ?? 0) || 0,
    encoding: source.encoding === 'utf-8' ? 'utf-8' : null,
    binary: source.binary === true,
    truncated: source.truncated === true,
    contentAvailable: source.contentAvailable === true
  }
}

function canApplyDecision(change: AgentFileChange, decision: FileChangeDecision): boolean {
  if (!change.actionable || change.blockedByChangeId) return false
  if (decision === 'accepted') return change.status === 'pending'
  if (!isRecoverableSnapshot(change)) return false
  return decision === 'rejected' ? change.status === 'pending' : change.status === 'accepted'
}

function isRecoverableSnapshot(change: AgentFileChange): boolean {
  return (
    isSnapshotRecoverable(change.after) &&
    (!change.before.exists || isSnapshotRecoverable(change.before))
  )
}

function isSnapshotRecoverable(snapshot: FileSnapshotMeta): boolean {
  return !snapshot.binary && !snapshot.truncated && snapshot.contentAvailable
}

function normalizeStatus(value: unknown): FileChangeStatus {
  return value === 'accepted' || value === 'rejected' || value === 'reverted' ? value : 'pending'
}

function normalizeDecisions(value: unknown): FileChangeDecision[] | undefined {
  if (!Array.isArray(value)) return undefined
  return value.filter(
    (item): item is FileChangeDecision =>
      item === 'accepted' || item === 'rejected' || item === 'reverted'
  )
}

function normalizeRelativePath(value: unknown): string {
  if (typeof value !== 'string') return ''
  const normalized = value.trim().replace(/\\/g, '/').replace(/^\.\//, '')
  if (!normalized || normalized.startsWith('/') || /^[a-zA-Z]:\//.test(normalized)) return ''
  const segments = normalized.split('/').filter((segment) => segment && segment !== '.')
  return segments.length && !segments.some((segment) => segment === '..') ? segments.join('/') : ''
}

function setArrayFlag(target: { value: string[] }, id: string, active: boolean): void {
  target.value = active
    ? [...new Set([...target.value, id])]
    : target.value.filter((item) => item !== id)
}

function createIdempotencyKey(changeId: string, decision: FileChangeDecision): string {
  const suffix =
    globalThis.crypto.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(16).slice(2)}`
  return `${changeId}:${decision}:${suffix}`.slice(0, 128)
}

function jsonHeaders(): HeadersInit {
  return { 'Content-Type': 'application/json' }
}

async function requestJson<T>(
  path: string,
  init: RequestInit | undefined,
  fallback: string
): Promise<T> {
  useServicesStore().assertBusinessReady()
  let response: Response
  try {
    response = await fetch(`${businessApiBaseUrl}${path}`, init)
  } catch (error) {
    if (isAbortError(error)) throw error
    throw new FileChangeApiError(`${fallback}：无法连接到 Business API。`, 0, 'network_error')
  }
  if (!response.ok) {
    const error = await readApiError(response, fallback)
    throw new FileChangeApiError(error.message, response.status, error.code)
  }
  return (await response.json()) as T
}

async function readApiError(
  response: Response,
  fallback: string
): Promise<{ code: string; message: string }> {
  try {
    const data = (await response.json()) as ApiErrorPayload
    const detail = isRecord(data.detail) ? data.detail : isRecord(data.details) ? data.details : {}
    const code = data.code || String(detail.code ?? '')
    const translatedMessage = translateErrorCode(code)
    return {
      code,
      message:
        translatedMessage ||
        (response.status === 502
          ? '服务请求失败，请稍后重试。'
          : data.message || String(detail.message ?? '') || `${fallback}（${response.status}）`)
    }
  } catch {
    return {
      code: '',
      message:
        response.status === 502 ? '服务请求失败，请稍后重试。' : `${fallback}（${response.status}）`
    }
  }
}

function translateErrorCode(code?: string): string {
  const messages: Record<string, string> = {
    file_change_integration_not_ready: '文件修改审查集成未就绪。',
    file_change_conflict: '文件已在外部发生变化，已重新读取最新状态。',
    file_change_not_actionable: '存在更新的文件修改阻塞当前操作。',
    invalid_file_change_transition: '当前状态不允许执行此操作。',
    idempotency_conflict: '重复请求与原操作不一致，请刷新后重试。',
    file_change_snapshot_unavailable: '完整文件快照不可用，无法安全审查或恢复。',
    file_change_recovery_required: '文件修改需要后端恢复后才能继续处理。'
  }
  return code ? (messages[code] ?? '') : ''
}

function isIntegrationNotReady(error: unknown): boolean {
  return error instanceof FileChangeApiError && error.code === 'file_change_integration_not_ready'
}

function getReadableError(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback
}

function stringOrNull(value: unknown): string | null {
  return typeof value === 'string' && value ? value : null
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value)
}

function isAbortError(error: unknown): boolean {
  return error instanceof Error && error.name === 'AbortError'
}
