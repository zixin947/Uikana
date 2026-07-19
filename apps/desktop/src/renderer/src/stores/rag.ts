import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
// @ts-expect-error 零依赖聚焦测试由 Node 直接加载真实 store，需要显式扩展名。
import { useServicesStore } from './services.ts'

export type RagEmbeddingProvider = 'online' | 'local'
export type RagAvailability = 'disabled' | 'not_ready' | 'ready' | 'degraded' | 'unavailable'
export type RagSourceStatus = 'pending' | 'indexed' | 'failed' | 'deleted'
export type RagTaskStatus =
  'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled' | 'interrupted'
export type RagTaskKind = 'index' | 'rebuild' | 'repair' | 'local_model_download'
export type RagTaskScope = 'global' | 'workspace' | 'all' | 'local_model'

export interface RagCitation {
  citationId: string
  sourceId: string
  sourceScope: 'workspace' | 'global'
  displayName: string
  relativePath: string | null
  page: number | null
  lineStart: number | null
  lineEnd: number | null
  section: string | null
  chunkId: string
  contentSha256: string
  score: number
  excerpt: string | null
}

export function canStartChatGeneration(state: {
  isGenerating: boolean
  isSavingToolSettings: boolean
  isSavingConversationSetting: boolean
}): boolean {
  return !state.isGenerating && !state.isSavingToolSettings && !state.isSavingConversationSetting
}

export interface RagSettings {
  enabled: boolean
  embeddingProvider: RagEmbeddingProvider
  onlineBaseUrl: string | null
  onlineModel: string | null
  embeddingDimensions: number | null
  hasOnlineApiKey: boolean
  localModelId: string | null
  localModelStatus: 'not_downloaded' | 'downloading' | 'ready' | 'failed'
  localModelBytes: number | null
  defaultConversationEnabled: boolean
  topK: number
  scoreThreshold: number
  maxContextChars: number
  chunkerVersion: string
  updatedAt: string
}

export interface RagSettingsInput {
  enabled: boolean
  embeddingProvider: RagEmbeddingProvider
  onlineBaseUrl: string | null
  onlineModel: string | null
  embeddingDimensions: number | null
  onlineApiKey?: string
  clearOnlineApiKey?: boolean
  localModelId: string | null
  defaultConversationEnabled: boolean
  topK: number
  scoreThreshold: number
  maxContextChars: number
}

export interface RagSource {
  id: string
  scope: 'global'
  displayName: string
  mediaType: string
  size: number
  contentSha256: string
  status: RagSourceStatus
  errorCode: string | null
  createdAt: string
  updatedAt: string
}

export interface RagTaskProgress {
  phase: string
  scannedFiles: number
  indexedFiles: number
  skippedFiles: number
  chunks: number
  bytes: number
  totalEstimate: number | null
}

export interface RagTask {
  id: string
  kind: RagTaskKind
  scope: RagTaskScope
  workspaceId: string | null
  generationId: string | null
  status: RagTaskStatus
  progress: RagTaskProgress
  errorCode: string | null
  errorMessage: string | null
  resumable: boolean
  createdAt: string
  startedAt: string | null
  finishedAt: string | null
  updatedAt: string
}

export interface RagGenerationSummary {
  id: string
  scope: 'global' | 'workspace'
  workspaceId: string | null
  status: 'ready' | 'active' | 'retired' | 'corrupt'
  fileCount: number
  chunkCount: number
  updatedAt: string
}

export interface RagLimits {
  maxFiles: number
  maxChunks: number
}

export interface RagStatus {
  availability: RagAvailability
  reasonCode: string | null
  activeWorkspaceId: string | null
  globalGeneration: RagGenerationSummary | null
  workspaceGeneration: RagGenerationSummary | null
  queuedTaskCount: number
  runningTask: RagTask | null
  indexedFileCount: number
  indexedChunkCount: number
  limits: RagLimits
  updatedAt: string
}

export interface RagRetrievalState {
  requestId: string
  conversationId: string
  status: 'retrieving' | 'completed' | 'degraded'
  scopes: Array<'workspace' | 'global'>
  retrievalId: string | null
  used: boolean
  citations: RagCitation[]
  candidateCount: number
  injectedChunkCount: number
  elapsedMs: number | null
  code: string | null
  message: string | null
  retryable: boolean
}

interface RagPage<T> {
  items: T[]
  nextCursor: string | null
}

interface RagApiErrorBody {
  code?: string
  message?: string
  detail?: unknown
}

interface RagContextToken {
  generation: number
}

interface RagSettingsOperationOwner {
  id: number
  kind: 'read' | 'write'
}

const businessApiBaseUrl = 'http://127.0.0.1:8000'

