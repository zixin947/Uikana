import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
// @ts-expect-error 零依赖聚焦测试由 Node 直接加载真实 store，需要显式扩展名。
import { useServicesStore } from './services.ts'

export type ContextCompressionStrategy = 'hierarchical' | 'sliding_window' | 'hybrid'
export type ContextCompressionTrigger = 'auto_threshold' | 'auto_time' | 'stage_change' | 'manual'
export type ContextCompressionStrength = 'standard' | 'aggressive'
export type ContextCompressionStatus =
  'queued' | 'running' | 'succeeded' | 'failed' | 'stale' | 'superseded'
export type ContextTokenCountMethod = 'provider_usage' | 'tokenizer' | 'estimated'

export interface ContextCompressionSettingsOut {
  conversationId: string
  strategy: ContextCompressionStrategy
  autoEnabled: boolean
  summarizerModel: string | null
  revision: number
  activeSnapshotId: string | null
  lastCompactedAt: number | null
  pendingReason: string | null
  updatedAt: number
}

export interface ContextCompressionSettingsIn {
  strategy: ContextCompressionStrategy
  autoEnabled: boolean
  summarizerModel: string | null
  expectedRevision: number
}

export interface ContextCompressionOut {
  id: string
  conversationId: string
  status: ContextCompressionStatus
  strategy: ContextCompressionStrategy
  trigger: ContextCompressionTrigger
  strength: ContextCompressionStrength
  revision: number
  sourceFromMessageId: string | null
  sourceThroughMessageId: string
  sourceMessageCount: number
  sourceSha256: string
  summarySha256: string | null
  tokenCountMethod: ContextTokenCountMethod
  counterVersion: string
  contextWindowTokens: number
  tokensBefore: number
  tokensAfter: number | null
  compressionRatio: number | null
  recentRawTurns: number
  keyMessageIds: string[]
  memoryGenerationId: string | null
  memoryStatus: 'ready' | 'degraded' | 'unavailable'
  errorCode: string | null
  createdAt: number
  updatedAt: number
  finishedAt: number | null
}

export interface ContextTimelineEventOut {
  id: string
  type: 'context_compacted'
  compressionId: string
  trigger: ContextCompressionTrigger
  strategy: ContextCompressionStrategy
  strength: ContextCompressionStrength
  tokensBefore: number
  tokensAfter: number
  compressionRatio: number
  afterMessageId: string
  createdAt: number
}

export interface ContextCompressionActivity {
  compressionId: string
  status: ContextCompressionStatus
  trigger: ContextCompressionTrigger
  strategy: ContextCompressionStrategy
  strength: ContextCompressionStrength
  errorCode: string | null
  updatedAt: number
}

interface ContextCompressionsOut {
  items?: unknown[]
  nextCursor?: string | null
}

interface RequestOwner {
  generation: number
  conversationId: string
  requestId: number
  scope: string
  settingsEpoch: number
  controller: AbortController
}

interface ApiErrorPayload {
  code?: string
  message?: string
  detail?: unknown
}

class ContextCompressionApiError extends Error {
  readonly status: number
  readonly code: string

  constructor(message: string, status: number, code: string) {
    super(message)
    this.status = status
    this.code = code
  }
}

const businessApiBaseUrl = 'http://127.0.0.1:8000'
const strategies: ContextCompressionStrategy[] = ['hierarchical', 'sliding_window', 'hybrid']
const triggers: ContextCompressionTrigger[] = [
  'auto_threshold',
  'auto_time',
  'stage_change',
  'manual'
]
const strengths: ContextCompressionStrength[] = ['standard', 'aggressive']
const statuses: ContextCompressionStatus[] = [
  'queued',
  'running',
  'succeeded',
  'failed',
  'stale',
  'superseded'
]

export const defaultContextCompressionStrategy: ContextCompressionStrategy = 'hybrid'

export function isCompactCommand(value: string): boolean {
  return value.trim() === '/compact'
}

