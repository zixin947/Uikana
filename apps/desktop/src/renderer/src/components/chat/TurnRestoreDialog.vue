<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { History, X } from '@lucide/vue'
import { useChatStore } from '../../stores/chat'
import { useServicesStore } from '../../stores/services'
import { isUuid } from '../../stores/agentHarness'

type Mode = 'conversation' | 'files' | 'both' | 'rewind' | 'rewind_files' | 'rewind_both'
type Snapshot = { exists: boolean; sha256: string | null; size: number }
type Preview = {
  targetRunId: string
  mode: Mode
  previewToken: string | null
  changes: { runId: string; changeId: string; relativePath: string; from: Snapshot; to: Snapshot }[]
  blockers: string[]
  uncovered: string[]
  removedMessageCount?: number
}
type Request = { requestId: string; targetRunId: string; mode: Mode; previewToken: string }
type Receipt = {
  requestId: string
  targetRunId: string
  mode: Mode
  state: 'applying' | 'completed' | 'recovery_required'
  branchConversationId: string | null
  archivedConversationId?: string
  draft?: { text: string }
  appliedCount: number
  totalCount: number
  reason?: string | null
}

const props = defineProps<{
  conversationId: string
  runId: string
  atStart?: boolean
  choices?: { id: string; text: string }[]
}>()
const emit = defineEmits<{ close: [] }>()
const chat = useChatStore()
const services = useServicesStore()
const dialog = ref<HTMLDialogElement | null>(null)
const mode = ref<Mode>(props.atStart ? 'rewind' : 'conversation')
const selectedRun = ref(props.runId || props.choices?.[0]?.id || '')
const preview = ref<Preview>()
const request = ref<Request>()
const receipt = ref<Receipt>()
const busy = ref(false)
const error = ref('')
const baseUrl = `http://127.0.0.1:8000/api/v1/conversations/${encodeURIComponent(props.conversationId)}/turn-restores`
const storageKey = `uikana.turn-restore.${props.conversationId}`
const endModes: { id: Mode; label: string }[] = [
  { id: 'conversation', label: '新建历史分支' },
  { id: 'files', label: '恢复工作区文件' },
  { id: 'both', label: '恢复文件并新建分支' }
]
const startModes: { id: Mode; label: string }[] = [
  { id: 'rewind', label: '回退原会话' },
  { id: 'rewind_files', label: '恢复工作区文件' },
  { id: 'rewind_both', label: '回退会话和工作区文件' }
]
const modes = computed(() => (props.atStart ? startModes : endModes))
const token = (value: unknown): value is string =>
  typeof value === 'string' && /^[a-f0-9]{64}$/.test(value)
const canApply = computed(
  () => !!preview.value?.previewToken && !preview.value.blockers.length && !busy.value
)

function savePending(value: Request | undefined): void {
  request.value = value
  try {
    if (value) localStorage.setItem(storageKey, JSON.stringify(value))
    else localStorage.removeItem(storageKey)
  } catch {
    // 请求编号仍可在本次打开的对话框内继续核对。
  }
}

function validateReceipt(data: Receipt): boolean {
  return (
    data &&
    data.requestId === request.value?.requestId &&
    data.targetRunId === request.value.targetRunId &&
    data.mode === request.value.mode &&
    ['applying', 'completed', 'recovery_required'].includes(data.state) &&
    Number.isSafeInteger(data.appliedCount) &&
    Number.isSafeInteger(data.totalCount) &&
    data.appliedCount >= 0 &&
    data.appliedCount <= data.totalCount &&
    (data.branchConversationId === null || typeof data.branchConversationId === 'string')
  )
}

async function loadPreview(): Promise<void> {
  if (busy.value || request.value || !selectedRun.value) return
  preview.value = undefined
  receipt.value = undefined
  busy.value = true
  error.value = ''
  try {
    services.assertBusinessReady()
    const response = await fetch(`${baseUrl}/preview`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      signal: AbortSignal.timeout(30_000),
      body: JSON.stringify({ targetRunId: selectedRun.value, mode: mode.value })
    })
    const data: Preview & { message?: string } = await response.json()
    if (!response.ok) throw new Error(data.message || '无法读取这个回合的恢复预览。')
    if (
      data.targetRunId !== selectedRun.value ||
      data.mode !== mode.value ||
      !Array.isArray(data.changes) ||
      !Array.isArray(data.blockers) ||
      !Array.isArray(data.uncovered) ||
      !(data.previewToken === null || token(data.previewToken))
    )
      throw new Error('预览响应无效，请重新核对。')
    preview.value = data
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '预览未确认。'
  } finally {
    busy.value = false
  }
}

