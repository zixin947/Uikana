<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { Check, ListTodo, Pencil, Plus, Quote, Trash2, X } from '@lucide/vue'
import { quoteTodo, todoApi, type Todo, type TodoInput } from '../../lib/todos'
import { useDialogFocus } from '../../lib/useDialogFocus'
import { useDelayedIndicator, useLatestRequest } from '../../lib/usePending'
import { useChatStore } from '../../stores/chat'
import { useComposerDraftsStore } from '../../stores/composerDrafts'
import { useInterfaceStore } from '../../stores/interface'
import SystemSync from './SystemSync.vue'

interface TodoDraft {
  id: string
  original?: Todo
  title: string
  notes: string
  due: string
  titleTouched: boolean
  dueTouched: boolean
  dueInvalid: boolean
  error: string
}

const chat = useChatStore()
const drafts = useComposerDraftsStore()
const ui = useInterfaceStore()
const rows = ref<Todo[]>([])
const query = ref('')
const edits = reactive(new Map<string, TodoDraft>())
const form = ref<TodoDraft | null>(null)
const titleInput = ref<HTMLInputElement | null>(null)
const dueInput = ref<HTMLInputElement | null>(null)
const newButton = ref<HTMLButtonElement | null>(null)
let editTrigger: HTMLElement | null = null
const pendingDelete = ref<Todo | null>(null)
const deleteDialog = ref<HTMLElement | null>(null)
const deleteDialogOpen = computed(() => pendingDelete.value !== null)
const listRequest = useLatestRequest()
const loading = ref(false)
const showLoading = useDelayedIndicator(loading)
const loadError = ref('')
const deleteError = ref('')
const toggleError = ref('')
const working = ref(false)
const saving = ref<TodoDraft | null>(null)
const lastToggle = ref<Todo | null>(null)
let toggleTrigger: HTMLElement | null = null
let undoTimer: ReturnType<typeof setTimeout> | undefined
let disposed = false

const titleInvalid = computed(() => form.value?.titleTouched && !form.value.title.trim())
const dueInvalid = computed(() => form.value?.dueTouched && form.value.dueInvalid)
const visible = computed(() =>
  rows.value.filter((item) =>
    item.title.toLocaleLowerCase().includes(query.value.trim().toLocaleLowerCase())
  )
)
useDialogFocus(deleteDialog, deleteDialogOpen, cancelDelete)

function confirmDelete(item: Todo, event: MouseEvent): void {
  if (working.value || pendingDelete.value) return
  if (event.currentTarget instanceof HTMLElement) event.currentTarget.focus()
  deleteError.value = ''
  pendingDelete.value = item
}

function cancelDelete(): void {
  if (!working.value) pendingDelete.value = null
}

function readable(reason: unknown): string {
  if (reason instanceof TypeError) return '无法连接待办服务，请稍后重试。'
  return reason instanceof Error ? reason.message : '待办操作失败。'
}
async function load(): Promise<boolean> {
  const signal = listRequest.begin()
  loading.value = true
  try {
    const items = await todoApi.list(signal)
    if (signal.aborted) return false
    rows.value = items
    loadError.value = ''
    return true
  } catch (reason) {
    if (!signal.aborted) loadError.value = readable(reason)
    return false
  } finally {
    if (!signal.aborted) loading.value = false
  }
}
onMounted(load)
onBeforeUnmount(() => {
  disposed = true
  clearTimeout(undoTimer)
})

function formatDate(raw: number | null): string {
  return raw === null
    ? ''
    : new Date(raw).toLocaleString('zh-CN', { dateStyle: 'medium', timeStyle: 'short' })
}
function localDate(item?: Todo): string {
  if (item?.dueAt == null) return ''
  const date = new Date(item.dueAt)
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16)
}

function edit(event: MouseEvent, item?: Todo): void {
  if (pendingDelete.value) return
  const id = item?.id ?? ''
  const previous = form.value
  if (
    previous &&
    previous.id !== id &&
    previous !== saving.value &&
    !previous.error &&
    !previous.dueInvalid &&
    previous.title === (previous.original?.title ?? '') &&
    previous.notes === (previous.original?.notes ?? '') &&
    previous.due === localDate(previous.original)
  ) {
    edits.delete(previous.id)
  }
  editTrigger = event.currentTarget instanceof HTMLElement ? event.currentTarget : null
  if (!edits.has(id)) {
    edits.set(id, {
      id,
      original: item,
      title: item?.title ?? '',
      notes: item?.notes ?? '',
      due: localDate(item),
      titleTouched: false,
      dueTouched: false,
      dueInvalid: false,
      error: ''
    })
  }
  form.value = edits.get(id) ?? null
  void nextTick(() => titleInput.value?.focus())
}