export const useContextCompressionStore = defineStore('context-compression', () => {
  const servicesStore = useServicesStore()
  const activeConversationId = ref('')
  const settings = ref<ContextCompressionSettingsOut | null>(null)
  const activities = ref<Record<string, ContextCompressionActivity>>({})
  const timelineEvents = ref<ContextTimelineEventOut[]>([])
  const isLoading = ref(false)
  const isSavingSettings = ref(false)
  const isManualCompressing = ref(false)
  const loadError = ref('')
  const settingsError = ref('')
  const manualError = ref('')
  const recoveryNotice = ref('')
  const integrationUnavailable = ref(false)
  let generation = 0
  let requestSequence = 0
  let settingsEpoch = 0
  const owners = new Map<string, RequestOwner>()

  const strategy = computed(() => settings.value?.strategy ?? defaultContextCompressionStrategy)
  const autoEnabled = computed(() => settings.value?.autoEnabled ?? true)
  const summarizerModel = computed(() => settings.value?.summarizerModel ?? null)
  const activeActivity = computed(() =>
    Object.values(activities.value)
      .filter((activity) => activity.status === 'queued' || activity.status === 'running')
      .sort((left, right) => right.updatedAt - left.updatedAt)
      .at(0)
  )

  async function activateConversation(
    conversationId: string,
    historyEvents: unknown[] = [],
    force = false
  ): Promise<void> {
    if (!force && conversationId === activeConversationId.value) {
      restoreTimelineEvents(conversationId, historyEvents)
      return
    }

    invalidateContext()
    activeConversationId.value = conversationId
    settings.value = null
    activities.value = {}
    timelineEvents.value = []
    loadError.value = ''
    settingsError.value = ''
    manualError.value = ''
    recoveryNotice.value = ''
    integrationUnavailable.value = false
    restoreTimelineEvents(conversationId, historyEvents)

    if (!conversationId) return
    if (!servicesStore.canLoadBusinessData) {
      markIntegrationUnavailable(servicesStore.businessUnavailableMessage)
      return
    }

    const activationGeneration = generation
    isLoading.value = true
    await Promise.all([loadSettings(conversationId), loadCompressions(conversationId)])
    if (generation === activationGeneration && activeConversationId.value === conversationId) {
      isLoading.value = false
    }
  }

  async function retryLoad(): Promise<void> {
    if (!activeConversationId.value) return
    await activateConversation(activeConversationId.value, timelineEvents.value, true)
  }

  async function saveSettings(
    update: Pick<ContextCompressionSettingsIn, 'strategy' | 'autoEnabled' | 'summarizerModel'>
  ): Promise<boolean> {
    const conversationId = activeConversationId.value
    if (!conversationId || !settings.value || isSavingSettings.value || isManualCompressing.value) {
      if (!settings.value) settingsError.value = '压缩设置尚未加载，请先重试。'
      return false
    }
    if (!servicesStore.canLoadBusinessData) {
      markIntegrationUnavailable(servicesStore.businessUnavailableMessage)
      return false
    }

    settingsEpoch += 1
    invalidateScope('settings-read')
    const owner = beginRequest('settings-write', conversationId)
    isSavingSettings.value = true
    settingsError.value = ''
    integrationUnavailable.value = false

    try {
      const saved = await requestJson<unknown>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/context-compression-settings`,
        {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          signal: owner.controller.signal,
          body: JSON.stringify({ ...update, expectedRevision: settings.value.revision })
        }
      )
      if (!owns(owner)) return false
      settings.value = normalizeSettings(saved, conversationId)
      return true
    } catch (error) {
      if (!owns(owner) || isAbortError(error)) return false
      settingsError.value = formatContextCompressionError(error, '保存上下文压缩设置失败')
      integrationUnavailable.value = isIntegrationUnavailableError(error)
      return false
    } finally {
      if (finish(owner)) isSavingSettings.value = false
    }
  }

  async function requestManualCompression(): Promise<boolean> {
    const conversationId = activeConversationId.value
    if (!conversationId || isManualCompressing.value || isSavingSettings.value) return false
    if (!servicesStore.canUseAi) {
      manualError.value = `集成未就绪：${servicesStore.aiUnavailableMessage}请在服务恢复后重试。`
      integrationUnavailable.value = true
      return false
    }
    if (!settings.value) {
      manualError.value = '压缩设置尚未加载，请在服务恢复后重试。'
      return false
    }

    const owner = beginRequest('manual', conversationId)
    isManualCompressing.value = true
    manualError.value = ''
    recoveryNotice.value = ''
    integrationUnavailable.value = false

    try {
      const result = await requestJson<unknown>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/context-compressions`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          signal: owner.controller.signal,
          body: JSON.stringify({
            requestId: globalThis.crypto.randomUUID(),
            expectedSettingsRevision: settings.value.revision
          })
        }
      )
      if (!owns(owner)) return false
      upsertCompression(normalizeCompression(result, conversationId))
      return true
    } catch (error) {
      if (!owns(owner) || isAbortError(error)) return false
      manualError.value = formatContextCompressionError(error, '手动压缩上下文失败')
      integrationUnavailable.value = isIntegrationUnavailableError(error)
      return false
    } finally {
      if (finish(owner)) isManualCompressing.value = false
    }
  }

  function setManualBlocked(message: string): void {
    manualError.value = message
  }

  function restoreTimelineEvents(conversationId: string, source: unknown[]): void {
    if (
      !conversationId ||
      conversationId !== activeConversationId.value ||
      !Array.isArray(source)
    ) {
      return
    }
    for (const item of source) {
      const event = normalizeTimelineEvent(item)
      if (event) upsertTimelineEvent(event)
    }
  }

  function consumeSseEvent(source: Record<string, unknown>, conversationId: string): boolean {
    const kind = String(source.kind ?? '')
    if (!kind.startsWith('context_compaction_')) return false
    if (!conversationId || conversationId !== activeConversationId.value) return true

    const compressionId = String(source.compressionId ?? '')
    if (!compressionId) return true

    if (kind === 'context_compaction_started') {
      upsertActivity({
        compressionId,
        status: 'running',
        trigger: normalizeTrigger(source.trigger),
        strategy: normalizeStrategy(source.strategy),
        strength: normalizeStrength(source.strength),
        errorCode: null,
        updatedAt: Date.now()
      })
      recoveryNotice.value = ''
      return true
    }

    if (kind === 'context_compaction_completed') {
      upsertActivity({
        compressionId,
        status: 'succeeded',
        trigger: activities.value[compressionId]?.trigger ?? 'manual',
        strategy: normalizeStrategy(source.strategy),
        strength: normalizeStrength(source.strength),
        errorCode: null,
        updatedAt: Date.now()
      })
      const event = normalizeTimelineEvent(source.timelineEvent)
      if (event) upsertTimelineEvent(event)
      manualError.value = ''
      return true
    }

    if (kind === 'context_compaction_degraded') {
      const code = String(source.code ?? '')
      upsertActivity({
        compressionId,
        status: 'failed',
        trigger: activities.value[compressionId]?.trigger ?? 'manual',
        strategy: activities.value[compressionId]?.strategy ?? defaultContextCompressionStrategy,
        strength: activities.value[compressionId]?.strength ?? 'standard',
        errorCode: code || null,
        updatedAt: Date.now()
      })
      recoveryNotice.value = formatContextCompressionErrorCode(
        code,
        '上下文压缩暂不可用，本轮已使用安全窗口继续。可在服务恢复后重试。'
      )
      return true
    }

    return false
  }

  async function loadSettings(conversationId: string): Promise<void> {
    const owner = beginRequest('settings-read', conversationId)
    try {
      const result = await requestJson<unknown>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/context-compression-settings`,
        { signal: owner.controller.signal }
      )
      if (!owns(owner)) return
      settings.value = normalizeSettings(result, conversationId)
      settingsError.value = ''
    } catch (error) {
      if (!owns(owner) || isAbortError(error)) return
      loadError.value = formatContextCompressionError(error, '读取上下文压缩设置失败')
      integrationUnavailable.value = isIntegrationUnavailableError(error)
    } finally {
      finish(owner)
    }
  }

  async function loadCompressions(conversationId: string): Promise<void> {
    const owner = beginRequest('list', conversationId)
    try {
      const result = await requestJson<ContextCompressionsOut | unknown[]>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/context-compressions?limit=20`,
        { signal: owner.controller.signal }
      )
      if (!owns(owner)) return
      const items = Array.isArray(result) ? result : Array.isArray(result.items) ? result.items : []
      for (const item of items) upsertCompression(normalizeCompression(item, conversationId))
    } catch (error) {
      if (!owns(owner) || isAbortError(error)) return
      loadError.value = formatContextCompressionError(error, '读取上下文压缩状态失败')
      integrationUnavailable.value = isIntegrationUnavailableError(error)
    } finally {
      finish(owner)
    }
  }

  function upsertCompression(compression: ContextCompressionOut): void {
    upsertActivity({
      compressionId: compression.id,
      status: compression.status,
      trigger: compression.trigger,
      strategy: compression.strategy,
      strength: compression.strength,
      errorCode: compression.errorCode,
      updatedAt: compression.updatedAt
    })
    if (compression.status === 'failed' || compression.status === 'stale') {
      recoveryNotice.value = formatContextCompressionErrorCode(
        compression.errorCode ?? '',
        compression.status === 'stale'
          ? '当前压缩快照已过期，请重新执行 /compact。'
          : '上下文压缩未完成，可在服务恢复后重新执行 /compact。'
      )
    }
  }

  function upsertActivity(activity: ContextCompressionActivity): void {
    const previous = activities.value[activity.compressionId]
    if (previous && previous.updatedAt > activity.updatedAt) return
    activities.value = { ...activities.value, [activity.compressionId]: activity }
  }

  function upsertTimelineEvent(event: ContextTimelineEventOut): void {
    const index = timelineEvents.value.findIndex(
      (item) => item.compressionId === event.compressionId
    )
    if (index >= 0) {
      const next = [...timelineEvents.value]
      next[index] = event
      timelineEvents.value = next.sort((left, right) => left.createdAt - right.createdAt)
      return
    }
    timelineEvents.value = [...timelineEvents.value, event].sort(
      (left, right) => left.createdAt - right.createdAt
    )
  }

  function beginRequest(scope: string, conversationId: string): RequestOwner {
    invalidateScope(scope)
    const owner: RequestOwner = {
      generation,
      conversationId,
      requestId: ++requestSequence,
      scope,
      settingsEpoch,
      controller: new AbortController()
    }
    owners.set(scope, owner)
    return owner
  }

  function owns(owner: RequestOwner): boolean {
    return (
      owner.generation === generation &&
      owner.conversationId === activeConversationId.value &&
      owner.settingsEpoch === settingsEpoch &&
      owners.get(owner.scope)?.requestId === owner.requestId
    )
  }

  function finish(owner: RequestOwner): boolean {
    if (!owns(owner)) return false
    owners.delete(owner.scope)
    return true
  }

  function invalidateScope(scope: string): void {
    owners.get(scope)?.controller.abort()
    owners.delete(scope)
  }

  function invalidateContext(): void {
    generation += 1
    settingsEpoch += 1
    for (const owner of owners.values()) owner.controller.abort()
    owners.clear()
    isLoading.value = false
    isSavingSettings.value = false
    isManualCompressing.value = false
  }

  function markIntegrationUnavailable(message: string): void {
    integrationUnavailable.value = true
    loadError.value = message
      ? `集成未就绪：${message}可在服务恢复后重试。`
      : '集成未就绪，请在本地服务恢复后重试。'
  }

  return {
    activeConversationId,
    settings,
    activities,
    timelineEvents,
    isLoading,
    isSavingSettings,
    isManualCompressing,
    loadError,
    settingsError,
    manualError,
    recoveryNotice,
    integrationUnavailable,
    strategy,
    autoEnabled,
    summarizerModel,
    activeActivity,
    activateConversation,
    retryLoad,
    saveSettings,
    requestManualCompression,
    setManualBlocked,
    restoreTimelineEvents,
    consumeSseEvent
  }
})

