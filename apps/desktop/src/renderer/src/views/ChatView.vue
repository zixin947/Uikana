<script setup lang="ts">
import { Check, FileText, Plug, RefreshCw, ShieldAlert, Terminal, X } from '@lucide/vue'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useInterfaceStore } from '../stores/interface'
import { useChatStore } from '../stores/chat'
import { useRagStore } from '../stores/rag'
import { useServicesStore } from '../stores/services'
import { useExtensionsStore } from '../stores/extensions'
import type { AgentApproval, AgentRun, ApprovalDecision, FileToolName } from '../stores/chat'
import ChatHeader from '../components/chat/ChatHeader.vue'
import MessageFrame from '../components/chat/MessageFrame.vue'
import ChatMessage from '../components/chat/ChatMessage.vue'
import ChatComposer from '../components/chat/ChatComposer.vue'
import ContextDivider from '../components/chat/ContextDivider.vue'
import MessageNavigator from '../components/chat/MessageNavigator.vue'
import TerminalDock from '../components/terminal/TerminalDock.vue'
import WorkspaceExplorer from '../components/workspace/WorkspaceExplorer.vue'
import WorkspacePreviewPanel from '../components/workspace/WorkspacePreviewPanel.vue'
import AgentTurn from '../components/chat/AgentTurn.vue'
import RunInputComposer from '../components/chat/RunInputComposer.vue'
import QuestionCard from '../components/chat/QuestionCard.vue'
import SelectionQuote from '../components/chat/SelectionQuote.vue'
import { buildTurnBlocks, countSteps, groupTurnItems } from '../lib/agentTurn'
import { useDialogFocus } from '../lib/useDialogFocus'
import { useMessageScroll } from '../lib/useMessageScroll'
import { sanitizeExtensionText } from '../stores/extensions'
import { permissionModes } from '../lib/agentPermissionMode'

const ui = useInterfaceStore()
const workspaceLayoutRef = ref<HTMLElement | null>(null)
let layoutObserver: ResizeObserver | null = null

const chatStore = useChatStore()
const ragStore = useRagStore()
const servicesStore = useServicesStore()
const extensionsStore = useExtensionsStore()
const { businessReady, canUseAi } = storeToRefs(servicesStore)
const { isSavingConversationSetting } = storeToRefs(ragStore)
const { isSavingOverrides } = storeToRefs(extensionsStore)

const {
  activeAgentRuns,
  activeApprovals,
  activeQuestion,
  activeConversationId,
  activePersistedConversationId,
  activeMessages,
  activeWaitingReplyId,
  activeToolApprovalMode,
  activeWorkspace,
  chatHistoryError,
  isBranchingConversation,
  isGenerating,
  hasPendingAgentRun,
  runtimeError
} = storeToRefs(chatStore)

watch(
  [activePersistedConversationId, businessReady, () => servicesStore.snapshot?.generation],
  ([conversationId, ready]) => {
    if (conversationId && ready) void chatStore.loadAgentRuns(conversationId)
  },
  { immediate: true }
)

// 每个回合挂到它产生的助手回复上，过程与正文一起显示；还没有回复的回合跟在触发消息后，
// 找不到触发消息的排在末尾。
const sortedRuns = computed(() =>
  activeAgentRuns.value
    .slice()
    .sort((left, right) => (left.createdAt ?? 0) - (right.createdAt ?? 0))
)
const runPlacement = computed(() => {
  const messages = activeMessages.value
  const index = new Map(messages.map((message, position) => [message.id, position]))
  const linked = new Map<string, string>()
  for (const message of messages) {
    if (message.completedRunId && !linked.has(message.completedRunId))
      linked.set(message.completedRunId, message.id)
  }
  const byAssistant = new Map<string, AgentRun>()
  const byMessage = new Map<string, AgentRun[]>()
  const orphans: AgentRun[] = []
  for (const run of sortedRuns.value) {
    let assistant = linked.get(run.id)
    const trigger = run.triggerMessageId ? index.get(run.triggerMessageId) : undefined
    if (!assistant && trigger !== undefined) {
      for (let i = trigger + 1; i < messages.length; i++) {
        const message = messages[i]
        if (message.role === 'user') break
        if (message.role === 'assistant') {
          assistant = message.id
          break
        }
      }
    }
    if (assistant) {
      byAssistant.set(assistant, run)
      continue
    }
    if (!run.steps?.length && !isLiveRun(run) && run.status !== 'completed') continue
    if (trigger !== undefined) {
      const id = messages[trigger].id
      byMessage.set(id, [...(byMessage.get(id) ?? []), run])
    } else {
      orphans.push(run)
    }
  }
  return { byAssistant, byMessage, orphans }
})