function finishEdit(draft: TodoDraft): void {
  edits.delete(draft.id)
  if (form.value !== draft) return
  const trigger = editTrigger
  form.value = null
  void nextTick(() => {
    if (document.activeElement !== document.body || pendingDelete.value) return
    if (trigger?.isConnected) trigger.focus()
    else newButton.value?.focus()
  })
}

function validateDue(): void {
  const draft = form.value
  if (!draft) return
  const time = new Date(draft.due).getTime()
  draft.dueInvalid =
    !!dueInput.value?.validity.badInput || (!!draft.due && (!Number.isFinite(time) || time < 0))
}

async function submit(): Promise<void> {
  const draft = form.value
  if (!draft || working.value || pendingDelete.value) return
  draft.titleTouched = true
  draft.dueTouched = true
  validateDue()
  if (titleInvalid.value || dueInvalid.value) {
    const target = titleInvalid.value ? titleInput : dueInput
    target.value?.focus()
    return
  }
  const current = rows.value.find((item) => item.id === draft.id)
  if (
    draft.id &&
    (!current ||
      !draft.original ||
      current.title !== draft.original.title ||
      current.notes !== draft.original.notes ||
      current.dueAt !== draft.original.dueAt)
  ) {
    draft.error = '待办已变更或删除。请先复制要保留的内容，再取消编辑。'
    return
  }
  const body: TodoInput = {
    title: draft.title.trim(),
    notes: draft.notes,
    completed: current?.completed ?? false,
    dueAt:
      draft.due === localDate(current)
        ? (current?.dueAt ?? null)
        : draft.due
          ? new Date(draft.due).getTime()
          : null
  }
  await change(body, draft.id, draft)
}

async function change(
  body: TodoInput,
  id: string,
  source: TodoDraft | 'toggle' | 'undo'
): Promise<void> {
  if (working.value || pendingDelete.value) return
  const draft = typeof source === 'string' ? null : source
  working.value = true
  saving.value = draft
  if (draft) draft.error = ''
  else toggleError.value = ''
  try {
    if (source === 'undo') {
      const previous = lastToggle.value
      if (!previous || previous.id !== id || !(await load()) || disposed) return
      const current = rows.value.find((row) => row.id === id)
      if (
        !current ||
        current.updatedAt !== previous.updatedAt ||
        current.completed !== previous.completed ||
        current.title !== previous.title ||
        current.notes !== previous.notes ||
        current.dueAt !== previous.dueAt
      ) {
        toggleError.value = `「${previous.title}」已变更，无法撤销。`
        lastToggle.value = null
        return
      }
    }
    const saved = await todoApi.save(body, id || undefined)
    if (disposed) return
    const index = rows.value.findIndex((row) => row.id === saved.id)
    if (index < 0) rows.value.unshift(saved)
    else rows.value.splice(index, 1, saved)
    if (draft) finishEdit(draft)
    clearTimeout(undoTimer)
    lastToggle.value = source === 'toggle' ? saved : null
    if (lastToggle.value) undoTimer = setTimeout(() => (lastToggle.value = null), 8000)
    if (source === 'undo') {
      void nextTick(() => {
        if (document.activeElement !== document.body) return
        if (toggleTrigger?.isConnected) toggleTrigger.focus()
        else newButton.value?.focus()
      })
    }
    void load()
  } catch (reason) {
    if (draft) draft.error = readable(reason)
    else toggleError.value = `「${body.title}」${readable(reason)}`
    if (!disposed && reason instanceof TypeError) {
      if (draft && !id) draft.error = '新建结果未确认，请先核对待办列表。'
      await load()
    }
  } finally {
    working.value = false
    saving.value = null
  }
}

function toggle(item: Todo, source: 'toggle' | 'undo', event: MouseEvent): void {
  if (working.value || pendingDelete.value) return
  if (source === 'toggle' && event.currentTarget instanceof HTMLElement)
    toggleTrigger = event.currentTarget
  void change(
    { title: item.title, notes: item.notes, dueAt: item.dueAt, completed: !item.completed },
    item.id,
    source
  )
}

