<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { ArrowLeft, ChevronRight, GitFork, Quote, Square, Trash2 } from '@lucide/vue'
import MarkdownRenderer from '../chat/MarkdownRenderer.vue'
import { maxComposerFiles, maxComposerTotalBytes } from '../../lib/composerContext'
import { useChatStore, type ChatMessage, type Conversation } from '../../stores/chat'
import { useChildSessionsStore } from '../../stores/childSessions'
import { useComposerDraftsStore } from '../../stores/composerDrafts'
import { useInterfaceStore } from '../../stores/interface'

const chat = useChatStore()
const sessions = useChildSessionsStore()
const drafts = useComposerDraftsStore()
const ui = useInterfaceStore()

const parent = computed(() =>
  chat.activeConversation?.mode !== 'chat' ? chat.activeConversation : undefined
)
const trail = ref<Conversation[]>([])
const selected = ref<Conversation | null>(null)
const activeParent = computed(() => trail.value.at(-1) ?? parent.value)
const siblings = computed(() => sessions.children[activeParent.value?.id ?? ''] ?? [])
const turn = computed(() => (selected.value ? sessions.thread(selected.value.id) : null))
const title = ref('')
const readOnly = ref(true)
const instruction = ref('')
const removeId = ref('')
const busy = ref(false)
const error = ref('')
const messages = ref<HTMLElement | null>(null)

function showError(reason: unknown): void {
  error.value = reason instanceof Error ? reason.message : '子会话操作失败。'
}

watch(
  activeParent,
  (record) => {
    if (!record) return
    void sessions.list(record.id).catch(showError)
  },
  { immediate: true }
)

watch(
  () => parent.value?.id,
  () => {
    trail.value = []
    selected.value = null
  }
)

watch(
  () => [turn.value?.output, turn.value?.messages.length],
  () => {
    void nextTick(() => {
      const area = messages.value
      if (area && area.scrollHeight - area.scrollTop - area.clientHeight < 180) {
        area.scrollTop = area.scrollHeight
      }
    })
  }
)

function open(child: Conversation): void {
  selected.value = child
  error.value = ''
  instruction.value = ''
  removeId.value = ''
  void sessions.load(child.id).catch(showError)
}

async function create(): Promise<void> {
  const owner = activeParent.value
  if (!owner || !title.value.trim() || busy.value) return
  busy.value = true
  error.value = ''
  try {
    const child = await sessions.create(owner.id, title.value, readOnly.value)
    title.value = ''
    if (owner.id === activeParent.value?.id) open(child)
  } catch (reason) {
    showError(reason)
  } finally {
    busy.value = false
  }
}

function descend(child: Conversation): void {
  trail.value.push(child)
  selected.value = null
  removeId.value = ''
}

function navigate(depth: number): void {
  trail.value = trail.value.slice(0, depth)
  selected.value = null
  removeId.value = ''
}

async function sendInstruction(): Promise<void> {
  const child = selected.value
  if (!child || !instruction.value.trim() || busy.value) return
  const text = instruction.value
  busy.value = true
  error.value = ''
  try {
    await sessions.steer(child, text)
    if (selected.value?.id === child.id && instruction.value === text) instruction.value = ''
  } catch (reason) {
    showError(reason)
  } finally {
    busy.value = false
  }
}

async function remove(): Promise<void> {
  const owner = activeParent.value
  const id = removeId.value
  if (!owner || !id || busy.value) return
  busy.value = true
  error.value = ''
  try {
    await sessions.remove(owner.id, id)
    if (selected.value?.id === id) selected.value = null
    removeId.value = ''
  } catch (reason) {
    showError(reason)
  } finally {
    busy.value = false
  }
}

async function quote(child: Conversation, message: ChatMessage): Promise<void> {
  if (!child.parentId) return
  await chat.loadChatHistory()
  if (!chat.conversations.some((item) => item.id === child.parentId)) {
    error.value = '父会话已不可用。'
    return
  }
  const draft = drafts.get(child.parentId)
  const id = 'child:' + child.id + ':' + message.id
  if (!draft.snapshots.some((item) => item.id === id)) {
    const excerpt = message.content.slice(0, 16000)
    const content =
      '子会话：' +
      child.title +
      '\n\n' +
      excerpt +
      (excerpt.length < message.content.length ? '\n\n（引用已截取前 16,000 字符）' : '')
    const size = new TextEncoder().encode(content).byteLength
    if (
      draft.snapshots.length + draft.attachments.length + draft.images.length >= maxComposerFiles ||
      draft.snapshots.reduce((sum, item) => sum + item.size, 0) + size > maxComposerTotalBytes
    ) {
      error.value = '父会话的引用已达上限。'
      return
    }
    draft.snapshots.push({ id, name: '子会话 · ' + child.title, content, size })
  }
  ui.showPage('chat')
  chat.selectConversation(child.parentId)
  ui.notify('已加入父会话草稿')
}
</script>

