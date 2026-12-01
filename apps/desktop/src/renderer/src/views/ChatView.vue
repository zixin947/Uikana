<script setup lang="ts">
import { Check, Clock, FileText, Plug, ShieldAlert, ShieldCheck, Terminal, X } from '@lucide/vue'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useInterfaceStore } from '../stores/interface'
import { useChatStore } from '../stores/chat'
import { useRagStore } from '../stores/rag'
import { useServicesStore } from '../stores/services'
import { useTerminalJobsStore } from '../stores/terminalJobs'
import { useExtensionsStore } from '../stores/extensions'
import { useContextCompressionStore } from '../stores/contextCompression'
import type {
  AgentApproval,
  ApprovalDecision,
  FileToolActivity,
  FileToolName
} from '../stores/chat'
import ChatHeader from '../components/chat/ChatHeader.vue'
import ChatMessage from '../components/chat/ChatMessage.vue'
import CommandActivityCard from '../components/chat/CommandActivityCard.vue'
import ChatComposer from '../components/chat/ChatComposer.vue'
import ContextDivider from '../components/chat/ContextDivider.vue'
import ContextCompressionEvent from '../components/chat/ContextCompressionEvent.vue'
import MessageNavigator from '../components/chat/MessageNavigator.vue'
import TerminalDock from '../components/terminal/TerminalDock.vue'
import WorkspaceExplorer from '../components/workspace/WorkspaceExplorer.vue'
import WorkspacePreviewPanel from '../components/workspace/WorkspacePreviewPanel.vue'
import ExtensionActivityFeed from '../components/chat/ExtensionActivityFeed.vue'
import AgentLoopStatus from '../components/chat/AgentLoopStatus.vue'
import { requiresMcpApprovalConfirmation, sanitizeExtensionText } from '../stores/extensions'

const ui = useInterfaceStore()
const workspaceLayoutRef = ref<HTMLElement | null>(null)
let layoutObserver: ResizeObserver | null = null

const chatStore = useChatStore()
const ragStore = useRagStore()
const servicesStore = useServicesStore()
const terminalJobsStore = useTerminalJobsStore()
const extensionsStore = useExtensionsStore()
const contextCompressionStore = useContextCompressionStore()
const { businessReady, canUseAi } = storeToRefs(servicesStore)
const { isSavingConversationSetting } = storeToRefs(ragStore)
const { isSavingOverrides } = storeToRefs(extensionsStore)
const { jobs: terminalJobs } = storeToRefs(terminalJobsStore)
const { timelineEvents: contextCompressionEvents } = storeToRefs(contextCompressionStore)

const {
  activeApprovals,
  activeConversationId,
  activeFileToolActivities,
  activeMessages,
  activeThinkingCommandId,
  activeToolApprovalMode,
  activeWorkspace,
  chatHistoryError,
  isBranchingConversation,
  isGenerating,
  hasPendingAgentRun,
  runtimeError
} = storeToRefs(chatStore)

// 聊天区只展示本轮当前运行的命令；历史任务统一留在 Terminal 面板。
const activeThinkingCommand = computed(() => {
  if ((!isGenerating.value && !hasPendingAgentRun.value) || !activeThinkingCommandId.value)
    return null

  const job = terminalJobs.value.find((item) => item.id === activeThinkingCommandId.value)
  return job ?? null
})

watch(
  [activeConversationId, businessReady, () => servicesStore.snapshot?.generation],
  ([conversationId, ready]) => {
    if (conversationId && ready) void chatStore.loadAgentRuns(conversationId)
  },
  { immediate: true }
)

function showFileDecisions(): void {
  ui.explorerOpen = true
  ui.explorerTab = 'changes'
  void nextTick(() =>
    document.getElementById('file-change-review')?.scrollIntoView({ block: 'start' })
  )
}

