<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { GitMerge, GitPullRequestArrow, Play, RefreshCw, Terminal } from '@lucide/vue'
import { teamApi, type CheckoutReview, type TaskCheckout } from '../../lib/projectTeams'
import { useChatStore } from '../../stores/chat'
import { useInterfaceStore } from '../../stores/interface'
import { useTerminalsStore } from '../../stores/terminals'

const props = defineProps<{ task: TaskCheckout; compact?: boolean }>()
const emit = defineEmits<{ changed: [] }>()
const chat = useChatStore()
const ui = useInterfaceStore()
const terminals = useTerminalsStore()
const info = ref<CheckoutReview | null>(null)
const command = ref('')
const confirming = ref(false)
const aborting = ref(false)
const busy = ref(false)
const loading = ref(false)
const opening = ref(false)
const error = ref('')
let generation = 0

const passed = computed(
  () => info.value?.result?.passed && info.value.result.revision === info.value.head
)
const canMerge = computed(
  () =>
    info.value &&
    passed.value &&
    !info.value.merged &&
    !info.value.dirty &&
    !info.value.busy &&
    info.value.behind === 0
)
function readable(cause: unknown): string {
  return cause instanceof Error ? cause.message : '工作树操作失败。'
}
async function refresh(): Promise<void> {
  const sequence = ++generation
  const id = props.task.id
  loading.value = true
  try {
    const state = await teamApi.inspect(id)
    if (generation === sequence && props.task.id === id) info.value = state
  } catch (cause) {
    if (generation === sequence) error.value = readable(cause)
  } finally {
    if (generation === sequence) loading.value = false
  }
}
watch(
  () => props.task.id,
  () => {
    info.value = null
    command.value = ''
    confirming.value = false
    aborting.value = false
    error.value = ''
    void refresh()
  },
  { immediate: true }
)
async function open(terminal = false): Promise<void> {
  const id = props.task.conversationId
  if (!id || opening.value) return
  opening.value = true
  error.value = ''
  try {
    await chat.loadChatHistory()
    if (!chat.conversations.some((entry) => entry.id === id)) {
      throw new Error('工作树会话不可用。')
    }
    if (terminal) {
      const state = terminals.byConversation[id]?.state
      if (state !== 'running' && state !== 'starting') {
        await terminals.register(await window.api.terminal.start(id, { cols: 80, rows: 24 }))
      }
    }
    ui.showPage('chat')
    chat.selectConversation(id)
    if (terminal) ui.showPage('terminal-input')
    else {
      ui.explorerOpen = true
      ui.openExplorerTab('git')
    }
  } catch (cause) {
    error.value = readable(cause)
  } finally {
    opening.value = false
  }
}
async function verify(): Promise<void> {
  const revision = info.value?.head
  if (!revision || !command.value.trim() || busy.value || loading.value) return
  busy.value = true
  error.value = ''
  confirming.value = false
  try {
    await teamApi.check(props.task.id, command.value.trim(), revision)
    await refresh()
  } catch (cause) {
    error.value = readable(cause)
  } finally {
    busy.value = false
  }
}
async function update(action: 'start' | 'finish' | 'abort'): Promise<void> {
  const revision = info.value?.head
  if (!revision || busy.value || loading.value) return
  busy.value = true
  error.value = ''
  confirming.value = false
  try {
    const result = await teamApi.update(props.task.id, action, revision)
    if (result.updated) ui.notify('工作树已包含最新 main，请重新验收')
    else if (action === 'abort') ui.notify('已回到更新前的版本')
  } catch (cause) {
    error.value = readable(cause)
  } finally {
    aborting.value = false
    await refresh()
    busy.value = false
    if (!error.value) emit('changed')
  }
}
async function merge(): Promise<void> {
  const revision = info.value?.head
  if (!confirming.value || !revision || !canMerge.value || busy.value || loading.value) return
  busy.value = true
  error.value = ''
  try {
    await teamApi.merge(props.task.id, revision)
    ui.notify('已合并验收版本到项目 main')
  } catch (cause) {
    error.value = readable(cause)
  } finally {
    confirming.value = false
    await refresh()
    busy.value = false
  }
}
</script>
<template>
  <section class="worktree-review" :class="{ compact }" aria-label="任务工作树">
    <header>
      <h3>{{ task.project }}</h3>
      <button v-if="!compact" type="button" :disabled="opening" @click="open()">打开会话</button>
      <button type="button" :disabled="opening" @click="open(true)">
        <Terminal :size="14" />终端
      </button>
      <button type="button" title="刷新工作树" aria-label="刷新工作树" @click="refresh">
        <RefreshCw :size="14" />
      </button>
    </header>
    <p v-if="error" class="review-error" role="alert">{{ error }}</p>
    <template v-if="info">
      <p v-if="info.merged" role="status">已合入项目 main。</p>
      <div v-else class="revision-line">
        <span>main {{ info.main.slice(0, 8) }}</span>
        <span>工作树 {{ info.head?.slice(0, 8) }}</span>
        <span v-if="info.behind">落后 main {{ info.behind }} 个提交</span>
      </div>
      <details :open="compact || undefined">
        <summary>相对 main 的改动</summary>
        <pre v-if="info.diff" class="team-diff" tabindex="0">{{ info.diff }}</pre>
        <p v-else>暂无已追踪文件改动。</p>
        <p v-if="info.truncated">改动较多，显示前 192 KiB。</p>
        <ul v-if="info.files.some((file) => file.working === '?')" class="untracked">
          <li v-for="file in info.files.filter((file) => file.working === '?')" :key="file.path">
            未跟踪 · {{ file.path }}
          </li>
        </ul>
      </details>
      <div v-if="info.updating" class="update-conflicts" role="status">
        <p>最新 main 与工作树有冲突。让 Agent 或自己改好以下文件，再完成更新。</p>
        <ul class="untracked">
          <li v-for="path in info.conflicts" :key="path">{{ path }}</li>
        </ul>
        <div v-if="aborting" class="merge-approval">
          <span>放弃更新会撤销工作树里未提交的改动。</span>
          <button type="button" @click="aborting = false">取消</button>
          <button type="button" :disabled="busy || loading" @click="update('abort')">
            确认放弃
          </button>
        </div>
        <div v-else class="merge-approval">
          <button type="button" :disabled="busy || loading" @click="update('finish')">
            完成更新
          </button>
          <button type="button" :disabled="busy || loading" @click="aborting = true">
            放弃更新
          </button>
        </div>
      </div>
      <template v-else-if="!info.merged">
        <button
          v-if="info.behind"
          type="button"
          :disabled="busy || loading || info.dirty || info.busy"
          @click="update('start')"
        >
          <GitPullRequestArrow :size="14" />更新到最新 main
        </button>
        <form @submit.prevent="verify">
          <label
            >项目验收命令<input v-model="command" maxlength="4096" placeholder="例如 npm test"
          /></label>
          <button
            type="submit"
            :disabled="busy || loading || !info.head || info.dirty || info.busy || !command.trim()"
          >
            <Play :size="14" />{{ busy ? '处理中' : '运行验收' }}
          </button>
        </form>
        <p v-if="info.dirty || info.busy">
          {{ info.behind ? '提交工作树改动后更新并运行验收。' : '提交工作树改动后运行验收。' }}
        </p>
        <div v-if="info.result" class="check-result">
          <strong>{{
            passed
              ? '当前版本验收通过'
              : info.result.passed
                ? '工作树有新版本，请重新验收'
                : '验收未通过'
          }}</strong>
          <span v-if="info.result.exitCode !== null">退出码 {{ info.result.exitCode }}</span>
          <p v-if="info.result.reason">{{ info.result.reason }}</p>
          <pre v-if="info.result.output">{{ info.result.output }}</pre>
        </div>
        <div v-if="confirming" class="merge-approval">
          <span>把验收版本 {{ info.head?.slice(0, 8) }} 合入该项目本地 main？</span>
          <button type="button" @click="confirming = false">取消</button>
          <button type="button" :disabled="busy || loading || !canMerge" @click="merge">
            确认合并
          </button>
        </div>
        <button
          v-else
          type="button"
          :disabled="busy || loading || !canMerge"
          @click="confirming = true"
        >
          <GitMerge :size="14" />合入 main
        </button>
      </template>
    </template>
  </section>
