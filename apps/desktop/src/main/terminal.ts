import { spawn, type ChildProcessWithoutNullStreams } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { realpath } from 'node:fs/promises'
import { createInterface } from 'node:readline'
import { BrowserWindow, dialog, type IpcMain, type IpcMainInvokeEvent } from 'electron'
import type { DesktopTerminal, TerminalSize, TerminalSnapshot } from '../preload/terminalTypes'

interface Entry {
  shell: DesktopTerminal
  cwd: string
  process: ChildProcessWithoutNullStreams
  output: TerminalSnapshot['output']
  bytes: number
  sequence: number
  stopping: boolean
}

interface BoundWorkspace {
  path: string
  name: string
}

const maxReplay = 1024 * 1024
const maxTerminals = 8
const safeId = /^[a-zA-Z0-9_.:-]{1,256}$/

function dimension(value: number, fallback: number): number {
  return Number.isFinite(value) ? Math.max(2, Math.min(500, Math.trunc(value))) : fallback
}

function dimensions(size: TerminalSize): TerminalSize {
  return { cols: dimension(size?.cols, 80), rows: dimension(size?.rows, 24) }
}

function send(entry: Entry, frame: object): void {
  if (
    !entry.stopping &&
    entry.process.stdin.writable &&
    entry.process.stdin.writableLength < 256 * 1024
  ) {
    entry.process.stdin.write(JSON.stringify(frame) + '\n')
  }
}

function close(entry: Entry): void {
  if (entry.stopping || entry.process.exitCode !== null || entry.process.signalCode !== null) return
  entry.stopping = true
  entry.process.stdin.end()
  const timer = setTimeout(() => entry.process.kill('SIGTERM'), 2000)
  timer.unref()
  entry.process.once('close', () => clearTimeout(timer))
}

function start(
  executable: string,
  conversationId: string,
  workspace: BoundWorkspace,
  size: TerminalSize,
  command?: string
): Entry {
  const { cols, rows } = dimensions(size)
  const args = ['desktop-terminal', '--cols', String(cols), '--rows', String(rows)]
  if (command) args.push('--command', command)
  const env: NodeJS.ProcessEnv = { TERM: 'xterm-256color', COLORTERM: 'truecolor' }
  for (const key of [
    'PATH',
    'HOME',
    'USER',
    'LOGNAME',
    'SHELL',
    'TMPDIR',
    'LANG',
    'LC_ALL',
    'ComSpec',
    'SystemRoot'
  ]) {
    if (process.env[key]) env[key] = process.env[key]
  }
  const child = spawn(executable, args, {
    cwd: workspace.path,
    env,
    stdio: 'pipe',
    windowsHide: true
  })
  child.stdin.on('error', () => {})
  child.stderr.resume()
  const shell: DesktopTerminal = {
    id: randomUUID(),
    conversationId,
    workspaceName: workspace.name,
    state: 'starting',
    exitCode: null
  }
  const entry: Entry = {
    shell,
    cwd: workspace.path,
    process: child,
    output: [],
    bytes: 0,
    sequence: 0,
    stopping: false
  }
  const lines = createInterface({ input: child.stdout })
  lines.on('line', (line) => {
    try {
      const frame = JSON.parse(line)
      if (frame.kind === 'ready') shell.state = 'running'
      if (frame.kind === 'data' && typeof frame.data === 'string') {
        const bytes = frame.data.length
        if (bytes > maxReplay) return
        entry.output.push({ sequence: ++entry.sequence, data: frame.data })
        entry.bytes += bytes
        while (entry.bytes > maxReplay || entry.output.length > 768) {
          entry.bytes -= entry.output.shift()!.data.length
        }
      }
      if (frame.kind === 'exit' && Number.isInteger(frame.exitCode)) {
        shell.exitCode = frame.exitCode
        shell.state = 'exited'
      }
    } catch {
      shell.state = 'failed'
      close(entry)
    }
  })
  child.once('error', () => {
    shell.state = 'failed'
  })
  child.once('close', (code) => {
    lines.close()
    if (shell.state === 'starting' || shell.state === 'failed') {
      shell.state = 'failed'
    } else {
      shell.state = 'exited'
    }
    shell.exitCode ??= code
  })
  return entry
}

