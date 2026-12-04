<script setup lang="ts">
import {
  ArrowDownToLine,
  Check,
  Copy,
  ChevronDown,
  ChevronUp,
  Search,
  LoaderCircle,
  RefreshCcw,
  RotateCcw,
  Square,
  Terminal,
  X
} from '@lucide/vue'
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import ResizeHandle from '../layout/ResizeHandle.vue'
import { useInterfaceStore } from '../../stores/interface'
import { useChatStore } from '../../stores/chat'
import { useServicesStore } from '../../stores/services'
import { formatTerminalTranscript, useTerminalJobsStore } from '../../stores/terminalJobs'
import type { TerminalJob, TerminalJobStatus } from '../../stores/terminalJobs'

const ui = useInterfaceStore()
const terminalMaxHeight = computed(() => Math.max(160, Math.floor(ui.viewportHeight * 0.48)))
const chatStore = useChatStore()
const servicesStore = useServicesStore()
const terminalJobsStore = useTerminalJobsStore()
const { activeWorkspace } = storeToRefs(chatStore)
const { canUseAi } = storeToRefs(servicesStore)
const {
  activeConversationId,
  isLoading,
  isPanelOpen,
  jobs,
  listError,
  operationError,
  outputError,
  rerunConfirmation,
  rerunningJobIds,
  runningCount,
  selectedJob,
  stoppingJobIds,
  streamError,
  streamStatus
} = storeToRefs(terminalJobsStore)

const outputRef = ref<HTMLElement | null>(null)
const autoFollow = ref(true)
const searchText = ref('')
const searchIndex = ref(0)
const transcript = computed(() =>
  selectedJob.value ? formatTerminalTranscript(selectedJob.value) : ''
)
const searchSegments = computed(() => {
  const text = transcript.value
  const query = searchText.value.toLocaleLowerCase()
  if (!query) return [{ text, match: -1 }]
  const lower = text.toLocaleLowerCase()
  const parts: { text: string; match: number }[] = []
  let offset = 0,
    count = 0,
    at = lower.indexOf(query)
  while (at !== -1 && count < 500) {
    if (at > offset) parts.push({ text: text.slice(offset, at), match: -1 })
    parts.push({ text: text.slice(at, at + query.length), match: count++ })
    offset = at + query.length
    at = lower.indexOf(query, offset)
  }
  parts.push({ text: text.slice(offset), match: -1 })
  return parts
})
const matchCount = computed(() => searchSegments.value.filter((part) => part.match >= 0).length)
async function jumpMatch(direction: number): Promise<void> {
  if (!matchCount.value) return
  searchIndex.value = (searchIndex.value + direction + matchCount.value) % matchCount.value
  autoFollow.value = false
  await nextTick()
  outputRef.value
    ?.querySelector(`[data-output-match="${searchIndex.value}"]`)
    ?.scrollIntoView({ block: 'center' })
}
watch([searchText, () => selectedJob.value?.id], () => {
  searchIndex.value = 0
  void jumpMatch(0)
})
const copyState = ref('')
let copyStateTimer: number | null = null

const rerunCandidate = computed(() => {
  const confirmation = rerunConfirmation.value
  return confirmation ? (jobs.value.find((job) => job.id === confirmation.jobId) ?? null) : null
})

const streamStatusLabel = computed(() => {
  const labels = {
    idle: '实时连接未开启',
    connecting: '正在连接实时输出',
    connected: '实时输出已连接',
    reconnecting: '正在恢复实时连接',
    disconnected: '实时连接已断开',
    integration_unavailable: '集成未就绪'
  }
  return labels[streamStatus.value]
})

watch(
  () => selectedJob.value?.outputCursor,
  async () => {
    if (!autoFollow.value) return
    await scrollToBottom()
  },
  { flush: 'post' }
)

watch(
  [
    isPanelOpen,
    activeConversationId,
    () => activeWorkspace.value.workspaceId,
    () => activeWorkspace.value.workspacePath
  ],
  () => {
    terminalJobsStore.cancelRerunConfirmation()
    copyState.value = ''
  }
)

onBeforeUnmount(() => {
  if (copyStateTimer !== null) window.clearTimeout(copyStateTimer)
})

