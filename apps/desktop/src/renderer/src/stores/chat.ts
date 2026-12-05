import { useComposerDraftsStore } from './composerDrafts'
import { useRunOptionsStore } from './runOptions'
import type { ProjectCheckStatus, RunOptionsIn } from './runOptions'
import type { ComposerDraft, ImageDraft } from './composerDrafts'
import {
  ComposerMaterialError,
  composerTextMaterials,
  textAttachmentSize
} from '../lib/composerContext'
import {
  acceptsRunInput,
  canResumeClarification,
  clarificationTicket,
  isUuid,
  mergeInputReceipt,
  parseInputReceipt,
  validRunInputText
} from './agentHarness'
import type { RunInputDraft, RunInputIn, RunInputReceiptOut } from './agentHarness'
import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { defineStore } from 'pinia'
import { useSettingsStore } from './settings'
import { useFileChangesStore } from './fileChanges'
import { useServicesStore } from './services'
import { canStartChatGeneration, useRagStore } from './rag'
import type { RagCitation } from './rag'
import { createToolSettingsRequestRegistry } from './toolSettingsRequests'
import { createSkillIdsRequest, useExtensionsStore } from './extensions'
import {
  ChatStreamError,
  contextBudgetErrorMessage,
  formatChatStreamError,
  isContextBudgetError
} from './chatErrors'
import { useTerminalJobsStore } from './terminalJobs'
import { isCompactCommand, useContextCompressionStore } from './contextCompression'
import {
  agentLoopErrorMessage,
  agentLoopRunStatus,
  compareAgentLoop,
  normalizeAgentLoop
} from './agentLoop'
import type { AgentLoopSummaryOut } from './agentLoop'

export type MessageRole = 'system' | 'user' | 'assistant'
export type ContextLength = 0 | 5 | 10 | 15 | 20 | 'infinite'
export type ToolApprovalMode = 'ask' | 'auto' | 'yolo'
export type CollaborationMode = 'chat' | 'plan' | 'goal'
export type GoalStatus = 'idle' | 'running' | 'waiting_confirmation' | 'blocked' | 'completed'
export type PlanStatus = 'pending' | 'accepted' | 'dismissed'
export type PersistedPlanStatus = 'pending' | 'confirmed' | 'revising' | 'exited'
export type WorkspaceAccessStatus = 'unknown' | 'ok' | 'missing' | 'denied' | 'partial'
export type FileToolName = 'read_file' | 'write_file' | 'edit_file'
export type ApprovalStatus = 'pending' | 'resolved' | 'expired' | 'interrupted'
export type ApprovalDecision = 'allow_once' | 'allow_conversation' | 'allow_workspace' | 'deny'
type ApprovalApiDecision = 'approved' | 'denied'
type ApprovalDecisionScope = 'once' | 'conversation' | 'workspace' | null
export type AgentRunStatus =
  | 'running'
  | 'waiting_host'
  | 'waiting_approval'
  | 'waiting_confirmation'
  | 'completed'
  | 'failed'
  | 'cancelled'
  | 'interrupted'
export type CommandJobStatus = 'running' | 'succeeded' | 'failed' | 'killed' | 'interrupted'

export interface TextFileAttachment {
  id?: string
  name: string
  size: number
  content?: string
}

export interface WorkspaceContextReference {
  kind: 'file' | 'directory'
  path: string
  name: string
}

interface SelectedTextFile {
  path: string
  name: string
  size: number
}

interface AttachmentOut {
  id: string
  name: string
  size: number
  createdAt: number
}

export interface ChatMessage {
  id: string
  role: MessageRole
  content: string
  thinking?: string
  createdAt: number
  attachments?: TextFileAttachment[]
  imageAttachmentIds?: string[]
  workspaceReferences?: WorkspaceContextReference[]
  ragCitations?: RagCitation[]
  planStatus?: PlanStatus
  planId?: string
  completedRunId?: string
}

export interface PlanOut {
  id: string
  conversationId: string
  sourceMessageId?: string | null
  assistantMessageId?: string | null
  status: PersistedPlanStatus
  revision: number
  contentMarkdown: string
  managedGoal?: boolean
  createdAt: number
  updatedAt: number
  confirmedAt?: number | null
  exitedAt?: number | null
}

export interface GoalTodo {
  id: string
  text: string
  status: 'pending' | 'in_progress' | 'completed' | 'blocked'
}

export interface GoalEvidence {
  id: string
  kind: 'verification' | 'diff' | 'files' | 'manual'
  summary: string
  command?: string | null
  paths: string[]
  createdAt: number
}

export interface GoalRuntimeState {
  summary: string
  todos: GoalTodo[]
  evidence: string[]
  evidenceDetails: GoalEvidence[]
  verificationStatus: 'unknown' | 'pending' | 'passed' | 'failed'
  updatedAt: number
}

export interface GoalOut extends GoalRuntimeState {
  id: string
  conversationId: string
  status: GoalStatus
  userPrompt: string
  createdAt: number
  completedAt?: number | null
  stoppedAt?: number | null
}

export interface Conversation {
  id: string
  title: string
  createdAt: number
  updatedAt: number
  contextLength: ContextLength
  folderId: string | null
  workspaceId?: string | null
  workspacePath?: string | null
  workspacePlatform?: string | null
  toolApprovalMode?: ToolApprovalMode
  ragEnabled?: boolean
  collaborationMode?: CollaborationMode
  goalText?: string | null
  goalStatus?: GoalStatus
}

export type ConversationFolderKind = 'manual' | 'workspace'

export interface ConversationFolder {
  id: string
  name: string
  createdAt: number
  updatedAt: number
  kind: ConversationFolderKind
  workspaceId?: string | null
  workspacePath?: string | null
  missing?: boolean
}

type SseEventType = 'message' | 'delta' | 'done' | 'error' | 'abort'

interface ChatStreamPayload {
  event: SseEventType
  data: unknown
}

interface ChatStreamErrorPayload {
  message?: string
  code?: string
  detail?: unknown
}

interface ChatStreamDonePayload {
  status?: string
  runId?: string
  planId?: string
  loop?: AgentLoopSummaryOut | null
}

interface AgentRuntimeOwner {
  conversationId: string
  generation: number
}

interface SendDraftOptions {
  skillIds?: string[]
  collaborationMode?: CollaborationMode
  planId?: string
  followUpMessageId?: string
  admitted?: RunOptionsIn
  goalPlanning?: boolean
  goalPlannerModel?: string
  renewal?: { requestId: string; expectedRevision: number }
}

interface ConversationsOut {
  conversations: Conversation[]
  folders?: ConversationFolder[]
  activeConversationId: string | null
}

interface MessagesOut {
  messages: ChatMessage[]
  contextDividers?: string[]
  contextEvents?: unknown[]
}

interface BranchConversationOut {
  conversation: Conversation
  messages: ChatMessage[]
  contextDividers?: string[]
  sourceConversationId: string
  sourceMessageId: string
  folder?: ConversationFolder | null
  sourceConversation?: Conversation
}

interface MessagePayload {
  id: string
  role: MessageRole
  content: string
  thinking?: string
  completedRunId?: string
  createdAt: number
  attachments?: { name: string; size: number; content: string }[]
  imageAttachmentIds?: string[]
}

interface ApiErrorPayload {
  message?: string
  code?: string
  detail?: unknown
}

interface WorkspaceSelection {
  path: string
  name?: string
}

export interface WorkspaceOut {
  workspaceId?: string | null
  workspaceName?: string | null
  workspacePath: string | null
  workspacePlatform?: string | null
  folderId?: string | null
  missing?: boolean
  accessStatus?: WorkspaceAccessStatus
  runtimeOwner?: string | null
  accessCheckedAt?: number | null
  accessErrorCode?: string | null
}

interface WorkspaceAccessOut {
  conversationId: string
  workspaceId: string | null
  workspacePath: string | null
  accessStatus: WorkspaceAccessStatus
  runtimeOwner: string | null
  checkedAt: number
  errorCode: string | null
  message: string | null
}

interface ToolSettingsOut {
  toolApprovalMode: ToolApprovalMode
}

export interface AgentApproval {
  id: string
  runId: string
  tool: string
  subject: string
  args?: Record<string, unknown>
  approvalScope?: 'once'
  teamProjectId?: string
  provider?: 'builtin' | 'mcp'
  mcpServerId?: string
  mcpServerName?: string
  mcpOriginalToolName?: string
  status: ApprovalStatus
  createdAt?: number
  resolvedAt?: number | null
}

export interface AgentRun {
  id: string
  conversationId: string
  status: AgentRunStatus
  error?: string
  createdAt?: number
  updatedAt?: number
  loop?: AgentLoopSummaryOut | null
  finishedAt?: number | null
  cancelRequested?: boolean
  triggerMessageId?: string | null
  inputs?: RunInputReceiptOut[] | null
  projectChecks?: ProjectCheckStatus[] | null
  parentRunId?: string
  turnEnd?: { messageId: string; ordinal: number }
  turnStartMessageId?: string
  subtaskProfile?: string
  subtaskWritable?: boolean
  teamSessionId?: string
  teamProjectId?: string
  teamProjectTitle?: string
  inputEnabled?: boolean
}

export type AgentOperationStatus =
  | 'requested'
  | 'waiting_host'
  | 'waiting_approval'
  | 'running'
  | 'succeeded'
  | 'failed'
  | 'cancelled'
  | 'interrupted'

export interface AgentOperation {
  id: string
  runId: string
  conversationId: string
  operationType: string
  executor: 'ai_runtime' | 'business_api'
  status: AgentOperationStatus
  subjectType?: string | null
  subjectId?: string | null
  childRunIds?: string[]
  approvalId?: string | null
  publicSummary: string
  errorCode?: string | null
  requiresUserAction: boolean
  createdAt: number
  updatedAt: number
  finishedAt?: number | null
}

interface AgentOperationsOut {
  conversationId: string
  items: AgentOperation[]
}

export interface FileToolActivity {
  id: string
  conversationId: string
  runId: string
  toolName: FileToolName
  relativePath: string
  status: 'running' | 'completed' | 'failed'
  errorCode?: string
  error?: string
  updatedAt: number
}

export interface CommandJob {
  id: string
  conversationId: string
  runId?: string
  command: string
  cwd?: string
  status: CommandJobStatus
  output: string
  outputCursor: number
  outputTruncated?: boolean
  exitCode?: number | null
  updatedAt?: number
}

interface CommandJobOutputOut {
  output?: string
  cursor?: number
  outputCursor?: number
  truncated?: boolean
}

interface ApprovalDecisionPayload {
  decision: ApprovalApiDecision
  decisionScope: ApprovalDecisionScope
}

class ApiRequestError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code = ''
  ) {
    super(message)
  }
}

const defaultConversationTitle = '新的会话'
const defaultContextLength: ContextLength = 'infinite'
const contextLengthOptions: ContextLength[] = [0, 5, 10, 15, 20, 'infinite']
const autoTitleCandidates = new Set(['New Chat', '新的会话', 'Uikana Demo', 'Untitled Chat'])
const businessApiBaseUrl = 'http://127.0.0.1:8000'

// 为 Demo 数据创建一个轻量级唯一 ID。
function createId(prefix: string): string {
  return `${prefix}_${Date.now()}_${Math.random().toString(16).slice(2)}`
}

function cloneAttachments(attachments?: TextFileAttachment[]): TextFileAttachment[] | undefined {
  if (!attachments?.length) {
    return undefined
  }

  return attachments.map((attachment) => ({
    ...(attachment.id ? { id: attachment.id } : {}),
    ...(typeof attachment.content === 'string' ? { content: attachment.content } : {}),
    name: attachment.name,
    size: attachment.size
  }))
}

