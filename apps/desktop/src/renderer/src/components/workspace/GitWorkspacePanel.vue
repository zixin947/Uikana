<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { FileDiff, GitBranch, Minus, Plus, RefreshCcw } from '@lucide/vue'
import { useInterfaceStore } from '../../stores/interface'
import { teamApi, type TaskCheckout } from '../../lib/projectTeams'
import ProjectWorktreeReview from '../projects/ProjectWorktreeReview.vue'

interface GitFile {
  path: string
  staged: string | null
  working: string | null
  selectable: boolean
}
interface GitStatus {
  branch: string | null
  branches: string[]
  head: string | null
  revision: string
  files: GitFile[]
  busy: boolean
}
interface GitDiff {
  text: string
  truncated: boolean
  binary: boolean
}
type GitMutation =
  | { action: 'stage' | 'unstage'; path: string }
  | { action: 'switch'; branch: string }
  | { action: 'commit'; message: string }

const props = defineProps<{ conversationId: string; workspace: boolean }>()
const ui = useInterfaceStore()
const state = ref<GitStatus | null>(null)
const diff = ref<GitDiff | null>(null)
const selected = ref<{ path: string; staged: boolean } | null>(null)
const message = ref('')
const confirming = ref<GitMutation | null>(null)
const loading = ref(false)
const writing = ref(false)
const error = ref('')
const diffError = ref('')
const worktree = ref<TaskCheckout | null>(null)
const detached = computed(() => state.value?.head?.slice(0, 7) || '未提交')
const groups = computed(() => [
  {
    staged: true,
    title: '已暂存',
    files: state.value?.files.filter((file) => file.staged) ?? []
  },
  {
    staged: false,
    title: '工作区改动',
    files: state.value?.files.filter((file) => file.working) ?? []
  }
])
const patchLines = computed(() => diff.value?.text.split('\n') ?? [])
let epoch = 0
let read: AbortController | null = null
let readDiff: AbortController | null = null

function endpoint(conversationId = props.conversationId): string {
  return `http://127.0.0.1:8000/api/v1/conversations/${encodeURIComponent(conversationId)}/workspace/git`
}

async function response<T>(url: string, options?: Parameters<typeof fetch>[1]): Promise<T> {
  const result = await fetch(url, options)
  const data = await result.json().catch(() => null)
  if (!result.ok || !data)
    throw new Error(typeof data?.message === 'string' ? data.message : 'Git 服务暂不可用。')
  return data as T
}

async function refresh(): Promise<void> {
  if (!props.workspace || !props.conversationId || writing.value) return
  read?.abort()
  const request = new AbortController()
  read = request
  loading.value = true
  error.value = ''
  try {
    const updated = await response<GitStatus>(endpoint(), {
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(15_000)])
    })
    if (read !== request) return
    if (state.value?.revision !== updated.revision) clearDiff()
    state.value = updated
    if (worktree.value) reviewRevision.value += 1
  } catch (failure) {
    if (read === request)
      error.value = failure instanceof Error ? failure.message : 'Git 状态读取失败。'
  } finally {
    if (read === request) loading.value = false
  }
}

function clearDiff(): void {
  readDiff?.abort()
  readDiff = null
  selected.value = null
  diff.value = null
  diffError.value = ''
}

async function showDiff(file: GitFile, staged: boolean): Promise<void> {
  if (!file.selectable || writing.value) return
  clearDiff()
  const request = new AbortController()
  readDiff = request
  selected.value = { path: file.path, staged }
  const query = new URLSearchParams({ path: file.path, staged: String(staged) })
  try {
    const data = await response<GitDiff>(`${endpoint()}/diff?${query}`, {
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(15_000)])
    })
    if (readDiff === request) diff.value = data
  } catch (failure) {
    if (readDiff === request)
      diffError.value = failure instanceof Error ? failure.message : '文件 Diff 读取失败。'
  }
}