function selectJob(jobId: string): void {
  terminalJobsStore.selectJob(jobId)
  autoFollow.value = true
}

async function scrollToBottom(): Promise<void> {
  await nextTick()
  if (outputRef.value) outputRef.value.scrollTop = outputRef.value.scrollHeight
}

function handleJumpToBottom(): void {
  autoFollow.value = true
  void scrollToBottom()
}

async function copyOutput(): Promise<void> {
  if (!selectedJob.value) return
  try {
    await navigator.clipboard.writeText(formatTerminalTranscript(selectedJob.value))
    showCopyState('已复制')
  } catch {
    showCopyState('复制失败')
  }
}

function showCopyState(message: string): void {
  copyState.value = message
  if (copyStateTimer !== null) window.clearTimeout(copyStateTimer)
  copyStateTimer = window.setTimeout(() => {
    copyState.value = ''
    copyStateTimer = null
  }, 1800)
}

function requestRerun(job: TerminalJob): void {
  if (!canUseAi.value || !job.canRerun || job.status === 'running') return
  terminalJobsStore.beginRerunConfirmation(job.id)
}

async function confirmRerun(): Promise<void> {
  const job = rerunCandidate.value
  if (!job || rerunningJobIds.value.includes(job.id)) return
  await terminalJobsStore.confirmRerun()
}

function formatStatus(status: TerminalJobStatus): string {
  const labels: Record<TerminalJobStatus, string> = {
    running: '运行中',
    succeeded: '已完成',
    failed: '失败',
    killed: '已终止',
    interrupted: '已中断'
  }
  return labels[status]
}

function formatDuration(durationMs: number | null): string {
  if (durationMs === null) return '耗时计算中'
  if (durationMs < 1000) return `${durationMs} ms`
  const seconds = durationMs / 1000
  if (seconds < 60) return `${seconds.toFixed(seconds < 10 ? 1 : 0)} 秒`
  const minutes = Math.floor(seconds / 60)
  return `${minutes} 分 ${Math.floor(seconds % 60)} 秒`
}

function formatUpdatedAt(value: number): string {
  if (!value) return '更新时间未知'
  const date = new Date(value < 1_000_000_000_000 ? value * 1000 : value)
  return Number.isNaN(date.getTime()) ? '更新时间未知' : date.toLocaleString('zh-CN')
}
</script>

