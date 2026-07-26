<script setup lang="ts">
import {
  BookOpen,
  Check,
  FileText,
  Folder,
  GitBranch,
  Pencil,
  RotateCcw,
  Trash2,
  X
} from '@lucide/vue'
import { ref } from 'vue'
import type { ChatMessage } from '../../stores/chat'
import { formatRagCitationLocation } from '../../stores/rag'
import CopyButton from './CopyButton.vue'
import MarkdownRenderer from './MarkdownRenderer.vue'

const props = defineProps<{
  message: ChatMessage
  canRetry: boolean
  canEdit: boolean
  canDelete: boolean
  canBranch: boolean
}>()

const emit = defineEmits<{
  delete: [messageId: string]
  edit: [messageId: string, content: string]
  retry: [messageId: string]
  branch: [messageId: string]
  executePlan: [messageId: string]
  revisePlan: [messageId: string]
  dismissPlan: [messageId: string]
}>()

const isDeleteDialogOpen = ref(false)
const isEditing = ref(false)
const editDraft = ref('')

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

  editDraft.value = props.message.content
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

  emit('edit', props.message.id, content)
  cancelEdit()
}

// 通知上层重新生成最后一条助手回复。
function handleRetry(): void {
  emit('retry', props.message.id)
}

// 通知上层从这条消息复制上下文创建新会话。
function handleBranch(): void {
  if (!props.canBranch) {
    return
  }

  emit('branch', props.message.id)
}

function executePlan(): void {
  emit('executePlan', props.message.id)
}

function revisePlan(): void {
  emit('revisePlan', props.message.id)
}

function dismissPlan(): void {
  emit('dismissPlan', props.message.id)
}

// 在消息附件中使用紧凑格式展示文件大小。
function formatFileSize(size: number): string {
  return size < 1024 ? `${size} B` : `${(size / 1024).toFixed(1)} KB`
}

function getRoleLabel(role: ChatMessage['role']): string {
  if (role === 'assistant') {
    return 'Uikana'
  }

  return role.toUpperCase()
}
</script>

<template>
  <article class="message" :class="[message.role, { empty: !message.content.trim() }]">
    <div class="message-role">
      {{ getRoleLabel(message.role) }}
    </div>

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

    <MarkdownRenderer v-else-if="message.content" :content="message.content" />
    <p v-else class="message-placeholder">Thinking...</p>

    <details
      v-if="message.thinking"
      class="message-thinking"
      :open="!message.content.trim()"
      aria-label="思考过程"
    >
      <summary>
        <span class="thinking-dot" aria-hidden="true" />
        Thinking
      </summary>
      <MarkdownRenderer :content="message.thinking" />
    </details>

    <div v-if="message.planStatus === 'pending'" class="plan-confirm-card">
      <div>
        <strong>计划已生成</strong>
        <small>确认前 Uikana 不会执行写文件、命令、提交或发布等副作用操作。</small>
      </div>
      <div class="plan-confirm-actions">
        <button type="button" class="edit-button primary" @click="executePlan">
          <Check :size="14" />
          开始执行
        </button>
        <button type="button" class="edit-button ghost" @click="revisePlan">
          <Pencil :size="14" />
          修改计划
        </button>
        <button type="button" class="edit-button ghost" @click="dismissPlan">
          <X :size="14" />
          退出计划
        </button>
      </div>
    </div>

    <div v-if="message.attachments?.length" class="message-attachments" aria-label="上下文文件">
      <div
        v-for="attachment in message.attachments"
        :key="`${message.id}-${attachment.name}`"
        class="message-attachment"
        :title="attachment.name"
      >
        <FileText :size="15" />
        <span>{{ attachment.name }}</span>
        <small>{{ formatFileSize(attachment.size) }}</small>
      </div>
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

    <div v-if="!isEditing" class="message-actions" aria-label="消息操作">
      <CopyButton :content="message.content" />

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
.message {
  box-sizing: border-box;
  width: fit-content;
  max-width: min(760px, 100%);
  border: 1px solid rgba(255, 255, 255, 0.06);
  border-radius: 10px;
  background: #1d2028;
  color: #ebe4d6;
  overflow-wrap: anywhere;
  padding: 14px 16px 10px;
  position: relative;
}

.message.user {
  align-self: flex-end;
  border-color: rgba(187, 153, 85, 0.28);
  background: rgba(187, 153, 85, 0.12);
}

.message-actions {
  display: inline-flex;
  min-height: 30px;
  align-items: center;
  gap: 12px;
  margin-top: 10px;
  color: #8b887f;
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
  color: #bb9955;
}

.message-action.danger {
  color: currentColor;
}

.message-action.danger:hover {
  color: #e67665;
}

.message-role {
  margin-bottom: 6px;
  color: #9d9483;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0;
}

