<script setup lang="ts">
import {
  FolderOpen,
  LoaderCircle,
  RefreshCcw,
  ShieldAlert,
  ShieldCheck,
  Settings,
  Terminal
} from '@lucide/vue'
import { computed } from 'vue'
import { storeToRefs } from 'pinia'
import { useChatStore } from '../../stores/chat'
import { useInterfaceStore } from '../../stores/interface'
import type { WorkspaceAccessStatus } from '../../stores/chat'
import { useSettingsStore } from '../../stores/settings'

const ui = useInterfaceStore()
const chatStore = useChatStore()
const settingsStore = useSettingsStore()

const {
  activeConversation,
  activeWorkspace,
  isCheckingWorkspaceAccess,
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
    missing: '工作区缺失',
    denied: '访问被拒绝',
    partial: '部分可访问'
  }

  return labels[accessStatus.value]
})
const accessRecoveryHint = computed(() => {
  const owner = activeWorkspace.value.runtimeOwner || 'Uikana、Terminal、Python 或 Electron'

  if (!activeWorkspace.value.workspacePath) {
    return '选择工作区后可检测 Agent 的实际文件读写权限。'
  }

  if (accessStatus.value === 'missing') {
    return '目录不存在或已移动，请重新选择工作区。历史消息仍可查看。'
  }

  if (accessStatus.value === 'denied') {
    return `请重新选择工作区，或在“系统设置 > 隐私与安全性”中为 ${owner} 授权，然后重新检测。`
  }

  if (accessStatus.value === 'partial') {
    return `文件工具或命令子进程只有部分权限。请为 ${owner} 授权后重新检测；直接文件工具与 Bash 的权限可能不同。`
  }

  if (accessStatus.value === 'unknown') {
    return '尚未确认 Agent 运行进程的读写与命令访问权限。'
  }

  return activeWorkspace.value.runtimeOwner
    ? `Agent 运行主体：${activeWorkspace.value.runtimeOwner}`
    : 'Agent 已通过工作区访问检测。'
})

// 打开模型设置面板。
function handleOpenSettings(): void {
  settingsStore.openSettings()
}

function handleSelectWorkspace(): void {
  void chatStore.selectWorkspace()
}

function handleCheckWorkspaceAccess(): void {
  void chatStore.checkWorkspaceAccess()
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
        <h2 :title="activeConversation?.title ?? '新会话'">
          {{ activeConversation?.title ?? '新会话' }}
        </h2>
        <span
          v-if="activeWorkspace.workspacePath"
          class="access-status"
          :class="`status-${accessStatus}`"
          :title="`${activeWorkspace.workspacePath} · ${accessStatusLabel} · ${accessRecoveryHint}`"
          :aria-label="`${accessStatusLabel}：${accessRecoveryHint}`"
        >
          <ShieldCheck v-if="accessStatus === 'ok'" :size="13" />
          <ShieldAlert v-else :size="13" />
          <span v-if="['missing', 'denied', 'partial'].includes(accessStatus)">{{
            accessStatusLabel
          }}</span>
        </span>
      </div>
      <div class="header-actions" aria-label="会话操作">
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
        <button
          class="workspace-check-button"
          type="button"
          title="重新检测工作区访问权限"
          aria-label="重新检测工作区访问权限"
          :disabled="
            !activeWorkspace.workspacePath || isSelectingWorkspace || isCheckingWorkspaceAccess
          "
          @click="handleCheckWorkspaceAccess"
        >
          <LoaderCircle
            v-if="isCheckingWorkspaceAccess"
            class="loading-icon"
            :size="16"
          /><RefreshCcw v-else :size="16" />
        </button>
        <button
          class="workspace-button"
          type="button"
          title="选择工作区"
          aria-label="选择工作区"
          :disabled="isSelectingWorkspace"
          @click="handleSelectWorkspace"
        >
          <LoaderCircle v-if="isSelectingWorkspace" class="loading-icon" :size="16" /><FolderOpen
            v-else
            :size="16"
          />
        </button>
        <button
          class="settings-button"
          type="button"
          title="模型设置"
          aria-label="打开模型设置"
          @click="handleOpenSettings"
        >
          <Settings :size="15" />
        </button>
      </div>
    </header>
    <p v-if="workspaceError" class="workspace-error" role="alert">{{ workspaceError }}</p>
  </div>
</template>

<style scoped>
.chat-header-wrap {
  min-width: 0;
}
.chat-header {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  height: var(--ui-header-height);
  padding: 0 12px 0 calc(14px + var(--window-content-leading-inset, 0px));
  border-bottom: 1px solid var(--ui-border);
  background: var(--ui-bg);
}
.title-group {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex: 1;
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
@media (prefers-reduced-motion: reduce) {
  .loading-icon {
    animation: none;
  }
}
</style>