<template>
  <section
    v-if="isPanelOpen"
    class="terminal-dock"
    :style="{ height: `${Math.min(ui.preferences.terminalHeight, terminalMaxHeight)}px` }"
    aria-label="终端任务面板"
  >
    <ResizeHandle
      v-model="ui.preferences.terminalHeight"
      axis="vertical"
      :min="160"
      :max="terminalMaxHeight"
      :default-value="260"
      reverse
      label="调整终端高度"
    />
    <header class="dock-toolbar">
      <div class="dock-title">
        <Terminal :size="17" />
        <strong>终端任务</strong>
        <span v-if="runningCount">{{ runningCount }} 个运行中</span>
      </div>
      <div class="dock-status" :class="`status-${streamStatus}`" role="status">
        <span aria-hidden="true"></span>
        {{ streamStatusLabel }}
      </div>
      <div class="dock-actions">
        <button
          type="button"
          title="刷新任务"
          aria-label="刷新终端任务"
          :disabled="isLoading"
          @click="terminalJobsStore.refresh"
        >
          <LoaderCircle v-if="isLoading" class="spin" :size="15" />
          <RefreshCcw v-else :size="15" />
        </button>
        <button
          type="button"
          title="关闭 Terminal"
          aria-label="关闭终端任务面板"
          @click="terminalJobsStore.closePanel"
        >
          <X :size="16" />
        </button>
      </div>
    </header>

    <div class="dock-body">
      <nav class="job-list" aria-label="终端任务列表">
        <p v-if="listError" class="inline-error" role="alert">{{ listError }}</p>
        <p v-if="!canUseAi" class="degraded-hint" role="status">
          {{ servicesStore.aiUnavailableMessage }}历史输出仍可查看。
        </p>
        <p v-if="!isLoading && !jobs.length && !listError" class="empty-state">暂无终端任务</p>
        <button
          v-for="job in jobs"
          :key="job.id"
          class="job-row"
          :class="[{ selected: selectedJob?.id === job.id }, `status-${job.status}`]"
          type="button"
          @click="selectJob(job.id)"
        >
          <span class="job-status-dot" aria-hidden="true"></span>
          <span class="job-row-main">
            <strong :title="job.displayCommand">{{ job.displayCommand }}</strong>
            <small>{{ job.cwdRelative || '工作区根目录' }}</small>
          </span>
          <span class="job-row-meta">
            <span>{{ formatStatus(job.status) }}</span>
            <small>{{ formatDuration(job.durationMs) }}</small>
          </span>
        </button>
      </nav>

      <section class="output-pane" aria-label="任务输出">
        <template v-if="selectedJob">
          <header class="output-header">
            <div class="output-heading">
              <strong :title="selectedJob.displayCommand">{{ selectedJob.displayCommand }}</strong>
              <div class="job-facts">
                <span>{{ formatStatus(selectedJob.status) }}</span>
                <span>{{ selectedJob.cwdRelative || '工作区根目录' }}</span>
                <span v-if="selectedJob.exitCode !== null">退出码 {{ selectedJob.exitCode }}</span>
                <span>{{ formatDuration(selectedJob.durationMs) }}</span>
                <span>{{ formatUpdatedAt(selectedJob.updatedAt) }}</span>
              </div>
            </div>
            <div class="output-actions">
              <button
                type="button"
                :disabled="
                  !canUseAi ||
                  selectedJob.status !== 'running' ||
                  !selectedJob.canStop ||
                  stoppingJobIds.includes(selectedJob.id)
                "
                :title="canUseAi ? '终止任务' : servicesStore.aiUnavailableMessage"
                @click="terminalJobsStore.stopJob(selectedJob.id)"
              >
                <LoaderCircle
                  v-if="stoppingJobIds.includes(selectedJob.id)"
                  class="spin"
                  :size="14"
                />
                <Square v-else :size="13" />
                终止
              </button>
              <button
                type="button"
                :disabled="
                  !canUseAi ||
                  selectedJob.status === 'running' ||
                  !selectedJob.canRerun ||
                  rerunningJobIds.includes(selectedJob.id)
                "
                :title="
                  !canUseAi
                    ? servicesStore.aiUnavailableMessage
                    : selectedJob.rerunBlockReason || '重新运行'
                "
                @click="requestRerun(selectedJob)"
              >
                <RotateCcw :size="14" />
                重新运行
              </button>
            </div>
          </header>

          <p
            v-if="!selectedJob.canRerun && selectedJob.status !== 'running'"
            class="blocked-reason"
          >
            不可重新运行：{{ selectedJob.rerunBlockReason || '旧任务缺少安全重跑数据' }}
          </p>
          <p v-if="selectedJob.truncated" class="truncated-hint" role="status">
            输出前段已截断，当前显示服务端保留的最新内容。
          </p>
          <p v-if="operationError" class="inline-error" role="alert">{{ operationError }}</p>
          <p v-if="outputError" class="inline-error" role="alert">{{ outputError }}</p>
          <p v-if="streamError" class="stream-hint" role="status">{{ streamError }}</p>

          <div class="output-search">
            <Search :size="13" /><input
              v-model="searchText"
              type="search"
              aria-label="搜索终端输出"
              placeholder="搜索输出"
              @keydown.enter.prevent="jumpMatch($event.shiftKey ? -1 : 1)"
              @keydown.esc="searchText = ''"
            /><small v-if="searchText"
              >{{ matchCount ? searchIndex + 1 : 0 }} / {{ matchCount
              }}{{ matchCount === 500 ? '+' : '' }}</small
            ><button
              type="button"
              aria-label="上一个匹配"
              :disabled="!matchCount"
              @click="jumpMatch(-1)"
            >
              <ChevronUp :size="14" /></button
            ><button
              type="button"
              aria-label="下一个匹配"
              :disabled="!matchCount"
              @click="jumpMatch(1)"
            >
              <ChevronDown :size="14" />
            </button>
          </div>
          <pre
            ref="outputRef"
            class="terminal-output"
            tabindex="0"
          ><template v-for="(part, index) in searchSegments" :key="index"><mark v-if="part.match >= 0" :data-output-match="part.match" :class="{ current: part.match === searchIndex }">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></pre>

          <footer class="output-footer">
            <label class="follow-toggle">
              <input v-model="autoFollow" type="checkbox" />
              自动跟随
            </label>
            <span class="copy-state" role="status">{{ copyState }}</span>
            <button type="button" title="复制输出" @click="copyOutput">
              <Copy :size="14" />
              复制
            </button>
            <button type="button" title="跳到底部" @click="handleJumpToBottom">
              <ArrowDownToLine :size="14" />
              到底部
            </button>
          </footer>
        </template>
        <div v-else class="empty-output">
          <Terminal :size="26" />
          <p>选择一个任务查看实时输出</p>
        </div>
      </section>
    </div>

    <Teleport to="body">
      <div v-if="rerunCandidate" class="confirm-backdrop">
        <section
          class="confirm-dialog"
          role="dialog"
          aria-modal="true"
          aria-labelledby="terminal-rerun-title"
          aria-describedby="terminal-rerun-description"
        >
          <header>
            <RotateCcw :size="19" />
            <div>
              <h2 id="terminal-rerun-title">重新运行任务？</h2>
              <p id="terminal-rerun-description">将创建新任务，原任务保持不变。</p>
            </div>
          </header>
          <p class="confirm-command">{{ rerunCandidate.displayCommand }}</p>
          <div class="confirm-actions">
            <button
              type="button"
              :disabled="rerunningJobIds.includes(rerunCandidate.id)"
              @click="terminalJobsStore.cancelRerunConfirmation"
            >
              取消
            </button>
            <button
              type="button"
              class="primary"
              :disabled="rerunningJobIds.includes(rerunCandidate.id)"
              @click="confirmRerun"
            >
              <LoaderCircle
                v-if="rerunningJobIds.includes(rerunCandidate.id)"
                class="spin"
                :size="14"
              />
              <Check v-else :size="14" />
              确认创建
            </button>
          </div>
        </section>
      </div>
    </Teleport>
  </section>