const contextDividerSet = computed(() => new Set(chatStore.activeContextDividers ?? []))
const contextEventsByMessageId = computed(() => {
  const grouped = new Map<string, typeof contextCompressionEvents.value>()
  for (const event of contextCompressionEvents.value) {
    grouped.set(event.afterMessageId, [...(grouped.get(event.afterMessageId) ?? []), event])
  }
  return grouped
})
const orphanContextEvents = computed(() => {
  const messageIds = new Set(activeMessages.value.map((message) => message.id))
  return contextCompressionEvents.value.filter((event) => !messageIds.has(event.afterMessageId))
})

const messageListRef = ref<HTMLElement | null>(null)
const resolvingApprovalId = ref('')
const pendingMcpDecision = ref<ApprovalDecision | null>(null)
const pendingApproval = computed(
  () => activeApprovals.value.find((approval) => approval.status === 'pending') ?? null
)
const approvalModeLabel = computed(() => {
  const labels = {
    ask: '询问模式',
    auto: '自动模式',
    yolo: 'YOLO 模式'
  }

  return labels[activeToolApprovalMode.value]
})
const approvalModeDescription = computed(() => {
  const descriptions = {
    ask: '询问模式会逐次确认写入与编辑操作。即使切换到 YOLO，仍受 TCC、内置拒绝规则、工作区边界、系统沙箱和敏感文件二次确认约束。',
    auto: '自动模式可放行工作区内普通文本操作，敏感文件仍需确认。YOLO 也不会绕过 TCC、内置拒绝规则、工作区边界、系统沙箱或敏感文件二次确认。',
    yolo: 'YOLO 只放宽普通操作的审批，不会绕过 macOS TCC、内置拒绝规则、工作区边界、系统沙箱和敏感文件二次确认。'
  }

  return descriptions[activeToolApprovalMode.value]
})
const pendingFileToolName = computed<FileToolName | null>(() => {
  return pendingApproval.value && isFileToolName(pendingApproval.value.tool)
    ? pendingApproval.value.tool
    : null
})
const approvalTitle = computed(() => {
  const titles: Record<FileToolName, string> = {
    read_file: '允许 Agent 读取文件？',
    write_file: '允许 Agent 写入文件？',
    edit_file: '允许 Agent 编辑文件？'
  }

  return pendingFileToolName.value ? titles[pendingFileToolName.value] : '允许 Agent 运行命令？'
})
const approvalRelativePath = computed(() => {
  return pendingApproval.value ? getRelativePath(pendingApproval.value.args) : ''
})
const approvalRiskDescription = computed(() => {
  const risks: Record<FileToolName, string> = {
    read_file: '文件内容可能进入本轮模型上下文，请确认其中不含不应共享的密钥或隐私信息。',
    write_file: '此操作可能创建或覆盖工作区内的文本文件，请确认目标路径与写入内容。',
    edit_file: '此操作会修改工作区内现有文本文件，请确认目标路径和变更范围。'
  }

  return pendingFileToolName.value
    ? risks[pendingFileToolName.value]
    : '命令可能读取或修改工作区内容，请确认命令、工作目录与影响范围。'
})
const isMcpApproval = computed(() => pendingApproval.value?.provider === 'mcp')
const approvalWorkspaceLabel = computed(
  () => activeWorkspace.value.workspaceName || activeWorkspace.value.workspaceId || '当前工作区'
)
const approvalDisplayTool = computed(() => {
  if (!pendingApproval.value) return ''
  if (isMcpApproval.value) {
    return sanitizeExtensionText(
      pendingApproval.value.mcpOriginalToolName || pendingApproval.value.tool,
      'MCP 工具'
    )
  }
  return pendingFileToolName.value
    ? formatFileToolName(pendingFileToolName.value)
    : pendingApproval.value.tool
})
const approvalSafeSubject = computed(() => {
  if (!pendingApproval.value) return ''
  if (isMcpApproval.value) {
    return `${sanitizeExtensionText(pendingApproval.value.mcpServerName, 'MCP 服务')} · ${approvalDisplayTool.value}`
  }
  return pendingApproval.value.subject
})

