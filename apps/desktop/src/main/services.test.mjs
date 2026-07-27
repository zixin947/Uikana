/* eslint-disable @typescript-eslint/explicit-function-return-type */
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { chmodSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { PassThrough } from 'node:stream'
import test from 'node:test'

import { registerServicesIpc, ServiceSupervisor } from './services.ts'

class FakeProcess extends EventEmitter {
  constructor(pid) {
    super()
    this.pid = pid
    this.stdout = new PassThrough()
    this.stderr = new PassThrough()
    this.exitCode = null
    this.signalCode = null
  }

  exit(code = 0, signal = null) {
    if (this.exitCode !== null || this.signalCode !== null) return
    this.exitCode = code
    this.signalCode = signal
    this.emit('exit', code, signal)
  }
}

function createHarness(overrides = {}) {
  const root = mkdtempSync(join(tmpdir(), 'uikana-services-'))
  let now = 1_000
  let nextPid = 100
  const launches = []
  const probes = []
  const signals = []
  const sleeps = []
  const processes = new Map()
  const supervisor = new ServiceSupervisor({
    isPackaged: false,
    appPath: root,
    resourcesPath: root,
    userDataPath: join(root, 'data'),
    logsPath: join(root, 'logs'),
    arch: 'arm64',
    enableMonitoring: false,
    resolveLaunch: (id) => ({
      executable: `/trusted/${id}`,
      args: [],
      cwd: root,
      env: {}
    }),
    spawnProcess: (launch) => {
      launches.push(launch)
      const child = new FakeProcess(nextPid)
      nextPid += 1
      processes.set(child.pid, child)
      return child
    },
    portOpen: async () => false,
    probe: async (id) => {
      probes.push(id)
      return { valid: true, invalidResponse: false }
    },
    signalProcess: (pid, signal) => {
      signals.push([pid, signal])
      processes.get(pid)?.exit(0, signal)
    },
    sleep: async (milliseconds) => {
      sleeps.push(milliseconds)
      now += milliseconds
    },
    now: () => now,
    timing: {
      startupTimeoutMs: 100,
      healthPollMs: 10,
      healthTimeoutMs: 10,
      monitorIntervalMs: 10,
      shutdownTimeoutMs: 20,
      restartBackoffMs: [10, 20, 50]
    },
    ...overrides
  })
  return { root, launches, probes, signals, sleeps, processes, supervisor }
}

test('AI 连续两次健康后才启动 Business，重复 start 共用同一任务', async (t) => {
  const harness = createHarness()
  t.after(() => rmSync(harness.root, { recursive: true, force: true }))

  const first = harness.supervisor.start()
  const second = harness.supervisor.start()
  assert.strictEqual(first, second)
  const snapshot = await first

  assert.equal(snapshot.overall, 'ready')
  assert.deepEqual(harness.probes, ['ai_service', 'ai_service', 'business_api', 'business_api'])
  assert.equal(harness.launches.length, 2)
  assert.match(harness.launches[0].executable, /ai_service$/)
  assert.match(harness.launches[1].executable, /business_api$/)
})

test('开发态只连接身份合法的外部服务且不发送终止信号', async (t) => {
  const harness = createHarness({ portOpen: async () => true })
  t.after(() => rmSync(harness.root, { recursive: true, force: true }))

  const snapshot = await harness.supervisor.start()
  assert.equal(snapshot.aiService.managed, false)
  assert.equal(snapshot.businessApi.managed, false)
  assert.equal(harness.launches.length, 0)

  const result = await harness.supervisor.restart('ai_service')
  assert.equal(result.ok, false)
  assert.equal(result.error?.code, 'service_external_not_managed')
  await harness.supervisor.shutdown()
  assert.deepEqual(harness.signals, [])
})

test('托管状态下可以从应用内重启全部服务', async (t) => {
  const harness = createHarness()
  t.after(() => rmSync(harness.root, { recursive: true, force: true }))
  await harness.supervisor.start()

  const result = await harness.supervisor.restart('all')

  assert.equal(result.ok, true)
  assert.equal(result.snapshot.overall, 'ready')
  assert.equal(result.snapshot.aiService.managed, true)
  assert.equal(result.snapshot.businessApi.managed, true)
  assert.equal(harness.launches.length, 4)
  assert.deepEqual(harness.signals, [
    [101, 'SIGTERM'],
    [100, 'SIGTERM']
  ])
})

test('生产端口冲突只返回结构化失败，不 attach 或误杀进程', async (t) => {
  const harness = createHarness({ isPackaged: true, portOpen: async () => true })
  t.after(() => rmSync(harness.root, { recursive: true, force: true }))

  const snapshot = await harness.supervisor.start()
  assert.equal(snapshot.aiService.phase, 'failed')
  assert.equal(snapshot.aiService.errorCode, 'service_port_in_use')
  assert.equal(snapshot.businessApi.phase, 'stopped')
  assert.deepEqual(harness.signals, [])
})

test('退出按 Business 到 AI 顺序终止托管进程组', async (t) => {
  const harness = createHarness()
  t.after(() => rmSync(harness.root, { recursive: true, force: true }))
  await harness.supervisor.start()

  await harness.supervisor.shutdown()

  assert.deepEqual(harness.signals, [
    [101, 'SIGTERM'],
    [100, 'SIGTERM']
  ])
  assert.equal(harness.supervisor.getStatus().overall, 'stopped')
})

test('服务输出日志完整脱敏 Bearer、常见凭据与正文标记', async (t) => {
  const harness = createHarness()
  t.after(() => rmSync(harness.root, { recursive: true, force: true }))
  await harness.supervisor.start()

  const aiProcess = harness.processes.get(100)
  aiProcess.stdout.write(
    [
      'Authorization: Bearer opaque-upper',
      'authorization=bEaReR opaque-equals',
      'AUTHORIZATION: "Bearer opaque-double"',
      "authorization='bearer opaque-single'",
      'api_key=sk-sensitive-value token: plain-token password="quoted-password"',
      'snapshotHandle=private-handle beforeContent=private-body'
    ].join('\n') + '\n'
  )
  await new Promise((resolve) => setImmediate(resolve))
  await harness.supervisor.shutdown()

  const log = readFileSync(join(harness.root, 'logs', 'services', 'ai-service.log'), 'utf8')
  assert.doesNotMatch(
    log,
    /opaque-upper|opaque-equals|opaque-double|opaque-single|sk-sensitive-value|plain-token|quoted-password|private-handle|private-body/
  )
  assert.match(log, /已脱敏/)
})

test('托管开关关闭时不启动服务', async (t) => {
  const harness = createHarness({ environment: { UIKANA_MANAGE_SERVICES: '0' } })
  t.after(() => rmSync(harness.root, { recursive: true, force: true }))

  const snapshot = await harness.supervisor.start()
  assert.equal(snapshot.overall, 'stopped')
  assert.equal(harness.launches.length, 0)
})

test('开发态两个服务共用启动器传入的数据目录', (t) => {
  const root = mkdtempSync(join(tmpdir(), 'uikana-launch-'))
  t.after(() => rmSync(root, { recursive: true, force: true }))
  mkdirSync(join(root, 'backend'), { recursive: true })
  mkdirSync(join(root, 'ai_service'), { recursive: true })
  mkdirSync(join(root, 'apps', 'desktop'), { recursive: true })
  mkdirSync(join(root, 'bin'), { recursive: true })
  writeFileSync(join(root, 'backend', 'pyproject.toml'), '')
  writeFileSync(join(root, 'ai_service', 'pyproject.toml'), '')
  writeFileSync(join(root, 'bin', 'uv'), '#!/bin/sh\n')
  chmodSync(join(root, 'bin', 'uv'), 0o755)
  const dataDirectory = join(root, 'shared-data')
  const supervisor = new ServiceSupervisor({
    isPackaged: false,
    appPath: join(root, 'apps', 'desktop'),
    resourcesPath: root,
    userDataPath: join(root, 'electron-data'),
    logsPath: join(root, 'logs'),
    arch: 'arm64',
    environment: {
      PATH: join(root, 'bin'),
      UIKANA_DATA_DIR: dataDirectory
    },
    enableMonitoring: false
  })

  const aiLaunch = supervisor.resolveLaunch('ai_service')
  const businessLaunch = supervisor.resolveLaunch('business_api')
  assert.equal(aiLaunch.env.UIKANA_DATA_DIR, dataDirectory)
  assert.equal(businessLaunch.env.UIKANA_DATA_DIR, dataDirectory)
  assert.equal(businessLaunch.env.UIKANA_AI_SERVICE_URL, 'http://127.0.0.1:8001')
})

test('首次启动失败按 1/2/5 三档退避且最多重试三次', async (t) => {
  const harness = createHarness({
    probe: async () => {
      throw new Error('offline')
    }
  })
  t.after(() => rmSync(harness.root, { recursive: true, force: true }))

  const snapshot = await harness.supervisor.start()
  assert.equal(snapshot.aiService.phase, 'failed')
  assert.equal(snapshot.aiService.restartAttempt, 3)
  assert.equal(harness.launches.length, 4)
  assert.deepEqual(harness.sleeps, [10, 20, 50])
})

test('IPC 只注册冻结 invoke channel 并校验 restart target', async (t) => {
  const harness = createHarness({ environment: { UIKANA_MANAGE_SERVICES: '0' } })
  t.after(() => rmSync(harness.root, { recursive: true, force: true }))
  const handlers = new Map()
  registerServicesIpc(
    {
      handle(channel, listener) {
        handlers.set(channel, listener)
      }
    },
    harness.supervisor
  )

  assert.deepEqual([...handlers.keys()].sort(), [
    'services:get-status',
    'services:open-logs',
    'services:restart'
  ])
  const restart = handlers.get('services:restart')
  const result = await restart({}, '../untrusted-command')
  assert.equal(result.ok, false)
  assert.equal(result.error.code, 'invalid_service_target')
})