export function registerTerminalIpc(
  ipc: IpcMain,
  host: {
    trusted: (event: IpcMainInvokeEvent) => boolean
    port: () => number
    executable: () => string
  }
): void {
  const windows = new Map<number, Map<string, Entry>>()
  function terminals(event: IpcMainInvokeEvent): Map<string, Entry> {
    if (!host.trusted(event)) throw new Error('终端调用来源无效。')
    const owner = event.sender.id
    let entries = windows.get(owner)
    if (!entries) {
      const ownedEntries = new Map<string, Entry>()
      entries = ownedEntries
      windows.set(owner, ownedEntries)
      event.sender.once('destroyed', () => {
        ownedEntries.forEach(close)
        windows.delete(owner)
      })
    }
    return entries
  }
  function owned(event: IpcMainInvokeEvent, id: string): Entry {
    const entry = terminals(event).get(id)
    if (!entry) throw new Error('终端不存在或已关闭。')
    return entry
  }
  async function api(path: string): Promise<Record<string, unknown>> {
    const response = await fetch('http://127.0.0.1:' + host.port() + '/api/v1/' + path, {
      redirect: 'error',
      signal: AbortSignal.timeout(3000)
    })
    if (!response.ok) throw new Error('工作区或命令记录不可用。')
    return response.json()
  }
  async function bound(conversationId: string): Promise<BoundWorkspace> {
    if (typeof conversationId !== 'string' || !safeId.test(conversationId)) {
      throw new Error('会话标识无效。')
    }
    const saved = await api('conversations/' + encodeURIComponent(conversationId) + '/workspace')
    if (
      typeof saved.workspacePath !== 'string' ||
      saved.conversationId !== conversationId ||
      saved.missing ||
      !saved.workspaceId ||
      saved.accessStatus === 'denied'
    ) {
      throw new Error('请先为当前 Agent 会话关联可访问的工作文件夹。')
    }
    const path = await realpath(saved.workspacePath)
    if (path !== saved.workspacePath) throw new Error('工作文件夹已变更，请重新关联后打开终端。')
    return { path, name: String(saved.workspaceName || '') }
  }
  function launch(
    entries: Map<string, Entry>,
    conversationId: string,
    workspace: BoundWorkspace,
    size: TerminalSize,
    command?: string
  ): DesktopTerminal {
    if (entries.size >= maxTerminals) {
      for (const [key, item] of entries) {
        if (item.shell.state === 'exited' || item.shell.state === 'failed') entries.delete(key)
      }
      if (entries.size >= maxTerminals) throw new Error('终端数量已达上限，请先关闭一个终端。')
    }
    const entry = start(host.executable(), conversationId, workspace, size, command)
    entries.set(entry.shell.id, entry)
    return entry.shell
  }
  ipc.handle('terminal:start', async (event, conversationId: string, size: TerminalSize) => {
    const entries = terminals(event)
    const workspace = await bound(conversationId)
    if (event.sender.isDestroyed()) throw new Error('窗口已关闭。')
    for (const item of entries.values()) {
      if (item.shell.conversationId === conversationId && item.cwd !== workspace.path) close(item)
    }
    return launch(entries, conversationId, workspace, size)
  })
  ipc.handle('terminal:read', (event, id: string, after: number) => {
    const entry = owned(event, id)
    const offset = Number.isSafeInteger(after) && after >= 0 ? after : 0
    return {
      ...entry.shell,
      reset: offset > 0 && offset < (entry.output[0]?.sequence ?? 1) - 1,
      output: entry.output.filter((item) => item.sequence > offset)
    } satisfies TerminalSnapshot
  })
  ipc.handle('terminal:write', (event, id: string, text: string) => {
    const entry = owned(event, id)
    if (typeof text !== 'string' || Buffer.byteLength(text) > 64 * 1024)
      throw new Error('终端输入过长。')
    send(entry, { op: 'input', data: Buffer.from(text).toString('base64') })
  })
  ipc.handle('terminal:resize', (event, id: string, size: TerminalSize) => {
    send(owned(event, id), { op: 'resize', ...dimensions(size) })
  })
  ipc.handle('terminal:close', (event, id: string) => {
    const entry = owned(event, id)
    close(entry)
    terminals(event).delete(id)
  })
  ipc.handle(
    'terminal:rerun',
    async (event, conversationId: string, runId: string, taskId: string, size: TerminalSize) => {
      const entries = terminals(event)
      if (!safeId.test(runId) || !safeId.test(taskId)) throw new Error('命令标识无效。')
      const workspace = await bound(conversationId)
      const run = await api('agent-runs/' + encodeURIComponent(runId))
      if (run.conversationId !== conversationId || run.workspacePath !== workspace.path) {
        throw new Error('仅能在命令原来的工作目录重跑。')
      }
      const step =
        Array.isArray(run.steps) &&
        run.steps.find(
          (row) =>
            row.toolName === 'bash' &&
            row.toolCallId === taskId &&
            row.status === 'failed' &&
            Number.isInteger(row.exitCode) &&
            row.exitCode > 0
        )
      const job =
        Array.isArray(run.commandJobs) &&
        run.commandJobs.find(
          (row) =>
            row.id === taskId &&
            row.status === 'failed' &&
            Number.isInteger(row.exitCode) &&
            row.exitCode > 0
        )
      const command = step?.args?.command || job?.command
      if (
        typeof command !== 'string' ||
        !command ||
        command.includes('[redacted]') ||
        command.includes('\0') ||
        command.length >= (step ? 2048 : 4096)
      ) {
        throw new Error('命令不可重跑，有可能已截断或包含脱敏内容。')
      }
      const window = BrowserWindow.fromWebContents(event.sender)
      if (!window) throw new Error('窗口已关闭。')
      const result = await dialog.showMessageBox(window, {
        type: 'question',
        title: '重跑命令',
        message: '在工作区终端中重跑命令？',
        detail: command,
        buttons: ['取消', '重跑'],
        defaultId: 0,
        cancelId: 0
      })
      if (result.response !== 1) return null
      if (event.sender.isDestroyed() || (await bound(conversationId)).path !== workspace.path) {
        throw new Error('工作文件夹已变更，请重新确认命令。')
      }
      return launch(entries, conversationId, workspace, size, command)
    }
  )
}
