import { spawn } from 'child_process'
import type { IpcMain } from 'electron'
import {
  accessSync,
  appendFileSync,
  chmodSync,
  closeSync,
  existsSync,
  mkdirSync,
  openSync,
  realpathSync,
  renameSync,
  statSync,
  unlinkSync
} from 'fs'
import { constants as fsConstants } from 'fs'
import { request } from 'http'
import { connect } from 'net'
import { dirname, isAbsolute, join, relative, resolve } from 'path'
import type { Readable } from 'stream'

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

export interface HealthProbeResult {
  valid: boolean
  invalidResponse: boolean
}

export interface ServiceLaunch {
  executable: string
  args: string[]
  cwd: string
  env: NodeJS.ProcessEnv
}

export interface ServiceProcess {
  pid?: number
  stdout: Readable | null
  stderr: Readable | null
  exitCode: number | null
  signalCode: NodeJS.Signals | null
  once(event: 'exit', listener: (code: number | null, signal: NodeJS.Signals | null) => void): this
  on(event: 'error', listener: (error: Error) => void): this
}

export interface SupervisorTiming {
  startupTimeoutMs: number
  healthPollMs: number
  healthTimeoutMs: number
  monitorIntervalMs: number
  shutdownTimeoutMs: number
  restartBackoffMs: readonly number[]
}

export interface ServiceSupervisorOptions {
  isPackaged: boolean
  appPath: string
  resourcesPath: string
  userDataPath: string
  logsPath: string
  arch: string
  environment?: NodeJS.ProcessEnv
  broadcast?: (snapshot: ServiceSupervisorSnapshot) => void
  revealLog?: (path: string) => void
  spawnProcess?: (launch: ServiceLaunch) => ServiceProcess
  resolveLaunch?: (id: ServiceId) => ServiceLaunch
  probe?: (id: ServiceId, timeoutMs: number) => Promise<HealthProbeResult>
  portOpen?: (port: number) => Promise<boolean>
  signalProcess?: (pid: number, signal: NodeJS.Signals) => void
  sleep?: (milliseconds: number) => Promise<void>
  now?: () => number
  timing?: Partial<SupervisorTiming>
  enableMonitoring?: boolean
}

interface ServiceRuntime {
  status: ManagedServiceStatus
  child: ServiceProcess | null
  healthFailures: number
  restartTimes: number[]
}

const SERVICE_IDS: readonly ServiceId[] = ['ai_service', 'business_api']
const RESTART_TARGETS: readonly ServiceRestartTarget[] = ['all', ...SERVICE_IDS]
const LOG_LIMIT_BYTES = 5 * 1024 * 1024
const LOG_HISTORY_COUNT = 2
const RESTART_WINDOW_MS = 60_000
const MAX_RESTARTS = 3

const DEFAULT_TIMING: SupervisorTiming = {
  startupTimeoutMs: 30_000,
  healthPollMs: 500,
  healthTimeoutMs: 1_000,
  monitorIntervalMs: 5_000,
  shutdownTimeoutMs: 5_000,
  restartBackoffMs: [1_000, 2_000, 5_000]
}

const PORTS: Record<ServiceId, number> = {
  business_api: 8000,
  ai_service: 8001
}

const HEALTH_PATHS: Record<ServiceId, string> = {
  business_api: '/api/v1/system/health',
  ai_service: '/internal/v1/rag/health'
}

const LOG_NAMES: Record<ServiceId, string> = {
  business_api: 'business-api.log',
  ai_service: 'ai-service.log'
}

class SupervisorError extends Error {
  readonly code: ServiceFailureCode

  constructor(code: ServiceFailureCode, message: string) {
    super(message)
    this.code = code
  }
}

class RotatingLog {
  readonly path: string
  private readonly serviceLabel: string

  constructor(directory: string, fileName: string, serviceLabel: string) {
    mkdirSync(directory, { recursive: true, mode: 0o700 })
    this.path = join(directory, fileName)
    this.serviceLabel = serviceLabel
    this.ensureFile()
    this.rotateIfNeeded(0)
  }

  write(message: string): void {
    const safeMessage = sanitizeLogText(message)
    const line = `${new Date().toISOString()} [${this.serviceLabel}] ${safeMessage}\n`
    const bytes = Buffer.byteLength(line, 'utf8')
    this.rotateIfNeeded(bytes)
    appendFileSync(this.path, line, { encoding: 'utf8', mode: 0o600 })
  }

