<script setup lang="ts">
import {
  Check,
  ChevronDown,
  FolderOpen,
  GitFork,
  LoaderCircle,
  Pencil,
  RefreshCcw,
  ShieldAlert,
  Terminal,
  X
} from '@lucide/vue'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import ArchivedConversationLink from './ArchivedConversationLink.vue'
import { useChatStore } from '../../stores/chat'
import { useInterfaceStore } from '../../stores/interface'
import type { WorkspaceAccessStatus } from '../../stores/chat'

const ui = useInterfaceStore()
const chatStore = useChatStore()

const {
  activeConversation,
  activeWorkspace,
  folders,
  isCheckingWorkspaceAccess,
  isChangingFolderWorkspace,
  isGenerating,
  hasPendingAgentRun,
  isSelectingWorkspace,
  workspaceError
} = storeToRefs(chatStore)

const accessStatus = computed<WorkspaceAccessStatus>(
  () => activeWorkspace.value.accessStatus ?? 'unknown'
)
const accessStatusLabel = computed(() => {
  const labels: Record<WorkspaceAccessStatus, string> = {
    unknown: '未检测',
    ok: '可访问',
    missing: '目录缺失',
    denied: '无访问权限',
    partial: '只读'
  }
  return labels[accessStatus.value]
})
const project = computed(() =>
  folders.value.find((folder) => folder.id === activeConversation.value?.folderId)
)
const workspaceLabel = computed(() => {
  const path = activeWorkspace.value.workspacePath
  return activeWorkspace.value.workspaceName || path?.split('/').at(-1) || path || '选择工作文件夹'
})
const workspaceScope = computed(() => {
  if (!activeWorkspace.value.workspacePath) return '隔离目录 · 只读'
  return activeWorkspace.value.bindingMode === 'project' ? '跟随项目目录' : '仅此会话'
})
const workspaceBusy = computed(
  () =>
    isChangingFolderWorkspace.value ||
    isSelectingWorkspace.value ||
    isGenerating.value ||
    hasPendingAgentRun.value
)
const canUseProject = computed(
  () =>
    project.value &&
    activeWorkspace.value.bindingMode !== 'project' &&
    (project.value.accessStatus === 'ok' ||
      project.value.accessStatus === 'partial' ||
      !project.value.workspacePath)
)
const workspaceControl = ref<HTMLElement | null>(null)
const workspaceTrigger = ref<HTMLButtonElement | null>(null)
const workspaceMenuOpen = ref(false)

function closeWorkspaceMenu(): void {
  workspaceMenuOpen.value = false
}

function onWorkspacePointerDown(event: PointerEvent): void {
  if (event.target instanceof Node && !workspaceControl.value?.contains(event.target)) {
    closeWorkspaceMenu()
  }
}

// 左上角显示会话标题，点开菜单可重命名；后面跟项目标签。
const titleControl = ref<HTMLElement | null>(null)
const titleInput = ref<HTMLInputElement | null>(null)
const titleMenuOpen = ref(false)
const renaming = ref(false)
const titleDraft = ref('')
const titleComposing = ref(false)

function startRename(): void {
  titleMenuOpen.value = false
  titleDraft.value = activeConversation.value?.title ?? ''
  renaming.value = true
  void nextTick(() => titleInput.value?.select())
}

function commitRename(): void {
  if (!renaming.value) return
  const title = titleDraft.value.trim()
  const conversation = activeConversation.value
  renaming.value = false
  if (conversation && title && title !== conversation.title) {
    chatStore.renameConversation(conversation.id, title)
  }
}

function cancelRename(): void {
  renaming.value = false
}

function handleTitleKeydown(event: KeyboardEvent): void {
  if (titleComposing.value || event.isComposing || event.keyCode === 229) return
  if (event.key === 'Enter') {
    event.preventDefault()
    commitRename()
  } else if (event.key === 'Escape') {
    event.preventDefault()
    cancelRename()
  }
}

function onTitlePointerDown(event: PointerEvent): void {
  if (event.target instanceof Node && !titleControl.value?.contains(event.target)) {
    titleMenuOpen.value = false
  }
}