<template>
  <section class="child-page">
    <header class="child-header" data-window-drag>
      <button type="button" aria-label="返回对话" @click="ui.showPage('chat')">
        <ArrowLeft :size="16" />
      </button>
      <GitFork :size="16" />
      <h1>子会话</h1>
    </header>
    <p v-if="!parent" class="child-empty">请先打开一个 Agent 会话。</p>
    <template v-else>
      <nav class="child-trail" aria-label="父子会话">
        <button type="button" :title="parent.title" @click="navigate(0)">{{ parent.title }}</button>
        <template v-for="(item, index) in trail" :key="item.id">
          <ChevronRight :size="14" />
          <button type="button" :title="item.title" @click="navigate(index + 1)">
            {{ item.title }}
          </button>
        </template>
      </nav>
      <p v-if="error" class="child-error" role="alert">{{ error }}</p>
      <div class="child-body">
        <aside class="child-list" aria-label="子会话列表">
          <form v-if="(activeParent?.depth ?? 0) < 2" class="child-create" @submit.prevent="create">
            <input
              v-model="title"
              placeholder="子会话名称"
              aria-label="子会话名称"
              maxlength="120"
              required
            />
            <label
              ><input
                v-model="readOnly"
                type="checkbox"
                :disabled="activeParent?.readOnly"
              />只读</label
            >
            <button type="submit" :disabled="busy || !title.trim()">新建</button>
          </form>
          <p v-else class="child-empty">已到可嵌套的最后一级。</p>
          <p v-if="siblings.length === 0 && (activeParent?.depth ?? 0) < 2" class="child-empty">
            暂无子会话
          </p>
          <div v-for="item in siblings" :key="item.id" class="child-row">
            <button
              class="child-item"
              type="button"
              :aria-pressed="selected?.id === item.id"
              @click="open(item)"
            >
              <span>{{ item.title }}</span>
              <small v-if="sessions.turns[item.id]?.running">运行中</small>
              <small v-else-if="item.readOnly">只读</small>
            </button>
            <button
              v-if="(item.depth ?? 0) < 2"
              type="button"
              title="查看下级子会话"
              aria-label="查看下级子会话"
              @click="descend(item)"
            >
              <GitFork :size="14" />
            </button>
          </div>
        </aside>
        <article v-if="selected && turn" class="child-thread">
          <header>
            <h2>{{ selected.title }}</h2>
            <button
              type="button"
              title="删除子会话"
              aria-label="删除子会话"
              :disabled="turn.running"
              @click="removeId = selected.id"
            >
              <Trash2 :size="15" />
            </button>
          </header>
          <div v-if="removeId === selected.id" class="child-confirm">
            <span>删除此子会话的记录？</span>
            <button type="button" @click="removeId = ''">取消</button>
            <button type="button" :disabled="busy" @click="remove">删除</button>
          </div>
          <div ref="messages" class="child-messages" role="log" tabindex="0">
            <p v-if="!turn.messages.length && !turn.running" class="child-empty">
              向这个子会话发送任务。
            </p>
            <div
              v-for="message in turn.messages"
              :key="message.id"
              class="child-message"
              :class="message.role"
            >
              <template v-if="message.role === 'assistant'">
                <MarkdownRenderer :content="message.content" />
                <button
                  type="button"
                  class="child-quote"
                  @click="quote(selected, message).catch(showError)"
                >
                  <Quote :size="14" />引用到父会话
                </button>
              </template>
              <p v-else>{{ message.content }}</p>
            </div>
            <MarkdownRenderer v-if="turn.output" class="child-message" :content="turn.output" />
          </div>
          <p v-if="turn.error" class="child-error" role="alert">{{ turn.error }}</p>
          <p v-else-if="turn.running || turn.feedback" class="child-status" role="status">
            {{ turn.feedback || (turn.activity ? '正在执行 ' + turn.activity : '运行中') }}
          </p>
          <div v-if="turn.approval" class="child-confirm" role="group" aria-label="工具审批">
            <span>{{ turn.approval.subject }}</span>
            <button type="button" @click="sessions.resolve(selected.id, false).catch(showError)">
              拒绝
            </button>
            <button type="button" @click="sessions.resolve(selected.id, true).catch(showError)">
              {{ turn.approval.tool === 'install_extension' ? '确认安装' : '允许一次' }}
            </button>
          </div>
          <form v-if="turn.running" class="child-composer" @submit.prevent="sendInstruction">
            <textarea
              v-model="instruction"
              rows="2"
              maxlength="16000"
              placeholder="为这个回合追加指引"
              aria-label="为这个回合追加指引"
            />
            <div>
              <button type="submit" :disabled="busy || !turn.runId || !instruction.trim()">
                发送指引
              </button>
              <button type="button" @click="sessions.stop(selected.id).catch(showError)">
                <Square :size="13" />停止
              </button>
            </div>
          </form>
          <form v-else class="child-composer" @submit.prevent="sessions.send(selected)">
            <textarea
              v-model="turn.draft"
              rows="2"
              maxlength="32000"
              placeholder="输入子任务或继续这个会话"
              aria-label="输入子任务"
            />
            <div><button type="submit" :disabled="!turn.draft.trim()">运行</button></div>
          </form>
        </article>
        <p v-else class="child-empty">打开一个子会话以运行任务或查看结果。</p>
      </div>
    </template>
  </section>