async function mutate(action: GitMutation): Promise<void> {
  if (!state.value || loading.value || writing.value) return
  const owner = epoch
  const revision = state.value.revision
  confirming.value = null
  writing.value = true
  error.value = ''
  try {
    const updated = await response<GitStatus>(endpoint(), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...action, revision }),
      signal: AbortSignal.timeout(60_000)
    })
    if (owner !== epoch) return
    state.value = updated
    if (worktree.value) reviewRevision.value += 1
    clearDiff()
    if (action.action === 'commit') message.value = ''
    const result = {
      commit: '已创建本地提交。',
      switch: '已切换本地分支。',
      stage: '已暂存文件。',
      unstage: '已取消暂存。'
    }
    ui.notify(result[action.action])
  } catch (failure) {
    if (owner === epoch)
      error.value = failure instanceof Error ? failure.message : 'Git 操作未完成，请刷新状态。'
  } finally {
    if (owner === epoch) writing.value = false
  }
}

function selectBranch(event: Event): void {
  const input = event.target as HTMLSelectElement
  const branch = input.value
  input.value = state.value?.branch ?? ''
  if (branch && branch !== state.value?.branch) confirming.value = { action: 'switch', branch }
}

function reset(): void {
  epoch += 1
  read?.abort()
  read = null
  clearDiff()
  loading.value = false
  writing.value = false
  state.value = null
  error.value = ''
  confirming.value = null
  message.value = ''
  worktree.value = null
}
const reviewRevision = ref(0)
watch(
  () => [props.conversationId, props.workspace],
  () => {
    reset()
    void refresh()
    const owner = epoch
    if (props.workspace && props.conversationId) {
      void teamApi
        .current(props.conversationId)
        .then((value) => {
          if (owner === epoch) worktree.value = value
        })
        .catch(() => {})
    }
  },
  { immediate: true }
)
onBeforeUnmount(reset)
</script>

<template>
  <section class="git-panel" aria-label="工作区 Git">
    <p v-if="!workspace" class="muted">打开工作区后可以管理 Git。</p>
    <template v-else>
      <ProjectWorktreeReview
        v-if="worktree"
        :key="reviewRevision"
        :task="worktree"
        compact
        @changed="refresh"
      />
      <div class="git-toolbar">
        <GitBranch :size="16" />
        <select
          aria-label="本地分支"
          :value="state?.branch ?? ''"
          :disabled="
            !!worktree || !state || !!state.files.length || state.busy || loading || writing
          "
          @change="selectBranch"
        >
          <option v-if="state && !state.branch" value="" disabled>{{ detached }}</option>
          <option
            v-if="state?.branch && !state.branches.includes(state.branch)"
            :value="state.branch"
          >
            {{ state.branch }}
          </option>
          <option v-for="branch in state?.branches" :key="branch" :value="branch">
            {{ branch }}
          </option>
        </select>
        <button
          type="button"
          title="刷新 Git 状态"
          aria-label="刷新 Git 状态"
          :disabled="loading || writing"
          @click="refresh"
        >
          <RefreshCcw :size="15" />
        </button>
      </div>
      <p v-if="loading" class="muted" role="status">正在读取仓库…</p>
      <p v-if="error" class="git-error" role="alert">{{ error }}</p>
      <template v-if="state">
        <p v-if="state.busy" class="muted">仓库有尚未处理的 Git 操作或冲突。</p>
        <p v-else-if="!state.files.length" class="muted">工作区干净。</p>
        <div
          v-for="group in groups.filter((item) => item.files.length)"
          :key="String(group.staged)"
          class="git-group"
        >
          <h3>
            {{ group.title }} <small>{{ group.files.length }}</small>
          </h3>
          <ul>
            <li v-for="file in group.files" :key="file.path">
              <button
                type="button"
                class="git-file"
                :class="{
                  selected: selected?.path === file.path && selected?.staged === group.staged
                }"
                :title="file.path"
                :disabled="!file.selectable || writing"
                @click="showDiff(file, group.staged)"
              >
                <FileDiff :size="14" />
                <span>{{ file.path }}</span>
                <small>{{ group.staged ? file.staged : file.working }}</small>
              </button>
              <button
                type="button"
                :title="group.staged ? '取消暂存' : '暂存文件'"
                :aria-label="`${group.staged ? '取消暂存' : '暂存'} ${file.path}`"
                :disabled="!file.selectable || state.busy || writing || loading"
                @click="mutate({ action: group.staged ? 'unstage' : 'stage', path: file.path })"
              >
                <Minus v-if="group.staged" :size="14" />
                <Plus v-else :size="14" />
              </button>
            </li>
          </ul>
        </div>
        <section v-if="selected" class="git-diff" :aria-label="`Diff ${selected.path}`">
          <strong :title="selected.path">{{ selected.path }}</strong>
          <p v-if="diffError" class="git-error" role="alert">{{ diffError }}</p>
          <p v-else-if="!diff" class="muted">正在读取 Diff…</p>
          <p v-else-if="diff.binary" class="muted">二进制文件。</p>
          <pre v-else><code><span
            v-for="(line, index) in patchLines"
            :key="index"
            :class="{ added: line.startsWith('+'), removed: line.startsWith('-'), marker: line.startsWith('@@') }"
          >{{ line || ' ' }}</span></code></pre>
          <p v-if="diff?.truncated" class="muted">Diff 超出预览上限，已截取显示。</p>
        </section>
        <form
          v-if="groups[0].files.length"
          class="git-commit"
          @submit.prevent="confirming = { action: 'commit', message: message.trim() }"
        >
          <textarea
            v-model="message"
            maxlength="4000"
            rows="2"
            placeholder="提交说明"
            aria-label="Git 提交说明"
            :disabled="writing"
          />
          <button type="submit" :disabled="!message.trim() || writing || loading || state.busy">
            提交暂存改动
          </button>
        </form>
        <div
          v-if="confirming"
          class="git-confirm"
          role="alert"
          @keydown.esc.stop="confirming = null"
        >
          <p>
            {{
              confirming.action === 'switch'
                ? `切换到 ${confirming.branch}？`
                : `提交当前 ${groups[0].files.length} 个暂存文件？`
            }}
          </p>
          <button type="button" @click="confirming = null">取消</button>
          <button type="button" :disabled="writing || loading" @click="mutate(confirming)">
            {{ confirming.action === 'switch' ? '确认切换' : '确认提交' }}
          </button>
        </div>
      </template>
    </template>
  </section>
