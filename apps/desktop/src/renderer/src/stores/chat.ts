import { isUuid } from '../lib/uuid'
import { useComposerDraftsStore } from './composerDrafts'
import { useConversationPreferencesStore } from './conversationPreferences'
import type { ComposerDraft, ImageDraft } from './composerDrafts'
import {
  ComposerMaterialError,
  composerTextMaterials,
  textAttachmentSize
} from '../lib/composerContext'
import { computed, onScopeDispose, reactive, ref, shallowRef, toRaw, watch } from 'vue'
import { defineStore } from 'pinia'
import { useSettingsStore } from './settings'
import { useDesktopFeaturesStore } from './desktopFeatures'
import { useServicesStore } from './services'
import { canStartChatGeneration, useRagStore } from './rag'
import type { RagCitation } from './rag'
import { createToolSettingsRequestRegistry } from './toolSettingsRequests'
import { createSkillIdsRequest, useExtensionsStore } from './extensions'
import { ChatStreamError, formatChatStreamError } from './chatErrors'
import { vaultAttributions, vaultAuthorization } from '../lib/vault'
import type { VaultAttribution, VaultFocus } from '../lib/vault'
import type { ThoughtTiming, TurnStep } from '../lib/agentTurn'
import { normalizeAgentQuestion } from '../lib/agentQuestions'
import { withQuotes } from '../lib/quotedSelection'
import type { AgentQuestion, AgentQuestionAnswer } from '../lib/agentQuestions'
import { useInterfaceStore } from './interface'
import { useVaultStore } from './vault'

export type MessageRole = 'system' | 'user' | 'assistant'
export type ContextLength = 0 | 5 | 10 | 15 | 20 | 'infinite'
export type ToolApprovalMode = 'auto' | 'plan'
export type CollaborationMode = 'chat' | 'plan' | 'goal'

export type PlanStatus = 'pending' | 'accepted' | 'dismissed'

export type WorkspaceAccessStatus = 'unknown' | 'ok' | 'missing' | 'denied' | 'partial'
export type WorkspaceBindingMode = 'project' | 'explicit' | 'isolated'
export type FileToolName = 'read_file' | 'write_file' | 'edit_file'
export type ApprovalStatus = 'pending' | 'resolved' | 'expired' | 'interrupted'
export type ApprovalDecision = 'allow_once' | 'allow_conversation' | 'deny'
type ApprovalApiDecision = 'approved' | 'denied'
type ApprovalDecisionScope = 'once' | 'conversation'
export type AgentRunStatus =
  | 'running'
  | 'waiting_host'
  | 'waiting_approval'
  | 'paused'
  | 'completed'
  | 'failed'
  | 'cancelled'
  | 'interrupted'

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
  vaultAttributions?: VaultAttribution[]
  planStatus?: PlanStatus
  completedRunId?: string
}

export type ConversationMode = 'agent' | 'chat'

export interface Conversation {
  id: string
  title: string
  createdAt: number
  updatedAt: number
  contextLength: ContextLength
  folderId: string | null
  mode?: ConversationMode
  parentId?: string
  depth?: number
  readOnly?: boolean
  workspaceId?: string | null
  workspacePath?: string | null
  workspacePlatform?: string | null
  toolApprovalMode?: ToolApprovalMode
  ragEnabled?: boolean
  collaborationMode?: CollaborationMode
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
  accessStatus?: WorkspaceAccessStatus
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
}

interface AgentRuntimeOwner {
  conversationId: string
  generation: number
}

interface ReplyStream {
  controller: AbortController
  startedAt: number
  stopping: boolean
  runId?: string
}

function isPendingRun(status: AgentRunStatus): boolean {
  return status === 'running' || status === 'waiting_approval' || status === 'waiting_host'
}

interface SendDraftOptions {
  skillIds?: string[]
  collaborationMode?: CollaborationMode
  followUpMessageId?: string
  resumeGoal?: boolean
  resetSession?: boolean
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
  bindingMode?: WorkspaceBindingMode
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
  allowAlways?: boolean
  provider?: 'builtin' | 'mcp'
  mcpServerId?: string
  mcpServerName?: string
  mcpOriginalToolName?: string
  status: ApprovalStatus
  createdAt?: number
  resolvedAt?: number | null
}

export interface KernelGoal {
  status: string
  objective: string
  continuations?: number
  stopCause?: string
}

export type KernelStep = TurnStep

export interface CommandJob {
  id: string
  command: string
  output: string
  status: string
  exitCode: number | null
}

export interface AgentRun {
  goal?: KernelGoal
  steps?: KernelStep[]
  commandJobs?: CommandJob[]
  approvals?: unknown[]
  questions?: unknown[]
  id: string
  conversationId: string
  status: AgentRunStatus
  error?: string
  createdAt?: number
  updatedAt?: number
  finishedAt?: number | null
  cancelRequested?: boolean
  triggerMessageId?: string | null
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
  const ragStore = useRagStore()
  const extensionsStore = useExtensionsStore()
  // 单层会话文件夹列表，排序由侧栏按文件夹与子会话活动时间计算。
  const folders = ref<ConversationFolder[]>([])

  // 左侧会话栏展示的所有聊天会话。
  const conversations = ref<Conversation[]>([])
  const conversationById = computed(
    () => new Map(conversations.value.map((item) => [item.id, item]))
  )

  // 按会话 ID 分组保存的消息记录。
  const messages = ref<Record<string, ChatMessage[]>>({})
  // 按会话 ID 保存上下文清除分隔线所在的消息 ID。
  const contextDividers = ref<Record<string, string[]>>({})

  const workspaces = ref<Record<string, WorkspaceOut>>({})
  const toolSettings = ref<Record<string, ToolSettingsOut>>({})
  const agentRuns = ref<Record<string, AgentRun>>({})
  const approvals = ref<Record<string, AgentApproval>>({})
  const questions = ref<Record<string, AgentQuestion>>({})
  const answeringQuestions = reactive(new Set<string>())
  const cancellingRuns = ref<string[]>([])
  let anchorSupport: { generation: number; supported: boolean } | undefined
  // 聊天 Thinking 区只展示本轮正在执行的一条命令；完整历史由 Terminal Store 管理。

  // 当前正在聊天面板中展示的会话 ID。
  const activeConversationId = ref<string>('')
  const unsavedConversationIds = ref(new Set<string>())
  // 新会话可以立即编辑，依赖会话记录的请求要等业务 API 确认创建。
  const activePersistedConversationId = computed(() =>
    unsavedConversationIds.value.has(activeConversationId.value) ? '' : activeConversationId.value
  )
  let agentRuntimeGeneration = 0
  let disposed = false
  let messageRevision = 0
  let selectionRead: Promise<void> | null = null
  let selectionReadAt = -Infinity
  let runsLoaded = false
  const messageWrites = new Map<string, Promise<boolean>>()
  const retryableMessages = new Map<string, { id: string; version: number }>()
  // 回复在切走会话后仍会继续接收，保存确认前也可能读到旧历史。
  const pendingAssistantReplies = new WeakSet<ChatMessage>()
  const runtimeReadControllers = new Set<AbortController>()
  const approvalOwners = new Map<string, AgentRuntimeOwner>()
  const isLoadingAgentRuns = ref(false)
  const agentRunsError = ref('')
  let runListRequest: Promise<void> | null = null
  let historyRead: { owner: AgentRuntimeOwner; result: Promise<void> } | null = null
  const runDetailReads = new Map<string, Promise<boolean>>()
  const attachmentPreparation = shallowRef<AbortController | null>(null)
  const isPreparingAttachments = computed(() => Boolean(attachmentPreparation.value))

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