function isLiveRun(run: AgentRun | undefined | null): boolean {
  return run?.status === 'running' || run?.status === 'waiting_approval'
}

function runOnlyTurn(run: AgentRun): {
  process: ReturnType<typeof groupTurnItems>
  steps: number
  missingReply: boolean
} {
  const process = groupTurnItems(buildTurnBlocks('', '', run.steps ?? []))
  return { process, steps: countSteps(process), missingReply: run.status === 'completed' }
}

function showFileDecisions(): void {
  ui.explorerOpen = true
  ui.explorerTab = 'changes'
  void nextTick(() =>
    document.getElementById('file-change-review')?.scrollIntoView({ block: 'start' })
  )
}

const contextDividerSet = computed(() => new Set(chatStore.activeContextDividers ?? []))
const messageListRef = ref<HTMLElement | null>(null)
const { onScroll: onMessageScroll } = useMessageScroll(messageListRef, activeMessages)
const approvalDialogRef = ref<HTMLElement | null>(null)
const resolvingApprovalId = ref('')
const pendingApproval = computed(
  () => activeApprovals.value.find((approval) => approval.status === 'pending') ?? null
)
const approvalOpen = computed(() => Boolean(pendingApproval.value))
// Escape 不替用户作出审批决定。
useDialogFocus(approvalDialogRef, approvalOpen, () => {})
const approvalMode = computed(() => permissionModes[activeToolApprovalMode.value])
const isExtensionApproval = computed(() => pendingApproval.value?.tool === 'install_extension')
// 项目记忆的写入和删除：用户偏好、全局记忆、修改已有记忆需要确认。
const memoryApproval = computed<'remember' | 'forget' | null>(() => {
  const tool = pendingApproval.value?.tool
  return tool === 'remember' || tool === 'forget' ? tool : null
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

  if (pendingApproval.value?.tool === 'exit_plan_mode') return '确认计划并开始执行？'
  if (isExtensionApproval.value) return '安装全局扩展？'
  if (memoryApproval.value === 'remember') return '允许 Agent 记住这条信息？'
  if (memoryApproval.value === 'forget') return '允许 Agent 删除这条记忆？'
  return pendingApproval.value?.provider === 'mcp'
    ? '允许调用外部 MCP 工具？'
    : pendingFileToolName.value
      ? titles[pendingFileToolName.value]
      : '允许 Agent 运行命令？'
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

  if (isExtensionApproval.value) {
    return '扩展将添加到设置中的全局目录，可供后续 Agent 回合使用。请核对来源与版本。'
  }
  if (memoryApproval.value) {
    return pendingApproval.value?.args?.scope === 'global'
      ? '这条记忆对所有项目生效。之后可在项目菜单的「项目记忆」中查看、修改或删除。'
      : '记忆保存在当前项目，之后的会话会参考。可在项目菜单的「项目记忆」中查看、修改或删除。'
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
  if (isExtensionApproval.value) return '扩展安装'
  if (memoryApproval.value) return '项目记忆'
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
  const args = pendingApproval.value.args ?? {}
  if (memoryApproval.value === 'remember') {
    return [args.title || args.name, args.description, args.body]
      .filter((part) => typeof part === 'string' && part.trim())
      .join('\n\n')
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
onMounted(() => {
  layoutObserver = new ResizeObserver((entries) => {
    ui.workbenchWidth = entries[0]?.contentRect.width ?? window.innerWidth
  })
  if (workspaceLayoutRef.value) layoutObserver.observe(workspaceLayoutRef.value)
})

onBeforeUnmount(() => {
  layoutObserver?.disconnect()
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

// 取消指定消息后的上下文分隔线，不删除历史消息。
function handleRemoveContextDivider(messageId: string): void {
  chatStore.removeContextDivider(messageId)
}

async function handleResolveApproval(
  approval: AgentApproval,
  decision: ApprovalDecision
): Promise<void> {
  if (!canUseAi.value || resolvingApprovalId.value) {
    return
  }

  resolvingApprovalId.value = approval.id
  try {
    await chatStore.resolveApproval(approval, decision)
  } finally {
    resolvingApprovalId.value = ''
  }
}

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
          <main ref="messageListRef" class="message-list" @scroll.passive="onMessageScroll">
            <p v-if="chatHistoryError" class="history-error" role="alert">
              {{ chatHistoryError }}
            </p>

            <p v-if="runtimeError" class="history-error" role="alert">
              {{ runtimeError }}
            </p>

            <p v-if="chatStore.agentRunsError" class="history-error" role="alert">
              {{ chatStore.agentRunsError }}
              <button type="button" aria-label="刷新回合" @click="chatStore.loadAgentRuns()">
                <RefreshCw :size="14" />
              </button>
            </p>
            <section
              v-if="!activeMessages.length && !chatStore.isLoadingChatHistory"
              class="chat-welcome"
              aria-label="新会话欢迎页"
            >
              <span class="welcome-mark">U</span>
              <h1>从一个想法开始</h1>
              <p>
                {{
                  activeWorkspace.workspacePath
                    ? `工作文件夹 · ${activeWorkspace.workspaceName || activeWorkspace.workspacePath.split('/').at(-1) || activeWorkspace.workspacePath}`
                    : '当前会话使用隔离的只读目录。'
                }}
              </p>
              <div>
                <button
                  type="button"
                  @click="chatStore.draft = '请先了解当前项目的结构，概括关键模块。'"
                >
                  了解项目</button
                ><button type="button" @click="chatStore.draft = '请帮我分析一个问题：'">
                  分析问题</button
                ><button type="button" @click="ui.explorerOpen = true">查看文件</button>
              </div>
              <small>
                <span>@ 引用文件</span>
                <span>/ 使用 Skill</span>
                <span># 引用 MCP 工具</span>
              </small>
            </section>

            <div
              v-if="activeMessages.length || runPlacement.orphans.length"
              class="message-history"
            >
              <MessageFrame
                v-for="(message, index) in activeMessages"
                :key="activeConversationId + ':' + message.id"
                :message="message"
                :container="messageListRef"
                :eager="
                  activeMessages.length <= 32 ||
                  index >= activeMessages.length - 6 ||
                  !!runPlacement.byMessage.get(message.id)?.some(isLiveRun) ||
                  isLiveRun(runPlacement.byAssistant.get(message.id))
                "
              >
                <ChatMessage
                  :message="message"
                  :conversation-id="activeConversationId"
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
                  :run="runPlacement.byAssistant.get(message.id) ?? null"
                  :live="isLiveRun(runPlacement.byAssistant.get(message.id))"
                  :waiting-for-reply="message.id === activeWaitingReplyId"
                  :thought-timings="chatStore.thoughtTimings.get(message.id)"
                  @branch="handleBranchMessage"
                  @delete="handleDeleteMessage"
                  @edit="handleEditMessage"
                  @retry="handleRetryMessage"
                  @changes="showFileDecisions"
                />

                <div
                  v-for="run in runPlacement.byMessage.get(message.id) ?? []"
                  :key="run.id"
                  class="standalone-turn"
                >
                  <AgentTurn
                    :run="run"
                    v-bind="runOnlyTurn(run)"
                    :live="isLiveRun(run)"
                    @changes="showFileDecisions"
                  />
                  <RunInputComposer v-if="run.status === 'running'" :run-id="run.id" />
                </div>

                <ContextDivider
                  v-if="contextDividerSet.has(message.id)"
                  :message-id="message.id"
                  @remove="handleRemoveContextDivider"
                />
              </MessageFrame>

              <div v-for="run in runPlacement.orphans" :key="run.id" class="standalone-turn">
                <AgentTurn
                  :run="run"
                  v-bind="runOnlyTurn(run)"
                  :live="isLiveRun(run)"
                  @changes="showFileDecisions"
                />
                <RunInputComposer v-if="run.status === 'running'" :run-id="run.id" />
              </div>
            </div>
          </main>

          <MessageNavigator :messages="activeMessages" :scroll-container="messageListRef" />
        </div>

        <QuestionCard v-if="activeQuestion" :question="activeQuestion" />
        <ChatComposer @rewind="showFileDecisions" />
      </div>

      <WorkspacePreviewPanel />
      <WorkspaceExplorer />
    </div>

    <TerminalDock v-if="ui.commandActivityOpen && ui.activePage === 'chat'" />
    <SelectionQuote />
    <Teleport to="body">
      <div v-if="pendingApproval" class="approval-backdrop">
        <section
          ref="approvalDialogRef"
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
                {{ approvalMode.description }}
              </p>
            </div>
          </header>

          <dl class="approval-context">
            <pre
              v-if="pendingApproval.tool === 'exit_plan_mode' && pendingApproval.args?.plan"
              class="approval-native-plan"
              >{{ pendingApproval.args.plan }}</pre>
            <div>
              <dt>工具</dt>
              <dd>
                <FileText v-if="pendingFileToolName" :size="14" />
                <Plug v-else-if="isMcpApproval || isExtensionApproval" :size="14" />
                <Terminal v-else :size="14" />
                {{ approvalDisplayTool }}
              </dd>
            </div>
            <div>
              <dt>权限模式</dt>
              <dd>{{ approvalMode.label }}</dd>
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
            <span>{{
              isExtensionApproval
                ? '安装来源'
                : memoryApproval
                  ? '记忆内容'
                  : pendingFileToolName
                    ? '操作详情'
                    : '准备执行'
            }}</span>
            <pre>{{ approvalSafeSubject }}</pre>
          </div>

          <p v-if="isMcpApproval" class="approval-risk">
            <ShieldAlert :size="15" /> 外部 MCP 工具按内核 权限和已登记规则执行。
          </p>

          <div class="approval-dialog-actions">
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
              v-if="pendingApproval.allowAlways"
              type="button"
              :disabled="!canUseAi || Boolean(resolvingApprovalId)"
              @click="handleResolveApproval(pendingApproval, 'allow_conversation')"
            >
              本会话始终允许
            </button>
            <button
              type="button"
              class="primary"
              :disabled="!canUseAi || Boolean(resolvingApprovalId)"
              @click="handleResolveApproval(pendingApproval, 'allow_once')"
            >
              <Check :size="15" />
              {{
                isExtensionApproval
                  ? '确认安装'
                  : pendingApproval.tool === 'exit_plan_mode'
                    ? '确认并执行'
                    : '允许一次'
              }}
            </button>
          </div>
        </section>
      </div>
    </Teleport>
  </section>
</template>

<style scoped>
.standalone-turn {
  align-self: center;
  width: min(100%, 900px);
  padding: 10px 4px 0;
}
.approval-native-plan {
  max-height: 240px;
  overflow: auto;
  white-space: pre-wrap;
  user-select: text;
}
.chat-welcome {
  display: grid;
  justify-items: center;
  gap: 14px;
  margin: auto 0;
  padding: 32px 16px;
  text-align: center;
}
.welcome-mark {
  width: 44px;
  height: 44px;
  display: grid;
  place-items: center;
  border: 1px solid var(--ui-border);
  border-radius: 14px;
  color: var(--ui-text);
  font-size: 22px;
}
.chat-welcome h1 {
  font-size: 22px;
  letter-spacing: -0.5px;
  font-weight: 500;
  margin: 4px 0 0;
}
.chat-welcome p {
  color: var(--ui-muted);
  font-size: 12px;
  margin: 0;
  overflow-wrap: anywhere;
}
.chat-welcome small {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 4px 12px;
  color: var(--ui-note);
  font-size: 12px;
}
.chat-welcome small span {
  text-wrap: balance;
}
.chat-welcome > div {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
  justify-content: center;
}
.chat-welcome button {
  background: var(--ui-surface);
  border: 1px solid var(--ui-border);
  border-radius: 8px;
  color: var(--ui-text);
  font: inherit;
  font-size: 12px;
  padding: 8px 12px;
  cursor: pointer;
}
.chat-welcome button:hover {
  background: var(--ui-hover);
}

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
  background: var(--ui-overlay);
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
.message-history {
  display: flex;
  flex-direction: column;
  gap: inherit;
  overflow-anchor: none;
  min-width: 0;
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
.chat-main-column:has(> .question-card) {
  grid-template-rows: auto minmax(0, 1fr) auto auto;
}
.chat-main-column:has(> .question-card) > .composer {
  max-height: min(38dvh, 240px);
}
</style>