watch(
  () => activeConversation.value?.id,
  () => {
    closeWorkspaceMenu()
    titleMenuOpen.value = false
    renaming.value = false
  }
)
onMounted(() => {
  document.addEventListener('pointerdown', onWorkspacePointerDown)
  document.addEventListener('pointerdown', onTitlePointerDown)
})
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onWorkspacePointerDown)
  document.removeEventListener('pointerdown', onTitlePointerDown)
})

function toggleWorkspace(): void {
  if (!activeWorkspace.value.workspacePath && !project.value?.workspacePath) {
    void chatStore.selectWorkspace()
  } else {
    workspaceMenuOpen.value = !workspaceMenuOpen.value
  }
}

function selectWorkspace(mode: 'explicit' | 'project'): void {
  closeWorkspaceMenu()
  workspaceTrigger.value?.focus()
  void chatStore.selectWorkspace(mode)
}

function checkWorkspaceAccess(): void {
  closeWorkspaceMenu()
  workspaceTrigger.value?.focus()
  void chatStore.checkWorkspaceAccess()
}

function handleWorkspaceEscape(event: KeyboardEvent): void {
  if (!workspaceMenuOpen.value) return
  event.stopPropagation()
  event.preventDefault()
  closeWorkspaceMenu()
  workspaceTrigger.value?.focus()
}

const runningCommandCount = computed(
  () =>
    chatStore.activeAgentRuns
      .flatMap((run) => run.steps ?? [])
      .filter((step) => step.toolName === 'bash' && step.status === 'running').length
)

function handleToggleTerminal(): void {
  ui.commandActivityOpen = !ui.commandActivityOpen
}
</script>

