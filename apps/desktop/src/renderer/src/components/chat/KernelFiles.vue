<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { ChevronRight, FolderGit2, GitBranch, History, RefreshCw, Search, X } from '@lucide/vue'
import { useDialogFocus } from '../../lib/useDialogFocus'
import FileIcon from '../workspace/FileIcon.vue'
import HoldConfirm from '../layout/HoldConfirm.vue'
import { shortenHome } from '../../lib/agentTurn'

interface Change {
  path: string
  status: string
  insertions?: number
  deletions?: number
}
interface Checkpoint {
  turn: number
  prompt: string
  files: number
}
interface RewindPreview {
  token: string
  turn: number
  files: string[]
  coverage?: string
}
interface FileOverview {
  repo: boolean
  changes: Change[]
  checkpoints: Checkpoint[]
}

const props = defineProps<{
  conversationId: string
  requestedPath?: string
  revision?: number
  busy: boolean
  workspacePath?: string | null
}>()
const emit = defineEmits<{ restored: [] }>()
const overview = ref<FileOverview>()
const selection = ref('')
const diff = ref('')
const truncated = ref(false)
const error = ref('')
const notice = ref('')
const loading = ref(false)
const preview = ref<RewindPreview>()
const previewOwner = ref('')
const dialog = ref<HTMLElement | null>(null)
const dialogOpen = computed(() => Boolean(preview.value))
let requestVersion = 0
let disposed = false
let read: AbortController | undefined

useDialogFocus(dialog, dialogOpen, () => void discard())

const query = ref('')
const groupOpen = ref(true)
const workspaceName = computed(() => {
  const path = props.workspacePath ?? ''
  return path.split(/[/\\]/).filter(Boolean).pop() || '工作区'
})
// 未跟踪目录可能展开成上万个文件，列表只渲染前一部分。
const RENDER_LIMIT = 500
const matched = computed(() => {
  const needle = query.value.trim().toLowerCase()
  const items = overview.value?.changes ?? []
  return needle ? items.filter((item) => item.path.toLowerCase().includes(needle)) : items
})
const changes = computed(() => matched.value.slice(0, RENDER_LIMIT))
const totals = computed(() =>
  (overview.value?.changes ?? []).reduce(
    (sum, item) => ({
      insertions: sum.insertions + (item.insertions ?? 0),
      deletions: sum.deletions + (item.deletions ?? 0)
    }),
    { insertions: 0, deletions: 0 }
  )
)

function baseName(path: string): string {
  return path.split('/').pop() || path
}

function parentPath(path: string): string {
  const index = path.lastIndexOf('/')
  return index > 0 ? path.slice(0, index) : ''
}

// Git porcelain 中的未跟踪状态在界面标为 U。
function statusLetter(status: string): string {
  if (status === '??') return 'U'
  return status.replace(/\s/g, '').slice(0, 1) || 'M'
}

function toggle(path: string): void {
  if (selection.value === path) {
    selection.value = ''
    diff.value = ''
    truncated.value = false
    return
  }
  void reload(path)
}

function endpoint(conversationId: string, action: string): string {
  return `http://127.0.0.1:8000/api/v1/conversations/${encodeURIComponent(conversationId)}/kernel/${action}`
}

async function request<T>(url: string, options?: Parameters<typeof fetch>[1]): Promise<T> {
  const response = await fetch(url, options)
  if (!response.ok) {
    const result = await response.json().catch(() => null)
    throw new Error(
      result?.error?.message ?? result?.detail?.message ?? result?.message ?? '内核文件操作未完成。'
    )
  }
  return (await response.json()) as T
}

async function reload(path?: string): Promise<void> {
  if (props.busy || !props.conversationId || preview.value) return
  const generation = ++requestVersion
  read?.abort()
  read = new AbortController()
  const url = endpoint(props.conversationId, 'files')
  loading.value = true
  error.value = ''
  try {
    const options = { signal: read.signal }
    const current = await request<FileOverview>(url, options)
    if (generation !== requestVersion) return
    overview.value = current
    selection.value = path && current.changes.some((item) => item.path === path) ? path : ''
    diff.value = ''
    truncated.value = false
    if (selection.value) {
      const data = await request<{ diff: string; truncated: boolean }>(
        `${url}?path=${encodeURIComponent(selection.value)}`,
        options
      )
      if (generation !== requestVersion) return
      diff.value = data.diff
      truncated.value = data.truncated
    }
  } catch (cause) {
    if (generation === requestVersion)
      error.value = cause instanceof Error ? cause.message : '读取文件改动失败。'
  } finally {
    if (generation === requestVersion) loading.value = false
  }
}

