<script setup lang="ts">
import {
  FolderOpen,
  LoaderCircle,
  RefreshCcw,
  ShieldAlert,
  ShieldCheck,
  Terminal
} from '@lucide/vue'
import { computed } from 'vue'
import { storeToRefs } from 'pinia'
import { useChatStore } from '../../stores/chat'
import type { WorkspaceAccessStatus } from '../../stores/chat'
import { useSettingsStore } from '../../stores/settings'
import { useTerminalJobsStore } from '../../stores/terminalJobs'

const chatStore = useChatStore()
const settingsStore = useSettingsStore()
const terminalJobsStore = useTerminalJobsStore()

const {
  activeConversation,
  activeWorkspace,
  isCheckingWorkspaceAccess,
  isSelectingWorkspace,
  workspaceError
} = storeToRefs(chatStore)
const { isPanelOpen: isTerminalOpen, runningCount } = storeToRefs(terminalJobsStore)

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

function handleToggleTerminal(): void {
  terminalJobsStore.togglePanel()
}
</script>

<template>
  <header class="chat-header">
    <div class="title-group">
      <h2>{{ activeConversation?.title ?? '新会话' }}</h2>
      <p :title="activeWorkspace.workspacePath || '未选择工作区'">
        {{ activeWorkspace.missing ? '工作区缺失：' : '' }}
        {{ activeWorkspace.workspacePath || '未选择工作区' }}
      </p>
      <div v-if="activeWorkspace.workspacePath" class="workspace-access-row">
        <span class="access-status" :class="`status-${accessStatus}`">
          <ShieldCheck v-if="accessStatus === 'ok'" :size="13" />
          <ShieldAlert v-else :size="13" />
          {{ accessStatusLabel }}
        </span>
        <span class="access-hint">{{ accessRecoveryHint }}</span>
      </div>
      <p v-if="workspaceError" class="workspace-error" role="alert">{{ workspaceError }}</p>
    </div>
    <div class="header-actions">
      <button
        class="terminal-button"
        type="button"
        title="终端任务"
        aria-label="打开终端任务面板"
        :aria-expanded="isTerminalOpen"
        @click="handleToggleTerminal"
      >
        <Terminal :size="15" />
        <span>终端</span>
        <span v-if="runningCount" class="running-count" aria-label="运行中的任务数">
          {{ runningCount > 99 ? '99+' : runningCount }}
        </span>
      </button>
      <button
        class="workspace-check-button"
        type="button"
        title="重新检测 Agent 工作区访问权限"
        :disabled="
          !activeWorkspace.workspacePath || isSelectingWorkspace || isCheckingWorkspaceAccess
        "
        @click="handleCheckWorkspaceAccess"
      >
        <LoaderCircle v-if="isCheckingWorkspaceAccess" class="loading-icon" :size="15" />
        <RefreshCcw v-else :size="15" />
        <span>检测访问</span>
      </button>
      <button
        class="workspace-button"
        type="button"
        :disabled="isSelectingWorkspace"
        @click="handleSelectWorkspace"
      >
        <LoaderCircle v-if="isSelectingWorkspace" class="loading-icon" :size="15" />
        <FolderOpen v-else :size="15" />
        工作区
      </button>
      <button class="settings-button" type="button" @click="handleOpenSettings">设置</button>
    </div>
  </header>
</template>

<style scoped>
.chat-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  min-width: 0;
  border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.16);
  padding: clamp(14px, 2vw, 18px) clamp(16px, 2.4vw, 24px);
}

.title-group {
  min-width: 0;
}