<template>
  <div class="chat-header-wrap">
    <header class="chat-header" data-window-drag>
      <div class="title-group">
        <div v-if="activeConversation" ref="titleControl" class="title-control" data-window-no-drag>
          <div v-if="renaming" class="title-edit">
            <input
              ref="titleInput"
              v-model="titleDraft"
              aria-label="会话名称"
              maxlength="100"
              @compositionstart="titleComposing = true"
              @compositionend="titleComposing = false"
              @keydown="handleTitleKeydown"
              @blur="commitRename"
            />
            <button type="button" aria-label="保存名称" @mousedown.prevent @click="commitRename">
              <Check :size="14" />
            </button>
            <button type="button" aria-label="取消重命名" @mousedown.prevent @click="cancelRename">
              <X :size="14" />
            </button>
          </div>
          <button
            v-else
            type="button"
            class="title-button"
            :aria-label="`会话菜单：${activeConversation.title}`"
            :aria-expanded="titleMenuOpen"
            @click="titleMenuOpen = !titleMenuOpen"
          >
            <span class="title-text">{{ activeConversation.title }}</span>
            <ChevronDown class="title-chevron" :class="{ open: titleMenuOpen }" :size="12" />
          </button>
          <div
            v-if="titleMenuOpen"
            class="title-menu"
            role="menu"
            @keydown.esc="titleMenuOpen = false"
          >
            <button type="button" role="menuitem" @click="startRename">
              <Pencil :size="14" />重命名
            </button>
          </div>
        </div>
        <span
          v-if="project && !renaming"
          class="project-badge"
          :title="project.workspacePath || project.name"
          >{{ project.name }}</span
        >
        <ArchivedConversationLink />
        <span
          v-if="activeWorkspace.workspacePath && accessStatus !== 'ok'"
          class="access-status"
          :class="`status-${accessStatus}`"
          :title="`${activeWorkspace.workspacePath} · ${accessStatusLabel}`"
          :aria-label="accessStatusLabel"
        >
          <ShieldAlert :size="13" />
          <span v-if="['missing', 'denied', 'partial'].includes(accessStatus)">{{
            accessStatusLabel
          }}</span>
        </span>
      </div>
      <div class="header-actions" aria-label="会话操作">
        <button
          v-if="activeConversation"
          type="button"
          title="打开子会话"
          aria-label="打开子会话"
          @click="ui.showPage('child-sessions')"
        >
          <GitFork :size="16" />
        </button>
        <button
          class="terminal-button"
          type="button"
          title="终端任务"
          aria-label="打开终端任务面板"
          :aria-expanded="ui.commandActivityOpen"
          @click="handleToggleTerminal"
        >
          <Terminal :size="16" />
          <span v-if="runningCommandCount" class="running-count" aria-label="运行中的任务数">{{
            runningCommandCount > 99 ? '99+' : runningCommandCount
          }}</span>
        </button>
        <div
          v-if="activeConversation"
          ref="workspaceControl"
          class="workspace-control"
          data-window-no-drag
          @keydown.esc="handleWorkspaceEscape"
        >
          <button
            ref="workspaceTrigger"
            class="workspace-button"
            type="button"
            :title="activeWorkspace.workspacePath || '选择工作文件夹'"
            :aria-label="activeWorkspace.workspacePath ? '当前工作文件夹' : '选择工作文件夹'"
            :aria-expanded="workspaceMenuOpen"
            :aria-controls="workspaceMenuOpen ? 'workspace-options' : undefined"
            :disabled="workspaceBusy"
            @click="toggleWorkspace"
          >
            <LoaderCircle v-if="isSelectingWorkspace" class="loading-icon" :size="15" />
            <FolderOpen v-else :size="15" />
            <span class="workspace-label">{{ workspaceLabel }}</span>
            <ChevronDown
              v-if="activeWorkspace.workspacePath || project?.workspacePath"
              :size="12"
            />
          </button>
          <div v-if="workspaceMenuOpen" id="workspace-options" class="workspace-options">
            <div class="workspace-location">
              <strong>{{ workspaceScope }}</strong>
              <span v-if="activeWorkspace.workspacePath" :title="activeWorkspace.workspacePath">
                {{ activeWorkspace.workspacePath }}
              </span>
            </div>
            <button type="button" @click="selectWorkspace('explicit')">
              <FolderOpen :size="14" />
              {{ activeWorkspace.workspacePath ? '更换工作文件夹' : '选择本地文件夹' }}
            </button>
            <button v-if="canUseProject" type="button" @click="selectWorkspace('project')">
              <FolderOpen :size="14" />
              {{ project?.workspacePath ? '使用项目目录' : '使用隔离目录' }}
            </button>
            <button
              v-if="activeWorkspace.workspacePath"
              type="button"
              :disabled="isCheckingWorkspaceAccess"
              @click="checkWorkspaceAccess"
            >
              <RefreshCcw :size="14" />重新检测访问权限
            </button>
          </div>
        </div>
      </div>
    </header>
    <p v-if="workspaceError" class="workspace-error" role="alert">{{ workspaceError }}</p>
  </div>
</template>