  ensureFile(): void {
    mkdirSync(dirname(this.path), { recursive: true, mode: 0o700 })
    if (!existsSync(this.path)) {
      const descriptor = openSync(this.path, 'a', 0o600)
      closeSync(descriptor)
    }
    chmodSync(this.path, 0o600)
  }

  private rotateIfNeeded(incomingBytes: number): void {
    this.ensureFile()
    if (statSync(this.path).size + incomingBytes <= LOG_LIMIT_BYTES) {
      return
    }
    const oldest = `${this.path}.${LOG_HISTORY_COUNT}`
    if (existsSync(oldest)) {
      unlinkSync(oldest)
    }
    for (let index = LOG_HISTORY_COUNT - 1; index >= 1; index -= 1) {
      const source = `${this.path}.${index}`
      if (existsSync(source)) {
        renameSync(source, `${this.path}.${index + 1}`)
      }
    }
    if (existsSync(this.path)) {
      renameSync(this.path, `${this.path}.1`)
    }
    this.ensureFile()
  }
}

function sanitizeLogText(value: string): string {
  return value
    .replace(/[\r\n]+/g, ' ')
    .replace(
      /\b(authorization)\b\s*[:=]\s*(?:"\s*bearer\s+[^"]*"|'\s*bearer\s+[^']*'|bearer\s+(?:"[^"]*"|'[^']*'|[^\s,;]+))/gi,
      '$1=[已脱敏]'
    )
    .replace(
      /\b(api[_-]?key|authorization|token|password|snapshotHandle|beforeContent|afterContent)\b\s*[:=]\s*("[^"]*"|'[^']*'|[^\s,;]+)/gi,
      '$1=[已脱敏]'
    )
    .replace(/\b(?:sk|key)-[A-Za-z0-9_-]{8,}\b/g, '[已脱敏]')
    .slice(0, 8_192)
}

function isRestartTarget(value: unknown): value is ServiceRestartTarget {
  return typeof value === 'string' && RESTART_TARGETS.includes(value as ServiceRestartTarget)
}

function cloneStatus(status: ManagedServiceStatus): ManagedServiceStatus {
  return { ...status }
}

function sleepDefault(milliseconds: number): Promise<void> {
  return new Promise((resolvePromise) => setTimeout(resolvePromise, milliseconds))
}

function processGroupSignal(pid: number, signal: NodeJS.Signals): void {
  if (process.platform === 'win32') {
    process.kill(pid, signal)
    return
  }
  process.kill(-pid, signal)
}

async function isLoopbackPortOpen(port: number): Promise<boolean> {
  return await new Promise((resolvePromise) => {
    const socket = connect({ host: '127.0.0.1', port })
    const finish = (open: boolean): void => {
      socket.removeAllListeners()
      socket.destroy()
      resolvePromise(open)
    }
    socket.setTimeout(300)
    socket.once('connect', () => finish(true))
    socket.once('timeout', () => finish(false))
    socket.once('error', () => finish(false))
  })
}

function isBusinessHealth(payload: unknown): boolean {
  if (!payload || typeof payload !== 'object') return false
  const value = payload as Record<string, unknown>
  return value['status'] === 'ok' && value['service'] === 'business_api'
}

function isAiHealth(payload: unknown): boolean {
  if (!payload || typeof payload !== 'object') return false
  const value = payload as Record<string, unknown>
  return (
    value['status'] === 'ok' && value['service'] === 'ai_service' && value['capability'] === 'rag'
  )
}

async function probeHttpService(id: ServiceId, timeoutMs: number): Promise<HealthProbeResult> {
  return await new Promise((resolvePromise) => {
    const healthRequest = request(
      {
        hostname: '127.0.0.1',
        port: PORTS[id],
        path: HEALTH_PATHS[id],
        method: 'GET',
        timeout: timeoutMs,
        headers: { Accept: 'application/json' }
      },
      (response) => {
        const chunks: Buffer[] = []
        let size = 0
        response.on('data', (chunk: Buffer) => {
          size += chunk.length
          if (size <= 64 * 1024) chunks.push(chunk)
        })
        response.on('end', () => {
          if (response.statusCode !== 200 || size > 64 * 1024) {
            resolvePromise({ valid: false, invalidResponse: response.statusCode === 200 })
            return
          }
          try {
            const payload: unknown = JSON.parse(Buffer.concat(chunks).toString('utf8'))
            const valid = id === 'business_api' ? isBusinessHealth(payload) : isAiHealth(payload)
            resolvePromise({ valid, invalidResponse: !valid })
          } catch {
            resolvePromise({ valid: false, invalidResponse: true })
          }
        })
      }
    )
    healthRequest.once('timeout', () => healthRequest.destroy())
    healthRequest.once('error', () => {
      resolvePromise({ valid: false, invalidResponse: false })
    })
    healthRequest.end()
  })
}