</template>
<style scoped>
.worktree-review {
  display: grid;
  gap: 9px;
  min-width: 0;
  padding: 12px;
  border: 1px solid var(--ui-border);
  border-radius: 8px;
  font-size: 12px;
}
.worktree-review.compact {
  border-width: 0 0 1px;
  border-radius: 0;
}
header,
form,
.merge-approval,
.revision-line,
.check-result,
.update-conflicts {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
  align-items: center;
}
header h3,
.merge-approval span {
  flex: 1;
}
h3,
p {
  margin: 0;
  overflow-wrap: anywhere;
}
p,
.revision-line {
  color: var(--ui-muted);
}
.update-conflicts > * {
  width: 100%;
}
.review-error {
  color: var(--ui-danger);
}
pre {
  width: 100%;
  max-height: min(36dvh, 320px);
  overflow: auto;
  margin: 3px 0;
  padding: 8px;
  white-space: pre;
  background: var(--ui-code);
  border-radius: 5px;
}
label {
  flex: 1;
  display: grid;
  gap: 4px;
}
input,
button {
  padding: 5px 7px;
  min-width: 0;
  color: var(--ui-text);
  font: inherit;
  border: 1px solid var(--ui-border);
  border-radius: 5px;
  background: var(--ui-surface);
}
button {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  width: fit-content;
  cursor: pointer;
}
button:disabled {
  opacity: 0.5;
  cursor: default;
}
details {
  min-width: 0;
}
summary {
  cursor: pointer;
}
.untracked {
  margin: 4px 0 0;
  padding-left: 16px;
  overflow-wrap: anywhere;
}
</style>