function normalizeSettings(source: unknown, conversationId: string): ContextCompressionSettingsOut {
  const value = asRecord(source)
  return {
    conversationId: String(value.conversationId ?? conversationId),
    strategy: normalizeStrategy(value.strategy),
    autoEnabled: value.autoEnabled !== false,
    summarizerModel:
      typeof value.summarizerModel === 'string' && value.summarizerModel.trim()
        ? value.summarizerModel.trim()
        : null,
    revision: positiveInteger(value.revision, 1),
    activeSnapshotId:
      typeof value.activeSnapshotId === 'string' && value.activeSnapshotId
        ? value.activeSnapshotId
        : null,
    lastCompactedAt: nullableNumber(value.lastCompactedAt),
    pendingReason:
      typeof value.pendingReason === 'string' && value.pendingReason ? value.pendingReason : null,
    updatedAt: numberValue(value.updatedAt, Date.now())
  }
}

function normalizeCompression(source: unknown, conversationId: string): ContextCompressionOut {
  const value = asRecord(source)
  return {
    id: String(value.id ?? value.compressionId ?? ''),
    conversationId: String(value.conversationId ?? conversationId),
    status: normalizeStatus(value.status),
    strategy: normalizeStrategy(value.strategy),
    trigger: normalizeTrigger(value.trigger),
    strength: normalizeStrength(value.strength),
    revision: positiveInteger(value.revision, 1),
    sourceFromMessageId: nullableString(value.sourceFromMessageId),
    sourceThroughMessageId: String(value.sourceThroughMessageId ?? ''),
    sourceMessageCount: numberValue(value.sourceMessageCount, 0),
    sourceSha256: String(value.sourceSha256 ?? ''),
    summarySha256: nullableString(value.summarySha256),
    tokenCountMethod: normalizeTokenCountMethod(value.tokenCountMethod),
    counterVersion: String(value.counterVersion ?? ''),
    contextWindowTokens: numberValue(value.contextWindowTokens, 0),
    tokensBefore: numberValue(value.tokensBefore, 0),
    tokensAfter: nullableNumber(value.tokensAfter),
    compressionRatio: nullableNumber(value.compressionRatio),
    recentRawTurns: numberValue(value.recentRawTurns, 0),
    keyMessageIds: Array.isArray(value.keyMessageIds)
      ? value.keyMessageIds.map(String).filter(Boolean)
      : [],
    memoryGenerationId: nullableString(value.memoryGenerationId),
    memoryStatus:
      value.memoryStatus === 'ready' ||
      value.memoryStatus === 'degraded' ||
      value.memoryStatus === 'unavailable'
        ? value.memoryStatus
        : 'unavailable',
    errorCode: nullableString(value.errorCode),
    createdAt: numberValue(value.createdAt, Date.now()),
    updatedAt: numberValue(value.updatedAt, Date.now()),
    finishedAt: nullableNumber(value.finishedAt)
  }
}