// 只有最后一条有用户上下文的助手消息允许重新生成，避免中间消息重试破坏上下文。
const retryableAssistantMessageId = computed(() => {
  const messages = activeMessages.value
  const latestMessage = messages[messages.length - 1]

  if (
    latestMessage?.role === 'assistant' &&
    messages.slice(0, -1).some((item) => item.role === 'user')
  ) {
    return latestMessage.id
  }

  return ''
})

// 消息变化后，等待页面更新完成，再把消息列表滚动到底部。
async function scrollToBottom(): Promise<void> {
  await nextTick()

  const messageList = messageListRef.value

  if (!messageList) {
    return
  }

  messageList.scrollTop = messageList.scrollHeight
}

// 监听消息列表变化；用户发送和助手回复时都会自动滚动到底部。
watch(
  [activeMessages, contextCompressionEvents],
  () => {
    scrollToBottom()
  },
  {
    deep: true,
    flush: 'post'
  }
)

watch(
  activeConversationId,
  (conversationId) => {
    void contextCompressionStore.activateConversation(conversationId)
  },
  { immediate: true, flush: 'sync' }
)

function handleVisibilityChange(): void {
  contextCompressionStore.setForeground(document.visibilityState !== 'hidden')
}

onMounted(() => {
  layoutObserver = new ResizeObserver((entries) => {
    ui.workbenchWidth = entries[0]?.contentRect.width ?? window.innerWidth
  })
  if (workspaceLayoutRef.value) layoutObserver.observe(workspaceLayoutRef.value)
  handleVisibilityChange()
  document.addEventListener('visibilitychange', handleVisibilityChange)
})

watch(
  [activeConversationId, businessReady],
  ([conversationId, ready]) => {
    if (!conversationId) {
      terminalJobsStore.deactivate()
      return
    }
    if (!ready) {
      void terminalJobsStore.activateConversation(conversationId, true)
      return
    }
    void terminalJobsStore.activateConversation(conversationId, true)
  },
  { immediate: true }
)

onBeforeUnmount(() => {
  layoutObserver?.disconnect()
  document.removeEventListener('visibilitychange', handleVisibilityChange)
  terminalJobsStore.deactivate()
  void contextCompressionStore.activateConversation('', [], true)
})

// 删除单条消息，并由 Store 负责同步本地聊天记录。
function handleDeleteMessage(messageId: string): void {
  chatStore.deleteMessage(messageId)
}

// 重新生成最后一条助手回复。
function handleRetryMessage(messageId: string): void {
  if (
    isSavingConversationSetting.value ||
    isSavingOverrides.value ||
    messageId !== retryableAssistantMessageId.value
  ) {
    return
  }

  chatStore.retryLastAssistantMessage()
}

// 从指定消息创建新会话，复制范围由业务 API 决定。
function handleBranchMessage(messageId: string): void {
  void chatStore.branchConversationFromMessage(messageId)
}

// 编辑已发送的用户消息后重发，并截断这条消息之后的上下文。
function handleEditMessage(messageId: string, content: string): void {
  if (isSavingConversationSetting.value || isSavingOverrides.value) {
    return
  }

  chatStore.resendEditedUserMessage(messageId, content)
}

function handleExecutePlan(messageId: string): void {
  if (isSavingConversationSetting.value || isSavingOverrides.value || isGenerating.value) {
    return
  }
  void chatStore.executePlan(messageId)
}

function handleRevisePlan(messageId: string): void {
  chatStore.revisePlan(messageId)
}

function handleDismissPlan(messageId: string): void {
  chatStore.dismissPlan(messageId)
}

// 取消指定消息后的上下文分隔线，不删除历史消息。
function handleRemoveContextDivider(messageId: string): void {
  chatStore.removeContextDivider(messageId)
}

async function handleResolveApproval(
  approval: AgentApproval,
  decision: ApprovalDecision,
  confirmed = false
): Promise<void> {
  if (!canUseAi.value || resolvingApprovalId.value) {
    return
  }

  if (
    decision !== 'deny' &&
    requiresMcpApprovalConfirmation(approval.provider, activeToolApprovalMode.value) &&
    !confirmed
  ) {
    pendingMcpDecision.value = decision
    return
  }

  resolvingApprovalId.value = approval.id
  try {
    await chatStore.resolveApproval(approval, decision)
  } finally {
    resolvingApprovalId.value = ''
    pendingMcpDecision.value = null
  }
}