</template>

<style scoped>
.output-search {
  display: flex;
  gap: 6px;
  align-items: center;
  padding: 5px 10px;
  border-bottom: 1px solid var(--ui-border);
  color: var(--ui-muted);
}
.output-search input {
  flex: 1;
  min-width: 0;
  outline: 0;
  border: 0;
  background: transparent;
  color: var(--ui-text);
  font: inherit;
  font-size: 11px;
  padding: 3px;
}
.output-search small {
  white-space: nowrap;
  font-size: 10px;
}
.output-search button {
  display: grid;
  place-items: center;
  background: transparent;
  color: inherit;
  border: 0;
  cursor: pointer;
}
.output-search button:disabled {
  opacity: 0.35;
}
.terminal-output mark {
  background: rgba(var(--ui-warning-rgb), 0.25);
  color: inherit;
}
.terminal-output mark.current {
  background: var(--ui-warning);
  color: var(--ui-bg);
  outline: 1px solid var(--ui-warning);
}

.terminal-dock {
  display: grid;
  min-width: 0;
  height: min(340px, 42vh);
  min-height: 230px;
  grid-template-rows: 42px minmax(0, 1fr);
  border-top: 1px solid rgba(var(--ui-accent-rgb), 0.28);
  background: var(--ui-bg);
  color: var(--ui-text);
}

.dock-toolbar {
  display: grid;
  min-width: 0;
  grid-template-columns: minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 14px;
  border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.14);
  padding: 0 12px;
}

.dock-title,
.dock-status,
.dock-actions,
.output-actions,
.job-facts,
.output-footer,
.confirm-actions {
  display: flex;
  align-items: center;
}

.dock-title {
  min-width: 0;
  gap: 7px;
}

.dock-title strong {
  font-size: 13px;
}

.dock-title > span {
  color: var(--ui-accent);
  font-size: 11px;
}

