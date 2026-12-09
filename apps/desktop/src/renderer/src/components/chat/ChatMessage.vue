<script setup lang="ts">
import {
  BookOpen,
  Check,
  FileText,
  Folder,
  GitBranch,
  MessagesSquare,
  Pencil,
  Quote,
  RotateCcw,
  Trash2,
  X
} from '@lucide/vue'
import { computed, ref } from 'vue'
import { contextMessage, parseMessageContext } from '../../lib/composerContext'
import { parseQuotes, quoteSourceLabel, withQuotes } from '../../lib/quotedSelection'
import { useDialogFocus } from '../../lib/useDialogFocus'
import type { AgentRun, ChatMessage } from '../../stores/chat'
import { useChatStore } from '../../stores/chat'
import {
  buildTurnBlocks,
  countSteps,
  groupTurnItems,
  splitTurn,
  type ThoughtTiming
} from '../../lib/agentTurn'
import AgentTurn from './AgentTurn.vue'
import DotGridLoader from './DotGridLoader.vue'
import RunInputComposer from './RunInputComposer.vue'
import { formatRagCitationLocation } from '../../stores/rag'
import CopyButton from './CopyButton.vue'
import ChatAttachmentImage from './ChatAttachmentImage.vue'
import MarkdownRenderer from './MarkdownRenderer.vue'
import type { VaultAttribution } from '../../lib/vault'
import { useInterfaceStore } from '../../stores/interface'
import { useVaultStore } from '../../stores/vault'

const props = defineProps<{
  message: ChatMessage
  conversationId: string
  canRetry: boolean
  canEdit: boolean
  canDelete: boolean
  canBranch: boolean
  run?: AgentRun | null
  live?: boolean
  waitingForReply?: boolean
  thoughtTimings?: readonly ThoughtTiming[]
}>()

const vault = useVaultStore()
const ui = useInterfaceStore()

function openVaultSource(source: VaultAttribution): void {
  if (!vault.summary?.enabled || vault.summary.vaultId !== source.vaultId) return
  ui.explorerTab = 'vault'
  ui.explorerOpen = true
  void vault.openNote('chat:' + props.conversationId, source.path)
}

const emit = defineEmits<{
  delete: [messageId: string]
  edit: [messageId: string, content: string]
  retry: [messageId: string]
  branch: [messageId: string]
  changes: []
}>()

// 助手回复按发生顺序拆成过程与最后一段正文，过程交给 AgentTurn 展示。
const turn = computed(() => {
  if (props.message.role !== 'assistant') return null
  const items = groupTurnItems(
    buildTurnBlocks(
      props.message.thinking ?? '',
      props.message.content,
      props.run?.steps ?? [],
      props.thoughtTimings
    )
  )
  const { process, final } = splitTurn(items)
  if (!process.length && !props.live) return null
  return { process, final, steps: countSteps(items) }
})

const messageContext = computed(() =>
  props.message.role === 'user'
    ? parseMessageContext(props.message.content)
    : { text: props.message.content, snapshots: [], tools: [] }
)
// 用户消息正文前的选中文字引用，显示为引用卡片。
const quoted = computed(() =>
  props.message.role === 'user'
    ? parseQuotes(messageContext.value.text)
    : { conversations: [], quotes: [], text: messageContext.value.text }
)
const quoteLabel = computed(() => (props.message.role === 'user' ? '你的消息' : 'Agent 回复'))
const copyText = computed(() =>
  [
    ...quoted.value.quotes.map((item) => `> ${item.text.replace(/\n/g, '\n> ')}`),
    quoted.value.text,
    ...messageContext.value.snapshots.map((item) => `${item.name}\n${item.content}`),
    ...messageContext.value.tools.map((item) => `MCP: ${item.serverName} / ${item.name}`)
  ]
    .filter(Boolean)
    .join('\n\n')
)
const isDeleteDialogOpen = ref(false)
const isEditing = ref(false)
const editDraft = ref('')
const deleteDialogRef = ref<HTMLElement | null>(null)
useDialogFocus(deleteDialogRef, isDeleteDialogOpen, closeDeleteDialog)

// 打开删除确认弹窗，避免误删消息。
function openDeleteDialog(): void {
  if (!props.canDelete) {
    return
  }

  isDeleteDialogOpen.value = true
}