watch(pendingApproval, (approval) => {
  if (!approval) pendingMcpDecision.value = null
})

function isFileToolName(value: string): value is FileToolName {
  return value === 'read_file' || value === 'write_file' || value === 'edit_file'
}

function formatFileToolName(toolName: FileToolName): string {
  const labels: Record<FileToolName, string> = {
    read_file: '读取文件',
    write_file: '写入文件',
    edit_file: '编辑文件'
  }

  return labels[toolName]
}

function formatFileToolStatus(status: FileToolActivity['status']): string {
  const labels: Record<FileToolActivity['status'], string> = {
    running: '执行中',
    completed: '已完成',
    failed: '失败'
  }

  return labels[status]
}

function getRelativePath(args?: Record<string, unknown>): string {
  if (!args) {
    return '未提供相对路径'
  }

  const value = args.relativePath ?? args.path ?? args.filePath ?? args.targetPath

  if (typeof value !== 'string' || !value.trim()) {
    return '未提供相对路径'
  }

  const normalizedPath = value.trim()
  const workspacePath = activeWorkspace.value.workspacePath?.replace(/\/$/, '')

  return workspacePath && normalizedPath.startsWith(`${workspacePath}/`)
    ? normalizedPath.slice(workspacePath.length + 1)
    : normalizedPath
}
</script>