async function createPreview(turn: number): Promise<void> {
  const owner = props.conversationId
  loading.value = true
  error.value = ''
  notice.value = ''
  try {
    const item = await request<RewindPreview>(endpoint(owner, 'rewind/preview'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ turn })
    })
    if (disposed || owner !== props.conversationId) {
      await decide(owner, item.token, false)
      return
    }
    previewOwner.value = owner
    preview.value = item
    await nextTick()
  } catch (cause) {
    if (owner === props.conversationId)
      error.value = cause instanceof Error ? cause.message : '预览未完成。'
  } finally {
    if (owner === props.conversationId) loading.value = false
  }
}

function decide(owner: string, token: string, apply: boolean): Promise<{ filesRestored?: number }> {
  return request(endpoint(owner, 'rewind/decision'), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token, apply })
  })
}

async function discard(): Promise<void> {
  const token = preview.value?.token
  if (!token || loading.value) return
  preview.value = undefined
  await decide(previewOwner.value, token, false).catch(() => {})
}

async function commit(): Promise<void> {
  const item = preview.value
  if (!item || loading.value || props.busy) return
  const owner = previewOwner.value
  loading.value = true
  error.value = ''
  try {
    await decide(owner, item.token, true)
    if (owner === props.conversationId) {
      notice.value = '内核已回退检查点中的文件。'
      emit('restored')
    }
  } catch (cause) {
    if (owner === props.conversationId)
      error.value = cause instanceof Error ? cause.message : '回退未完成。'
  } finally {
    if (owner === props.conversationId) {
      preview.value = undefined
      loading.value = false
      if (!error.value) await reload()
    }
  }
}

watch(
  () => props.conversationId,
  () => {
    void discard()
    requestVersion++
    read?.abort()
    overview.value = undefined
    selection.value = ''
    diff.value = ''
    notice.value = ''
    error.value = ''
    loading.value = false
  }
)
watch(
  () => [props.conversationId, props.requestedPath, props.revision, props.busy] as const,
  () => void reload(props.requestedPath),
  { immediate: true }
)
onBeforeUnmount(() => {
  disposed = true
  requestVersion++
  read?.abort()
  void discard()
})
</script>

