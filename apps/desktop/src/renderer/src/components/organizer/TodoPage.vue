<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { Check, ListTodo, Pencil, Plus, Quote, Trash2, X } from '@lucide/vue'
import { quoteTodo, todoApi, type Todo, type TodoInput } from '../../lib/todos'
import { useDialogFocus } from '../../lib/useDialogFocus'
import { useChatStore } from '../../stores/chat'
import { useComposerDraftsStore } from '../../stores/composerDrafts'
import { useInterfaceStore } from '../../stores/interface'
import SystemSync from './SystemSync.vue'

const chat = useChatStore()
const drafts = useComposerDraftsStore()
const ui = useInterfaceStore()
const rows = ref<Todo[]>([])
const query = ref('')
const editor = ref<string | null>(null)
const pendingDelete = ref<Todo | null>(null)
const deleteDialog = ref<HTMLElement | null>(null)
const deleteDialogOpen = computed(() => pendingDelete.value !== null)
const error = ref('')
const working = ref(false)
const form = reactive({ title: '', notes: '', completed: false, due: '' })
const visible = computed(() =>
  rows.value.filter((item) =>
    item.title.toLocaleLowerCase().includes(query.value.trim().toLocaleLowerCase())
  )
)
useDialogFocus(deleteDialog, deleteDialogOpen, cancelDelete)

function confirmDelete(item: Todo, event: MouseEvent): void {
  if (working.value || pendingDelete.value) return
  if (event.currentTarget instanceof HTMLElement) event.currentTarget.focus()
  pendingDelete.value = item
}

function cancelDelete(): void {
  if (!working.value) pendingDelete.value = null
}

function readable(reason: unknown): string {
  return reason instanceof Error ? reason.message : '待办操作失败。'
}
async function load(): Promise<void> {
  try {
    rows.value = await todoApi.list()
    error.value = ''
  } catch (reason) {
    error.value = readable(reason)
  }
}
onMounted(load)

function formatDate(raw: number | null): string {
  return raw === null
    ? ''
    : new Date(raw).toLocaleString('zh-CN', { dateStyle: 'medium', timeStyle: 'short' })
}
function edit(item?: Todo): void {
  editor.value = item?.id ?? ''
  const date = item?.dueAt == null ? undefined : new Date(item.dueAt)
  form.title = item?.title ?? ''
  form.notes = item?.notes ?? ''
  form.completed = item?.completed ?? false
  form.due = date
    ? new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16)
    : ''
}
async function change(body: TodoInput, id?: string): Promise<void> {
  if (working.value) return
  working.value = true
  try {
    await todoApi.save(body, id)
    editor.value = null
    await load()
  } catch (reason) {
    error.value = readable(reason)
  } finally {
    working.value = false
  }
}
function submit(): void {
  if (!form.title.trim()) return
  void change(
    {
      title: form.title,
      notes: form.notes,
      completed: form.completed,
      dueAt: form.due ? new Date(form.due).getTime() : null
    },
    editor.value || undefined
  )
}
function toggle(item: Todo): void {
  void change(
    { title: item.title, notes: item.notes, dueAt: item.dueAt, completed: !item.completed },
    item.id
  )
}
async function remove(): Promise<void> {
  if (!pendingDelete.value || working.value) return
  working.value = true
  try {
    await todoApi.remove(pendingDelete.value.id)
    pendingDelete.value = null
    await load()
  } catch (reason) {
    error.value = readable(reason)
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
      <button type="button" @click="edit()"><Plus :size="15" />新建待办</button>
    </header>
    <SystemSync kind="reminders" @synced="load" />
    <div class="todo-content">
      <input v-model="query" type="search" placeholder="搜索待办" aria-label="搜索待办" />
      <p v-if="error" class="todo-error" role="alert">{{ error }}</p>
      <form v-if="editor !== null" class="todo-editor" @submit.prevent="submit">
        <label>标题<input v-model="form.title" maxlength="200" required /></label>
        <label>截止时间<input v-model="form.due" type="datetime-local" /></label>
        <label class="todo-notes"
          >备注<textarea v-model="form.notes" rows="3" maxlength="20000" />
        </label>
        <div class="todo-actions">
          <button type="button" @click="editor = null">取消</button
          ><button type="submit" :disabled="!form.title.trim() || working">保存</button>
        </div>
      </form>
      <p v-if="!visible.length" class="todo-empty">{{ query ? '没有匹配待办。' : '暂无待办。' }}</p>
      <ul v-else>
        <li v-for="item in visible" :key="item.id" :class="{ completed: item.completed }">
          <button
            class="todo-check"
            type="button"
            :aria-label="item.completed ? '标记为待完成' : '标记为完成'"
            :aria-pressed="item.completed"
            :disabled="working"
            @click="toggle(item)"
          >
            <Check v-if="item.completed" :size="14" />
          </button>
          <div class="todo-text">
            <strong>{{ item.title }}</strong
            ><small v-if="item.dueAt !== null">{{ formatDate(item.dueAt) }}</small>
            <p v-if="item.notes">{{ item.notes }}</p>
          </div>
          <button type="button" title="引用到 Agent" aria-label="引用到 Agent" @click="cite(item)">
            <Quote :size="14" />
          </button>
          <button type="button" title="编辑" aria-label="编辑待办" @click="edit(item)">
            <Pencil :size="14" />
          </button>
          <button
            type="button"
            title="删除"
            aria-label="删除待办"
            @click="confirmDelete(item, $event)"
          >
            <Trash2 :size="14" />
          </button>
        </li>
      </ul>
      <div
        v-if="pendingDelete"
        ref="deleteDialog"
        class="todo-delete"
        role="alertdialog"
        aria-label="确认删除待办"
        tabindex="-1"
      >
        <span>删除「{{ pendingDelete.title }}」？下一次同步也会处理系统中的关联待办。</span>
        <button type="button" :disabled="working" @click="cancelDelete">
          <X :size="13" />取消
        </button>
        <button type="button" :disabled="working" @click="remove">确认删除</button>
      </div>
    </div>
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
button:disabled {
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
  display: grid;
  gap: 4px;
}
.todo-notes,
.todo-actions {
  width: 100%;
}
.todo-actions,
.todo-delete {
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