<template>
  <section class="chat-view">
    <div ref="workspaceLayoutRef" class="chat-workspace-layout">
      <div class="chat-main-column">
        <ChatHeader />
        <div class="message-area">
          <main ref="messageListRef" class="message-list">
            <p v-if="chatHistoryError" class="history-error" role="alert">
              {{ chatHistoryError }}
            </p>

            <p v-if="runtimeError" class="history-error" role="alert">
              {{ runtimeError }}
            </p>

            <AgentLoopStatus @show-changes="showFileDecisions" />
            <ExtensionActivityFeed />

            <section
              v-if="activeFileToolActivities.length"
              class="file-tool-section"
              aria-label="文件工具活动"
            >
              <div
                v-for="activity in activeFileToolActivities"
                :key="activity.id"
                class="file-tool-activity"
                :class="`status-${activity.status}`"
              >
                <FileText :size="15" />
                <div>
                  <strong>{{ formatFileToolName(activity.toolName) }}</strong>
                  <span :title="activity.relativePath">{{ activity.relativePath }}</span>
                </div>
                <small>{{ formatFileToolStatus(activity.status) }}</small>
                <p v-if="activity.error">{{ activity.error }}</p>
              </div>
            </section>

            <template v-for="message in activeMessages" :key="message.id">
              <ChatMessage
                :data-message-id="message.id"
                :message="message"
                :can-retry="
                  !isGenerating &&
                  !hasPendingAgentRun &&
                  !isSavingConversationSetting &&
                  !isSavingOverrides &&
                  message.id === retryableAssistantMessageId
                "
                :can-edit="
                  !isGenerating &&
                  !hasPendingAgentRun &&
                  !isSavingConversationSetting &&
                  !isSavingOverrides &&
                  message.role === 'user'
                "
                :can-delete="!isGenerating"
                :can-branch="!isGenerating && !isBranchingConversation"
                @branch="handleBranchMessage"
                @delete="handleDeleteMessage"
                @edit="handleEditMessage"
                @execute-plan="handleExecutePlan"
                @revise-plan="handleRevisePlan"
                @dismiss-plan="handleDismissPlan"
                @retry="handleRetryMessage"
              />

              <ContextDivider
                v-if="contextDividerSet.has(message.id)"
                :message-id="message.id"
                @remove="handleRemoveContextDivider"
              />

              <ContextCompressionEvent
                v-for="event in contextEventsByMessageId.get(message.id) ?? []"
                :key="event.compressionId"
                :event="event"
              />
            </template>

            <ContextCompressionEvent
              v-for="event in orphanContextEvents"
              :key="event.compressionId"
              :event="event"
            />

            <section
              v-if="activeThinkingCommand"
              class="command-activity-section"
              aria-label="当前执行命令"
            >
              <CommandActivityCard
                :key="activeThinkingCommand.id"
                :job="activeThinkingCommand"
                @open="terminalJobsStore.openJob"
              />
            </section>
          </main>

          <MessageNavigator :messages="activeMessages" :scroll-container="messageListRef" />
        </div>

        <ChatComposer />
      </div>

      <WorkspacePreviewPanel />
      <WorkspaceExplorer />
    </div>

    <TerminalDock />

    <Teleport to="body">
      <div v-if="pendingApproval" class="approval-backdrop">
        <section
          class="approval-dialog"
          role="dialog"
          aria-modal="true"
          aria-labelledby="approval-dialog-title"
          aria-describedby="approval-dialog-description"
        >
          <header class="approval-dialog-header">
            <span class="approval-dialog-icon" aria-hidden="true">
              <ShieldAlert :size="20" />
            </span>
            <div>
              <h2 id="approval-dialog-title">{{ approvalTitle }}</h2>
              <p id="approval-dialog-description">
                {{ approvalModeDescription }}
              </p>
            </div>
          </header>

          <dl class="approval-context">
            <div>
              <dt>工具</dt>
              <dd>
                <FileText v-if="pendingFileToolName" :size="14" />
                <Plug v-else-if="isMcpApproval" :size="14" />
                <Terminal v-else :size="14" />
                {{ approvalDisplayTool }}
              </dd>
            </div>
            <div>
              <dt>审批模式</dt>
              <dd>{{ approvalModeLabel }}</dd>
            </div>
            <div>
              <dt>工作区</dt>
              <dd :title="approvalWorkspaceLabel">{{ approvalWorkspaceLabel }}</dd>
            </div>
            <div v-if="pendingFileToolName">
              <dt>相对路径</dt>
              <dd :title="approvalRelativePath">{{ approvalRelativePath }}</dd>
            </div>
          </dl>

          <p class="approval-risk"><ShieldAlert :size="15" /> {{ approvalRiskDescription }}</p>

          <div class="approval-command">
            <span>{{ pendingFileToolName ? '操作详情' : '准备执行' }}</span>
            <pre>{{ approvalSafeSubject }}</pre>
          </div>

          <p v-if="isMcpApproval" class="approval-risk">
            <ShieldAlert :size="15" /> MCP 外部工具始终受权限规则约束；高风险操作即使在 YOLO
            模式下也必须二次确认。
          </p>

          <div v-if="!pendingMcpDecision" class="approval-dialog-actions">
            <button
              type="button"
              class="danger"
              :disabled="!canUseAi || Boolean(resolvingApprovalId)"
              @click="handleResolveApproval(pendingApproval, 'deny')"
            >
              <X :size="15" />
              拒绝
            </button>
            <button
              type="button"
              :disabled="!canUseAi || Boolean(resolvingApprovalId)"
              @click="handleResolveApproval(pendingApproval, 'allow_conversation')"
            >
              <Clock :size="15" />
              本会话允许
            </button>
            <button
              type="button"
              :disabled="!canUseAi || Boolean(resolvingApprovalId)"
              @click="handleResolveApproval(pendingApproval, 'allow_workspace')"
            >
              <ShieldCheck :size="15" />
              工作区允许
            </button>
            <button
              type="button"
              class="primary"
              :disabled="!canUseAi || Boolean(resolvingApprovalId)"
              @click="handleResolveApproval(pendingApproval, 'allow_once')"
            >
              <Check :size="15" />
              允许一次
            </button>
          </div>
          <div v-else class="mcp-confirmation" role="alert">
            <p>请再次确认允许此 MCP 工具操作。服务端仍会执行工作区、沙箱与内置拒绝检查。</p>
            <div class="approval-dialog-actions">
              <button type="button" @click="pendingMcpDecision = null">返回</button>
              <button
                type="button"
                class="primary"
                :disabled="!canUseAi || Boolean(resolvingApprovalId)"
                @click="handleResolveApproval(pendingApproval, pendingMcpDecision, true)"
              >
                <ShieldCheck :size="15" /> 二次确认允许
              </button>
            </div>
          </div>
        </section>
      </div>
    </Teleport>
  </section>