function findExecutable(name: string, environment: NodeJS.ProcessEnv): string | null {
  const pathValue = environment['PATH']
  if (!pathValue) return null
  for (const directory of pathValue.split(':')) {
    if (!directory || !isAbsolute(directory)) continue
    const candidate = join(directory, name)
    try {
      accessSync(candidate, fsConstants.X_OK)
      return realpathSync(candidate)
    } catch {
      // 继续查找下一个可信 PATH 目录。
    }
  }
  return null
}

function findRepositoryRoot(appPath: string): string | null {
  let current = resolve(appPath)
  for (let depth = 0; depth < 6; depth += 1) {
    if (
      existsSync(join(current, 'backend', 'pyproject.toml')) &&
      existsSync(join(current, 'ai_service', 'pyproject.toml'))
    ) {
      return current
    }
    const parent = dirname(current)
    if (parent === current) break
    current = parent
  }
  return null
}

function pathIsInside(parent: string, child: string): boolean {
  const childRelative = relative(parent, child)
  return childRelative === '' || (!childRelative.startsWith('..') && !isAbsolute(childRelative))
}

export class ServiceSupervisor {
  private readonly options: ServiceSupervisorOptions
  private readonly timing: SupervisorTiming
  private readonly runtimes: Record<ServiceId, ServiceRuntime>
  private readonly logs: Record<ServiceId, RotatingLog>
  private readonly supervisorLog: RotatingLog
  private readonly environment: NodeJS.ProcessEnv
  private readonly probe: (id: ServiceId, timeoutMs: number) => Promise<HealthProbeResult>
  private readonly portOpen: (port: number) => Promise<boolean>
  private readonly spawnProcess: (launch: ServiceLaunch) => ServiceProcess
  private readonly signalProcess: (pid: number, signal: NodeJS.Signals) => void
  private readonly sleep: (milliseconds: number) => Promise<void>
  private readonly now: () => number
  private generation = 0
  private updatedAt: number
  private operationPromise: Promise<ServiceSupervisorSnapshot> | null = null
  private shutdownPromise: Promise<void> | null = null
  private monitorTimer: NodeJS.Timeout | null = null
  private monitorRunning = false
  private isQuitting = false
  private readonly intentionalStops = new Set<ServiceId>()
  private readonly recoveryPromises = new Map<ServiceId, Promise<void>>()

  constructor(options: ServiceSupervisorOptions) {
    this.options = options
    this.environment = { ...(options.environment ?? process.env) }
    this.timing = { ...DEFAULT_TIMING, ...options.timing }
    this.probe = options.probe ?? probeHttpService
    this.portOpen = options.portOpen ?? isLoopbackPortOpen
    this.signalProcess = options.signalProcess ?? processGroupSignal
    this.sleep = options.sleep ?? sleepDefault
    this.now = options.now ?? Date.now
    this.updatedAt = this.now()
    this.spawnProcess =
      options.spawnProcess ??
      ((launch) =>
        spawn(launch.executable, launch.args, {
          cwd: launch.cwd,
          env: launch.env,
          detached: true,
          shell: false,
          stdio: ['ignore', 'pipe', 'pipe']
        }) as ServiceProcess)

    const logDirectory = join(options.logsPath, 'services')
    this.logs = {
      business_api: new RotatingLog(logDirectory, LOG_NAMES.business_api, 'business_api'),
      ai_service: new RotatingLog(logDirectory, LOG_NAMES.ai_service, 'ai_service')
    }
    this.supervisorLog = new RotatingLog(logDirectory, 'supervisor.log', 'supervisor')
    this.runtimes = {
      business_api: this.createRuntime('business_api'),
      ai_service: this.createRuntime('ai_service')
    }
  }

  getStatus(): ServiceSupervisorSnapshot {
    return {
      generation: this.generation,
      overall: this.computeOverall(),
      businessApi: cloneStatus(this.runtimes.business_api.status),
      aiService: cloneStatus(this.runtimes.ai_service.status),
      updatedAt: this.updatedAt
    }
  }

