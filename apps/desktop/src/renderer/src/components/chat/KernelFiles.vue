<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { FileDiff, History, RefreshCw } from '@lucide/vue'
import { useDialogFocus } from '../../lib/useDialogFocus'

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

function endpoint(conversationId: string, action: string): string {
  return `http://127.0.0.1:8000/api/v1/conversations/${encodeURIComponent(conversationId)}/kernel/${action}`
}

async function request<T>(url: string, options?: Parameters<typeof fetch>[1]): Promise<T> {
  const response = await fetch(url, options)
  if (!response.ok) {
    const result = await response.json().catch(() => null)
    throw new Error(
      result?.error?.message ??
        result?.detail?.message ??
        result?.message ??
        'Kernel 文件操作未完成。'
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
  if (!item || loading.value) return
  const owner = previewOwner.value
  loading.value = true
  error.value = ''
  try {
    await decide(owner, item.token, true)
    if (owner === props.conversationId) {
      notice.value = 'Kernel 已回退检查点中的文件。'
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
    <header>
      <strong>文件改动</strong>
      <button
        type="button"
        aria-label="刷新文件改动"
        :disabled="loading || busy"
        @click="reload(selection)"
      >
        <RefreshCw :size="14" />
      </button>
    </header>
    <p v-if="error" role="alert" class="error">{{ error }}</p>
    <p v-if="notice" role="status">{{ notice }}</p>
    <p v-if="busy" role="status">回合结束后可查看改动和检查点。</p>
    <p v-else-if="loading" role="status">正在读取 Kernel…</p>
    <p v-else-if="overview && !overview.repo">Git 工作区可查看逐文件 Diff。</p>
    <p v-else-if="overview && !overview.changes.length">暂无 Git 文件改动。</p>
    <ul v-if="overview?.changes.length">
      <li v-for="item in overview.changes" :key="item.path">
        <button
          class="file"
          type="button"
          :aria-pressed="selection === item.path"
          @click="reload(item.path)"
        >
          <FileDiff :size="15" />
          <span :title="item.path">{{ item.path }}</span>
          <small v-if="item.insertions != null" class="added">+{{ item.insertions }}</small>
          <small v-if="item.deletions != null" class="removed">−{{ item.deletions }}</small>
          <small>{{ item.status }}</small>
        </button>
      </li>
    </ul>
    <pre v-if="diff" tabindex="0" aria-label="文件 Diff"><code><span
      v-for="(line, index) in diff.split('\n')"
      :key="index"
      :class="{ added: line.startsWith('+'), removed: line.startsWith('-') }"
    >{{ line }}{{ '\n' }}</span></code></pre>
    <p v-if="truncated">此 Diff 已截断。</p>
    <section v-if="overview?.checkpoints.some((point) => point.files)">
      <h3><History :size="15" /> 文件检查点</h3>
      <ul>
        <li
          v-for="point in overview.checkpoints
            .filter((item) => item.files)
            .slice()
            .reverse()"
          :key="point.turn"
        >
          <button
            class="file"
            type="button"
            :disabled="loading || busy"
            @click="createPreview(point.turn)"
          >
            <span :title="point.prompt">{{ point.prompt }}</span>
            <small>{{ point.files }} 个文件</small>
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
            <button type="button" :disabled="loading" @click="commit">确认回退</button>
          </footer>
        </section>
      </div>
    </Teleport>
  </section>
</template>

<style scoped>
.kernel-files {
  min-width: 0;
  padding: 12px 14px;
  overflow: auto;
  color: var(--text);
}
header,
h3,
footer,
.file {
  display: flex;
  align-items: center;
  gap: 8px;
}
header,
.file {
  justify-content: space-between;
}
h3 {
  font-size: 13px;
  margin-top: 16px;
}
ul {
  list-style: none;
  padding: 0;
  margin: 8px 0;
}
.file {
  width: 100%;
  text-align: left;
}
.file span {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
button {
  padding: 6px 8px;
  border: 1px solid var(--border);
  border-radius: 6px;
  color: inherit;
  background: var(--surface);
  cursor: pointer;
}
button:disabled {
  opacity: 0.5;
  cursor: default;
}
button[aria-pressed='true'] {
  background: var(--surface-hover);
}
li + li {
  margin-top: 4px;
}
small,
p {
  color: var(--muted);
  font-size: 12px;
}
pre {
  max-height: 380px;
  overflow: auto;
  margin: 12px 0;
  padding: 8px;
  border: 1px solid var(--border);
  font-size: 11px;
}
.added {
  color: #519c73;
}
.removed,
.error {
  color: #ce636b;
}
.rewind-backdrop {
  position: fixed;
  inset: 0;
  z-index: 80;
  display: grid;
  place-items: center;
  background: #0008;
}
.rewind-dialog {
  width: min(420px, calc(100vw - 32px));
  max-height: 75vh;
  overflow: auto;
  padding: 18px;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: var(--surface, #242424);
  color: var(--text);
}
.rewind-dialog h2 {
  margin: 0;
  font-size: 16px;
}
.rewind-dialog li {
  overflow-wrap: anywhere;
}
footer {
  justify-content: flex-end;
  margin-top: 14px;
}
</style>