async function remove(): Promise<void> {
  const item = pendingDelete.value
  if (!item || working.value) return
  working.value = true
  deleteError.value = ''
  try {
    await todoApi.remove(item.id)
    if (disposed) return
    rows.value = rows.value.filter((row) => row.id !== item.id)
    edits.delete(item.id)
    if (form.value?.id === item.id) form.value = null
    if (lastToggle.value?.id === item.id) lastToggle.value = null
    pendingDelete.value = null
    void load()
    await nextTick()
    if (document.activeElement === document.body) newButton.value?.focus()
  } catch (reason) {
    deleteError.value = readable(reason)
  } finally {
    working.value = false
  }
}
function cite(item: Todo): void {
  ui.setAppMode('agent')
  chat.restoreModeConversation('agent')
  if (!quoteTodo(drafts.get(chat.activeConversationId), item))
    ui.notify('对话里的引用已达上限。', 'error')
  else ui.notify('已将待办加入输入框。')
}
</script>

<template>
  <section class="todo-page">
    <header class="todo-header" data-window-drag>
      <ListTodo :size="16" />
      <h1>待办</h1>
      <button ref="newButton" type="button" @click="edit($event)">
        <Plus :size="15" />{{ edits.has('') ? '继续新建' : '新建待办' }}
        <span v-if="edits.get('')?.error" class="todo-error">保存失败</span>
      </button>
    </header>
    <SystemSync kind="reminders" @synced="load" />
    <div class="todo-content">
      <input v-model="query" type="search" placeholder="搜索待办" aria-label="搜索待办" />
      <p v-if="loadError" class="todo-error" role="alert">
        {{ loadError }}
        <button type="button" :disabled="loading" @click="load()">重试</button>
      </p>
      <p v-if="showLoading" role="status">正在读取待办…</p>
      <p v-if="toggleError" class="todo-error" role="alert">{{ toggleError }}</p>
      <p v-if="lastToggle" class="todo-feedback" role="status">
        「{{ lastToggle.title }}」已标记为{{ lastToggle.completed ? '完成' : '待完成' }}
        <button type="button" :disabled="working" @click="toggle(lastToggle, 'undo', $event)">
          撤销
        </button>
      </p>
      <form
        v-if="form"
        :key="form.id"
        class="todo-editor"
        novalidate
        :aria-busy="saving === form"
        @submit.prevent="submit"
      >
        <label
          >标题
          <input
            ref="titleInput"
            v-model="form.title"
            maxlength="200"
            required
            :readonly="saving === form"
            :aria-invalid="titleInvalid"
            :aria-describedby="titleInvalid ? 'todo-title-error' : undefined"
            @blur="form.titleTouched = true"
          />
          <small v-if="titleInvalid" id="todo-title-error" class="todo-error" role="alert"
            >请填写待办标题。</small
          >
        </label>
        <label
          >截止时间
          <input
            ref="dueInput"
            v-model="form.due"
            type="datetime-local"
            :readonly="saving === form"
            :aria-invalid="dueInvalid"
            :aria-describedby="dueInvalid ? 'todo-due-error' : undefined"
            @input="validateDue"
            @blur="form.dueTouched = true"
          />
          <small v-if="dueInvalid" id="todo-due-error" class="todo-error" role="alert"
            >请填写有效的截止时间或留空。</small
          >
        </label>
        <label class="todo-notes"
          >备注
          <textarea v-model="form.notes" rows="3" maxlength="20000" :readonly="saving === form" />
        </label>
        <p v-if="form.error" class="todo-error" role="alert">{{ form.error }}</p>
        <div class="todo-actions">
          <button type="button" :disabled="saving === form" @click="finishEdit(form)">取消</button>
          <button type="submit" :aria-disabled="working">
            {{ saving === form ? '保存中…' : '保存' }}
          </button>
        </div>
      </form>
      <p v-if="!visible.length && !loading && !loadError" class="todo-empty">
        {{ query.trim() ? '没有匹配待办。' : '暂无待办。' }}
      </p>
      <ul v-if="visible.length">
        <li v-for="item in visible" :key="item.id" :class="{ completed: item.completed }">
          <button
            class="todo-check"
            type="button"
            :aria-label="item.completed ? '标记为待完成' : '标记为完成'"
            :aria-pressed="item.completed"
            :aria-disabled="working"
            @keydown.enter="$event.repeat && $event.preventDefault()"
            @click="$event.detail < 2 && toggle(item, 'toggle', $event)"
          >
            <Check v-if="item.completed" :size="14" />
          </button>
          <div class="todo-text">
            <strong>{{ item.title }}</strong>
            <small v-if="edits.has(item.id) && form?.id !== item.id">
              {{
                saving?.id === item.id
                  ? '保存中…'
                  : edits.get(item.id)?.error
                    ? '保存失败，点击编辑可重试'
                    : '有未保存的修改'
              }}
            </small>
            <small v-if="item.dueAt !== null">{{ formatDate(item.dueAt) }}</small>
            <p v-if="item.notes">{{ item.notes }}</p>
          </div>
          <button type="button" title="引用到 Agent" aria-label="引用到 Agent" @click="cite(item)">
            <Quote :size="14" />
          </button>
          <button type="button" title="编辑" aria-label="编辑待办" @click="edit($event, item)">
            <Pencil :size="14" />
          </button>
          <button
            type="button"
            title="删除"
            aria-label="删除待办"
            :disabled="working"
            @click="confirmDelete(item, $event)"
          >
            <Trash2 :size="14" />
          </button>
        </li>
      </ul>
    </div>
    <Teleport to="body">
      <div v-if="pendingDelete" class="todo-overlay">
        <div
          ref="deleteDialog"
          class="todo-delete"
          role="alertdialog"
          aria-modal="true"
          aria-label="确认删除待办"
          aria-describedby="todo-delete-description"
          tabindex="-1"
        >
          <span id="todo-delete-description"
            >删除「{{ pendingDelete.title }}」？下一次同步也会处理系统中的关联待办。</span
          >
          <p v-if="deleteError" role="alert" class="todo-error">{{ deleteError }}</p>
          <div class="todo-actions">
            <button type="button" :aria-disabled="working" @click="cancelDelete">
              <X :size="13" />取消
            </button>
            <button type="button" :aria-disabled="working" @click="remove">
              {{ working ? '删除中…' : '确认删除' }}
            </button>
          </div>
        </div>
      </div>
    </Teleport>
  </section>