export const useRagStore = defineStore('rag', () => {
  const servicesStore = useServicesStore()
  const settings = ref<RagSettings | null>(null)
  const status = ref<RagStatus | null>(null)
  const sources = ref<RagSource[]>([])
  const tasks = ref<RagTask[]>([])
  const sourceNextCursor = ref<string | null>(null)
  const taskNextCursor = ref<string | null>(null)
  const retrievalsByRequestId = ref<Record<string, RagRetrievalState>>({})
  const citationsByMessageId = ref<Record<string, RagCitation[]>>({})
  const disableNextRetrieval = ref(false)
  const isLoading = ref(false)
  const isSavingSettings = ref(false)
  const isSelectingSources = ref(false)
  const isLoadingMoreSources = ref(false)
  const isLoadingMoreTasks = ref(false)
  const isRefreshingRuntime = ref(false)
  const isReindexing = ref(false)
  const deletingSourceIds = ref<string[]>([])
  const cancellingTaskIds = ref<string[]>([])
  const isDownloadingLocalModel = ref(false)
  const isSavingConversationSetting = ref(false)
  const loadError = ref('')
  const settingsError = ref('')
  const sourceError = ref('')
  const taskError = ref('')
  const conversationError = ref('')
  const integrationUnavailable = ref(false)

  let generation = 0
  let settingsOperationId = 0
  let settingsOperationOwner: RagSettingsOperationOwner | null = null
  const readControllers = new Set<AbortController>()
  const retrievalEventKeys = new Set<string>()
  let conversationSettingController: AbortController | null = null

  const activeRetrieval = computed(() => {
    const values = Object.values(retrievalsByRequestId.value)
    return values.findLast((item) => item.status === 'retrieving') ?? values.at(-1) ?? null
  })

  async function loadControlPlane(): Promise<void> {
    if (!servicesStore.canLoadBusinessData) {
      integrationUnavailable.value = true
      loadError.value = '本地业务服务尚未就绪，请等待服务恢复后重试。'
      return
    }
    invalidateReads()
    const token = currentToken()
    isLoading.value = true
    loadError.value = ''
    sourceError.value = ''
    taskError.value = ''
    integrationUnavailable.value = false
    const results = await Promise.allSettled([
      loadSettings(token),
      loadStatus(token),
      loadSources(token),
      loadTasks(token)
    ])
    if (!isCurrentToken(token)) return
    const [settingsResult, statusResult, sourcesResult, tasksResult] = results
    const generalFailure = [settingsResult, statusResult].find(
      (result) => result.status === 'rejected'
    )
    if (generalFailure?.status === 'rejected') {
      loadError.value = getRagErrorMessage(generalFailure.reason, '读取知识库状态失败。')
    }
    if (sourcesResult.status === 'rejected') {
      sourceError.value = getRagErrorMessage(sourcesResult.reason, '读取知识来源失败。')
    }
    if (tasksResult.status === 'rejected') {
      taskError.value = getRagErrorMessage(tasksResult.reason, '读取索引任务失败。')
    }
    integrationUnavailable.value = results.some(
      (result) => result.status === 'rejected' && isRagIntegrationUnavailable(result.reason)
    )
    isLoading.value = false
  }

  async function refreshStatusAndTasks(): Promise<void> {
    if (!servicesStore.canLoadBusinessData) {
      integrationUnavailable.value = true
      taskError.value = '本地业务服务尚未就绪，请等待服务恢复后重试。'
      return
    }
    if (isRefreshingRuntime.value) return
    const token = currentToken()
    isRefreshingRuntime.value = true
    taskError.value = ''
    sourceError.value = ''
    try {
      const results = await Promise.allSettled([
        loadStatus(token),
        loadTasks(token),
        loadSources(token)
      ])
      if (!isCurrentToken(token)) return
      const [statusResult, tasksResult, sourcesResult] = results
      const runtimeFailure = [statusResult, tasksResult].find(
        (result) => result.status === 'rejected'
      )
      if (runtimeFailure?.status === 'rejected') {
        taskError.value = getRagErrorMessage(
          runtimeFailure.reason,
          '刷新索引状态失败，请手动重试。'
        )
      }
      if (sourcesResult.status === 'rejected') {
        sourceError.value = getRagErrorMessage(
          sourcesResult.reason,
          '刷新知识来源失败，请手动重试。'
        )
      }
      const unavailableFailure = results.find(
        (result) => result.status === 'rejected' && isRagIntegrationUnavailable(result.reason)
      )
      if (unavailableFailure?.status === 'rejected') {
        integrationUnavailable.value = true
      } else {
        integrationUnavailable.value = false
      }
    } finally {
      if (isCurrentToken(token)) isRefreshingRuntime.value = false
    }
  }

  async function loadSettings(token = currentToken()): Promise<void> {
    const owner = beginSettingsOperation('read')
    if (!owner) return
    try {
      const data = await readJson<RagSettings>('/api/v1/rag/settings', token)
      if (data && isCurrentToken(token) && ownsSettingsOperation(owner)) settings.value = data
    } finally {
      finishSettingsOperation(owner)
    }
  }

  async function loadStatus(token = currentToken()): Promise<void> {
    const data = await readJson<unknown>('/api/v1/rag/status', token)
    if (data && isCurrentToken(token)) status.value = normalizeStatus(data)
  }

  async function loadSources(
    token = currentToken(),
    cursor: string | null = null,
    append = false
  ): Promise<void> {
    const data = await readJson<RagPage<RagSource>>(
      buildPagePath('/api/v1/rag/sources', cursor),
      token
    )
    if (!data || !isCurrentToken(token)) return
    const incoming = normalizeSources(data.items)
    sources.value = append ? mergeById(sources.value, incoming) : incoming
    sourceNextCursor.value = nullableString(data.nextCursor)
  }

  async function loadTasks(
    token = currentToken(),
    cursor: string | null = null,
    append = false
  ): Promise<void> {
    const data = await readJson<RagPage<RagTask>>(buildPagePath('/api/v1/rag/tasks', cursor), token)
    if (!data || !isCurrentToken(token)) return
    const incoming = normalizeTasks(data.items)
    tasks.value = append ? mergeById(tasks.value, incoming) : incoming
    taskNextCursor.value = nullableString(data.nextCursor)
  }

  async function loadMoreSources(): Promise<void> {
    if (!servicesStore.canLoadBusinessData || !sourceNextCursor.value || isLoadingMoreSources.value)
      return
    const token = currentToken()
    const cursor = sourceNextCursor.value
    isLoadingMoreSources.value = true
    sourceError.value = ''
    try {
      await loadSources(token, cursor, true)
    } catch (error) {
      if (isCurrentToken(token)) {
        sourceError.value = getRagErrorMessage(error, '继续读取知识来源失败，请手动重试。')
        integrationUnavailable.value = isRagIntegrationUnavailable(error)
      }
    } finally {
      if (isCurrentToken(token)) isLoadingMoreSources.value = false
    }
  }

  async function loadMoreTasks(): Promise<void> {
    if (!servicesStore.canLoadBusinessData || !taskNextCursor.value || isLoadingMoreTasks.value)
      return
    const token = currentToken()
    const cursor = taskNextCursor.value
    isLoadingMoreTasks.value = true
    taskError.value = ''
    try {
      await loadTasks(token, cursor, true)
    } catch (error) {
      if (isCurrentToken(token)) {
        taskError.value = getRagErrorMessage(error, '继续读取索引任务失败，请手动重试。')
        integrationUnavailable.value = isRagIntegrationUnavailable(error)
      }
    } finally {
      if (isCurrentToken(token)) isLoadingMoreTasks.value = false
    }
  }

  async function saveSettings(payload: RagSettingsInput): Promise<boolean> {
    if (!servicesStore.canLoadBusinessData || isSavingSettings.value) {
      settingsError.value = '本地业务服务尚未就绪，暂时无法保存知识库设置。'
      return false
    }
    invalidateReads()
    const owner = beginSettingsOperation('write')
    if (!owner) return false
    isSavingSettings.value = true
    settingsError.value = ''
    try {
      const saved = await requestJson<RagSettings>('/api/v1/rag/settings', {
        method: 'PUT',
        headers: jsonHeaders(),
        body: JSON.stringify(payload)
      })
      if (!ownsSettingsOperation(owner)) return false
      settings.value = saved
      void refreshStatusAndTasks()
      return true
    } catch (error) {
      if (!ownsSettingsOperation(owner)) return false
      settingsError.value = getRagErrorMessage(error, '保存知识库设置失败。')
      integrationUnavailable.value = isRagIntegrationUnavailable(error)
      return false
    } finally {
      if (finishSettingsOperation(owner)) isSavingSettings.value = false
    }
  }

  async function selectGlobalSources(): Promise<void> {
    if (isSelectingSources.value) return
    if (!servicesStore.canLoadBusinessData) {
      integrationUnavailable.value = true
      sourceError.value = '本地业务服务尚未就绪，暂时无法添加知识来源。'
      return
    }
    isSelectingSources.value = true
    sourceError.value = ''
    try {
      const selections = await window.api.knowledge.selectFiles()
      if (!selections.length) return
      for (const selection of selections) {
        const created = await requestJson<RagSource>('/api/v1/rag/sources', {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify({
            localPath: selection.path,
            displayName: selection.name,
            expectedSize: selection.size,
            expectedSha256: null
          })
        })
        upsertSource(created)
      }
      void refreshStatusAndTasks()
    } catch (error) {
      sourceError.value = getRagErrorMessage(error, '添加知识来源失败，未完成的操作不会自动重试。')
      integrationUnavailable.value = isRagIntegrationUnavailable(error)
    } finally {
      isSelectingSources.value = false
    }
  }

  async function deleteSource(sourceId: string): Promise<boolean> {
    if (deletingSourceIds.value.includes(sourceId)) return false
    if (!servicesStore.canLoadBusinessData) {
      integrationUnavailable.value = true
      sourceError.value = '本地业务服务尚未就绪，暂时无法删除知识来源。'
      return false
    }
    deletingSourceIds.value = [...deletingSourceIds.value, sourceId]
    sourceError.value = ''
    try {
      await requestJson<void>(`/api/v1/rag/sources/${encodeURIComponent(sourceId)}`, {
        method: 'DELETE'
      })
      sources.value = sources.value.filter((item) => item.id !== sourceId)
      void refreshStatusAndTasks()
      return true
    } catch (error) {
      sourceError.value = getRagErrorMessage(error, '删除知识来源失败，来源未更改。')
      integrationUnavailable.value = isRagIntegrationUnavailable(error)
      return false
    } finally {
      deletingSourceIds.value = deletingSourceIds.value.filter((id) => id !== sourceId)
    }
  }

  async function reindex(
    scope: 'global' | 'workspace' | 'all',
    workspaceId?: string
  ): Promise<void> {
    if (isReindexing.value) return
    if (!servicesStore.canLoadBusinessData) {
      integrationUnavailable.value = true
      taskError.value = '本地业务服务尚未就绪，暂时无法启动索引。'
      return
    }
    isReindexing.value = true
    taskError.value = ''
    try {
      const task = await requestJson<RagTask>('/api/v1/rag/reindex', {
        method: 'POST',
        headers: jsonHeaders(),
        body: JSON.stringify({ scope, workspaceId: workspaceId ?? null, reason: 'manual' })
      })
      upsertTask(task)
      void refreshStatusAndTasks()
    } catch (error) {
      taskError.value = getRagErrorMessage(error, '启动索引失败，操作不会自动重试。')
      integrationUnavailable.value = isRagIntegrationUnavailable(error)
    } finally {
      isReindexing.value = false
    }
  }

  async function cancelTask(taskId: string): Promise<void> {
    if (cancellingTaskIds.value.includes(taskId)) return
    if (!servicesStore.canLoadBusinessData) {
      integrationUnavailable.value = true
      taskError.value = '本地业务服务尚未就绪，暂时无法取消索引任务。'
      return
    }
    cancellingTaskIds.value = [...cancellingTaskIds.value, taskId]
    taskError.value = ''
    try {
      upsertTask(
        await requestJson<RagTask>(`/api/v1/rag/tasks/${encodeURIComponent(taskId)}/cancel`, {
          method: 'POST'
        })
      )
      void refreshStatusAndTasks()
    } catch (error) {
      taskError.value = getRagErrorMessage(error, '取消索引任务失败，任务状态未更改。')
      integrationUnavailable.value = isRagIntegrationUnavailable(error)
    } finally {
      cancellingTaskIds.value = cancellingTaskIds.value.filter((id) => id !== taskId)
    }
  }

  async function downloadLocalModel(modelId: string, revision: string): Promise<void> {
    if (isDownloadingLocalModel.value || !modelId || !revision) return
    if (!servicesStore.canLoadBusinessData) {
      integrationUnavailable.value = true
      taskError.value = '本地业务服务尚未就绪，暂时无法下载本地模型。'
      return
    }
    isDownloadingLocalModel.value = true
    taskError.value = ''
    try {
      upsertTask(
        await requestJson<RagTask>('/api/v1/rag/embedding/local-model/download', {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify({ modelId, revision })
        })
      )
      void refreshStatusAndTasks()
    } catch (error) {
      taskError.value = getRagErrorMessage(error, '下载本地模型失败，操作不会自动重试。')
      integrationUnavailable.value = isRagIntegrationUnavailable(error)
    } finally {
      isDownloadingLocalModel.value = false
    }
  }

  async function saveConversationEnabled(
    conversationId: string,
    enabled: boolean
  ): Promise<boolean> {
    if (!servicesStore.canLoadBusinessData) {
      conversationError.value = '本地业务服务尚未就绪，暂时无法保存会话知识检索设置。'
      return false
    }
    conversationSettingController?.abort()
    const controller = new AbortController()
    conversationSettingController = controller
    isSavingConversationSetting.value = true
    conversationError.value = ''
    try {
      await requestJson(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/rag-settings`,
        {
          method: 'PUT',
          headers: jsonHeaders(),
          body: JSON.stringify({ enabled }),
          signal: controller.signal
        }
      )
      if (conversationSettingController !== controller) return false
      return true
    } catch (error) {
      if (conversationSettingController !== controller || isAbortError(error)) return false
      conversationError.value = getRagErrorMessage(error, '保存会话知识检索设置失败。')
      integrationUnavailable.value = isRagIntegrationUnavailable(error)
      return false
    } finally {
      if (conversationSettingController === controller) {
        conversationSettingController = null
        isSavingConversationSetting.value = false
      }
    }
  }

  function cancelConversationSetting(): void {
    conversationSettingController?.abort()
    conversationSettingController = null
    isSavingConversationSetting.value = false
    conversationError.value = ''
  }

  function setDisableNextRetrieval(value: boolean): void {
    disableNextRetrieval.value = value
  }

  function consumeNextRagMode(): 'disabled' | undefined {
    if (!disableNextRetrieval.value) return undefined
    disableNextRetrieval.value = false
    return 'disabled'
  }

  function consumeSseEvent(data: unknown, conversationId: string, messageId?: string): boolean {
    if (!isRecord(data)) return false
    const kind = String(data.kind ?? '')
    if (
      kind !== 'rag_retrieval_started' &&
      kind !== 'rag_retrieval_completed' &&
      kind !== 'rag_retrieval_degraded'
    )
      return false
    const requestId = typeof data.requestId === 'string' ? data.requestId : ''
    if (!requestId) return true
    const existing = retrievalsByRequestId.value[requestId]
    const payloadConversationId = nullableString(data.conversationId)
    if (payloadConversationId && payloadConversationId !== conversationId) return true
    if (existing && existing.conversationId !== conversationId) return true
    const eventKey = `${requestId}:${kind}`
    if (retrievalEventKeys.has(eventKey)) return true
    if (existing && existing.status !== 'retrieving' && kind !== 'rag_retrieval_started')
      return true
    if (existing && existing.status !== 'retrieving' && kind === 'rag_retrieval_started')
      return true
    retrievalEventKeys.add(eventKey)

    if (kind === 'rag_retrieval_started') {
      retrievalsByRequestId.value[requestId] = {
        requestId,
        conversationId,
        status: 'retrieving',
        scopes: normalizeScopes(data.scopes),
        retrievalId: null,
        used: false,
        citations: [],
        candidateCount: 0,
        injectedChunkCount: 0,
        elapsedMs: null,
        code: null,
        message: null,
        retryable: false
      }
      return true
    }

    if (kind === 'rag_retrieval_completed') {
      const citations = data.used === true ? normalizeCitations(data.citations) : []
      retrievalsByRequestId.value[requestId] = {
        ...(existing ?? createRetrievalFallback(requestId, conversationId)),
        status: 'completed',
        retrievalId: nullableString(data.retrievalId),
        used: data.used === true,
        citations,
        candidateCount: numberOrZero(data.candidateCount),
        injectedChunkCount: numberOrZero(data.injectedChunkCount),
        elapsedMs: nullableNumber(data.elapsedMs),
        code: null,
        message: null,
        retryable: false
      }
      if (messageId) restoreMessageCitations(messageId, citations)
      return true
    }

    retrievalsByRequestId.value[requestId] = {
      ...(existing ?? createRetrievalFallback(requestId, conversationId)),
      status: 'degraded',
      used: false,
      citations: [],
      code: nullableString(data.code),
      message: '知识检索暂不可用，本次已继续普通聊天。服务恢复后可手动重新生成。',
      retryable: data.retryable === true
    }
    return true
  }

  function restoreMessageCitations(messageId: string, data: unknown): RagCitation[] {
    const citations = normalizeCitations(data)
    citationsByMessageId.value[messageId] = citations
    return citations
  }

  function invalidateReads(): void {
    generation += 1
    readControllers.forEach((controller) => controller.abort())
    readControllers.clear()
    isLoading.value = false
    isLoadingMoreSources.value = false
    isLoadingMoreTasks.value = false
    isRefreshingRuntime.value = false
  }

  async function readJson<T>(path: string, token: RagContextToken): Promise<T | null> {
    if (!isCurrentToken(token)) return null
    const controller = new AbortController()
    readControllers.add(controller)
    try {
      const data = await requestJson<T>(path, { signal: controller.signal })
      return isCurrentToken(token) ? data : null
    } catch (error) {
      if (isAbortError(error) || !isCurrentToken(token)) return null
      throw error
    } finally {
      readControllers.delete(controller)
    }
  }

  function currentToken(): RagContextToken {
    return { generation }
  }

  function isCurrentToken(token: RagContextToken): boolean {
    return token.generation === generation
  }

  function beginSettingsOperation(
    kind: RagSettingsOperationOwner['kind']
  ): RagSettingsOperationOwner | null {
    if (kind === 'read' && settingsOperationOwner?.kind === 'write') return null
    const owner = { id: ++settingsOperationId, kind }
    settingsOperationOwner = owner
    return owner
  }

  function ownsSettingsOperation(owner: RagSettingsOperationOwner): boolean {
    return settingsOperationOwner?.id === owner.id
  }

  function finishSettingsOperation(owner: RagSettingsOperationOwner): boolean {
    if (!ownsSettingsOperation(owner)) return false
    settingsOperationOwner = null
    return true
  }

  function upsertSource(source: RagSource): void {
    const normalized = normalizeSource(source)
    sources.value = [normalized, ...sources.value.filter((item) => item.id !== normalized.id)]
  }

  function upsertTask(task: RagTask): void {
    const normalized = normalizeTask(task)
    tasks.value = [normalized, ...tasks.value.filter((item) => item.id !== normalized.id)].sort(
      (left, right) =>
        right.updatedAt.localeCompare(left.updatedAt) || left.id.localeCompare(right.id)
    )
  }

  return {
    settings,
    status,
    sources,
    tasks,
    sourceNextCursor,
    taskNextCursor,
    retrievalsByRequestId,
    citationsByMessageId,
    activeRetrieval,
    disableNextRetrieval,
    isLoading,
    isSavingSettings,
    isSelectingSources,
    isLoadingMoreSources,
    isLoadingMoreTasks,
    isRefreshingRuntime,
    isReindexing,
    deletingSourceIds,
    cancellingTaskIds,
    isDownloadingLocalModel,
    isSavingConversationSetting,
    loadError,
    settingsError,
    sourceError,
    taskError,
    conversationError,
    integrationUnavailable,
    loadControlPlane,
    refreshStatusAndTasks,
    loadMoreSources,
    loadMoreTasks,
    saveSettings,
    selectGlobalSources,
    deleteSource,
    reindex,
    cancelTask,
    downloadLocalModel,
    saveConversationEnabled,
    cancelConversationSetting,
    setDisableNextRetrieval,
    consumeNextRagMode,
    consumeSseEvent,
    restoreMessageCitations,
    invalidateReads
  }
})

async function requestJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  useServicesStore().assertBusinessReady()
  let response: Response
  try {
    response = await fetch(`${businessApiBaseUrl}${path}`, init)
  } catch (error) {
    if (isAbortError(error)) throw error
    throw new RagApiError(0, 'network_error')
  }
  if (!response.ok) throw await toRagApiError(response)
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

async function toRagApiError(response: Response): Promise<RagApiError> {
  let data: RagApiErrorBody = {}
  try {
    data = (await response.json()) as RagApiErrorBody
  } catch {
    data = {}
  }
  const detail = isRecord(data.detail) ? data.detail : {}
  return new RagApiError(
    response.status,
    data.code || stringOrEmpty(detail.code) || 'unknown_error',
    data.message || stringOrEmpty(detail.message) || undefined
  )
}

class RagApiError extends Error {
  readonly status: number
  readonly code: string
  readonly remoteMessage?: string

  constructor(status: number, code: string, remoteMessage?: string) {
    super(code)
    this.name = 'RagApiError'
    this.status = status
    this.code = code
    this.remoteMessage = remoteMessage
  }
}

function getRagErrorMessage(error: unknown, fallback: string): string {
  if (!(error instanceof RagApiError)) return fallback
  if (error.status === 502 || error.status === 503)
    return '集成未就绪，知识库服务暂不可用，请稍后手动重试。'
  const messages: Record<string, string> = {
    network_error: '本地业务服务暂不可用，请稍后手动重试。',
    rag_invalid_settings: '知识库设置无效，请检查供应商、模型和检索参数。',
    rag_unsupported_source: '该文件类型暂不支持建立知识索引。',
    rag_source_too_large: '来源文件超过大小限制，未添加到知识库。',
    rag_workspace_out_of_bounds: '路径超出当前工作区，已拒绝索引。',
    rag_source_not_found: '知识来源已不存在，请刷新列表。',
    rag_task_not_found: '索引任务已不存在，请刷新任务列表。',
    rag_task_not_cancellable: '任务已经结束，不能取消。',
    rag_generation_conflict: '活动索引代次已经变化，请刷新状态后重试。',
    rag_local_model_unavailable: '当前版本没有已验证的本地 Embedding 模型。',
    rag_scale_limit_exceeded: '已达到 50,000 个文件或 500,000 个分块的索引上限。',
    rag_embedding_not_configured: 'Embedding 尚未配置完成，请检查密钥、模型或下载状态。',
    rag_service_starting: '集成未就绪，知识库服务正在启动，请稍后手动重试。',
    rag_service_unavailable: '集成未就绪，知识库服务暂不可用；聊天仍可继续。',
    rag_index_unavailable: '知识索引暂不可用，请检查状态并手动重建。'
  }
  if (error.status === 404 && error.code === 'unknown_error')
    return '知识库资源不存在，请刷新后重试。'
  return messages[error.code] ?? error.remoteMessage ?? fallback
}

function isRagIntegrationUnavailable(error: unknown): boolean {
  return (
    error instanceof RagApiError &&
    (error.status === 502 ||
      error.status === 503 ||
      error.code === 'network_error' ||
      error.code === 'rag_service_starting' ||
      error.code === 'rag_service_unavailable')
  )
}

function normalizeStatus(data: unknown): RagStatus {
  const source = isRecord(data) ? data : {}
  return {
    availability: normalizeAvailability(source.availability),
    reasonCode: nullableString(source.reasonCode),
    activeWorkspaceId: nullableString(source.activeWorkspaceId),
    globalGeneration: normalizeGeneration(source.globalGeneration),
    workspaceGeneration: normalizeGeneration(source.workspaceGeneration),
    queuedTaskCount: numberOrZero(source.queuedTaskCount),
    runningTask: isRecord(source.runningTask) ? normalizeTask(source.runningTask) : null,
    indexedFileCount: numberOrZero(source.indexedFileCount),
    indexedChunkCount: numberOrZero(source.indexedChunkCount),
    limits: normalizeLimits(source.limits),
    updatedAt: stringOrEmpty(source.updatedAt)
  }
}

function normalizeGeneration(data: unknown): RagGenerationSummary | null {
  if (!isRecord(data)) return null
  return {
    id: stringOrEmpty(data.id),
    scope: data.scope === 'workspace' ? 'workspace' : 'global',
    workspaceId: nullableString(data.workspaceId),
    status: normalizeGenerationStatus(data.status),
    fileCount: numberOrZero(data.fileCount),
    chunkCount: numberOrZero(data.chunkCount),
    updatedAt: stringOrEmpty(data.updatedAt)
  }
}

function normalizeLimits(data: unknown): RagLimits {
  const source = isRecord(data) ? data : {}
  return {
    maxFiles: numberOrZero(source.maxFiles),
    maxChunks: numberOrZero(source.maxChunks)
  }
}

function buildPagePath(path: string, cursor: string | null): string {
  const params = new URLSearchParams({ limit: '50' })
  if (cursor) params.set('cursor', cursor)
  return `${path}?${params.toString()}`
}

function mergeById<T extends { id: string }>(current: T[], incoming: T[]): T[] {
  const incomingIds = new Set(incoming.map((item) => item.id))
  return [...current.filter((item) => !incomingIds.has(item.id)), ...incoming]
}

function normalizeSources(data: unknown): RagSource[] {
  return Array.isArray(data) ? data.filter(isRecord).map(normalizeSource) : []
}

function normalizeSource(data: unknown): RagSource {
  const source = isRecord(data) ? data : {}
  return {
    id: stringOrEmpty(source.id),
    scope: 'global',
    displayName: safeCitationDisplayName(source.displayName) || '未命名来源',
    mediaType: stringOrEmpty(source.mediaType),
    size: numberOrZero(source.size),
    contentSha256: stringOrEmpty(source.contentSha256),
    status: normalizeSourceStatus(source.status),
    errorCode: nullableString(source.errorCode),
    createdAt: stringOrEmpty(source.createdAt),
    updatedAt: stringOrEmpty(source.updatedAt)
  }
}

function normalizeTasks(data: unknown): RagTask[] {
  return Array.isArray(data) ? data.filter(isRecord).map(normalizeTask) : []
}

function normalizeTask(data: unknown): RagTask {
  const source = isRecord(data) ? data : {}
  const progress = isRecord(source.progress) ? source.progress : {}
  return {
    id: stringOrEmpty(source.id),
    kind: normalizeTaskKind(source.kind),
    scope: normalizeTaskScope(source.scope),
    workspaceId: nullableString(source.workspaceId),
    generationId: nullableString(source.generationId),
    status: normalizeTaskStatus(source.status),
    progress: {
      phase: stringOrEmpty(progress.phase),
      scannedFiles: numberOrZero(progress.scannedFiles),
      indexedFiles: numberOrZero(progress.indexedFiles),
      skippedFiles: numberOrZero(progress.skippedFiles),
      chunks: numberOrZero(progress.chunks),
      bytes: numberOrZero(progress.bytes),
      totalEstimate: nullableNumber(progress.totalEstimate)
    },
    errorCode: nullableString(source.errorCode),
    errorMessage: nullableString(source.errorMessage),
    resumable: source.resumable === true,
    createdAt: stringOrEmpty(source.createdAt),
    startedAt: nullableString(source.startedAt),
    finishedAt: nullableString(source.finishedAt),
    updatedAt: stringOrEmpty(source.updatedAt)
  }
}

function normalizeCitations(data: unknown): RagCitation[] {
  if (!Array.isArray(data)) return []
  return data.filter(isRecord).map((source) => ({
    citationId: stringOrEmpty(source.citationId),
    sourceId: stringOrEmpty(source.sourceId),
    sourceScope: source.sourceScope === 'workspace' ? 'workspace' : 'global',
    displayName: safeCitationDisplayName(source.displayName),
    relativePath: safeRelativePath(source.relativePath),
    page: nullableNumber(source.page),
    lineStart: nullableNumber(source.lineStart),
    lineEnd: nullableNumber(source.lineEnd),
    section: sanitizeCitationText(source.section),
    chunkId: stringOrEmpty(source.chunkId),
    contentSha256: stringOrEmpty(source.contentSha256),
    score: numberOrZero(source.score),
    excerpt: sanitizeCitationText(source.excerpt, 240)
  }))
}

export function formatRagCitationLocation(citation: RagCitation): string {
  const parts: string[] = []
  const relativePath = safeRelativePath(citation.relativePath)
  const section = sanitizeCitationText(citation.section)
  if (relativePath) parts.push(relativePath)
  if (citation.page !== null) parts.push(`第 ${citation.page} 页`)
  if (citation.lineStart !== null) {
    parts.push(
      citation.lineEnd !== null && citation.lineEnd !== citation.lineStart
        ? `第 ${citation.lineStart}-${citation.lineEnd} 行`
        : `第 ${citation.lineStart} 行`
    )
  }
  if (section) parts.push(section)
  return parts.join(' · ')
}

function createRetrievalFallback(requestId: string, conversationId: string): RagRetrievalState {
  return {
    requestId,
    conversationId,
    status: 'retrieving',
    scopes: [],
    retrievalId: null,
    used: false,
    citations: [],
    candidateCount: 0,
    injectedChunkCount: 0,
    elapsedMs: null,
    code: null,
    message: null,
    retryable: false
  }
}

function normalizeScopes(value: unknown): Array<'workspace' | 'global'> {
  if (!Array.isArray(value)) return []
  return value.filter((scope): scope is 'workspace' | 'global' =>
    ['workspace', 'global'].includes(String(scope))
  )
}

function safeRelativePath(value: unknown): string | null {
  if (typeof value !== 'string' || !value.trim()) return null
  const normalized = value.replace(/\\/g, '/')
  if (normalized.startsWith('/') || /^[a-zA-Z]:\//.test(normalized)) return null
  return normalized.split('/').includes('..') ? null : normalized
}

function safeCitationDisplayName(value: unknown): string {
  const normalized = stringOrEmpty(value).trim().replace(/\\/g, '/')
  return normalized.split('/').filter(Boolean).at(-1) || '知识来源'
}

const hiddenCitationPath = '[路径已隐藏]'
const posixRootSegments = new Set([
  'Applications',
  'Library',
  'System',
  'Users',
  'Volumes',
  'bin',
  'dev',
  'etc',
  'home',
  'media',
  'mnt',
  'opt',
  'private',
  'proc',
  'root',
  'run',
  'sbin',
  'tmp',
  'usr',
  'var'
])

export function sanitizeCitationText(value: unknown, maxLength?: number): string | null {
  if (typeof value !== 'string') return null
  const sanitized = redactCitationPaths(value)
    .replace(/\b(api[_-]?key|token|secret|password)\s*[:=]\s*[^\s,;]+/gi, '$1=[敏感内容已隐藏]')
    .trim()
  const limited = maxLength === undefined ? sanitized : sanitized.slice(0, maxLength)
  return limited || null
}

function redactCitationPaths(value: string): string {
  return value
    .replace(
      /\\\\[^\\/\s"'<>，。；;：:()（）]+[\\/][^\s"'<>，。；;：:()（）]+/g,
      hiddenCitationPath
    )
    .replace(
      /\/\/[^/\s"'<>，。；;：:()（）]+\/[^\s"'<>，。；;：:()（）]+/g,
      (candidate, offset: number, source: string) =>
        source[offset - 1] === ':' ? candidate : hiddenCitationPath
    )
    .replace(/\b[a-zA-Z]:[\\/][^\s"'<>，。；;：:()（）]+/g, hiddenCitationPath)
    .replace(/\/(?!\/)[^\s"'<>，。；;：:()（）]+/g, (candidate, offset: number, source: string) => {
      if (source[offset - 1] === '/') return candidate
      const firstSegment = candidate.slice(1).split(/[\\/]/, 1)[0]
      const previousCharacter = source[offset - 1] ?? ''
      const isEmbeddedInRelativeToken = /[\p{L}\p{N}._-]/u.test(previousCharacter)
      return !isEmbeddedInRelativeToken || posixRootSegments.has(firstSegment)
        ? hiddenCitationPath
        : candidate
    })
}

function normalizeAvailability(value: unknown): RagAvailability {
  return ['disabled', 'not_ready', 'ready', 'degraded', 'unavailable'].includes(String(value))
    ? (value as RagAvailability)
    : 'not_ready'
}

function normalizeSourceStatus(value: unknown): RagSourceStatus {
  return ['pending', 'indexed', 'failed', 'deleted'].includes(String(value))
    ? (value as RagSourceStatus)
    : 'failed'
}

function normalizeTaskStatus(value: unknown): RagTaskStatus {
  return ['queued', 'running', 'succeeded', 'failed', 'cancelled', 'interrupted'].includes(
    String(value)
  )
    ? (value as RagTaskStatus)
    : 'interrupted'
}

function normalizeTaskKind(value: unknown): RagTaskKind {
  return ['index', 'rebuild', 'repair', 'local_model_download'].includes(String(value))
    ? (value as RagTaskKind)
    : 'index'
}

function normalizeTaskScope(value: unknown): RagTaskScope {
  return ['global', 'workspace', 'all', 'local_model'].includes(String(value))
    ? (value as RagTaskScope)
    : 'global'
}

function normalizeGenerationStatus(value: unknown): RagGenerationSummary['status'] {
  return ['ready', 'active', 'retired', 'corrupt'].includes(String(value))
    ? (value as RagGenerationSummary['status'])
    : 'corrupt'
}

function jsonHeaders(): HeadersInit {
  return { 'Content-Type': 'application/json' }
}

function isAbortError(error: unknown): boolean {
  return error instanceof Error && error.name === 'AbortError'
}

function nullableString(value: unknown): string | null {
  return typeof value === 'string' ? value : null
}

function stringOrEmpty(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function nullableNumber(value: unknown): number | null {
  return Number.isFinite(value) ? Number(value) : null
}

function numberOrZero(value: unknown): number {
  return Number.isFinite(value) ? Number(value) : 0
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value && typeof value === 'object' && !Array.isArray(value))
}