function normalizeTimelineEvent(source: unknown): ContextTimelineEventOut | null {
  const value = asRecord(source)
  const compressionId = String(value.compressionId ?? '')
  const afterMessageId = String(value.afterMessageId ?? '')
  if (!compressionId || !afterMessageId || value.type !== 'context_compacted') return null
  return {
    id: String(value.id ?? `context-event-${compressionId}`),
    type: 'context_compacted',
    compressionId,
    trigger: normalizeTrigger(value.trigger),
    strategy: normalizeStrategy(value.strategy),
    strength: normalizeStrength(value.strength),
    tokensBefore: numberValue(value.tokensBefore, 0),
    tokensAfter: numberValue(value.tokensAfter, 0),
    compressionRatio: numberValue(value.compressionRatio, 0),
    afterMessageId,
    createdAt: numberValue(value.createdAt, Date.now())
  }
}

function normalizeStrategy(value: unknown): ContextCompressionStrategy {
  return strategies.includes(value as ContextCompressionStrategy)
    ? (value as ContextCompressionStrategy)
    : defaultContextCompressionStrategy
}

function normalizeTrigger(value: unknown): ContextCompressionTrigger {
  return triggers.includes(value as ContextCompressionTrigger)
    ? (value as ContextCompressionTrigger)
    : 'manual'
}