</template>

<style scoped>
.todo-page {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  font-size: 13px;
}
.todo-header {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: var(--ui-header-height);
  padding: 0 14px 0
    calc(14px + var(--window-content-leading-inset, var(--window-leading-inset, 0px)));
  border-bottom: 1px solid var(--ui-border);
}
.todo-header h1 {
  flex: 1;
  margin: 0;
  font-size: 14px;
}
.todo-content {
  overflow: auto;
  padding: 14px;
}
.todo-content > input {
  width: min(100%, 360px);
}
input,
textarea,
button {
  display: inline-flex;
  gap: 5px;
  align-items: center;
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  padding: 5px 8px;
  color: inherit;
  background: var(--ui-sidebar);
  font: inherit;
}
button {
  cursor: pointer;
}
button:disabled,
button[aria-disabled='true'] {
  opacity: 0.5;
  cursor: default;
}
ul {
  display: grid;
  gap: 6px;
  margin: 12px 0;
  padding: 0;
  list-style: none;
}
li {
  min-width: 0;
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 9px;
  border: 1px solid var(--ui-border);
  border-radius: 8px;
}
.todo-text {
  display: grid;
  flex: 1;
  gap: 4px;
  min-width: 0;
  overflow-wrap: anywhere;
}
.completed strong {
  text-decoration: line-through;
  color: var(--ui-muted);
}
.todo-text p,
.todo-text small,
.todo-empty {
  color: var(--ui-muted);
  margin: 0;
}
.todo-text p {
  white-space: pre-wrap;
}
.todo-check {
  width: 26px;
  height: 25px;
  justify-content: center;
  padding: 0;
}
.todo-editor {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 10px;
  padding: 10px;
  border: 1px solid var(--ui-border);
  border-radius: 9px;
}
.todo-editor label {
  min-width: 0;
  align-content: start;
  display: grid;
  gap: 4px;
}
.todo-editor input,
.todo-editor textarea {
  min-width: 0;
}
.todo-notes,
.todo-actions {
  width: 100%;
}
.todo-overlay {
  position: fixed;
  z-index: 500;
  inset: 0;
  display: grid;
  place-items: center;
  padding: 16px;
  background: rgb(0 0 0 / 30%);
}
.todo-delete {
  display: grid;
  gap: 12px;
  width: min(100%, 360px);
  max-height: 80vh;
  overflow: auto;
  padding: 16px;
  border: 1px solid var(--ui-border);
  border-radius: 10px;
  background: var(--ui-bg);
  font-size: 13px;
}
.todo-delete .todo-actions {
  justify-content: flex-end;
}
.todo-feedback {
  position: sticky;
  top: 0;
  padding: 6px 0;
  background: var(--ui-bg);
}
.todo-feedback,
.todo-error,
.todo-delete {
  overflow-wrap: anywhere;
}
.todo-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.todo-empty {
  margin-top: 14px;
}
.todo-error {
  color: var(--ui-danger, #d45f66);
}
</style>
