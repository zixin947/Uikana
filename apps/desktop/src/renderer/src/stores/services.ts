import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

export type ServiceId = 'business_api' | 'ai_service'
export type ServiceRestartTarget = 'all' | ServiceId
export type ServicePhase = 'stopped' | 'starting' | 'ready' | 'restarting' | 'failed'
export type ServicesOverall =
  'stopped' | 'starting' | 'ready' | 'recovering' | 'degraded' | 'failed'
export type ServiceFailureCode =
  | 'service_binary_missing'
  | 'service_port_in_use'
  | 'service_spawn_failed'
  | 'service_health_timeout'
  | 'service_health_invalid'
  | 'service_process_exited'
  | 'service_shutdown_timeout'
  | 'service_external_not_managed'

export interface ManagedServiceStatus {
  id: ServiceId
  phase: ServicePhase
  managed: boolean
  port: number
  restartAttempt: number
  startedAt: number | null
  readyAt: number | null
  exitCode: number | null
  errorCode: ServiceFailureCode | null
  message: string | null
}

export interface ServiceSupervisorSnapshot {
  generation: number
  overall: ServicesOverall
  businessApi: ManagedServiceStatus
  aiService: ManagedServiceStatus
  updatedAt: number
}

export interface ServiceActionError {
  code: ServiceFailureCode | 'invalid_service_target'
  message: string
}

export interface ServiceActionOut {
  ok: boolean
  snapshot: ServiceSupervisorSnapshot
  error: ServiceActionError | null
}

interface ServicesApi {
  getStatus(): Promise<ServiceSupervisorSnapshot>
  restart(target: ServiceRestartTarget): Promise<ServiceActionOut>
  openLogs(target: ServiceRestartTarget): Promise<ServiceActionOut>
  onStatusChanged(listener: (snapshot: ServiceSupervisorSnapshot) => void): () => void
}

export type BusinessReadyReason = 'initial' | 'recovery'
type BusinessReadyLoader = (reason: BusinessReadyReason) => Promise<void>

const initialRecoveryDelayMs = 8000