async function exchange(method: 'GET' | 'PUT'): Promise<void> {
  if (!request.value || busy.value) return
  busy.value = true
  error.value = ''
  const { requestId, ...body } = request.value
  try {
    services.assertBusinessReady()
    const response = await fetch(`${baseUrl}/${requestId}`, {
      method,
      signal: AbortSignal.timeout(30_000),
      ...(method === 'PUT'
        ? {
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body)
          }
        : {})
    })
    const data: Receipt & { code?: string; message?: string } = await response.json()
    if (validateReceipt(data)) {
      receipt.value = data
      if (data.state === 'completed' && !data.archivedConversationId) savePending(undefined)
      return
    }
    if (response.status === 409 && data.code === 'turn_restore_conflict') {
      savePending(undefined)
      preview.value = undefined
    }
    throw new Error(data.message || '尚未确认恢复结果，请读取原请求。')
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '尚未确认恢复结果。'
  } finally {
    busy.value = false
  }
}

function apply(): void {
  const previewToken = preview.value?.previewToken
  if (!canApply.value || !previewToken) return
  savePending({
    requestId: crypto.randomUUID(),
    targetRunId: selectedRun.value,
    mode: mode.value,
    previewToken
  })
  void exchange('PUT')
}

async function openBranch(): Promise<void> {
  const branch = receipt.value?.branchConversationId
  if (!branch || busy.value) return
  busy.value = true
  try {
    if (await chat.openRestoredBranch(props.conversationId, branch)) emit('close')
    else error.value = '分支尚未读回，可稍后重新打开。'
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '读取恢复分支失败。'
  } finally {
    busy.value = false
  }
}

async function returnToConversation(): Promise<void> {
  const archive = receipt.value?.archivedConversationId
  const draft = receipt.value?.draft
  if (!archive || typeof draft?.text !== 'string' || busy.value) return
  busy.value = true
  try {
    if (await chat.finishTurnRewind(props.conversationId, archive, draft.text)) {
      savePending(undefined)
      emit('close')
    } else error.value = '回退已提交。会话暂未读回，可以再次加载。'
  } catch {
    error.value = '回退已提交。会话暂未读回，可以再次加载。'
  } finally {
    busy.value = false
  }
}

onMounted(() => {
  dialog.value?.showModal()
  try {
    const saved = localStorage.getItem(storageKey)
    if (!saved) return
    const item: Request = JSON.parse(saved)
    if (
      isUuid(item.requestId) &&
      isUuid(item.targetRunId) &&
      [...startModes, ...endModes].some((candidate) => candidate.id === item.mode) &&
      token(item.previewToken)
    ) {
      request.value = item
      mode.value = item.mode
      void exchange('GET')
    }
  } catch {
    // 预览仍然可从当前回合重新读取。
  }
})
</script>

