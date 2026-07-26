import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
// @ts-expect-error 零依赖聚焦测试由 Node 直接加载真实 store，需要显式扩展名。
import { useServicesStore } from './services.ts'

export type TerminalJobStatus = 'running' | 'succeeded' | 'failed' | 'killed' | 'interrupted'
export type TerminalStreamStatus =
  'idle' | 'connecting' | 'connected' | 'reconnecting' | 'disconnected' | 'integration_unavailable'

export interface TerminalJob {
  id: string
  runId: string | null
  conversationId: string
  status: TerminalJobStatus
  displayCommand: string
  commandPreview: string
  cwdRelative: string | null
  exitCode: number | null
  durationMs: number | null
  canStop: boolean
  canRerun: boolean
  rerunBlockReason: string | null
  rerunFromJobId: string | null
  createdAt: number
  updatedAt: number
  startedAt: number | null
  finishedAt: number | null
  output: string
  outputCursor: number
  truncated: boolean
}

interface CommandJobOutputOut {
  jobId: string
  cursor: number
  output: string
  truncated: boolean
}

interface CommandJobsPublicEvent {
  kind:
    'command_jobs_snapshot' | 'command_job_started' | 'command_job_output' | 'command_job_status'
  conversationId: string
  eventCursor: number
  reset?: boolean
  jobs?: unknown[]
  jobId?: string
  job?: unknown
  output?: string
  outputCursor?: number
  truncated?: boolean
}

interface ApiErrorBody {
  code?: string
}

export interface TerminalSseEvent {
  eventName: string
  data: unknown
}

export interface TerminalRerunConfirmation {
  jobId: string
  conversationId: string
  requestId: string
}

export function formatTerminalTranscript(
  job: Pick<TerminalJob, 'commandPreview' | 'output'>
): string {
  const commandLine = `$ ${job.commandPreview}`
  return job.output ? `${commandLine}\n${job.output}` : commandLine
}

interface ContextToken {
  generation: number
  conversationId: string
}

const businessApiBaseUrl = 'http://127.0.0.1:8000'
const reconnectDelays = [1000, 2000, 5000, 10000]