  terminalExecutable(): string {
    const explicit = this.environment['UIKANA_KERNEL_BINARY']
    if (!this.options.isPackaged && explicit) return explicit
    if (this.options.isPackaged) return join(this.options.resourcesPath, 'kernel', 'uikana-kernel')
    const root = findRepositoryRoot(this.options.appPath)
    if (!root) throw new Error('找不到 Uikana 内核，请先构建。')
    return join(
      root,
      'apps/desktop/resources/kernel',
      process.platform + '-' + this.options.arch,
      'uikana-kernel'
    )
  }

  organizerExecutable(): string {
    const explicit = this.environment['UIKANA_ORGANIZER_BINARY']
    if (!this.options.isPackaged && explicit) return explicit
    if (this.options.isPackaged)
      return join(this.options.resourcesPath, 'organizer', 'uikana-organizer')
    const root = findRepositoryRoot(this.options.appPath)
    if (!root) throw new Error('找不到日程桥接，请先构建。')
    return join(
      root,
      'apps/desktop/resources/organizer',
      'darwin-' + this.options.arch,
      'uikana-organizer'
    )
  }

  start(): Promise<ServiceSupervisorSnapshot> {
    if (!this.isEnabled()) return Promise.resolve(this.getStatus())
    return this.runExclusive(async () => {
      this.generation += 1
      this.isQuitting = false
      this.resetForManualStart(['ai_service', 'business_api'])
      this.supervisorLog.write('开始托管本地服务。')
      await this.startWithRetries('ai_service', 'starting')
      if (this.runtimes.ai_service.status.phase === 'ready') {
        await this.startWithRetries('business_api', 'starting')
      }
      this.startMonitor()
      return this.getStatus()
    })
  }

  async restart(target: unknown): Promise<ServiceActionOut> {
    if (!isRestartTarget(target)) {
      return this.actionError('invalid_service_target', '服务重启目标无效。')
    }
    if (!this.isEnabled()) {
      return this.actionError('service_external_not_managed', '服务托管已通过环境开关禁用。')
    }
    const targetIds: ServiceId[] = target === 'all' ? ['business_api', 'ai_service'] : [target]
    const external = targetIds.find(
      (id) => this.runtimes[id].status.phase === 'ready' && !this.runtimes[id].status.managed
    )
    if (external) {
      return this.actionError(
        'service_external_not_managed',
        '该服务由外部开发进程提供，Electron 不会停止或重启它。'
      )
    }

    const snapshot = await this.runExclusive(async () => {
      await Promise.all([...this.recoveryPromises.values()])
      this.generation += 1
      this.resetForManualStart(targetIds)
      if (target === 'all') {
        await this.stopService('business_api')
        await this.stopService('ai_service')
        await this.startWithRetries('ai_service', 'starting')
        if (this.runtimes.ai_service.status.phase === 'ready') {
          await this.startWithRetries('business_api', 'starting')
        }
      } else if (target === 'ai_service') {
        await this.stopService('ai_service')
        await this.startWithRetries('ai_service', 'starting')
      } else {
        await this.stopService('business_api')
        if (this.runtimes.ai_service.status.phase !== 'ready') {
          this.setFailure(
            'business_api',
            new SupervisorError('service_health_timeout', 'AI 编排服务尚未就绪，无法启动业务服务。')
          )
        } else {
          await this.startWithRetries('business_api', 'starting')
        }
      }
      this.startMonitor()
      return this.getStatus()
    })
    const status =
      target === 'all'
        ? snapshot.businessApi.phase === 'ready' && snapshot.aiService.phase === 'ready'
          ? null
          : snapshot.businessApi.phase === 'failed'
            ? snapshot.businessApi
            : snapshot.aiService
        : target === 'business_api'
          ? snapshot.businessApi.phase === 'ready'
            ? null
            : snapshot.businessApi
          : snapshot.aiService.phase === 'ready'
            ? null
            : snapshot.aiService
    return status
      ? {
          ok: false,
          snapshot,
          error: {
            code: status.errorCode ?? 'service_spawn_failed',
            message: status.message ?? '服务重新启动失败。'
          }
        }
      : { ok: true, snapshot, error: null }
  }

  async openLogs(target: unknown): Promise<ServiceActionOut> {
    if (!isRestartTarget(target)) {
      return this.actionError('invalid_service_target', '日志目标无效。')
    }
    const log = target === 'all' ? this.supervisorLog : this.logs[target]
    try {
      log.ensureFile()
      this.options.revealLog?.(log.path)
      return { ok: true, snapshot: this.getStatus(), error: null }
    } catch {
      return this.actionError('service_spawn_failed', '无法在 Finder 中定位服务日志。')
    }
  }