</template>

<style scoped>
.git-panel {
  min-height: 0;
  flex: 1;
  overflow: auto;
  padding: 10px;
  color: var(--ui-text);
  font-size: 12px;
}
.git-toolbar,
li,
.git-file {
  display: flex;
  align-items: center;
  min-width: 0;
  gap: 5px;
}
select,
textarea,
button {
  font: inherit;
  color: inherit;
  background: var(--ui-surface);
  border: 1px solid var(--ui-border);
  border-radius: 6px;
}
button {
  display: inline-flex;
  align-items: center;
  padding: 5px 7px;
  cursor: pointer;
}
button:hover:not(:disabled),
.selected {
  background: var(--ui-hover);
}
button:disabled,
select:disabled {
  opacity: 0.5;
  cursor: default;
}
select {
  flex: 1;
  min-width: 0;
  padding: 5px;
}
.muted,
small {
  color: var(--ui-muted);
}
.git-group h3 {
  display: flex;
  align-items: baseline;
  gap: 6px;
  margin: 12px 0 4px;
  font-size: 12px;
}
ul {
  margin: 0;
  padding: 0;
  list-style: none;
}
li {
  margin-block: 2px;
}
.git-file {
  flex: 1;
  padding-inline: 6px;
  border-color: transparent;
}
.git-file span,
.git-diff strong {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.git-file small {
  margin-left: auto;
}
.git-diff {
  margin-top: 12px;
  padding: 8px;
  background: var(--ui-surface);
  border: 1px solid var(--ui-border);
  border-radius: 6px;
}
.git-diff strong {
  display: block;
}
pre {
  margin: 6px 0 0;
  max-height: 290px;
  padding: 4px;
  overflow: auto;
  font:
    11px/1.5 ui-monospace,
    monospace;
}
code span {
  display: block;
  min-width: max-content;
}
.added {
  background: rgba(var(--ui-success-rgb), 0.16);
}
.removed {
  background: rgba(var(--ui-danger-rgb), 0.16);
}
.marker {
  color: var(--ui-info);
}
.git-error {
  color: var(--ui-danger);
}
.git-commit {
  display: grid;
  justify-items: start;
  gap: 6px;
  margin-top: 12px;
}
textarea {
  width: 100%;
  min-height: 48px;
  padding: 6px;
  resize: vertical;
}
.git-confirm p {
  overflow-wrap: anywhere;
}
.git-confirm button + button {
  margin-left: 6px;
}
</style>