// 关闭删除确认弹窗。
function closeDeleteDialog(): void {
  isDeleteDialogOpen.value = false
}

// 确认后通知上层删除这条消息，真正的数据更新放在 Store 中完成。
function confirmDelete(): void {
  emit('delete', props.message.id)
  closeDeleteDialog()
}

// 进入原地编辑状态，并用当前消息内容初始化草稿。
function startEdit(): void {
  if (!props.canEdit) {
    return
  }

  editDraft.value = quoted.value.text
  isEditing.value = true
}

// 取消编辑，恢复普通消息展示。
function cancelEdit(): void {
  editDraft.value = ''
  isEditing.value = false
}

// 提交编辑后的用户消息，由上层负责截断后续上下文并重发。
function submitEdit(): void {
  const content = editDraft.value.trim()

  if (!content || !props.canEdit) {
    return
  }

  emit(
    'edit',
    props.message.id,
    contextMessage(
      withQuotes(
        content,
        quoted.value.quotes.map((item, index) => ({ ...item, id: String(index) })),
        quoted.value.conversations
      ),
      messageContext.value.snapshots,
      messageContext.value.tools
    )
  )
  cancelEdit()
}

// 通知上层重新生成最后一条助手回复。
function handleRetry(): void {
  emit('retry', props.message.id)
}

// 通知上层从这条消息复制上下文创建新会话。
// 打开消息里引用的会话；会话已删除时给出提示。
function openReferencedConversation(id: string): void {
  const chat = useChatStore()
  if (!chat.conversations.some((item) => item.id === id)) {
    ui.notify('引用的会话已不存在。', 'error')
    return
  }
  chat.selectConversation(id)
}

function handleBranch(): void {
  if (!props.canBranch) {
    return
  }

  emit('branch', props.message.id)
}

// 在消息附件中使用紧凑格式展示文件大小。
function formatFileSize(size: number): string {
  return size < 1024 ? `${size} B` : `${(size / 1024).toFixed(1)} KB`
}