  shutdown(): Promise<void> {
    if (this.shutdownPromise) return this.shutdownPromise
    this.shutdownPromise = (async () => {
      this.isQuitting = true
      this.stopMonitor()
      this.supervisorLog.write('开始停止本地服务。')
      await this.stopService('business_api')
      await this.stopService('ai_service')
      for (const id of SERVICE_IDS) {
        this.runtimes[id].status.phase = 'stopped'
        this.runtimes[id].status.managed = false
      }
      this.publish()
      this.supervisorLog.write('本地服务已停止。')
    })()
    return this.shutdownPromise
  }

  private createRuntime(id: ServiceId): ServiceRuntime {
    return {
      status: {
        id,
        phase: 'stopped',
        managed: false,
        port: PORTS[id],
        restartAttempt: 0,
        startedAt: null,
        readyAt: null,
        exitCode: null,
        errorCode: null,
        message: null
      },
      child: null,
      healthFailures: 0,
      restartTimes: []
    }
  }

  private isEnabled(): boolean {
    return this.environment['UIKANA_MANAGE_SERVICES'] !== '0'
  }

  private runExclusive(
    operation: () => Promise<ServiceSupervisorSnapshot>
  ): Promise<ServiceSupervisorSnapshot> {
    if (this.operationPromise) return this.operationPromise
    const current = operation().finally(() => {
      if (this.operationPromise === current) this.operationPromise = null
    })
    this.operationPromise = current
    return current
  }

  private resetForManualStart(ids: readonly ServiceId[]): void {
    for (const id of ids) {
      const runtime = this.runtimes[id]
      runtime.restartTimes = []
      runtime.healthFailures = 0
      runtime.status.restartAttempt = 0
      runtime.status.errorCode = null
      runtime.status.message = null
      runtime.status.exitCode = null
    }
    this.publish()
  }

  private async startWithRetries(id: ServiceId, initialPhase: ServicePhase): Promise<void> {
    let lastError: SupervisorError | null = null
    for (let attempt = 0; attempt <= MAX_RESTARTS; attempt += 1) {
      if (this.isQuitting) return
      if (attempt > 0) {
        const delay = this.timing.restartBackoffMs[attempt - 1]
        this.runtimes[id].status.restartAttempt = attempt
        this.setPhase(id, 'restarting', `服务将在 ${delay / 1000} 秒后重试。`)
        await this.sleep(delay)
        if (this.isQuitting) return
      }
      try {
        await this.startServiceOnce(id, attempt === 0 ? initialPhase : 'restarting')
        return
      } catch (error) {
        lastError = this.asSupervisorError(error)
        await this.cleanupFailedStart(id)
        if (!this.isRecoverable(lastError.code)) break
      }
    }
    this.setFailure(id, lastError ?? new SupervisorError('service_spawn_failed', '服务启动失败。'))
  }

  private async startServiceOnce(id: ServiceId, phase: ServicePhase): Promise<void> {
    if (id === 'business_api' && this.runtimes.ai_service.status.phase !== 'ready') {
      throw new SupervisorError('service_health_timeout', 'AI 编排服务尚未就绪，业务服务不会启动。')
    }
    this.setPhase(id, phase, phase === 'restarting' ? '服务正在恢复。' : '服务正在启动。')
    const runtime = this.runtimes[id]
    const occupied = await this.portOpen(PORTS[id])
    if (occupied) {
      if (this.options.isPackaged) {
        throw new SupervisorError(
          'service_port_in_use',
          `本地服务端口 ${PORTS[id]} 已被其他进程占用。`
        )
      }
      const attachedHealth = await this.probe(id, this.timing.healthTimeoutMs)
      if (!attachedHealth.valid) {
        throw new SupervisorError(
          'service_port_in_use',
          `本地服务端口 ${PORTS[id]} 已被未知进程占用。`
        )
      }
      runtime.status.managed = false
      runtime.status.startedAt = this.now()
      this.supervisorLog.write(`${id} 已连接合法的外部开发服务。`)
      await this.waitForHealthy(id)
      this.markReady(id)
      return
    }

    const launch = this.options.resolveLaunch?.(id) ?? this.resolveLaunch(id)
    let child: ServiceProcess
    try {
      child = this.spawnProcess(launch)
    } catch {
      throw new SupervisorError('service_spawn_failed', '无法创建本地服务进程。')
    }
    if (!child.pid) {
      throw new SupervisorError('service_spawn_failed', '本地服务进程未返回有效 PID。')
    }
    runtime.child = child
    runtime.status.managed = true
    runtime.status.startedAt = this.now()
    runtime.status.exitCode = null
    this.attachProcess(id, child)
    this.supervisorLog.write(`${id} 服务进程已启动。`)
    this.publish()
    await this.waitForHealthy(id)
    this.markReady(id)
  }