export const useServicesStore = defineStore('services', () => {
  const snapshot = ref<ServiceSupervisorSnapshot | null>(null)
  const initialized = ref(false)
  const actionPending = ref(false)
  const actionError = ref<string | null>(null)
  const statusError = ref<string | null>(null)
  const initialGraceElapsed = ref(false)
  const readyCycle = ref(0)
  const completedReadyCycle = ref(0)
  const readyLoaderPending = ref(false)
  const readyLoaderError = ref('')

  let initializePromise: Promise<void> | null = null
  let unsubscribe: (() => void) | null = null
  let lifecycleGeneration = 0
  let graceTimer: number | null = null
  let businessReadyLoader: BusinessReadyLoader | null = null
  let loaderRegistrationGeneration = 0
  let loaderPromise: Promise<void> | null = null
  let hasStartedInitialLoad = false
  let lastSnapshotFingerprint = ''

  const businessReady = computed(() => snapshot.value?.businessApi.phase === 'ready')
  const aiReady = computed(() => snapshot.value?.aiService.phase === 'ready')
  const canLoadBusinessData = computed(() => businessReady.value)
  const canUseAi = computed(() => businessReady.value && aiReady.value)
  const businessDataReady = computed(
    () =>
      businessReady.value &&
      readyCycle.value > 0 &&
      completedReadyCycle.value >= readyCycle.value &&
      !readyLoaderError.value
  )
  const overall = computed<ServicesOverall>(() => snapshot.value?.overall ?? 'starting')
  const showBlockingRecovery = computed(
    () =>
      Boolean(readyLoaderError.value) ||
      overall.value === 'failed' ||
      (initialized.value && !businessReady.value && initialGraceElapsed.value)
  )
  const businessUnavailableMessage = computed(() => {
    if (overall.value === 'recovering') return '本地业务服务正在恢复，请稍后重试。'
    if (overall.value === 'failed') return '本地业务服务启动失败，请使用恢复入口重试。'
    return '本地服务正在启动，请在服务就绪后重试。'
  })
  const aiUnavailableMessage = computed(() => {
    if (overall.value === 'recovering') return 'AI 编排服务正在恢复，请稍后重试。'
    if (overall.value === 'degraded') return 'AI 编排服务暂不可用，历史记录仍可浏览。'
    return 'AI 编排服务正在启动，请稍后重试。'
  })

  function registerBusinessReadyLoader(loader: BusinessReadyLoader): () => void {
    const registration = ++loaderRegistrationGeneration
    businessReadyLoader = loader
    readyLoaderError.value = ''
    void runBusinessReadyLoader()
    return () => {
      if (businessReadyLoader === loader && loaderRegistrationGeneration === registration) {
        businessReadyLoader = null
        loaderRegistrationGeneration += 1
        readyLoaderPending.value = false
      }
    }
  }

  async function initialize(): Promise<void> {
    if (initializePromise) return initializePromise
    const api = getServicesApi()
    const lifecycle = ++lifecycleGeneration
    startGraceTimer(lifecycle)

    initializePromise = (async () => {
      if (!api) {
        initialized.value = true
        initialGraceElapsed.value = true
        statusError.value = '服务状态接口尚未接入，正在等待 Electron shell 完成联调。'
        return
      }

      unsubscribe = api.onStatusChanged((value) => {
        if (lifecycle === lifecycleGeneration) applySnapshot(value)
      })

      try {
        const value = await api.getStatus()
        if (lifecycle === lifecycleGeneration) applySnapshot(value)
      } catch {
        if (lifecycle === lifecycleGeneration) {
          statusError.value = '读取本地服务状态失败，请打开日志或重新启动服务。'
          initialGraceElapsed.value = true
        }
      } finally {
        if (lifecycle === lifecycleGeneration) initialized.value = true
      }
    })()

    return initializePromise
  }

  function dispose(): void {
    lifecycleGeneration += 1
    unsubscribe?.()
    unsubscribe = null
    initializePromise = null
    readyLoaderPending.value = false
    clearGraceTimer()
  }

  async function restart(target: ServiceRestartTarget = 'all'): Promise<void> {
    await runAction('restart', target)
  }

  async function openLogs(target: ServiceRestartTarget = 'all'): Promise<void> {
    await runAction('openLogs', target)
  }

  async function refreshStatus(): Promise<void> {
    const api = getServicesApi()
    const lifecycle = lifecycleGeneration
    if (!api) return
    try {
      const value = await api.getStatus()
      if (lifecycle === lifecycleGeneration) applySnapshot(value)
    } catch {
      // 状态条保留现有快照；短暂查询失败不覆盖已知服务状态。
    }
  }

  function assertBusinessReady(): void {
    if (!canLoadBusinessData.value)
      throw new ServiceUnavailableError(businessUnavailableMessage.value)
  }

  function assertAiReady(): void {
    if (!canUseAi.value) throw new ServiceUnavailableError(aiUnavailableMessage.value)
  }

  function applySnapshot(value: ServiceSupervisorSnapshot): void {
    const normalized = normalizeSnapshot(value)
    if (!normalized) return
    const current = snapshot.value
    const fingerprint = JSON.stringify(normalized)
    if (current && normalized.generation < current.generation) return
    if (
      current &&
      normalized.generation === current.generation &&
      normalized.updatedAt < current.updatedAt
    ) {
      return
    }
    if (fingerprint === lastSnapshotFingerprint) return

    const wasBusinessReady = businessReady.value
    const generationChanged = Boolean(current && normalized.generation > current.generation)
    snapshot.value = normalized
    lastSnapshotFingerprint = fingerprint
    statusError.value = null

    if (businessReady.value) {
      initialGraceElapsed.value = false
      clearGraceTimer()
    }
    if (businessReady.value && (!wasBusinessReady || generationChanged)) {
      readyCycle.value += 1
      void runBusinessReadyLoader()
    }
  }

  async function retryBusinessReadyLoader(): Promise<void> {
    if (!businessReady.value || !businessReadyLoader || loaderPromise) return
    readyLoaderError.value = ''
    await runBusinessReadyLoader()
  }

  async function runBusinessReadyLoader(): Promise<void> {
    if (
      !businessReadyLoader ||
      !businessReady.value ||
      readyCycle.value <= completedReadyCycle.value ||
      loaderPromise
    ) {
      return
    }
    const loader = businessReadyLoader
    const cycle = readyCycle.value
    const lifecycle = lifecycleGeneration
    const registration = loaderRegistrationGeneration
    const reason: BusinessReadyReason = hasStartedInitialLoad ? 'recovery' : 'initial'
    hasStartedInitialLoad = true
    const promise = loader(reason)
    loaderPromise = promise
    readyLoaderPending.value = true
    readyLoaderError.value = ''

    try {
      await promise
      if (!isCurrentReadyLoaderOperation(loader, registration, lifecycle, cycle)) return
      completedReadyCycle.value = cycle
    } catch {
      if (!isCurrentReadyLoaderOperation(loader, registration, lifecycle, cycle)) return
      readyLoaderError.value = '加载本地数据失败，请确认服务状态后重新加载。'
    } finally {
      if (loaderPromise === promise) {
        loaderPromise = null
        if (registration === loaderRegistrationGeneration) readyLoaderPending.value = false

        const shouldContinue =
          Boolean(businessReadyLoader) &&
          businessReady.value &&
          (registration !== loaderRegistrationGeneration || readyCycle.value > cycle)
        if (shouldContinue) void runBusinessReadyLoader()
      }
    }
  }

  function isCurrentReadyLoaderOperation(
    loader: BusinessReadyLoader,
    registration: number,
    lifecycle: number,
    cycle: number
  ): boolean {
    return (
      businessReadyLoader === loader &&
      loaderRegistrationGeneration === registration &&
      lifecycleGeneration === lifecycle &&
      businessReady.value &&
      readyCycle.value === cycle
    )
  }

  async function runAction(
    action: 'restart' | 'openLogs',
    target: ServiceRestartTarget
  ): Promise<void> {
    if (actionPending.value) return
    const api = getServicesApi()
    if (!api) {
      actionError.value = '服务控制接口尚未接入，请等待 Electron shell 完成联调。'
      return
    }
    actionPending.value = true
    actionError.value = null
    try {
      const result = await api[action](target)
      applySnapshot(result.snapshot)
      if (!result.ok) actionError.value = translateFailure(result.error)
    } catch {
      actionError.value = action === 'restart' ? '重新启动服务失败。' : '打开服务日志失败。'
    } finally {
      actionPending.value = false
    }
  }

  function startGraceTimer(lifecycle: number): void {
    clearGraceTimer()
    graceTimer = window.setTimeout(() => {
      if (lifecycle === lifecycleGeneration && !businessReady.value)
        initialGraceElapsed.value = true
    }, initialRecoveryDelayMs)
  }

  function clearGraceTimer(): void {
    if (graceTimer !== null) window.clearTimeout(graceTimer)
    graceTimer = null
  }

  return {
    snapshot,
    initialized,
    actionPending,
    actionError,
    statusError,
    readyCycle,
    completedReadyCycle,
    readyLoaderPending,
    readyLoaderError,
    businessReady,
    aiReady,
    canLoadBusinessData,
    canUseAi,
    businessDataReady,
    overall,
    showBlockingRecovery,
    businessUnavailableMessage,
    aiUnavailableMessage,
    registerBusinessReadyLoader,
    initialize,
    dispose,
    restart,
    openLogs,
    refreshStatus,
    retryBusinessReadyLoader,
    assertBusinessReady,
    assertAiReady,
    applySnapshot
  }
})