function normalizeStrength(value: unknown): ContextCompressionStrength {
  return strengths.includes(value as ContextCompressionStrength)
    ? (value as ContextCompressionStrength)
    : 'standard'
}

function normalizeStatus(value: unknown): ContextCompressionStatus {
  return statuses.includes(value as ContextCompressionStatus)
    ? (value as ContextCompressionStatus)
    : 'queued'
}

function normalizeTokenCountMethod(value: unknown): ContextTokenCountMethod {
  return value === 'provider_usage' || value === 'tokenizer' || value === 'estimated'
    ? value
    : 'estimated'
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' ? (value as Record<string, unknown>) : {}
}

function nullableString(value: unknown): string | null {
  return typeof value === 'string' && value ? value : null
}

function nullableNumber(value: unknown): number | null {
  const normalized = Number(value)
  return value !== null && value !== undefined && Number.isFinite(normalized) ? normalized : null
}

function numberValue(value: unknown, fallback: number): number {
  const normalized = Number(value)
  return Number.isFinite(normalized) ? normalized : fallback
}

function positiveInteger(value: unknown, fallback: number): number {
  const normalized = Math.trunc(Number(value))
  return Number.isFinite(normalized) && normalized > 0 ? normalized : fallback
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(`${businessApiBaseUrl}${path}`, init)
  } catch (error) {
    if (isAbortError(error)) throw error
    throw new ContextCompressionApiError('集成未就绪，请在本地服务恢复后重试。', 0, 'network_error')
  }

  if (!response.ok) {
    const payload = await readErrorPayload(response)
    const code = payload.code || extractDetailCode(payload.detail)
    if (response.status === 404 || response.status === 502 || response.status === 503) {
      throw new ContextCompressionApiError(
        '集成未就绪，请在服务恢复后重试。',
        response.status,
        code || 'context_compaction_service_unavailable'
      )
    }
    throw new ContextCompressionApiError(
      formatContextCompressionErrorCode(code, payload.message || '上下文压缩请求失败'),
      response.status,
      code
    )
  }

  return (await response.json()) as T
}