<template>
  <section class="kernel-files">
    <header class="changes-head">
      <span class="changes-title"><GitBranch :size="15" />工作目录</span>
      <button
        type="button"
        class="icon-button"
        title="刷新文件改动"
        aria-label="刷新文件改动"
        :disabled="loading || busy"
        @click="reload(selection)"
      >
        <RefreshCw :size="14" :class="{ spin: loading }" />
      </button>
    </header>
    <div v-if="workspacePath" class="workspace-chip" :title="workspacePath">
      <FolderGit2 :size="15" />
      <span class="chip-name">{{ workspaceName }}</span>
      <span class="chip-path">{{ shortenHome(workspacePath) }}</span>
    </div>
    <div class="change-search">
      <Search :size="15" />
      <input
        v-model="query"
        type="search"
        placeholder="搜索改动文件..."
        aria-label="搜索改动文件"
      />
      <button v-if="query" type="button" aria-label="清除搜索" @click="query = ''">
        <X :size="13" />
      </button>
    </div>
    <p v-if="error" role="alert" class="note error">{{ error }}</p>
    <p v-if="notice" role="status" class="note">{{ notice }}</p>
    <p v-if="busy" role="status" class="note">回合结束后可查看改动和检查点。</p>
    <p v-else-if="loading && !overview" role="status" class="note">正在读取文件改动…</p>
    <p v-else-if="overview && !overview.repo" class="empty">
      在 Git 仓库根目录中运行过回合后，可逐文件查看改动。
    </p>
    <p v-else-if="overview && !overview.changes.length" class="empty">暂无文件改动</p>

    <template v-if="overview?.changes.length">
      <button
        type="button"
        class="group-row"
        :aria-expanded="groupOpen"
        @click="groupOpen = !groupOpen"
      >
        <ChevronRight class="chevron" :class="{ open: groupOpen }" :size="14" />
        <span class="group-name">{{ workspaceName }}</span>
        <span class="group-meta">· {{ overview.changes.length }} 个文件改动</span>
        <small v-if="totals.insertions" class="added">+{{ totals.insertions }}</small>
        <small v-if="totals.deletions" class="removed">−{{ totals.deletions }}</small>
      </button>
      <ul v-if="groupOpen" class="change-list">
        <li v-for="item in changes" :key="item.path">
          <button
            class="change-row"
            type="button"
            :aria-pressed="selection === item.path"
            :title="item.path"
            @click="toggle(item.path)"
          >
            <FileIcon :name="baseName(item.path)" :size="16" />
            <span class="change-name">{{ baseName(item.path) }}</span>
            <span class="change-dir">{{ parentPath(item.path) }}</span>
            <small v-if="item.insertions" class="added">+{{ item.insertions }}</small>
            <small v-if="item.deletions" class="removed">−{{ item.deletions }}</small>
            <span class="status" :class="`status-${statusLetter(item.status)}`">{{
              statusLetter(item.status)
            }}</span>
          </button>
          <template v-if="selection === item.path && diff">
            <pre tabindex="0" aria-label="文件 Diff"><code><span
              v-for="(line, index) in diff.split('\n')"
              :key="index"
              :class="{ added: line.startsWith('+'), removed: line.startsWith('-') }"
            >{{ line }}{{ '\n' }}</span></code></pre>
            <p v-if="truncated" class="note">此 Diff 已截断。</p>
          </template>
        </li>
        <li v-if="!changes.length" class="empty">没有匹配的改动文件</li>
        <li v-if="matched.length > changes.length" class="note">
          仅显示前 {{ RENDER_LIMIT }} 个改动，共 {{ matched.length }} 个，可用搜索定位。
        </li>
      </ul>
    </template>

    <section v-if="overview?.checkpoints.some((point) => point.files)" class="checkpoints">
      <h3><History :size="14" />文件检查点</h3>
      <ul>
        <li
          v-for="point in overview.checkpoints
            .filter((item) => item.files)
            .slice()
            .reverse()"
          :key="point.turn"
        >
          <button
            class="change-row"
            type="button"
            :disabled="loading || busy"
            @click="createPreview(point.turn)"
          >
            <span class="change-name" :title="point.prompt">{{ point.prompt }}</span>
            <small class="change-dir">{{ point.files }} 个文件</small>
          </button>
        </li>
      </ul>
    </section>

    <Teleport to="body">
      <div v-if="preview" class="rewind-backdrop" @click.self="discard">
        <section
          ref="dialog"
          class="rewind-dialog"
          role="dialog"
          aria-modal="true"
          aria-labelledby="rewind-title"
        >
          <h2 id="rewind-title">回退文件</h2>
          <p>恢复这些文件到第 {{ preview.turn + 1 }} 轮开始前的状态。</p>
          <p v-if="preview.coverage === 'partial'">
            检查点只覆盖部分文件，命令的其他副作用可能无法恢复。
          </p>
          <ul>
            <li v-for="file in preview.files" :key="file">{{ file }}</li>
          </ul>
          <footer>
            <button type="button" :disabled="loading" @click="discard">取消</button>
            <HoldConfirm :key="preview.token" :disabled="loading || busy" @confirm="commit">
              {{ loading ? '回退中' : '按住确认回退' }}
            </HoldConfirm>
          </footer>
        </section>
      </div>
    </Teleport>
  </section>
</template>