.title-group h2 {
  overflow: hidden;
  margin: 0;
  color: var(--ui-text);
  font-size: 18px;
  font-weight: 750;
  letter-spacing: 0;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.title-group p {
  overflow: hidden;
  margin: 4px 0 0;
  color: var(--ui-subtle);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.workspace-error {
  color: var(--ui-danger);
}

.workspace-access-row {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 8px;
  margin-top: 6px;
}

.access-status {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 4px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.28);
  border-radius: 999px;
  background: rgba(var(--ui-accent-rgb), 0.08);
  color: var(--ui-secondary);
  font-size: 11px;
  line-height: 22px;
  padding: 0 8px;
}

.access-status.status-ok {
  border-color: rgba(var(--ui-success-rgb), 0.36);
  background: rgba(var(--ui-success-rgb), 0.1);
  color: var(--ui-success);
}

.access-status.status-denied,
.access-status.status-missing {
  border-color: rgba(var(--ui-danger-rgb), 0.42);
  background: rgba(var(--ui-danger-rgb), 0.1);
  color: var(--ui-danger);
}

.access-status.status-partial {
  border-color: rgba(var(--ui-accent-rgb), 0.44);
  background: rgba(var(--ui-accent-rgb), 0.1);
  color: var(--ui-accent);
}

.access-hint {
  overflow: hidden;
  color: var(--ui-subtle);
  font-size: 11px;
  line-height: 1.4;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.header-actions {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 8px;
}

.workspace-button,
.workspace-check-button,
.terminal-button,
.settings-button {
  display: inline-flex;
  flex: 0 0 auto;
  height: 34px;
  align-items: center;
  justify-content: center;
  gap: 6px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.32);
  border-radius: 8px;
  background: rgba(var(--ui-accent-rgb), 0.1);
  color: var(--ui-text);
  cursor: pointer;
  padding: 0 12px;
  white-space: nowrap;
}

.terminal-button[aria-expanded='true'] {
  border-color: rgba(var(--ui-accent-rgb), 0.62);
  background: rgba(var(--ui-accent-rgb), 0.18);
}

.running-count {
  display: inline-grid;
  min-width: 18px;
  height: 18px;
  border-radius: 9px;
  background: var(--ui-accent);
  color: var(--ui-bg);
  font-size: 10px;
  font-weight: 760;
  line-height: 1;
  padding: 0 5px;
  place-items: center;
}

.workspace-check-button:disabled,
.workspace-button:disabled {
  cursor: wait;
  opacity: 0.62;
}

.loading-icon {
  animation: spin 900ms linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 640px) {
  .chat-header {
    align-items: flex-start;
    flex-direction: column;
  }

  .header-actions,
  .settings-button {
    width: 100%;
  }

  .workspace-button,
  .workspace-check-button,
  .terminal-button,
  .settings-button {
    flex: 1 1 0;
  }
}

@media (max-width: 520px) {
  .title-group p {
    display: none;
  }

  .workspace-access-row {
    display: flex;
  }

  .access-hint {
    white-space: normal;
  }
}

.chat-header {
  padding: 12px 20px;
  gap: 12px;
  min-height: 66px;
  border-bottom: 1px solid var(--ui-border);
}
.title-group h2 {
  font-size: 15px;
  font-weight: 650;
}
.title-group p {
  font-size: 11px;
  margin-top: 3px;
}
.workspace-access-row {
  margin-top: 4px;
}
.access-hint {
  display: none;
}
.access-status {
  border: 0;
  padding: 0;
  background: transparent;
}
.header-actions {
  gap: 4px;
  flex-shrink: 0;
}
.header-actions button {
  padding: 6px 8px;
  min-height: 30px;
  font-size: 11px;
  border: 0;
  background: transparent;
}
.header-actions button:hover {
  background: var(--ui-hover);
}
@media (max-width: 680px) {
  .chat-header {
    flex-direction: row;
    align-items: center;
    padding: 10px 12px;
  }
  .header-actions .workspace-check-button span {
    display: none;
  }
  .header-actions .terminal-button > span {
    display: none;
  }
  .header-actions button {
    padding: 6px;
  }
}
.title-group {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 2px 10px;
  align-items: center;
}
.title-group h2,
.title-group .workspace-error {
  grid-column: 1 / -1;
}
.workspace-access-row {
  margin: 0;
}
.title-group p {
  margin: 0;
}

.chat-header {
  min-height: 44px;
  height: 44px;
  padding: 7px 18px;
  border-bottom: 0;
}
.title-group h2 {
  font-size: 12px;
  font-weight: 500;
}
.title-group > p,
.workspace-access-row {
  display: none;
}
.title-group .workspace-error {
  display: block;
  font-size: 10px;
}
.header-actions button {
  font-size: 10px;
  min-height: 28px;
}
</style>