async function readErrorPayload(response: Response): Promise<ApiErrorPayload> {
  try {
    return (await response.json()) as ApiErrorPayload
  } catch {
    return {}
  }
}

function extractDetailCode(detail: unknown): string {
  const record = asRecord(detail)
  return typeof record.code === 'string' ? record.code : ''
}

function formatContextCompressionError(error: unknown, fallback: string): string {
  if (error instanceof ContextCompressionApiError) return error.message
  return error instanceof Error && error.message ? error.message : fallback
}

function formatContextCompressionErrorCode(code: string, fallback: string): string {
  const messages: Record<string, string> = {
    context_compaction_insufficient_context: '当前上下文还不需要压缩，请继续对话后再试。',
    context_compaction_invalid_strategy: '当前压缩策略无效，请刷新设置后重试。',
    context_compaction_not_found: '压缩记录不存在，请刷新当前会话。',
    context_compaction_busy: '当前会话仍有任务或审批进行中，请完成后再压缩。',
    context_compaction_revision_conflict: '压缩设置已在其他位置更新，请刷新后重试。',
    context_compaction_stale: '当前压缩快照已过期，请重新发起压缩。',
    context_protected_budget_exceeded: '受保护的上下文内容过多，暂时无法安全压缩。',
    context_compaction_service_unavailable: '集成未就绪，请在服务恢复后重试。',
    context_memory_degraded: '会话记忆暂时降级，现有摘要仍可使用；服务恢复后可重试。'
  }
  return messages[code] ?? fallback
}

function isIntegrationUnavailableError(error: unknown): boolean {
  return (
    error instanceof ContextCompressionApiError &&
    (error.status === 0 || error.status === 404 || error.status === 502 || error.status === 503)
  )
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError'
}