.message-placeholder {
  margin: 0;
  line-height: 1.65;
  white-space: pre-wrap;
}

.message-thinking {
  margin-top: 10px;
  border-top: 1px solid rgba(139, 136, 127, 0.2);
  color: #a9a39a;
  padding-top: 8px;
}

.message-thinking summary {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  color: #b8b0a0;
  cursor: pointer;
  font-size: 11px;
  font-weight: 700;
  list-style: none;
}

.message-thinking summary::-webkit-details-marker {
  display: none;
}

.thinking-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #bb9955;
  box-shadow: 0 0 0 3px rgba(187, 153, 85, 0.12);
}

.message-thinking :deep(.markdown-body) {
  margin-top: 8px;
  color: #aaa49b;
  font-size: 12px;
}

.message.empty .message-placeholder {
  color: #9d9483;
  font-style: italic;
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
  border: 1px solid rgba(187, 153, 85, 0.24);
  border-radius: 8px;
  background: rgba(17, 19, 24, 0.34);
  color: #d8d0c2;
  padding: 0 9px;
}

.message-attachment svg {
  color: #bb9955;
}

.message-attachment span {
  overflow: hidden;
  font-size: 12px;
  font-weight: 750;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.message-attachment small {
  color: #9d9483;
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

.message-reference {
  display: inline-flex;
  max-width: min(360px, 100%);
  min-width: 0;
  min-height: 28px;
  align-items: center;
  gap: 6px;
  overflow: hidden;
  border: 1px solid rgba(112, 159, 184, 0.3);
  border-radius: 7px;
  background: rgba(112, 159, 184, 0.08);
  color: #b8d2df;
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
  padding: 0 8px;
}

.message-reference svg {
  flex: 0 0 auto;
}

.message-citations {
  max-width: 100%;
  margin-top: 10px;
  border-top: 1px solid rgba(112, 159, 184, 0.2);
  padding-top: 8px;
}

.message-citations summary {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: #b8d2df;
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
  border-left: 2px solid rgba(112, 159, 184, 0.42);
  background: rgba(112, 159, 184, 0.06);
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
  color: #d8e2e5;
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.citation-item header span,
.citation-item small {
  color: #8fa7b2;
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
  color: #c7c5bd;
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
  border: 1px solid rgba(187, 153, 85, 0.24);
  border-radius: 10px;
  background: rgba(17, 19, 24, 0.72);
  color: #f5efe2;
  font: inherit;
  line-height: 1.6;
  outline: none;
  padding: 10px 12px;
}

.edit-form textarea:focus {
  border-color: rgba(187, 153, 85, 0.58);
  box-shadow: 0 0 0 3px rgba(187, 153, 85, 0.1);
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
  border: 1px solid rgba(103, 152, 255, 0.24);
  border-radius: 12px;
  background: rgba(103, 152, 255, 0.08);
  padding: 12px;
}

.plan-confirm-card strong {
  display: block;
  color: #dce7ff;
  font-size: 13px;
}

.plan-confirm-card small {
  display: block;
  margin-top: 4px;
  color: #aeb8cb;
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
  border: 1px solid rgba(187, 153, 85, 0.2);
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.04);
  color: #e7dece;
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
  border-color: rgba(187, 153, 85, 0.44);
  background: rgba(187, 153, 85, 0.12);
  color: #f5efe2;
}

.edit-button.primary {
  border-color: rgba(187, 153, 85, 0.52);
  background: rgba(187, 153, 85, 0.18);
  color: #f0d9a6;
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
  border: 1px solid rgba(187, 153, 85, 0.24);
  border-radius: 12px;
  background: linear-gradient(180deg, rgba(187, 153, 85, 0.08), transparent 96px), #17191f;
  box-shadow: 0 24px 70px rgba(0, 0, 0, 0.42);
  color: #f5efe2;
  padding: 18px;
}

.delete-dialog h2 {
  margin: 0;
  font-size: 16px;
  font-weight: 800;
}

.delete-dialog p {
  margin: 10px 0 0;
  color: #a79e90;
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
  border: 1px solid rgba(187, 153, 85, 0.2);
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.04);
  color: #e7dece;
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
  border-color: rgba(187, 153, 85, 0.44);
  background: rgba(187, 153, 85, 0.12);
  color: #f5efe2;
}

.dialog-button.danger {
  border-color: rgba(230, 118, 101, 0.52);
  background: rgba(230, 118, 101, 0.14);
  color: #ff9b8d;
}

.dialog-button.danger:hover {
  border-color: rgba(230, 118, 101, 0.78);
  background: rgba(230, 118, 101, 0.22);
}

@media (max-width: 640px) {
  .message {
    max-width: 100%;
  }

  .message-actions {
    opacity: 1;
  }
}
</style>
