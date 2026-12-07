import { spawn } from 'node:child_process'
import type { IpcMain, IpcMainInvokeEvent } from 'electron'
import type {
  OrganizerBinding,
  OrganizerKind,
  OrganizerReport,
  OrganizerState
} from '../preload/organizerTypes'

interface BridgeReply {
  status: OrganizerState['status'] | 'error'
  targets?: OrganizerState['targets']
  items?: unknown[]
  results?: unknown[]
  error?: string
}

function runBridge(executable: string, request: object, timeout: number): Promise<BridgeReply> {
  return new Promise((resolve, reject) => {
    const child = spawn(executable, [], { stdio: 'pipe', windowsHide: true })
    const chunks: Buffer[] = []
    let length = 0
    const timer = setTimeout(() => {
      child.kill()
      reject(new Error('系统日程服务未及时响应。'))
    }, timeout)
    child.stderr.resume()
    child.stdin.on('error', () => {})
    child.stdout.on('data', (chunk: Buffer) => {
      length += chunk.length
      if (length > 2 * 1024 * 1024) {
        child.kill()
        reject(new Error('系统记录超出本次同步上限。'))
      } else chunks.push(chunk)
    })
    child.once('error', () => {
      clearTimeout(timer)
      reject(new Error('未能启动 macOS 日程桥接。'))
    })
    child.once('close', (code) => {
      clearTimeout(timer)
      try {
        if (code !== 0) throw new Error()
        const reply = JSON.parse(Buffer.concat(chunks).toString('utf8')) as BridgeReply
        if (reply.status === 'error') reject(new Error(reply.error || 'macOS 日程服务失败。'))
        else resolve(reply)
      } catch {
        reject(new Error('无法读取 macOS 日程服务的响应。'))
      }
    })
    child.stdin.end(JSON.stringify(request))
  })
}

export function registerOrganizerIpc(
  ipc: IpcMain,
  host: {
    trusted(event: IpcMainInvokeEvent): boolean
    port(): number
    executable(): string
    token: string
  }
): void {
  const pending = new Set<OrganizerKind>()
  function authorizeCaller(event: IpcMainInvokeEvent, kind: OrganizerKind): void {
    if (!host.trusted(event) || !['reminders', 'calendar'].includes(kind)) {
      throw new Error('日程调用来源无效。')
    }
  }
  async function api<T>(kind: OrganizerKind, action: string, payload?: unknown): Promise<T> {
    const response = await fetch(
      'http://127.0.0.1:' + host.port() + '/internal/v1/organizer/' + kind + '/' + action,
      {
        method: payload === undefined ? 'GET' : 'POST',
        headers: { Authorization: 'Bearer ' + host.token, 'Content-Type': 'application/json' },
        body: payload === undefined ? undefined : JSON.stringify(payload),
        signal: AbortSignal.timeout(8000),
        redirect: 'error'
      }
    )
    if (!response.ok) {
      const error = await response.json().catch(() => null)
      throw new Error(error?.message || '应用服务无法完成日程操作。')
    }
    return response.json() as Promise<T>
  }
  async function state(kind: OrganizerKind, ask = false): Promise<OrganizerState> {
    if (process.platform !== 'darwin') return { status: 'unsupported', targets: [], binding: null }
    const [bridge, binding] = await Promise.all([
      runBridge(
        host.executable(),
        { action: ask ? 'authorize' : 'status', kind },
        ask ? 90_000 : 5000
      ),
      api<OrganizerBinding | null>(kind, 'binding')
    ])
    return {
      status: bridge.status === 'error' ? 'denied' : bridge.status,
      targets: bridge.targets ?? [],
      binding
    }
  }
  ipc.handle('organizer:status', (event, kind: OrganizerKind) => {
    authorizeCaller(event, kind)
    return state(kind)
  })
  ipc.handle('organizer:authorize', (event, kind: OrganizerKind) => {
    authorizeCaller(event, kind)
    return state(kind, true)
  })
  ipc.handle(
    'organizer:bind',
    async (event, kind: OrganizerKind, calendarId: string | null, groupId?: string) => {
      authorizeCaller(event, kind)
      if (pending.has(kind)) throw new Error('正在同步，请稍后再试。')
      const current = await state(kind)
      const target = current.targets.find((item) => item.id === calendarId)
      if (calendarId !== null && !target) throw new Error('请先授权并选择可写入的系统列表。')
      const binding = target ? { calendarId: target.id, label: target.title, groupId } : null
      await api(kind, 'binding', binding)
      return { ...current, binding }
    }
  )
  ipc.handle('organizer:sync', async (event, kind: OrganizerKind): Promise<OrganizerReport> => {
    authorizeCaller(event, kind)
    if (pending.has(kind)) throw new Error('正在同步，请稍后再试。')
    pending.add(kind)
    try {
      const current = await state(kind)
      if (current.status !== 'granted' || !current.binding)
        throw new Error('请先授权并连接同步目标。')
      const now = Date.now()
      const day = 86_400_000
      const scope = {
        kind,
        calendarId: current.binding.calendarId,
        start: now - 30 * day,
        end: now + 365 * day
      }
      const { items } = await runBridge(host.executable(), { ...scope, action: 'snapshot' }, 18_000)
      if (!Array.isArray(items)) throw new Error('系统访问权限已变更。')
      const plan = await api<{
        ticket: string
        imported: number
        conflicts: number
        deferred: number
        mutations: unknown[]
      }>(kind, 'prepare', { ...scope, kind: undefined, items })
      let results: unknown[] = []
      try {
        if (plan.mutations.length) {
          const applied = await runBridge(
            host.executable(),
            { ...scope, action: 'apply', mutations: plan.mutations },
            45_000
          )
          if (!Array.isArray(applied.results)) throw new Error('系统访问权限已变更。')
          results = applied.results
        }
      } catch (error) {
        await api(kind, 'finish', { ticket: plan.ticket, results }).catch(() => {})
        throw error
      }
      const settled = await api<Omit<OrganizerReport, 'imported'>>(kind, 'finish', {
        ticket: plan.ticket,
        results
      })
      return {
        imported: plan.imported,
        exported: settled.exported,
        conflicts: plan.conflicts + settled.conflicts,
        pending: plan.deferred + settled.pending
      }
    } finally {
      pending.delete(kind)
    }
  })
}