<style scoped>
.chat-header-wrap {
  position: relative;
  z-index: 10;
  min-width: 0;
  container-type: inline-size;
}
.chat-header {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  height: var(--ui-header-height);
  padding: 0 12px 0 calc(14px + var(--window-content-leading-inset, 0px));
  background: transparent;
}
.title-group {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex: 1;
}
.title-control {
  position: relative;
  min-width: 0;
  margin-left: -8px;
}
.title-button {
  display: flex;
  min-width: 0;
  max-width: 100%;
  align-items: center;
  gap: 6px;
  padding: 4px 8px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--ui-text);
  font: inherit;
  cursor: pointer;
}
.title-button:hover,
.title-button[aria-expanded='true'] {
  background: rgba(var(--ui-text-rgb), 0.06);
}
.title-text {
  min-width: 0;
  overflow: hidden;
  font-size: 15px;
  font-weight: 400;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.title-chevron {
  flex: none;
  color: var(--ui-muted);
  transition: transform 150ms ease;
}
.title-chevron.open {
  transform: rotate(180deg);
}
.title-menu {
  position: absolute;
  top: calc(100% + 4px);
  left: 0;
  min-width: 160px;
  padding: 4px;
  border: 1px solid var(--ui-border);
  border-radius: 8px;
  background: var(--ui-elevated);
  box-shadow: var(--ui-shadow);
}
.title-menu button {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--ui-text);
  font: inherit;
  font-size: 13px;
  text-align: left;
  cursor: pointer;
}
.title-menu button:hover {
  background: var(--ui-hover);
}
.title-edit {
  display: flex;
  align-items: center;
  gap: 2px;
  padding-left: 8px;
}
.title-edit input {
  width: min(320px, 40cqw);
  min-width: 80px;
  padding: 2px 0;
  border: 0;
  border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.5);
  background: transparent;
  color: var(--ui-text);
  font: inherit;
  font-size: 15px;
  outline: none;
}
.title-edit button {
  display: grid;
  place-items: center;
  padding: 4px;
  border: 0;
  background: transparent;
  color: var(--ui-muted);
  cursor: pointer;
}
.title-edit button:hover {
  color: var(--ui-text);
}
.project-badge {
  flex-shrink: 1;
  max-width: 160px;
  min-width: 0;
  overflow: hidden;
  padding: 4px 8px;
  border-radius: 6px;
  background: rgba(var(--ui-text-rgb), 0.045);
  color: var(--ui-muted);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
h2 {
  margin: 0;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--ui-muted);
  font-size: 12px;
  font-weight: 500;
}
.access-status {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
  color: var(--ui-subtle);
  font-size: 10px;
  white-space: nowrap;
}
.access-status.status-ok {
  color: var(--ui-success);
}
.access-status.status-denied,
.access-status.status-missing {
  color: var(--ui-danger);
}
.access-status.status-partial {
  color: var(--ui-warning);
}
.header-actions {
  display: flex;
  align-items: center;
  gap: 3px;
  flex-shrink: 0;
}
.header-actions button {
  position: relative;
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  padding: 0;
  border: 0;
  border-radius: 6px;
  color: var(--ui-muted);
  background: transparent;
  cursor: pointer;
}
.header-actions button:hover:not(:disabled),
.terminal-button[aria-expanded='true'] {
  background: var(--ui-hover);
  color: var(--ui-text);
}
.header-actions button:disabled {
  opacity: 0.38;
  cursor: default;
}
.header-actions .workspace-button {
  display: flex;
  gap: 5px;
  width: auto;
  max-width: 200px;
  padding: 0 8px;
  background: transparent;
  border: 0;
  font-size: 13px;
}
.workspace-button svg,
.workspace-options svg {
  flex-shrink: 0;
}
.workspace-label,
.workspace-location span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.workspace-options {
  position: absolute;
  top: calc(var(--ui-header-height) + 4px);
  right: 8px;
  display: grid;
  width: min(258px, calc(100% - 16px));
  padding: 5px;
  overflow: hidden;
  border: 1px solid var(--ui-border);
  border-radius: 8px;
  background: var(--ui-elevated);
  box-shadow: var(--ui-shadow);
}
.workspace-location {
  display: grid;
  min-width: 0;
  gap: 4px;
  padding: 6px 8px 8px;
  color: var(--ui-subtle);
  font-size: 11px;
}
.workspace-location strong {
  color: var(--ui-text);
  font-weight: 500;
}
.header-actions .workspace-options button {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 7px;
  padding: 0 8px;
  color: var(--ui-text);
  font-size: 12px;
}
.running-count {
  position: absolute;
  top: -2px;
  right: -3px;
  display: grid;
  place-items: center;
  min-width: 13px;
  height: 13px;
  padding: 0 3px;
  border-radius: 7px;
  background: var(--ui-accent);
  color: var(--ui-on-accent);
  font-size: 8px;
  line-height: 1;
}
.workspace-error {
  margin: 0;
  padding: 7px 14px;
  border-bottom: 1px solid var(--ui-border);
  color: var(--ui-danger);
  font-size: 11px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
.loading-icon {
  animation: spin 900ms linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
@media (max-width: 680px) {
  .chat-header {
    gap: 6px;
    padding-right: 8px;
  }
  .header-actions {
    gap: 1px;
  }
  .access-status span {
    display: none;
  }
}
@container (max-width: 560px) {
  .project-badge {
    display: none;
  }
}
@container (max-width: 400px) {
  .workspace-button .workspace-label {
    display: none;
  }
  .access-status span {
    display: none;
  }
}
@media (prefers-reduced-motion: reduce) {
  .loading-icon {
    animation: none;
  }
}
</style>