    for (const controller of runtimeReadControllers) controller.abort()
    runtimeReadControllers.clear()
    attachmentPreparation.value?.abort()
    attachmentPreparation.value = null
    selectionRead = null
    selectionReadAt = -Infinity
    runsLoaded = false
    workspaceReads.clear()
    toolSettingsReads.clear()
    runListRequest = null
    runDetailReads.clear()
    isLoadingAgentRuns.value = false
    agentRunsError.value = ''
  }

  watch(
    [
      activeConversationId,
      () => servicesStore.canLoadBusinessData,
      () => servicesStore.snapshot?.generation,
      () => servicesStore.readyCycle
    ],
    invalidateRuntimeReads,
    { flush: 'sync' }
  )
  onScopeDispose(() => {
    disposed = true
    invalidateRuntimeReads()
    for (const stream of streams.values()) stream.controller.abort()
  })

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

  const streams = reactive(new Map<string, ReplyStream>())
  const activeStream = computed(() => streams.get(activeConversationId.value))
  const isGenerating = computed(() => Boolean(activeStream.value))
  const generationStartedAt = computed(() => activeStream.value?.startedAt ?? null)
  const isStopRequested = computed(() => activeStream.value?.stopping ?? false)

  const waitingReplyByConversation = reactive(new Map<string, string>())
  const activeWaitingReplyId = computed(() =>
    waitingReplyByConversation.get(activeConversationId.value)
  )
  const thoughtTimings = reactive(new Map<string, ThoughtTiming[]>())

  // 前端发起且仍在接收的回复流；切换会话后旧流继续在后台接收，侧栏据此显示运行状态。
  const streamingConversationIds = computed(() => new Set(streams.keys()))
  const replyOutcomes = reactive(new Map<string, AgentRunStatus>())

  const latestAgentRunsByConversation = computed(() => {
    const latest = new Map<string, AgentRun>()
    for (const run of Object.values(agentRuns.value)) {
      const previous = latest.get(run.conversationId)
      if (
        !previous ||
        (run.createdAt ?? 0) > (previous.createdAt ?? 0) ||
        (run.createdAt === previous.createdAt && run.id > previous.id)
      ) {
        latest.set(run.conversationId, run)
      }
    }
    return latest
  })

  // 标记聊天记录是否正在从业务 API 读取。
  const isLoadingChatHistory = ref(false)

  // 标记当前是否正在从某条消息创建分支会话，避免重复点击。
  const isBranchingConversation = ref(false)

  // 保存聊天持久化读写错误，方便在 UI 上提示。
  const historyReadError = ref('')
  const writeErrors = reactive(new Map<string, { operation: string; message: string }>())
  const chatHistoryError = computed({
    get: () => historyReadError.value || writeErrors.get(activeConversationId.value)?.message || '',
    set: (value: string) => {
      historyReadError.value = value
    }
  })

  const workspaceError = ref('')
  const toolSettingsError = ref('')
  const runtimeErrors = reactive(new Map<string, string>())
  const runtimeError = computed({
    get: () => runtimeErrors.get(activeConversationId.value) ?? '',
    set: (message: string) => {
      if (message) runtimeErrors.set(activeConversationId.value, message)
      else runtimeErrors.delete(activeConversationId.value)
    }
  })
  const isSelectingWorkspace = ref(false)
  const isChangingFolderWorkspace = ref(false)
  const isCheckingWorkspaceAccess = ref(false)
  const workspaceReads = new Map<string, symbol>()
  const savingToolSettingsByConversation = ref<Record<string, boolean>>({})
  const toolSettingsRequestRegistry = createToolSettingsRequestRegistry()
  const toolSettingsReads = new Map<string, symbol>()
  const isSavingToolSettings = computed(() =>
    activeConversationId.value
      ? Boolean(savingToolSettingsByConversation.value[activeConversationId.value])
      : false
  )

  watch(
    activeConversationId,
    () => {
      composerDrafts.flush()
      historyReadError.value = ''
      workspaceError.value = ''
      toolSettingsError.value = ''
    },
    { flush: 'sync' }
  )

  // 串行化远端写入，避免连续操作时旧请求后完成并覆盖新状态。
  let chatHistoryMutationQueue: Promise<unknown> = Promise.resolve()

  const activeConversation = computed(() => conversationById.value.get(activeConversationId.value))
  const activeConversationArchived = computed(() =>
    activeConversation.value
      ? useConversationPreferencesStore().isConversationArchived(activeConversation.value)
      : false
  )
  const visibleConversationId = computed(() => {
    const ui = useInterfaceStore()
    const conversation = activeConversation.value
    if (!ui.isConversationPage || !conversation) return ''
    if (
      ui.activePage === 'favorites' &&
      !useConversationPreferencesStore().isStarred(conversation.id)
    )
      return ''
    return conversation.id
  })
  const recentByMode: Record<ConversationMode, string> = { agent: '', chat: '' }
  watch(
    activeConversationId,
    () => {
      const conversation = activeConversation.value
      if (conversation && !activeConversationArchived.value)
        recentByMode[conversation.mode ?? 'agent'] = conversation.id
    },
    { flush: 'sync' }
  )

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
  const hasPendingAgentRun = computed(
    () => isLoadingAgentRuns.value || activeAgentRuns.value.some((run) => isPendingRun(run.status))
  )
  const nativeGoals = ref<Record<string, KernelGoal>>({})
  const nativePlans = ref<Record<string, { content: string; status: string }[]>>({})
  const contextNotices = ref<Record<string, string>>({})
  const contextUsage = ref<Record<string, { used: number; size: number }>>({})
  const compacting = reactive(new Set<string>())
  const isCompacting = computed(() => compacting.has(activeConversationId.value))
  const nativeGoal = computed(() => nativeGoals.value[activeConversationId.value])
  const nativePlan = computed(() => nativePlans.value[activeConversationId.value] ?? [])
  const nativeContextNotice = computed(() => contextNotices.value[activeConversationId.value])
  const nativeContextUsage = computed(() => contextUsage.value[activeConversationId.value])

  const activeContextLength = computed<ContextLength>(() => {
    return activeConversation.value?.contextLength ?? defaultContextLength
  })

  const activeRagEnabled = computed(() => {
    return (
      activeConversation.value?.ragEnabled ?? ragStore.settings?.defaultConversationEnabled ?? true
    )
  })
  const activeContextDividers = computed(
    () => contextDividers.value[activeConversationId.value] ?? []
  )
  const contextDividerSet = computed(() => new Set(activeContextDividers.value))
  const canClearContext = computed(
    () => activeMessages.value.length > 0 && !isGenerating.value && !hasPendingAgentRun.value
  )
  const activeWorkspace = computed<WorkspaceOut>(() => {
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
      return 'auto'
    }

    return (
      toolSettings.value[activeConversationId.value]?.toolApprovalMode ??
      activeConversation.value?.toolApprovalMode ??
      'auto'
    )
  })

  const activeApprovals = computed(() => {
    return Object.values(approvals.value).filter(
      (approval) => agentRuns.value[approval.runId]?.conversationId === activeConversationId.value
    )
  })

  // 同一时间只展示最早的一组待回答提问。
  const activeQuestion = computed(
    () =>
      Object.values(questions.value)
        .filter(
          (item) =>
            item.status === 'pending' &&
            (agentRuns.value[item.runId]?.conversationId ?? item.conversationId) ===
              activeConversationId.value
        )
        .sort((a, b) => a.createdAt - b.createdAt)[0] ?? null
  )

  // 粗略估算当前正在生成内容的 token 数，Demo 阶段用于状态条展示。
  const generatedTokenCount = computed(() => {
    if (!isGenerating.value) {
      return 0
    }

    const latestAssistantMessage = activeMessages.value.findLast(
      (message) => message.role === 'assistant'
    )

    if (!latestAssistantMessage) {
      return 0
    }

    return estimateTokenCount(latestAssistantMessage.content)
  })

  // 创建一个新会话，并立即切换到这个新会话。
  function createConversation(
    folderId: string | null = activeConversation.value?.folderId ?? null,
    title = defaultConversationTitle,
    mode: ConversationMode = 'agent'
  ): void {
    const now = Date.now()
    const conversation: Conversation = {
      id: createId('conv'),
      title,
      createdAt: now,
      updatedAt: now,
      contextLength: defaultContextLength,
      mode,
      folderId:
        mode === 'chat' ||
        (folderId && useConversationPreferencesStore().has('archivedProjects', folderId))
          ? null
          : folderId
    }

    unsavedConversationIds.value.add(conversation.id)
    conversations.value.unshift(conversation)
    messages.value[conversation.id] = []
    contextDividers.value[conversation.id] = []
    activeConversationId.value = conversation.id
    pendingWorkspaceReferences.value = []

    void queueChatHistoryMutation(
      conversation.id,
      async () => {
        const savedConversation = normalizeConversation(
          await createConversationRemote(conversation)
        )
        if (savedConversation.id !== conversation.id) throw new Error('会话创建回执无效。')
        upsertConversation(savedConversation)
        unsavedConversationIds.value.delete(conversation.id)
        if (activeConversationId.value === conversation.id)
          await saveDesktopStateRemote(conversation.id)
        if (savedConversation.folderId && activeConversationId.value === conversation.id) {
          void loadWorkspace(conversation.id)
        }
      },
      '创建会话失败'
    )
  }

  function createConversationInMode(mode = useInterfaceStore().appMode): void {
    useInterfaceStore().setAppMode(mode)
    createConversation(
      mode === 'agent' ? activeConversation.value?.folderId : null,
      undefined,
      mode
    )
  }

  function restoreModeConversation(mode: ConversationMode): void {
    if (activeConversation.value && (activeConversation.value.mode ?? 'agent') === mode) return
    const preferences = useConversationPreferencesStore()
    const available = conversations.value.filter(
      (item) => (item.mode ?? 'agent') === mode && !preferences.isConversationArchived(item)
    )
    const next = available.find((item) => item.id === recentByMode[mode]) ?? available[0]
    if (next) selectConversation(next.id)
    else createConversation(null, undefined, mode)
  }

  // 切换聊天面板到一个已经存在的会话。
  function selectConversation(conversationId: string): void {
    const selected = conversationById.value.get(conversationId)
    if (!selected) return
    const ui = useInterfaceStore()
    const mode = selected.mode ?? 'agent'
    if (ui.messageTarget && ui.messageTarget.conversationId !== conversationId)
      ui.messageTarget = null
    const changed = activeConversationId.value !== conversationId
    activeConversationId.value = conversationId
    if (
      ui.activePage === 'favorites' &&
      useConversationPreferencesStore().isStarred(conversationId)
    ) {
      ui.appMode = mode
      ui.sidebarOpen = false
    } else {
      ui.setAppMode(mode)
    }
    if (unsavedConversationIds.value.has(conversationId)) return
    if (changed) {
      void queueChatHistoryMutation(
        conversationId,
        () => saveDesktopStateRemote(conversationId),
        '保存当前会话失败'
      )
    }
    const needsTarget = ui.messageTarget?.conversationId === conversationId
    if (!needsTarget && performance.now() - selectionReadAt < 1500) return
    void loadSelection(conversationId)
  }

  // 同一字段连续提交时，失败只恢复到最后一次已确认的值。
  const pendingEdits = new Map<string, { revision: number; restore: () => void }>()
  function optimisticEdit(
    key: string,
    isCurrent: () => boolean,
    apply: () => void,
    restore: () => void,
    save: () => Promise<boolean>
  ): void {
    const state = pendingEdits.get(key) ?? { revision: 0, restore }
    pendingEdits.set(key, state)
    const revision = ++state.revision
    apply()
    void save().then((saved) => {
      if (saved) state.restore = apply
      if (state.revision !== revision) return
      pendingEdits.delete(key)
      if (!saved && isCurrent()) state.restore()
    })
  }

  function editConversation<K extends 'title' | 'contextLength'>(
    conversation: Conversation,
    field: K,
    value: Conversation[K],
    fallback: string
  ): void {
    const { id } = conversation
    const previous = conversation[field]
    if (previous === value) return
    const updatedAt = Date.now()
    const update = (next: Conversation[K]): void => {
      const current = conversationById.value.get(id)
      if (current) current[field] = next
    }
    conversation.updatedAt = updatedAt
    optimisticEdit(
      `${id}:${field}`,
      () => conversationById.value.get(id)?.[field] === value,
      () => update(value),
      () => update(previous),
      () =>
        queueChatHistoryMutation(
          id,
          () => updateConversationRemote(id, { [field]: value, updatedAt }),
          fallback
        )
    )
  }

  function renameConversation(conversationId: string, title: string): void {
    const conversation = conversationById.value.get(conversationId)
    if (conversation)
      editConversation(conversation, 'title', title.trim() || 'Untitled Chat', '重命名会话失败')
  }

  // 删除一个会话，并在必要时切换到下一个可用会话。
  async function deleteConversation(conversationId: string): Promise<void> {
    const targetConversation = conversations.value.find(
      (conversation) => conversation.id === conversationId
    )

    if (!targetConversation) {
      return
    }

    try {
      await deleteConversationRemote(conversationId)
      removeConversationLocal(conversationId)
      await saveDesktopStateRemote(activeConversationId.value || null)

      if (conversations.value.length === 0) {
        createConversation(null, undefined, targetConversation.mode)
        return
      }

      if (activeConversationId.value) {
        void loadSelection(activeConversationId.value)
      }
    } catch (error) {
      chatHistoryError.value = getReadableErrorMessage(error, '删除会话失败')
    }
  }

  function removeConversationLocal(conversationId: string): void {
    const mode = activeConversation.value?.mode ?? 'agent'
    conversations.value = conversations.value.filter(
      (conversation) => conversation.id !== conversationId
    )
    composerDrafts.remove(conversationId)
    runtimeErrors.delete(conversationId)
    writeErrors.delete(conversationId)
    retryableMessages.delete(conversationId)
    waitingReplyByConversation.delete(conversationId)
    replyOutcomes.delete(conversationId)
    streams.get(conversationId)?.controller.abort()
    streams.delete(conversationId)
    for (const message of messages.value[conversationId] ?? []) thoughtTimings.delete(message.id)
    for (const item of Object.values(approvals.value)) {
      if (agentRuns.value[item.runId]?.conversationId === conversationId)
        delete approvals.value[item.id]
    }
    for (const item of Object.values(questions.value)) {
      if (item.conversationId === conversationId) delete questions.value[item.id]
    }
    for (const run of Object.values(agentRuns.value)) {
      if (run.conversationId === conversationId) delete agentRuns.value[run.id]
    }
    delete nativeGoals.value[conversationId]
    delete nativePlans.value[conversationId]
    delete contextNotices.value[conversationId]
    delete contextUsage.value[conversationId]
    delete messages.value[conversationId]
    delete contextDividers.value[conversationId]
    delete workspaces.value[conversationId]
    workspaceReads.delete(conversationId)
    delete toolSettings.value[conversationId]
    toolSettingsReads.delete(conversationId)
    toolSettingsRequestRegistry.cancel(conversationId)
    delete savingToolSettingsByConversation.value[conversationId]
    if (activeConversationId.value === conversationId) {
      const preferences = useConversationPreferencesStore()
      activeConversationId.value =
        conversations.value.find(
          (item) => (item.mode ?? 'agent') === mode && !preferences.isConversationArchived(item)
        )?.id ?? ''
    }
    unsavedConversationIds.value.delete(conversationId)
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
      void saveMessage(conversationId, message)
    }

    return message
  }

  // 追加更新某条消息内容；流式输出时每收到一段 delta 就只更新内存。
  function appendMessageContent(messageId: string, delta: string, ownerId?: string): void {
    const { conversationId, message } = findMessage(messageId, ownerId)
    if (!message) return
    message.content += delta
    touchConversation(conversationId, Boolean(ownerId))
  }

  // 追加更新助手消息的 Thinking 内容；Thinking 与最终回答分开保存。
  function appendMessageThinking(conversationId: string, messageId: string, delta: string): void {
    const message = conversationMessage(conversationId, messageId)
    if (!message || !delta) return

    const previous = message.thinking ?? ''
    const timings = thoughtTimings.get(messageId) ?? []
    if (delta.trim() && (!timings.length || timings.at(-1)?.finishedAt !== undefined)) {
      const next = [...timings, { offset: previous.length, startedAt: performance.now() }]
      thoughtTimings.set(messageId, next)
      if (thoughtTimings.size > 128) {
        for (const [id, history] of thoughtTimings) {
          if (history.at(-1)?.finishedAt !== undefined) {
            thoughtTimings.delete(id)
            break
          }
        }
      }
    }
    message.thinking = previous + delta
    touchConversation(conversationId, true)
  }

  // 只测量本次收到的思考流。旧记录没有时长时继续显示原有内容。
  function finishThinking(messageId: string): void {
    const latest = thoughtTimings.get(messageId)?.at(-1)
    if (latest && latest.finishedAt === undefined) latest.finishedAt = performance.now()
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

    touchConversation(conversationId)
    if (options.persist === false) {
      message.content = content
      return
    }
    const previous = message.content
    optimisticEdit(
      `${conversationId}:message:${messageId}`,
      () => message.content === content,
      () => {
        message.content = content
      },
      () => {
        message.content = previous
      },
      () =>
        queueMessageMutation(
          conversationId,
          () =>
            updateMessageRemote(conversationId, messageId, {
              content,
              attachments: cloneAttachments(message.attachments)
            }),
          '更新消息失败'
        )
    )
  }

  const deleteBatches = new Map<string, { order: Map<string, number>; pending: number }>()
  // 连续删除按首个操作前的顺序归位，其他回执和新追加的消息仍保留。
  function deleteMessage(messageId: string): void {
    if (isGenerating.value || isSavingToolSettings.value) {
      return
    }

    const conversationId = activeConversationId.value
    const conversationMessages = messages.value[conversationId] ?? []

    const removed = conversationMessage(conversationId, messageId)
    if (!removed) return
    const batch = deleteBatches.get(conversationId) ?? {
      order: new Map(conversationMessages.map((item, index) => [item.id, index])),
      pending: 0
    }
    deleteBatches.set(conversationId, batch)
    batch.pending++
    const position = batch.order.get(messageId) ?? batch.order.size
    batch.order.set(messageId, position)
    discardMessage(conversationId, messageId)
    touchConversation(conversationId)

    void queueMessageMutation(
      conversationId,
      () => deleteMessageRemote(conversationId, messageId),
      '删除消息失败'
    ).then((saved) => {
      if (--batch.pending === 0) deleteBatches.delete(conversationId)
      if (saved) return setLocalDivider(conversationId, messageId, false)
      const list = messages.value[conversationId]
      if (!list || conversationMessage(conversationId, messageId)) return
      const before = list.findLastIndex((item) => (batch.order.get(item.id) ?? Infinity) < position)
      list.splice(before + 1, 0, removed)
    })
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

    editConversation(
      conversation,
      'title',
      createConversationTitleFromMessage(content),
      '保存会话标题失败'
    )
  }

  // 从 Python 业务 API 读取会话列表与当前会话消息。
  function loadChatHistory(): Promise<void> {
    if (!servicesStore.canLoadBusinessData) return Promise.resolve()
    if (historyRead && ownsRuntime(historyRead.owner)) return historyRead.result
    const owner = captureRuntimeOwner()
    isLoadingChatHistory.value = true
    const result = readHistory(owner).finally(() => {
      if (historyRead?.result !== result) return
      historyRead = null
      isLoadingChatHistory.value = false
    })
    historyRead = { owner, result }
    return result
  }

  async function readHistory(previousOwner: AgentRuntimeOwner): Promise<void> {
    const controller = new AbortController()
    runtimeReadControllers.add(controller)
    chatHistoryError.value = ''

    try {
      const data = await requestJson<ConversationsOut>(
        '/api/v1/conversations',
        { signal: controller.signal },
        '读取聊天记录失败'
      )
      if (!ownsRuntime(previousOwner)) return
      const loadedConversations = data.conversations.map(normalizeConversation)
      const persisted = new Set(loadedConversations.map((item) => item.id))
      const unsaved = conversations.value.filter(
        (item) => unsavedConversationIds.value.has(item.id) && !persisted.has(item.id)
      )
      loadedConversations.unshift(...unsaved)
      const loadedFolders = (data.folders ?? []).map(normalizeFolder)
      const active =
        loadedConversations.find((item) => item.id === activeConversationId.value) ??
        loadedConversations.find((item) => item.id === data.activeConversationId) ??
        loadedConversations[0]

      folders.value = loadedFolders
      conversations.value = loadedConversations
      activeConversationId.value = active?.id ?? ''

      const nextMessages: Record<string, ChatMessage[]> = {}
      const nextContextDividers: Record<string, string[]> = {}
      for (const conversation of loadedConversations) {
        if (persisted.has(conversation.id)) unsavedConversationIds.value.delete(conversation.id)
        nextMessages[conversation.id] = messages.value[conversation.id] ?? []
        nextContextDividers[conversation.id] = contextDividers.value[conversation.id] ?? []
      }
      messages.value = nextMessages
      contextDividers.value = nextContextDividers

      const id = activePersistedConversationId.value
      if (historyRead) historyRead.owner = captureRuntimeOwner()
      if (!id) {
        const local = activeConversationId.value
        const failure = writeErrors.get(local)
        if (failure) {
          runtimeErrors.set(local, failure.message)
          writeErrors.delete(local)
        }
        return
      }
      writeErrors.delete(id)
      await loadSelection(id)
    } catch (error) {
      if (ownsRuntime(previousOwner))
        chatHistoryError.value = getReadableErrorMessage(error, '读取聊天记录失败')
    } finally {
      runtimeReadControllers.delete(controller)
    }
  }

  function loadSelection(conversationId: string): Promise<void> {
    if (
      conversationId !== activePersistedConversationId.value ||
      !servicesStore.canLoadBusinessData
    )
      return Promise.resolve()
    if (selectionRead) return selectionRead
    const firstLoad = !Number.isFinite(selectionReadAt)
    selectionReadAt = -Infinity
    const owner = captureRuntimeOwner()
    const reads = [loadMessagesForConversation(owner)]
    if (conversationById.value.get(conversationId)?.mode !== 'chat') {
      reads.push(
        loadWorkspace(conversationId),
        loadToolSettings(conversationId),
        loadAgentRuns(firstLoad ? conversationId : undefined)
      )
    }
    const result = Promise.all(reads).then(() => {
      if (!ownsRuntime(owner)) return
      selectionRead = null
      if (
        !chatHistoryError.value &&
        !workspaceError.value &&
        !toolSettingsError.value &&
        !agentRunsError.value
      )
        selectionReadAt = performance.now()
    })
    selectionRead = result
    return result
  }

  function unchangedMessage(current: ChatMessage | undefined, stored: ChatMessage): boolean {
    return (
      current?.id === stored.id &&
      current.role === stored.role &&
      current.createdAt === stored.createdAt &&
      current.content === stored.content &&
      current.completedRunId === stored.completedRunId &&
      current.planStatus === stored.planStatus &&
      (current.thinking || '') === (stored.thinking || '') &&
      ![current, stored].some(
        (item) =>
          item.attachments?.length ||
          item.workspaceReferences?.length ||
          item.imageAttachmentIds?.length ||
          item.ragCitations?.length ||
          item.vaultAttributions?.length
      )
    )
  }

  async function loadMessagesForConversation(owner: AgentRuntimeOwner): Promise<void> {
    const { conversationId } = owner
    const writing = messageWrites.get(conversationId)
    if (writing) await writing
    if (!ownsRuntime(owner)) return
    const revision = messageRevision
    const initial = messages.value[conversationId]
    const dividers = contextDividers.value[conversationId]
    const live = new Map(
      initial
        ?.filter((message) => pendingAssistantReplies.has(toRaw(message)))
        .map((message) => [message.id, message])
    )
    const controller = new AbortController()
    runtimeReadControllers.add(controller)
    const current = (): boolean =>
      ownsRuntime(owner) &&
      revision === messageRevision &&
      messages.value[conversationId] === initial &&
      contextDividers.value[conversationId] === dividers &&
      !messageWrites.has(conversationId)
    try {
      const data = await requestJson<MessagesOut>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/messages`,
        { signal: controller.signal },
        '读取会话消息失败'
      )
      if (!current()) return
      const next = data.messages.map((message, index) => {
        const pending = live.get(message.id)
        if (pending) {
          live.delete(message.id)
          return pending
        }
        const cached = initial?.[index]
        return unchangedMessage(cached, message) ? cached : normalizeMessage(message)
      })
      next.push(...live.values())
      if (next.length !== initial?.length || next.some((item, index) => item !== initial[index]))
        messages.value[conversationId] = next
      const ids = [...new Set(data.contextDividers ?? [])]
      if (ids.length !== dividers?.length || ids.some((id, index) => id !== dividers[index]))
        contextDividers.value[conversationId] = ids
      historyReadError.value = ''
    } catch (error) {
      if (current()) chatHistoryError.value = getReadableErrorMessage(error, '读取会话消息失败')
    } finally {
      runtimeReadControllers.delete(controller)
    }
  }

  async function loadAgentRuns(requestedId?: string): Promise<void> {
    const conversationId = requestedId ?? activeConversationId.value
    if (
      !conversationId ||
      conversationId !== activePersistedConversationId.value ||
      conversationById.value.get(conversationId)?.mode === 'chat' ||
      !servicesStore.canLoadBusinessData
    )
      return
    if (runListRequest) return runListRequest
    // 首次挂载传入会话 ID，手动刷新不带参数。
    if (requestedId && runsLoaded) return
    runsLoaded = false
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
          cursor = typeof data.nextCursor === 'string' ? data.nextCursor : null
          if (cursor !== null && seen.has(cursor))
            throw new Error('Agent 运行状态分页未完成，请稍后刷新。')
          if (cursor !== null) seen.add(cursor)
        } while (cursor !== null && ownsRuntime(owner))
        if (ownsRuntime(owner)) runsLoaded = true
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

  // 后台活动消失后读取服务器终态，结束活动不表示任务成功。
  async function loadLatestSidebarRun(conversationId: string, signal: AbortSignal): Promise<void> {
    const cycle = servicesStore.readyCycle
    const data = await requestJson<{ conversationId: string; items: AgentRun[] }>(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/agent-runs?limit=1`,
      { signal },
      '读取会话状态失败'
    )
    const run = data.items?.[0]
    if (
      !signal.aborted &&
      !disposed &&
      cycle === servicesStore.readyCycle &&
      conversationById.value.has(conversationId) &&
      data.conversationId === conversationId &&
      run?.id &&
      run.conversationId === conversationId
    ) {
      upsertAgentRun(normalizeAgentRun(run))
    }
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
    const owner = captureRuntimeOwner()
    if (
      agentRuns.value[runId]?.conversationId !== owner.conversationId ||
      !servicesStore.canLoadBusinessData
    )
      return false
    const controller = new AbortController()
    runtimeReadControllers.add(controller)
    try {
      const run = await requestJson<AgentRun>(
        `/api/v1/agent-runs/${encodeURIComponent(runId)}`,
        { signal: AbortSignal.any([controller.signal, AbortSignal.timeout(30_000)]) },
        '刷新内核 回合失败'
      )
      if (!ownsRuntime(owner) || run.id !== runId || run.conversationId !== owner.conversationId)
        return false
      upsertAgentRun(normalizeAgentRun(run))
      return true
    } catch (error) {
      if (ownsRuntime(owner))
        agentRunsError.value = getReadableErrorMessage(error, '刷新内核 回合失败')
      return false
    } finally {
      runtimeReadControllers.delete(controller)
    }
  }

  async function refreshAgentRun(runId: string): Promise<void> {
    const owner = captureRuntimeOwner()
    if (ownsRuntime(owner)) await readRunDetail(runId)
  }

  async function readCommandJobs(runId: string, signal: AbortSignal): Promise<void> {
    const run = agentRuns.value[runId]
    if (!run || run.conversationId !== activeConversationId.value) return
    const jobs = await requestJson<CommandJob[]>(
      `/api/v1/agent-runs/${encodeURIComponent(runId)}/commands/jobs?conversationId=${encodeURIComponent(run.conversationId)}`,
      { signal: AbortSignal.any([signal, AbortSignal.timeout(4000)]) },
      '读取后台命令失败'
    )
    if (
      !signal.aborted &&
      run.conversationId === activeConversationId.value &&
      agentRuns.value[runId]
    ) {
      agentRuns.value[runId].commandJobs = jobs
    }
  }

  async function stopCommand(runId: string, id: string, kind: 'call' | 'job'): Promise<void> {
    const run = agentRuns.value[runId]
    if (!run || run.conversationId !== activeConversationId.value) return
    await requestJson(
      `/api/v1/agent-runs/${encodeURIComponent(runId)}/commands/stop`,
      {
        method: 'POST',
        headers: jsonHeaders(),
        body: JSON.stringify({ conversationId: run.conversationId, id, kind })
      },
      '停止命令失败'
    )
  }

  // 只合并缺失的受理消息，不能用全量历史覆盖正在增长的助手正文和 Thinking。

  async function loadWorkspace(conversationId: string): Promise<void> {
    const read = Symbol()
    workspaceReads.set(conversationId, read)
    try {
      const workspace = await requestJson<WorkspaceOut>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/workspace`,
        undefined,
        '读取工作文件夹失败'
      )
      if (workspaceReads.get(conversationId) !== read) return
      applyWorkspace(conversationId, workspace)
      if (activeConversationId.value === conversationId) workspaceError.value = ''
    } catch (error) {
      if (
        workspaceReads.get(conversationId) === read &&
        activeConversationId.value === conversationId
      ) {
        workspaceError.value = getReadableErrorMessage(error, '读取工作文件夹失败')
      }
    } finally {
      if (workspaceReads.get(conversationId) === read) workspaceReads.delete(conversationId)
    }
  }

  async function chooseWorkspaceDirectory(): Promise<WorkspaceSelection | null> {
    if (!window.api?.workspace?.selectDirectory) throw new Error('请选择桌面端的本地文件夹。')
    return window.api.workspace.selectDirectory()
  }

  async function selectWorkspace(bindingMode: 'explicit' | 'project' = 'explicit'): Promise<void> {
    const conversationId = activeConversationId.value
    if (
      !conversationId ||
      isSelectingWorkspace.value ||
      isChangingFolderWorkspace.value ||
      isGenerating.value ||
      hasPendingAgentRun.value
    )
      return

    isSelectingWorkspace.value = true
    workspaceError.value = ''

    try {
      const selection = bindingMode === 'explicit' ? await chooseWorkspaceDirectory() : null
      if (bindingMode === 'explicit' && !selection) return
      if (unsavedConversationIds.value.has(conversationId)) await chatHistoryMutationQueue
      if (activeConversationId.value !== conversationId) return
      const workspace = await putWorkspaceRemote(conversationId, bindingMode, selection?.path)
      workspaceReads.delete(conversationId)
      applyWorkspace(conversationId, workspace)
    } catch (error) {
      if (activeConversationId.value === conversationId) {
        workspaceError.value = getReadableErrorMessage(error, '设置工作文件夹失败')
      }
    } finally {
      isSelectingWorkspace.value = false
    }
  }

  async function checkWorkspaceAccess(conversationId = activeConversationId.value): Promise<void> {
    if (!conversationId || isCheckingWorkspaceAccess.value) return

    const currentWorkspace = workspaces.value[conversationId]
    if (!currentWorkspace?.workspacePath) return

    isCheckingWorkspaceAccess.value = true
    workspaceError.value = ''
    try {
      const access = await requestJson<WorkspaceAccessOut>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/workspace/check-access`,
        { method: 'POST' },
        '检测文件夹访问权限失败'
      )
      const latest = workspaces.value[conversationId]
      if (
        latest?.workspacePath !== access.workspacePath ||
        latest?.workspaceId !== access.workspaceId
      ) {
        return
      }
      workspaceReads.delete(conversationId)
      applyWorkspace(conversationId, {
        ...latest,
        accessStatus: access.accessStatus,
        runtimeOwner: access.runtimeOwner,
        accessCheckedAt: access.checkedAt,
        accessErrorCode: access.errorCode,
        missing: access.accessStatus === 'missing'
      })
    } catch (error) {
      if (
        activeConversationId.value === conversationId &&
        workspaces.value[conversationId]?.workspacePath === currentWorkspace.workspacePath
      )
        workspaceError.value = getReadableErrorMessage(error, '检测文件夹访问权限失败')
    } finally {
      isCheckingWorkspaceAccess.value = false
    }
  }

  async function loadToolSettings(conversationId: string): Promise<void> {
    if (toolSettingsRequestRegistry.isSaving(conversationId)) return
    const read = Symbol()
    toolSettingsReads.set(conversationId, read)
    try {
      const settings = await requestJson<ToolSettingsOut>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/tool-settings`,
        undefined,
        '读取工具设置失败'
      )
      if (toolSettingsReads.get(conversationId) !== read) return
      toolSettings.value[conversationId] = normalizeToolSettings(settings)
      if (activeConversationId.value === conversationId) toolSettingsError.value = ''
    } catch (error) {
      if (
        toolSettingsReads.get(conversationId) === read &&
        activeConversationId.value === conversationId
      ) {
        toolSettingsError.value = getReadableErrorMessage(error, '读取权限模式失败')
      }
    } finally {
      if (toolSettingsReads.get(conversationId) === read) toolSettingsReads.delete(conversationId)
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

    const previous = activeToolApprovalMode.value
    toolSettingsReads.delete(conversationId)
    toolSettings.value[conversationId] = { toolApprovalMode: mode }
    savingToolSettingsByConversation.value = {
      ...savingToolSettingsByConversation.value,
      [conversationId]: true
    }
    toolSettingsError.value = ''

    try {
      const settings = normalizeToolSettings(
        await putToolSettingsRemote(conversationId, mode, owner.controller.signal)
      )
      if (!toolSettingsRequestRegistry.owns(owner)) return
      toolSettings.value[conversationId] = settings
      conversations.value = conversations.value.map((conversation) =>
        conversation.id === conversationId
          ? { ...conversation, toolApprovalMode: settings.toolApprovalMode }
          : conversation
      )
    } catch (error) {
      if (toolSettingsRequestRegistry.owns(owner)) {
        toolSettings.value[conversationId] = { toolApprovalMode: previous }
        if (activeConversationId.value === conversationId && !isAbortError(error)) {
          toolSettingsError.value = getReadableErrorMessage(error, '切换权限模式失败')
        }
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

  // answers 为空表示跳过：Agent 停下来等下一条消息。
  async function answerQuestion(
    question: AgentQuestion,
    answers: AgentQuestionAnswer[]
  ): Promise<boolean> {
    if (question.status !== 'pending' || answeringQuestions.has(question.id)) return false
    answeringQuestions.add(question.id)
    try {
      const resolved = await requestJson<unknown>(
        `/api/v1/agent-runs/${encodeURIComponent(question.runId)}/questions/${encodeURIComponent(question.id)}`,
        { method: 'POST', headers: jsonHeaders(), body: JSON.stringify({ answers }) },
        '提交回答失败'
      )
      const next = normalizeAgentQuestion(resolved, question.runId, question.conversationId)
      if (next) questions.value[next.id] = next
      return true
    } catch (error) {
      if (error instanceof ApiRequestError && error.status === 409) {
        questions.value[question.id] = { ...question, status: 'expired', resolvedAt: Date.now() }
      }
      if (conversationById.value.has(question.conversationId))
        runtimeErrors.set(question.conversationId, getReadableErrorMessage(error, '提交回答失败'))
      return false
    } finally {
      answeringQuestions.delete(question.id)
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
    const owner = captureRuntimeOwner()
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
      if (!ownsRuntime(owner)) return
      activeConversationId.value = conversation.id
      useInterfaceStore().setAppMode(conversation.mode ?? 'agent')
    } catch (error) {
      if (ownsRuntime(owner))
        chatHistoryError.value = getReadableErrorMessage(error, '创建分支会话失败')
    } finally {
      isBranchingConversation.value = false
    }
  }

  async function createFolder(
    name: string,
    workspacePath?: string
  ): Promise<ConversationFolder | undefined> {
    const normalizedName = name.trim()
    if (!normalizedName) {
      chatHistoryError.value = '请输入项目名称'
      return
    }

    try {
      const folder = normalizeFolder(await createFolderRemote(normalizedName, workspacePath))
      upsertFolder(folder)
      chatHistoryError.value = ''
      return folder
    } catch (error) {
      chatHistoryError.value = getReadableErrorMessage(error, '创建项目失败')
      return undefined
    }
  }

  async function importWorkspaceFolder(): Promise<ConversationFolder | undefined> {
    chatHistoryError.value = ''
    try {
      const selection = await chooseWorkspaceDirectory()
      if (!selection) return
      return await createFolder(
        selection.name || selection.path.split('/').at(-1) || selection.path,
        selection.path
      )
    } catch (error) {
      chatHistoryError.value = getReadableErrorMessage(error, '打开本地项目失败')
      return undefined
    }
  }

  async function changeFolderWorkspace(folderId: string): Promise<void> {
    if (isChangingFolderWorkspace.value || isSelectingWorkspace.value) return
    isChangingFolderWorkspace.value = true
    chatHistoryError.value = ''
    try {
      const selection = await chooseWorkspaceDirectory()
      if (!selection) return
      const folder = await requestJson<ConversationFolder>(
        `/api/v1/conversation-folders/${encodeURIComponent(folderId)}/workspace`,
        {
          method: 'PUT',
          headers: jsonHeaders(),
          body: JSON.stringify({ workspacePath: selection.path })
        },
        '更换项目目录失败'
      )
      upsertFolder(normalizeFolder(folder))

      // 只同步目录字段，保留正在编辑的标题、草稿和活跃会话。
      const data = await requestJson<ConversationsOut>(
        '/api/v1/conversations',
        undefined,
        '读取项目目录失败'
      )
      for (const current of data.conversations) {
        if (current.folderId !== folderId) continue
        const previous = conversations.value.find((item) => item.id === current.id)
        if (previous?.folderId !== folderId || previous.workspacePath === current.workspacePath)
          continue
        workspaceReads.delete(current.id)
        delete workspaces.value[current.id]
        updateConversationWorkspace(current.id, current)
      }
      const active = activeConversation.value
      if (active?.folderId === folderId) await loadWorkspace(active.id)
    } catch (error) {
      chatHistoryError.value = getReadableErrorMessage(error, '更换项目目录失败')
    } finally {
      isChangingFolderWorkspace.value = false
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

    editConversation(conversation, 'contextLength', contextLength, '保存上下文长度失败')
  }

  function toggleContextDivider(messageId: string): void {
    if (!activeConversationId.value || !messageId) {
      return
    }

    const conversationId = activeConversationId.value
    const present = (contextDividers.value[conversationId] ?? []).includes(messageId)
    setContextDivider(conversationId, messageId, !present)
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
    if (contextDividers.value[conversationId]?.includes(messageId))
      setContextDivider(conversationId, messageId, false)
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
    const stream = activeStream.value
    if (!stream || stream.stopping) return
    waitingReplyByConversation.delete(activeConversationId.value)
    stream.stopping = true
    if (stream.runId) void cancelAgentRun(stream.runId)
    stream.controller.abort()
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

  // 模型上下文文件正文由业务 API 根据 attachmentIds 读取，前端不再拼接正文。
  function createRequestMessageContent(message: ChatMessage): string {
    return message.content
  }

  function endReplyWait(conversationId: string, messageId?: string): void {
    if (messageId && waitingReplyByConversation.get(conversationId) === messageId) {
      waitingReplyByConversation.delete(conversationId)
    }
  }

  function modelReady(chatOnly: boolean): boolean {
    const settings = useSettingsStore()
    const channel = settings.routeFor(chatOnly ? 'chat' : 'agent')
    if ((channel?.hasCredential ?? settings.isModelReady) !== false) return true
    runtimeError.value = '请先在设置中配置模型和 API Key。'
    return false
  }

  function discardMessage(conversationId: string, messageId: string): void {
    const list = messages.value[conversationId]
    if (list) messages.value[conversationId] = list.filter((item) => item.id !== messageId)
  }

  // 根据当前上下文生成助手回复；发送新消息和重新生成都会复用这里。
  async function generateAssistantReply(
    options: SendDraftOptions = {},
    sourceMessages = activeMessages.value,
    beforePersist?: () => Promise<boolean>,
    savingTrigger?: Promise<boolean>
  ): Promise<boolean> {
    if (!canStartGeneration()) return false
    const chatOnly = activeConversation.value?.mode === 'chat'
    if (!modelReady(chatOnly)) return false

    const conversationId = activeConversationId.value
    const trigger = sourceMessages.findLast((message) => message.role === 'user')
    if (!conversationId || !trigger) return false
    const controller = new AbortController()
    const stream = reactive<ReplyStream>({ controller, startedAt: Date.now(), stopping: false })
    streams.set(conversationId, stream)
    runsLoaded = false
    selectionReadAt = -Infinity
    replyOutcomes.delete(conversationId)
    runtimeError.value = ''
    const assistant = addMessage('assistant', '', undefined, { persist: false })
    pendingAssistantReplies.add(assistant)
    waitingReplyByConversation.set(conversationId, assistant.id)
    const skillIds = chatOnly
      ? []
      : [
          ...new Set([
            ...extensionsStore.selectedSkillIds(conversationId),
            ...(options.skillIds ?? [])
          ])
        ]
    const ragMode = chatOnly ? 'disabled' : ragStore.consumeNextRagMode()
    const ownsReply = (): boolean =>
      streams.get(conversationId) === stream && Boolean(messages.value[conversationId]) && !disposed
    try {
      if (savingTrigger) {
        if (!(await savingTrigger)) {
          discardMessage(conversationId, trigger.id)
          throw new Error(writeErrors.get(conversationId)?.message ?? '用户消息保存失败，请重试。')
        }
      } else {
        await chatHistoryMutationQueue
      }
      controller.signal.throwIfAborted()
      for (const file of trigger.attachments ?? []) {
        if (file.id) continue
        const content = file.content ?? ''
        file.id = await uploadTextMaterial(
          { name: file.name, content, mimeType: 'text/plain', size: textAttachmentSize(content) },
          conversationId,
          controller.signal
        )
      }
      const attachmentIds = collectAttachmentIds([trigger])
      const dividers = new Set(contextDividers.value[conversationId] ?? [])
      const start = sourceMessages.findLastIndex((message) => dividers.has(message.id))
      const contextMessages = sourceMessages.slice(start + 1)
      const requestMessages = (contextMessages.includes(trigger) ? contextMessages : [trigger]).map(
        (message) => ({
          id: message.id,
          role: message.role,
          content: createRequestMessageContent(message),
          ...(message.imageAttachmentIds ? { imageAttachmentIds: message.imageAttachmentIds } : {})
        })
      )
      const done = await streamAssistantReply(
        {
          conversationId,
          assistantMessageId: assistant.id,
          messages: requestMessages,
          ...(attachmentIds.length ? { attachmentIds } : {}),
          ...createSkillIdsRequest(skillIds),
          ragMode,
          collaborationMode: options.collaborationMode,
          resumeGoal: options.resumeGoal,
          resetSession: options.resetSession,
          // 主会话界面能显示提问卡片，Agent 可以中途向用户提问。
          askUser: !chatOnly
        },
        controller.signal,
        (delta) => {
          if (!ownsReply()) return
          endReplyWait(conversationId, assistant.id)
          if (delta.trim()) finishThinking(assistant.id)
          appendMessageContent(assistant.id, delta, conversationId)
        },
        (data) => {
          if (!ownsReply() || !isPlainRecord(data) || data.conversationId !== conversationId) return
          if (typeof data.runId === 'string') stream.runId = data.runId
          handleToolStreamMessage(data, conversationId, assistant.id, trigger.id)
        }
      )
      if (!ownsReply()) return false
      const run = stream.runId ? agentRuns.value[stream.runId] : undefined
      const completed = done.status === 'completed' || done.status === 'paused'
      if (done.status === 'completed' || done.status === 'paused' || done.status === 'cancelled') {
        if (!run) replyOutcomes.set(conversationId, done.status)
        else if (isPendingRun(run.status) && !controller.signal.aborted) {
          upsertAgentRun({ ...run, status: done.status, finishedAt: Date.now() })
        }
      }
      if (completed && beforePersist && !(await beforePersist()))
        throw new Error('本轮历史未能更新，请刷新后核对。')
      const reply = conversationMessage(conversationId, assistant.id)
      if (!reply || !ownsReply()) return false
      if (!reply.content.trim() && done.status === 'completed')
        reply.content = '本轮已结束，模型未返回正文。'
      if (done.status === 'completed') {
        const ui = useInterfaceStore()
        const viewed =
          activeConversationId.value === conversationId &&
          ['chat', 'chat-mode', 'favorites'].includes(ui.activePage) &&
          (typeof document === 'undefined' || document.hasFocus())
        useDesktopFeaturesStore().completed(conversationId, viewed)
      }
      if (reply.content.trim()) void saveMessage(conversationId, reply)
      else discardMessage(conversationId, assistant.id)
      return completed
    } catch (error) {
      if (!ownsReply()) return false
      const stopped =
        controller.signal.aborted && Boolean(conversationMessage(conversationId, trigger.id))
      if (!stream.runId) replyOutcomes.set(conversationId, stopped ? 'cancelled' : 'failed')
      if (!stopped) {
        runtimeErrors.set(conversationId, getReadableErrorMessage(error, '当前回合未完成。'))
      }
      if (stream.runId && activeConversationId.value === conversationId)
        void refreshAgentRun(stream.runId)
      discardMessage(conversationId, assistant.id)
      return false
    } finally {
      finishThinking(assistant.id)
      endReplyWait(conversationId, assistant.id)
      if (streams.get(conversationId) === stream) {
        streams.delete(conversationId)
        touchConversation(conversationId)
        if (activeConversationId.value === conversationId) {
          runsLoaded = false
          selectionReadAt = -Infinity
        }
      }
    }
  }

  // 发送当前输入框草稿，并调用真实大模型流式生成助手回复。
  async function sendDraft(options: SendDraftOptions = {}): Promise<void> {
    const conversationId = activePersistedConversationId.value
    if (!conversationId) return
    const original = composerDrafts.capture(conversationId)
    const revision = composerDrafts.version(conversationId)
    const chatOnly = activeConversation.value?.mode === 'chat'
    if (!chatOnly && /^\s*\/compact\s*$/i.test(original.text)) {
      if (
        (await compactContext()) &&
        composerDrafts.version(conversationId) === revision &&
        composerDrafts.drafts[conversationId]
      ) {
        composerDrafts.get(conversationId).text = ''
        composerDrafts.flush()
      }
      return
    }
    if (!servicesStore.canUseAi) {
      runtimeError.value = servicesStore.aiUnavailableMessage
      return
    }
    const imageIds = original.images.map((image) => image.id)
    if (imageIds.some((id) => !isUuid(id))) {
      contextFileError.value = '图片尚不能发送，请移除后重新添加。'
      return
    }
    const hasFiles =
      original.attachments.length ||
      original.snapshots.length ||
      (!chatOnly && original.tools.length)
    const references = chatOnly ? [] : original.references
    if (
      (!original.text.trim() &&
        !hasFiles &&
        !imageIds.length &&
        !references.length &&
        !original.quotes.length &&
        !original.conversations.length) ||
      isPreparingAttachments.value ||
      !canStartGeneration()
    )
      return

    const owner = captureRuntimeOwner()
    const prepared = hasFiles
      ? await prepareDraftAttachments(original, !chatOnly)
      : { files: [], revision }
    if (
      !prepared ||
      !ownsRuntime(owner) ||
      !canStartGeneration() ||
      !modelReady(chatOnly) ||
      prepared.revision !== composerDrafts.version(conversationId)
    )
      return
    const { files } = prepared
    const content = original.text.trim()
      ? original.text
      : imageIds.length
        ? '请描述这张图片。'
        : original.quotes.length || original.conversations.length
          ? '请看引用的内容。'
          : '请查看附件。'
    const retry = retryableMessages.get(conversationId)
    const last = activeMessages.value.at(-1)
    const reuse = retry?.version === revision && last?.role === 'user' && last.id === retry.id
    retryableMessages.delete(conversationId)
    renameActiveConversationFromFirstMessage(content)
    const user = reuse
      ? last
      : addMessage(
          'user',
          withQuotes(content, original.quotes, original.conversations),
          files.length ? files : undefined,
          { workspaceReferences: references, imageAttachmentIds: imageIds, persist: false }
        )
    const saving = reuse ? undefined : saveMessage(conversationId, user)
    composerDrafts.clear(conversationId)
    const cleared = composerDrafts.version(conversationId)
    contextFileError.value = ''
    const completed = await generateAssistantReply(
      chatOnly ? {} : { ...options, skillIds: original.skillIds },
      activeMessages.value,
      undefined,
      saving
    )
    if (
      completed ||
      disposed ||
      !runtimeErrors.has(conversationId) ||
      composerDrafts.version(conversationId) !== cleared ||
      !conversationById.value.has(conversationId)
    )
      return
    composerDrafts.restoreIfEmpty(conversationId, original)
    if (conversationMessage(conversationId, user.id)) {
      retryableMessages.set(conversationId, {
        id: user.id,
        version: composerDrafts.version(conversationId)
      })
    }
  }

  async function requestManualContextCompression(): Promise<void> {
    await compactContext()
  }

  async function compactContext(): Promise<boolean> {
    const conversationId = activeConversationId.value
    if (!conversationId || !canStartGeneration() || isCompacting.value) return false
    compacting.add(conversationId)
    try {
      const result = await requestJson<{ compacted?: boolean; detail?: string }>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/kernel/compact`,
        { method: 'POST', signal: AbortSignal.timeout(130_000) },
        '压缩会话失败'
      )
      contextNotices.value[conversationId] =
        result.compacted === false ? '内核检查后保留了当前上下文。' : '内核已压缩会话上下文。'
      return true
    } catch (error) {
      contextNotices.value[conversationId] = getReadableErrorMessage(error, '压缩会话失败')
      return false
    } finally {
      compacting.delete(conversationId)
    }
  }

  async function resumeGoal(): Promise<void> {
    if (!nativeGoal.value || !canStartGeneration()) return
    await generateAssistantReply({ collaborationMode: 'goal', resumeGoal: true })
  }

  async function pauseGoal(runId: string): Promise<void> {
    const owner = captureRuntimeOwner()
    try {
      const goal = await requestJson<KernelGoal>(
        `/api/v1/agent-runs/${encodeURIComponent(runId)}/goal/pause`,
        { method: 'POST' },
        '暂停目标失败'
      )
      if (ownsRuntime(owner)) nativeGoals.value[owner.conversationId] = goal
    } catch (error) {
      if (ownsRuntime(owner)) runtimeError.value = getReadableErrorMessage(error, '暂停目标失败')
    }
  }

  async function steerRun(runId: string, text: string): Promise<boolean> {
    const owner = captureRuntimeOwner()
    if (!text.trim() || agentRuns.value[runId]?.conversationId !== owner.conversationId)
      return false
    try {
      await requestJson(
        `/api/v1/agent-runs/${encodeURIComponent(runId)}/steer`,
        { method: 'POST', headers: jsonHeaders(), body: JSON.stringify({ text: text.trim() }) },
        '内核未接收指引'
      )
      return true
    } catch (error) {
      if (ownsRuntime(owner)) runtimeError.value = getReadableErrorMessage(error, '发送指引失败')
      return false
    }
  }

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
    const trigger = conversationMessages.slice(0, -1).findLast((m) => m.role === 'user')
    if (!trigger) return

    await generateAssistantReply(
      { resetSession: true },
      conversationMessages.slice(0, latestAssistantIndex),
      () =>
        queueMessageMutation(
          conversationId,
          async () => {
            await truncateMessagesRemote(conversationId, latestMessage.id, true)
            discardMessage(conversationId, latestMessage.id)
            touchConversation(conversationId)
          },
          '截断会话消息失败'
        )
    )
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
    if (
      conversationMessages[targetMessageIndex].content.includes('<uikana-context') &&
      !normalizedContent.includes('<uikana-context')
    ) {
      runtimeError.value = '这条历史消息含旧格式资料，请在输入框单独填写新的要求。原文已保留。'
      return
    }
    const requestMessages = [...conversationMessages.slice(0, targetMessageIndex), targetMessage]
    const oldIds = new Set(conversationMessages.map((message) => message.id))
    const version = composerDrafts.version(conversationId)
    const completed = await generateAssistantReply({ resetSession: true }, requestMessages, () =>
      queueMessageMutation(
        conversationId,
        async () => {
          await updateMessageRemote(conversationId, targetMessage.id, {
            content: targetMessage.content,
            attachments: cloneAttachments(targetMessage.attachments)
          })
          await truncateMessagesRemote(conversationId, targetMessage.id, false)
          if (!messages.value[conversationId]) return
          messages.value[conversationId] = [
            ...requestMessages,
            ...messages.value[conversationId].filter((message) => !oldIds.has(message.id))
          ]
          touchConversation(conversationId)
        },
        '保存编辑后的消息失败'
      )
    )
    const current = composerDrafts.drafts[conversationId]
    if (
      !completed &&
      current &&
      !current.text &&
      composerDrafts.version(conversationId) === version
    ) {
      current.text = normalizedContent
      composerDrafts.flush()
    }
  }

  // 调试备用入口也复用流式业务 API，避免回到旧的 llm IPC。
  async function sendDraftOnce(): Promise<void> {
    await sendDraft()
  }

  function canStartGeneration(): boolean {
    if (extensionsStore.isSavingOverrides || hasPendingAgentRun.value || isCompacting.value) {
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
      resumeGoal?: boolean
      resetSession?: boolean
      assistantMessageId?: string
      vaultFocus?: VaultFocus
      askUser?: boolean
    },
    signal: AbortSignal,
    onDelta: (delta: string) => void,
    onMessage: (data: unknown) => void,
    includeVault = true
  ): Promise<ChatStreamDonePayload> {
    servicesStore.assertAiReady()
    const vault = useVaultStore()
    const ui = useInterfaceStore()
    const chatOnly =
      conversations.value.find((item) => item.id === request.conversationId)?.mode === 'chat'
    const authorization =
      includeVault && !chatOnly && vault.summary?.enabled
        ? await vaultAuthorization().catch(() => '')
        : ''
    if (
      request.conversationId === activeConversationId.value &&
      authorization &&
      ui.activePage === 'chat' &&
      ui.explorerOpen &&
      ui.explorerTab === 'vault'
    ) {
      request.vaultFocus = vault.focusFor(request.conversationId)
    }
    const response = await fetch(`${businessApiBaseUrl}/api/v1/chat/stream`, {
      method: 'POST',
      headers: {
        ...jsonHeaders(),
        Accept: 'text/event-stream',
        ...(authorization ? { Authorization: authorization } : {})
      },
      body: JSON.stringify(request),
      signal
    })
    if (!response.ok) {
      const error = await response.json().catch(() => null)
      const detail = isPlainRecord(error?.detail) ? error.detail : error
      throw new ChatStreamError(
        String(detail?.code ?? ''),
        String(detail?.message ?? '模型调用失败')
      )
    }
    if (!response.body) throw new Error('模型服务没有返回响应流。')
    const reader = response.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    let runId = ''
    const message = (data: unknown): void => {
      if (!isPlainRecord(data) || data.runtimeOwner !== 'kernel') return
      if (
        data.conversationId !== request.conversationId ||
        typeof data.runId !== 'string' ||
        !isUuid(data.runId)
      )
        return
      if (
        agentRuns.value[data.runId] &&
        agentRuns.value[data.runId].conversationId !== request.conversationId
      )
        return
      if (runId && runId !== data.runId) return
      runId = data.runId
      onMessage(data)
    }
    try {
      while (true) {
        const part = await reader.read()
        buffer += part.done ? decoder.decode() : decoder.decode(part.value, { stream: true })
        const consumed = consumeSseBuffer(buffer, onDelta, message, part.done)
        buffer = consumed.buffer
        if (consumed.donePayload) {
          const done = consumed.donePayload
          if (done.runId && done.runId !== runId) throw new Error('回合响应归属无效。')
          if (!['completed', 'paused', 'cancelled'].includes(done.status ?? ''))
            throw new Error('回合返回了无效终态。')
          return done
        }
        if (part.done) throw new Error('内核连接中断，当前回合未确认结束。')
      }
    } catch (error) {
      if (signal.aborted) return { status: 'cancelled', runId }
      throw error
    } finally {
      await reader.cancel().catch(() => {})
      reader.releaseLock()
    }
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

  function handleToolStreamMessage(
    data: unknown,
    conversationId: string,
    assistantMessageId: string,
    triggerMessageId: string
  ): void {
    if (
      !isPlainRecord(data) ||
      data.runtimeOwner !== 'kernel' ||
      data.conversationId !== conversationId
    )
      return
    const runId = String(data.runId)
    const previousRun = agentRuns.value[runId]
    if (previousRun && previousRun.conversationId !== conversationId) return
    const kind = String(data.kind)
    if (kind === 'assistant_start') {
      if (previousRun) return
      upsertAgentRun({
        id: runId,
        conversationId,
        triggerMessageId,
        status: 'running',
        createdAt: Date.now(),
        updatedAt: Date.now()
      })
      return
    }
    if (kind === 'thinking_delta' && assistantMessageId) {
      const delta = String(data.delta ?? '')
      if (delta) endReplyWait(conversationId, assistantMessageId)
      appendMessageThinking(conversationId, assistantMessageId, delta)
      return
    }
    if (kind === 'vault_attribution' && assistantMessageId) {
      const assistant = conversationMessage(conversationId, assistantMessageId)
      if (assistant) assistant.vaultAttributions = vaultAttributions(data.items)
      return
    }
    if (kind === 'kernel_plan' && Array.isArray(data.entries)) {
      nativePlans.value[conversationId] = data.entries
        .filter(isPlainRecord)
        .map((step) => ({
          content: String(step.content ?? ''),
          status: String(step.status ?? 'pending')
        }))
        .filter((step) => step.content)
      return
    }
    if (kind === 'kernel_goal' && isPlainRecord(data.goal)) {
      nativeGoals.value[conversationId] = normalizeNativeGoal(data.goal)
      return
    }
    if (kind === 'kernel_usage') {
      if (typeof data.used === 'number' && typeof data.size === 'number') {
        contextUsage.value[conversationId] = { used: data.used, size: data.size }
      }
      return
    }
    if (kind === 'kernel_extension_installed') {
      void extensionsStore.refreshGlobalRegistry(false)
      return
    }
    if (kind === 'kernel_notice' || kind === 'kernel_compacted') {
      contextNotices.value[conversationId] = String(data.message ?? '')
      return
    }
    if (previousRun && !isPendingRun(previousRun.status) && kind !== 'run_status') return
    if (kind === 'tool_call_started' || kind === 'tool_call_done') {
      const run = agentRuns.value[runId]
      if (!run || typeof data.toolCallId !== 'string') return
      endReplyWait(conversationId, assistantMessageId)
      if (kind === 'tool_call_started' && assistantMessageId) finishThinking(assistantMessageId)
      const steps = run.steps ?? []
      const previous = steps.find((item) => item.toolCallId === data.toolCallId)
      const number = (value: unknown): number | undefined =>
        typeof value === 'number' && Number.isFinite(value) ? value : undefined
      const step: KernelStep = {
        ...previous,
        toolCallId: data.toolCallId,
        toolName: String(data.toolName ?? previous?.toolName ?? ''),
        args: isPlainRecord(data.args) ? data.args : (previous?.args ?? {}),
        status:
          kind === 'tool_call_started'
            ? 'running'
            : isPlainRecord(data.result) && data.result.ok === true
              ? 'completed'
              : 'failed'
      }
      for (const key of ['startedAt', 'finishedAt', 'thinkingOffset', 'contentOffset'] as const) {
        const value = number(data[key])
        if (value !== undefined) step[key] = value
      }
      if (typeof data.output === 'string') step.output = data.output
      if (typeof data.exitCode === 'number') step.exitCode = data.exitCode
      if (typeof data.jobId === 'string') step.jobId = data.jobId
      if (typeof data.commandState === 'string') step.commandState = data.commandState
      // 原位更新，保持调用顺序。
      run.steps = previous
        ? steps.map((item) => (item.toolCallId === step.toolCallId ? step : item))
        : [...steps, step]
      return
    }
    if (kind === 'approval_requested' || kind === 'approval_resolved') {
      endReplyWait(conversationId, assistantMessageId)
      if (kind === 'approval_requested' && assistantMessageId) finishThinking(assistantMessageId)
      const approval = normalizeApproval(data, runId)
      approvals.value[approval.id] = approval
      const run = agentRuns.value[runId]
      if (run) run.status = kind === 'approval_requested' ? 'waiting_approval' : 'running'
      if (
        kind === 'approval_resolved' &&
        data.status === 'approved' &&
        approval.tool === 'exit_plan_mode'
      ) {
        void loadToolSettings(conversationId)
      }
      return
    }
    if (kind === 'question_requested' || kind === 'question_resolved') {
      endReplyWait(conversationId, assistantMessageId)
      if (kind === 'question_requested' && assistantMessageId) finishThinking(assistantMessageId)
      const question = normalizeAgentQuestion(data, runId, conversationId)
      if (question) questions.value[question.id] = question
      const run = agentRuns.value[runId]
      if (run) run.status = kind === 'question_requested' ? 'waiting_approval' : 'running'
      return
    }
    if (kind === 'run_status') {
      const run = normalizeAgentRun({ ...data, id: runId, conversationId })
      if (!isPendingRun(run.status)) {
        endReplyWait(conversationId, assistantMessageId)
        if (assistantMessageId) finishThinking(assistantMessageId)
      }
      upsertAgentRun(run)
    }
  }

  function touchConversation(conversationId: string, streaming = false): void {
    const conversation = conversationById.value.get(conversationId)
    const now = Date.now()
    if (conversation && (!streaming || now - conversation.updatedAt >= 1000)) {
      conversation.updatedAt = now
    }
  }

  function conversationMessage(conversationId: string, messageId: string): ChatMessage | undefined {
    const list = messages.value[conversationId]
    const tail = list?.at(-1)
    return tail?.id === messageId ? tail : list?.findLast((item) => item.id === messageId)
  }

  function findMessage(
    messageId: string,
    ownerId?: string
  ): { conversationId: string; message: ChatMessage | null } {
    if (ownerId)
      return { conversationId: ownerId, message: conversationMessage(ownerId, messageId) ?? null }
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

  function setLocalDivider(conversationId: string, messageId: string, present: boolean): void {
    if (!conversationById.value.has(conversationId)) return
    const current = contextDividers.value[conversationId] ?? []
    if (current.includes(messageId) === present) return
    contextDividers.value[conversationId] = present
      ? [...current, messageId]
      : current.filter((id) => id !== messageId)
  }

  function setContextDivider(conversationId: string, messageId: string, present: boolean): void {
    optimisticEdit(
      `${conversationId}:divider:${messageId}`,
      () => contextDividers.value[conversationId]?.includes(messageId) === present,
      () => setLocalDivider(conversationId, messageId, present),
      () => setLocalDivider(conversationId, messageId, !present),
      () =>
        queueMessageMutation(
          conversationId,
          () =>
            present
              ? createContextDividerRemote(conversationId, messageId)
              : deleteContextDividerRemote(conversationId, messageId),
          '保存上下文分隔线失败'
        )
    )
  }

  function saveMessage(conversationId: string, message: ChatMessage): Promise<boolean> {
    return queueMessageMutation(
      conversationId,
      async () => {
        await createMessageRemote(conversationId, message)
        pendingAssistantReplies.delete(toRaw(message))
      },
      message.role === 'assistant' ? '保存助手回复失败' : '保存消息失败'
    )
  }

  function queueMessageMutation(
    conversationId: string,
    task: () => Promise<unknown>,
    fallback: string
  ): Promise<boolean> {
    if (conversationId === activeConversationId.value) messageRevision++
    const writing = queueChatHistoryMutation(conversationId, task, fallback)
    messageWrites.set(conversationId, writing)
    void writing.then(() => {
      if (messageWrites.get(conversationId) === writing) messageWrites.delete(conversationId)
    })
    return writing
  }

  function queueChatHistoryMutation(
    conversationId: string,
    task: () => Promise<unknown>,
    fallback: string
  ): Promise<boolean> {
    const writing = chatHistoryMutationQueue.then(async () => {
      if (disposed || !conversationById.value.has(conversationId)) return false
      try {
        await task()
        if (writeErrors.get(conversationId)?.operation === fallback)
          writeErrors.delete(conversationId)
        return true
      } catch (error) {
        if (conversationById.value.has(conversationId)) {
          writeErrors.set(conversationId, {
            operation: fallback,
            message: getReadableErrorMessage(error, fallback)
          })
        }
        return false
      }
    })
    chatHistoryMutationQueue = writing
    return writing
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
    payload: Partial<Pick<Conversation, 'title' | 'updatedAt' | 'contextLength' | 'folderId'>>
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

  async function deleteConversationRemote(conversationId: string): Promise<void> {
    await requestJson<{ ok: boolean }>(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}`,
      {
        method: 'DELETE'
      },
      '删除会话失败'
    )
  }

  async function putWorkspaceRemote(
    conversationId: string,
    bindingMode: 'explicit' | 'project',
    workspacePath?: string
  ): Promise<WorkspaceOut> {
    return requestJson<WorkspaceOut>(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/workspace`,
      {
        method: 'PUT',
        headers: jsonHeaders(),
        body: JSON.stringify({
          bindingMode,
          workspacePath,
          workspacePlatform: getWorkspacePlatform()
        })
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
      '切换权限模式失败'
    )
  }

  async function createFolderRemote(
    name: string,
    workspacePath?: string
  ): Promise<ConversationFolder> {
    return requestJson<ConversationFolder>(
      '/api/v1/conversation-folders',
      {
        method: 'POST',
        headers: jsonHeaders(),
        body: JSON.stringify({ name, workspacePath })
      },
      '创建项目失败'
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
    original: ComposerDraft,
    includeTools: boolean
  ): Promise<{ files: TextFileAttachment[]; revision: number } | null> {
    const owner = captureRuntimeOwner()
    const current = composerDrafts.get(owner.conversationId)
    const entries = [...current.snapshots, ...(includeTools ? current.tools : [])]
    let revision = composerDrafts.version(owner.conversationId)
    const unchanged = (): boolean =>
      ownsRuntime(owner) && composerDrafts.version(owner.conversationId) === revision
    const controller = new AbortController()
    attachmentPreparation.value = controller
    try {
      const materials = composerTextMaterials(includeTools ? original : { ...original, tools: [] })
      const native = await historyAttachments(original.attachments, controller.signal)
      const files: TextFileAttachment[] = native.map((file, index) => ({
        ...file,
        id: original.attachments[index].id
      }))
      for (const [index, material] of materials.entries()) {
        if (!unchanged()) return null
        const { name, content, mimeType, size, entry } = material
        if (!isUuid(entry.attachmentId)) {
          const id = await uploadTextMaterial(
            { name, content, mimeType, size },
            owner.conversationId,
            controller.signal
          )
          if (!unchanged()) return null
          entry.attachmentId = id
          entries[index].attachmentId = id
          revision = composerDrafts.version(owner.conversationId)
        }
        files.push({ id: entry.attachmentId, name, size, content })
      }
      return unchanged() ? { files, revision } : null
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
      mode: conversation.mode === 'chat' ? 'chat' : 'agent',
      parentId: typeof conversation.parentId === 'string' ? conversation.parentId : undefined,
      depth: typeof conversation.depth === 'number' ? conversation.depth : undefined,
      readOnly: conversation.readOnly === true || undefined,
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
      ragEnabled: typeof conversation.ragEnabled === 'boolean' ? conversation.ragEnabled : undefined
    }
  }

  function normalizeWorkspace(workspace: WorkspaceOut): WorkspaceOut {
    return {
      workspaceId: typeof workspace.workspaceId === 'string' ? workspace.workspaceId : null,
      workspaceName: typeof workspace.workspaceName === 'string' ? workspace.workspaceName : null,
      workspacePath: typeof workspace.workspacePath === 'string' ? workspace.workspacePath : null,
      workspacePlatform:
        typeof workspace.workspacePlatform === 'string' ? workspace.workspacePlatform : null,
      folderId: workspace.folderId || null,
      bindingMode: workspace.bindingMode ?? (workspace.workspacePath ? 'explicit' : 'isolated'),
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

  function applyWorkspace(conversationId: string, workspace: WorkspaceOut): void {
    const next = normalizeWorkspace(workspace)
    updateConversationWorkspace(conversationId, next)
    workspaces.value[conversationId] = next
    const folder = folders.value.find(
      (item) => item.workspaceId && item.workspaceId === next.workspaceId
    )
    if (folder && folder.workspacePath === next.workspacePath) {
      folder.accessStatus = next.accessStatus
      folder.missing = next.missing
    }
  }

  function updateConversationWorkspace(
    conversationId: string,
    workspace: Pick<Conversation, 'workspaceId' | 'workspacePath' | 'workspacePlatform'>
  ): void {
    const conversation = conversations.value.find((item) => item.id === conversationId)
    if (!conversation) return
    if ((conversation.workspacePath ?? null) !== (workspace.workspacePath ?? null)) {
      composerDrafts.get(conversationId).references = []
    }
    conversation.workspaceId = workspace.workspaceId || null
    conversation.workspacePath = workspace.workspacePath ?? null
    conversation.workspacePlatform = workspace.workspacePlatform ?? conversation.workspacePlatform
  }

  function normalizeToolSettings(settings: ToolSettingsOut): ToolSettingsOut {
    return {
      toolApprovalMode: normalizeToolApprovalMode(settings.toolApprovalMode)
    }
  }

  function normalizeToolApprovalMode(value: unknown): ToolApprovalMode {
    return value === 'plan' ? 'plan' : 'auto'
  }

  function normalizeWorkspaceAccessStatus(value: unknown): WorkspaceAccessStatus {
    return value === 'ok' || value === 'missing' || value === 'denied' || value === 'partial'
      ? value
      : 'unknown'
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
      allowAlways: source.allowAlways === true,
      provider:
        source.provider === 'mcp' || String(source.toolName).startsWith('mcp__')
          ? 'mcp'
          : 'builtin',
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
    return {
      decision: decision === 'deny' ? 'denied' : 'approved',
      decisionScope: decision === 'allow_conversation' ? 'conversation' : 'once'
    }
  }

  function normalizeAgentRun(data: unknown): AgentRun {
    const source = isPlainRecord(data) ? data : {}
    return {
      id: String(source.id ?? source.runId ?? ''),
      conversationId: String(source.conversationId ?? ''),
      status: normalizeAgentRunStatus(String(source.status ?? '')),
      createdAt: numberOrUndefined(source.createdAt),
      updatedAt: numberOrUndefined(source.updatedAt),
      finishedAt: numberOrUndefined(source.finishedAt),
      triggerMessageId:
        typeof source.triggerMessageId === 'string' ? source.triggerMessageId : undefined,
      goal: isPlainRecord(source.goal) ? normalizeNativeGoal(source.goal) : undefined,
      steps: Array.isArray(source.steps) ? (source.steps as KernelStep[]) : undefined,
      commandJobs: Array.isArray(source.commandJobs)
        ? (source.commandJobs as CommandJob[])
        : undefined,
      approvals: Array.isArray(source.approvals) ? source.approvals : undefined,
      questions: Array.isArray(source.questions) ? source.questions : undefined
    }
  }

  function normalizeNativeGoal(data: Record<string, unknown>): KernelGoal {
    return {
      objective: String(data.objective ?? ''),
      status: String(data.status ?? 'idle'),
      continuations: typeof data.continuations === 'number' ? data.continuations : undefined,
      stopCause: typeof data.stopCause === 'string' ? data.stopCause : undefined
    }
  }

  function upsertAgentRun(run: AgentRun): void {
    const previous = agentRuns.value[run.id]
    if (previous) {
      if (previous.conversationId !== run.conversationId) return
      const finishing = isPendingRun(previous.status) && !isPendingRun(run.status)
      if (!isPendingRun(previous.status) && isPendingRun(run.status)) return
      if (!finishing && (run.updatedAt ?? 0) < (previous.updatedAt ?? 0)) return
    }
    agentRuns.value[run.id] = { ...previous, ...run }
    for (const approval of run.approvals ?? []) {
      const normalized = normalizeApproval(approval, run.id)
      approvals.value[normalized.id] = normalized
    }
    for (const entry of run.questions ?? []) {
      const question = normalizeAgentQuestion(entry, run.id, run.conversationId)
      if (question) questions.value[question.id] = question
    }
    if (run.goal) {
      const latest = Object.values(agentRuns.value)
        .filter((entry) => entry.conversationId === run.conversationId && entry.goal)
        .sort((a, b) => (b.updatedAt ?? 0) - (a.updatedAt ?? 0))[0]
      if (latest?.id === run.id) nativeGoals.value[run.conversationId] = run.goal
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
      'paused',
      'completed',
      'failed',
      'cancelled',
      'interrupted'
    ].includes(String(status))
      ? (status as AgentRunStatus)
      : 'failed'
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
      missing: folder.missing === true || folder.accessStatus === 'missing',
      accessStatus: normalizeWorkspaceAccessStatus(folder.accessStatus)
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
    const sources = vaultAttributions(message.vaultAttributions)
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
      ...(ragCitations.length ? { ragCitations } : {}),
      ...(sources.length ? { vaultAttributions: sources } : {})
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
      if ([502, 503].includes(error.status) || (error.status === 404 && !error.code))
        return 'Agent 执行集成未就绪，请在服务恢复后刷新状态。'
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
    const cycle = servicesStore.readyCycle
    const ownsRun = (): boolean =>
      !disposed &&
      cycle === servicesStore.readyCycle &&
      agentRuns.value[runId]?.conversationId === owner.conversationId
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
      if (!ownsRun() || result.id !== runId || result.conversationId !== owner.conversationId)
        return
      upsertAgentRun(normalizeAgentRun(result))
      if (activeConversationId.value !== owner.conversationId) return
      if (!result.finishedAt) void refreshAgentRun(runId)
      if (runListRequest) await runListRequest
      if (ownsRun() && activeConversationId.value === owner.conversationId) await loadAgentRuns()
    } catch (error) {
      if (ownsRun())
        runtimeErrors.set(
          owner.conversationId,
          getReadableErrorMessage(error, '取消尚未确认，请刷新运行状态。')
        )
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
    activeConversationId,
    activePersistedConversationId,
    draft,
    selectedContextFile,
    selectedContextFiles,
    pendingWorkspaceReferences,
    isSelectingContextFile,
    isPreparingAttachments,
    contextFileError,
    isGenerating,
    activeWaitingReplyId,
    thoughtTimings,
    isStopRequested,
    streamingConversationIds,
    replyOutcomes,
    latestAgentRunsByConversation,
    loadLatestSidebarRun,
    generationStartedAt,
    generatedTokenCount,
    isLoadingChatHistory,
    isBranchingConversation,
    chatHistoryError,
    workspaceError,
    toolSettingsError,
    runtimeError,
    isSelectingWorkspace,
    isChangingFolderWorkspace,
    isCheckingWorkspaceAccess,
    isSavingToolSettings,
    activeConversation,
    activeConversationArchived,
    visibleConversationId,
    activeMessages,
    activeAgentRuns,
    cancellingRuns,
    hasPendingAgentRun,
    isLoadingAgentRuns,
    agentRunsError,
    activeContextLength,
    activeContextDividers,
    contextDividerSet,
    canClearContext,
    activeWorkspace,
    activeToolApprovalMode,
    activeRagEnabled,
    activeApprovals,
    activeQuestion,
    answeringQuestions,
    createConversation,
    createConversationInMode,
    restoreModeConversation,
    selectConversation,
    renameConversation,
    deleteConversation,
    addMessage,
    appendMessageContent,
    replaceMessageContent,
    deleteMessage,
    loadChatHistory,
    branchConversationFromMessage,
    createFolder,
    importWorkspaceFolder,
    changeFolderWorkspace,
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
    streamAssistantReply,
    uploadComposerImage,
    resumeGoal,
    pauseGoal,
    steerRun,
    nativeGoal,
    nativePlan,
    nativeContextNotice,
    nativeContextUsage,
    isCompacting,
    requestManualContextCompression,
    sendDraftOnce,
    selectContextFile,
    removeContextFile,
    addWorkspaceReference,
    removeWorkspaceReference,
    retryLastAssistantMessage,
    resendEditedUserMessage,
    stopGeneration,
    resolveApproval,
    answerQuestion,
    cancelAgentRun,
    readCommandJobs,
    stopCommand,
    loadAgentRuns,
    refreshAgentRun,
    setDraft,
    initializeChat
  }
})