function formatMessageTime(value: number): string {
  const date = new Date(value)
  const pad = (part: number): string => String(part).padStart(2, '0')
  return `${pad(date.getMonth() + 1)}/${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

function getRoleLabel(role: ChatMessage['role']): string {
  if (role === 'assistant') {
    return 'Uikana'
  }

  return role === 'user' ? '你' : '系统'
}
</script>

<template>
  <article class="message" :class="[message.role, { empty: !message.content.trim() }]">
    <div class="message-role">
      {{ getRoleLabel(message.role) }}
    </div>

    <DotGridLoader v-if="waitingForReply" />
    <AgentTurn
      v-else-if="turn"
      :run="run"
      :process="turn.process"
      :steps="turn.steps"
      :live="!!live"
      @changes="emit('changes')"
    />

    <form v-if="isEditing" class="edit-form" @submit.prevent="submitEdit">
      <textarea v-model="editDraft" aria-label="编辑用户消息" />

      <div class="edit-actions">
        <button class="edit-button ghost" type="button" @click="cancelEdit">
          <X :size="14" />
          取消
        </button>
        <button class="edit-button primary" type="submit" :disabled="!editDraft.trim() || !canEdit">
          <Check :size="14" />
          发送
        </button>
      </div>
    </form>

    <template v-else-if="turn">
      <div
        v-if="turn.final"
        class="quote-region"
        data-quote-source="message"
        :data-quote-label="quoteLabel"
      >
        <MarkdownRenderer :content="turn.final" />
      </div>
    </template>
    <template v-else>
      <div v-if="quoted.conversations.length" class="message-references">
        <button
          v-for="item in quoted.conversations"
          :key="item.id"
          type="button"
          class="message-reference conversation-reference"
          :title="`打开引用的会话：${item.title}`"
          @click="openReferencedConversation(item.id)"
        >
          <MessagesSquare :size="12" />{{ item.title }}
        </button>
      </div>
      <blockquote
        v-for="(item, index) in quoted.quotes"
        :key="index"
        class="message-quote"
        :title="item.text"
      >
        <span class="message-quote-source"><Quote :size="12" />{{ quoteSourceLabel(item) }}</span>
        <span class="message-quote-text">{{ item.text }}</span>
      </blockquote>
      <div
        v-if="quoted.text"
        class="quote-region"
        data-quote-source="message"
        :data-quote-label="quoteLabel"
      >
        <MarkdownRenderer :content="quoted.text" />
      </div>
    </template>
    <p
      v-if="
        !turn &&
        !isEditing &&
        !quoted.text &&
        !quoted.quotes.length &&
        !quoted.conversations.length &&
        !waitingForReply &&
        message.role === 'assistant' &&
        !messageContext.snapshots.length &&
        !messageContext.tools.length
      "
      class="message-placeholder"
    >
      思考中…
    </p>
    <RunInputComposer v-if="run?.status === 'running'" :run-id="run.id" />
    <div v-if="messageContext.tools.length" class="message-references">
      <span
        v-for="tool in messageContext.tools"
        :key="`${tool.serverName}:${tool.name}`"
        class="message-reference"
        :title="tool.serverName"
        ># {{ tool.name }}</span
      >
    </div>
    <details v-for="file in messageContext.snapshots" :key="file.name" class="snapshot-detail">
      <summary><FileText :size="14" />{{ file.name }}<small>文本快照</small></summary>
      <pre>{{ file.content }}</pre>
    </details>

    <div v-if="message.imageAttachmentIds?.length" class="message-images" aria-label="图片附件">
      <ChatAttachmentImage
        v-for="(id, index) in message.imageAttachmentIds"
        :id="id"
        :key="id"
        :conversation-id="conversationId"
        :name="`图片附件 ${index + 1}`"
      />
    </div>
    <div v-if="message.attachments?.length" class="message-attachments" aria-label="上下文文件">
      <template v-for="(attachment, index) in message.attachments" :key="attachment.id ?? index">
        <details v-if="typeof attachment.content === 'string'" class="snapshot-detail">
          <summary>
            <FileText :size="14" />{{ attachment.name
            }}<small>{{ formatFileSize(attachment.size) }}</small>
          </summary>
          <pre>{{ attachment.content }}</pre>
        </details>
        <div v-else class="message-attachment" :title="attachment.name">
          <FileText :size="15" /><span>{{ attachment.name }}</span
          ><small>{{ formatFileSize(attachment.size) }}</small>
        </div>
      </template>
    </div>

    <div
      v-if="message.workspaceReferences?.length"
      class="message-references"
      aria-label="工作区引用"
    >
      <span
        v-for="reference in message.workspaceReferences"
        :key="`${message.id}-${reference.kind}-${reference.path}`"
        class="message-reference"
        :title="reference.path"
      >
        <Folder v-if="reference.kind === 'directory'" :size="14" />
        <FileText v-else :size="14" />
        @{{ reference.path }}
      </span>
    </div>

    <details
      v-if="message.ragCitations?.length"
      class="message-citations"
      :aria-label="`知识引用，共 ${message.ragCitations.length} 项`"
    >
      <summary>
        <BookOpen :size="14" />
        知识引用 · {{ message.ragCitations.length }}
      </summary>
      <div class="citation-list">
        <article
          v-for="citation in message.ragCitations"
          :key="citation.citationId"
          class="citation-item"
          :aria-label="`${citation.displayName}，${citation.sourceScope === 'workspace' ? '工作区来源' : '全局来源'}`"
        >
          <header>
            <strong :title="citation.displayName">{{ citation.displayName }}</strong>
            <span>{{ citation.sourceScope === 'workspace' ? '工作区' : '全局' }}</span>
          </header>
          <small
            v-if="formatRagCitationLocation(citation)"
            :title="formatRagCitationLocation(citation)"
            :aria-label="formatRagCitationLocation(citation)"
          >
            {{ formatRagCitationLocation(citation) }}
          </small>
          <p v-if="citation.excerpt">{{ citation.excerpt }}</p>
        </article>
      </div>
    </details>

    <div
      v-if="!isEditing && message.vaultAttributions?.length"
      class="vault-sources"
      aria-label="笔记引用"
    >
      <button
        v-for="entry in message.vaultAttributions"
        :key="entry.vaultId + ':' + entry.path"
        type="button"
        :title="entry.displayName + ' · ' + entry.path"
        :disabled="!vault.summary?.enabled || vault.summary.vaultId !== entry.vaultId"
        @click="openVaultSource(entry)"
      >
        <BookOpen :size="13" />{{ entry.path }}
      </button>
    </div>
    <div v-if="!isEditing" class="message-actions" aria-label="消息操作">
      <time
        v-if="message.role === 'user' && message.createdAt"
        class="message-time"
        :datetime="new Date(message.createdAt).toISOString()"
        >{{ formatMessageTime(message.createdAt) }}</time
      >
      <CopyButton :content="copyText" />

      <button
        v-if="canBranch"
        class="message-action"
        type="button"
        aria-label="从这里分支"
        title="从这里分支"
        @click="handleBranch"
      >
        <GitBranch :size="14" />
      </button>

      <button
        v-if="canEdit"
        class="message-action"
        type="button"
        aria-label="编辑后重发"
        @click="startEdit"
      >
        <Pencil :size="14" />
      </button>

      <button
        v-if="canRetry"
        class="message-action"
        type="button"
        aria-label="重新生成"
        @click="handleRetry"
      >
        <RotateCcw :size="14" />
      </button>

      <button
        class="message-action danger"
        type="button"
        aria-label="删除消息"
        :disabled="!canDelete"
        @click="openDeleteDialog"
      >
        <Trash2 :size="14" />
      </button>
    </div>

    <Teleport to="body">
      <div
        v-if="isDeleteDialogOpen"
        class="delete-dialog-backdrop"
        role="presentation"
        @click.self="closeDeleteDialog"
      >
        <section
          ref="deleteDialogRef"
          class="delete-dialog"
          role="dialog"
          aria-modal="true"
          aria-labelledby="delete-dialog-title"
        >
          <h2 id="delete-dialog-title">删除这条消息？</h2>
          <p>删除后会立即同步到本地聊天记录。</p>

          <div class="delete-dialog-actions">
            <button class="dialog-button ghost" type="button" @click="closeDeleteDialog">
              取消
            </button>
            <button class="dialog-button danger" type="button" @click="confirmDelete">
              确认删除
            </button>
          </div>
        </section>
      </div>
    </Teleport>
  </article>
</template>

<style scoped>
.input-receipt {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  color: var(--ui-muted);
  font-size: 12px;
}
.input-receipt button {
  font: inherit;
  color: var(--ui-text);
  border: 1px solid var(--ui-border);
  border-radius: 5px;
  padding: 3px 7px;
  background: transparent;
  cursor: pointer;
}
.input-receipt button:disabled {
  opacity: 0.55;
  cursor: default;
}
.quote-region {
  display: contents;
}
.message-quote {
  display: flex;
  flex-direction: column;
  gap: 3px;
  margin: 0 0 8px;
  padding: 6px 10px;
  border-left: 3px solid rgba(var(--ui-accent-rgb), 0.55);
  border-radius: 4px;
  background: rgba(var(--ui-accent-rgb), 0.06);
  font-size: 12px;
}
.message-quote-source {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--ui-muted);
  font-size: 11px;
}
.message-quote-text {
  display: -webkit-box;
  overflow: hidden;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 4;
  line-clamp: 4;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.snapshot-detail {
  border: 1px solid currentColor;
  border-color: color-mix(in srgb, currentColor 18%, transparent);
  border-radius: 8px;
  margin-top: 9px;
  font-size: 12px;
}
.snapshot-detail summary {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 8px 10px;
  cursor: pointer;
}
.snapshot-detail summary small {
  font-size: 10px;
  opacity: 0.65;
  margin-left: auto;
}
.snapshot-detail pre {
  max-height: 240px;
  overflow: auto;
  padding: 10px;
  margin: 0;
  border-top: 1px solid color-mix(in srgb, currentColor 18%, transparent);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-size: 11px;
}

@media (hover: hover) and (pointer: fine) {
  .message .message-actions {
    opacity: 0;
  }
  .message:hover .message-actions,
  .message:focus-within .message-actions {
    opacity: 1;
  }
}

.message {
  box-sizing: border-box;
  width: fit-content;
  max-width: min(760px, 100%);
  border: 1px solid rgba(var(--ui-text-rgb), 0.06);
  border-radius: 10px;
  background: var(--ui-surface);
  color: var(--ui-text);
  overflow-wrap: anywhere;
  padding: 14px 16px 10px;
  position: relative;
}

.message.user {
  align-self: flex-end;
  border-color: rgba(var(--ui-accent-rgb), 0.28);
  background: rgba(var(--ui-accent-rgb), 0.12);
}

.message-actions {
  display: inline-flex;
  min-height: 30px;
  align-items: center;
  gap: 12px;
  margin-top: 10px;
  color: var(--ui-subtle);
  opacity: 0.68;
  transition:
    color 140ms ease,
    opacity 140ms ease;
}

.message:hover .message-actions,
.message:focus-within .message-actions {
  opacity: 1;
}

.message-action {
  display: grid;
  width: 24px;
  height: 28px;
  place-items: center;
  border: 0;
  background: transparent;
  color: currentColor;
  cursor: pointer;
  padding: 0;
  transition: color 140ms ease;
}

.message-action:disabled {
  cursor: not-allowed;
  opacity: 0.36;
}

.message-action:hover {
  color: var(--ui-accent);
}

.message-action.danger {
  color: currentColor;
}

.message-action.danger:hover {
  color: var(--ui-danger);
}

.message-role {
  margin-bottom: 6px;
  color: var(--ui-subtle);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0;
}

.message-placeholder {
  margin: 0;
  line-height: 1.65;
  white-space: pre-wrap;
}

.message.empty .message-placeholder {
  color: var(--ui-subtle);
  font-style: italic;
}

.message-images {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-block: 8px;
}
.message-images :deep(img) {
  max-width: min(240px, 100%);
  max-height: 180px;
  border-radius: 8px;
}
.message-attachments {
  display: flex;
  min-width: 0;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 10px;
}

.message-attachment {
  display: inline-grid;
  max-width: min(320px, 100%);
  min-width: 0;
  min-height: 32px;
  grid-template-columns: 18px minmax(0, 1fr) auto;
  align-items: center;
  gap: 7px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.24);
  border-radius: 8px;
  background: rgba(var(--ui-text-rgb), 0.34);
  color: var(--ui-text);
  padding: 0 9px;
}

.message-attachment svg {
  color: var(--ui-accent);
}

.message-attachment span {
  overflow: hidden;
  font-size: 12px;
  font-weight: 750;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.message-attachment small {
  color: var(--ui-subtle);
  font-size: 10px;
  white-space: nowrap;
}

.message-references {
  display: flex;
  min-width: 0;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 9px;
}

.conversation-reference {
  margin: 0 0 8px;
  cursor: pointer;
  font: inherit;
  font-size: 12px;
}
.message-reference {
  display: inline-flex;
  max-width: min(360px, 100%);
  min-width: 0;
  min-height: 28px;
  align-items: center;
  gap: 6px;
  overflow: hidden;
  border: 1px solid rgba(var(--ui-info-rgb), 0.3);
  border-radius: 7px;
  background: rgba(var(--ui-info-rgb), 0.08);
  color: var(--ui-info);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
  padding: 0 8px;
}

.message-reference svg {
  flex: 0 0 auto;
}

.vault-sources {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}
.vault-sources button {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 8px;
  max-width: 100%;
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  background: transparent;
  color: inherit;
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}
.vault-sources button:disabled {
  opacity: 0.6;
  cursor: default;
}
.message-citations {
  max-width: 100%;
  margin-top: 10px;
  border-top: 1px solid rgba(var(--ui-info-rgb), 0.2);
  padding-top: 8px;
}

.message-citations summary {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--ui-info);
  cursor: pointer;
  font-size: 11px;
  font-weight: 750;
  list-style: none;
}

.message-citations summary::-webkit-details-marker {
  display: none;
}

.citation-list {
  display: grid;
  gap: 8px;
  margin-top: 9px;
}

.citation-item {
  display: grid;
  min-width: 0;
  gap: 5px;
  border-left: 2px solid rgba(var(--ui-info-rgb), 0.42);
  background: rgba(var(--ui-info-rgb), 0.06);
  padding: 7px 9px;
}

.citation-item header {
  display: flex;
  min-width: 0;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.citation-item strong {
  overflow: hidden;
  color: var(--ui-text);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.citation-item header span,
.citation-item small {
  color: var(--ui-info);
  font-size: 10px;
}

.citation-item small {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.citation-item header span {
  flex: 0 0 auto;
}

.citation-item p {
  margin: 0;
  color: var(--ui-muted);
  font-size: 11px;
  line-height: 1.55;
  white-space: pre-wrap;
}

.edit-form {
  display: grid;
  gap: 10px;
  min-width: min(520px, 72vw);
}

.edit-form textarea {
  box-sizing: border-box;
  width: 100%;
  min-height: 92px;
  resize: vertical;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.24);
  border-radius: 10px;
  background: var(--ui-surface);
  color: var(--ui-text);
  font: inherit;
  line-height: 1.6;
  outline: none;
  padding: 10px 12px;
}

.edit-form textarea:focus {
  border-color: rgba(var(--ui-accent-rgb), 0.58);
  box-shadow: 0 0 0 3px rgba(var(--ui-accent-rgb), 0.1);
}

.edit-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.plan-confirm-card {
  display: grid;
  gap: 12px;
  margin-top: 14px;
  border: 1px solid rgba(var(--ui-info-rgb), 0.24);
  border-radius: 12px;
  background: rgba(var(--ui-info-rgb), 0.08);
  padding: 12px;
}

.plan-confirm-card strong {
  display: block;
  color: var(--ui-info);
  font-size: 13px;
}

.plan-confirm-card small {
  display: block;
  margin-top: 4px;
  color: var(--ui-muted);
  font-size: 12px;
  line-height: 1.5;
}

.plan-confirm-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.edit-button {
  display: inline-flex;
  min-height: 34px;
  align-items: center;
  gap: 6px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.2);
  border-radius: 8px;
  background: rgba(var(--ui-text-rgb), 0.04);
  color: var(--ui-text);
  cursor: pointer;
  font-size: 13px;
  font-weight: 800;
  padding: 0 12px;
  transition:
    border-color 140ms ease,
    background 140ms ease,
    color 140ms ease,
    opacity 140ms ease;
}

.edit-button:hover:not(:disabled) {
  border-color: rgba(var(--ui-accent-rgb), 0.44);
  background: rgba(var(--ui-accent-rgb), 0.12);
  color: var(--ui-text);
}

.edit-button.primary {
  border-color: rgba(var(--ui-accent-rgb), 0.52);
  background: rgba(var(--ui-accent-rgb), 0.18);
  color: var(--ui-accent);
}

.edit-button:disabled {
  cursor: not-allowed;
  opacity: 0.42;
}

.delete-dialog-backdrop {
  position: fixed;
  inset: 0;
  z-index: 80;
  display: grid;
  place-items: center;
  background: rgba(0, 0, 0, 0.58);
  padding: 20px;
}

.delete-dialog {
  box-sizing: border-box;
  width: min(360px, 100%);
  border: 1px solid rgba(var(--ui-accent-rgb), 0.24);
  border-radius: 12px;
  background:
    linear-gradient(180deg, rgba(var(--ui-accent-rgb), 0.08), transparent 96px), var(--ui-bg);
  box-shadow: 0 24px 70px rgba(0, 0, 0, 0.42);
  color: var(--ui-text);
  padding: 18px;
}

.delete-dialog h2 {
  margin: 0;
  font-size: 16px;
  font-weight: 800;
}

.delete-dialog p {
  margin: 10px 0 0;
  color: var(--ui-muted);
  font-size: 13px;
  line-height: 1.6;
}

.delete-dialog-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 18px;
}

.dialog-button {
  min-height: 36px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.2);
  border-radius: 8px;
  background: rgba(var(--ui-text-rgb), 0.04);
  color: var(--ui-text);
  cursor: pointer;
  font-size: 13px;
  font-weight: 800;
  padding: 0 14px;
  transition:
    border-color 140ms ease,
    background 140ms ease,
    color 140ms ease;
}

.dialog-button:hover {
  border-color: rgba(var(--ui-accent-rgb), 0.44);
  background: rgba(var(--ui-accent-rgb), 0.12);
  color: var(--ui-text);
}

.dialog-button.danger {
  border-color: rgba(var(--ui-danger-rgb), 0.52);
  background: rgba(var(--ui-danger-rgb), 0.14);
  color: var(--ui-danger);
}

.dialog-button.danger:hover {
  border-color: rgba(var(--ui-danger-rgb), 0.78);
  background: rgba(var(--ui-danger-rgb), 0.22);
}

@media (max-width: 640px) {
  .message {
    max-width: 100%;
  }

  .message-actions {
    opacity: 1;
  }
}

.message {
  width: 100%;
  max-width: 880px;
  margin-inline: auto;
  border: 0;
  border-radius: 0;
  padding: 14px 8px;
  background: transparent;
  align-self: stretch;
}
.message.user {
  max-width: 880px;
  width: 100%;
  border: 0;
  border-radius: 12px;
  padding: 18px 20px;
  background: var(--ui-accent-soft);
  color: var(--ui-text);
}
.message-role {
  text-transform: none;
  font-size: 12px;
  color: var(--ui-muted);
  margin-bottom: 9px;
}
.message-actions {
  gap: 14px;
}

.message {
  max-width: 900px;
  padding: 10px 4px;
}
.message.user {
  width: fit-content;
  max-width: min(80%, 720px);
  margin-left: auto;
  margin-right: 0;
  align-self: flex-end;
  padding: 11px 14px;
  border-radius: 7px;
  background: var(--ui-user-bg);
  color: var(--ui-user-text);
}
.message.user .message-role {
  display: none;
}
.message.user :deep(.markdown-body),
.message.user :deep(p),
.message.user .message-actions {
  color: var(--ui-user-text);
}
.message.user .message-actions {
  margin-top: 8px;
  opacity: 0.55;
}
.message.assistant {
  background: transparent;
}

.message.user {
  padding: 0;
  border-radius: 0;
  background: transparent;
  color: var(--ui-text);
}
.message.user :deep(.markdown-body) {
  width: fit-content;
  margin-left: auto;
  border-radius: 6px;
  padding: 11px 14px;
  background: var(--ui-user-bg);
  color: var(--ui-user-text);
}
.message.user :deep(.markdown-body p) {
  color: var(--ui-user-text);
}
/* 气泡底色与页面相反，使用页面文字色的元素改为跟随气泡文字色。 */
.message.user :deep(.markdown-body :is(h1, h2, h3, h4, a, blockquote, th, td, code:not(pre code))) {
  color: inherit;
}
.message.user :deep(.markdown-body :is(a, hr, blockquote)) {
  border-color: color-mix(in srgb, currentColor 40%, transparent);
  text-decoration-color: currentColor;
}
.message.user :deep(.markdown-body :is(blockquote, th, code:not(pre code))) {
  background: color-mix(in srgb, currentColor 8%, transparent);
}
.message.user :deep(.markdown-body code.file-ref:is(:hover, :focus-visible)) {
  background: color-mix(in srgb, currentColor 16%, transparent);
}
.message.user .message-actions {
  justify-content: flex-end;
  color: var(--ui-muted);
  margin-top: 7px;
  opacity: 0.7;
}

/* 助手正文不显示角色名，用户消息下方保留时间与复制，其余操作悬停显示。 */
.message.assistant > .message-role {
  display: none;
}
.message.assistant :deep(.markdown-body) {
  font-size: 15px;
  line-height: 25px;
  color: rgba(var(--ui-text-rgb), 0.9);
}
.message.user :deep(.markdown-body) {
  padding: 10px 16px;
  font-size: 15px;
  line-height: 24px;
}
.message.user .message-actions {
  gap: 10px;
  margin-top: 8px;
  opacity: 1;
  color: rgba(var(--ui-text-rgb), 0.45);
}
.message-time {
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  color: rgba(var(--ui-text-rgb), 0.45);
}
.message.user .message-action {
  opacity: 0;
  transition: opacity 0.15s ease;
}
.message.user:hover .message-action,
.message.user:focus-within .message-action,
.message.user .copy-action {
  opacity: 1;
}
/* 隐藏的操作排在前面，时间与复制始终贴住气泡右缘。 */
.message.user .message-time {
  order: 98;
}
.message.user .copy-action {
  order: 99;
}
</style>