export const useTerminalJobsStore = defineStore('terminalJobs', () => {
  const servicesStore = useServicesStore()
  const activeConversationId = ref('')
  const jobsById = ref<Record<string, TerminalJob>>({})
  const jobOrder = ref<string[]>([])
  const selectedJobId = ref<string | null>(null)
  const isPanelOpen = ref(false)
  const isLoading = ref(false)
  const listError = ref('')
  const outputError = ref('')
  const operationError = ref('')
  const streamError = ref('')
  const streamStatus = ref<TerminalStreamStatus>('idle')
  const eventCursor = ref(0)
  const stoppingJobIds = ref<string[]>([])
  const rerunningJobIds = ref<string[]>([])
  const rerunConfirmation = ref<TerminalRerunConfirmation | null>(null)

  let contextGeneration = 0
  let listRequestId = 0
  let outputRequestSequence = 0
  const outputRequestIds = new Map<string, number>()
  let streamController: AbortController | null = null
  let listController: AbortController | null = null
  const outputControllers = new Map<string, AbortController>()
  const operationControllers = new Map<string, AbortController>()
  let reconnectTimer: number | null = null
  let reconciliationTimer: number | null = null
  let reconnectAttempt = 0
  let isReconciling = false

  const jobs = computed(() =>
    jobOrder.value.map((id) => jobsById.value[id]).filter((job): job is TerminalJob => Boolean(job))
  )
  const selectedJob = computed(() =>
    selectedJobId.value ? (jobsById.value[selectedJobId.value] ?? null) : null
  )
  const runningJobs = computed(() => jobs.value.filter((job) => job.status === 'running'))
  const runningCount = computed(() => runningJobs.value.length)
  const integrationReady = computed(() => servicesStore.canLoadBusinessData)

  async function activateConversation(conversationId: string, force = false): Promise<void> {
    if (!conversationId) {
      suspend('请先选择会话。')
      return
    }
    if (!force && activeConversationId.value === conversationId) return

    invalidateContext()
    activeConversationId.value = conversationId
    jobsById.value = {}
    jobOrder.value = []
    selectedJobId.value = null
    eventCursor.value = 0
    streamStatus.value = 'idle'
    clearErrors()

    if (!servicesStore.canLoadBusinessData) {
      streamStatus.value = 'integration_unavailable'
      listError.value = '集成未就绪，请等待本地业务服务恢复。'
      return
    }

    const token = currentToken()
    const listLoaded = await loadJobs(token)
    if (!listLoaded || !isCurrentToken(token)) return
    await hydrateChatOutputs(token)
    if (isCurrentToken(token) && isPanelOpen.value) void connectStream(token)
  }

  function suspend(message = '集成未就绪，请等待本地业务服务恢复。'): void {
    invalidateContext()
    streamStatus.value = 'integration_unavailable'
    listError.value = message
  }

  function deactivate(): void {
    invalidateContext()
    activeConversationId.value = ''
    jobsById.value = {}
    jobOrder.value = []
    selectedJobId.value = null
    eventCursor.value = 0
    isPanelOpen.value = false
    streamStatus.value = 'idle'
    clearErrors()
  }

  async function openPanel(): Promise<void> {
    isPanelOpen.value = true
    if (!activeConversationId.value) return
    await activateConversation(activeConversationId.value, true)
  }

  function closePanel(): void {
    isPanelOpen.value = false
    stopStreamAndTimers()
    streamStatus.value = 'idle'
  }

  function togglePanel(): void {
    if (isPanelOpen.value) closePanel()
    else void openPanel()
  }

  async function refresh(): Promise<void> {
    if (!activeConversationId.value || isLoading.value) return
    await activateConversation(activeConversationId.value, true)
  }

  function selectJob(jobId: string): void {
    if (!jobsById.value[jobId]) return
    selectedJobId.value = jobId
    void loadOutput(jobId, jobsById.value[jobId].outputCursor)
  }

  function openJob(jobId: string): void {
    if (!jobsById.value[jobId]) return
    isPanelOpen.value = true
    selectJob(jobId)
    const token = currentToken()
    if (isCurrentToken(token)) void connectStream(token)
  }

  function beginRerunConfirmation(jobId: string): void {
    const job = jobsById.value[jobId]
    if (!job || !job.canRerun || job.status === 'running') return
    if (
      rerunConfirmation.value?.jobId === jobId &&
      rerunConfirmation.value.conversationId === activeConversationId.value
    )
      return
    rerunConfirmation.value = {
      jobId,
      conversationId: activeConversationId.value,
      requestId: crypto.randomUUID()
    }
  }

  function cancelRerunConfirmation(): void {
    rerunConfirmation.value = null
  }

  async function confirmRerun(): Promise<boolean> {
    const confirmation = rerunConfirmation.value
    if (
      !confirmation ||
      confirmation.conversationId !== activeConversationId.value ||
      !jobsById.value[confirmation.jobId]
    ) {
      rerunConfirmation.value = null
      return false
    }
    const success = await rerunJob(confirmation.jobId, confirmation.requestId)
    if (success && rerunConfirmation.value?.requestId === confirmation.requestId) {
      rerunConfirmation.value = null
    }
    return success
  }

  async function loadJobs(token = currentToken()): Promise<boolean> {
    if (!isCurrentToken(token) || !servicesStore.canLoadBusinessData) return false
    listController?.abort()
    const controller = new AbortController()
    listController = controller
    const requestId = ++listRequestId
    isLoading.value = true
    listError.value = ''

    try {
      const data = await requestJson<unknown[]>(
        `/api/v1/conversations/${encodeURIComponent(token.conversationId)}/command-jobs`,
        { signal: controller.signal }
      )
      if (!isCurrentListRequest(token, requestId, controller)) return false
      const normalized = Array.isArray(data)
        ? data.map(normalizeJob).filter((job): job is TerminalJob => Boolean(job))
        : []
      mergeJobList(normalized)
      listError.value = ''
      return true
    } catch (error) {
      if (!isCurrentListRequest(token, requestId, controller) || isAbortError(error)) return false
      listError.value = getReadError(error, '读取终端任务失败。')
      if (isIntegrationUnavailable(error)) streamStatus.value = 'integration_unavailable'
      return false
    } finally {
      if (isCurrentListRequest(token, requestId, controller)) isLoading.value = false
      if (listController === controller) listController = null
    }
  }

  async function loadOutput(jobId: string, cursor?: number): Promise<void> {
    const token = currentToken()
    const job = jobsById.value[jobId]
    if (!job || !isCurrentToken(token) || !servicesStore.canLoadBusinessData) return
    outputControllers.get(jobId)?.abort()
    const controller = new AbortController()
    outputControllers.set(jobId, controller)
    const requestId = ++outputRequestSequence
    outputRequestIds.set(jobId, requestId)
    const requestedCursor = Math.max(0, cursor ?? job.outputCursor)
    outputError.value = ''

    try {
      const data = await requestJson<CommandJobOutputOut>(
        `/api/v1/command-jobs/${encodeURIComponent(jobId)}/output?cursor=${encodeURIComponent(String(requestedCursor))}`,
        { signal: controller.signal }
      )
      if (!isCurrentOutputRequest(token, jobId, requestId, controller)) return
      if (data.truncated && requestedCursor > 0) {
        outputControllers.delete(jobId)
        await loadOutput(jobId, 0)
        return
      }
      mergeOutput(jobId, data.output, data.cursor, data.truncated, requestedCursor === 0)
    } catch (error) {
      if (!isCurrentOutputRequest(token, jobId, requestId, controller) || isAbortError(error))
        return
      if (
        error instanceof TerminalApiError &&
        error.code === 'invalid_output_cursor' &&
        requestedCursor > 0
      ) {
        outputControllers.delete(jobId)
        await loadOutput(jobId, 0)
        return
      }
      outputError.value = getReadError(error, '读取任务输出失败。')
    } finally {
      if (outputControllers.get(jobId) === controller) outputControllers.delete(jobId)
    }
  }

  async function stopJob(jobId: string): Promise<void> {
    const job = jobsById.value[jobId]
    if (!job || job.status !== 'running' || !job.canStop || stoppingJobIds.value.includes(jobId))
      return
    if (!servicesStore.canUseAi) {
      operationError.value = servicesStore.aiUnavailableMessage
      return
    }

    const token = currentToken()
    const controller = new AbortController()
    operationControllers.set(`stop:${jobId}`, controller)
    stoppingJobIds.value = [...stoppingJobIds.value, jobId]
    operationError.value = ''
    try {
      const updated = normalizeJob(
        await requestJson<unknown>(`/api/v1/command-jobs/${encodeURIComponent(jobId)}/kill`, {
          method: 'POST',
          signal: controller.signal
        })
      )
      if (!updated || !isCurrentOperation(token, `stop:${jobId}`, controller)) return
      upsertJob(updated)
    } catch (error) {
      if (!isCurrentOperation(token, `stop:${jobId}`, controller) || isAbortError(error)) return
      operationError.value = getWriteError(error, '终止任务失败，任务状态未更改。')
    } finally {
      if (operationControllers.get(`stop:${jobId}`) === controller) {
        operationControllers.delete(`stop:${jobId}`)
        stoppingJobIds.value = stoppingJobIds.value.filter((id) => id !== jobId)
      }
    }
  }

  async function rerunJob(jobId: string, requestId: string): Promise<boolean> {
    const job = jobsById.value[jobId]
    if (!job || !job.canRerun || job.status === 'running' || rerunningJobIds.value.includes(jobId))
      return false
    if (!servicesStore.canUseAi) {
      operationError.value = servicesStore.aiUnavailableMessage
      return false
    }

    const token = currentToken()
    const operationKey = `rerun:${jobId}`
    const controller = new AbortController()
    operationControllers.set(operationKey, controller)
    rerunningJobIds.value = [...rerunningJobIds.value, jobId]
    operationError.value = ''
    try {
      const created = normalizeJob(
        await requestJson<unknown>(`/api/v1/command-jobs/${encodeURIComponent(jobId)}/rerun`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ requestId, confirmed: true }),
          signal: controller.signal
        })
      )
      if (!created || !isCurrentOperation(token, operationKey, controller)) return false
      upsertJob(created)
      selectedJobId.value = created.id
      return true
    } catch (error) {
      if (!isCurrentOperation(token, operationKey, controller) || isAbortError(error)) return false
      operationError.value = getWriteError(error, '重新运行失败，原任务保持不变。')
      if (error instanceof TerminalApiError && error.code === 'command_job_not_found') {
        await loadJobs(token)
      }
      return false
    } finally {
      if (operationControllers.get(operationKey) === controller) {
        operationControllers.delete(operationKey)
        rerunningJobIds.value = rerunningJobIds.value.filter((id) => id !== jobId)
      }
    }
  }

  function consumeStreamPayload(payload: unknown): void {
    const token = currentToken()
    if (!isCurrentToken(token) || !isRecord(payload)) return
    const event = payload as unknown as CommandJobsPublicEvent
    if (event.conversationId !== token.conversationId || !Number.isFinite(event.eventCursor)) return
    if (event.eventCursor <= eventCursor.value) return

    if (event.kind === 'command_jobs_snapshot') {
      if (!event.reset || !Array.isArray(event.jobs)) return
      const snapshotJobs = event.jobs
        .map(normalizeJob)
        .filter((job): job is TerminalJob => Boolean(job))
      mergeJobList(snapshotJobs)
      eventCursor.value = event.eventCursor
      return
    }

    if (event.kind === 'command_job_started' || event.kind === 'command_job_status') {
      const job = normalizeJob(event.job)
      if (!job || job.conversationId !== token.conversationId) return
      upsertJob(job)
      if (event.kind === 'command_job_started') selectedJobId.value = job.id
      eventCursor.value = event.eventCursor
      return
    }

    if (event.kind === 'command_job_output' && typeof event.jobId === 'string') {
      ensurePlaceholderJob(event.jobId, token.conversationId)
      if (event.truncated === true) {
        const job = jobsById.value[event.jobId]
        if (job) jobsById.value[event.jobId] = { ...job, truncated: true }
        eventCursor.value = event.eventCursor
        void loadOutput(event.jobId, 0)
        return
      }
      mergeOutput(
        event.jobId,
        typeof event.output === 'string' ? event.output : '',
        numberOrZero(event.outputCursor),
        false,
        false
      )
      eventCursor.value = event.eventCursor
    }
  }

  function consumeChatCommandEvent(payload: unknown, conversationId: string): boolean {
    if (!isRecord(payload)) return false
    const kind = String(payload.kind ?? '')
    if (!['command_job_started', 'command_job_output', 'command_job_status'].includes(kind)) {
      return false
    }
    if (!conversationId || conversationId !== activeConversationId.value) return true

    if (kind === 'command_job_started' || kind === 'command_job_status') {
      const source = isRecord(payload.job) ? payload.job : payload
      const job = normalizeJob({ ...source, conversationId })
      if (!job) return true
      upsertJob(job)
      if (kind === 'command_job_started') selectedJobId.value = job.id
      return true
    }

    const jobId = typeof payload.jobId === 'string' ? payload.jobId : String(payload.id ?? '')
    if (!jobId) return true
    ensurePlaceholderJob(jobId, conversationId)
    if (payload.truncated === true) {
      const job = jobsById.value[jobId]
      if (job) jobsById.value[jobId] = { ...job, truncated: true }
      void loadOutput(jobId, 0)
      return true
    }
    mergeOutput(
      jobId,
      typeof payload.output === 'string'
        ? payload.output
        : typeof payload.delta === 'string'
          ? payload.delta
          : '',
      numberOrZero(payload.outputCursor ?? payload.cursor),
      false,
      false
    )
    return true
  }

  async function connectStream(token = currentToken()): Promise<void> {
    if (
      !isPanelOpen.value ||
      !isCurrentToken(token) ||
      !servicesStore.canLoadBusinessData ||
      streamController
    ) {
      return
    }
    clearReconnectTimer()
    const controller = new AbortController()
    streamController = controller
    streamStatus.value = reconnectAttempt > 0 ? 'reconnecting' : 'connecting'

    try {
      const response = await fetch(
        `${businessApiBaseUrl}/api/v1/conversations/${encodeURIComponent(token.conversationId)}/command-jobs/stream?cursor=${encodeURIComponent(String(eventCursor.value))}`,
        { headers: { Accept: 'text/event-stream' }, signal: controller.signal }
      )
      if (!response.ok) throw await toApiError(response)
      if (!response.body) throw new TerminalApiError(503, 'command_job_stream_unavailable')
      if (!isCurrentStream(token, controller)) return

      streamStatus.value = 'connected'
      streamError.value = ''
      reconnectAttempt = 0
      stopReconciliationPolling()
      await readEventStream(response.body, (eventName, data) => {
        if (!isCurrentStream(token, controller)) return
        if (eventName === 'error') {
          const code = isRecord(data) ? String(data.code ?? '') : ''
          throw new TerminalStreamError(code || 'command_job_stream_unavailable')
        }
        if (eventName === 'message') consumeStreamPayload(data)
      })
      if (isCurrentStream(token, controller))
        throw new TerminalStreamError('command_job_stream_disconnected')
    } catch (error) {
      if (!isCurrentStream(token, controller) || isAbortError(error)) return
      handleStreamFailure(error, token)
    } finally {
      if (streamController === controller) streamController = null
    }
  }

  function handleStreamFailure(error: unknown, token: ContextToken): void {
    const code =
      error instanceof TerminalStreamError || error instanceof TerminalApiError ? error.code : ''
    streamError.value = getStreamError(code)
    if (isIntegrationUnavailable(error)) {
      streamStatus.value = 'integration_unavailable'
      stopReconciliationPolling()
      return
    }
    streamStatus.value = 'disconnected'
    startReconciliationPolling(token)
    void recoverStreamState(token)
    scheduleReconnect(token)
  }

  async function recoverStreamState(token: ContextToken): Promise<void> {
    await loadJobs(token)
    if (isCurrentToken(token)) await reconcileRunningJobs(token)
  }

  function scheduleReconnect(token: ContextToken): void {
    if (!isPanelOpen.value || !isCurrentToken(token) || reconnectTimer !== null) return
    const delay = reconnectDelays[Math.min(reconnectAttempt, reconnectDelays.length - 1)]
    reconnectAttempt += 1
    reconnectTimer = window.setTimeout(() => {
      reconnectTimer = null
      if (isCurrentToken(token)) void connectStream(token)
    }, delay)
  }

  function startReconciliationPolling(token: ContextToken): void {
    if (reconciliationTimer !== null || !isCurrentToken(token)) return
    reconciliationTimer = window.setInterval(() => {
      if (streamStatus.value !== 'connected' && isCurrentToken(token))
        void reconcileRunningJobs(token)
    }, 2000)
  }

  async function reconcileRunningJobs(token: ContextToken): Promise<void> {
    if (isReconciling || !isCurrentToken(token) || !servicesStore.canLoadBusinessData) return
    isReconciling = true
    try {
      for (const job of runningJobs.value) {
        if (!isCurrentToken(token)) return
        try {
          const detail = normalizeJob(
            await requestJson<unknown>(`/api/v1/command-jobs/${encodeURIComponent(job.id)}`)
          )
          if (detail && isCurrentToken(token)) upsertJob(detail)
          if (isCurrentToken(token)) await loadOutput(job.id, jobsById.value[job.id]?.outputCursor)
        } catch {
          // 断线对账保留现有状态，下一轮或 SSE 恢复后继续校准。
        }
      }
    } finally {
      isReconciling = false
    }
  }

  async function hydrateChatOutputs(token: ContextToken): Promise<void> {
    for (const id of jobOrder.value) {
      if (!isCurrentToken(token)) return
      await loadOutput(id, 0)
    }
  }

  function mergeJobList(incoming: TerminalJob[]): void {
    const nextIds = incoming.map((job) => job.id)
    const next: Record<string, TerminalJob> = {}
    for (const job of incoming) {
      const existing = jobsById.value[job.id]
      next[job.id] = mergeJob(existing, job)
    }
    jobsById.value = next
    jobOrder.value = nextIds.sort((leftId, rightId) => {
      const left = next[leftId]
      const right = next[rightId]
      return right.updatedAt - left.updatedAt || left.id.localeCompare(right.id)
    })
    if (!selectedJobId.value || !next[selectedJobId.value])
      selectedJobId.value = jobOrder.value[0] ?? null
  }

  function upsertJob(job: TerminalJob): void {
    if (job.conversationId !== activeConversationId.value) return
    const existing = jobsById.value[job.id]
    jobsById.value[job.id] = mergeJob(existing, job)
    if (!jobOrder.value.includes(job.id)) jobOrder.value = [...jobOrder.value, job.id]
    jobOrder.value = [...jobOrder.value].sort((leftId, rightId) => {
      const left = jobsById.value[leftId]
      const right = jobsById.value[rightId]
      return right.updatedAt - left.updatedAt || left.id.localeCompare(right.id)
    })
    if (!selectedJobId.value) selectedJobId.value = job.id
  }

  function mergeOutput(
    jobId: string,
    output: string,
    cursor: number,
    truncated: boolean,
    reset: boolean
  ): void {
    const job = jobsById.value[jobId]
    if (!job) return
    if (truncated || reset) {
      jobsById.value[jobId] = {
        ...job,
        output,
        outputCursor: Math.max(0, cursor),
        truncated: truncated || job.truncated
      }
      return
    }
    if (cursor <= job.outputCursor) return
    jobsById.value[jobId] = {
      ...job,
      output: `${job.output}${output}`,
      outputCursor: cursor
    }
  }

  function ensurePlaceholderJob(jobId: string, conversationId: string): void {
    if (jobsById.value[jobId]) return
    upsertJob({
      id: jobId,
      runId: null,
      conversationId,
      status: 'running',
      displayCommand: '后台任务',
      commandPreview: '后台任务',
      cwdRelative: null,
      exitCode: null,
      durationMs: null,
      canStop: false,
      canRerun: false,
      rerunBlockReason: '等待任务元数据同步',
      rerunFromJobId: null,
      createdAt: Date.now(),
      updatedAt: Date.now(),
      startedAt: null,
      finishedAt: null,
      output: '',
      outputCursor: 0,
      truncated: false
    })
  }

  function invalidateContext(): void {
    contextGeneration += 1
    listRequestId += 1
    outputRequestSequence += 1
    outputRequestIds.clear()
    listController?.abort()
    listController = null
    outputControllers.forEach((controller) => controller.abort())
    outputControllers.clear()
    operationControllers.forEach((controller) => controller.abort())
    operationControllers.clear()
    stoppingJobIds.value = []
    rerunningJobIds.value = []
    rerunConfirmation.value = null
    stopStreamAndTimers()
    isLoading.value = false
    isReconciling = false
  }

  function stopStreamAndTimers(): void {
    streamController?.abort()
    streamController = null
    clearReconnectTimer()
    stopReconciliationPolling()
    reconnectAttempt = 0
  }

  function clearReconnectTimer(): void {
    if (reconnectTimer !== null) window.clearTimeout(reconnectTimer)
    reconnectTimer = null
  }

  function stopReconciliationPolling(): void {
    if (reconciliationTimer !== null) window.clearInterval(reconciliationTimer)
    reconciliationTimer = null
  }

  function clearErrors(): void {
    listError.value = ''
    outputError.value = ''
    operationError.value = ''
    streamError.value = ''
  }

  function currentToken(): ContextToken {
    return { generation: contextGeneration, conversationId: activeConversationId.value }
  }

  function isCurrentToken(token: ContextToken): boolean {
    return (
      token.generation === contextGeneration &&
      token.conversationId === activeConversationId.value &&
      Boolean(token.conversationId)
    )
  }

  function isCurrentListRequest(
    token: ContextToken,
    requestId: number,
    controller: AbortController
  ): boolean {
    return isCurrentToken(token) && listRequestId === requestId && listController === controller
  }

  function isCurrentOutputRequest(
    token: ContextToken,
    jobId: string,
    requestId: number,
    controller: AbortController
  ): boolean {
    return (
      isCurrentToken(token) &&
      outputRequestIds.get(jobId) === requestId &&
      outputControllers.get(jobId) === controller
    )
  }

  function isCurrentOperation(
    token: ContextToken,
    key: string,
    controller: AbortController
  ): boolean {
    return isCurrentToken(token) && operationControllers.get(key) === controller
  }

  function isCurrentStream(token: ContextToken, controller: AbortController): boolean {
    return isCurrentToken(token) && streamController === controller && isPanelOpen.value
  }

  return {
    activeConversationId,
    jobs,
    selectedJob,
    selectedJobId,
    runningJobs,
    runningCount,
    isPanelOpen,
    isLoading,
    listError,
    outputError,
    operationError,
    streamError,
    streamStatus,
    eventCursor,
    stoppingJobIds,
    rerunningJobIds,
    rerunConfirmation,
    integrationReady,
    activateConversation,
    suspend,
    deactivate,
    openPanel,
    closePanel,
    togglePanel,
    refresh,
    selectJob,
    openJob,
    beginRerunConfirmation,
    cancelRerunConfirmation,
    confirmRerun,
    loadOutput,
    stopJob,
    rerunJob,
    consumeStreamPayload,
    consumeChatCommandEvent
  }
})

