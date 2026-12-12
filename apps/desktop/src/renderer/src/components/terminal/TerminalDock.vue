<script setup lang="ts">
import { computed, nextTick, ref, useTemplateRef, watch } from 'vue'
import { Copy, Play, RotateCcw, Square, Terminal as TerminalIcon, X } from '@lucide/vue'
import type { DesktopTerminal } from '../../../../preload/terminalTypes'
import { useChatStore } from '../../stores/chat'
import { useInterfaceStore } from '../../stores/interface'
import { useTerminalsStore } from '../../stores/terminals'

const props = defineProps<{ expanded?: boolean }>()
const chat = useChatStore()
const ui = useInterfaceStore()
const terminals = useTerminalsStore()
const tab = ref<'shell' | 'commands'>(props.expanded ? 'shell' : 'commands')
const mount = useTemplateRef<HTMLDivElement>('screen')
const filter = ref('')
const error = ref('')
const busy = ref(false)
const stopping = ref<string[]>([])
const terminal = computed(() => terminals.byConversation[chat.activeConversationId])
const canBind = computed(
  () => chat.activeConversation?.mode !== 'chat' && !!chat.activeConversation
)
const workspace = computed(
  () => chat.activeWorkspace?.workspacePath || chat.activeConversation?.workspacePath
)
const commandLabels: Record<string, string> = {
  running: '运行中',
  done: '已完成',
  completed: '已完成',
  failed: '失败',
  interrupted: '已中断',
  killed: '已停止',
  cancelled: '已停止',
  timed_out: '已超时'
}
const shellLabels = {
  starting: '正在启动',
  running: '运行中',
  exited: '已结束',
  failed: '启动失败'
}
const commands = computed(() =>
  chat.activeAgentRuns
    .flatMap((run) => [
      ...(run.steps ?? []).flatMap((step) =>
        step.toolName === 'bash' &&
        typeof step.args.command === 'string' &&
        !run.commandJobs?.some((job) => job.id === step.jobId)
          ? [
              {
                runId: run.id,
                id: step.toolCallId,
                command: step.args.command,
                output: step.output,
                status: step.jobId ? 'background' : (step.commandState ?? step.status),
                exitCode: step.exitCode,
                kind: 'call' as const
              }
            ]
          : []
      ),
      ...(run.commandJobs ?? []).map((job) => ({ ...job, runId: run.id, kind: 'job' as const }))
    ])
    .filter((row) =>
      (row.command + '\n' + (row.output ?? ''))
        .toLowerCase()
        .includes(filter.value.trim().toLowerCase())
    )
)

function showError(reason: unknown, fallback: string): void {
  error.value =
    reason instanceof Error
      ? reason.message.replace(/^Error invoking remote method '[^']+': Error: /, '')
      : fallback
}

watch(
  () => chat.activeConversationId,
  () => {
    error.value = ''
    stopping.value = []
  }
)

watch(
  [() => mount.value, () => terminal.value?.id],
  async ([node, id], _, dispose) => {
    if (!node || !id || !window.api?.terminal) return
    let active = true
    let timer: ReturnType<typeof setTimeout> | undefined
    let cursor = 0
    dispose(() => {
      active = false
    })
    const modules = await Promise.all([
      import('@xterm/xterm'),
      import('@xterm/addon-fit'),
      import('@xterm/xterm/css/xterm.css')
    ]).catch((reason: unknown) => {
      if (active) showError(reason, '终端组件加载失败，请重新打开终端。')
    })
    if (!active || !modules || !node.isConnected) return
    const [{ Terminal }, { FitAddon }] = modules
    const styles = getComputedStyle(node)
    const view = new Terminal({
      fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace',
      fontSize: 13,
      scrollback: 1500,
      theme: {
        background: styles.getPropertyValue('--ui-bg').trim(),
        foreground: styles.getPropertyValue('--ui-text').trim()
      }
    })
    const fit = new FitAddon()
    view.loadAddon(fit)
    view.open(node)
    const data = view.onData((text) => {
      if (terminal.value?.state === 'running')
        void window.api.terminal.write(id, text).catch((reason) => {
          if (active) showError(reason, '终端输入失败')
        })
    })
    let previousSize = ''
    const resize = new ResizeObserver(() => {
      fit.fit()
      const size = `${view.cols}x${view.rows}`
      if (size === previousSize) return
      previousSize = size
      void window.api.terminal.resize(id, { cols: view.cols, rows: view.rows }).catch(() => {})
    })
    resize.observe(node)
    const owner = chat.activeConversationId
    const poll = async (): Promise<void> => {
      try {
        const snapshot = await window.api.terminal.read(id, cursor)
        if (!active || terminals.byConversation[owner]?.id !== id) return
        if (snapshot.reset) view.reset()
        for (const frame of snapshot.output) {
          view.write(Uint8Array.from(atob(frame.data), (character) => character.charCodeAt(0)))
          cursor = frame.sequence
        }
        const current = terminals.byConversation[owner]
        if (current.state !== snapshot.state || current.exitCode !== snapshot.exitCode) {
          current.state = snapshot.state
          current.exitCode = snapshot.exitCode
        }
        if (snapshot.state === 'starting' || snapshot.state === 'running')
          timer = setTimeout(poll, 120)
      } catch (reason) {
        if (active) showError(reason, '读取终端输出失败')
      }
    }
    void poll()
    view.focus()
    dispose(() => {
      active = false
      clearTimeout(timer)
      resize.disconnect()
      data.dispose()
      view.dispose()
    })
  },
  { flush: 'post' }
)