export class ServiceUnavailableError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'ServiceUnavailableError'
  }
}

function getServicesApi(): ServicesApi | null {
  return window.api.services ?? null
}

function normalizeSnapshot(value: ServiceSupervisorSnapshot): ServiceSupervisorSnapshot | null {
  if (!value || !Number.isFinite(value.generation) || !Number.isFinite(value.updatedAt)) return null
  if (!isOverall(value.overall)) return null
  const businessApi = normalizeService(value.businessApi, 'business_api')
  const aiService = normalizeService(value.aiService, 'ai_service')
  if (!businessApi || !aiService) return null
  return {
    generation: value.generation,
    overall: value.overall,
    businessApi,
    aiService,
    updatedAt: value.updatedAt
  }
}

function normalizeService(value: ManagedServiceStatus, id: ServiceId): ManagedServiceStatus | null {
  if (!value || value.id !== id || !isPhase(value.phase)) return null
  return {
    id,
    phase: value.phase,
    managed: value.managed === true,
    port: Number(value.port),
    restartAttempt: Number(value.restartAttempt),
    startedAt: value.startedAt === null ? null : Number(value.startedAt),
    readyAt: value.readyAt === null ? null : Number(value.readyAt),
    exitCode: value.exitCode === null ? null : Number(value.exitCode),
    errorCode: value.errorCode,
    message: value.message
  }
}

function isPhase(value: unknown): value is ServicePhase {
  return ['stopped', 'starting', 'ready', 'restarting', 'failed'].includes(String(value))
}

function isOverall(value: unknown): value is ServicesOverall {
  return ['stopped', 'starting', 'ready', 'recovering', 'degraded', 'failed'].includes(
    String(value)
  )
}

function translateFailure(error: ServiceActionError | null): string {
  if (!error) return '服务操作失败，请稍后重试。'
  const messages: Record<ServiceActionError['code'], string> = {
    service_binary_missing: '本地服务组件缺失，请重新安装应用。',
    service_port_in_use: '本地服务启动位置被占用，请关闭冲突应用后重试。',
    service_spawn_failed: '本地服务无法启动，请打开日志查看详情。',
    service_health_timeout: '本地服务启动超时，请重新启动或打开日志。',
    service_health_invalid: '本地服务状态异常，请重新启动或打开日志。',
    service_process_exited: '本地服务意外退出，请重新启动。',
    service_shutdown_timeout: '本地服务未能正常停止，请稍后重试。',
    service_external_not_managed: '当前服务由外部进程管理，无法从应用内重新启动。',
    invalid_service_target: '服务操作目标无效。'
  }
  return messages[error.code] ?? error.message ?? '服务操作失败，请稍后重试。'
}