function normalizeJob(source: unknown): TerminalJob | null {
  if (!isRecord(source)) return null
  const id =
    typeof source.id === 'string' ? source.id : typeof source.jobId === 'string' ? source.jobId : ''
  const conversationId = typeof source.conversationId === 'string' ? source.conversationId : ''
  if (!id || !conversationId) return null
  return {
    id,
    runId: nullableString(source.runId),
    conversationId,
    status: normalizeStatus(source.status),
    displayCommand:
      typeof source.displayCommand === 'string' && source.displayCommand.trim()
        ? source.displayCommand
        : '任务命令不可显示',
    commandPreview:
      typeof source.commandPreview === 'string' && source.commandPreview.trim()
        ? source.commandPreview
        : typeof source.displayCommand === 'string' && source.displayCommand.trim()
          ? source.displayCommand
          : '任务命令不可显示',
    cwdRelative:
      typeof source.cwdRelative === 'string' && isSafeRelativePath(source.cwdRelative)
        ? source.cwdRelative
        : null,
    exitCode: nullableNumber(source.exitCode),
    durationMs: nullableNumber(source.durationMs),
    canStop: source.canStop === true,
    canRerun: source.canRerun === true,
    rerunBlockReason: normalizeRerunBlockReason(source.rerunBlockReason),
    rerunFromJobId: nullableString(source.rerunFromJobId),
    createdAt: numberOrZero(source.createdAt),
    updatedAt: numberOrZero(source.updatedAt),
    startedAt: nullableNumber(source.startedAt),
    finishedAt: nullableNumber(source.finishedAt),
    output: '',
    outputCursor: 0,
    truncated: source.outputTruncated === true || source.truncated === true
  }
}