watch(
  [tab, () => chat.activeConversationId],
  ([current], _, dispose) => {
    if (current !== 'commands') return
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout> | undefined
    const poll = async (): Promise<void> => {
      const runs = chat.activeAgentRuns.filter(
        (run) =>
          ['running', 'waiting_approval'].includes(run.status) &&
          run.steps?.some((step) => step.jobId)
      )
      for (const run of runs) {
        try {
          await chat.readCommandJobs(run.id, controller.signal)
        } catch (reason) {
          if (!controller.signal.aborted) showError(reason, '读取后台命令失败')
        }
      }
      if (!controller.signal.aborted) timer = setTimeout(poll, 900)
    }
    void poll()
    dispose(() => {
      controller.abort()
      clearTimeout(timer)
    })
  },
  { immediate: true }
)

async function openShell(runId?: string, taskId?: string): Promise<void> {
  if (busy.value || !window.api?.terminal) return
  const owner = chat.activeConversationId
  error.value = ''
  busy.value = true
  try {
    const size = { cols: 80, rows: 24 }
    const created: DesktopTerminal | null =
      runId && taskId
        ? await window.api.terminal.rerun(owner, runId, taskId, size)
        : await window.api.terminal.start(owner, size)
    if (!created) return
    await terminals.register(created)
    if (chat.activeConversationId === owner) tab.value = 'shell'
  } catch (reason) {
    if (chat.activeConversationId === owner) showError(reason, '打开终端失败')
  } finally {
    busy.value = false
  }
}

async function closeShell(): Promise<void> {
  const current = terminal.value
  if (!current) return
  try {
    await window.api.terminal.close(current.id)
    if (terminals.byConversation[current.conversationId]?.id === current.id)
      delete terminals.byConversation[current.conversationId]
  } catch (reason) {
    showError(reason, '关闭终端失败')
  }
}

async function stop(row: (typeof commands.value)[number]): Promise<void> {
  stopping.value.push(row.id)
  try {
    await chat.stopCommand(row.runId, row.id, row.kind)
  } catch (reason) {
    stopping.value = stopping.value.filter((id) => row.id !== id)
    showError(reason, '停止命令失败')
  }
}

async function copyLogs(): Promise<void> {
  try {
    await navigator.clipboard.writeText(
      commands.value.map((row) => [row.command, row.output].filter(Boolean).join('\n')).join('\n\n')
    )
    ui.notify('已复制命令日志')
  } catch (reason) {
    showError(reason, '复制失败')
  }
}

async function bindWorkspace(): Promise<void> {
  await chat.selectWorkspace()
  await nextTick()
  if (workspace.value) await openShell()
}

function dismiss(): void {
  if (props.expanded) ui.returnToConversation()
  else ui.commandActivityOpen = false
}
</script>