<template>
  <dialog
    ref="dialog"
    class="turn-restore"
    aria-labelledby="turn-restore-title"
    @cancel.prevent="!busy && emit('close')"
  >
    <header>
      <History :size="18" />
      <h2 id="turn-restore-title">{{ props.atStart ? '回退到本轮起点' : '恢复到本轮结束' }}</h2>
      <button
        class="icon"
        type="button"
        aria-label="关闭恢复面板"
        :disabled="busy"
        @click="emit('close')"
      >
        <X :size="17" />
      </button>
    </header>
    <label v-if="choices?.length && !request && !receipt" class="rewind-picker">
      回合
      <select v-model="selectedRun" :disabled="busy" @change="preview = undefined">
        <option v-for="item in choices" :key="item.id" :value="item.id">
          {{ item.text.replace(/\s+/g, ' ').slice(0, 72) }}
        </option>
      </select>
    </label>
    <p v-if="choices && !choices.length" role="status">当前会话没有可回退的回合。</p>
    <fieldset v-if="!receipt" :disabled="busy || !!request">
      <legend>恢复范围</legend>
      <label v-for="item in modes" :key="item.id">
        <input
          v-model="mode"
          type="radio"
          name="restore-mode"
          :value="item.id"
          @change="preview = undefined"
        />
        {{ item.label }}
      </label>
    </fieldset>
    <section v-if="preview && !receipt" aria-label="恢复预览">
      <p v-for="blocker in preview.blockers" :key="blocker" role="alert">{{ blocker }}</p>
      <p v-if="!preview.blockers.length">
        {{
          preview.changes.length
            ? `将恢复 ${preview.changes.length} 笔文件改动。`
            : '本次预览没有文件改动。'
        }}
      </p>
      <p v-if="preview.removedMessageCount && !preview.blockers.length">
        将从当前会话移出 {{ preview.removedMessageCount }} 条消息，并保留回退前的会话。
        本轮输入将回到输入框。
      </p>
      <ul v-if="preview.changes.length" class="restore-changes">
        <li v-for="(change, index) in preview.changes" :key="`${change.changeId}-${index}`">
          <strong>{{ change.relativePath }}</strong>
          <span
            >{{ change.from.exists ? `${change.from.size} 字节` : '不存在' }} →
            {{ change.to.exists ? `${change.to.size} 字节` : '删除' }}</span
          >
        </li>
      </ul>
      <p v-for="item in preview.uncovered" :key="item" class="muted">预览范围之外 · {{ item }}</p>
    </section>
    <p v-if="receipt" role="status">
      {{ receipt.state === 'completed' ? '恢复已完成。' : receipt.reason || '恢复处理中。' }}
      {{ receipt.appliedCount }} / {{ receipt.totalCount }} 笔文件改动
    </p>
    <p v-if="error" role="alert">{{ error }}</p>
    <footer>
      <button
        v-if="!request && !receipt"
        type="button"
        :disabled="busy || !selectedRun"
        @click="loadPreview"
      >
        读取预览
      </button>
      <button
        v-if="!request && !receipt && preview?.previewToken"
        class="primary"
        type="button"
        :disabled="!canApply"
        @click="apply"
      >
        确认恢复
      </button>
      <button v-if="request" type="button" :disabled="busy" @click="exchange('GET')">
        刷新回执
      </button>
      <button
        v-if="request && receipt?.state !== 'applying' && receipt?.state !== 'completed'"
        type="button"
        :disabled="busy"
        @click="exchange('PUT')"
      >
        继续原恢复
      </button>
      <button
        v-if="receipt?.archivedConversationId && receipt.state === 'completed'"
        class="primary"
        type="button"
        :disabled="busy"
        @click="returnToConversation"
      >
        返回会话并恢复输入
      </button>
      <button
        v-if="receipt?.branchConversationId && receipt.state === 'completed'"
        class="primary"
        type="button"
        @click="openBranch"
      >
        打开恢复分支
      </button>
    </footer>
  </dialog>
</template>

<style scoped>
.turn-restore {
  width: min(480px, calc(100vw - 32px));
  max-height: calc(100vh - 56px);
  padding: 20px;
  border-radius: 12px;
  border: 1px solid var(--border-color, #666777);
  background: var(--panel-bg, #26272b);
  color: var(--text-color, #eeeef1);
}
.turn-restore::backdrop {
  background: #0008;
}
header,
footer,
label,
li {
  display: flex;
  align-items: center;
  gap: 8px;
}
header h2 {
  margin: 0;
  font-size: 1rem;
  flex: 1;
}
fieldset {
  margin: 18px 0 0;
  padding: 8px 12px;
  border: 1px solid var(--border-color, #666777);
  border-radius: 8px;
}
label {
  padding: 5px 0;
}
footer {
  flex-wrap: wrap;
  justify-content: flex-end;
  margin-top: 16px;
}
button {
  font: inherit;
  padding: 6px 10px;
  color: inherit;
  background: #8882;
  border: 1px solid #8886;
  border-radius: 6px;
  cursor: pointer;
}
button:disabled {
  opacity: 0.55;
  cursor: default;
}
button.primary {
  background: #4b58a8;
}
button.icon {
  display: grid;
  place-items: center;
}
.restore-changes {
  max-height: 144px;
  overflow: auto;
  padding: 0;
}
li {
  justify-content: space-between;
  padding: 6px 0;
}
li strong {
  overflow-wrap: anywhere;
}
li span {
  flex-shrink: 0;
}
.muted {
  opacity: 0.75;
}
.rewind-picker {
  margin-top: 14px;
}
.rewind-picker select {
  flex: 1;
  min-width: 0;
}
</style>