function mergeJob(existing: TerminalJob | undefined, incoming: TerminalJob): TerminalJob {
  if (existing && existing.updatedAt > incoming.updatedAt) return existing
  return {
    ...incoming,
    output: existing?.output ?? incoming.output,
    outputCursor: existing?.outputCursor ?? incoming.outputCursor,
    truncated: incoming.truncated || existing?.truncated === true
  }
}

function normalizeStatus(value: unknown): TerminalJobStatus {
  return ['running', 'succeeded', 'failed', 'killed', 'interrupted'].includes(String(value))
    ? (value as TerminalJobStatus)
    : 'interrupted'
}

function normalizeRerunBlockReason(value: unknown): string | null {
  if (typeof value !== 'string' || !value.trim()) return null
  const labels: Record<string, string> = {
    running: '运行中的任务不能重新运行',
    missing_private_fields: '旧任务缺少安全重跑数据',
    unsupported_version: '旧任务版本不支持重新运行',
    workspace_missing: '原工作区已不存在',
    workspace_changed: '工作区或工作目录已变化',
    permission_denied: '当前权限规则不允许重新运行'
  }
  return labels[value] ?? value.trim()
}

function isSafeRelativePath(value: string): boolean {
  const normalized = value.replace(/\\/g, '/')
  if (normalized === '.' || normalized === '') return true
  if (normalized.startsWith('/') || /^[a-zA-Z]:\//.test(normalized)) return false
  return !normalized.split('/').includes('..')
}

async function requestJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  useServicesStore().assertBusinessReady()
  let response: Response
  try {
    response = await fetch(`${businessApiBaseUrl}${path}`, init)
  } catch (error) {
    if (isAbortError(error)) throw error
    throw new TerminalApiError(0, 'network_error')
  }
  if (!response.ok) throw await toApiError(response)
  return (await response.json()) as T
}

