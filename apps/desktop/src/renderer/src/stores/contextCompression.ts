import { computed, onScopeDispose, ref, watch } from 'vue'
import { defineStore } from 'pinia'
// @ts-expect-error 零依赖聚焦测试由 Node 直接加载真实 store，需要显式扩展名。
import { useServicesStore } from './services.ts'

export type ContextCompressionStrategy = 'hierarchical' | 'sliding_window' | 'hybrid'
export type ContextCompressionTrigger = 'auto_threshold' | 'auto_time' | 'stage_change' | 'manual'
export type ContextCompressionStrength = 'standard' | 'aggressive'
export type ContextCompressionStatus =
  'queued' | 'running' | 'succeeded' | 'failed' | 'stale' | 'superseded'
export type ContextTokenCountMethod = 'provider_usage' | 'tokenizer' | 'estimated'
export type ContextMemoryStatus = 'ready' | 'degraded' | 'unavailable'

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
  const memoryStatuses = ref<Record<string, ContextMemoryStatus>>({})
  const reconciliationError = ref('')
  const pollingStopped = ref(false)
  const isReconciling = ref(false)
  const integrationUnavailable = ref(false)
  let generation = 0
  let requestSequence = 0
  let settingsEpoch = 0
  const owners = new Map<string, RequestOwner>()
  const contextGeneration = ref(0)
  const eventVersions = new Map<string, number>()
  const serverVersions = new Map<string, number>()
  let foreground = true
  let pollTimer: ReturnType<typeof setTimeout> | undefined
  let deadlineTimer: ReturnType<typeof setTimeout> | undefined
  let pollingDeadline = 0
  let failures = 0
  let detailOffset = 0
  let snapshotEventVersion = 0
  // 当前代际的激活事实独立于设置加载，防止首次 GET 迟到丢失 SSE 状态。
  const latestActivatedSnapshotId = ref<string | null>(null)
  const currentSnapshotId = computed(
    () => latestActivatedSnapshotId.value ?? settings.value?.activeSnapshotId
  )

  const currentMemoryStatus = computed(() => {
    const id = currentSnapshotId.value
    if (!id || ['superseded', 'stale', 'failed'].includes(activities.value[id]?.status)) {
      return undefined
    }
    return memoryStatuses.value[id]
  })

  const needsReconciliation = computed(
    () =>
      Object.values(activities.value).some(
        (item) => item.status === 'queued' || item.status === 'running'
      ) || currentMemoryStatus.value === 'degraded'
  )
  const memoryNotice = computed(() => {
    if (currentMemoryStatus.value === 'degraded') {
      return '会话记忆检索暂时降级，结构化摘要仍可使用；可刷新确认恢复状态。'
    }
    return currentMemoryStatus.value === 'unavailable'
      ? '会话记忆检索暂不可用，结构化摘要仍可使用。'
      : ''
  })

  watch(
    [() => servicesStore.canLoadBusinessData, () => servicesStore.snapshot?.generation],
    () => {
      if (!activeConversationId.value) return
      invalidateContext()
      if (servicesStore.canLoadBusinessData && foreground) void retryLoad()
      else markIntegrationUnavailable(servicesStore.businessUnavailableMessage)
    },
    { flush: 'sync' }
  )
  onScopeDispose(invalidateContext)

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

    const changedConversation = conversationId !== activeConversationId.value
    invalidateContext()
    activeConversationId.value = conversationId
    if (changedConversation) {
      settings.value = null
      activities.value = {}
      timelineEvents.value = []
      memoryStatuses.value = {}
      eventVersions.clear()
      serverVersions.clear()
    }
    loadError.value = ''
    settingsError.value = ''
    manualError.value = ''
    recoveryNotice.value = ''
    integrationUnavailable.value = false
    reconciliationError.value = ''
    restoreTimelineEvents(conversationId, historyEvents)

    if (!conversationId || !foreground) return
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

  function setForeground(value: boolean): void {
    if (foreground === value) return
    foreground = value
    if (!value) invalidateContext()
    else if (activeConversationId.value) void retryLoad()
  }

  function clearPollingTimers(): void {
    if (pollTimer !== undefined) clearTimeout(pollTimer)
    if (deadlineTimer !== undefined) clearTimeout(deadlineTimer)
    pollTimer = undefined
    deadlineTimer = undefined
  }

  function scheduleReconciliation(): void {
    if (!needsReconciliation.value) {
      clearPollingTimers()
      pollingDeadline = 0
      return
    }
    if (!foreground || !servicesStore.canLoadBusinessData || pollingStopped.value) return
    if (!pollingDeadline) {
      pollingDeadline = Date.now() + 120_000
      deadlineTimer = setTimeout(() => {
        pollingStopped.value = true
        clearPollingTimers()
        invalidateScope('list')
        isReconciling.value = false
      }, 120_000)
    }
    if (owners.has('list') || pollTimer !== undefined) return
    const delay = failures ? 10_000 : 2_000
    pollTimer = setTimeout(() => {
      pollTimer = undefined
      if (Date.now() >= pollingDeadline) return
      void loadCompressions(activeConversationId.value)
    }, delay)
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

  async function requestManualCompression(range?: {
    fromMessageId?: string
    throughMessageId?: string
  }): Promise<boolean> {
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
            expectedSettingsRevision: settings.value.revision,
            ...range
          })
        }
      )
      if (!owns(owner)) return false
      const compression = normalizeCompression(result, conversationId)
      if (compression.status === 'succeeded') recordSnapshotActivation(compression.id)
      upsertCompression(compression)
      return true
    } catch (error) {
      if (!owns(owner) || isAbortError(error)) return false
      manualError.value = formatContextCompressionError(error, '手动压缩上下文失败')
      integrationUnavailable.value = isIntegrationUnavailableError(error)
      if (
        error instanceof ContextCompressionApiError &&
        (error.status === 0 || error.status >= 500)
      ) {
        // 写入结果不确定时只查询事实，不重放 POST 或生成新的请求编号。
        manualError.value = '手动压缩结果尚未确认，正在查询状态；请刷新确认，不要重复提交。'
        await Promise.all([loadSettings(conversationId), loadCompressions(conversationId)])
      }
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
    if (!kind.startsWith('context_compaction_') && kind !== 'context_memory_status') return false
    if (!conversationId || conversationId !== activeConversationId.value) return true
    if (source.conversationId && source.conversationId !== conversationId) return true

    const compressionId = String(source.compressionId ?? '')
    if (!compressionId) return true
    eventVersions.set(compressionId, (eventVersions.get(compressionId) ?? 0) + 1)

    if (kind === 'context_memory_status') {
      if (['ready', 'degraded', 'unavailable'].includes(String(source.memoryStatus))) {
        memoryStatuses.value = {
          ...memoryStatuses.value,
          [compressionId]: source.memoryStatus as ContextMemoryStatus
        }
        scheduleReconciliation()
      }
      return true
    }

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
      scheduleReconciliation()
      return true
    }

    if (kind === 'context_compaction_completed') {
      const previous = activities.value[compressionId]
      const newlyCompleted = !previous || ['queued', 'running'].includes(previous.status)
      if (newlyCompleted) {
        upsertActivity({
          compressionId,
          status: 'succeeded',
          trigger: previous?.trigger ?? 'manual',
          strategy: normalizeStrategy(source.strategy),
          strength: normalizeStrength(source.strength),
          errorCode: null,
          updatedAt: Date.now()
        })
        recordSnapshotActivation(compressionId)
      }
      const event = normalizeTimelineEvent(source.timelineEvent)
      if (event) upsertTimelineEvent(event)
      manualError.value = ''
      scheduleReconciliation()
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
      scheduleReconciliation()
      return true
    }

    return false
  }

  function recordSnapshotActivation(compressionId: string): void {
    snapshotEventVersion += 1
    latestActivatedSnapshotId.value = compressionId
    if (settings.value) settings.value.activeSnapshotId = compressionId
  }

  async function loadSettings(conversationId: string, parentOwner?: RequestOwner): Promise<void> {
    const owner = beginRequest('settings-read', conversationId)
    const snapshotVersion = snapshotEventVersion
    try {
      const result = await requestJson<unknown>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/context-compression-settings`,
        {
          signal: parentOwner
            ? AbortSignal.any([owner.controller.signal, parentOwner.controller.signal])
            : owner.controller.signal
        }
      )
      if (!owns(owner) || (parentOwner && !owns(parentOwner))) return
      const loaded = normalizeSettings(result, conversationId)
      if (snapshotVersion !== snapshotEventVersion) {
        loaded.activeSnapshotId = latestActivatedSnapshotId.value
      } else {
        // 请求发起后没有新激活事件，可以使用本轮 GET 的服务器事实。
        latestActivatedSnapshotId.value = null
      }
      settings.value = loaded
      settingsError.value = ''
      scheduleReconciliation()
    } catch (error) {
      if (!owns(owner) || (parentOwner && !owns(parentOwner)) || isAbortError(error)) return
      loadError.value = formatContextCompressionError(error, '读取上下文压缩设置失败')
      integrationUnavailable.value = isIntegrationUnavailableError(error)
    } finally {
      finish(owner)
    }
  }

  async function loadCompressions(conversationId: string): Promise<void> {
    if (
      owners.has('list') ||
      !foreground ||
      !servicesStore.canLoadBusinessData ||
      conversationId !== activeConversationId.value
    )
      return
    const owner = beginRequest('list', conversationId)
    const versions = new Map(eventVersions)
    const knownIds = [
      ...new Set([
        ...Object.values(activities.value)
          .filter((item) => item.status === 'queued' || item.status === 'running')
          .map((item) => item.compressionId),
        ...(currentMemoryStatus.value === 'degraded' && currentSnapshotId.value
          ? [currentSnapshotId.value]
          : [])
      ])
    ]
    isReconciling.value = true
    try {
      const result = await requestJson<ContextCompressionsOut | unknown[]>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/context-compressions?limit=20`,
        { signal: owner.controller.signal }
      )
      if (!owns(owner)) return
      const items = Array.isArray(result) ? result : Array.isArray(result.items) ? result.items : []
      const listedIds = new Set<string>()
      let completedActivity = false
      for (const item of items.slice(0, 20)) {
        const compression = normalizeCompression(item, conversationId)
        listedIds.add(compression.id)
        if (eventVersions.get(compression.id) === versions.get(compression.id)) {
          completedActivity ||= isNewlyCompleted(compression)
          upsertCompression(compression)
        }
      }
      // 只查询本轮列表遗漏的已知活动项，不翻页，也不并发堆叠详情请求。
      const missingIds = knownIds.filter((id) => !listedIds.has(id))
      const offset = missingIds.length ? detailOffset % missingIds.length : 0
      const detailIds = [...missingIds.slice(offset), ...missingIds.slice(0, offset)].slice(0, 10)
      for (const id of detailIds) {
        if (!owns(owner)) return
        const detail = await requestJson<unknown>(
          `/api/v1/conversations/${encodeURIComponent(conversationId)}/context-compressions/${encodeURIComponent(id)}`,
          { signal: owner.controller.signal }
        )
        if (!owns(owner)) return
        if (eventVersions.get(id) === versions.get(id)) {
          const compression = normalizeCompression(detail, conversationId)
          completedActivity ||= isNewlyCompleted(compression)
          upsertCompression(compression)
        }
      }
      if (completedActivity) {
        await loadSettings(conversationId, owner)
        if (!owns(owner)) return
      }
      detailOffset += detailIds.length
      failures = 0
      reconciliationError.value = ''
    } catch (error) {
      if (!owns(owner) || isAbortError(error)) return
      failures += 1
      reconciliationError.value = formatContextCompressionError(error, '读取上下文压缩状态失败')
      integrationUnavailable.value = isIntegrationUnavailableError(error)
    } finally {
      if (finish(owner)) {
        isReconciling.value = false
        scheduleReconciliation()
      }
    }
  }

  function isNewlyCompleted(compression: ContextCompressionOut): boolean {
    return (
      compression.status === 'succeeded' &&
      compression.id !== settings.value?.activeSnapshotId &&
      ['queued', 'running'].includes(activities.value[compression.id]?.status)
    )
  }

  function upsertCompression(compression: ContextCompressionOut): void {
    if (!compression.id || compression.conversationId !== activeConversationId.value) return
    if ((serverVersions.get(compression.id) ?? -1) > compression.updatedAt) return
    serverVersions.set(compression.id, compression.updatedAt)
    upsertActivity(
      {
        compressionId: compression.id,
        status: compression.status,
        trigger: compression.trigger,
        strategy: compression.strategy,
        strength: compression.strength,
        errorCode: compression.errorCode,
        updatedAt: compression.updatedAt
      },
      true
    )
    memoryStatuses.value = {
      ...memoryStatuses.value,
      [compression.id]: compression.memoryStatus
    }
    if (
      compression.status === 'succeeded' &&
      compression.sourceThroughMessageId &&
      compression.tokensAfter !== null &&
      compression.compressionRatio !== null
    ) {
      // 无 SSE 的后台恢复也以已成功的服务端任务事实重建时间线，仍按 compressionId 合并。
      upsertTimelineEvent({
        id: `context-event-${compression.id}`,
        type: 'context_compacted',
        compressionId: compression.id,
        trigger: compression.trigger,
        strategy: compression.strategy,
        strength: compression.strength,
        tokensBefore: compression.tokensBefore,
        tokensAfter: compression.tokensAfter,
        compressionRatio: compression.compressionRatio,
        afterMessageId: compression.sourceThroughMessageId,
        createdAt: compression.finishedAt ?? compression.updatedAt
      })
    }
    if (compression.status === 'failed' || compression.status === 'stale') {
      recoveryNotice.value = formatContextCompressionErrorCode(
        compression.errorCode ?? '',
        compression.status === 'stale'
          ? '当前压缩快照已过期，请重新执行 /compact。'
          : '上下文压缩未完成，可在服务恢复后重新执行 /compact。'
      )
    }
    scheduleReconciliation()
  }

  function upsertActivity(activity: ContextCompressionActivity, fromServer = false): void {
    const previous = activities.value[activity.compressionId]
    if (
      previous &&
      !['queued', 'running'].includes(previous.status) &&
      ['queued', 'running'].includes(activity.status)
    )
      return
    if (!fromServer && previous && previous.updatedAt > activity.updatedAt) return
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
      (!owner.scope.startsWith('settings-') || owner.settingsEpoch === settingsEpoch) &&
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
    clearPollingTimers()
    pollingDeadline = 0
    pollingStopped.value = false
    failures = 0
    detailOffset = 0
    isReconciling.value = false
    generation += 1
    snapshotEventVersion = 0
    latestActivatedSnapshotId.value = null
    contextGeneration.value = generation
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
    contextGeneration,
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
    memoryNotice,
    memoryStatuses,
    reconciliationError,
    pollingStopped,
    isReconciling,
    integrationUnavailable,
    strategy,
    autoEnabled,
    summarizerModel,
    activeActivity,
    activateConversation,
    retryLoad,
    setForeground,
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
  // 手动压缩内部读取预算为 110 秒，预留传输时间；只读对账仍使用短超时。
  const timeout = AbortSignal.timeout(!init?.method || init.method === 'GET' ? 30_000 : 120_000)
  try {
    response = await fetch(`${businessApiBaseUrl}${path}`, {
      ...init,
      signal: init?.signal ? AbortSignal.any([init.signal, timeout]) : timeout
    })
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
    context_protected_budget_exceeded:
      '关键上下文超过模型容量，请减少附件或输入，或选择更大上下文模型后重试。',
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