<style scoped>
.kernel-files {
  min-width: 0;
  padding: 4px 0 12px;
  overflow: auto;
  color: var(--ui-text);
  font-size: 14px;
}
button {
  font: inherit;
  color: inherit;
  cursor: pointer;
}
button:disabled {
  opacity: 0.5;
  cursor: default;
}
ul {
  margin: 0;
  padding: 0;
  list-style: none;
}
.changes-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 32px;
  padding: 0 12px 0 16px;
}
.changes-title,
.checkpoints h3 {
  display: flex;
  align-items: center;
  gap: 6px;
  color: rgba(var(--ui-text-rgb), 0.8);
  font-size: 13px;
  font-weight: 500;
}
.icon-button {
  display: grid;
  width: 26px;
  height: 26px;
  place-items: center;
  padding: 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: rgba(var(--ui-text-rgb), 0.6);
}
.icon-button:hover:enabled {
  background: rgba(var(--ui-text-rgb), 0.07);
  color: var(--ui-text);
}
.workspace-chip {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 2px 12px 8px;
  padding: 7px 10px;
  border-radius: 8px;
  background: rgba(var(--ui-text-rgb), 0.04);
  color: rgba(var(--ui-text-rgb), 0.6);
  font-size: 13px;
}
.chip-name {
  flex: none;
  color: var(--ui-text);
  font-weight: 500;
}
.chip-path {
  min-width: 0;
  overflow: hidden;
  color: var(--ui-subtle);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.change-search {
  display: flex;
  align-items: center;
  gap: 6px;
  height: 32px;
  margin: 0 12px 8px;
  padding: 0 8px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: rgba(var(--ui-text-rgb), 0.04);
  color: rgba(var(--ui-text-rgb), 0.45);
}
.change-search:focus-within {
  border-color: rgba(var(--ui-accent-rgb), 0.4);
}
.change-search input {
  flex: 1;
  min-width: 0;
  border: 0;
  background: transparent;
  color: var(--ui-text);
  font-size: 14px;
  outline: none;
}
.change-search input::-webkit-search-cancel-button {
  display: none;
}
.change-search button {
  display: grid;
  place-items: center;
  padding: 2px;
  border: 0;
  border-radius: 4px;
  background: transparent;
}
.note,
.empty {
  margin: 6px 16px;
  color: var(--ui-muted);
  font-size: 12px;
}
.empty {
  padding: 22px 0;
  color: var(--ui-subtle);
  font-size: 13px;
  text-align: center;
}
.group-row,
.change-row {
  display: flex;
  width: calc(100% - 16px);
  height: 32px;
  align-items: center;
  gap: 6px;
  margin: 0 8px;
  padding: 0 10px;
  border: 0;
  border-radius: 17px;
  background: transparent;
  text-align: left;
}
.group-row:hover,
.change-row:hover:enabled {
  background: rgba(var(--ui-text-rgb), 0.05);
}
.change-row[aria-pressed='true'] {
  background: rgba(var(--ui-text-rgb), 0.09);
}
.chevron {
  flex: none;
  color: rgba(var(--ui-text-rgb), 0.45);
  transition: transform 120ms ease;
}
.chevron.open {
  transform: rotate(90deg);
}
.group-name {
  flex: none;
  font-weight: 500;
}
.group-meta {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  color: var(--ui-muted);
  font-size: 13px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.change-row {
  padding-left: 30px;
}
.change-name {
  min-width: 0;
  flex: 0 1 auto;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.change-dir {
  min-width: 0;
  flex: 1 1 0;
  overflow: hidden;
  color: var(--ui-subtle);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
small {
  flex: none;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}
.status {
  width: 14px;
  flex: none;
  color: var(--ui-muted);
  font-size: 12px;
  font-weight: 600;
  text-align: center;
}
.status-U,
.status-A {
  color: #519c73;
}
.status-M {
  color: #c5933a;
}
.status-D {
  color: #ce636b;
}
.added {
  color: #519c73;
}
.removed,
.error {
  color: #ce636b;
}
pre {
  max-height: 380px;
  overflow: auto;
  margin: 4px 12px 8px;
  padding: 8px 10px;
  border-radius: 8px;
  background: rgba(var(--ui-text-rgb), 0.04);
  font-size: 11px;
  line-height: 1.5;
}
.checkpoints {
  margin-top: 14px;
  padding-top: 8px;
  border-top: 1px solid var(--ui-border);
}
.checkpoints h3 {
  margin: 0;
  padding: 6px 16px;
}
.checkpoints .change-row {
  padding-left: 16px;
}
.spin {
  animation: spin 900ms linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
.rewind-backdrop {
  position: fixed;
  inset: 0;
  z-index: 80;
  display: grid;
  place-items: center;
  background: var(--ui-overlay);
}
.rewind-dialog {
  width: min(420px, calc(100vw - 32px));
  max-height: 75vh;
  overflow: auto;
  padding: 18px;
  border: 1px solid var(--ui-border);
  border-radius: 12px;
  background: var(--ui-elevated);
  color: var(--ui-text);
}
.rewind-dialog h2 {
  margin: 0;
  font-size: 16px;
}
.rewind-dialog p {
  color: var(--ui-muted);
  font-size: 13px;
}
.rewind-dialog ul {
  margin: 8px 0;
}
.rewind-dialog li {
  overflow-wrap: anywhere;
  font-size: 12px;
}
.rewind-dialog footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 14px;
}
.rewind-dialog footer button:not(.hold-confirm) {
  padding: 6px 12px;
  border: 1px solid var(--ui-border);
  border-radius: 7px;
  background: var(--ui-surface);
}
</style>