</template>

<style scoped>
.chat-view {
  display: grid;
  min-width: 0;
  min-height: 0;
  height: 100%;
  grid-template-rows: auto minmax(0, 1fr) auto;
  overflow: hidden;
  background: var(--ui-bg);
}

.chat-workspace-layout {
  position: relative;
  display: grid;
  min-width: 0;
  min-height: 0;
  height: 100%;
  grid-template-columns: minmax(0, 1fr) auto auto;
  overflow: hidden;
}

.chat-main-column {
  display: grid;
  min-width: 0;
  min-height: 0;
  height: 100%;
  grid-template-rows: minmax(0, 1fr) auto;
  overflow: hidden;
}

.message-area {
  position: relative;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}

.message-list {
  display: flex;
  height: 100%;
  min-width: 0;
  min-height: 0;
  flex-direction: column;
  gap: 14px;
  overflow: auto;
  padding: clamp(16px, 2.6vw, 24px);
}

.history-error {
  margin: 0;
  border: 1px solid rgba(var(--ui-danger-rgb), 0.28);
  border-radius: 8px;
  background: rgba(var(--ui-danger-rgb), 0.08);
  color: var(--ui-danger);
  font-size: 13px;
  line-height: 1.5;
  padding: 10px 12px;
}

.file-tool-section {
  display: grid;
  gap: 6px;
}

.file-tool-activity {
  display: grid;
  min-width: 0;
  grid-template-columns: 24px minmax(0, 1fr) auto;
  align-items: center;
  gap: 8px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.2);
  border-radius: 8px;
  background: rgba(var(--ui-accent-rgb), 0.06);
  color: var(--ui-secondary);
  padding: 8px 10px;
}

.file-tool-activity > div {
  display: flex;
  min-width: 0;
  gap: 8px;
}

.file-tool-activity strong,
.file-tool-activity span,
.file-tool-activity small {
  overflow: hidden;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.file-tool-activity strong {
  flex: 0 0 auto;
  color: var(--ui-text);
}

.file-tool-activity span {
  color: var(--ui-subtle);
}

.file-tool-activity small {
  color: var(--ui-accent);
}

.file-tool-activity.status-completed small {
  color: var(--ui-success);
}

.file-tool-activity.status-failed {
  border-color: rgba(var(--ui-danger-rgb), 0.34);
}

.file-tool-activity.status-failed small,
.file-tool-activity.status-failed > p {
  color: var(--ui-danger);
}

.file-tool-activity > p {
  grid-column: 2 / -1;
  margin: 0;
  font-size: 12px;
  line-height: 1.45;
}

.approval-backdrop {
  position: fixed;
  z-index: 1000;
  display: grid;
  background: rgba(var(--ui-text-rgb), 0.72);
  inset: 0;
  padding: 20px;
  place-items: center;
}

.approval-dialog {
  display: grid;
  width: min(560px, 100%);
  max-height: min(720px, calc(100vh - 40px));
  gap: 18px;
  overflow: auto;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.42);
  border-radius: 8px;
  background: var(--ui-surface);
  box-shadow: 0 24px 72px rgba(0, 0, 0, 0.46);
  padding: 20px;
}

.approval-dialog-header {
  display: grid;
  grid-template-columns: 40px minmax(0, 1fr);
  align-items: center;
  gap: 12px;
}

.approval-dialog-icon {
  display: grid;
  width: 40px;
  height: 40px;
  border-radius: 8px;
  background: rgba(var(--ui-accent-rgb), 0.14);
  color: var(--ui-accent);
  place-items: center;
}