</template>

<style scoped>
.child-page {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  height: 100%;
  color: var(--ui-text);
}
.child-header,
.child-trail,
.child-thread > header,
.child-confirm {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 14px;
  border-bottom: 1px solid var(--ui-border);
}
.child-header {
  min-height: var(--ui-header-height);
  padding-left: calc(14px + var(--window-content-leading-inset, var(--window-leading-inset, 0px)));
}
.child-header h1,
.child-thread h2 {
  font-size: 14px;
  font-weight: 600;
  margin: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.child-trail {
  flex-shrink: 0;
  overflow: auto;
}
.child-trail button {
  min-width: 0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.child-body {
  display: grid;
  grid-template-columns: minmax(155px, 235px) minmax(0, 1fr);
  flex: 1;
  min-height: 0;
}
.child-list {
  padding: 10px;
  overflow: auto;
  border-right: 1px solid var(--ui-border);
}
.child-create {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
  margin-bottom: 10px;
}
.child-create > input {
  width: 100%;
}
.child-create label {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  margin-right: auto;
  font-size: 12px;
}
.child-row,
.child-thread > header {
  justify-content: space-between;
}
.child-row,
.child-item,
.child-composer > div {
  display: flex;
  gap: 4px;
  min-width: 0;
}
.child-item {
  flex: 1;
  align-items: center;
  text-align: left;
}
.child-item span {
  flex: 1;
  text-overflow: ellipsis;
  overflow: hidden;
  white-space: nowrap;
}
.child-item small {
  font-size: 10px;
  color: var(--ui-muted);
}
.child-item[aria-pressed='true'] {
  border-color: var(--ui-subtle);
  background: var(--ui-hover);
}
.child-thread {
  display: flex;
  min-height: 0;
  min-width: 0;
  flex-direction: column;
}
.child-messages {
  flex: 1;
  overflow: auto;
  padding: 12px;
}
.child-message {
  margin: 0 0 12px;
  overflow-wrap: anywhere;
}
.child-message.user {
  margin-left: auto;
  padding: 8px 12px;
  width: fit-content;
  max-width: 90%;
  border-radius: 9px;
  background: var(--ui-hover);
  white-space: pre-wrap;
}
.child-message p {
  margin: 0;
}
.child-quote {
  margin-top: 4px;
}
.child-status,
.child-empty,
.child-error {
  font-size: 12px;
  color: var(--ui-muted);
  margin: 8px 12px;
}
.child-error {
  color: var(--ui-danger);
  overflow-wrap: anywhere;
}
.child-confirm {
  flex-wrap: wrap;
}
.child-confirm span {
  flex: 1;
  overflow-wrap: anywhere;
}
.child-composer {
  display: grid;
  gap: 7px;
  padding: 10px 12px;
  border-top: 1px solid var(--ui-border);
}
.child-composer > div {
  justify-content: flex-end;
}
input:not([type='checkbox']),
textarea,
button {
  color: inherit;
  font: inherit;
}
input:not([type='checkbox']),
textarea {
  min-width: 0;
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  padding: 6px 8px;
  background: var(--ui-surface);
}
textarea {
  resize: vertical;
  max-height: 30dvh;
}
button {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 5px 7px;
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  background: var(--ui-surface);
  cursor: pointer;
  white-space: nowrap;
}
button:hover:not(:disabled) {
  background: var(--ui-hover);
}
button:disabled {
  opacity: 0.5;
  cursor: default;
}
@media (max-width: 680px) {
  .child-body {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: auto minmax(0, 1fr);
  }
  .child-list {
    max-height: 26dvh;
    border-right: 0;
    border-bottom: 1px solid var(--ui-border);
  }
  .child-create {
    flex-wrap: nowrap;
  }
  .child-create > input {
    flex: 1;
  }
}
</style>