async function toApiError(response: Response): Promise<TerminalApiError> {
  let code = ''
  try {
    const data = (await response.json()) as ApiErrorBody
    code = typeof data.code === 'string' ? data.code : ''
  } catch {
    code = ''
  }
  return new TerminalApiError(response.status, code || 'unknown_error')
}

class TerminalApiError extends Error {
  readonly status: number
  readonly code: string

  constructor(status: number, code: string) {
    super(code)
    this.name = 'TerminalApiError'
    this.status = status
    this.code = code
  }
}

class TerminalStreamError extends Error {
  readonly code: string

  constructor(code: string) {
    super(code)
    this.name = 'TerminalStreamError'
    this.code = code
  }
}

async function readEventStream(
  body: ReadableStream<Uint8Array>,
  onEvent: (eventName: string, data: unknown) => void
): Promise<void> {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n')
    let boundary = buffer.indexOf('\n\n')
    while (boundary >= 0) {
      const block = buffer.slice(0, boundary)
      buffer = buffer.slice(boundary + 2)
      const event = parseTerminalSseBlock(block)
      if (event) onEvent(event.eventName, event.data)
      boundary = buffer.indexOf('\n\n')
    }
  }
}

export function parseTerminalSseBlock(block: string): TerminalSseEvent | null {
  if (!block || block.startsWith(':')) return null
  let eventName = 'message'
  const dataLines: string[] = []
  for (const line of block.split('\n')) {
    if (line.startsWith('event:')) eventName = line.slice(6).trim() || 'message'
    if (line.startsWith('data:')) dataLines.push(line.slice(5).trimStart())
  }
  if (!dataLines.length) return null
  let data: unknown
  try {
    data = JSON.parse(dataLines.join('\n'))
  } catch {
    throw new TerminalStreamError('command_job_stream_invalid_event')
  }
  return { eventName, data }
}