  private resolveLaunch(id: ServiceId): ServiceLaunch {
    const environment = { ...this.environment }
    environment['UIKANA_DATA_DIR'] ||= this.options.userDataPath
    if (id === 'business_api') {
      environment['UIKANA_AI_SERVICE_URL'] = 'http://127.0.0.1:8001'
    } else {
      delete environment['UIKANA_VAULT_HOST_TOKEN']
      delete environment['UIKANA_ORGANIZER_HOST_TOKEN']
      delete environment['UIKANA_PROXY_RESOLVER_URL']
      delete environment['UIKANA_PROXY_RESOLVER_TOKEN']
    }
    if (!this.options.isPackaged) {
      const repositoryRoot = findRepositoryRoot(this.options.appPath)
      const executable = findExecutable('uv', environment)
      if (!repositoryRoot || !executable) {
        throw new SupervisorError(
          'service_binary_missing',
          '开发环境缺少仓库根目录或已锁定的 uv 可执行文件。'
        )
      }
      if (id === 'business_api' && process.platform === 'darwin') {
        environment['UIKANA_KERNEL_BINARY'] ||= this.terminalExecutable()
      }
      return id === 'ai_service'
        ? {
            executable,
            args: [
              'run',
              'uvicorn',
              'main:app',
              '--host',
              '127.0.0.1',
              '--port',
              '8001',
              '--no-access-log'
            ],
            cwd: join(repositoryRoot, 'ai_service'),
            env: environment
          }
        : {
            executable,
            args: ['run', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8000'],
            cwd: join(repositoryRoot, 'backend'),
            env: environment
          }
    }

    const serviceRoot = resolve(this.options.resourcesPath, 'services', this.options.arch)
    if (id === 'business_api' && process.platform === 'darwin') {
      environment['UIKANA_KERNEL_BINARY'] = this.terminalExecutable()
    }
    const executable =
      id === 'business_api'
        ? join(serviceRoot, 'business_api', 'uikana-business-api')
        : join(serviceRoot, 'ai_service', 'uikana-ai-service')
    try {
      accessSync(executable, fsConstants.X_OK)
      const canonicalRoot = realpathSync(serviceRoot)
      const canonicalExecutable = realpathSync(executable)
      if (!pathIsInside(canonicalRoot, canonicalExecutable)) throw new Error('路径越界')
      return {
        executable: canonicalExecutable,
        args: [],
        cwd: dirname(canonicalExecutable),
        env: environment
      }
    } catch {
      throw new SupervisorError('service_binary_missing', '应用包内缺少当前架构的签名服务程序。')
    }
  }

  private attachProcess(id: ServiceId, child: ServiceProcess): void {
    this.attachOutput(id, child.stdout, 'stdout')
    this.attachOutput(id, child.stderr, 'stderr')
    child.once('exit', (code, signal) => this.handleProcessExit(id, child, code, signal))
    child.on('error', () => {
      this.logs[id].write('进程流报告启动错误。')
    })
  }

  private attachOutput(id: ServiceId, stream: Readable | null, source: string): void {
    if (!stream) return
    let pending = ''
    stream.setEncoding('utf8')
    stream.on('data', (chunk: string) => {
      pending += chunk
      const lines = pending.split(/\r?\n/)
      pending = lines.pop() ?? ''
      for (const line of lines) {
        if (line) this.logs[id].write(`${source}: ${line}`)
      }
      if (pending.length > 16_384) {
        this.logs[id].write(`${source}: ${pending}`)
        pending = ''
      }
    })
    stream.on('end', () => {
      if (pending) this.logs[id].write(`${source}: ${pending}`)
    })
  }

  private handleProcessExit(
    id: ServiceId,
    child: ServiceProcess,
    code: number | null,
    signal: NodeJS.Signals | null
  ): void {
    const runtime = this.runtimes[id]
    if (runtime.child !== child) return
    runtime.child = null
    runtime.status.exitCode = code
    this.supervisorLog.write(`${id} 服务进程已退出，signal=${signal ?? 'none'}。`)
    if (this.intentionalStops.has(id) || this.isQuitting) {
      this.publish()
      return
    }
    runtime.status.errorCode = 'service_process_exited'
    runtime.status.message = '本地服务进程意外退出。'
    if (runtime.status.phase === 'ready') {
      this.setPhase(id, 'restarting', '本地服务进程意外退出，正在恢复。')
      this.scheduleRecovery(id)
    } else {
      this.publish()
    }
  }

  private async waitForHealthy(id: ServiceId): Promise<void> {
    const deadline = this.now() + this.timing.startupTimeoutMs
    let successes = 0
    let sawInvalid = false
    while (this.now() < deadline && !this.isQuitting) {
      const runtime = this.runtimes[id]
      if (
        runtime.status.managed &&
        (!runtime.child || runtime.child.exitCode !== null || runtime.child.signalCode !== null)
      ) {
        throw new SupervisorError('service_process_exited', '服务在健康检查完成前退出。')
      }
      const result = await this.probe(id, this.timing.healthTimeoutMs)
      if (result.valid) {
        successes += 1
        if (successes >= 2) return
      } else {
        successes = 0
        sawInvalid ||= result.invalidResponse
      }
      await this.sleep(this.timing.healthPollMs)
    }
    throw new SupervisorError(
      sawInvalid ? 'service_health_invalid' : 'service_health_timeout',
      sawInvalid ? '服务健康响应格式无效。' : '服务健康检查超时。'
    )
  }

  private markReady(id: ServiceId): void {
    const runtime = this.runtimes[id]
    runtime.status.phase = 'ready'
    runtime.status.readyAt = this.now()
    runtime.status.errorCode = null
    runtime.status.message = null
    runtime.healthFailures = 0
    this.supervisorLog.write(`${id} 服务已就绪。`)
    this.publish()
  }

  private startMonitor(): void {
    if (this.options.enableMonitoring === false || this.monitorTimer || this.isQuitting) return
    this.monitorTimer = setInterval(() => {
      void this.monitorTick()
    }, this.timing.monitorIntervalMs)
    this.monitorTimer.unref()
  }

  private stopMonitor(): void {
    if (this.monitorTimer) clearInterval(this.monitorTimer)
    this.monitorTimer = null
  }

  private async monitorTick(): Promise<void> {
    if (this.monitorRunning || this.isQuitting) return
    this.monitorRunning = true
    try {
      for (const id of SERVICE_IDS) {
        const runtime = this.runtimes[id]
        if (runtime.status.phase !== 'ready') continue
        const result = await this.probe(id, this.timing.healthTimeoutMs)
        if (result.valid) {
          runtime.healthFailures = 0
          continue
        }
        runtime.healthFailures += 1
        if (runtime.healthFailures < 3) continue
        runtime.healthFailures = 0
        if (!runtime.status.managed) {
          this.setFailure(
            id,
            new SupervisorError(
              'service_external_not_managed',
              '外部开发服务已不可用，Electron 不会接管或终止它。'
            )
          )
        } else {
          this.setPhase(id, 'restarting', '服务持续不健康，正在恢复。')
          this.scheduleRecovery(id)
        }
      }
    } finally {
      this.monitorRunning = false
    }
  }

  private scheduleRecovery(id: ServiceId): void {
    if (this.recoveryPromises.has(id) || this.isQuitting) return
    const recovery = this.recoverRuntimeService(id).finally(() => {
      this.recoveryPromises.delete(id)
    })
    this.recoveryPromises.set(id, recovery)
  }

  private async recoverRuntimeService(id: ServiceId): Promise<void> {
    const runtime = this.runtimes[id]
    while (!this.isQuitting) {
      const cutoff = this.now() - RESTART_WINDOW_MS
      runtime.restartTimes = runtime.restartTimes.filter((time) => time >= cutoff)
      if (runtime.restartTimes.length >= MAX_RESTARTS) {
        this.setFailure(
          id,
          new SupervisorError('service_process_exited', '服务在 60 秒内连续恢复失败。')
        )
        return
      }
      runtime.restartTimes.push(this.now())
      const attempt = runtime.restartTimes.length
      runtime.status.restartAttempt = attempt
      const delay = this.timing.restartBackoffMs[attempt - 1]
      this.setPhase(id, 'restarting', `服务将在 ${delay / 1000} 秒后恢复。`)
      await this.sleep(delay)
      if (this.isQuitting) return
      await this.cleanupFailedStart(id)
      try {
        await this.startServiceOnce(id, 'restarting')
        return
      } catch (error) {
        const failure = this.asSupervisorError(error)
        this.runtimes[id].status.errorCode = failure.code
        this.runtimes[id].status.message = failure.message
        this.publish()
        if (!this.isRecoverable(failure.code)) {
          this.setFailure(id, failure)
          return
        }
      }
    }
  }

  private async cleanupFailedStart(id: ServiceId): Promise<void> {
    const runtime = this.runtimes[id]
    if (runtime.child && runtime.status.managed) {
      await this.stopService(id)
    }
  }

  private async stopService(id: ServiceId): Promise<void> {
    const runtime = this.runtimes[id]
    const child = runtime.child
    if (!child || !runtime.status.managed || !child.pid) {
      runtime.child = null
      runtime.status.phase = 'stopped'
      runtime.status.managed = false
      runtime.status.readyAt = null
      this.publish()
      return
    }
    this.intentionalStops.add(id)
    try {
      const exited = this.waitForExit(child, this.timing.shutdownTimeoutMs)
      try {
        this.signalProcess(child.pid, 'SIGTERM')
      } catch {
        // 进程可能已经退出，继续检查 exit 状态。
      }
      const graceful = await exited
      if (!graceful) {
        runtime.status.errorCode = 'service_shutdown_timeout'
        runtime.status.message = '服务未在 5 秒内退出，已强制停止。'
        try {
          this.signalProcess(child.pid, 'SIGKILL')
        } catch {
          // 进程已退出时无需再次处理。
        }
        await this.waitForExit(child, this.timing.shutdownTimeoutMs)
      }
    } finally {
      this.intentionalStops.delete(id)
      runtime.child = null
      runtime.status.phase = 'stopped'
      runtime.status.managed = false
      runtime.status.readyAt = null
      this.publish()
    }
  }

  private async waitForExit(child: ServiceProcess, timeoutMs: number): Promise<boolean> {
    if (child.exitCode !== null || child.signalCode !== null) return true
    return await new Promise((resolvePromise) => {
      let settled = false
      const finish = (value: boolean): void => {
        if (settled) return
        settled = true
        clearTimeout(timeout)
        resolvePromise(value)
      }
      const timeout = setTimeout(() => finish(false), timeoutMs)
      child.once('exit', () => finish(true))
    })
  }

  private isRecoverable(code: ServiceFailureCode): boolean {
    return [
      'service_spawn_failed',
      'service_health_timeout',
      'service_health_invalid',
      'service_process_exited'
    ].includes(code)
  }

  private asSupervisorError(error: unknown): SupervisorError {
    return error instanceof SupervisorError
      ? error
      : new SupervisorError('service_spawn_failed', '本地服务启动失败。')
  }

  private setPhase(id: ServiceId, phase: ServicePhase, message: string | null): void {
    const status = this.runtimes[id].status
    status.phase = phase
    status.message = message
    if (phase !== 'failed') status.errorCode = null
    this.publish()
  }

  private setFailure(id: ServiceId, error: SupervisorError): void {
    const status = this.runtimes[id].status
    status.phase = 'failed'
    status.errorCode = error.code
    status.message = error.message
    this.supervisorLog.write(`${id} 服务失败，code=${error.code}。`)
    this.publish()
  }

  private computeOverall(): ServicesOverall {
    const business = this.runtimes.business_api.status.phase
    const ai = this.runtimes.ai_service.status.phase
    if (business === 'stopped' && ai === 'stopped') return 'stopped'
    if (business === 'ready' && ai === 'ready') return 'ready'
    if (business === 'restarting' || ai === 'restarting') return 'recovering'
    if (business === 'ready' && (ai === 'failed' || ai === 'stopped')) return 'degraded'
    if (business === 'failed' || ai === 'failed') return 'failed'
    return 'starting'
  }

  private publish(): void {
    this.updatedAt = this.now()
    this.options.broadcast?.(this.getStatus())
  }

  private actionError(code: ServiceActionError['code'], message: string): ServiceActionOut {
    return {
      ok: false,
      snapshot: this.getStatus(),
      error: { code, message }
    }
  }
}

export function registerServicesIpc(ipcMain: IpcMain, supervisor: ServiceSupervisor): void {
  ipcMain.handle('services:get-status', () => supervisor.getStatus())
  ipcMain.handle('services:restart', (_event, target: unknown) => supervisor.restart(target))
  ipcMain.handle('services:open-logs', (_event, target: unknown) => supervisor.openLogs(target))
}

export const serviceStatusChannel = 'services:status-changed'