.dock-status {
  gap: 6px;
  color: var(--ui-subtle);
  font-size: 11px;
  white-space: nowrap;
}

.dock-status > span {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--ui-subtle);
}

.dock-status.status-connected > span {
  background: var(--ui-success);
}

.dock-status.status-disconnected > span,
.dock-status.status-integration_unavailable > span {
  background: var(--ui-danger);
}

.dock-status.status-connecting > span,
.dock-status.status-reconnecting > span {
  background: var(--ui-accent);
}

.dock-actions,
.output-actions,
.output-footer,
.confirm-actions {
  gap: 7px;
}

.dock-actions button,
.output-actions button,
.output-footer button,
.confirm-actions button {
  display: inline-flex;
  height: 30px;
  align-items: center;
  justify-content: center;
  gap: 6px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.25);
  border-radius: 7px;
  background: rgba(var(--ui-text-rgb), 0.035);
  color: var(--ui-text);
  cursor: pointer;
  font-size: 11px;
  padding: 0 9px;
}

.dock-actions button {
  width: 30px;
  padding: 0;
}

button:hover:not(:disabled) {
  border-color: rgba(var(--ui-accent-rgb), 0.55);
  background: rgba(var(--ui-accent-rgb), 0.1);
}

button:disabled {
  cursor: not-allowed;
  opacity: 0.46;
}

.dock-body {
  display: grid;
  min-width: 0;
  min-height: 0;
  grid-template-columns: minmax(190px, 25%) minmax(0, 1fr);
}

.job-list {
  overflow: auto;
  min-width: 0;
  min-height: 0;
  border-right: 1px solid rgba(var(--ui-accent-rgb), 0.14);
  padding: 6px;
}

.job-row {
  display: grid;
  width: 100%;
  min-width: 0;
  min-height: 52px;
  grid-template-columns: 9px minmax(0, 1fr) auto;
  align-items: center;
  gap: 8px;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: inherit;
  cursor: pointer;
  text-align: left;
  padding: 7px 8px;
}

.job-row.selected {
  border-color: rgba(var(--ui-accent-rgb), 0.34);
  background: rgba(var(--ui-accent-rgb), 0.1);
}

.job-status-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--ui-subtle);
}

.job-row.status-running .job-status-dot {
  background: var(--ui-accent);
}

.job-row.status-succeeded .job-status-dot {
  background: var(--ui-success);
}

.job-row.status-failed .job-status-dot,
.job-row.status-interrupted .job-status-dot {
  background: var(--ui-danger);
}

.job-row-main,
.job-row-meta {
  display: grid;
  min-width: 0;
  gap: 3px;
}

.job-row-main strong,
.job-row-main small,
.job-row-meta span,
.job-row-meta small {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.job-row-main strong {
  font-size: 12px;
  font-weight: 650;
}

.job-row-main small,
.job-row-meta small {
  color: var(--ui-subtle);
  font-size: 10px;
}

.job-row-meta {
  justify-items: end;
  font-size: 10px;
}

.output-pane {
  overflow: hidden;
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  padding: 9px 12px 8px;
}

.output-header {
  display: flex;
  min-width: 0;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding-bottom: 7px;
}

.output-heading {
  min-width: 0;
}

.output-heading > strong {
  display: block;
  overflow: hidden;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.job-facts {
  min-width: 0;
  flex-wrap: wrap;
  gap: 5px 12px;
  margin-top: 4px;
  color: var(--ui-subtle);
  font-size: 10px;
}

.inline-error,
.degraded-hint,
.stream-hint,
.truncated-hint,
.blocked-reason,
.empty-state {
  margin: 3px 0;
  font-size: 11px;
  line-height: 1.45;
}

.inline-error {
  color: var(--ui-danger);
}

.degraded-hint,
.stream-hint,
.empty-state {
  color: var(--ui-subtle);
}

.truncated-hint,
.blocked-reason {
  color: var(--ui-accent);
}

.terminal-output {
  flex: 1 1 0;
  overflow: auto;
  min-width: 0;
  min-height: 0;
  margin: 5px 0;
  border: 1px solid rgba(var(--ui-text-rgb), 0.055);
  border-radius: 7px;
  outline: none;
  background: var(--ui-bg);
  color: var(--ui-text);
  font:
    11px/1.55 ui-monospace,
    SFMono-Regular,
    Menlo,
    Monaco,
    Consolas,
    monospace;
  padding: 9px 10px;
  white-space: pre-wrap;
  word-break: break-word;
}

.terminal-output:focus-visible {
  border-color: rgba(var(--ui-accent-rgb), 0.48);
}

.output-footer {
  flex-shrink: 0;
  justify-content: flex-end;
}

.follow-toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--ui-muted);
  font-size: 11px;
}