<template>
  <section class="terminal-workspace" :class="{ expanded }" aria-label="工作区终端">
    <header :data-window-drag="expanded || undefined">
      <TerminalIcon :size="16" />
      <nav aria-label="终端页面">
        <button type="button" :aria-pressed="tab === 'shell'" @click="tab = 'shell'">终端</button>
        <button type="button" :aria-pressed="tab === 'commands'" @click="tab = 'commands'">
          Agent 命令
        </button>
      </nav>
      <span
        v-if="terminal?.state === 'running'"
        class="running-indicator"
        title="终端运行中"
        role="status"
        aria-label="终端运行中"
      />
      <button type="button" aria-label="收起终端" title="收起终端" @click="dismiss">
        <X :size="16" />
      </button>
    </header>
    <p v-if="error" class="terminal-error" role="alert">{{ error }}</p>
    <div v-if="tab === 'shell'" class="terminal-shell">
      <div v-if="terminal" class="terminal-toolbar">
        <span>{{ terminal.workspaceName }}</span>
        <span class="muted" role="status">
          {{ shellLabels[terminal.state]
          }}<template v-if="terminal.exitCode !== null"> · 退出码 {{ terminal.exitCode }}</template>
        </span>
        <button
          v-if="terminal.state === 'exited' || terminal.state === 'failed'"
          type="button"
          :disabled="busy"
          @click="openShell()"
        >
          <RotateCcw :size="13" />重新打开
        </button>
        <button v-else type="button" @click="closeShell"><Square :size="13" />关闭终端</button>
      </div>
      <div v-if="terminal" class="terminal-viewport">
        <div ref="screen" class="terminal-screen" />
      </div>
      <div v-else class="terminal-empty">
        <TerminalIcon :size="22" />
        <p>{{ workspace ? '在当前工作文件夹中使用系统 Shell。' : '当前会话未关联工作文件夹。' }}</p>
        <button v-if="workspace" type="button" :disabled="busy" @click="openShell()">
          <Play :size="14" />打开终端
        </button>
        <button v-else-if="canBind" type="button" @click="bindWorkspace">选择工作文件夹</button>
      </div>
    </div>
    <div v-else class="terminal-commands">
      <div class="terminal-toolbar">
        <input
          v-model="filter"
          type="search"
          aria-label="搜索命令与输出"
          placeholder="搜索命令与输出"
        />
        <button type="button" :disabled="!commands.length" @click="copyLogs">
          <Copy :size="14" />复制日志
        </button>
      </div>
      <p v-if="!commands.length" class="terminal-empty">
        {{ filter ? '没有匹配的命令。' : '当前会话暂无命令记录。' }}
      </p>
      <ul v-else class="terminal-log">
        <li v-for="row in commands" :key="row.id">
          <div class="command-summary">
            <code>{{ row.command }}</code>
            <span class="muted"
              >{{ commandLabels[row.status] ?? '已派发'
              }}<template v-if="row.exitCode != null"> · {{ row.exitCode }}</template></span
            >
            <button
              v-if="row.status === 'running'"
              type="button"
              :disabled="stopping.includes(row.id)"
              @click="stop(row)"
            >
              <Square :size="12" />{{ stopping.includes(row.id) ? '正在停止' : '停止' }}
            </button>
            <button
              v-if="row.status === 'failed' && row.exitCode != null && row.exitCode > 0"
              type="button"
              :disabled="busy || !workspace"
              @click="openShell(row.runId, row.id)"
            >
              <RotateCcw :size="13" />重跑
            </button>
          </div>
          <pre v-if="row.output">{{ row.output }}</pre>
        </li>
      </ul>
    </div>
  </section>
</template>

<style scoped>
.terminal-workspace {
  position: absolute;
  inset: auto 12px 10px;
  z-index: 20;
  display: flex;
  flex-direction: column;
  height: min(42dvh, 390px);
  min-height: 0;
  min-width: 0;
  overflow: hidden;
  border: 1px solid var(--ui-border);
  border-radius: 9px;
  background: var(--ui-bg);
  color: var(--ui-text);
}
.terminal-workspace.expanded {
  position: static;
  z-index: auto;
  height: auto;
  border: 0;
  border-radius: 0;
}
header,
nav,
.terminal-toolbar,
.command-summary {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
header {
  padding: 8px 12px;
  border-bottom: 1px solid var(--ui-border);
}
.expanded header {
  padding-left: calc(12px + var(--window-content-leading-inset, var(--window-leading-inset, 0px)));
}
header nav {
  flex: 1;
}
.terminal-toolbar {
  padding: 7px 12px;
  border-bottom: 1px solid var(--ui-border);
}
.terminal-toolbar > :first-child,
.command-summary code {
  flex: 1;
  min-width: 0;
}
.terminal-workspace button,
.terminal-workspace input {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
  padding: 5px 8px;
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  background: var(--ui-sidebar);
  color: inherit;
  font: inherit;
  font-size: 12px;
}
.terminal-workspace button {
  cursor: pointer;
  white-space: nowrap;
}
.terminal-workspace button[aria-pressed='true'] {
  border-color: var(--ui-muted);
}
.terminal-workspace button:disabled {
  opacity: 0.45;
  cursor: default;
}
.terminal-shell,
.terminal-commands {
  display: flex;
  min-height: 0;
  flex: 1;
  flex-direction: column;
  font-size: 13px;
}
.terminal-viewport {
  position: relative;
  flex: 1;
  min-height: 0;
  overflow: hidden;
}
.terminal-screen {
  position: absolute;
  inset: 8px;
  overflow: hidden;
}
.terminal-empty {
  flex: 1;
  display: grid;
  place-content: center;
  justify-items: center;
  text-align: center;
  padding: 8px;
  color: var(--ui-muted);
}
.terminal-log {
  margin: 0;
  padding: 0;
  list-style: none;
  overflow: auto;
}
.terminal-log li {
  border-bottom: 1px solid var(--ui-border);
  padding: 8px 12px;
}
.terminal-log code,
.terminal-log pre {
  user-select: text;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
.terminal-log pre {
  margin: 6px 0 0;
  font-size: 12px;
  color: var(--ui-muted);
}
.muted {
  color: var(--ui-muted);
}
.terminal-error {
  margin: 5px 12px;
  font-size: 12px;
  color: var(--ui-danger, #d45f66);
}
.running-indicator {
  flex: none;
  width: 7px;
  height: 7px;
  background: #68b991;
  border-radius: 50%;
}
</style>