function getReadError(error: unknown, fallback: string): string {
  if (isIntegrationUnavailable(error)) return '集成未就绪，终端任务接口暂不可用。'
  if (error instanceof TerminalApiError) {
    const messages: Record<string, string> = {
      command_job_not_found: '任务已不存在，请刷新任务列表。',
      command_job_stream_unavailable: '实时连接暂不可用，正在使用任务对账。',
      network_error: '本地业务服务暂不可用，请稍后重试。'
    }
    return messages[error.code] ?? fallback
  }
  return fallback
}

function getWriteError(error: unknown, fallback: string): string {
  if (!(error instanceof TerminalApiError)) return fallback
  const messages: Record<string, string> = {
    invalid_command_job_rerun_request: '重新运行请求无效，原任务保持不变。',
    command_job_rerun_denied: '当前权限规则拒绝重新运行此任务。',
    workspace_tcc_permission_denied: '系统未授予工作区访问权限，请在隐私设置中恢复授权。',
    command_job_running: '运行中的任务不能重新运行。',
    command_job_not_rerunnable: '任务缺少有效的安全重跑数据。',
    command_job_confirmation_required: '重新运行需要用户明确确认。',
    command_job_workspace_changed: '工作区或工作目录已变化，不能重新运行。',
    command_job_limit_reached: '运行中任务已达上限，请等待或先停止任务。',
    ai_service_unavailable: 'AI 服务暂不可用，历史任务仍可查看。',
    sandbox_unavailable: '安全沙箱不可用，已阻止任务运行。',
    command_job_not_found: '任务已不存在，请刷新任务列表。',
    network_error: '本地服务暂不可用，操作未重放。'
  }
  return messages[error.code] ?? fallback
}

function getStreamError(code: string): string {
  const messages: Record<string, string> = {
    command_job_stream_overflow: '实时输出过快，正在从已保存记录恢复。',
    command_job_stream_unavailable: '实时连接暂不可用，正在定期对账运行中任务。',
    command_job_stream_invalid_event: '实时事件格式异常，正在从已保存记录恢复。',
    command_job_stream_disconnected: '实时连接已断开，正在尝试恢复。'
  }
  return messages[code] ?? '实时连接已断开，正在尝试恢复。'
}

function isIntegrationUnavailable(error: unknown): boolean {
  return (
    error instanceof TerminalApiError &&
    (error.status === 501 ||
      error.code === 'integration_not_ready' ||
      (error.status === 404 && error.code === 'unknown_error'))
  )
}

function isAbortError(error: unknown): boolean {
  return error instanceof Error && error.name === 'AbortError'
}

function nullableString(value: unknown): string | null {
  return typeof value === 'string' ? value : null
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