.follow-toggle input {
  accent-color: var(--ui-accent);
}

.copy-state {
  min-width: 44px;
  color: var(--ui-success);
  font-size: 10px;
  text-align: right;
}

.empty-output {
  display: grid;
  grid-column: 1;
  height: 100%;
  color: var(--ui-subtle);
  place-content: center;
  place-items: center;
}

.empty-output p {
  margin: 8px 0 0;
  font-size: 12px;
}

.confirm-backdrop {
  position: fixed;
  z-index: 1100;
  display: grid;
  background: rgba(4, 6, 9, 0.74);
  inset: 0;
  padding: 20px;
  place-items: center;
}

.confirm-dialog {
  display: grid;
  width: min(440px, 100%);
  gap: 15px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.4);
  border-radius: 8px;
  background: var(--ui-surface);
  box-shadow: 0 22px 68px rgba(0, 0, 0, 0.5);
  padding: 18px;
}

.confirm-dialog header {
  display: grid;
  grid-template-columns: 28px minmax(0, 1fr);
  gap: 9px;
}

.confirm-dialog h2,
.confirm-dialog p {
  margin: 0;
  letter-spacing: 0;
}

.confirm-dialog h2 {
  font-size: 16px;
}

.confirm-dialog header p {
  margin-top: 4px;
  color: var(--ui-muted);
  font-size: 12px;
}

.confirm-command {
  overflow: hidden;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.18);
  border-radius: 7px;
  background: var(--ui-bg);
  color: var(--ui-text);
  font:
    12px/1.5 ui-monospace,
    SFMono-Regular,
    Menlo,
    Monaco,
    Consolas,
    monospace;
  padding: 9px 10px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.confirm-actions {
  justify-content: flex-end;
}

.confirm-actions .primary {
  border-color: var(--ui-accent);
  background: var(--ui-accent);
  color: var(--ui-bg);
  font-weight: 700;
}

.spin {
  animation: spin 900ms linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 760px) {
  .terminal-dock {
    position: fixed;
    z-index: 900;
    height: auto;
    min-height: 0;
    inset: 48px 0 0;
  }

  .dock-toolbar {
    grid-template-columns: minmax(0, 1fr) auto;
  }

  .dock-status {
    display: none;
  }

  .dock-body {
    grid-template-columns: minmax(120px, 34%) minmax(0, 1fr);
  }

  .job-row {
    grid-template-columns: 8px minmax(0, 1fr);
  }

  .job-row-meta {
    display: none;
  }

  .output-header {
    align-items: stretch;
    flex-direction: column;
  }

  .output-actions button,
  .output-footer button {
    flex: 1 1 0;
  }
}

@media (max-width: 480px) {
  .dock-body {
    grid-template-rows: minmax(108px, 30%) minmax(0, 1fr);
    grid-template-columns: minmax(0, 1fr);
  }

  .job-list {
    border-right: 0;
    border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.14);
  }

  .job-row {
    min-height: 44px;
  }

  .output-pane {
    padding: 8px;
  }

  .output-footer {
    flex-wrap: wrap;
  }

  .copy-state {
    display: none;
  }
}
.terminal-dock {
  min-height: 0;
  grid-template-rows: 6px 36px minmax(0, 1fr);
  border-color: var(--ui-border);
  background: var(--ui-surface);
}
@media (max-width: 760px) {
  .terminal-dock {
    position: fixed;
    inset: auto 0 0;
    z-index: 90;
    max-height: 60dvh;
    box-shadow: var(--ui-shadow);
  }
}
</style>