export const useChatStore = defineStore('chat', () => {
  const servicesStore = useServicesStore()
  const runOptions = useRunOptionsStore()
  const ragStore = useRagStore()
  const extensionsStore = useExtensionsStore()
  const terminalJobsStore = useTerminalJobsStore()
  const contextCompressionStore = useContextCompressionStore()
  // 单层会话文件夹列表，排序由侧栏按文件夹与子会话活动时间计算。
  const folders = ref<ConversationFolder[]>([])

  // 左侧会话栏展示的所有聊天会话。
  const conversations = ref<Conversation[]>([])

  // 按会话 ID 分组保存的消息记录。
  const messages = ref<Record<string, ChatMessage[]>>({})
  // 预算拒绝的新消息仍是待发送项；下次发送替换它，不重复收集旧输入与附件。
  const budgetPendingMessageIds = new Map<string, string>()

  // 按会话 ID 保存上下文清除分隔线所在的消息 ID。
  const contextDividers = ref<Record<string, string[]>>({})

  const workspaces = ref<Record<string, WorkspaceOut>>({})
  const toolSettings = ref<Record<string, ToolSettingsOut>>({})
  const agentRuns = ref<Record<string, AgentRun>>({})
  const approvals = ref<Record<string, AgentApproval>>({})
  const agentOperations = ref<Record<string, AgentOperation>>({})
  const pendingAssistantMessageIdsByRun = ref<Record<string, string>>({})
  const plans = ref<Record<string, PlanOut | null>>({})
  const goalStates = ref<Record<string, GoalRuntimeState | null>>({})
  const goalIds = ref<Record<string, string | null>>({})
  const admitting = ref(false)
  const confirming = ref(false)
  const confirmedRun = ref<{ runId: string; checkpointId: string; tag: string } | null>(null)
  const committedGoalMessages = new Map<string, { conversationId: string; messageId: string }>()
  const cancellingRuns = ref<string[]>([])
  let anchorSupport: { generation: number; supported: boolean } | undefined
  let goalReadNumber = 0
  const fileToolActivities = ref<Record<string, FileToolActivity>>({})
  const commandJobs = ref<Record<string, CommandJob>>({})
  const commandJobOrder = ref<Record<string, string[]>>({})
  // 聊天 Thinking 区只展示本轮正在执行的一条命令；完整历史由 Terminal Store 管理。
  const activeThinkingCommandId = ref('')

  // 当前正在聊天面板中展示的会话 ID。
  const activeConversationId = ref<string>('')
  let agentRuntimeGeneration = 0
  let replyRevision = 0
  const runtimeReadControllers = new Set<AbortController>()
  const resumeOwners = new Map<string, AgentRuntimeOwner>()
  const approvalOwners = new Map<string, AgentRuntimeOwner>()
  const finalMessageIdsByRun = new Map<string, string>()
  const pendingHistoryCommitsByRun = new Map<string, () => void>()
  const isLoadingAgentRuns = ref(false)
  const agentRunsError = ref('')
  const resumingRunIds = ref<string[]>([])
  let runListRequest: Promise<void> | null = null
  let historyReadNumber = 0
  const runDetailReads = new Map<string, Promise<boolean>>()
  const inputErrors = ref(new Map<string, string>())
  const postingInputKeys = ref(new Set<string>())
  const sentFollowUps = ref(new Set<string>())
  const inputHistoryPending = ref(false)
  const attachmentPreparation = shallowRef<AbortController | null>(null)
  const isPreparingAttachments = computed(() => Boolean(attachmentPreparation.value))
  let inputBodyRead: { ids: Set<string>; promise: Promise<void> } | null = null
  const clarificationResumes = new Map<string, RunInputReceiptOut>()
  const autoResumedTickets = new Set<string>()

  function captureRuntimeOwner(): AgentRuntimeOwner {
    return { conversationId: activeConversationId.value, generation: agentRuntimeGeneration }
  }

  function ownsRuntime(owner: AgentRuntimeOwner): boolean {
    return (
      owner.conversationId === activeConversationId.value &&
      owner.generation === agentRuntimeGeneration
    )
  }

  function invalidateRuntimeReads(): void {
    agentRuntimeGeneration += 1
    runOptions.setContext(activeConversationId.value)
    admitting.value = false
    confirming.value = false
    confirmedRun.value = null
    goalReadNumber++
    for (const controller of runtimeReadControllers) controller.abort()
    runtimeReadControllers.clear()
    attachmentPreparation.value?.abort()
    attachmentPreparation.value = null
    runListRequest = null
    runDetailReads.clear()
    inputBodyRead = null
    clarificationResumes.clear()
    autoResumedTickets.clear()
    postingInputKeys.value.clear()
    inputErrors.value.clear()
    inputHistoryPending.value = false
    isLoadingAgentRuns.value = false
    agentRunsError.value = ''
    resumingRunIds.value = []
    // 切换上下文只解除当前界面的归属，不向旧 run 发送取消。
    activeChatStreamController = null
    activeChatRunId = null
    isGenerating.value = false
    generationStartedAt.value = null
  }

  watch(
    [
      activeConversationId,
      () => servicesStore.canLoadBusinessData,
      () => servicesStore.snapshot?.generation
    ],
    invalidateRuntimeReads,
    { flush: 'sync' }
  )
  onScopeDispose(invalidateRuntimeReads)

  const composerDrafts = useComposerDraftsStore()
  const draft = computed({
    get: () => composerDrafts.get(activeConversationId.value).text,
    set: (value: string) => {
      composerDrafts.get(activeConversationId.value).text = value
    }
  })
  const selectedContextFiles = computed(
    () => composerDrafts.get(activeConversationId.value).attachments
  )
  // 保留原有单附件消费者的兼容访问，发送采用完整附件列表。
  const selectedContextFile = computed({
    get: () => selectedContextFiles.value[0] ?? null,
    set: (value: TextFileAttachment | null) => {
      composerDrafts.get(activeConversationId.value).attachments = value ? [value] : []
    }
  })
  const pendingWorkspaceReferences = computed({
    get: () => composerDrafts.get(activeConversationId.value).references,
    set: (value: WorkspaceContextReference[]) => {
      composerDrafts.get(activeConversationId.value).references = value
    }
  })

  // 标记系统文件选择器是否正在读取文件。
  const isSelectingContextFile = ref(false)

  // 保存文件选择、类型或大小校验错误。
  const contextFileError = ref('')

  // 标记助手当前是否正在生成回复。
  const isGenerating = ref(false)

  // 当前这一轮生成开始的时间；Composer 用它展示“歌う... 3s”。
  const generationStartedAt = ref<number | null>(null)

  // 标记用户是否主动点击了停止生成，用于区分真实报错和主动中断。
  const isStopRequested = ref(false)

  // 标记聊天记录是否正在从业务 API 读取。
  const isLoadingChatHistory = ref(false)

  // 标记当前是否正在从某条消息创建分支会话，避免重复点击。
  const isBranchingConversation = ref(false)

  const pendingDeleteConversationWithJobs = ref<Conversation | null>(null)

  // 保存聊天持久化读写错误，方便在 UI 上提示。
  const chatHistoryError = ref('')

  const workspaceError = ref('')
  const toolSettingsError = ref('')
  const runtimeError = ref('')
  const isSelectingWorkspace = ref(false)
  const isCheckingWorkspaceAccess = ref(false)
  const savingToolSettingsByConversation = ref<Record<string, boolean>>({})
  const toolSettingsRequestRegistry = createToolSettingsRequestRegistry()
  const isSavingToolSettings = computed(() =>
    activeConversationId.value
      ? Boolean(savingToolSettingsByConversation.value[activeConversationId.value])
      : false
  )

  watch(
    activeConversationId,
    (conversationId) => {
      activeThinkingCommandId.value = ''
      toolSettingsError.value = ''
      const cancelled = toolSettingsRequestRegistry.cancelExcept(conversationId)
      if (!cancelled.length) return
      const next = { ...savingToolSettingsByConversation.value }
      for (const owner of cancelled) delete next[owner.conversationId]
      savingToolSettingsByConversation.value = next
    },
    { flush: 'sync' }
  )

  // 串行化远端写入，避免连续操作时旧请求后完成并覆盖新状态。
  let chatHistoryMutationQueue: Promise<void> = Promise.resolve()

  // 当前流式请求的控制器，用于用户主动停止或组件触发取消。
  let activeChatStreamController: AbortController | null = null
  let activeChatRunId: string | null = null

  // 根据当前会话 ID 找到当前会话对象。
  const activeConversation = computed(() => {
    return conversations.value.find(
      (conversation) => conversation.id === activeConversationId.value
    )
  })

  // 取出当前会话对应的消息列表。
  const activeMessages = computed(() => {
    if (!activeConversationId.value) {
      return []
    }

    return messages.value[activeConversationId.value] ?? []
  })
  const activeAgentRuns = computed(() =>
    Object.values(agentRuns.value)
      .filter((run) => run.conversationId === activeConversationId.value)
      .sort((left, right) => (right.updatedAt ?? 0) - (left.updatedAt ?? 0))
  )
  const optionsRun = computed(() =>
    activeAgentRuns.value.find((r) => r.id === runOptions.current?.currentRunId)
  )
  const restorableTurns = computed(
    () =>
      new Map(
        activeAgentRuns.value.flatMap((run) => {
          if (run.parentRunId) return []
          return [
            ...(run.status === 'completed' && run.turnEnd
              ? [[run.turnEnd.messageId, run.id] as const]
              : []),
            ...(run.finishedAt && run.turnStartMessageId
              ? [[run.turnStartMessageId, run.id] as const]
              : [])
          ]
        })
      )
  )
  const activeGoalId = computed(() => goalIds.value[activeConversationId.value] ?? null)
  const managedGoal = computed(
    () =>
      !!runOptions.current?.autoContinue &&
      (!activeGoalId.value || activeGoalId.value === runOptions.current.goalId)
  )
  const managedConfirmation = computed(() => {
    const run = optionsRun.value
    return (
      managedGoal.value &&
      !!run &&
      run.status === 'waiting_host' &&
      run.loop?.phase === 'waiting_input' &&
      !!run.loop.checkpointId &&
      !clarificationTicket(run) &&
      !run.loop.pendingApprovalIds.length &&
      !run.loop.pendingJobIds.length &&
      !run.loop.pendingChangeIds.length &&
      !run.loop.pendingOperationIds.length &&
      !run.projectChecks?.some((status) => status !== 'passed') &&
      !!runOptions.current &&
      ['waiting', 'paused'].includes(runOptions.current.state) &&
      runOptions.current.goalId === activeGoalId.value &&
      !!runOptions.etag &&
      runOptions.state === 'ready'
    )
  })
  const inputReceiptsByMessage = computed(() => {
    const receipts = new Map<string, RunInputReceiptOut>()
    for (const run of activeAgentRuns.value.filter((entry) => !entry.parentRunId))
      for (const receipt of run.inputs ?? []) receipts.set(receipt.messageId, receipt)
    return receipts
  })
  const activeInputRuns = computed(() => {
    const drafts = composerDrafts.get(activeConversationId.value).runInputs
    return activeAgentRuns.value.filter(
      (run) => acceptsRunInput(run) || drafts.some((item) => item.runId === run.id)
    )
  })
  const hasPendingAgentRun = computed(() =>
    activeAgentRuns.value.some((run) =>
      ['completed', 'failed', 'cancelled', 'interrupted'].includes(run.status)
        ? false
        : run.loop
          ? run.loop.phase !== 'terminal'
          : ['running', 'waiting_host', 'waiting_approval'].includes(run.status)
    )
  )

  const activeContextLength = computed<ContextLength>(() => {
    return activeConversation.value?.contextLength ?? defaultContextLength
  })

  const activeRagEnabled = computed(() => {
    return (
      activeConversation.value?.ragEnabled ?? ragStore.settings?.defaultConversationEnabled ?? true
    )
  })
  const activeCollaborationMode = computed<CollaborationMode>(
    () => activeConversation.value?.collaborationMode ?? 'chat'
  )
  const activeGoalText = computed(() => activeConversation.value?.goalText ?? '')
  const activeGoalStatus = computed<GoalStatus>(
    () => activeConversation.value?.goalStatus ?? 'idle'
  )
  const activePlan = computed(() =>
    activeConversationId.value ? (plans.value[activeConversationId.value] ?? null) : null
  )
  const activeGoalState = computed(() =>
    activeConversationId.value ? (goalStates.value[activeConversationId.value] ?? null) : null
  )

  const activeContextDividers = computed(() => {
    return activeConversationId.value
      ? (contextDividers.value[activeConversationId.value] ?? [])
      : []
  })

  const contextDividerSet = computed(() => new Set(activeContextDividers.value))

  const canClearContext = computed(() => activeMessages.value.length > 0 && !isGenerating.value)

  const activeWorkspace = computed(() => {
    return activeConversationId.value
      ? (workspaces.value[activeConversationId.value] ?? {
          workspaceId: activeConversation.value?.workspaceId ?? null,
          workspacePath: activeConversation.value?.workspacePath ?? null,
          workspacePlatform: activeConversation.value?.workspacePlatform ?? null,
          folderId: activeConversation.value?.folderId ?? null,
          missing: false,
          accessStatus: 'unknown' as const,
          runtimeOwner: null,
          accessCheckedAt: null,
          accessErrorCode: null
        })
      : {
          workspaceId: null,
          workspacePath: null,
          workspacePlatform: null,
          folderId: null,
          missing: false,
          accessStatus: 'unknown' as const,
          runtimeOwner: null,
          accessCheckedAt: null,
          accessErrorCode: null
        }
  })

  const activeToolApprovalMode = computed<ToolApprovalMode>(() => {
    if (!activeConversationId.value) {
      return 'ask'
    }

    return (
      toolSettings.value[activeConversationId.value]?.toolApprovalMode ??
      activeConversation.value?.toolApprovalMode ??
      'ask'
    )
  })

  const activeCommandJobs = computed(() => {
    const conversationId = activeConversationId.value
    const ids = conversationId ? (commandJobOrder.value[conversationId] ?? []) : []

    return ids.map((id) => commandJobs.value[id]).filter((job): job is CommandJob => Boolean(job))
  })

  const activeApprovals = computed(() => {
    return Object.values(approvals.value).filter(
      (approval) => agentRuns.value[approval.runId]?.conversationId === activeConversationId.value
    )
  })

  const activeFileToolActivities = computed(() => {
    return Object.values(fileToolActivities.value)
      .filter((activity) => activity.conversationId === activeConversationId.value)
      .sort((left, right) => right.updatedAt - left.updatedAt)
      .slice(0, 6)
  })

  // 粗略估算当前正在生成内容的 token 数，Demo 阶段用于状态条展示。
  const generatedTokenCount = computed(() => {
    if (!isGenerating.value) {
      return 0
    }

    const latestAssistantMessage = [...activeMessages.value]
      .reverse()
      .find((message) => message.role === 'assistant')

    if (!latestAssistantMessage) {
      return 0
    }

    return estimateTokenCount(latestAssistantMessage.content)
  })

  // 创建一个新会话，并立即切换到这个新会话。
  function createConversation(
    folderId: string | null = null,
    title = defaultConversationTitle
  ): void {
    const now = Date.now()
    const conversation: Conversation = {
      id: createId('conv'),
      title,
      createdAt: now,
      updatedAt: now,
      contextLength: defaultContextLength,
      folderId
    }

    conversations.value.unshift(conversation)
    messages.value[conversation.id] = []
    contextDividers.value[conversation.id] = []
    activeConversationId.value = conversation.id
    pendingWorkspaceReferences.value = []

    queueChatHistoryMutation(async () => {
      const savedConversation = await createConversationRemote(conversation)
      upsertConversation(normalizeConversation(savedConversation))
      await saveDesktopStateRemote(conversation.id)
    }, '创建会话失败')
  }

  // 切换聊天面板到一个已经存在的会话。
  function selectConversation(conversationId: string): void {
    activeConversationId.value = conversationId
    queueChatHistoryMutation(async () => {
      await saveDesktopStateRemote(conversationId)
    }, '保存当前会话失败')
    void loadMessagesForConversation(conversationId, true)
    void loadRuntimeStateForConversation(conversationId)
    void loadActivePlanForConversation(conversationId)
    void loadActiveGoalForConversation(conversationId)
  }

  // 重命名会话标题；如果标题为空，则使用默认标题。
  function renameConversation(conversationId: string, title: string): void {
    const conversation = conversations.value.find((item) => item.id === conversationId)

    if (!conversation) {
      return
    }

    conversation.title = title.trim() || 'Untitled Chat'
    conversation.updatedAt = Date.now()

    queueChatHistoryMutation(async () => {
      await updateConversationRemote(conversationId, {
        title: conversation.title,
        updatedAt: conversation.updatedAt
      })
    }, '重命名会话失败')
  }

  // 删除一个会话，并在必要时切换到下一个可用会话。
  async function deleteConversation(
    conversationId: string,
    options: { confirmTerminateJobs?: boolean } = {}
  ): Promise<void> {
    const targetConversation = conversations.value.find(
      (conversation) => conversation.id === conversationId
    )

    if (!targetConversation) {
      return
    }

    try {
      await deleteConversationRemote(conversationId, Boolean(options.confirmTerminateJobs))
      removeConversationLocal(conversationId)
      pendingDeleteConversationWithJobs.value = null
      await saveDesktopStateRemote(activeConversationId.value || null)

      if (conversations.value.length === 0) {
        createConversation()
        return
      }

      if (activeConversationId.value) {
        void loadMessagesForConversation(activeConversationId.value)
        void loadRuntimeStateForConversation(activeConversationId.value)
      }
    } catch (error) {
      if (
        error instanceof ApiRequestError &&
        error.status === 409 &&
        error.code === 'conversation_has_running_jobs'
      ) {
        pendingDeleteConversationWithJobs.value = targetConversation
        chatHistoryError.value = '此会话仍有运行中的后台任务，请确认是否终止任务并删除会话。'
        return
      }

      chatHistoryError.value = getReadableErrorMessage(error, '删除会话失败')
    }
  }

  async function confirmDeleteConversationWithJobs(): Promise<void> {
    const conversation = pendingDeleteConversationWithJobs.value

    if (!conversation) {
      return
    }

    await deleteConversation(conversation.id, { confirmTerminateJobs: true })
  }

  function cancelDeleteConversationWithJobs(): void {
    pendingDeleteConversationWithJobs.value = null
  }

  function removeConversationLocal(conversationId: string): void {
    conversations.value = conversations.value.filter(
      (conversation) => conversation.id !== conversationId
    )
    composerDrafts.remove(conversationId)
    delete messages.value[conversationId]
    delete contextDividers.value[conversationId]
    delete workspaces.value[conversationId]
    delete toolSettings.value[conversationId]
    delete commandJobOrder.value[conversationId]
    fileToolActivities.value = Object.fromEntries(
      Object.entries(fileToolActivities.value).filter(
        ([, activity]) => activity.conversationId !== conversationId
      )
    )

    if (activeConversationId.value === conversationId) {
      activeConversationId.value = conversations.value[0]?.id ?? ''
    }
  }

  // 向当前会话添加一条用户、助手或系统消息，并返回这条消息，方便后续继续更新。
  function addMessage(
    role: MessageRole,
    content: string,
    attachments?: TextFileAttachment[],
    options: {
      persist?: boolean
      workspaceReferences?: WorkspaceContextReference[]
      imageAttachmentIds?: string[]
    } = {}
  ): ChatMessage {
    if (!activeConversationId.value) {
      createConversation()
    }

    const conversationId = activeConversationId.value
    const message: ChatMessage = {
      id: createId('msg'),
      role,
      content,
      createdAt: Date.now(),
      ...(attachments?.length ? { attachments: cloneAttachments(attachments) } : {}),
      ...(options.imageAttachmentIds?.length
        ? { imageAttachmentIds: [...options.imageAttachmentIds] }
        : {}),
      ...(options.workspaceReferences?.length
        ? {
            workspaceReferences: options.workspaceReferences.map((reference) => ({ ...reference }))
          }
        : {})
    }

    messages.value[conversationId] = [...(messages.value[conversationId] ?? []), message]
    touchConversation(conversationId)

    if (options.persist !== false) {
      queueChatHistoryMutation(async () => {
        await createMessageRemote(conversationId, message)
      }, '保存消息失败')
    }

    return message
  }

  // 追加更新某条消息内容；流式输出时每收到一段 delta 就只更新内存。
  function appendMessageContent(messageId: string, delta: string): void {
    const { conversationId, message } = findMessage(messageId)

    if (!message || !conversationId) {
      return
    }

    message.content += delta
    touchConversation(conversationId)
  }

  // 追加更新助手消息的 Thinking 内容；Thinking 与最终回答分开保存。
  function appendMessageThinking(messageId: string, delta: string): void {
    const { conversationId, message } = findMessage(messageId)

    if (!message || !conversationId || !delta) {
      return
    }

    message.thinking = `${message.thinking ?? ''}${delta}`
    touchConversation(conversationId)
  }

  // 直接替换某条消息内容；常用于把空回复替换为错误提示。
  function replaceMessageContent(
    messageId: string,
    content: string,
    options: { persist?: boolean } = {}
  ): void {
    const { conversationId, message } = findMessage(messageId)

    if (!message || !conversationId) {
      return
    }

    message.content = content
    touchConversation(conversationId)

    if (options.persist === false) {
      return
    }

    queueChatHistoryMutation(async () => {
      await updateMessageRemote(conversationId, message.id, {
        content: message.content,
        attachments: cloneAttachments(message.attachments)
      })
    }, '更新消息失败')
  }

  // 删除当前会话里的一条消息；生成中不允许删除，避免流式写入目标丢失。
  function deleteMessage(messageId: string): void {
    if (isGenerating.value || isSavingToolSettings.value) {
      return
    }

    const conversationId = activeConversationId.value
    const conversationMessages = messages.value[conversationId] ?? []

    messages.value[conversationId] = conversationMessages.filter(
      (message) => message.id !== messageId
    )
    contextDividers.value[conversationId] = (contextDividers.value[conversationId] ?? []).filter(
      (id) => id !== messageId
    )
    touchConversation(conversationId)

    queueChatHistoryMutation(async () => {
      await deleteMessageRemote(conversationId, messageId)
    }, '删除消息失败')
  }

  // 根据用户第一条消息生成一个简短会话标题。
  function createConversationTitleFromMessage(content: string): string {
    const normalizedContent = content.replace(/\s+/g, ' ').trim()

    if (!normalizedContent) {
      return defaultConversationTitle
    }

    return normalizedContent.length > 18
      ? `${normalizedContent.slice(0, 18)}...`
      : normalizedContent
  }

  // 如果当前会话还是默认标题，就用第一条用户消息自动命名。
  function renameActiveConversationFromFirstMessage(content: string): void {
    const conversation = activeConversation.value

    if (!conversation || !autoTitleCandidates.has(conversation.title)) {
      return
    }

    const hasUserMessage = activeMessages.value.some((message) => message.role === 'user')

    if (hasUserMessage) {
      return
    }

    conversation.title = createConversationTitleFromMessage(content)
    conversation.updatedAt = Date.now()

    queueChatHistoryMutation(async () => {
      await updateConversationRemote(conversation.id, {
        title: conversation.title,
        updatedAt: conversation.updatedAt
      })
    }, '保存会话标题失败')
  }

  // 从 Python 业务 API 读取会话列表与当前会话消息。
  async function loadChatHistory(): Promise<void> {
    if (!servicesStore.canLoadBusinessData) return
    const requestNumber = ++historyReadNumber
    const previousOwner = captureRuntimeOwner()
    isLoadingChatHistory.value = true
    chatHistoryError.value = ''

    try {
      const data = await requestJson<ConversationsOut>(
        '/api/v1/conversations',
        undefined,
        '读取聊天记录失败'
      )
      if (!ownsRuntime(previousOwner) || requestNumber !== historyReadNumber) return
      const loadedConversations = data.conversations.map(normalizeConversation)
      const loadedFolders = (data.folders ?? []).map(normalizeFolder)
      const activeId = data.activeConversationId ?? loadedConversations[0]?.id ?? ''

      folders.value = loadedFolders
      conversations.value = loadedConversations
      activeConversationId.value = loadedConversations.some((item) => item.id === activeId)
        ? activeId
        : (loadedConversations[0]?.id ?? '')

      const nextMessages: Record<string, ChatMessage[]> = {}
      const nextContextDividers: Record<string, string[]> = {}
      for (const conversation of loadedConversations) {
        nextMessages[conversation.id] = messages.value[conversation.id] ?? []
        nextContextDividers[conversation.id] = contextDividers.value[conversation.id] ?? []
      }
      messages.value = nextMessages
      contextDividers.value = nextContextDividers

      const owner = captureRuntimeOwner()
      if (owner.conversationId) {
        await loadMessagesForConversation(owner.conversationId, true)
        if (!ownsRuntime(owner)) return
        await loadRuntimeStateForConversation(owner.conversationId)
        if (!ownsRuntime(owner)) return
        await loadActivePlanForConversation(owner.conversationId)
        if (ownsRuntime(owner)) await loadActiveGoalForConversation(owner.conversationId)
      }
    } catch (error) {
      chatHistoryError.value = getReadableErrorMessage(error, '读取聊天记录失败')
    } finally {
      if (requestNumber === historyReadNumber) isLoadingChatHistory.value = false
    }
  }

  async function loadMessagesForConversation(
    conversationId: string,
    force = false,
    initializeInputs = true
  ): Promise<void> {
    if (!conversationId || (!force && messages.value[conversationId]?.length)) {
      return
    }

    const compressionGeneration = contextCompressionStore.contextGeneration
    const owner = captureRuntimeOwner()
    const revision = replyRevision
    const pendingIds = new Set(Object.values(pendingAssistantMessageIdsByRun.value))
    const streamingMessage =
      isGenerating.value && activeMessages.value.findLast((m) => m.role === 'assistant')
    if (streamingMessage) pendingIds.add(streamingMessage.id)
    if (initializeInputs) inputHistoryPending.value = true
    try {
      const data = await requestJson<MessagesOut>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/messages`,
        undefined,
        '读取会话消息失败'
      )
      if (!ownsRuntime(owner) || revision !== replyRevision) return
      const persisted = data.messages.map(normalizeMessage)
      const ids = new Set(persisted.map((m) => m.id))
      const live = activeMessages.value.filter((m) => pendingIds.has(m.id) && !ids.has(m.id))
      messages.value[conversationId] = [...persisted, ...live]
      reconcileInputDrafts()
      void hydrateInputMessages()
      contextDividers.value[conversationId] = [...new Set(data.contextDividers ?? [])]
      if (activeConversationId.value !== conversationId) return
      if (contextCompressionStore.contextGeneration !== compressionGeneration) return
      if (contextCompressionStore.activeConversationId !== conversationId) {
        await contextCompressionStore.activateConversation(
          conversationId,
          data.contextEvents ?? [],
          false
        )
      } else {
        contextCompressionStore.restoreTimelineEvents(conversationId, data.contextEvents ?? [])
      }
    } catch (error) {
      if (!ownsRuntime(owner)) return
      chatHistoryError.value = getReadableErrorMessage(error, '读取会话消息失败')
    }
  }

  async function loadActivePlanForConversation(conversationId: string): Promise<void> {
    if (!conversationId || !servicesStore.canLoadBusinessData) {
      return
    }

    try {
      const data = await requestJson<{ plan: PlanOut | null }>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/plans/active`,
        undefined,
        '读取计划失败'
      )
      const plan = data.plan ? normalizePlan(data.plan) : null
      plans.value[conversationId] = plan
      if (plan) {
        restorePlanCard(conversationId, plan)
      }
    } catch (error) {
      chatHistoryError.value = getReadableErrorMessage(error, '读取计划失败')
    }
  }

  async function loadActiveGoalForConversation(
    conversationId: string
  ): Promise<GoalOut | null | undefined> {
    if (!conversationId || !servicesStore.canLoadBusinessData) {
      return
    }

    const owner = captureRuntimeOwner()
    const number = ++goalReadNumber
    try {
      const data = await requestJson<{ goal: GoalOut | null }>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/goal`,
        undefined,
        '读取目标失败'
      )
      const goal = data.goal ? normalizeGoalOut(data.goal) : null
      if (
        !ownsRuntime(owner) ||
        number !== goalReadNumber ||
        conversationId !== owner.conversationId
      )
        return
      if (goal && (goal.conversationId !== conversationId || !data.goal?.id))
        throw new Error('目标归属无效。')
      goalIds.value[conversationId] =
        goal && goal.status !== 'completed' && !goal.stoppedAt ? goal.id : null
      goalStates.value[conversationId] = goal ? goalToRuntimeState(goal) : null
      if (goal) {
        syncConversationGoal(conversationId, goal)
      }
      return goal
    } catch (error) {
      if (ownsRuntime(owner) && number === goalReadNumber)
        chatHistoryError.value = getReadableErrorMessage(error, '读取目标失败')
      return undefined
    }
  }

  async function loadRuntimeStateForConversation(conversationId: string): Promise<void> {
    if (!conversationId) {
      return
    }

    await Promise.all([
      runOptions.refresh(),
      loadWorkspace(conversationId),
      loadToolSettings(conversationId),
      loadCommandJobs(conversationId),
      loadAgentOperations(conversationId),
      loadAgentRuns(conversationId)
    ])
  }

  async function loadAgentRuns(conversationId = activeConversationId.value): Promise<void> {
    if (
      !conversationId ||
      conversationId !== activeConversationId.value ||
      !servicesStore.canLoadBusinessData
    )
      return
    if (runListRequest) return runListRequest
    const owner = captureRuntimeOwner()
    const controller = new AbortController()
    runtimeReadControllers.add(controller)
    isLoadingAgentRuns.value = true
    agentRunsError.value = ''
    const loading = (async () => {
      try {
        let cursor: string | null = null
        const seen = new Set<string>()
        do {
          const query = new URLSearchParams({ limit: '100' })
          if (cursor !== null) query.set('cursor', cursor)
          const data = await requestJson<{
            conversationId: string
            items: AgentRun[]
            nextCursor: string | null
          }>(
            `/api/v1/conversations/${encodeURIComponent(conversationId)}/agent-runs?${query}`,
            {
              signal: AbortSignal.any([controller.signal, AbortSignal.timeout(30_000)])
            },
            '读取 Agent 运行状态失败'
          )
          if (!ownsRuntime(owner)) return
          if (data.conversationId !== conversationId || !Array.isArray(data.items))
            throw new Error('Agent 运行状态响应无效，请稍后刷新。')
          for (const item of data.items) {
            if (item.conversationId === conversationId && item.id)
              upsertAgentRun(normalizeAgentRun(item))
          }
          // 列表只负责定位。终态 run 也可能有待下轮发送的文字，回执须逐个读详情。
          const ids = data.items
            .filter((item) => item.conversationId === conversationId && isUuid(item.id))
            .map((item) => item.id)
          for (let offset = 0; offset < ids.length && ownsRuntime(owner); offset += 4) {
            const results = await Promise.all(ids.slice(offset, offset + 4).map(readRunDetail))
            if (results.includes(false)) throw new Error('部分运行回执尚未读回，请刷新执行状态。')
          }
          cursor = typeof data.nextCursor === 'string' ? data.nextCursor : null
          if (cursor !== null && seen.has(cursor))
            throw new Error('Agent 运行状态分页未完成，请稍后刷新。')
          if (cursor !== null) seen.add(cursor)
        } while (cursor !== null && ownsRuntime(owner))
        if (ownsRuntime(owner)) {
          inputHistoryPending.value = false
          await hydrateInputMessages()
        }
      } catch (error) {
        if (!ownsRuntime(owner) || controller.signal.aborted) return
        agentRunsError.value = getAgentRuntimeError(error, '读取 Agent 运行状态失败，请手动刷新。')
      } finally {
        runtimeReadControllers.delete(controller)
        if (ownsRuntime(owner)) {
          isLoadingAgentRuns.value = false
          runListRequest = null
        }
      }
    })()
    runListRequest = loading
    await loading
  }

  function readRunDetail(runId: string): Promise<boolean> {
    const existing = runDetailReads.get(runId)
    if (existing) return existing
    const reading = fetchRunDetail(runId).finally(() => {
      if (runDetailReads.get(runId) === reading) runDetailReads.delete(runId)
    })
    runDetailReads.set(runId, reading)
    return reading
  }

  async function fetchRunDetail(runId: string): Promise<boolean> {
    const run = agentRuns.value[runId]
    if (
      !run ||
      run.conversationId !== activeConversationId.value ||
      !servicesStore.canLoadBusinessData
    )
      return false
    const owner = captureRuntimeOwner()
    const controller = new AbortController()
    runtimeReadControllers.add(controller)
    try {
      const data = await requestJson<AgentRun>(
        `/api/v1/agent-runs/${encodeURIComponent(runId)}`,
        {
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(30_000)])
        },
        '刷新 Agent 运行状态失败'
      )
      if (!ownsRuntime(owner) || data.id !== runId || data.conversationId !== owner.conversationId)
        return false
      upsertAgentRun(normalizeAgentRun(data))
      const current = agentRuns.value[runId]
      if (!data.loop || compareAgentLoop(current.loop, data.loop) !== 'stale') {
        if (
          data.projectChecks != null &&
          (!Array.isArray(data.projectChecks) ||
            data.projectChecks.length > 12 ||
            !data.projectChecks.every((v) => ['pending', 'passed', 'failed'].includes(v)))
        ) {
          current.projectChecks = null
          throw new Error('项目检查投影无效，请重新核对。')
        }
        current.projectChecks = data.projectChecks ?? null
      }
      if (data.inputs == null) {
        current.inputs ??= null
      } else {
        if (!Array.isArray(data.inputs) || data.inputs.length > 32)
          throw new Error('运行回执无效，请刷新状态。')
        let inputs = current.inputs ?? []
        for (const raw of data.inputs) {
          const receipt = parseInputReceipt(raw, owner.conversationId, runId)
          if (!receipt) throw new Error('运行回执归属或格式无效，请刷新状态。')
          inputs = mergeInputReceipt(inputs, receipt)
        }
        current.inputs = inputs
      }
      reconcileInputDrafts()
      return true
    } catch (error) {
      if (ownsRuntime(owner) && !controller.signal.aborted)
        runtimeError.value = getAgentRuntimeError(error, '刷新状态失败，请手动重试。')
      return false
    } finally {
      runtimeReadControllers.delete(controller)
    }
  }

  async function refreshAgentRun(runId: string): Promise<void> {
    const owner = captureRuntimeOwner()
    if ((await readRunDetail(runId)) && ownsRuntime(owner)) await hydrateInputMessages(runId)
  }

  function reconcileInputDrafts(): void {
    const draft = composerDrafts.get(activeConversationId.value)
    if (!draft.runInputs.some((item) => item.inputId)) return
    // GET/SSE 没有正文。只在历史原文、票据和 ID 都吻合时清理未确认草稿。
    draft.runInputs = draft.runInputs.filter((item) => {
      const receipt = agentRuns.value[item.runId]?.inputs?.find((r) => r.inputId === item.inputId)
      return !(
        receipt &&
        receipt.conversationId === activeConversationId.value &&
        receipt.replyToCheckpointId === item.replyToCheckpointId &&
        activeMessages.value.some(
          (m) => m.id === receipt.messageId && m.role === 'user' && m.content === item.text
        )
      )
    })
  }

  // 只合并缺失的受理消息，不能用全量历史覆盖正在增长的助手正文和 Thinking。
  async function hydrateInputMessages(refreshRunId?: string): Promise<void> {
    const owner = captureRuntimeOwner()
    const ids = new Set(inputReceiptsByMessage.value.keys())
    const reread = new Map<string, ChatMessage>()
    for (const message of activeMessages.value) {
      if (refreshRunId && inputReceiptsByMessage.value.get(message.id)?.runId === refreshRunId)
        reread.set(message.id, message)
      else ids.delete(message.id)
    }
    if (!ids.size) return
    if (inputBodyRead) {
      const covered = [...ids].every((id) => inputBodyRead!.ids.has(id))
      await inputBodyRead.promise
      if (!covered && ownsRuntime(owner)) await hydrateInputMessages(refreshRunId)
      return
    }
    const controller = new AbortController()
    runtimeReadControllers.add(controller)
    const reading = (async () => {
      try {
        const data = await requestJson<MessagesOut>(
          `/api/v1/conversations/${encodeURIComponent(owner.conversationId)}/messages`,
          { signal: AbortSignal.any([controller.signal, AbortSignal.timeout(30_000)]) },
          '读取补充原文失败'
        )
        if (!ownsRuntime(owner)) return
        const local = activeMessages.value
        const remote = new Map(data.messages.map((m) => [m.id, m]))
        for (const [id, previous] of reread) {
          ids.delete(id)
          const at = local.indexOf(previous)
          if (at < 0) continue
          const saved = remote.get(id)
          if (!saved) local.splice(at, 1)
          else if (saved.role === 'user' && typeof saved.content === 'string')
            local[at] = normalizeMessage(saved)
        }
        const byId = new Set(local.map((m) => m.id))
        let nextId: string | undefined
        for (const message of [...data.messages].reverse()) {
          if (byId.has(message.id)) {
            nextId = message.id
            continue
          }
          if (
            !ids.has(message.id) ||
            message.role !== 'user' ||
            typeof message.content !== 'string'
          )
            continue
          const receipt = inputReceiptsByMessage.value.get(message.id)
          const before = nextId ?? (receipt && pendingAssistantMessageIdsByRun.value[receipt.runId])
          const at = local.findIndex((m) => m.id === before)
          local.splice(at < 0 ? local.length : at, 0, normalizeMessage(message))
          byId.add(message.id)
          nextId = message.id
        }
        reconcileInputDrafts()
      } catch {
        if (ownsRuntime(owner)) runtimeError.value = '补充原文尚未读回，可刷新运行状态。'
      } finally {
        runtimeReadControllers.delete(controller)
      }
    })()
    const read = { ids, promise: reading }
    inputBodyRead = read
    try {
      await reading
    } finally {
      if (inputBodyRead === read) inputBodyRead = null
    }
  }

  function runInputDraft(runId: string, ticket: string | null): RunInputDraft | undefined {
    return composerDrafts
      .get(activeConversationId.value)
      .runInputs.find((item) => item.runId === runId && item.replyToCheckpointId === ticket)
  }

  function isPostingRunInput(runId: string, inputId: string | null): boolean {
    return postingInputKeys.value.has(JSON.stringify([activeConversationId.value, runId, inputId]))
  }

  function setRunInputText(runId: string, ticket: string | null, text: string): void {
    const run = agentRuns.value[runId]
    if (!run || run.conversationId !== activeConversationId.value) return
    const draft = runInputDraft(runId, ticket)
    if (draft?.inputId) return
    const current = composerDrafts.get(run.conversationId)
    if (draft) {
      if (text) draft.text = text
      else current.runInputs = current.runInputs.filter((item) => item !== draft)
    } else if (text && acceptsRunInput(run) && ticket === clarificationTicket(run)) {
      current.runInputs.push({ runId, replyToCheckpointId: ticket, text, inputId: null })
    }
    inputErrors.value.delete(`${runId}/${ticket ?? ''}`)
  }

  function scheduleClarificationResume(receipt: RunInputReceiptOut): void {
    const run = agentRuns.value[receipt.runId]
    if (
      !receipt.replyToCheckpointId ||
      !run ||
      clarificationTicket(run) !== receipt.replyToCheckpointId ||
      !['queued', 'consumed'].includes(receipt.state)
    )
      return
    const key = `${run.id}/${receipt.replyToCheckpointId}`
    if (autoResumedTickets.has(key)) return
    clarificationResumes.set(run.id, receipt)
    resumeAfterInput()
  }

  function resumeAfterInput(): void {
    if (isGenerating.value) return
    for (const [id, receipt] of clarificationResumes) {
      clarificationResumes.delete(id)
      const run = agentRuns.value[id]
      if (
        run?.conversationId === activeConversationId.value &&
        clarificationTicket(run) === receipt.replyToCheckpointId &&
        run.inputs?.some(
          (r) => r.inputId === receipt.inputId && ['queued', 'consumed'].includes(r.state)
        )
      ) {
        void resumeAgentRun(id)
        break
      }
    }
  }

  async function submitRunInput(runId: string, ticket: string | null): Promise<void> {
    const owner = captureRuntimeOwner()
    const run = agentRuns.value[runId]
    const draft = runInputDraft(runId, ticket)
    if (
      !run ||
      run.conversationId !== owner.conversationId ||
      !draft ||
      !servicesStore.canLoadBusinessData ||
      isPostingRunInput(runId, draft.inputId)
    )
      return
    const key = `${runId}/${ticket ?? ''}`
    if (!validRunInputText(draft.text)) {
      inputErrors.value.set(key, '请输入 1 至 4096 个字符的非空白文字，最多 16 KiB。')
      return
    }
    draft.inputId ??= crypto.randomUUID()
    const body: RunInputIn = {
      conversationId: owner.conversationId,
      inputId: draft.inputId,
      text: draft.text,
      replyToCheckpointId: ticket
    }
    const requestKey = JSON.stringify([owner.conversationId, runId, body.inputId])
    postingInputKeys.value.add(requestKey)
    inputErrors.value.delete(key)
    const controller = new AbortController()
    runtimeReadControllers.add(controller)
    try {
      const raw = await requestJson<RunInputReceiptOut>(
        `/api/v1/agent-runs/${encodeURIComponent(runId)}/inputs`,
        {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify(body),
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(30_000)])
        },
        '提交补充失败',
        [200, 201]
      )
      if (!ownsRuntime(owner)) return
      const receipt = parseInputReceipt(raw, owner.conversationId, runId)
      if (!receipt || receipt.inputId !== body.inputId || receipt.replyToCheckpointId !== ticket)
        throw new Error('回执不匹配')
      const current = agentRuns.value[runId]
      current.inputs = mergeInputReceipt(current.inputs ?? [], receipt)
      const accepted = current.inputs.find((item) => item.inputId === receipt.inputId)
      if (
        !accepted ||
        accepted.messageId !== receipt.messageId ||
        accepted.sequence !== receipt.sequence ||
        accepted.replyToCheckpointId !== ticket ||
        (accepted.revision === receipt.revision && accepted.state !== receipt.state)
      )
        throw new Error('回执身份冲突')
      const original = composerDrafts.get(owner.conversationId)
      original.runInputs = original.runInputs.filter((item) => item !== draft)
      scheduleClarificationResume(accepted)
      if (!run.parentRunId) await hydrateInputMessages()
    } catch (error) {
      if (!ownsRuntime(owner) || runInputDraft(runId, ticket)?.inputId !== body.inputId) return
      // 只有确定未受理的 4xx 才解锁原文。未知错误绝不回显服务端正文。
      const rejections: Record<string, string> = {
        agent_run_not_found: '找不到属于当前会话的运行。',
        agent_input_unsupported: '该运行不支持文字补充。',
        agent_input_conflict: '输入编号与原请求冲突，请核对原文。',
        agent_input_limit: '该运行已达到 32 条补充上限。',
        agent_input_invalid: '补充文字或澄清票据无效。'
      }
      const rejected =
        error instanceof ApiRequestError && error.status >= 400 && error.status < 500
          ? rejections[error.code]
          : undefined
      if (rejected) draft.inputId = null
      inputErrors.value.set(key, rejected ?? '受理结果尚未确认。可刷新状态或重试原请求。')
    } finally {
      runtimeReadControllers.delete(controller)
      if (ownsRuntime(owner)) postingInputKeys.value.delete(requestKey)
    }
  }

  function followUpSent(receipt: RunInputReceiptOut): boolean {
    return (
      sentFollowUps.value.has(
        JSON.stringify([receipt.conversationId, receipt.runId, receipt.inputId])
      ) || activeAgentRuns.value.some((run) => run.triggerMessageId === receipt.messageId)
    )
  }

  async function sendFollowUp(runId: string, inputId: string): Promise<void> {
    const run = agentRuns.value[runId]
    const receipt = run?.inputs?.find((item) => item.inputId === inputId)
    if (
      !receipt ||
      run.conversationId !== activeConversationId.value ||
      receipt.state !== 'follow_up' ||
      followUpSent(receipt) ||
      !canStartGeneration()
    )
      return
    const original = activeMessages.value.find(
      (m) => m.id === receipt.messageId && m.role === 'user'
    )
    if (!original || !servicesStore.canUseAi) return
    // 原消息已由 Business 持久化。仅以其原 ID 和文字触发普通聊天，不复制上轮操作。
    await generateAssistantReply({ followUpMessageId: original.id }, [original], () => {
      sentFollowUps.value.add(JSON.stringify([run.conversationId, runId, inputId]))
    })
  }

  async function continueAgentRunAfterFileDecision(runId: string): Promise<void> {
    const run = agentRuns.value[runId]
    if (
      run?.conversationId === activeConversationId.value &&
      run.status === 'waiting_host' &&
      !clarificationTicket(run) &&
      (!run.loop || run.loop.phase === 'waiting_input')
    )
      await resumeAgentRun(runId)
  }

  async function loadAgentOperations(conversationId: string): Promise<void> {
    if (
      !conversationId ||
      conversationId !== activeConversationId.value ||
      !servicesStore.canLoadBusinessData
    )
      return
    const owner = captureRuntimeOwner()
    const controller = new AbortController()
    runtimeReadControllers.add(controller)
    try {
      const data = await requestJson<AgentOperationsOut>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/agent-operations`,
        { signal: AbortSignal.any([controller.signal, AbortSignal.timeout(30_000)]) },
        '读取 Agent 事务状态失败'
      )
      if (!ownsRuntime(owner)) return
      for (const item of data.items ?? []) {
        const operation = normalizeAgentOperation(item)
        if (
          operation.conversationId !== conversationId ||
          (agentOperations.value[operation.id]?.updatedAt ?? 0) > operation.updatedAt
        )
          continue
        agentOperations.value[operation.id] = operation
        if (['requested', 'waiting_host', 'running'].includes(operation.status)) {
          upsertAgentRun({
            id: operation.runId,
            conversationId: operation.conversationId,
            status: 'waiting_host',
            updatedAt: operation.updatedAt
          })
        }
      }
    } catch (error) {
      if (!ownsRuntime(owner) || controller.signal.aborted) return
      runtimeError.value = getReadableErrorMessage(error, '读取 Agent 事务状态失败')
    } finally {
      runtimeReadControllers.delete(controller)
    }
  }

  async function loadWorkspace(conversationId: string): Promise<void> {
    try {
      const workspace = await requestJson<WorkspaceOut>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/workspace`,
        undefined,
        '读取工作区失败'
      )
      workspaces.value[conversationId] = normalizeWorkspace(workspace)
      mergeWorkspaceFolderFromWorkspace(conversationId, workspace)
      workspaceError.value = ''
    } catch (error) {
      workspaceError.value = getReadableErrorMessage(error, '读取工作区失败')
    }
  }

  async function selectWorkspace(): Promise<void> {
    const conversationId = activeConversationId.value

    if (!conversationId || isSelectingWorkspace.value) {
      return
    }

    isSelectingWorkspace.value = true
    workspaceError.value = ''

    try {
      const api = window.api as typeof window.api & {
        workspace?: { selectDirectory: () => Promise<WorkspaceSelection | null> }
      }

      if (!api.workspace?.selectDirectory) {
        throw new Error('工作区选择器尚未接入，请等待 Electron shell 同步 window.api。')
      }

      const selection = await api.workspace?.selectDirectory()

      if (!selection?.path) {
        return
      }

      const workspace = await putWorkspaceRemote(conversationId, selection.path)
      const nextWorkspace = {
        ...workspace,
        workspacePath: workspace.workspacePath ?? selection.path
      }
      workspaces.value[conversationId] = normalizeWorkspace(nextWorkspace)
      mergeWorkspaceFolderFromWorkspace(conversationId, nextWorkspace)
      await checkWorkspaceAccess(conversationId)
    } catch (error) {
      workspaceError.value = getReadableErrorMessage(error, '设置工作区失败')
    } finally {
      isSelectingWorkspace.value = false
    }
  }

  async function checkWorkspaceAccess(conversationId = activeConversationId.value): Promise<void> {
    if (!conversationId || isCheckingWorkspaceAccess.value) {
      return
    }

    const currentWorkspace = workspaces.value[conversationId]

    if (!currentWorkspace?.workspacePath) {
      workspaceError.value = '请先为当前会话选择工作区，再检测 Agent 文件访问权限。'
      return
    }

    isCheckingWorkspaceAccess.value = true
    workspaceError.value = ''

    try {
      const access = await requestJson<WorkspaceAccessOut>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/workspace/check-access`,
        { method: 'POST' },
        '检测工作区访问权限失败'
      )
      const nextWorkspace = normalizeWorkspace({
        ...currentWorkspace,
        workspaceId: access.workspaceId ?? currentWorkspace.workspaceId,
        workspacePath: access.workspacePath ?? currentWorkspace.workspacePath,
        accessStatus: access.accessStatus,
        runtimeOwner: access.runtimeOwner,
        accessCheckedAt: access.checkedAt,
        accessErrorCode: access.errorCode,
        missing: access.accessStatus === 'missing'
      })
      workspaces.value[conversationId] = nextWorkspace
      mergeWorkspaceFolderFromWorkspace(conversationId, nextWorkspace)

      if (access.accessStatus !== 'ok' && access.accessStatus !== 'unknown') {
        workspaceError.value =
          translateApiErrorCode(access.errorCode ?? undefined) || access.message || ''
      }
    } catch (error) {
      workspaceError.value = getReadableErrorMessage(error, '检测工作区访问权限失败')
    } finally {
      isCheckingWorkspaceAccess.value = false
    }
  }

  async function loadToolSettings(conversationId: string): Promise<void> {
    try {
      const settings = await requestJson<ToolSettingsOut>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/tool-settings`,
        undefined,
        '读取工具设置失败'
      )
      toolSettings.value[conversationId] = normalizeToolSettings(settings)
      toolSettingsError.value = ''
    } catch (error) {
      toolSettingsError.value = getReadableErrorMessage(error, '读取工具设置失败')
    }
  }

  async function updateToolApprovalMode(mode: ToolApprovalMode): Promise<void> {
    const conversationId = activeConversationId.value

    if (!servicesStore.canLoadBusinessData) {
      toolSettingsError.value = servicesStore.businessUnavailableMessage
      return
    }

    if (!conversationId) return
    const owner = toolSettingsRequestRegistry.begin(conversationId)
    if (!owner) return

    savingToolSettingsByConversation.value = {
      ...savingToolSettingsByConversation.value,
      [conversationId]: true
    }
    toolSettingsError.value = ''

    try {
      const settings = normalizeToolSettings(
        await putToolSettingsRemote(conversationId, mode, owner.controller.signal)
      )
      if (
        !toolSettingsRequestRegistry.owns(owner) ||
        activeConversationId.value !== conversationId
      ) {
        return
      }
      toolSettings.value[conversationId] = settings
      conversations.value = conversations.value.map((conversation) =>
        conversation.id === conversationId
          ? { ...conversation, toolApprovalMode: settings.toolApprovalMode }
          : conversation
      )
    } catch (error) {
      if (
        toolSettingsRequestRegistry.owns(owner) &&
        activeConversationId.value === conversationId &&
        !isAbortError(error)
      ) {
        toolSettingsError.value = getReadableErrorMessage(error, '保存工具设置失败')
      }
    } finally {
      if (toolSettingsRequestRegistry.finish(owner)) {
        const next = { ...savingToolSettingsByConversation.value }
        delete next[conversationId]
        savingToolSettingsByConversation.value = next
      }
    }
  }

  async function updateRagEnabled(enabled: boolean): Promise<void> {
    const conversationId = activeConversationId.value
    if (!conversationId) return
    const saved = await ragStore.saveConversationEnabled(conversationId, enabled)
    if (!saved || activeConversationId.value !== conversationId) return
    conversations.value = conversations.value.map((conversation) =>
      conversation.id === conversationId ? { ...conversation, ragEnabled: enabled } : conversation
    )
  }

  async function loadCommandJobs(conversationId: string): Promise<void> {
    try {
      const jobs = await requestJson<CommandJob[]>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/command-jobs`,
        undefined,
        '读取后台任务失败'
      )
      commandJobOrder.value[conversationId] = []
      for (const job of jobs.map(normalizeCommandJob)) {
        upsertCommandJob(job)
      }
      runtimeError.value = ''
    } catch (error) {
      runtimeError.value = getReadableErrorMessage(error, '读取后台任务失败')
    }
  }

  async function refreshCommandJob(jobId: string): Promise<void> {
    if (!servicesStore.canUseAi) {
      runtimeError.value = servicesStore.aiUnavailableMessage
      return
    }
    try {
      upsertCommandJob(
        normalizeCommandJob(
          await requestJson<CommandJob>(
            `/api/v1/command-jobs/${encodeURIComponent(jobId)}`,
            undefined,
            '刷新后台任务失败'
          )
        )
      )
      await fetchCommandJobOutput(jobId)
    } catch (error) {
      runtimeError.value = getReadableErrorMessage(error, '刷新后台任务失败')
    }
  }

  async function fetchCommandJobOutput(jobId: string): Promise<void> {
    if (!servicesStore.canUseAi) {
      runtimeError.value = servicesStore.aiUnavailableMessage
      return
    }
    const job = commandJobs.value[jobId]
    const cursor = job?.outputCursor ?? 0

    try {
      const data = await requestJson<CommandJobOutputOut>(
        `/api/v1/command-jobs/${encodeURIComponent(jobId)}/output?cursor=${encodeURIComponent(String(cursor))}`,
        undefined,
        '读取任务输出失败'
      )

      if (!job) {
        return
      }

      mergeCommandJobOutput(jobId, {
        output: data.output,
        cursor: data.cursor ?? data.outputCursor,
        truncated: data.truncated
      })
    } catch (error) {
      runtimeError.value = getReadableErrorMessage(error, '读取任务输出失败')
    }
  }

  async function killCommandJob(jobId: string): Promise<void> {
    if (!servicesStore.canUseAi) {
      runtimeError.value = servicesStore.aiUnavailableMessage
      return
    }
    try {
      upsertCommandJob(
        normalizeCommandJob(
          await requestJson<CommandJob>(
            `/api/v1/command-jobs/${encodeURIComponent(jobId)}/kill`,
            { method: 'POST' },
            '终止后台任务失败'
          )
        )
      )
    } catch (error) {
      runtimeError.value = getReadableErrorMessage(error, '终止后台任务失败')
    }
  }

  async function resolveApproval(
    approval: AgentApproval,
    decision: ApprovalDecision
  ): Promise<void> {
    if (!servicesStore.canUseAi) {
      runtimeError.value = servicesStore.aiUnavailableMessage
      return
    }
    const conversationId = agentRuns.value[approval.runId]?.conversationId
    if (
      approval.status !== 'pending' ||
      (approvalOwners.has(approval.id) && ownsRuntime(approvalOwners.get(approval.id)!)) ||
      conversationId !== activeConversationId.value
    ) {
      return
    }

    const owner = captureRuntimeOwner()
    approvalOwners.set(approval.id, owner)
    try {
      const approvalPayload = createApprovalDecisionPayload(decision)
      const resolved = await requestJson<AgentApproval>(
        `/api/v1/agent-runs/${encodeURIComponent(approval.runId)}/approvals/${encodeURIComponent(approval.id)}`,
        {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify(approvalPayload)
        },
        '提交审批失败'
      )
      if (!ownsRuntime(owner)) return
      approvals.value[approval.id] = normalizeApproval(resolved, approval.runId)
      extensionsStore.resolveMcpApprovalActivity(
        agentRuns.value[approval.runId]?.conversationId ?? activeConversationId.value,
        approval.runId,
        approval.id,
        approvalPayload.decision === 'approved'
      )

      await resumeAgentRun(approval.runId)
    } catch (error) {
      if (!ownsRuntime(owner)) return
      if (error instanceof ApiRequestError && error.status === 409) {
        await reconcileApprovalConflict(approval)
        return
      }
      if (error instanceof ApiRequestError && error.code === 'approval_expired') {
        approvals.value[approval.id] = { ...approval, status: 'expired', resolvedAt: Date.now() }
      }
      runtimeError.value = getReadableErrorMessage(error, '提交审批失败')
    } finally {
      if (approvalOwners.get(approval.id) === owner) approvalOwners.delete(approval.id)
    }
  }

  async function reconcileApprovalConflict(approval: AgentApproval): Promise<void> {
    const owner = captureRuntimeOwner()
    try {
      const run = normalizeAgentRun(
        await requestJson<AgentRun>(
          `/api/v1/agent-runs/${encodeURIComponent(approval.runId)}`,
          undefined,
          '重新读取审批状态失败'
        )
      )
      if (!ownsRuntime(owner)) return
      upsertAgentRun(run)
      approvals.value[approval.id] = {
        ...approval,
        status: run.status === 'waiting_approval' ? 'pending' : 'resolved',
        resolvedAt: run.status === 'waiting_approval' ? null : Date.now()
      }
      runtimeError.value =
        run.status === 'waiting_approval'
          ? '审批状态发生变化，请重新选择。'
          : '审批已在其他位置处理，已重新读取运行状态。'
    } catch (error) {
      if (!ownsRuntime(owner)) return
      runtimeError.value = getReadableErrorMessage(error, '重新读取审批状态失败')
    }
  }

  async function branchConversationFromMessage(messageId: string): Promise<void> {
    if (isBranchingConversation.value || isGenerating.value) {
      return
    }

    const sourceConversationId = activeConversationId.value
    const sourceMessages = messages.value[sourceConversationId] ?? []

    if (!sourceConversationId || !sourceMessages.some((message) => message.id === messageId)) {
      return
    }

    isBranchingConversation.value = true
    chatHistoryError.value = ''

    try {
      const data = await branchConversationRemote(sourceConversationId, messageId)
      const conversation = normalizeConversation(data.conversation)

      if (data.folder) {
        upsertFolder(normalizeFolder(data.folder))
      }

      if (data.sourceConversation) {
        upsertConversation(normalizeConversation(data.sourceConversation))
      }

      conversations.value = [
        conversation,
        ...conversations.value.filter((item) => item.id !== conversation.id)
      ]
      messages.value[conversation.id] = data.messages.map(normalizeMessage)
      contextDividers.value[conversation.id] = [...new Set(data.contextDividers ?? [])]
      activeConversationId.value = conversation.id
    } catch (error) {
      chatHistoryError.value = getReadableErrorMessage(error, '创建分支会话失败')
    } finally {
      isBranchingConversation.value = false
    }
  }

  async function openRestoredBranch(source: string, branchId: string): Promise<boolean> {
    const owner = captureRuntimeOwner()
    if (owner.conversationId !== source) return false
    const result = await requestJson<ConversationsOut>(
      '/api/v1/conversations',
      { signal: AbortSignal.timeout(30_000) },
      '读取恢复分支失败'
    )
    const branch = result.conversations.find((conversation) => conversation.id === branchId)
    if (!ownsRuntime(owner) || !branch) return false
    const folder = result.folders?.find((item) => item.id === branch.folderId)
    if (folder) upsertFolder(normalizeFolder(folder))
    upsertConversation(normalizeConversation(branch))
    selectConversation(branchId)
    return true
  }

  async function finishTurnRewind(
    source: string,
    archiveId: string,
    text: string
  ): Promise<boolean> {
    const owner = captureRuntimeOwner()
    if (owner.conversationId !== source) return false
    const result = await requestJson<ConversationsOut>(
      '/api/v1/conversations',
      { signal: AbortSignal.timeout(30_000) },
      '读取回退备份失败'
    )
    const archive = result.conversations.find((row) => row.id === archiveId)
    if (!archive || !ownsRuntime(owner)) return false
    const folder = result.folders?.find((row) => row.id === archive.folderId)
    const original = result.conversations.find((row) => row.id === source)
    if (folder) upsertFolder(normalizeFolder(folder))
    if (original) upsertConversation(normalizeConversation(original))
    upsertConversation(normalizeConversation(archive))
    chatHistoryError.value = ''
    await loadMessagesForConversation(source, true, false)
    if (!ownsRuntime(owner) || chatHistoryError.value) return false
    const draft = composerDrafts.get(source)
    if (!draft.text.trim()) draft.text = text
    else if (draft.text !== text && !draft.text.startsWith(`${text}\n\n`))
      draft.text = `${text}\n\n${draft.text}`
    return true
  }

  async function createFolder(name: string): Promise<void> {
    const normalizedName = name.trim()

    if (!normalizedName) {
      chatHistoryError.value = '文件夹名称不能为空'
      return
    }

    try {
      const folder = await createFolderRemote(normalizedName)
      upsertFolder(normalizeFolder(folder))
      chatHistoryError.value = ''
    } catch (error) {
      chatHistoryError.value = getReadableErrorMessage(error, '创建文件夹失败')
    }
  }

  async function renameFolder(folderId: string, name: string): Promise<void> {
    const normalizedName = name.trim()

    if (!normalizedName) {
      chatHistoryError.value = '文件夹名称不能为空'
      return
    }

    const existingFolder = folders.value.find((folder) => folder.id === folderId)

    if (!existingFolder || existingFolder.name === normalizedName) {
      return
    }

    try {
      const folder = await renameFolderRemote(folderId, normalizedName)
      upsertFolder(normalizeFolder(folder))
      chatHistoryError.value = ''
    } catch (error) {
      chatHistoryError.value = getReadableErrorMessage(error, '重命名文件夹失败')
    }
  }

  async function deleteFolder(folderId: string): Promise<void> {
    const existingFolder = folders.value.find((folder) => folder.id === folderId)

    if (!existingFolder) {
      return
    }

    try {
      await deleteFolderRemote(folderId)
      folders.value = folders.value.filter((folder) => folder.id !== folderId)
      conversations.value = conversations.value.map((conversation) =>
        conversation.folderId === folderId ? { ...conversation, folderId: null } : conversation
      )
      chatHistoryError.value = ''
    } catch (error) {
      chatHistoryError.value = getReadableErrorMessage(error, '解散文件夹失败')
    }
  }

  async function moveConversation(conversationId: string, folderId: string | null): Promise<void> {
    const conversation = conversations.value.find((item) => item.id === conversationId)

    if (!conversation || conversation.folderId === folderId) {
      return
    }

    try {
      const updatedConversation = await updateConversationRemote(conversationId, {
        folderId,
        updatedAt: Date.now()
      })
      upsertConversation(normalizeConversation(updatedConversation))
      chatHistoryError.value = ''
    } catch (error) {
      chatHistoryError.value = getReadableErrorMessage(error, '移动会话失败')
    }
  }

  function updateContextLength(contextLength: ContextLength): void {
    const conversation = activeConversation.value

    if (!conversation || conversation.contextLength === contextLength) {
      return
    }

    conversation.contextLength = contextLength
    conversation.updatedAt = Date.now()

    queueChatHistoryMutation(async () => {
      await updateConversationRemote(conversation.id, {
        contextLength,
        updatedAt: conversation.updatedAt
      })
    }, '保存上下文长度失败')
  }

  function toggleContextDivider(messageId: string): void {
    if (!activeConversationId.value || !messageId) {
      return
    }

    const conversationId = activeConversationId.value
    const currentDividers = contextDividers.value[conversationId] ?? []
    const isRemoving = currentDividers.includes(messageId)
    const nextDividers = isRemoving
      ? currentDividers.filter((id) => id !== messageId)
      : [...currentDividers, messageId]

    setContextDividers(conversationId, messageId, nextDividers, isRemoving ? 'delete' : 'create')
  }

  function clearContextAfterLatestMessage(): void {
    const latestMessageId = activeMessages.value[activeMessages.value.length - 1]?.id

    if (!latestMessageId) {
      return
    }

    toggleContextDivider(latestMessageId)
  }

  function removeContextDivider(messageId: string): void {
    if (!activeConversationId.value) {
      return
    }

    const conversationId = activeConversationId.value
    const nextDividers = (contextDividers.value[conversationId] ?? []).filter(
      (id) => id !== messageId
    )

    setContextDividers(conversationId, messageId, nextDividers, 'delete')
  }

  // 粗略估算 token：CJK 字符近似 1 token，英文按 4 个字符约 1 token。
  function estimateTokenCount(content: string): number {
    const trimmedContent = content.trim()

    if (!trimmedContent) {
      return 0
    }

    const cjkCount = (trimmedContent.match(/[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]/g) ?? [])
      .length
    const latinContent = trimmedContent.replace(/[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]/g, '')
    const latinTokenCount = Math.ceil(latinContent.replace(/\s+/g, ' ').trim().length / 4)

    return cjkCount + Math.max(latinTokenCount, 0)
  }

  // 停止当前流式生成；已经输出的内容会保留在对话里。
  function stopGeneration(): void {
    if (!isGenerating.value) {
      return
    }

    isStopRequested.value = true
    if (runOptions.current?.autoContinue && runOptions.occupied) void revokeRunOptions()
    // 请求服务端取消整个任务树，客户端停止读取不代替取消回执。
    if (activeChatRunId) void cancelAgentRun(activeChatRunId)
    activeChatStreamController?.abort()
  }

  // 打开系统文件选择器，并把文件元数据上传到业务 API 获取附件引用。
  async function selectContextFile(): Promise<void> {
    if (selectedContextFiles.value.length >= 20) {
      contextFileError.value = '每轮最多添加 20 个文本附件。'
      return
    }
    if (isSelectingContextFile.value || isGenerating.value) {
      return
    }

    const owner = activeConversationId.value
    isSelectingContextFile.value = true
    contextFileError.value = ''

    try {
      const file = await window.api.fileContext.selectTextFile()

      if (file) {
        const attachment = await uploadAttachment(file, owner)
        if (conversations.value.some((item) => item.id === owner)) {
          const attachments = composerDrafts.get(owner).attachments
          if (attachments.length < 20) attachments.push(attachment)
        }
      }
    } catch (error) {
      if (activeConversationId.value === owner)
        contextFileError.value = getReadableErrorMessage(error, '上传上下文文件失败')
    } finally {
      isSelectingContextFile.value = false
    }
  }

  // 从下一条待发送消息中移除文件，不会删除磁盘上的原文件。
  function removeContextFile(id?: string): void {
    const draft = composerDrafts.get(activeConversationId.value)
    draft.attachments = id ? draft.attachments.filter((item) => item.id !== id) : []
    contextFileError.value = ''
  }

  function addWorkspaceReference(reference: WorkspaceContextReference): void {
    const normalizedPath = normalizeWorkspaceRelativePath(reference.path)

    if (!normalizedPath) {
      contextFileError.value = '只能引用当前工作区内的相对路径。'
      return
    }

    if (
      pendingWorkspaceReferences.value.some(
        (item) => item.kind === reference.kind && item.path === normalizedPath
      )
    ) {
      return
    }

    if (pendingWorkspaceReferences.value.length >= 50) {
      contextFileError.value = '每轮最多引用 50 个工作区路径。'
      return
    }
    pendingWorkspaceReferences.value = [
      ...pendingWorkspaceReferences.value,
      {
        kind: reference.kind,
        path: normalizedPath,
        name: reference.name || normalizedPath.split('/').at(-1) || normalizedPath
      }
    ]
    contextFileError.value = ''
  }

  function removeWorkspaceReference(path: string, kind: WorkspaceContextReference['kind']): void {
    pendingWorkspaceReferences.value = pendingWorkspaceReferences.value.filter(
      (reference) => reference.path !== path || reference.kind !== kind
    )
  }

  function latestUserContent(sourceMessages: { role: MessageRole; content: string }[]): string {
    return [...sourceMessages].reverse().find((message) => message.role === 'user')?.content ?? ''
  }

  function updateConversationCollaborationLocal(
    conversationId: string,
    payload: {
      collaborationMode: CollaborationMode
      goalText?: string | null
      goalStatus?: GoalStatus
    }
  ): void {
    conversations.value = conversations.value.map((conversation) =>
      conversation.id === conversationId
        ? {
            ...conversation,
            collaborationMode: payload.collaborationMode,
            goalText: payload.goalText,
            goalStatus: payload.goalStatus ?? conversation.goalStatus ?? 'idle',
            updatedAt: Date.now()
          }
        : conversation
    )
  }

  function markPlanStatus(messageId: string, status: PlanStatus): void {
    const { message } = findMessage(messageId)
    if (!message) return
    message.planStatus = status
  }

  // 模型上下文文件正文由业务 API 根据 attachmentIds 读取，前端不再拼接正文。
  function createRequestMessageContent(message: ChatMessage): string {
    return message.content
  }

  // 根据当前上下文生成助手回复；发送新消息和重新生成都会复用这里。
  function failAgentProtocol(runId: string | undefined, conversationId: string): void {
    if (!runId) return
    const previous = agentRuns.value[runId]
    if (previous && previous.conversationId !== conversationId) return
    agentRuns.value[runId] = {
      ...previous,
      id: runId,
      conversationId,
      status: 'failed',
      error: 'agent_protocol_invalid',
      updatedAt: Date.now()
    }
  }

  function markCancellationRequested(runId: string, conversationId: string): void {
    const previous = agentRuns.value[runId]
    if (previous && previous.conversationId !== conversationId) return
    agentRuns.value[runId] = {
      ...previous,
      id: runId,
      conversationId,
      status: 'cancelled',
      cancelRequested: true,
      updatedAt: Date.now()
    }
    // 停止意图不伪造服务端 loop 版本或后台任务终态，只读对账真实取消结果。
    void refreshAgentRun(runId)
  }

  function completeAssistantStream(
    done: ChatStreamDonePayload,
    conversationId: string,
    assistantMessage: ChatMessage,
    expectedRunId = ''
  ): boolean {
    assistantMessage = findMessage(assistantMessage.id).message ?? assistantMessage
    const runId =
      done.runId ||
      expectedRunId ||
      Object.keys(pendingAssistantMessageIdsByRun.value).find(
        (id) => pendingAssistantMessageIdsByRun.value[id] === assistantMessage.id
      ) ||
      ''
    const loop = normalizeAgentLoop(done.loop)
    const status =
      done.status === 'plan_ready'
        ? 'completed'
        : done.status === 'goal_waiting_confirmation'
          ? 'waiting_host'
          : done.status
    if (
      ![
        'running',
        'waiting_approval',
        'waiting_host',
        'completed',
        'failed',
        'cancelled',
        'interrupted'
      ].includes(String(status)) ||
      (done.loop != null && !loop) ||
      (loop && agentLoopRunStatus(loop) !== status)
    ) {
      failAgentProtocol(runId, conversationId)
      throw new ChatStreamError(
        'agent_protocol_invalid',
        agentLoopErrorMessage('agent_protocol_invalid')
      )
    }
    const existing = runId ? agentRuns.value[runId] : undefined
    if (existing && existing.conversationId !== conversationId)
      throw new ChatStreamError(
        'agent_protocol_invalid',
        agentLoopErrorMessage('agent_protocol_invalid')
      )
    const relation = loop ? compareAgentLoop(existing?.loop, loop) : null
    if (relation === 'conflict') {
      throw new ChatStreamError(
        'agent_protocol_invalid',
        agentLoopErrorMessage('agent_protocol_invalid')
      )
    }
    if (relation === 'stale') {
      assistantMessage.content = ''
      return false
    }
    if (status === 'cancelled' && !loop) {
      if (runId) {
        markCancellationRequested(runId, conversationId)
        delete pendingAssistantMessageIdsByRun.value[runId]
        if (finalMessageIdsByRun.has(runId)) return false
        finalMessageIdsByRun.set(runId, assistantMessage.id)
      }
      assistantMessage.content = '已请求停止本轮执行，后台任务状态请在 Terminal 中确认。'
      delete assistantMessage.thinking
      return true
    }
    if (
      !loop &&
      existing?.loop &&
      ['completed', 'failed', 'interrupted'].includes(String(status)) &&
      agentLoopRunStatus(existing.loop) !== status
    ) {
      throw new ChatStreamError(
        'agent_protocol_invalid',
        agentLoopErrorMessage('agent_protocol_invalid')
      )
    }
    if (runId)
      upsertAgentRun({
        id: runId,
        conversationId,
        status: status as AgentRunStatus,
        ...(loop ? { loop } : {}),
        updatedAt: Date.now()
      })
    const current = runId ? agentRuns.value[runId] : undefined
    const waiting = loop
      ? loop.phase !== 'terminal'
      : ['running', 'waiting_host', 'waiting_approval'].includes(String(status))
    if (waiting || (current?.loop && current.loop.phase !== 'terminal')) {
      assistantMessage.content = ''
      if (runId) pendingAssistantMessageIdsByRun.value[runId] = assistantMessage.id
      return false
    }
    if (runId && finalMessageIdsByRun.has(runId)) return false
    if (status === 'failed' && !assistantMessage.content.trim()) {
      assistantMessage.content =
        agentLoopErrorMessage(loop?.code ?? '') || '本轮任务未完成，已保留执行进度。'
    }
    if (status === 'cancelled' || status === 'interrupted') {
      assistantMessage.content ||=
        status === 'cancelled' ? '本轮执行已取消。' : '本轮执行已中断，请检查已完成的进度。'
    }
    if (runId) {
      delete pendingAssistantMessageIdsByRun.value[runId]
      finalMessageIdsByRun.set(runId, assistantMessage.id)
      if (done.status === 'completed' && loop?.phase === 'terminal' && isUuid(runId))
        assistantMessage.completedRunId = runId
    }
    delete assistantMessage.thinking
    return true
  }

  async function generateAssistantReply(
    options: SendDraftOptions = {},
    sourceMessages = activeMessages.value,
    beforePersist?: () => void,
    onBudgetRejected?: () => void
  ): Promise<boolean> {
    if (!canStartGeneration()) {
      return false
    }

    const settingsStore = useSettingsStore()

    if (!settingsStore.isModelReady) {
      addMessage('assistant', '请先在 Settings 中填写 API Key、Base URL 和模型名称。')
      return false
    }

    replyRevision += 1
    isGenerating.value = true
    runtimeError.value = ''
    generationStartedAt.value = Date.now()
    isStopRequested.value = false
    activeThinkingCommandId.value = ''

    const eligibleMessages = sourceMessages.filter((message) => {
      const receipt = inputReceiptsByMessage.value.get(message.id)
      return !receipt || receipt.state === 'consumed' || message.id === options.followUpMessageId
    })
    const requestMessages = eligibleMessages.map((message) => ({
      id: message.id,
      role: message.role,
      content: createRequestMessageContent(message),
      ...(message.imageAttachmentIds ? { imageAttachmentIds: message.imageAttachmentIds } : {})
    }))
    const conversationId = activeConversationId.value
    const collaborationMode = options.followUpMessageId
      ? 'chat'
      : options.collaborationMode === 'plan'
        ? 'plan'
        : options.collaborationMode === 'goal' || activeCollaborationMode.value === 'goal'
          ? 'goal'
          : 'chat'
    const goalText =
      collaborationMode === 'goal'
        ? activeGoalText.value || latestUserContent(requestMessages)
        : undefined
    const ragMode = ragStore.consumeNextRagMode()
    const skillIds = [
      ...new Set([...extensionsStore.selectedSkillIds(conversationId), ...(options.skillIds ?? [])])
    ]
    const assistantMessage = addMessage('assistant', '', undefined, { persist: false })
    const streamController = new AbortController()
    const owner = captureRuntimeOwner()
    activeChatStreamController = streamController
    activeChatRunId = null
    let budgetBlocked = false
    let persistFinal = false

    try {
      // 历史 GET 可能只有 name/size/content。显式重发这条消息时恢复附件，普通历史读取不上传。
      const trigger = eligibleMessages.findLast((m) => m.role === 'user')
      const missing = options.followUpMessageId
        ? []
        : (trigger?.attachments?.filter((a) => !a.id) ?? [])
      if (missing.length) {
        try {
          for (const file of missing) {
            const content = file.content ?? ''
            const size = textAttachmentSize(content)
            const saved = await uploadTextMaterial(
              { name: file.name, content, mimeType: 'text/plain', size },
              conversationId,
              streamController.signal
            )
            if (!ownsRuntime(owner) || streamController.signal.aborted)
              throw new Error('请求已结束')
            file.id = saved
          }
        } catch {
          if (ownsRuntime(owner))
            contextFileError.value = '原消息的附件尚未就绪，已保留历史，可重试。'
          if (messages.value[conversationId])
            messages.value[conversationId] = messages.value[conversationId].filter(
              (m) => m.id !== assistantMessage.id
            )
          return false
        }
      }
      const attachmentIds = options.followUpMessageId ? [] : collectAttachmentIds(eligibleMessages)
      const donePayload = await streamAssistantReply(
        {
          conversationId,
          messages: requestMessages,
          ...(attachmentIds.length ? { attachmentIds } : {}),
          ...(ragMode ? { ragMode } : {}),
          ...(collaborationMode !== 'chat' ? { collaborationMode } : {}),
          ...(goalText ? { goalText } : {}),
          ...(options.planId ? { planId: options.planId } : {}),
          ...(options.goalPlanning
            ? { goalPlanning: true, goalPlannerModel: options.goalPlannerModel }
            : createSkillIdsRequest(skillIds))
        },
        streamController.signal,
        (delta) => {
          if (ownsRuntime(owner)) appendMessageContent(assistantMessage.id, delta)
        },
        (data) => {
          if (ownsRuntime(owner)) handleToolStreamMessage(data, conversationId, assistantMessage.id)
        },
        options.admitted?.autoContinue === true || Boolean(options.renewal),
        options.renewal
      )
      if (!ownsRuntime(owner)) return false
      persistFinal = completeAssistantStream(donePayload, conversationId, assistantMessage)
      removeCommittedGoalPlaceholder(donePayload, conversationId, assistantMessage)
      if (options.followUpMessageId && donePayload.runId && agentRuns.value[donePayload.runId])
        agentRuns.value[donePayload.runId].triggerMessageId = options.followUpMessageId
      if (!persistFinal && beforePersist && donePayload.runId)
        pendingHistoryCommitsByRun.set(donePayload.runId, beforePersist)
      if (donePayload.status === 'plan_ready') {
        assistantMessage.planStatus = 'pending'
        if (donePayload.planId) {
          assistantMessage.planId = donePayload.planId
        }
      }
      if (donePayload.status === 'goal_waiting_confirmation') {
        updateConversationCollaborationLocal(conversationId, {
          collaborationMode: 'goal',
          goalText: goalText ?? activeGoalText.value,
          goalStatus: 'waiting_confirmation'
        })
        queueChatHistoryMutation(async () => {
          await updateConversationRemote(conversationId, {
            collaborationMode: 'goal',
            goalText: goalText ?? activeGoalText.value,
            goalStatus: 'waiting_confirmation',
            updatedAt: Date.now()
          })
        }, '保存目标状态失败')
      }

      if (!assistantMessage.content.trim()) {
        if (persistFinal) {
          replaceMessageContent(
            assistantMessage.id,
            isStopRequested.value ? '已停止生成。' : '模型没有返回内容。',
            { persist: false }
          )
        }
      }
    } catch (error) {
      if (!ownsRuntime(owner)) return false
      if (isContextBudgetError(error)) {
        budgetBlocked = true
        onBudgetRejected?.()
        streamController.abort()
        if (activeConversationId.value === conversationId) {
          runtimeError.value = contextBudgetErrorMessage
        }
        // 预算拒绝不是助手回复，保留用户历史，只移除本轮未持久化占位。
        messages.value[conversationId] = (messages.value[conversationId] ?? []).filter(
          (item) => item.id !== assistantMessage.id
        )
      } else if (!isStopRequested.value) {
        runtimeError.value = getReadableErrorMessage(error, '执行连接中断，请刷新状态后手动重试。')
        const runId = Object.keys(pendingAssistantMessageIdsByRun.value).find(
          (id) => pendingAssistantMessageIdsByRun.value[id] === assistantMessage.id
        )
        if (error instanceof ChatStreamError && error.code === 'agent_protocol_invalid') {
          streamController.abort()
          failAgentProtocol(runId, conversationId)
        }
        if (runId) {
          assistantMessage.content = ''
          if (
            isUuid(runId) &&
            !(error instanceof ChatStreamError && error.code === 'agent_protocol_invalid')
          )
            void refreshAgentRun(runId)
          return true
        }
        if (options.followUpMessageId || options.admitted || options.renewal) {
          messages.value[conversationId] = activeMessages.value.filter(
            (m) => m.id !== assistantMessage.id
          )
          void loadAgentRuns(conversationId)
          return false
        }
        const message = error instanceof Error ? error.message : '模型调用失败'
        replaceMessageContent(
          assistantMessage.id,
          message.startsWith('Agent 已停止继续调用工具') ? message : `模型调用失败：${message}`,
          { persist: false }
        )
      } else if (!assistantMessage.content.trim()) {
        replaceMessageContent(assistantMessage.id, '已停止生成。', { persist: false })
      }
    } finally {
      if (persistFinal && !budgetBlocked && ownsRuntime(owner)) {
        beforePersist?.()
        if (
          sourceMessages.some(
            (message) => message.id === budgetPendingMessageIds.get(conversationId)
          )
        ) {
          budgetPendingMessageIds.delete(conversationId)
        }
      }
      if (
        persistFinal &&
        !budgetBlocked &&
        assistantMessage.content.trim() &&
        conversationId &&
        messages.value[conversationId]?.some((item) => item.id === assistantMessage.id)
      ) {
        queueChatHistoryMutation(async () => {
          await createMessageRemote(conversationId, assistantMessage)
        }, '保存助手回复失败')
      }

      if (activeChatStreamController === streamController) {
        isGenerating.value = false
        generationStartedAt.value = null
        isStopRequested.value = false
        if (persistFinal) activeThinkingCommandId.value = ''
        activeChatStreamController = null
        activeChatRunId = null
        resumeAfterInput()
      }
    }
    return !budgetBlocked
  }

  // 发送当前输入框草稿，并调用真实大模型流式生成助手回复。
  async function sendDraft(options: SendDraftOptions = {}): Promise<void> {
    const conversationId = activeConversationId.value
    const originalDraft = composerDrafts.capture(conversationId)
    if (isCompactCommand(draft.value.trim())) {
      draft.value = ''
      await requestManualContextCompression()
      return
    }
    if (admitting.value || confirming.value || runOptions.writing || isGenerating.value) return
    const ownsDifferentRegistration = (): boolean =>
      runOptions.current?.state === 'armed' &&
      originalDraft.runChoice?.triggerMessageId !== runOptions.current.triggerMessageId
    if (runOptions.occupied || ownsDifferentRegistration()) {
      const owner = captureRuntimeOwner()
      // 回合可能刚结束，发送前从业务服务核对旧登记是否已结算。
      if (!(await runOptions.refresh()) || !ownsRuntime(owner)) return
      if (
        runOptions.occupied ||
        runOptions.writing ||
        admitting.value ||
        confirming.value ||
        isGenerating.value ||
        composerDrafts.get(conversationId).text !== originalDraft.text
      )
        return
    }
    if (ownsDifferentRegistration()) {
      runtimeError.value = '当前会话另有待发送的登记，请先核对或撤销。'
      return
    }
    const content = originalDraft.text
    const imageAttachmentIds = originalDraft.images.map((image) => image.id)
    if (imageAttachmentIds.some((id) => !isUuid(id))) {
      contextFileError.value = '图片尚不能发送，请移除后重新添加。'
      return
    }

    if (!servicesStore.canUseAi) {
      runtimeError.value = servicesStore.aiUnavailableMessage
      return
    }
    const hasFiles =
      originalDraft.attachments.length ||
      originalDraft.snapshots.length ||
      originalDraft.tools.length
    const workspaceReferences = pendingWorkspaceReferences.value.map((reference) => ({
      ...reference
    }))

    if (
      (!content.trim() && !hasFiles && !imageAttachmentIds.length && !workspaceReferences.length) ||
      isPreparingAttachments.value ||
      !canStartGeneration()
    ) {
      return
    }

    const owner = captureRuntimeOwner()
    const contextFiles = hasFiles ? await prepareDraftAttachments(originalDraft) : []
    if (!contextFiles || !ownsRuntime(owner) || !canStartGeneration()) return
    const independentPlanning =
      originalDraft.runChoice?.autoContinue &&
      !options.planId &&
      (Boolean(options.goalPlannerModel) ||
        !content
          .trim()
          .split('\n')
          .every(
            (line) =>
              !line.trim() ||
              /^\s*(?:(?:\d+[.)、]|[-*])\s*)?(运行|执行|run|execute)\s+.+$/i.test(line)
          ))
    if (originalDraft.runChoice && !independentPlanning) {
      await sendSelectedDraft(owner, originalDraft, contextFiles, options)
      return
    }
    const messageContent =
      content.trim() || !imageAttachmentIds.length ? content : '请描述这张图片。'
    const collaborationMode = independentPlanning ? 'plan' : (options.collaborationMode ?? 'chat')

    renameActiveConversationFromFirstMessage(messageContent)
    if (collaborationMode === 'goal') {
      const nextGoalText = activeGoalText.value || messageContent
      updateConversationCollaborationLocal(activeConversationId.value, {
        collaborationMode: 'goal',
        goalText: nextGoalText,
        goalStatus: 'running'
      })
      queueChatHistoryMutation(async () => {
        await updateConversationRemote(conversationId, {
          collaborationMode: 'goal',
          goalText: nextGoalText,
          goalStatus: 'running',
          updatedAt: Date.now()
        })
      }, '保存目标失败')
    }
    const pendingId = budgetPendingMessageIds.get(conversationId)
    const pendingMessage = (messages.value[conversationId] ?? []).find(
      (message) => message.id === pendingId && message.role === 'user'
    )
    const userMessage = pendingMessage
      ? {
          ...pendingMessage,
          content: messageContent,
          attachments: contextFiles,
          ...(imageAttachmentIds.length || pendingMessage.imageAttachmentIds?.length
            ? { imageAttachmentIds }
            : {}),
          workspaceReferences
        }
      : addMessage('user', messageContent, contextFiles.length ? contextFiles : undefined, {
          workspaceReferences,
          imageAttachmentIds
        })
    const requestMessages = activeMessages.value.map((message) =>
      message.id === pendingMessage?.id ? userMessage : message
    )
    if (independentPlanning) {
      await chatHistoryMutationQueue
      if (!ownsRuntime(owner) || !canStartGeneration()) return
    }
    composerDrafts.clear(conversationId)
    contextFileError.value = ''

    const completed = await generateAssistantReply(
      {
        collaborationMode,
        skillIds: originalDraft.skillIds,
        planId: options.planId,
        goalPlanning: independentPlanning,
        goalPlannerModel: independentPlanning ? options.goalPlannerModel : undefined
      },
      requestMessages,
      () => {
        budgetPendingMessageIds.delete(conversationId)
        if (!pendingMessage) return
        messages.value[conversationId] = messages.value[conversationId].map((message) =>
          message.id === pendingMessage.id ? userMessage : message
        )
        queueChatHistoryMutation(async () => {
          await updateMessageRemote(conversationId, userMessage.id, {
            content: userMessage.content,
            attachments: cloneAttachments(userMessage.attachments) ?? [],
            ...(userMessage.imageAttachmentIds ? { imageAttachmentIds } : {})
          })
        }, '保存修改后的待发送消息失败')
      },
      () => budgetPendingMessageIds.set(conversationId, userMessage.id)
    )
    if (!completed && conversations.value.some((item) => item.id === conversationId))
      composerDrafts.restoreIfEmpty(conversationId, originalDraft)
  }

  async function refreshRunOptions(): Promise<void> {
    const owner = captureRuntimeOwner()
    await runOptions.refresh()
    if (!ownsRuntime(owner)) return
    await Promise.all([loadAgentRuns(), loadActiveGoalForConversation(owner.conversationId)])
    if (ownsRuntime(owner)) await recoverGoalMessages(owner)
  }

  async function recoverGoalMessages(owner: AgentRuntimeOwner): Promise<void> {
    const receipts = [...committedGoalMessages.entries()].filter(
      ([, receipt]) => receipt.conversationId === owner.conversationId
    )
    if (!receipts.length && !runOptions.current?.autoContinue) return
    await loadMessagesForConversation(owner.conversationId, true, false)
    if (!ownsRuntime(owner)) return
    for (const [runId, receipt] of receipts) {
      if (activeMessages.value.some((m) => m.id === receipt.messageId && m.role === 'assistant'))
        committedGoalMessages.delete(runId)
    }
  }

  function removeCommittedGoalPlaceholder(
    done: ChatStreamDonePayload,
    conversationId: string,
    message: ChatMessage
  ): void {
    const expected = done.runId && finalMessageIdsByRun.get(done.runId)
    if (done.status !== 'completed' || expected !== `goal-${done.runId}`) return
    messages.value[conversationId] = (messages.value[conversationId] ?? []).filter(
      (m) => m.id !== message.id
    )
  }

  async function revokeRunOptions(): Promise<boolean> {
    if (admitting.value || confirming.value || runOptions.writing) return false
    const owner = captureRuntimeOwner()
    const draft = composerDrafts.get(owner.conversationId)
    const id = runOptions.current?.triggerMessageId ?? draft.runChoice?.triggerMessageId
    if (id && !(await runOptions.revoke(id))) return false
    if (!ownsRuntime(owner)) return false
    if (!id || draft.runChoice?.triggerMessageId === id) delete draft.runChoice
    await runOptions.refresh()
    return true
  }

  async function setRunChoice(
    ...[key, value]:
      | [key: 'autoContinue' | 'projectChecks' | 'readOnlySubtasks', enabled: boolean]
      | [key: 'teamMode', mode: 'read' | 'write' | undefined]
      | [key: 'teamProjectIds', ids: string[]]
      | [key: 'teamSession', target: AgentRun | undefined]
  ): Promise<void> {
    if (!activeConversationId.value || admitting.value || runOptions.writing || isGenerating.value)
      return
    const owner = captureRuntimeOwner()
    const draft = composerDrafts.get(owner.conversationId)
    const previous = draft.runChoice
    if (
      key !== 'teamProjectIds' &&
      key !== 'teamSession' &&
      (key === 'teamMode' ? previous?.teamMode : !!previous?.[key]) === value
    )
      return
    if (
      key === 'teamSession' &&
      value &&
      (value.conversationId !== owner.conversationId || !value.teamSessionId)
    )
      return
    if (previous?.triggerMessageId && runOptions.state !== 'unsupported') {
      // 对结果不明的 PUT 先读回再改选。撤销始终指向草稿的消息编号。
      const known = await runOptions.refresh()
      if (!ownsRuntime(owner) || !known) return
      if (
        runOptions.current?.triggerMessageId === previous.triggerMessageId &&
        runOptions.current.state === 'armed' &&
        !(await runOptions.revoke(previous.triggerMessageId))
      )
        return
    }
    if (!ownsRuntime(owner)) return
    const next = {
      autoContinue: previous?.autoContinue ?? false,
      projectChecks: previous?.projectChecks ?? false,
      readOnlySubtasks: previous?.readOnlySubtasks ?? false,
      teamMode: previous?.teamMode,
      teamProjectIds: previous?.teamProjectIds,
      continueSubtaskId: previous?.continueSubtaskId,
      goalId: null as string | null,
      triggerMessageId: null
    }
    if (key === 'teamMode') {
      next.teamMode = value
      next.continueSubtaskId = undefined
    } else if (key === 'teamProjectIds') {
      next.teamProjectIds = [...new Set(value)].slice(0, 4)
      next.autoContinue = false
    } else if (key === 'teamSession') {
      next.continueSubtaskId = value?.teamSessionId
      if (value) {
        next.teamMode = value.subtaskWritable ? 'write' : 'read'
        next.teamProjectIds = value.teamProjectId ? [value.teamProjectId] : undefined
        next.autoContinue = false
      }
    } else next[key] = value
    if (!next.teamMode || next.autoContinue) {
      next.teamProjectIds = undefined
      next.continueSubtaskId = undefined
    }
    if (next.autoContinue) next.goalId = previous?.goalId ?? activeGoalId.value
    if (next.autoContinue || next.projectChecks || next.readOnlySubtasks || next.teamMode)
      draft.runChoice = next
    else delete draft.runChoice
    runtimeError.value = ''
  }

  async function sendSelectedDraft(
    owner: AgentRuntimeOwner,
    draft: ComposerDraft,
    files: TextFileAttachment[],
    options: SendDraftOptions
  ): Promise<void> {
    const cid = owner.conversationId
    const imageAttachmentIds = draft.images.map((image) => image.id)
    const messageContent =
      draft.text.trim() || !imageAttachmentIds.length ? draft.text : '请描述这张图片。'
    const live = composerDrafts.get(cid)
    if (!draft.runChoice || !live.runChoice || admitting.value) return
    const choice = live.runChoice
    choice.triggerMessageId ??= createId('msg')
    draft.runChoice.triggerMessageId = choice.triggerMessageId
    const trigger = choice.triggerMessageId
    const sameDraft = (): boolean =>
      ownsRuntime(owner) &&
      live === composerDrafts.get(cid) &&
      JSON.stringify({ ...live, runInputs: [] }) === JSON.stringify({ ...draft, runInputs: [] })
    admitting.value = true
    runtimeError.value = ''
    try {
      if (!useSettingsStore().isModelReady) {
        runtimeError.value = '请先配置可用的模型。'
        return
      }
      if (choice.autoContinue && options.collaborationMode === 'plan') {
        runtimeError.value = '请先退出计划模式，再启动持续目标。'
        return
      }
      if (choice.autoContinue) {
        let goal = await loadActiveGoalForConversation(cid)
        if (!sameDraft() || goal === undefined) return
        if (choice.goalId && choice.goalId !== goal?.id) {
          runtimeError.value = '活动目标已变化，请重新选择。'
          return
        }
        if (!goal) {
          if (!draft.text.trim()) {
            runtimeError.value = '请填写要建立的持续目标。'
            return
          }
          if (!(await runOptions.refresh()) || !sameDraft()) {
            if (ownsRuntime(owner)) runtimeError.value = '当前服务尚不能登记持续目标，已保留草稿。'
            return
          }
          await updateConversationRemote(cid, {
            collaborationMode: 'goal',
            goalText: draft.text,
            goalStatus: 'running'
          })
          if (!sameDraft()) return
          goal = await loadActiveGoalForConversation(cid)
        }
        if (!sameDraft()) return
        if (!goal || !activeGoalId.value || goal.id !== activeGoalId.value) {
          runtimeError.value = '活动目标尚未核实，草稿已保留。'
          return
        }
        choice.goalId = draft.runChoice.goalId = goal.id
      }
      const request: RunOptionsIn = {
        triggerMessageId: trigger,
        autoContinue: choice.autoContinue,
        goalId: choice.autoContinue ? choice.goalId : null,
        projectChecks: choice.projectChecks,
        ...(choice.readOnlySubtasks ? { readOnlySubtasks: true } : {}),
        ...(choice.teamMode ? { teamMode: choice.teamMode } : {}),
        ...(choice.teamProjectIds?.length ? { teamProjectIds: choice.teamProjectIds } : {}),
        ...(choice.continueSubtaskId ? { continueSubtaskId: choice.continueSubtaskId } : {})
      }
      if (!(await runOptions.arm(request)) || !sameDraft()) return
      await chatHistoryMutationQueue
      if (!sameDraft()) return
      let user = activeMessages.value.find((m) => m.id === trigger)
      if (!user) {
        const message: ChatMessage = {
          id: trigger,
          role: 'user',
          content: messageContent,
          createdAt: Date.now(),
          ...(files.length ? { attachments: files } : {}),
          ...(imageAttachmentIds.length ? { imageAttachmentIds } : {}),
          ...(draft.references.length ? { workspaceReferences: draft.references } : {})
        }
        try {
          await createMessageRemote(cid, message)
          user = message
        } catch (error) {
          if (!(error instanceof ApiRequestError && error.code === 'message_exists')) throw error
          const data = await requestJson<MessagesOut>(
            `/api/v1/conversations/${encodeURIComponent(cid)}/messages`,
            undefined,
            '核对原消息失败'
          )
          user = data.messages.find((m) => m.id === trigger)
        }
      }
      if (!sameDraft()) return
      if (
        !user ||
        user.role !== 'user' ||
        user.content !== messageContent ||
        (user.imageAttachmentIds?.length ?? 0) !== imageAttachmentIds.length ||
        imageAttachmentIds.some((id, i) => id !== user?.imageAttachmentIds?.[i]) ||
        (user.attachments?.length ?? 0) !== files.length ||
        files.some(
          (f, i) =>
            f.name !== user!.attachments?.[i]?.name || f.content !== user!.attachments?.[i]?.content
        )
      ) {
        runtimeError.value = '此消息编号已经绑定其他内容，请撤销原登记后重新发送。'
        return
      }
      if (!activeMessages.value.some((m) => m.id === trigger))
        messages.value[cid] = [...activeMessages.value, user]
      // 从历史 GET 恢复的材料仍使用草稿中已取得的附件 ID。
      const source = [
        ...activeMessages.value.filter((m) => m.id !== trigger),
        { ...user, attachments: files }
      ]
      admitting.value = false
      composerDrafts.clear(cid)
      const accepted = await generateAssistantReply(
        {
          ...options,
          collaborationMode: choice.autoContinue ? 'goal' : options.collaborationMode,
          skillIds: draft.skillIds,
          admitted: request
        },
        source
      )
      if (!accepted && conversations.value.some((c) => c.id === cid))
        composerDrafts.restoreIfEmpty(cid, draft)
      if (ownsRuntime(owner)) await refreshRunOptions()
    } catch {
      if (ownsRuntime(owner))
        runtimeError.value = '本次发送尚未确认，草稿已保留。请刷新后核对原消息。'
    } finally {
      if (ownsRuntime(owner)) admitting.value = false
    }
  }

  async function requestManualContextCompression(): Promise<void> {
    const conversationId = activeConversationId.value
    if (!conversationId) {
      contextCompressionStore.setManualBlocked('当前没有可压缩的会话。')
      return
    }
    if (isGenerating.value) {
      contextCompressionStore.setManualBlocked('当前正在生成回复，请完成或停止后再压缩。')
      return
    }

    if (activeApprovals.value.some((approval) => approval.status === 'pending')) {
      contextCompressionStore.setManualBlocked('当前仍有待处理审批，请完成审批后再压缩。')
      return
    }

    const blockingRun = Object.values(agentRuns.value).find(
      (run) =>
        run.conversationId === conversationId &&
        (run.status === 'waiting_host' || run.status === 'waiting_approval')
    )
    if (blockingRun?.status === 'waiting_approval') {
      contextCompressionStore.setManualBlocked('当前仍有待处理审批，请完成审批后再压缩。')
      return
    }
    if (blockingRun?.status === 'waiting_host') {
      contextCompressionStore.setManualBlocked('当前任务正在等待宿主完成，请稍后再压缩。')
      return
    }

    if (contextCompressionStore.activeConversationId !== conversationId) {
      await contextCompressionStore.activateConversation(conversationId)
    }
    await contextCompressionStore.requestManualCompression()
  }

  async function executePlan(messageId: string): Promise<void> {
    const owner = captureRuntimeOwner()
    const { message } = findMessage(messageId)
    const planId = message?.planId ?? activePlan.value?.id
    if (!planId) {
      runtimeError.value = '计划尚未保存完成，请稍后再试。'
      return
    }
    const plan = await decidePlanRemote(activeConversationId.value, planId, {
      decision: 'start',
      assistantMessageId: messageId
    })
    if (!ownsRuntime(owner)) return
    plans.value[activeConversationId.value] =
      normalizePlan(plan).status === 'confirmed' ? null : normalizePlan(plan)
    markPlanStatus(messageId, 'accepted')
    if (plan.managedGoal) {
      const goal = await updateConversationRemote(owner.conversationId, {
        collaborationMode: 'goal',
        goalText: plan.contentMarkdown,
        goalStatus: 'running'
      })
      if (!ownsRuntime(owner)) return
      upsertConversation(normalizeConversation(goal))
      const draftState = composerDrafts.get(owner.conversationId)
      draftState.runChoice = {
        ...(draftState.runChoice ?? { projectChecks: false }),
        autoContinue: true,
        goalId: null,
        triggerMessageId: null
      }
    }
    draft.value = '我确认这个计划，请按计划开始执行。'
    await sendDraft({
      collaborationMode:
        plan.managedGoal || activeCollaborationMode.value === 'goal' ? 'goal' : 'chat',
      planId
    })
  }

  function revisePlan(messageId: string): void {
    const planId = findMessage(messageId).message?.planId ?? activePlan.value?.id
    if (planId) {
      queueChatHistoryMutation(async () => {
        const plan = await decidePlanRemote(activeConversationId.value, planId, {
          decision: 'revise',
          assistantMessageId: messageId
        })
        plans.value[activeConversationId.value] = normalizePlan(plan)
      }, '修改计划状态失败')
    }
    markPlanStatus(messageId, 'dismissed')
    draft.value = '请基于刚才的计划继续修改：'
  }

  function dismissPlan(messageId: string): void {
    const planId = findMessage(messageId).message?.planId ?? activePlan.value?.id
    if (planId) {
      queueChatHistoryMutation(async () => {
        await decidePlanRemote(activeConversationId.value, planId, {
          decision: 'exit',
          assistantMessageId: messageId
        })
        plans.value[activeConversationId.value] = null
      }, '退出计划失败')
    }
    markPlanStatus(messageId, 'dismissed')
  }

  async function clearGoal(): Promise<void> {
    const conversationId = activeConversationId.value
    if (!conversationId) return
    if (managedGoal.value && runOptions.current?.state !== 'closed') {
      if (!(await revokeRunOptions()) || conversationId !== activeConversationId.value) return
    }
    updateConversationCollaborationLocal(conversationId, {
      collaborationMode: 'chat',
      goalText: null,
      goalStatus: 'idle'
    })
    queueChatHistoryMutation(async () => {
      await updateConversationRemote(conversationId, {
        collaborationMode: 'chat',
        goalText: null,
        goalStatus: 'idle',
        updatedAt: Date.now()
      })
    }, '清除目标失败')
  }

  async function confirmGoalCompleted(): Promise<void> {
    const conversationId = activeConversationId.value
    if (!conversationId) return
    if (managedGoal.value) {
      const run = optionsRun.value
      const tag = runOptions.etag
      const checkpoint = run?.loop?.checkpointId
      if (
        confirming.value ||
        isGenerating.value ||
        !managedConfirmation.value ||
        !run ||
        !tag ||
        !checkpoint
      )
        return
      const owner = captureRuntimeOwner()
      confirming.value = true
      try {
        if (
          confirmedRun.value?.tag !== tag ||
          confirmedRun.value?.runId !== run.id ||
          confirmedRun.value?.checkpointId !== checkpoint
        ) {
          await requestJson<Conversation>(
            `/api/v1/conversations/${encodeURIComponent(conversationId)}`,
            {
              method: 'PATCH',
              headers: { ...jsonHeaders(), 'If-Match': tag },
              body: JSON.stringify({ goalStatus: 'completed' })
            },
            '确认目标验收失败'
          )
          if (!ownsRuntime(owner)) return
          confirmedRun.value = { runId: run.id, checkpointId: checkpoint, tag }
        }
        await resumeAgentRun(run.id)
        if (ownsRuntime(owner)) await refreshRunOptions()
      } catch (error) {
        if (ownsRuntime(owner)) {
          runtimeError.value = getReadableErrorMessage(error, '验收状态已变化，请重新核对。')
          await runOptions.refresh()
        }
      } finally {
        if (ownsRuntime(owner)) confirming.value = false
      }
      return
    }
    updateConversationCollaborationLocal(conversationId, {
      collaborationMode: 'chat',
      goalText: activeGoalText.value,
      goalStatus: 'completed'
    })
    queueChatHistoryMutation(async () => {
      await updateConversationRemote(conversationId, {
        collaborationMode: 'chat',
        goalText: activeGoalText.value,
        goalStatus: 'completed',
        updatedAt: Date.now()
      })
    }, '确认目标完成失败')
  }

  async function resumeGoal(): Promise<void> {
    const conversationId = activeConversationId.value
    const goalText = activeGoalText.value
    if (!conversationId || !goalText) return
    if (managedGoal.value && runOptions.current?.state !== 'closed') {
      const run = optionsRun.value
      if (run?.status === 'waiting_host' && !managedConfirmation.value) await resumeAgentRun(run.id)
      else await refreshRunOptions()
      return
    }
    updateConversationCollaborationLocal(conversationId, {
      collaborationMode: 'goal',
      goalText,
      goalStatus: 'running'
    })
    queueChatHistoryMutation(async () => {
      await updateConversationRemote(conversationId, {
        collaborationMode: 'goal',
        goalText,
        goalStatus: 'running',
        updatedAt: Date.now()
      })
    }, '恢复目标失败')
    draft.value =
      '继续推进当前目标。请基于上方已持久化的 Todo 和 Evidence，只处理尚未完成或阻塞的步骤；每完成一步必须调用 complete_step 写入证据，全部完成后再请求我确认。'
    await sendDraft({ collaborationMode: 'goal' })
  }

  async function renewGoalBudget(): Promise<void> {
    const owner = captureRuntimeOwner()
    const option = runOptions.current
    if (!owner.conversationId || !option || !canRenewGoal.value) return
    const renewal =
      option.pendingRenewal ??
      (option.canRenew
        ? { requestId: crypto.randomUUID(), expectedRevision: option.revision }
        : null)
    if (!renewal) return
    await generateAssistantReply({ collaborationMode: 'goal', renewal })
    if (ownsRuntime(owner)) await refreshRunOptions()
  }

  const canRenewGoal = computed(
    () =>
      servicesStore.canUseAi &&
      canStartGeneration() &&
      Boolean(runOptions.current?.canRenew || runOptions.current?.pendingRenewal)
  )

  // 删除最后一条助手回复，并基于剩余上下文重新生成。
  async function retryLastAssistantMessage(): Promise<void> {
    if (!servicesStore.canUseAi) {
      runtimeError.value = servicesStore.aiUnavailableMessage
      return
    }
    if (!canStartGeneration()) {
      return
    }

    const conversationId = activeConversationId.value
    const conversationMessages = messages.value[conversationId] ?? []
    const latestAssistantIndex = conversationMessages.length - 1
    const latestMessage = conversationMessages[latestAssistantIndex]
    const hasUserBeforeAssistant = conversationMessages
      .slice(0, latestAssistantIndex)
      .some((message) => message.role === 'user')

    if (!latestMessage || latestMessage.role !== 'assistant' || !hasUserBeforeAssistant) {
      return
    }
    const trigger = conversationMessages
      .slice(0, -1)
      .findLast(
        (m) =>
          m.role === 'user' &&
          (!inputReceiptsByMessage.value.has(m.id) ||
            inputReceiptsByMessage.value.get(m.id)?.state === 'consumed')
      )
    if (!trigger) return

    await generateAssistantReply({}, conversationMessages.slice(0, latestAssistantIndex), () => {
      messages.value[conversationId] = messages.value[conversationId].filter(
        (message) => message.id !== latestMessage.id
      )
      touchConversation(conversationId)
      queueChatHistoryMutation(async () => {
        await truncateMessagesRemote(conversationId, latestMessage.id, true)
      }, '截断会话消息失败')
    })
  }

  // 编辑已发送的用户消息后重发：保留该用户消息，截断它之后的上下文。
  async function resendEditedUserMessage(messageId: string, content: string): Promise<void> {
    if (!servicesStore.canUseAi) {
      runtimeError.value = servicesStore.aiUnavailableMessage
      return
    }
    const normalizedContent = content.trim()

    if (!normalizedContent || !canStartGeneration()) {
      return
    }

    const conversationId = activeConversationId.value
    const conversationMessages = messages.value[conversationId] ?? []
    const targetMessageIndex = conversationMessages.findIndex(
      (message) => message.id === messageId && message.role === 'user'
    )

    if (targetMessageIndex < 0) {
      return
    }

    const targetMessage = {
      ...conversationMessages[targetMessageIndex],
      content: normalizedContent
    }
    if (inputReceiptsByMessage.value.has(messageId)) {
      runtimeError.value = '请通过补充回执核对原文或显式发送待下轮消息。'
      return
    }
    if (
      conversationMessages[targetMessageIndex].content.includes('<uikana-context') &&
      !normalizedContent.includes('<uikana-context')
    ) {
      runtimeError.value = '这条历史消息含旧格式资料，请在输入框单独填写新的要求。原文已保留。'
      return
    }
    const requestMessages = [...conversationMessages.slice(0, targetMessageIndex), targetMessage]
    const oldIds = new Set(conversationMessages.map((message) => message.id))
    const completed = await generateAssistantReply({}, requestMessages, () => {
      messages.value[conversationId] = [
        ...requestMessages,
        ...messages.value[conversationId].filter((message) => !oldIds.has(message.id))
      ]
      touchConversation(conversationId)
      queueChatHistoryMutation(async () => {
        await updateMessageRemote(conversationId, targetMessage.id, {
          content: targetMessage.content,
          attachments: cloneAttachments(targetMessage.attachments)
        })
        await truncateMessagesRemote(conversationId, targetMessage.id, false)
      }, '保存编辑后的消息失败')
    })
    if (!completed && activeConversationId.value === conversationId && !draft.value) {
      draft.value = normalizedContent
    }
  }

  // 调试备用入口也复用流式业务 API，避免回到旧的 llm IPC。
  async function sendDraftOnce(): Promise<void> {
    await sendDraft()
  }

  function canStartGeneration(): boolean {
    if (
      extensionsStore.isSavingOverrides ||
      hasPendingAgentRun.value ||
      inputHistoryPending.value
    ) {
      return false
    }
    return canStartChatGeneration({
      isGenerating: isGenerating.value,
      isSavingToolSettings: isSavingToolSettings.value,
      isSavingConversationSetting: ragStore.isSavingConversationSetting
    })
  }

  // 从输入框组件更新草稿内容。
  function setDraft(value: string): void {
    draft.value = value
  }

  async function streamAssistantReply(
    request: {
      conversationId: string
      messages: { id: string; role: MessageRole; content: string; imageAttachmentIds?: string[] }[]
      attachmentIds?: string[]
      ragMode?: 'disabled'
      skillIds?: string[]
      collaborationMode?: CollaborationMode
      goalText?: string
      planId?: string
      goalPlanning?: boolean
      goalPlannerModel?: string
    },
    signal: AbortSignal,
    onDelta: (delta: string) => void,
    onMessage: (data: unknown) => void,
    allowManaged = false,
    renewal?: SendDraftOptions['renewal']
  ): Promise<ChatStreamDonePayload> {
    servicesStore.assertAiReady()
    const response = await fetch(
      `${businessApiBaseUrl}/api/v1/chat/${renewal ? 'goal/renew' : 'stream'}`,
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Accept: 'text/event-stream'
        },
        body: JSON.stringify(
          renewal ? { conversationId: request.conversationId, ...renewal } : request
        ),
        signal
      }
    )

    if (!response.ok || !response.body) {
      throw await readHttpError(response)
    }

    return readAssistantStream(response, signal, onDelta, onMessage, '', allowManaged)
  }

  async function readAssistantStream(
    response: Response,
    signal: AbortSignal,
    onDelta: (delta: string) => void,
    onMessage: (data: unknown) => void,
    expectedRunId = '',
    allowManaged = false
  ): Promise<ChatStreamDonePayload> {
    if (!response.body) throw new Error('执行连接未返回数据，请刷新状态后重试。')

    const reader = response.body.getReader()
    const cancelReader = (): void => {
      void reader.cancel().catch(() => {})
    }
    signal.addEventListener('abort', cancelReader, { once: true })
    const decoder = new TextDecoder()
    let buffer = ''
    let donePayload: ChatStreamDonePayload | undefined
    let streamRunId = expectedRunId
    let committed = false
    const checkpointDeltas = new Map<string, string>()
    let finalCandidate = ''
    const handleMessage = (data: unknown): void => {
      if (!isPlainRecord(data)) return
      if (data.conversationId && data.conversationId !== activeConversationId.value) return
      const runId = typeof data.runId === 'string' ? data.runId : ''
      if (
        ['agent_loop_state', 'agent_input_status'].includes(String(data.kind)) &&
        isUuid(data.parentRunId)
      ) {
        if (
          (data.rootRunId ?? data.parentRunId) === streamRunId &&
          isUuid(runId) &&
          runId !== streamRunId
        )
          onMessage(data)
        return
      }
      if (data.kind === 'goal_turn_committed') {
        if (
          !allowManaged ||
          !isUuid(runId) ||
          runId !== streamRunId ||
          data.messageId !== `goal-${runId}`
        )
          return
        committed = true
        checkpointDeltas.clear()
        finalCandidate = ''
        onMessage(data)
        return
      }
      if (data.kind === 'agent_input_status' && (!streamRunId || runId !== streamRunId)) return
      if (streamRunId && runId && runId !== streamRunId) {
        if (
          !allowManaged ||
          !committed ||
          data.kind !== 'assistant_start' ||
          !isUuid(runId) ||
          finalMessageIdsByRun.has(runId)
        )
          return
        committed = false
      }
      if (runId) streamRunId = runId
      onMessage(data)
    }
    const handleDelta = (delta: string, checkpointId?: string): void => {
      if (donePayload || (streamRunId && finalMessageIdsByRun.has(streamRunId))) return
      if (checkpointId)
        checkpointDeltas.set(checkpointId, (checkpointDeltas.get(checkpointId) ?? '') + delta)
      else if (streamRunId && agentRuns.value[streamRunId]?.loop) finalCandidate += delta
      else onDelta(delta)
    }

    try {
      while (true) {
        const { done, value } = await reader.read()

        if (done) {
          break
        }

        buffer += decoder.decode(value, { stream: true })
        const result = consumeSseBuffer(buffer, handleDelta, handleMessage)
        buffer = result.buffer
        donePayload = result.donePayload ?? donePayload
        if (donePayload) break
      }

      buffer += decoder.decode()
      if (!donePayload) {
        const result = consumeSseBuffer(buffer, handleDelta, handleMessage, true)
        donePayload = result.donePayload
      }
    } catch (error) {
      if (signal.aborted) {
        return { status: 'cancelled', ...(streamRunId ? { runId: streamRunId } : {}) }
      }
      await reader.cancel().catch(() => {})
      throw error
    } finally {
      signal.removeEventListener('abort', cancelReader)
      reader.releaseLock()
    }
    if (signal.aborted) return { status: 'cancelled', runId: streamRunId }
    if (!donePayload) {
      if (signal.aborted) return { status: 'cancelled', runId: streamRunId }
      throw new Error('执行连接已断开，运行状态尚未确认；请刷新状态后手动继续。')
    }
    if (streamRunId && donePayload.runId && streamRunId !== donePayload.runId)
      throw new ChatStreamError(
        'agent_protocol_invalid',
        agentLoopErrorMessage('agent_protocol_invalid')
      )
    donePayload.runId ||= streamRunId || undefined
    const loop = normalizeAgentLoop(donePayload.loop)
    if (donePayload.loop != null && !loop)
      throw new ChatStreamError(
        'agent_protocol_invalid',
        agentLoopErrorMessage('agent_protocol_invalid')
      )
    const currentLoop = streamRunId ? agentRuns.value[streamRunId]?.loop : null
    const relation = loop ? compareAgentLoop(currentLoop, loop) : null
    if (relation === 'conflict')
      throw new ChatStreamError(
        'agent_protocol_invalid',
        agentLoopErrorMessage('agent_protocol_invalid')
      )
    const acceptedFinal =
      loop?.phase === 'terminal' &&
      (relation === 'newer' || relation === 'duplicate') &&
      agentLoopRunStatus(loop) ===
        (donePayload.status === 'plan_ready' ? 'completed' : donePayload.status)
    if (
      acceptedFinal &&
      checkpointDeltas.size &&
      (!loop?.checkpointId || [...checkpointDeltas.keys()].some((id) => id !== loop.checkpointId))
    ) {
      throw new ChatStreamError(
        'agent_protocol_invalid',
        agentLoopErrorMessage('agent_protocol_invalid')
      )
    }
    if (
      acceptedFinal &&
      loop &&
      loop.checkpointId &&
      !(streamRunId && finalMessageIdsByRun.has(streamRunId))
    ) {
      const candidate = checkpointDeltas.get(loop.checkpointId)
      if (candidate) onDelta(candidate)
    } else if (
      acceptedFinal &&
      finalCandidate &&
      !(streamRunId && finalMessageIdsByRun.has(streamRunId))
    ) {
      onDelta(finalCandidate)
    }
    return donePayload
  }

  function consumeSseBuffer(
    buffer: string,
    onDelta: (delta: string, checkpointId?: string) => void,
    onMessage: (data: unknown) => void,
    flush = false
  ): { buffer: string; donePayload?: ChatStreamDonePayload } {
    let nextBuffer = buffer
    let donePayload: ChatStreamDonePayload | undefined

    while (true) {
      const boundaryIndex = nextBuffer.indexOf('\n\n')

      if (boundaryIndex < 0) {
        break
      }

      const rawEvent = nextBuffer.slice(0, boundaryIndex)
      nextBuffer = nextBuffer.slice(boundaryIndex + 2)
      donePayload = handleSseEvent(rawEvent, onDelta, onMessage) ?? donePayload
      if (donePayload) return { buffer: '', donePayload }
    }

    if (flush && nextBuffer.trim()) {
      donePayload = handleSseEvent(nextBuffer, onDelta, onMessage) ?? donePayload
      return { buffer: '', donePayload }
    }

    return { buffer: nextBuffer, donePayload }
  }

  function handleSseEvent(
    rawEvent: string,
    onDelta: (delta: string, checkpointId?: string) => void,
    onMessage: (data: unknown) => void
  ): ChatStreamDonePayload | undefined {
    const payload = parseSseEvent(rawEvent)

    if (!payload) {
      return
    }

    if (payload.event === 'message') {
      onMessage(payload.data)
      return
    }

    if (payload.event === 'done') {
      return payload.data as ChatStreamDonePayload
    }

    if (payload.event === 'delta') {
      const delta =
        typeof payload.data === 'object' && payload.data && 'delta' in payload.data
          ? String(payload.data.delta ?? '')
          : ''

      if (delta) {
        const checkpointId =
          isPlainRecord(payload.data) && typeof payload.data.checkpointId === 'string'
            ? payload.data.checkpointId
            : undefined
        onDelta(delta, checkpointId)
      }
      return
    }

    if (payload.event === 'error') {
      const errorPayload = payload.data as ChatStreamErrorPayload
      const detail = isPlainRecord(errorPayload.detail) ? errorPayload.detail : {}
      const code = errorPayload.code || String(detail.code ?? '')
      const remoteMessage = errorPayload.message || String(detail.message ?? '')
      throw new ChatStreamError(
        code,
        formatChatStreamError(code, remoteMessage, translateApiErrorCode(code), '模型调用失败')
      )
    }

    if (payload.event === 'abort') return { status: 'cancelled' }

    return undefined
  }

  function parseSseEvent(rawEvent: string): ChatStreamPayload | null {
    const lines = rawEvent.split('\n')
    const eventLine = lines.find((line) => line.startsWith('event:'))
    const dataLines = lines.filter((line) => line.startsWith('data:'))
    const event = eventLine?.slice('event:'.length).trim()

    if (!event || !isSseEventType(event)) {
      return null
    }

    const rawData = dataLines.map((line) => line.slice('data:'.length).trimStart()).join('\n')

    try {
      return {
        event,
        data: rawData ? JSON.parse(rawData) : {}
      }
    } catch {
      throw new Error('模型服务返回了无效的流式数据。')
    }
  }

  function isSseEventType(event: string): event is SseEventType {
    return ['message', 'delta', 'done', 'error', 'abort'].includes(event)
  }

  async function resumeAgentRun(runId: string): Promise<void> {
    const conversationId = agentRuns.value[runId]?.conversationId ?? activeConversationId.value

    if (
      !conversationId ||
      conversationId !== activeConversationId.value ||
      (resumeOwners.has(runId) && ownsRuntime(resumeOwners.get(runId)!)) ||
      isGenerating.value ||
      finalMessageIdsByRun.has(runId) ||
      agentRuns.value[runId]?.loop?.phase === 'terminal' ||
      (agentRuns.value[runId] &&
        clarificationTicket(agentRuns.value[runId]) &&
        !canResumeClarification(agentRuns.value[runId])) ||
      ['completed', 'failed', 'cancelled', 'interrupted'].includes(agentRuns.value[runId]?.status)
    ) {
      return
    }

    if (!servicesStore.canUseAi) {
      runtimeError.value = servicesStore.aiUnavailableMessage
      return
    }

    const owner = captureRuntimeOwner()
    const run = agentRuns.value[runId]
    const ticket = run && clarificationTicket(run)
    if (ticket) {
      autoResumedTickets.add(`${runId}/${ticket}`)
      clarificationResumes.delete(runId)
    }
    resumeOwners.set(runId, owner)
    resumingRunIds.value = [...resumingRunIds.value, runId]
    replyRevision += 1
    isGenerating.value = true
    runtimeError.value = ''
    generationStartedAt.value = Date.now()
    activeThinkingCommandId.value = ''
    const pendingMessageId = pendingAssistantMessageIdsByRun.value[runId]
    const pendingMessage = pendingMessageId ? findMessage(pendingMessageId).message : undefined
    const assistantMessage =
      pendingMessage ?? addMessage('assistant', '', undefined, { persist: false })
    const streamController = new AbortController()
    activeChatStreamController = streamController
    activeChatRunId = runId
    let persistFinal = false

    try {
      servicesStore.assertAiReady()
      const response = await fetch(
        `${businessApiBaseUrl}/api/v1/agent-runs/${encodeURIComponent(runId)}/resume/stream`,
        {
          method: 'POST',
          headers: { Accept: 'text/event-stream' },
          signal: streamController.signal
        }
      )

      if (!response.ok || !response.body) {
        throw await readHttpError(response)
      }

      const donePayload = await readAssistantStream(
        response,
        streamController.signal,
        (delta) => {
          if (ownsRuntime(owner)) appendMessageContent(assistantMessage.id, delta)
        },
        (data) => {
          if (ownsRuntime(owner)) handleToolStreamMessage(data, conversationId, assistantMessage.id)
        },
        runId,
        managedGoal.value && runOptions.current?.currentRunId === runId
      )
      if (!ownsRuntime(owner)) return
      persistFinal = completeAssistantStream(donePayload, conversationId, assistantMessage, runId)
      removeCommittedGoalPlaceholder(donePayload, conversationId, assistantMessage)
      if (persistFinal) {
        pendingHistoryCommitsByRun.get(runId)?.()
        pendingHistoryCommitsByRun.delete(runId)
      }
    } catch (error) {
      if (!streamController.signal.aborted && ownsRuntime(owner)) {
        if (error instanceof ChatStreamError && error.code === 'agent_protocol_invalid') {
          streamController.abort()
          failAgentProtocol(runId, conversationId)
          assistantMessage.content = ''
        }
        if (activeConversationId.value === conversationId) {
          runtimeError.value = getAgentRuntimeError(error, '恢复执行失败，请刷新后手动重试。')
        }
        if (
          (isUuid(runId) &&
            !(error instanceof ChatStreamError && error.code === 'agent_protocol_invalid')) ||
          (error instanceof ChatStreamError && error.code === 'agent_checkpoint_conflict')
        )
          void refreshAgentRun(runId)
        if (!pendingMessage) {
          messages.value[conversationId] = (messages.value[conversationId] ?? []).filter(
            (item) => item.id !== assistantMessage.id
          )
        }
      }
    } finally {
      if (
        persistFinal &&
        ownsRuntime(owner) &&
        assistantMessage.content.trim() &&
        conversationId &&
        messages.value[conversationId]?.some((item) => item.id === assistantMessage.id)
      ) {
        queueChatHistoryMutation(async () => {
          await createMessageRemote(conversationId, assistantMessage)
        }, '保存助手回复失败')
      }

      if (resumeOwners.get(runId) === owner) resumeOwners.delete(runId)
      if (ownsRuntime(owner))
        resumingRunIds.value = resumingRunIds.value.filter((id) => id !== runId)
      if (activeChatStreamController === streamController) {
        isGenerating.value = false
        generationStartedAt.value = null
        isStopRequested.value = false
        if (persistFinal) activeThinkingCommandId.value = ''
        activeChatStreamController = null
        activeChatRunId = null
        resumeAfterInput()
      }
    }
  }

  function handleToolStreamMessage(
    data: unknown,
    conversationId: string,
    assistantMessageId?: string
  ): void {
    if (!data || typeof data !== 'object' || !('kind' in data)) {
      return
    }

    const payload = data as Record<string, unknown>
    if (
      activeConversationId.value !== conversationId ||
      (payload.conversationId && payload.conversationId !== conversationId)
    )
      return
    const kind = String(payload.kind ?? '')
    const isKernel = payload.runtimeOwner === 'kernel'
    const runId = typeof payload.runId === 'string' ? payload.runId : ''
    const fileChangesStore = useFileChangesStore()

    if (
      runId &&
      agentRuns.value[runId]?.conversationId &&
      agentRuns.value[runId].conversationId !== conversationId
    )
      return
    if (kind === 'agent_input_status') {
      const run = agentRuns.value[runId]
      const receipt = parseInputReceipt(payload, conversationId, runId)
      if (!receipt || !run) return
      run.inputs = mergeInputReceipt(run.inputs ?? [], receipt)
      // SSE 仅确认控制状态。由同载荷的 POST 回执触发推进，原文冲突仍可安全对账。
      reconcileInputDrafts()
      if (!run.parentRunId) void hydrateInputMessages()
      return
    }
    if (kind === 'agent_loop_state' && isUuid(payload.parentRunId)) {
      const operation = Object.values(agentOperations.value).find(
        (item) =>
          item.conversationId === conversationId &&
          item.runId === payload.parentRunId &&
          ((item.subjectType === 'agent_run' && item.subjectId === runId) ||
            (item.subjectType === 'agent_run_group' && item.childRunIds?.includes(runId ?? '')))
      )
      const loop = normalizeAgentLoop(payload.loop)
      if (operation && loop && isUuid(runId))
        upsertAgentRun({
          id: runId,
          conversationId,
          parentRunId: operation.runId,
          ...teamRunMetadata(payload),
          ...(typeof payload.subtaskProfile === 'string'
            ? { subtaskProfile: payload.subtaskProfile }
            : {}),
          ...(payload.subtaskWritable === true ? { subtaskWritable: true } : {}),
          loop,
          status: agentLoopRunStatus(loop),
          updatedAt: Date.now()
        })
      return
    }
    if (kind === 'goal_turn_committed' && isUuid(runId) && payload.messageId === `goal-${runId}`) {
      finalMessageIdsByRun.set(runId, payload.messageId)
      committedGoalMessages.set(runId, { conversationId, messageId: payload.messageId })
      delete pendingAssistantMessageIdsByRun.value[runId]
      const message = assistantMessageId ? findMessage(assistantMessageId).message : undefined
      if (message) {
        delete message.thinking
        message.content = ''
      }
      void recoverGoalMessages(captureRuntimeOwner())
      void refreshAgentRun(runId)
      return
    }
    if (runId && assistantMessageId && !finalMessageIdsByRun.has(runId)) {
      pendingAssistantMessageIdsByRun.value[runId] = assistantMessageId
    }
    if (kind === 'agent_loop_state') {
      const loop = normalizeAgentLoop(payload.loop)
      if (!runId || !loop) {
        failAgentProtocol(runId, conversationId)
        throw new ChatStreamError(
          'agent_protocol_invalid',
          agentLoopErrorMessage('agent_protocol_invalid')
        )
      }
      upsertAgentRun({
        id: runId,
        conversationId,
        status: agentLoopRunStatus(loop),
        loop,
        updatedAt: Date.now()
      })
      return
    }

    if (ragStore.consumeSseEvent(payload, conversationId, assistantMessageId)) {
      if (assistantMessageId) {
        const { message } = findMessage(assistantMessageId)
        const citations = ragStore.citationsByMessageId[assistantMessageId]
        if (message && citations)
          message.ragCitations = citations.map((citation) => ({ ...citation }))
      }
      return
    }

    if (contextCompressionStore.consumeSseEvent(payload, conversationId)) {
      return
    }

    if (runId && !isKernel) {
      void fileChangesStore.registerRun(runId, conversationId)
    }

    if (fileChangesStore.consumeSseEvent(payload, conversationId)) {
      return
    }

    if (extensionsStore.consumeSseEvent(payload, conversationId)) {
      if (runId) {
        upsertAgentRun({
          id: runId,
          conversationId,
          status: 'running',
          updatedAt: Date.now()
        })
      }
      return
    }

    if (kind === 'workspace_access_status') {
      applyWorkspaceAccessEvent(payload, conversationId)
      return
    }

    if (kind === 'plan_proposed' && isPlainRecord(payload.plan)) {
      const plan = normalizePlan(payload.plan as unknown as PlanOut)
      plans.value[conversationId] = plan
      if (assistantMessageId) {
        const { message } = findMessage(assistantMessageId)
        if (message) {
          message.planStatus = 'pending'
          message.planId = plan.id
        }
      }
      return
    }

    if ((kind === 'thinking_delta' || kind === 'agent_thinking') && assistantMessageId) {
      appendMessageThinking(
        assistantMessageId,
        String(kind === 'agent_thinking' ? (payload.content ?? '') : (payload.delta ?? ''))
      )
      return
    }

    if (kind === 'kernel_plan' && assistantMessageId && Array.isArray(payload.entries)) {
      const steps = payload.entries
        .filter(isPlainRecord)
        .map((step) => {
          const marker = step.status === 'completed' ? '[x]' : '[ ]'
          return typeof step.content === 'string' ? '- ' + marker + ' ' + step.content : ''
        })
        .filter(Boolean)
      if (steps.length) appendMessageThinking(assistantMessageId, '\n' + steps.join('\n') + '\n')
      return
    }

    if (kind === 'agent_operation_status' && isPlainRecord(payload.operation)) {
      const operation = normalizeAgentOperation(payload.operation)
      if (operation.conversationId !== conversationId) return
      const previous = agentOperations.value[operation.id]
      agentOperations.value[operation.id] = operation
      if (assistantMessageId && previous?.status !== operation.status) {
        const suffix = formatAgentOperationStatus(operation.status)
        appendMessageThinking(
          assistantMessageId,
          `${operation.publicSummary}${suffix ? ` · ${suffix}` : ''}\n`
        )
      }
      if (['requested', 'waiting_host', 'running'].includes(operation.status)) {
        upsertAgentRun({
          id: operation.runId,
          conversationId: operation.conversationId || conversationId,
          status: 'waiting_host',
          updatedAt: operation.updatedAt
        })
      }
      return
    }

    if (kind === 'goal_state') {
      if (isPlainRecord(payload.goal)) {
        const goal = normalizeGoalOut(payload.goal as unknown as GoalOut)
        goalStates.value[conversationId] = goalToRuntimeState(goal)
        syncConversationGoal(conversationId, goal)
      } else {
        goalStates.value[conversationId] = normalizeGoalRuntimeState(payload)
      }
      return
    }

    if (kind === 'assistant_start' && runId) {
      if (isGenerating.value && isUuid(runId)) activeChatRunId = runId
      upsertAgentRun({
        id: runId,
        conversationId,
        status: 'running',
        updatedAt: Date.now()
      })
      return
    }

    if (
      (kind === 'tool_call_started' ||
        kind === 'tool_call_progress' ||
        kind === 'tool_call_done') &&
      runId
    ) {
      const toolName = String(payload.toolName ?? '')

      if (isFileToolName(toolName)) {
        upsertFileToolActivity(payload, conversationId, runId, toolName, kind)
      } else if (
        isKernel &&
        toolName === 'bash' &&
        kind === 'tool_call_started' &&
        assistantMessageId
      ) {
        const args = isPlainRecord(payload.args) ? payload.args : {}
        if (typeof args.command === 'string')
          appendMessageThinking(assistantMessageId, '\n' + args.command + '\n')
      }

      upsertAgentRun({
        id: runId,
        conversationId,
        status: 'running',
        updatedAt: Date.now()
      })
      return
    }

    if (kind === 'approval_requested') {
      const approval = normalizeApproval(payload, runId)
      approvals.value[approval.id] = approval
      upsertAgentRun({
        id: approval.runId,
        conversationId,
        status: 'waiting_approval'
      })
      return
    }

    if (kind === 'approval_resolved') {
      const approval = normalizeApproval(payload, runId)
      approvals.value[approval.id] = approval
      return
    }

    terminalJobsStore.consumeChatCommandEvent(payload, conversationId)

    if (kind === 'command_job_started' || kind === 'command_job_status') {
      const source = isPlainRecord(payload.job) ? payload.job : payload
      const job = normalizeCommandJob({ ...source, conversationId })
      upsertCommandJob(job)

      if (kind === 'command_job_started' && job.status === 'running') {
        // 后开始的命令直接替换上一条，聊天区不累积历史命令。
        activeThinkingCommandId.value = job.id
      }
      return
    }

    if (kind === 'command_job_output') {
      const jobId = String(payload.jobId ?? payload.id ?? '')

      if (jobId) {
        appendCommandJobOutput(jobId, conversationId, payload)
      }
      return
    }

    if (kind === 'run_status') {
      upsertAgentRun(normalizeAgentRun({ ...payload, conversationId }))
      if (
        runId &&
        !isKernel &&
        ['completed', 'failed', 'interrupted', 'cancelled'].includes(String(payload.status))
      ) {
        void fileChangesStore.loadRunChanges(runId, true)
      }
    }
  }

  function applyWorkspaceAccessEvent(
    payload: Record<string, unknown>,
    conversationId: string
  ): void {
    const currentWorkspace = workspaces.value[conversationId]
    const accessStatus = normalizeWorkspaceAccessStatus(payload.accessStatus)

    if (!currentWorkspace && !payload.workspacePath) {
      return
    }

    const nextWorkspace = normalizeWorkspace({
      ...currentWorkspace,
      workspaceId:
        typeof payload.workspaceId === 'string'
          ? payload.workspaceId
          : (currentWorkspace?.workspaceId ?? null),
      workspacePath:
        typeof payload.workspacePath === 'string'
          ? payload.workspacePath
          : (currentWorkspace?.workspacePath ?? null),
      accessStatus,
      runtimeOwner:
        typeof payload.runtimeOwner === 'string'
          ? payload.runtimeOwner
          : (currentWorkspace?.runtimeOwner ?? null),
      accessCheckedAt:
        numberOrUndefined(payload.checkedAt ?? payload.accessCheckedAt) ?? Date.now(),
      accessErrorCode:
        typeof (payload.errorCode ?? payload.accessErrorCode) === 'string'
          ? String(payload.errorCode ?? payload.accessErrorCode)
          : null,
      missing: accessStatus === 'missing'
    })
    workspaces.value[conversationId] = nextWorkspace
    mergeWorkspaceFolderFromWorkspace(conversationId, nextWorkspace)

    const message = typeof payload.message === 'string' ? payload.message : ''
    const translated = translateApiErrorCode(nextWorkspace.accessErrorCode ?? undefined)
    workspaceError.value =
      accessStatus === 'ok' || accessStatus === 'unknown' ? '' : translated || message
  }

  function upsertFileToolActivity(
    payload: Record<string, unknown>,
    conversationId: string,
    runId: string,
    toolName: FileToolName,
    kind: string
  ): void {
    const args = isPlainRecord(payload.args) ? payload.args : {}
    const result = isPlainRecord(payload.result) ? payload.result : {}
    const id = String(payload.toolCallId ?? `${runId}:${toolName}:${getToolRelativePath(args)}`)
    const errorCode = String(result.code ?? payload.errorCode ?? '')
    const rawError = String(payload.error ?? result.message ?? '')
    const failed = kind === 'tool_call_done' && (result.ok === false || Boolean(rawError))
    const existing = fileToolActivities.value[id]
    const relativePath = Object.keys(args).length
      ? getToolRelativePath(args)
      : (existing?.relativePath ?? '未提供相对路径')
    const readableError = failed
      ? translateApiErrorCode(errorCode) || rawError || '文件工具执行失败，请检查工作区访问状态。'
      : ''

    fileToolActivities.value[id] = {
      id,
      conversationId,
      runId,
      toolName,
      relativePath,
      status: kind === 'tool_call_done' ? (failed ? 'failed' : 'completed') : 'running',
      ...(errorCode ? { errorCode } : {}),
      ...(readableError ? { error: readableError } : {}),
      updatedAt: Date.now()
    }

    if (failed && payload.runtimeOwner !== 'kernel') {
      runtimeError.value = readableError
    }
  }

  function appendCommandJobOutput(
    jobId: string,
    conversationId: string,
    payload: Record<string, unknown>
  ): void {
    if (commandJobs.value[jobId]) {
      mergeCommandJobOutput(jobId, {
        output: String(payload.output ?? payload.delta ?? ''),
        cursor: payload.cursor ?? payload.outputCursor,
        truncated: payload.truncated
      })
      return
    }

    upsertCommandJob(
      normalizeCommandJob({
        id: jobId,
        conversationId,
        command: payload.command,
        status: 'running',
        output: String(payload.output ?? payload.delta ?? ''),
        outputCursor:
          numberOrUndefined(payload.cursor ?? payload.outputCursor) ??
          String(payload.output ?? payload.delta ?? '').length,
        outputTruncated: payload.truncated === true
      })
    )
  }

  function mergeCommandJobOutput(
    jobId: string,
    payload: { output?: unknown; cursor?: unknown; truncated?: unknown }
  ): void {
    const job = commandJobs.value[jobId]

    if (!job) {
      return
    }

    const output = String(payload.output ?? '')
    const cursor = numberOrUndefined(payload.cursor)
    const isTruncated = payload.truncated === true

    if (isTruncated) {
      commandJobs.value[jobId] = {
        ...job,
        output,
        outputCursor: Math.max(job.outputCursor, cursor ?? job.outputCursor),
        outputTruncated: true
      }
      return
    }

    if (cursor !== undefined && cursor <= job.outputCursor) {
      return
    }

    commandJobs.value[jobId] = {
      ...job,
      output: `${job.output}${output}`,
      outputCursor: cursor ?? job.outputCursor + output.length
    }
  }

  function touchConversation(conversationId: string): void {
    const conversation = conversations.value.find((item) => item.id === conversationId)

    if (conversation) {
      conversation.updatedAt = Date.now()
    }
  }

  function findMessage(messageId: string): { conversationId: string; message: ChatMessage | null } {
    for (const [conversationId, conversationMessages] of Object.entries(messages.value)) {
      const message = conversationMessages.find((item) => item.id === messageId)

      if (message) {
        return { conversationId, message }
      }
    }

    return { conversationId: '', message: null }
  }

  function collectAttachmentIds(sourceMessages: ChatMessage[]): string[] {
    return [
      ...new Set(
        sourceMessages.flatMap((message) =>
          (message.attachments ?? [])
            .map((attachment) => attachment.id)
            .filter((id): id is string => Boolean(id))
        )
      )
    ]
  }

  function setContextDividers(
    conversationId: string,
    messageId: string,
    dividers: string[],
    operation: 'create' | 'delete'
  ): void {
    const nextDividers = [...new Set(dividers)]
    contextDividers.value[conversationId] = nextDividers

    queueChatHistoryMutation(async () => {
      if (operation === 'create') {
        await createContextDividerRemote(conversationId, messageId)
        return
      }

      await deleteContextDividerRemote(conversationId, messageId)
    }, '保存上下文分隔线失败')
  }

  function queueChatHistoryMutation(task: () => Promise<void>, fallback: string): void {
    chatHistoryMutationQueue = chatHistoryMutationQueue
      .catch(() => {})
      .then(async () => {
        try {
          await task()
          chatHistoryError.value = ''
        } catch (error) {
          chatHistoryError.value = getReadableErrorMessage(error, fallback)
        }
      })
  }

  async function createConversationRemote(conversation: Conversation): Promise<Conversation> {
    return requestJson<Conversation>(
      '/api/v1/conversations',
      {
        method: 'POST',
        headers: jsonHeaders(),
        body: JSON.stringify(conversation)
      },
      '创建会话失败'
    )
  }

  async function updateConversationRemote(
    conversationId: string,
    payload: Partial<
      Pick<
        Conversation,
        | 'title'
        | 'updatedAt'
        | 'contextLength'
        | 'folderId'
        | 'collaborationMode'
        | 'goalText'
        | 'goalStatus'
      >
    >
  ): Promise<Conversation> {
    return requestJson<Conversation>(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}`,
      {
        method: 'PATCH',
        headers: jsonHeaders(),
        body: JSON.stringify(payload)
      },
      '更新会话失败'
    )
  }

  async function decidePlanRemote(
    conversationId: string,
    planId: string,
    payload: { decision: 'revise' | 'start' | 'exit'; assistantMessageId?: string }
  ): Promise<PlanOut> {
    return requestJson<PlanOut>(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/plans/${encodeURIComponent(planId)}/decision`,
      {
        method: 'POST',
        headers: jsonHeaders(),
        body: JSON.stringify(payload)
      },
      '更新计划失败'
    )
  }

  async function deleteConversationRemote(
    conversationId: string,
    confirmTerminateJobs = false
  ): Promise<void> {
    const query = confirmTerminateJobs ? '?confirmTerminateJobs=true' : ''
    await requestJson<{ ok: boolean }>(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}${query}`,
      {
        method: 'DELETE'
      },
      '删除会话失败'
    )
  }

  async function putWorkspaceRemote(
    conversationId: string,
    workspacePath: string
  ): Promise<WorkspaceOut> {
    return requestJson<WorkspaceOut>(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/workspace`,
      {
        method: 'PUT',
        headers: jsonHeaders(),
        body: JSON.stringify({ workspacePath, workspacePlatform: getWorkspacePlatform() })
      },
      '保存工作区失败'
    )
  }

  async function putToolSettingsRemote(
    conversationId: string,
    toolApprovalMode: ToolApprovalMode,
    signal?: AbortSignal
  ): Promise<ToolSettingsOut> {
    return requestJson<ToolSettingsOut>(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/tool-settings`,
      {
        method: 'PUT',
        headers: jsonHeaders(),
        body: JSON.stringify({ toolApprovalMode }),
        signal
      },
      '保存工具设置失败'
    )
  }

  async function createFolderRemote(name: string): Promise<ConversationFolder> {
    return requestJson<ConversationFolder>(
      '/api/v1/conversation-folders',
      {
        method: 'POST',
        headers: jsonHeaders(),
        body: JSON.stringify({ name })
      },
      '创建文件夹失败'
    )
  }

  async function renameFolderRemote(folderId: string, name: string): Promise<ConversationFolder> {
    return requestJson<ConversationFolder>(
      `/api/v1/conversation-folders/${encodeURIComponent(folderId)}`,
      {
        method: 'PATCH',
        headers: jsonHeaders(),
        body: JSON.stringify({ name })
      },
      '重命名文件夹失败'
    )
  }

  async function deleteFolderRemote(folderId: string): Promise<void> {
    await requestJson<{ ok: boolean }>(
      `/api/v1/conversation-folders/${encodeURIComponent(folderId)}`,
      {
        method: 'DELETE'
      },
      '解散文件夹失败'
    )
  }

  async function saveDesktopStateRemote(conversationId: string | null): Promise<void> {
    await requestJson<{ activeConversationId: string | null }>(
      '/api/v1/desktop-state',
      {
        method: 'PUT',
        headers: jsonHeaders(),
        body: JSON.stringify({ activeConversationId: conversationId })
      },
      '保存当前会话失败'
    )
  }

  async function createMessageRemote(
    conversationId: string,
    message: ChatMessage
  ): Promise<ChatMessage> {
    const stored = await requestJson<ChatMessage>(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/messages`,
      {
        method: 'POST',
        headers: jsonHeaders(),
        body: JSON.stringify(await createMessagePayload(message))
      },
      '保存消息失败'
    )
    if (message.completedRunId && conversationId === activeConversationId.value)
      void refreshAgentRun(message.completedRunId)
    return stored
  }

  async function updateMessageRemote(
    conversationId: string,
    messageId: string,
    payload: { content?: string; attachments?: TextFileAttachment[]; imageAttachmentIds?: string[] }
  ): Promise<ChatMessage> {
    return requestJson<ChatMessage>(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/messages/${encodeURIComponent(messageId)}`,
      {
        method: 'PATCH',
        headers: jsonHeaders(),
        body: JSON.stringify({
          ...payload,
          ...(payload.attachments
            ? { attachments: await historyAttachments(payload.attachments) }
            : {})
        })
      },
      '更新消息失败'
    )
  }

  async function deleteMessageRemote(conversationId: string, messageId: string): Promise<void> {
    await requestJson<{ ok: boolean }>(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/messages/${encodeURIComponent(messageId)}`,
      {
        method: 'DELETE'
      },
      '删除消息失败'
    )
  }

  async function truncateMessagesRemote(
    conversationId: string,
    fromMessageId: string,
    includeFrom: boolean
  ): Promise<MessagesOut> {
    return requestJson<MessagesOut>(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/messages/truncate`,
      {
        method: 'POST',
        headers: jsonHeaders(),
        body: JSON.stringify({ fromMessageId, includeFrom })
      },
      '截断会话消息失败'
    )
  }

  async function branchConversationRemote(
    conversationId: string,
    messageId: string
  ): Promise<BranchConversationOut> {
    return requestJson<BranchConversationOut>(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/branches`,
      {
        method: 'POST',
        headers: jsonHeaders(),
        body: JSON.stringify({ messageId })
      },
      '创建分支会话失败'
    )
  }

  async function createContextDividerRemote(
    conversationId: string,
    messageId: string
  ): Promise<{ messageId: string; createdAt: number }> {
    return requestJson<{ messageId: string; createdAt: number }>(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/context-dividers`,
      {
        method: 'POST',
        headers: jsonHeaders(),
        body: JSON.stringify({ messageId })
      },
      '保存上下文分隔线失败'
    )
  }

  async function deleteContextDividerRemote(
    conversationId: string,
    messageId: string
  ): Promise<void> {
    await requestJson<{ ok: boolean }>(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/context-dividers/${encodeURIComponent(messageId)}`,
      {
        method: 'DELETE'
      },
      '删除上下文分隔线失败'
    )
  }

  async function prepareDraftAttachments(
    original: ComposerDraft
  ): Promise<TextFileAttachment[] | null> {
    const owner = captureRuntimeOwner()
    const generation = servicesStore.snapshot?.generation
    const cycle = servicesStore.readyCycle
    const current = composerDrafts.get(owner.conversationId)
    const entries = [...current.snapshots, ...current.tools]
    const controller = new AbortController()
    attachmentPreparation.value = controller
    try {
      const materials = composerTextMaterials(original)
      const native = await historyAttachments(original.attachments, controller.signal)
      const files: TextFileAttachment[] = native.map((file, index) => ({
        ...file,
        id: original.attachments[index].id
      }))
      for (const [index, material] of materials.entries()) {
        if (!ownsRuntime(owner)) return null
        const { name, content, mimeType, size, entry } = material
        if (!isUuid(entry.attachmentId)) {
          const id = await uploadTextMaterial(
            { name, content, mimeType, size },
            owner.conversationId,
            controller.signal
          )
          if (
            generation !== servicesStore.snapshot?.generation ||
            cycle !== servicesStore.readyCycle
          )
            return null
          // 只写请求发起时的材料对象，即使切换会话也不会污染新草稿或重新添加已移除的材料。
          entry.attachmentId = id
          entries[index].attachmentId = id
        }
        files.push({ id: entry.attachmentId, name, size, content })
      }
      if (
        !ownsRuntime(owner) ||
        !canStartGeneration() ||
        current !== composerDrafts.get(owner.conversationId) ||
        JSON.stringify({ ...original, runInputs: [] }) !==
          JSON.stringify({ ...current, runInputs: [] })
      )
        return null
      return files
    } catch (error) {
      if (ownsRuntime(owner)) {
        const reason =
          error instanceof ComposerMaterialError
            ? error.message
            : error instanceof ApiRequestError && error.status === 422
              ? '当前服务拒绝了附件格式。'
              : '附件读取或上传失败。'
        contextFileError.value = reason + '已保留草稿和已取得的附件编号，可重试。'
      }
      return null
    } finally {
      if (attachmentPreparation.value === controller) attachmentPreparation.value = null
    }
  }

  async function uploadTextMaterial(
    file: { name: string; content: string; mimeType: string; size: number },
    conversationId: string,
    signal: AbortSignal
  ): Promise<string> {
    const uploaded = await uploadAttachment(file, conversationId, signal)
    if (!isUuid(uploaded.id) || uploaded.size !== file.size)
      throw new ComposerMaterialError('文本附件回执无效。')
    return uploaded.id
  }

  async function uploadAttachment(
    file: SelectedTextFile | { name: string; content: string; mimeType: string },
    conversationId: string,
    signal?: AbortSignal
  ): Promise<TextFileAttachment> {
    const attachment = await requestJson<AttachmentOut>(
      '/api/v1/attachments',
      {
        method: 'POST',
        headers: jsonHeaders(),
        signal: signal
          ? AbortSignal.any([signal, AbortSignal.timeout(30_000)])
          : AbortSignal.timeout(30_000),
        body: JSON.stringify(
          'content' in file
            ? { name: file.name, content: file.content, mimeType: file.mimeType, conversationId }
            : { path: file.path, name: file.name, size: file.size, conversationId }
        )
      },
      '上传上下文文件失败',
      [200]
    )

    return {
      id: attachment.id,
      name: attachment.name,
      size: attachment.size
    }
  }

  // 聊天接口接收 attachmentIds，历史接口接收独立的 {name,size,content}。
  // 按已上传的 ID 读业务快照，避免向历史写入无效字段或把资料拼入用户正文。
  async function historyAttachments(
    attachments: TextFileAttachment[],
    signal?: AbortSignal
  ): Promise<NonNullable<MessagePayload['attachments']>> {
    return Promise.all(
      attachments.map(async (item) => {
        if (typeof item.content === 'string')
          return { name: item.name, size: item.size, content: item.content }
        if (!item.id) throw new Error('缺少原附件，无法保存这条消息的资料。')
        const detail = await requestJson<AttachmentOut & { content: string }>(
          `/api/v1/attachments/${encodeURIComponent(item.id)}`,
          {
            signal: signal
              ? AbortSignal.any([signal, AbortSignal.timeout(30_000)])
              : AbortSignal.timeout(30_000)
          },
          '读取已上传的附件失败'
        )
        if (detail.id !== item.id || typeof detail.content !== 'string')
          throw new Error('附件详情无效，请检查历史保存状态。')
        return { name: detail.name, size: detail.size, content: detail.content }
      })
    )
  }

  async function createMessagePayload(message: ChatMessage): Promise<MessagePayload> {
    const completedRunId = message.completedRunId
    if (completedRunId && anchorSupport?.generation !== servicesStore.readyCycle) {
      const cycle = servicesStore.readyCycle
      try {
        const spec = await requestJson<unknown>('/openapi.json', undefined, '读取回合锚点能力失败')
        const components = isPlainRecord(spec) && spec.components
        const schemas = isPlainRecord(components) && components.schemas
        const schema = isPlainRecord(schemas) && schemas.MessageCreateIn
        const fields = isPlainRecord(schema) && schema.properties
        anchorSupport = {
          generation: cycle,
          supported: isPlainRecord(fields) && 'completedRunId' in fields
        }
      } catch {
        anchorSupport = undefined
      }
    }
    return {
      id: message.id,
      role: message.role,
      content: message.content,
      createdAt: message.createdAt,
      ...(message.thinking ? { thinking: message.thinking } : {}),
      ...(message.imageAttachmentIds?.length
        ? { imageAttachmentIds: message.imageAttachmentIds }
        : {}),
      ...(completedRunId &&
      anchorSupport?.supported &&
      anchorSupport.generation === servicesStore.readyCycle
        ? { completedRunId }
        : {}),
      ...(message.attachments?.length
        ? { attachments: await historyAttachments(message.attachments) }
        : {})
    }
  }

  function normalizeConversation(conversation: Conversation): Conversation {
    return {
      id: conversation.id,
      title: conversation.title || defaultConversationTitle,
      createdAt: Number(conversation.createdAt) || Date.now(),
      updatedAt: Number(conversation.updatedAt) || Date.now(),
      contextLength: normalizeContextLength(conversation.contextLength),
      folderId: typeof conversation.folderId === 'string' ? conversation.folderId : null,
      workspaceId: typeof conversation.workspaceId === 'string' ? conversation.workspaceId : null,
      workspacePath:
        typeof conversation.workspacePath === 'string' ? conversation.workspacePath : null,
      workspacePlatform:
        typeof conversation.workspacePlatform === 'string' ? conversation.workspacePlatform : null,
      toolApprovalMode: normalizeToolApprovalMode(conversation.toolApprovalMode),
      ragEnabled:
        typeof conversation.ragEnabled === 'boolean' ? conversation.ragEnabled : undefined,
      collaborationMode: normalizeCollaborationMode(conversation.collaborationMode),
      goalText: typeof conversation.goalText === 'string' ? conversation.goalText : null,
      goalStatus: normalizeGoalStatus(conversation.goalStatus)
    }
  }

  function normalizePlan(plan: PlanOut): PlanOut {
    return {
      id: String(plan.id),
      conversationId: String(plan.conversationId),
      sourceMessageId: typeof plan.sourceMessageId === 'string' ? plan.sourceMessageId : null,
      assistantMessageId:
        typeof plan.assistantMessageId === 'string' ? plan.assistantMessageId : null,
      status: normalizePersistedPlanStatus(plan.status),
      revision: Number(plan.revision) || 1,
      contentMarkdown: String(plan.contentMarkdown ?? ''),
      managedGoal: plan.managedGoal === true,
      createdAt: Number(plan.createdAt) || Date.now(),
      updatedAt: Number(plan.updatedAt) || Date.now(),
      confirmedAt: plan.confirmedAt === null ? null : numberOrUndefined(plan.confirmedAt),
      exitedAt: plan.exitedAt === null ? null : numberOrUndefined(plan.exitedAt)
    }
  }

  function normalizePersistedPlanStatus(value: unknown): PersistedPlanStatus {
    return ['confirmed', 'revising', 'exited'].includes(String(value))
      ? (value as PersistedPlanStatus)
      : 'pending'
  }

  function normalizeGoalRuntimeState(source: Record<string, unknown>): GoalRuntimeState {
    const rawTodos = Array.isArray(source.todos) ? source.todos : []
    const rawEvidence = Array.isArray(source.evidence) ? source.evidence : []
    const rawEvidenceDetails = Array.isArray(source.evidenceDetails)
      ? source.evidenceDetails
      : rawEvidence
    return {
      summary: typeof source.summary === 'string' ? source.summary : '',
      todos: rawTodos
        .filter(isPlainRecord)
        .map((item, index) => ({
          id: typeof item.id === 'string' ? item.id : `todo-${index + 1}`,
          text: typeof item.text === 'string' ? item.text : '',
          status: normalizeGoalTodoStatus(item.status)
        }))
        .filter((item) => item.text.trim()),
      evidence: rawEvidence.filter((item): item is string => typeof item === 'string'),
      evidenceDetails: normalizeGoalEvidence(rawEvidenceDetails),
      verificationStatus: normalizeVerificationStatus(source.verificationStatus),
      updatedAt: numberOrUndefined(source.updatedAt) ?? Date.now()
    }
  }

  function normalizeGoalOut(goal: GoalOut): GoalOut {
    const runtimeState = normalizeGoalRuntimeState(goal as unknown as Record<string, unknown>)
    return {
      ...runtimeState,
      id: String(goal.id),
      conversationId: String(goal.conversationId),
      status: normalizeGoalStatus(goal.status),
      userPrompt: String(goal.userPrompt ?? ''),
      createdAt: Number(goal.createdAt) || Date.now(),
      completedAt: goal.completedAt === null ? null : numberOrUndefined(goal.completedAt),
      stoppedAt: goal.stoppedAt === null ? null : numberOrUndefined(goal.stoppedAt)
    }
  }

  function goalToRuntimeState(goal: GoalOut): GoalRuntimeState {
    return {
      summary: goal.summary,
      todos: goal.todos.map((todo) => ({ ...todo })),
      evidence: [...goal.evidence],
      evidenceDetails: goal.evidenceDetails.map((item) => ({
        ...item,
        paths: [...item.paths]
      })),
      verificationStatus: goal.verificationStatus,
      updatedAt: goal.updatedAt
    }
  }

  function normalizeGoalEvidence(rawEvidence: unknown[]): GoalEvidence[] {
    return rawEvidence
      .map((item, index): GoalEvidence | null => {
        if (typeof item === 'string') {
          const summary = item.trim()
          if (!summary) return null
          return {
            id: `evidence-${index + 1}`,
            kind: 'manual',
            summary,
            command: null,
            paths: [],
            createdAt: Date.now()
          }
        }
        if (!isPlainRecord(item)) return null
        const summary = typeof item.summary === 'string' ? item.summary.trim() : ''
        if (!summary) return null
        const rawPaths = Array.isArray(item.paths) ? item.paths : []
        return {
          id: typeof item.id === 'string' && item.id.trim() ? item.id : `evidence-${index + 1}`,
          kind: normalizeGoalEvidenceKind(item.kind),
          summary,
          command: typeof item.command === 'string' && item.command.trim() ? item.command : null,
          paths: rawPaths.filter((path): path is string => typeof path === 'string'),
          createdAt: numberOrUndefined(item.createdAt) ?? Date.now()
        }
      })
      .filter((item): item is GoalEvidence => Boolean(item))
  }

  function normalizeGoalEvidenceKind(value: unknown): GoalEvidence['kind'] {
    return ['verification', 'diff', 'files'].includes(String(value))
      ? (value as GoalEvidence['kind'])
      : 'manual'
  }

  function syncConversationGoal(conversationId: string, goal: GoalOut): void {
    conversations.value = conversations.value.map((conversation) =>
      conversation.id === conversationId
        ? {
            ...conversation,
            collaborationMode: goal.status === 'completed' ? 'chat' : 'goal',
            goalText: goal.userPrompt,
            goalStatus: goal.status,
            updatedAt: Math.max(conversation.updatedAt, goal.updatedAt)
          }
        : conversation
    )
  }

  function normalizeGoalTodoStatus(value: unknown): GoalTodo['status'] {
    return ['in_progress', 'completed', 'blocked'].includes(String(value))
      ? (value as GoalTodo['status'])
      : 'pending'
  }

  function normalizeVerificationStatus(value: unknown): GoalRuntimeState['verificationStatus'] {
    return ['pending', 'passed', 'failed'].includes(String(value))
      ? (value as GoalRuntimeState['verificationStatus'])
      : 'unknown'
  }

  function restorePlanCard(conversationId: string, plan: PlanOut): void {
    const conversationMessages = messages.value[conversationId] ?? []
    const target =
      (plan.assistantMessageId
        ? conversationMessages.find((message) => message.id === plan.assistantMessageId)
        : undefined) ??
      [...conversationMessages].reverse().find((message) => message.role === 'assistant')
    if (!target) {
      return
    }
    target.planId = plan.id
    target.planStatus =
      plan.status === 'pending' || plan.status === 'revising' ? 'pending' : undefined
  }

  function normalizeWorkspace(workspace: WorkspaceOut): WorkspaceOut {
    return {
      workspaceId: typeof workspace.workspaceId === 'string' ? workspace.workspaceId : null,
      workspaceName: typeof workspace.workspaceName === 'string' ? workspace.workspaceName : null,
      workspacePath: typeof workspace.workspacePath === 'string' ? workspace.workspacePath : null,
      workspacePlatform:
        typeof workspace.workspacePlatform === 'string' ? workspace.workspacePlatform : null,
      folderId: typeof workspace.folderId === 'string' ? workspace.folderId : null,
      missing: workspace.missing === true || workspace.accessStatus === 'missing',
      accessStatus: normalizeWorkspaceAccessStatus(workspace.accessStatus),
      runtimeOwner: typeof workspace.runtimeOwner === 'string' ? workspace.runtimeOwner : null,
      accessCheckedAt:
        workspace.accessCheckedAt === null
          ? null
          : (numberOrUndefined(workspace.accessCheckedAt) ?? null),
      accessErrorCode:
        typeof workspace.accessErrorCode === 'string' ? workspace.accessErrorCode : null
    }
  }

  function mergeWorkspaceFolderFromWorkspace(
    conversationId: string,
    workspace: WorkspaceOut
  ): void {
    const normalizedWorkspace = normalizeWorkspace(workspace)

    if (normalizedWorkspace.folderId) {
      upsertFolder(
        normalizeFolder({
          id: normalizedWorkspace.folderId,
          name: normalizedWorkspace.workspaceName || '工作区',
          createdAt: Date.now(),
          updatedAt: Date.now(),
          kind: 'workspace',
          workspaceId: normalizedWorkspace.workspaceId,
          workspacePath: normalizedWorkspace.workspacePath,
          missing: normalizedWorkspace.missing
        })
      )
    }

    conversations.value = conversations.value.map((conversation) =>
      conversation.id === conversationId
        ? {
            ...conversation,
            folderId: normalizedWorkspace.folderId ?? conversation.folderId,
            workspaceId: normalizedWorkspace.workspaceId ?? conversation.workspaceId ?? null,
            workspacePath: normalizedWorkspace.workspacePath,
            workspacePlatform:
              normalizedWorkspace.workspacePlatform ?? conversation.workspacePlatform ?? null
          }
        : conversation
    )
  }

  function normalizeToolSettings(settings: ToolSettingsOut): ToolSettingsOut {
    return {
      toolApprovalMode: normalizeToolApprovalMode(settings.toolApprovalMode)
    }
  }

  function normalizeToolApprovalMode(value: unknown): ToolApprovalMode {
    return value === 'auto' || value === 'yolo' || value === 'ask' ? value : 'ask'
  }

  function normalizeCollaborationMode(value: unknown): CollaborationMode {
    return value === 'plan' || value === 'goal' ? value : 'chat'
  }

  function normalizeGoalStatus(value: unknown): GoalStatus {
    return ['running', 'waiting_confirmation', 'blocked', 'completed'].includes(String(value))
      ? (value as GoalStatus)
      : 'idle'
  }

  function normalizeWorkspaceAccessStatus(value: unknown): WorkspaceAccessStatus {
    return value === 'ok' || value === 'missing' || value === 'denied' || value === 'partial'
      ? value
      : 'unknown'
  }

  function isFileToolName(value: string): value is FileToolName {
    return value === 'read_file' || value === 'write_file' || value === 'edit_file'
  }

  function getToolRelativePath(args: Record<string, unknown>): string {
    const path = args.relativePath ?? args.path ?? args.filePath ?? args.targetPath

    if (typeof path !== 'string' || !path.trim()) {
      return '未提供相对路径'
    }

    const workspacePath = activeWorkspace.value.workspacePath?.replace(/\/$/, '')
    const normalizedPath = path.trim()

    if (workspacePath && normalizedPath.startsWith(`${workspacePath}/`)) {
      return normalizedPath.slice(workspacePath.length + 1)
    }

    return normalizedPath
  }

  function normalizeApproval(data: unknown, fallbackRunId: string): AgentApproval {
    const source = isPlainRecord(data) ? data : {}
    const rawStatus = String(source.status ?? 'pending')

    return {
      id: String(source.id ?? source.approvalId ?? createId('approval')),
      runId: String(source.runId ?? fallbackRunId),
      tool: String(source.toolName ?? source.tool ?? 'bash'),
      subject: String(source.subject ?? source.command ?? source.description ?? '待审批命令'),
      args: isPlainRecord(source.args) ? source.args : undefined,
      ...(source.approvalScope === 'once' ? { approvalScope: 'once' } : {}),
      ...(typeof source.teamProjectId === 'string' ? { teamProjectId: source.teamProjectId } : {}),
      provider: source.provider === 'mcp' ? 'mcp' : 'builtin',
      mcpServerId: typeof source.mcpServerId === 'string' ? source.mcpServerId : undefined,
      mcpServerName: typeof source.mcpServerName === 'string' ? source.mcpServerName : undefined,
      mcpOriginalToolName:
        typeof source.mcpOriginalToolName === 'string' ? source.mcpOriginalToolName : undefined,
      status: normalizeApprovalStatus(rawStatus),
      createdAt: numberOrUndefined(source.createdAt),
      resolvedAt: source.resolvedAt === null ? null : numberOrUndefined(source.resolvedAt)
    }
  }

  function createApprovalDecisionPayload(decision: ApprovalDecision): ApprovalDecisionPayload {
    const payloads: Record<ApprovalDecision, ApprovalDecisionPayload> = {
      allow_once: { decision: 'approved', decisionScope: 'once' },
      allow_conversation: { decision: 'approved', decisionScope: 'conversation' },
      allow_workspace: { decision: 'approved', decisionScope: 'workspace' },
      deny: { decision: 'denied', decisionScope: null }
    }

    return payloads[decision]
  }

  function normalizeAgentRun(data: unknown): AgentRun {
    const source = isPlainRecord(data) ? data : {}
    const loop = normalizeAgentLoop(source.loop)
    const invalidLoop = source.loop != null && !loop
    if (invalidLoop)
      throw new ChatStreamError(
        'agent_protocol_invalid',
        agentLoopErrorMessage('agent_protocol_invalid')
      )

    return {
      id: String(source.id ?? source.runId ?? createId('run')),
      conversationId: String(source.conversationId ?? activeConversationId.value),
      ...(typeof source.triggerMessageId === 'string'
        ? { triggerMessageId: source.triggerMessageId }
        : {}),
      ...(isUuid(source.parentRunId) ? { parentRunId: source.parentRunId } : {}),
      ...teamRunMetadata(source),
      ...(typeof source.turnStartMessageId === 'string'
        ? { turnStartMessageId: source.turnStartMessageId }
        : {}),
      ...(typeof source.subtaskProfile === 'string'
        ? { subtaskProfile: source.subtaskProfile }
        : {}),
      ...(source.subtaskWritable === true ? { subtaskWritable: true } : {}),
      ...(isPlainRecord(source.turnEnd) &&
      typeof source.turnEnd.messageId === 'string' &&
      typeof source.turnEnd.ordinal === 'number' &&
      Number.isSafeInteger(source.turnEnd.ordinal) &&
      source.turnEnd.ordinal > 0
        ? { turnEnd: { messageId: source.turnEnd.messageId, ordinal: source.turnEnd.ordinal } }
        : {}),
      status: normalizeAgentRunStatus(source.status),
      error: typeof source.error === 'string' ? source.error : undefined,
      createdAt: numberOrUndefined(source.createdAt),
      updatedAt: numberOrUndefined(source.updatedAt),
      loop,
      finishedAt: source.finishedAt === null ? null : numberOrUndefined(source.finishedAt)
    }
  }

  function teamRunMetadata(source: Record<string, unknown>): Partial<AgentRun> {
    return {
      ...(isUuid(source.teamSessionId) ? { teamSessionId: source.teamSessionId } : {}),
      ...(typeof source.teamProjectId === 'string' ? { teamProjectId: source.teamProjectId } : {}),
      ...(typeof source.teamProjectTitle === 'string'
        ? { teamProjectTitle: source.teamProjectTitle }
        : {}),
      ...(source.inputEnabled === true ? { inputEnabled: true } : {})
    }
  }

  function normalizeAgentOperation(data: unknown): AgentOperation {
    const source = isPlainRecord(data) ? data : {}
    return {
      id: String(source.id ?? createId('operation')),
      runId: String(source.runId ?? ''),
      conversationId: String(source.conversationId ?? activeConversationId.value),
      operationType: String(source.operationType ?? 'host_operation'),
      executor: source.executor === 'ai_runtime' ? 'ai_runtime' : 'business_api',
      status: normalizeAgentOperationStatus(source.status),
      subjectType: typeof source.subjectType === 'string' ? source.subjectType : null,
      subjectId: typeof source.subjectId === 'string' ? source.subjectId : null,
      ...(Array.isArray(source.childRunIds) &&
      source.childRunIds.length <= 4 &&
      source.childRunIds.every(isUuid)
        ? { childRunIds: source.childRunIds as string[] }
        : {}),
      approvalId: typeof source.approvalId === 'string' ? source.approvalId : null,
      publicSummary: String(source.publicSummary ?? '正在执行宿主事务'),
      errorCode: typeof source.errorCode === 'string' ? source.errorCode : null,
      requiresUserAction: source.requiresUserAction === true,
      createdAt: numberOrUndefined(source.createdAt) ?? Date.now(),
      updatedAt: numberOrUndefined(source.updatedAt) ?? Date.now(),
      finishedAt: source.finishedAt === null ? null : numberOrUndefined(source.finishedAt)
    }
  }

  function normalizeCommandJob(data: unknown): CommandJob {
    const source = isPlainRecord(data) ? data : {}

    return {
      id: String(source.id ?? source.jobId ?? createId('job')),
      conversationId: String(source.conversationId ?? activeConversationId.value),
      runId: typeof source.runId === 'string' ? source.runId : undefined,
      command: String(source.command ?? source.subject ?? '后台命令'),
      cwd: typeof source.cwd === 'string' ? source.cwd : undefined,
      status: normalizeCommandJobStatus(source.status),
      output: String(source.output ?? ''),
      outputCursor: Number(source.outputCursor ?? source.cursor ?? 0) || 0,
      outputTruncated: source.outputTruncated === true || source.truncated === true,
      exitCode: source.exitCode === null ? null : numberOrUndefined(source.exitCode),
      updatedAt: numberOrUndefined(source.updatedAt)
    }
  }

  function upsertAgentRun(run: AgentRun): void {
    const previous = agentRuns.value[run.id]
    if (previous && previous.conversationId !== run.conversationId) return
    if (previous && run.triggerMessageId) previous.triggerMessageId = run.triggerMessageId
    if (
      previous &&
      !previous.cancelRequested &&
      !previous.error &&
      !run.loop &&
      ['completed', 'failed', 'cancelled', 'interrupted'].includes(previous.status) &&
      ['running', 'waiting_host', 'waiting_approval'].includes(run.status)
    )
      return
    if (run.loop) {
      const relation = compareAgentLoop(previous?.loop, run.loop)
      if (relation === 'stale') return
      if (relation === 'conflict')
        throw new ChatStreamError(
          'agent_protocol_invalid',
          agentLoopErrorMessage('agent_protocol_invalid')
        )
      if (relation === 'duplicate') {
        if (previous && run.turnEnd) previous.turnEnd = run.turnEnd
        if (previous && run.turnStartMessageId) previous.turnStartMessageId = run.turnStartMessageId
        if (previous && run.parentRunId) previous.parentRunId = run.parentRunId
        if (previous) Object.assign(previous, teamRunMetadata({ ...run }))
        return
      }
    }
    const loop = run.loop ?? previous?.loop
    const cancellationConfirmed =
      previous?.cancelRequested &&
      ['completed', 'failed', 'cancelled', 'interrupted'].includes(run.status) &&
      (!run.loop || run.loop.phase === 'terminal')
    const cancelRequested = Boolean(previous?.cancelRequested && !cancellationConfirmed)
    const status = cancelRequested
      ? 'cancelled'
      : cancellationConfirmed && !run.loop
        ? run.status
        : loop
          ? agentLoopRunStatus(loop)
          : run.status
    agentRuns.value[run.id] = {
      ...previous,
      ...run,
      ...(loop ? { loop } : {}),
      status,
      cancelRequested,
      ...(['running', 'waiting_host', 'waiting_approval'].includes(status)
        ? { finishedAt: null }
        : {})
    }
    if (!previous && isGenerating.value && isUuid(run.id)) void refreshAgentRun(run.id)
  }

  function upsertCommandJob(job: CommandJob): void {
    const existing = commandJobs.value[job.id]
    const mergedJob = {
      ...existing,
      ...job,
      output: job.output || existing?.output || '',
      outputCursor: Math.max(job.outputCursor, existing?.outputCursor ?? 0),
      outputTruncated: job.outputTruncated || existing?.outputTruncated
    }
    commandJobs.value[job.id] = mergedJob

    const order = commandJobOrder.value[job.conversationId] ?? []
    commandJobOrder.value[job.conversationId] = [job.id, ...order.filter((id) => id !== job.id)]

    if (job.runId && !agentRuns.value[job.runId]) {
      upsertAgentRun({
        id: job.runId,
        conversationId: job.conversationId,
        status: 'running',
        updatedAt: mergedJob.updatedAt
      })
    }
  }

  function normalizeApprovalStatus(status: string): ApprovalStatus {
    if (status === 'expired' || status === 'interrupted') {
      return status
    }

    return status === 'pending' ? 'pending' : 'resolved'
  }

  function normalizeAgentRunStatus(status: unknown): AgentRunStatus {
    return [
      'running',
      'waiting_host',
      'waiting_approval',
      'waiting_confirmation',
      'completed',
      'failed',
      'cancelled',
      'interrupted'
    ].includes(String(status))
      ? (status as AgentRunStatus)
      : 'failed'
  }

  function normalizeAgentOperationStatus(status: unknown): AgentOperationStatus {
    return [
      'requested',
      'waiting_host',
      'waiting_approval',
      'running',
      'succeeded',
      'failed',
      'cancelled',
      'interrupted'
    ].includes(String(status))
      ? (status as AgentOperationStatus)
      : 'requested'
  }

  function formatAgentOperationStatus(status: AgentOperationStatus): string {
    const labels: Record<AgentOperationStatus, string> = {
      requested: '已提交',
      waiting_host: '等待宿主',
      waiting_approval: '等待审批',
      running: '执行中',
      succeeded: '已完成',
      failed: '失败',
      cancelled: '已取消',
      interrupted: '已中断'
    }
    return labels[status]
  }

  function normalizeCommandJobStatus(status: unknown): CommandJobStatus {
    return ['running', 'succeeded', 'failed', 'killed', 'interrupted'].includes(String(status))
      ? (status as CommandJobStatus)
      : 'running'
  }

  function isPlainRecord(value: unknown): value is Record<string, unknown> {
    return Boolean(value && typeof value === 'object' && !Array.isArray(value))
  }

  function numberOrUndefined(value: unknown): number | undefined {
    const numberValue = Number(value)
    return Number.isFinite(numberValue) ? numberValue : undefined
  }

  function normalizeFolder(folder: ConversationFolder): ConversationFolder {
    return {
      id: folder.id,
      name: folder.name || '未命名文件夹',
      createdAt: Number(folder.createdAt) || Date.now(),
      updatedAt: Number(folder.updatedAt) || Date.now(),
      kind: folder.kind === 'workspace' ? 'workspace' : 'manual',
      workspaceId: typeof folder.workspaceId === 'string' ? folder.workspaceId : null,
      workspacePath: typeof folder.workspacePath === 'string' ? folder.workspacePath : null,
      missing: folder.missing === true
    }
  }

  function upsertFolder(folder: ConversationFolder): void {
    folders.value = [folder, ...folders.value.filter((item) => item.id !== folder.id)]
  }

  function upsertConversation(conversation: Conversation): void {
    conversations.value = [
      conversation,
      ...conversations.value.filter((item) => item.id !== conversation.id)
    ]
  }

  function normalizeContextLength(value: unknown): ContextLength {
    return contextLengthOptions.includes(value as ContextLength)
      ? (value as ContextLength)
      : defaultContextLength
  }

  function normalizeMessage(message: ChatMessage): ChatMessage {
    const ragCitations = ragStore.restoreMessageCitations(message.id, message.ragCitations)
    return {
      id: message.id,
      role: isMessageRole(message.role) ? message.role : 'assistant',
      content: message.content ?? '',
      createdAt: Number(message.createdAt) || Date.now(),
      ...(typeof message.thinking === 'string' && message.thinking
        ? { thinking: message.thinking }
        : {}),
      ...(message.attachments?.length
        ? { attachments: cloneAttachments(message.attachments) }
        : {}),
      ...(Array.isArray(message.imageAttachmentIds) && message.imageAttachmentIds.length
        ? { imageAttachmentIds: message.imageAttachmentIds.filter(isUuid).slice(0, 4) }
        : {}),
      ...(ragCitations.length ? { ragCitations } : {})
    }
  }

  function isMessageRole(role: string): role is MessageRole {
    return ['system', 'user', 'assistant'].includes(role)
  }

  function jsonHeaders(): HeadersInit {
    return {
      'Content-Type': 'application/json'
    }
  }

  async function requestJson<T>(
    path: string,
    init: RequestInit | undefined,
    fallback: string,
    expectedStatuses?: readonly number[]
  ): Promise<T> {
    servicesStore.assertBusinessReady()
    let response: Response

    try {
      response = await fetch(`${businessApiBaseUrl}${path}`, init)
    } catch (error) {
      if (error instanceof Error && isNetworkError(error)) {
        throw new ApiRequestError(`${fallback}：本地服务暂不可用，请稍后重试。`, 0, 'network_error')
      }

      throw error
    }

    if (!response.ok) {
      const apiError = await readApiError(response, fallback)
      throw new ApiRequestError(apiError.message, response.status, apiError.code)
    }
    if (expectedStatuses && !expectedStatuses.includes(response.status))
      throw new ApiRequestError('服务未返回约定的受理状态。', response.status, 'invalid_response')

    if (response.status === 204) {
      return {} as T
    }

    return (await response.json()) as T
  }

  async function uploadComposerImage(
    conversationId: string,
    file: File,
    name: string,
    mediaType: ImageDraft['mediaType']
  ): Promise<ImageDraft> {
    // 新会话的历史记录可能尚在保存队列中。
    await chatHistoryMutationQueue
    const image = await requestJson<ImageDraft>(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/images?name=${encodeURIComponent(name.slice(0, 200))}`,
      {
        method: 'POST',
        headers: { 'Content-Type': mediaType },
        body: file,
        signal: AbortSignal.timeout(30_000)
      },
      '上传图片失败',
      [201]
    )
    if (!isUuid(image.id) || image.size !== file.size || image.mediaType !== mediaType)
      throw new Error('图片上传回执无效。')
    return image
  }

  function getAgentRuntimeError(error: unknown, fallback: string): string {
    if (error instanceof ApiRequestError) {
      if ([404, 502, 503].includes(error.status))
        return 'Agent 执行集成未就绪，请在服务恢复后刷新状态。'
      return agentLoopErrorMessage(error.code) || getReadableErrorMessage(error, fallback)
    }
    return getReadableErrorMessage(error, fallback)
  }

  async function readApiError(
    response: Response,
    fallback: string
  ): Promise<{ message: string; code: string }> {
    try {
      const data = (await response.json()) as ApiErrorPayload
      const detail = typeof data.detail === 'string' ? data.detail : ''
      const detailRecord = isPlainRecord(data.detail) ? data.detail : {}
      const code = data.code || String(detailRecord.code ?? '')
      if (isAiServiceErrorCode(code)) void servicesStore.refreshStatus()
      const translatedMessage = translateApiErrorCode(code)
      const message =
        agentLoopErrorMessage(code) ||
        data.message ||
        String(detailRecord.message ?? '') ||
        translatedMessage ||
        detail ||
        (response.status === 502
          ? '服务请求失败，请稍后重试。'
          : `${fallback}：请求失败（${response.status}）。`)

      return { message, code }
    } catch {
      return {
        message:
          response.status === 502
            ? '服务请求失败，请稍后重试。'
            : `${fallback}：请求失败（${response.status}）。`,
        code: ''
      }
    }
  }

  async function readHttpError(response: Response): Promise<ChatStreamError> {
    try {
      const data = (await response.json()) as ChatStreamErrorPayload
      const detail = isPlainRecord(data.detail) ? data.detail : {}
      const code = data.code || String(detail.code ?? '')
      if (isAiServiceErrorCode(code)) void servicesStore.refreshStatus()
      const translatedMessage = translateApiErrorCode(code)
      return new ChatStreamError(
        code,
        formatChatStreamError(
          code,
          response.status >= 500 ? '' : data.message || String(detail.message ?? ''),
          translatedMessage,
          response.status === 502 ? '服务请求失败，请稍后重试。' : '模型调用失败，请稍后重试。'
        )
      )
    } catch {
      return new ChatStreamError(
        '',
        response.status === 502 ? '服务请求失败，请稍后重试。' : '模型调用失败，请稍后重试。'
      )
    }
  }

  function isNetworkError(error: Error): boolean {
    return error.name === 'TypeError' && /fetch|network|failed/i.test(error.message)
  }

  function isAbortError(error: unknown): boolean {
    return error instanceof Error && error.name === 'AbortError'
  }

  function isAiServiceErrorCode(code: string): boolean {
    return [
      'ai_service_unavailable',
      'ai_service_timeout',
      'ai_service_invalid_request',
      'ai_service_invalid_response',
      'ai_service_error'
    ].includes(code)
  }

  function getWorkspacePlatform(): 'macos' {
    const platform = navigator.platform.toLowerCase()

    if (platform.includes('mac')) {
      // Business API 的 WorkspacePlatform 契约使用 macos，而 Electron/Node
      // 的平台标识 darwin 不能直接透传到请求体。
      return 'macos'
    }

    throw new Error('当前工作区功能暂只支持 macOS。')
  }

  function normalizeWorkspaceRelativePath(path: string): string {
    const normalized = path.trim().replace(/\\/g, '/').replace(/^\.\//, '')

    if (!normalized || normalized.startsWith('/') || /^[a-zA-Z]:\//.test(normalized)) {
      return ''
    }

    const segments = normalized.split('/').filter((segment) => segment && segment !== '.')

    if (!segments.length || segments.some((segment) => segment === '..')) {
      return ''
    }

    return segments.join('/')
  }

  // 只把业务 API 或系统胶水返回的有效原因展示给用户。
  function getReadableErrorMessage(error: unknown, fallback: string): string {
    if (error instanceof ApiRequestError) {
      return error.message || fallback
    }

    if (!(error instanceof Error)) {
      return fallback
    }

    const remoteErrorMarker = 'Error: '
    const markerIndex = error.message.lastIndexOf(remoteErrorMarker)

    return markerIndex >= 0
      ? error.message.slice(markerIndex + remoteErrorMarker.length)
      : error.message || fallback
  }

  function translateApiErrorCode(code?: string): string {
    if (!code) {
      return ''
    }
    const loopMessage = agentLoopErrorMessage(code)
    if (loopMessage) return loopMessage

    const messages: Record<string, string> = {
      workspace_required: '请先为当前会话选择工作区。',
      workspace_tcc_permission_denied:
        'Agent 运行进程无权访问此工作区。请重新选择工作区，或在“系统设置 > 隐私与安全性”中为实际运行主体授权后重新检测。',
      workspace_subprocess_permission_mismatch:
        '文件工具可以访问工作区，但命令子进程权限不一致。请为实际运行主体（Uikana、Terminal、Python 或 Electron）授权后重新检测。',
      workspace_missing: '工作区目录不存在或已移动，请重新选择工作区。',
      path_escape_denied: '已阻止访问工作区之外的路径，请改用工作区内的相对路径。',
      sandbox_unavailable:
        '当前系统沙箱不可用，Bash 命令已被禁用；工作区内的直接文件工具仍会遵守路径和权限检查。',
      agent_iteration_limit:
        'Agent 已停止继续调用工具：本轮工具调用次数过多。请查看上方已完成步骤，缩小任务范围或修复连续失败的权限/命令问题后再继续。',
      agent_run_interrupted: '本轮 Agent 运行已中断，请重新发送消息。',
      conversation_has_running_jobs: '此会话仍有运行中的后台任务，请确认是否终止任务并删除会话。',
      command_job_kill_failed: '终止后台任务失败，会话已保留。',
      ai_service_unavailable: 'AI 编排服务暂不可用，请稍后重试。',
      ai_service_timeout: 'AI 编排服务响应超时，请稍后重试。',
      ai_service_invalid_request: 'AI 编排服务请求参数无效，请检查当前会话和工作区状态。',
      ai_service_invalid_response: 'AI 编排服务返回异常，请使用恢复入口处理。',
      ai_service_error: 'AI 编排服务返回异常，请使用恢复入口处理。',
      model_error: '模型服务拒绝了当前请求，请检查模型名称、余额或接口兼容性。',
      network_error: '模型服务网络连接异常，请稍后重试。',
      orchestration_error: 'AI 编排过程失败，请稍后重试。',
      internal_error: 'AI 编排服务发生内部错误，请使用恢复入口处理。',
      fatal_error: 'AI 编排服务已停止本轮执行，请使用恢复入口处理。',
      chat_stream_failed: '模型流式响应失败，请稍后重试。'
    }

    return messages[code] ?? ''
  }

  // 确保应用启动时至少有一个可用的 Demo 会话。
  function initializeChat(): void {
    if (conversations.value.length > 0) {
      return
    }

    createConversation()
  }

  async function cancelAgentRun(runId: string): Promise<void> {
    const run = agentRuns.value[runId]
    if (
      !run ||
      run.conversationId !== activeConversationId.value ||
      run.finishedAt ||
      cancellingRuns.value.includes(runId)
    )
      return
    const owner = captureRuntimeOwner()
    cancellingRuns.value = [...cancellingRuns.value, runId]
    try {
      const result = await requestJson<AgentRun>(
        `/api/v1/agent-runs/${encodeURIComponent(runId)}/cancel`,
        {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify({ conversationId: owner.conversationId })
        },
        '取消运行失败',
        [200, 202]
      )
      if (
        !ownsRuntime(owner) ||
        result.id !== runId ||
        result.conversationId !== owner.conversationId
      )
        return
      upsertAgentRun(normalizeAgentRun(result))
      if (!result.finishedAt) void refreshAgentRun(runId)
      if (runListRequest) await runListRequest
      if (ownsRuntime(owner)) await loadAgentRuns(owner.conversationId)
    } catch (error) {
      if (ownsRuntime(owner))
        runtimeError.value = getReadableErrorMessage(error, '取消尚未确认，请刷新运行状态。')
    } finally {
      cancellingRuns.value = cancellingRuns.value.filter((id) => id !== runId)
    }
  }

  watch(
    [activeConversationId, () => activeWorkspace.value.workspacePath],
    ([id, path]) => {
      const current = composerDrafts.get(id)
      if (current.workspacePath !== null && current.workspacePath !== (path || ''))
        current.references = []
      current.workspacePath = path || ''
      contextFileError.value = ''
    },
    { flush: 'sync' }
  )

  return {
    folders,
    conversations,
    messages,
    plans,
    agentOperations,
    activeConversationId,
    draft,
    selectedContextFile,
    selectedContextFiles,
    pendingWorkspaceReferences,
    isSelectingContextFile,
    isPreparingAttachments,
    contextFileError,
    isGenerating,
    generationStartedAt,
    generatedTokenCount,
    isLoadingChatHistory,
    isBranchingConversation,
    chatHistoryError,
    workspaceError,
    toolSettingsError,
    runtimeError,
    isSelectingWorkspace,
    isCheckingWorkspaceAccess,
    isSavingToolSettings,
    pendingDeleteConversationWithJobs,
    activeConversation,
    activeMessages,
    activeAgentRuns,
    restorableTurns,
    managedGoal,
    managedConfirmation,
    cancellingRuns,
    activeInputRuns,
    inputReceiptsByMessage,
    inputHistoryPending,
    inputErrors,
    isPostingRunInput,
    hasPendingAgentRun,
    isLoadingAgentRuns,
    agentRunsError,
    resumingRunIds,
    activeContextLength,
    activeContextDividers,
    contextDividerSet,
    canClearContext,
    activeWorkspace,
    activeToolApprovalMode,
    activeRagEnabled,
    activeCollaborationMode,
    activeGoalText,
    activeGoalStatus,
    activePlan,
    activeGoalState,
    activeThinkingCommandId,
    activeCommandJobs,
    activeApprovals,
    activeFileToolActivities,
    createConversation,
    selectConversation,
    renameConversation,
    deleteConversation,
    confirmDeleteConversationWithJobs,
    cancelDeleteConversationWithJobs,
    addMessage,
    appendMessageContent,
    replaceMessageContent,
    deleteMessage,
    loadChatHistory,
    loadActivePlanForConversation,
    loadActiveGoalForConversation,
    branchConversationFromMessage,
    openRestoredBranch,
    finishTurnRewind,
    createFolder,
    renameFolder,
    deleteFolder,
    moveConversation,
    updateContextLength,
    selectWorkspace,
    checkWorkspaceAccess,
    updateToolApprovalMode,
    updateRagEnabled,
    clearContextAfterLatestMessage,
    removeContextDivider,
    sendDraft,
    uploadComposerImage,
    executePlan,
    revisePlan,
    dismissPlan,
    clearGoal,
    confirmGoalCompleted,
    resumeGoal,
    renewGoalBudget,
    canRenewGoal,
    sendDraftOnce,
    selectContextFile,
    removeContextFile,
    addWorkspaceReference,
    removeWorkspaceReference,
    retryLastAssistantMessage,
    resendEditedUserMessage,
    stopGeneration,
    refreshCommandJob,
    fetchCommandJobOutput,
    killCommandJob,
    resolveApproval,
    resumeAgentRun,
    cancelAgentRun,
    refreshRunOptions,
    revokeRunOptions,
    setRunChoice,
    loadAgentRuns,
    refreshAgentRun,
    setRunInputText,
    submitRunInput,
    followUpSent,
    sendFollowUp,
    continueAgentRunAfterFileDecision,
    setDraft,
    initializeChat
  }
})