.approval-dialog-header h2,
.approval-dialog-header p {
  margin: 0;
  letter-spacing: 0;
}

.approval-dialog-header h2 {
  color: var(--ui-text);
  font-size: 17px;
}

.approval-dialog-header p {
  margin-top: 4px;
  color: var(--ui-muted);
  font-size: 12px;
}

.approval-context {
  display: grid;
  margin: 0;
  gap: 8px;
}

.approval-context > div {
  display: grid;
  grid-template-columns: 68px minmax(0, 1fr);
  align-items: center;
  gap: 10px;
}

.approval-context dt,
.approval-context dd {
  min-width: 0;
  margin: 0;
  font-size: 12px;
}

.approval-context dt {
  color: var(--ui-subtle);
}

.approval-context dd {
  display: inline-flex;
  overflow: hidden;
  align-items: center;
  gap: 6px;
  color: var(--ui-text);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.approval-command {
  display: grid;
  gap: 7px;
}

.approval-risk {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin: 0;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.28);
  border-radius: 8px;
  background: rgba(var(--ui-accent-rgb), 0.08);
  color: var(--ui-accent);
  font-size: 12px;
  line-height: 1.55;
  padding: 10px 12px;
}

.approval-risk svg {
  flex: 0 0 auto;
  margin-top: 2px;
}

.approval-command > span {
  color: var(--ui-subtle);
  font-size: 12px;
}

.approval-command pre {
  overflow: auto;
  max-height: 260px;
  margin: 0;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.2);
  border-radius: 8px;
  background: var(--ui-bg);
  color: var(--ui-text);
  font:
    13px/1.6 ui-monospace,
    SFMono-Regular,
    Menlo,
    Monaco,
    Consolas,
    monospace;
  padding: 14px;
  white-space: pre-wrap;
  word-break: break-word;
}

.approval-dialog-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
}

.mcp-confirmation {
  display: grid;
  gap: 12px;
  border-top: 1px solid rgba(var(--ui-accent-rgb), 0.2);
  padding-top: 12px;
}

.mcp-confirmation > p {
  margin: 0;
  color: var(--ui-accent);
  font-size: 12px;
  line-height: 1.55;
}

.approval-dialog-actions button {
  display: inline-flex;
  min-height: 36px;
  align-items: center;
  justify-content: center;
  gap: 6px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.3);
  border-radius: 8px;
  background: rgba(var(--ui-text-rgb), 0.04);
  color: var(--ui-text);
  cursor: pointer;
  font-size: 12px;
  padding: 0 12px;
}

.approval-dialog-actions button:hover:not(:disabled) {
  border-color: rgba(var(--ui-accent-rgb), 0.62);
  background: rgba(var(--ui-accent-rgb), 0.12);
}

.approval-dialog-actions button.primary {
  border-color: var(--ui-accent);
  background: var(--ui-accent);
  color: var(--ui-bg);
  font-weight: 720;
}

.approval-dialog-actions button.danger {
  border-color: rgba(var(--ui-danger-rgb), 0.42);
  color: var(--ui-danger);
}

.approval-dialog-actions button:disabled {
  cursor: wait;
  opacity: 0.54;
}

@media (max-width: 620px) {
  .approval-dialog-actions button {
    flex: 1 1 calc(50% - 4px);
  }
}

.chat-main-column {
  container-type: inline-size;
}
.message-list {
  gap: 22px;
  padding: 24px clamp(12px, 4cqw, 46px);
}
.message-list > * {
  flex-shrink: 0;
}
@media (max-width: 680px) {
  .message-list {
    padding: 16px 12px;
  }
}

.chat-workspace-layout {
  display: flex;
}
.chat-main-column {
  flex: 1;
  width: 0;
}

.chat-view {
  grid-template-rows: minmax(0, 1fr) auto;
}
.chat-main-column {
  grid-template-rows: auto minmax(0, 1fr) auto;
}
</style>
