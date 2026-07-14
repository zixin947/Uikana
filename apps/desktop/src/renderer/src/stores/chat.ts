import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { useSettingsStore } from './settings'

export type MessageRole = 'system' | 'user' | 'assistant'
export type ContextLength = 0 | 5 | 10 | 15 | 20 | 'infinite'

export interface TextFileAttachment {
  id?: string
  name: string
  size: number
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
  createdAt: number
  attachments?: TextFileAttachment[]
}

export interface Conversation {
  id: string
  title: string
  createdAt: number
  updatedAt: number
  contextLength: ContextLength
  folderId: string | null
}

export interface ConversationFolder {
  id: string
  name: string
  createdAt: number
  updatedAt: number
}

type SseEventType = 'message' | 'delta' | 'done' | 'error' | 'abort'

interface ChatStreamPayload {
  event: SseEventType
  data: unknown
}

interface ChatStreamErrorPayload {
  message?: string
}

interface ConversationsOut {
  conversations: Conversation[]
  folders?: ConversationFolder[]
  activeConversationId: string | null
}

interface MessagesOut {
  messages: ChatMessage[]
  contextDividers?: string[]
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
  createdAt: number
  attachments?: TextFileAttachment[]
}

interface ApiErrorPayload {
  message?: string
  detail?: unknown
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

// 创建每个新会话里默认显示的第一条助手欢迎消息。
function createWelcomeMessage(): ChatMessage {
  return {
    id: createId('msg'),
    role: 'assistant',
    content: '你好，我是 Uikana。第一版我会先完成聊天、会话保存和文件上下文问答。',
    createdAt: Date.now()
  }
}

function cloneAttachments(attachments?: TextFileAttachment[]): TextFileAttachment[] | undefined {
  if (!attachments?.length) {
    return undefined
  }

  return attachments.map((attachment) => ({
    ...(attachment.id ? { id: attachment.id } : {}),
    name: attachment.name,
    size: attachment.size
  }))
}

function cloneMessage(message: ChatMessage): ChatMessage {
  return {
    id: message.id,
    role: message.role,
    content: message.content,
    createdAt: message.createdAt,
    ...(message.attachments?.length ? { attachments: cloneAttachments(message.attachments) } : {})
  }
}

export const useChatStore = defineStore('chat', () => {
  // 单层会话文件夹列表，排序由侧栏按文件夹与子会话活动时间计算。
  const folders = ref<ConversationFolder[]>([])

  // 左侧会话栏展示的所有聊天会话。
  const conversations = ref<Conversation[]>([])

  // 按会话 ID 分组保存的消息记录。
  const messages = ref<Record<string, ChatMessage[]>>({})

  // 按会话 ID 保存上下文清除分隔线所在的消息 ID。
  const contextDividers = ref<Record<string, string[]>>({})

  // 当前正在聊天面板中展示的会话 ID。
  const activeConversationId = ref<string>('')

  // 用户当前在输入框里输入的草稿内容。
  const draft = ref('')

  // 用户准备随下一条消息发送的本地文本文件快照。
  const selectedContextFile = ref<TextFileAttachment | null>(null)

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

  // 保存聊天持久化读写错误，方便在 UI 上提示。
  const chatHistoryError = ref('')

  // 串行化远端写入，避免连续操作时旧请求后完成并覆盖新状态。
  let chatHistoryMutationQueue: Promise<void> = Promise.resolve()

  // 当前流式请求的控制器，用于用户主动停止或组件触发取消。
  let activeChatStreamController: AbortController | null = null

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

  const activeContextLength = computed<ContextLength>(() => {
    return activeConversation.value?.contextLength ?? defaultContextLength
  })

  const activeContextDividers = computed(() => {
    return activeConversationId.value
      ? (contextDividers.value[activeConversationId.value] ?? [])
      : []
  })

  const contextDividerSet = computed(() => new Set(activeContextDividers.value))

  const canClearContext = computed(() => activeMessages.value.length > 0 && !isGenerating.value)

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
    const welcomeMessage = createWelcomeMessage()

    conversations.value.unshift(conversation)
    messages.value[conversation.id] = [welcomeMessage]
    contextDividers.value[conversation.id] = []
    activeConversationId.value = conversation.id

    queueChatHistoryMutation(async () => {
      await createConversationRemote(conversation)
      await createMessageRemote(conversation.id, welcomeMessage)
      await saveDesktopStateRemote(conversation.id)
    }, '创建会话失败')
  }

  // 切换聊天面板到一个已经存在的会话。
  function selectConversation(conversationId: string): void {
    activeConversationId.value = conversationId
    queueChatHistoryMutation(async () => {
      await saveDesktopStateRemote(conversationId)
    }, '保存当前会话失败')
    void loadMessagesForConversation(conversationId)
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
  function deleteConversation(conversationId: string): void {
    conversations.value = conversations.value.filter(
      (conversation) => conversation.id !== conversationId
    )
    delete messages.value[conversationId]
    delete contextDividers.value[conversationId]

    if (activeConversationId.value === conversationId) {
      activeConversationId.value = conversations.value[0]?.id ?? ''
    }

    queueChatHistoryMutation(async () => {
      await deleteConversationRemote(conversationId)
      await saveDesktopStateRemote(activeConversationId.value || null)
    }, '删除会话失败')

    if (conversations.value.length === 0) {
      createConversation()
      return
    }

    if (activeConversationId.value) {
      void loadMessagesForConversation(activeConversationId.value)
    }
  }

  // 向当前会话添加一条用户、助手或系统消息，并返回这条消息，方便后续继续更新。
  function addMessage(
    role: MessageRole,
    content: string,
    attachments?: TextFileAttachment[],
    options: { persist?: boolean } = {}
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
      ...(attachments?.length ? { attachments: cloneAttachments(attachments) } : {})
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
    if (isGenerating.value) {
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
    isLoadingChatHistory.value = true
    chatHistoryError.value = ''

    try {
      const data = await requestJson<ConversationsOut>(
        '/api/v1/conversations',
        undefined,
        '读取聊天记录失败'
      )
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

      if (activeConversationId.value) {
        await loadMessagesForConversation(activeConversationId.value, true)
      }
    } catch (error) {
      chatHistoryError.value = getReadableErrorMessage(error, '读取聊天记录失败')
    } finally {
      isLoadingChatHistory.value = false
    }
  }

  async function loadMessagesForConversation(conversationId: string, force = false): Promise<void> {
    if (!conversationId || (!force && messages.value[conversationId]?.length)) {
      return
    }

    try {
      const data = await requestJson<MessagesOut>(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/messages`,
        undefined,
        '读取会话消息失败'
      )
      messages.value[conversationId] = data.messages.map(normalizeMessage)
      contextDividers.value[conversationId] = [...new Set(data.contextDividers ?? [])]
    } catch (error) {
      chatHistoryError.value = getReadableErrorMessage(error, '读取会话消息失败')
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
    activeChatStreamController?.abort()
  }

  // 打开系统文件选择器，并把文件元数据上传到业务 API 获取附件引用。
  async function selectContextFile(): Promise<void> {
    if (isSelectingContextFile.value || isGenerating.value) {
      return
    }

    isSelectingContextFile.value = true
    contextFileError.value = ''

    try {
      const file = await window.api.fileContext.selectTextFile()

      if (file) {
        selectedContextFile.value = await uploadAttachment(file)
      }
    } catch (error) {
      contextFileError.value = getReadableErrorMessage(error, '上传上下文文件失败')
    } finally {
      isSelectingContextFile.value = false
    }
  }

  // 从下一条待发送消息中移除文件，不会删除磁盘上的原文件。
  function removeContextFile(): void {
    selectedContextFile.value = null
    contextFileError.value = ''
  }

  // 模型上下文文件正文由业务 API 根据 attachmentIds 读取，前端不再拼接正文。
  function createRequestMessageContent(message: ChatMessage): string {
    return message.content
  }

  // 根据当前上下文生成助手回复；发送新消息和重新生成都会复用这里。
  async function generateAssistantReply(): Promise<void> {
    if (isGenerating.value) {
      return
    }

    const settingsStore = useSettingsStore()

    if (!settingsStore.isModelReady) {
      addMessage('assistant', '请先在 Settings 中填写 API Key、Base URL 和模型名称。')
      return
    }

    isGenerating.value = true
    generationStartedAt.value = Date.now()
    isStopRequested.value = false

    const requestMessages = activeMessages.value.map((message) => ({
      id: message.id,
      role: message.role,
      content: createRequestMessageContent(message)
    }))
    const attachmentIds = collectAttachmentIds(activeMessages.value)
    const conversationId = activeConversationId.value
    const assistantMessage = addMessage('assistant', '', undefined, { persist: false })
    const streamController = new AbortController()
    activeChatStreamController = streamController

    try {
      await streamAssistantReply(
        {
          conversationId,
          messages: requestMessages,
          ...(attachmentIds.length ? { attachmentIds } : {})
        },
        streamController.signal,
        (delta) => {
          appendMessageContent(assistantMessage.id, delta)
        }
      )

      if (!assistantMessage.content.trim()) {
        replaceMessageContent(
          assistantMessage.id,
          isStopRequested.value ? '已停止生成。' : '模型没有返回内容。',
          { persist: false }
        )
      }
    } catch (error) {
      if (!isStopRequested.value) {
        const message = error instanceof Error ? error.message : '模型调用失败'
        replaceMessageContent(assistantMessage.id, `模型调用失败：${message}`, { persist: false })
      } else if (!assistantMessage.content.trim()) {
        replaceMessageContent(assistantMessage.id, '已停止生成。', { persist: false })
      }
    } finally {
      if (
        conversationId &&
        messages.value[conversationId]?.some((item) => item.id === assistantMessage.id)
      ) {
        queueChatHistoryMutation(async () => {
          await createMessageRemote(conversationId, assistantMessage)
        }, '保存助手回复失败')
      }

      isGenerating.value = false
      generationStartedAt.value = null
      isStopRequested.value = false
      if (activeChatStreamController === streamController) {
        activeChatStreamController = null
      }
    }
  }

  // 发送当前输入框草稿，并调用真实大模型流式生成助手回复。
  async function sendDraft(): Promise<void> {
    const content = draft.value.trim()
    const contextFile = selectedContextFile.value

    if ((!content && !contextFile) || isGenerating.value) {
      return
    }

    const messageContent = content || `请阅读并总结文件“${contextFile?.name}”。`

    renameActiveConversationFromFirstMessage(messageContent)
    addMessage('user', messageContent, contextFile ? [contextFile] : undefined)
    draft.value = ''
    selectedContextFile.value = null
    contextFileError.value = ''

    await generateAssistantReply()
  }

  // 删除最后一条助手回复，并基于剩余上下文重新生成。
  async function retryLastAssistantMessage(): Promise<void> {
    if (isGenerating.value) {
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

    messages.value[conversationId] = conversationMessages.slice(0, latestAssistantIndex)
    touchConversation(conversationId)

    queueChatHistoryMutation(async () => {
      await truncateMessagesRemote(conversationId, latestMessage.id, true)
    }, '截断会话消息失败')
    await generateAssistantReply()
  }

  // 编辑已发送的用户消息后重发：保留该用户消息，截断它之后的上下文。
  async function resendEditedUserMessage(messageId: string, content: string): Promise<void> {
    const normalizedContent = content.trim()

    if (!normalizedContent || isGenerating.value) {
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

    const targetMessage = conversationMessages[targetMessageIndex]
    targetMessage.content = normalizedContent
    messages.value[conversationId] = conversationMessages.slice(0, targetMessageIndex + 1)
    touchConversation(conversationId)

    queueChatHistoryMutation(async () => {
      await updateMessageRemote(conversationId, targetMessage.id, {
        content: targetMessage.content,
        attachments: cloneAttachments(targetMessage.attachments)
      })
      await truncateMessagesRemote(conversationId, targetMessage.id, false)
    }, '保存编辑后的消息失败')
    await generateAssistantReply()
  }

  // 调试备用入口也复用流式业务 API，避免回到旧的 llm IPC。
  async function sendDraftOnce(): Promise<void> {
    await sendDraft()
  }

  // 从输入框组件更新草稿内容。
  function setDraft(value: string): void {
    draft.value = value
  }

  async function streamAssistantReply(
    request: {
      conversationId: string
      messages: { id: string; role: MessageRole; content: string }[]
      attachmentIds?: string[]
    },
    signal: AbortSignal,
    onDelta: (delta: string) => void
  ): Promise<void> {
    const response = await fetch(`${businessApiBaseUrl}/api/v1/chat/stream`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'text/event-stream'
      },
      body: JSON.stringify(request),
      signal
    })

    if (!response.ok || !response.body) {
      throw new Error(await readHttpError(response))
    }

    const reader = response.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''

    try {
      while (true) {
        const { done, value } = await reader.read()

        if (done) {
          break
        }

        buffer += decoder.decode(value, { stream: true })
        buffer = consumeSseBuffer(buffer, onDelta)
      }

      buffer += decoder.decode()
      consumeSseBuffer(buffer, onDelta, true)
    } catch (error) {
      if (signal.aborted) {
        return
      }

      throw error
    } finally {
      reader.releaseLock()
    }
  }

  function consumeSseBuffer(
    buffer: string,
    onDelta: (delta: string) => void,
    flush = false
  ): string {
    let nextBuffer = buffer

    while (true) {
      const boundaryIndex = nextBuffer.indexOf('\n\n')

      if (boundaryIndex < 0) {
        break
      }

      const rawEvent = nextBuffer.slice(0, boundaryIndex)
      nextBuffer = nextBuffer.slice(boundaryIndex + 2)
      handleSseEvent(rawEvent, onDelta)
    }

    if (flush && nextBuffer.trim()) {
      handleSseEvent(nextBuffer, onDelta)
      return ''
    }

    return nextBuffer
  }

  function handleSseEvent(rawEvent: string, onDelta: (delta: string) => void): void {
    const payload = parseSseEvent(rawEvent)

    if (!payload) {
      return
    }

    if (payload.event === 'delta') {
      const delta =
        typeof payload.data === 'object' && payload.data && 'delta' in payload.data
          ? String(payload.data.delta ?? '')
          : ''

      if (delta) {
        onDelta(delta)
      }
      return
    }

    if (payload.event === 'error') {
      const errorPayload = payload.data as ChatStreamErrorPayload
      throw new Error(errorPayload.message || '模型调用失败')
    }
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
    return requestJson<ChatMessage>(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/messages`,
      {
        method: 'POST',
        headers: jsonHeaders(),
        body: JSON.stringify(createMessagePayload(message))
      },
      '保存消息失败'
    )
  }

  async function updateMessageRemote(
    conversationId: string,
    messageId: string,
    payload: { content?: string; attachments?: TextFileAttachment[] }
  ): Promise<ChatMessage> {
    return requestJson<ChatMessage>(
      `/api/v1/conversations/${encodeURIComponent(conversationId)}/messages/${encodeURIComponent(messageId)}`,
      {
        method: 'PATCH',
        headers: jsonHeaders(),
        body: JSON.stringify(payload)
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

  async function uploadAttachment(file: SelectedTextFile): Promise<TextFileAttachment> {
    const attachment = await requestJson<AttachmentOut>(
      '/api/v1/attachments',
      {
        method: 'POST',
        headers: jsonHeaders(),
        body: JSON.stringify({
          path: file.path,
          name: file.name,
          size: file.size
        })
      },
      '上传上下文文件失败'
    )

    return {
      id: attachment.id,
      name: attachment.name,
      size: attachment.size
    }
  }

  function createMessagePayload(message: ChatMessage): MessagePayload {
    return cloneMessage(message)
  }

  function normalizeConversation(conversation: Conversation): Conversation {
    return {
      id: conversation.id,
      title: conversation.title || defaultConversationTitle,
      createdAt: Number(conversation.createdAt) || Date.now(),
      updatedAt: Number(conversation.updatedAt) || Date.now(),
      contextLength: normalizeContextLength(conversation.contextLength),
      folderId: typeof conversation.folderId === 'string' ? conversation.folderId : null
    }
  }

  function normalizeFolder(folder: ConversationFolder): ConversationFolder {
    return {
      id: folder.id,
      name: folder.name || '未命名文件夹',
      createdAt: Number(folder.createdAt) || Date.now(),
      updatedAt: Number(folder.updatedAt) || Date.now()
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
    return {
      id: message.id,
      role: isMessageRole(message.role) ? message.role : 'assistant',
      content: message.content ?? '',
      createdAt: Number(message.createdAt) || Date.now(),
      ...(message.attachments?.length ? { attachments: cloneAttachments(message.attachments) } : {})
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
    fallback: string
  ): Promise<T> {
    let response: Response

    try {
      response = await fetch(`${businessApiBaseUrl}${path}`, init)
    } catch (error) {
      if (error instanceof Error && isNetworkError(error)) {
        throw new Error(
          `${fallback}：无法连接到 Business API，请确认 Python 后端已启动（http://127.0.0.1:8000）。`
        )
      }

      throw error
    }

    if (!response.ok) {
      throw new Error(await readApiError(response, fallback))
    }

    if (response.status === 204) {
      return {} as T
    }

    return (await response.json()) as T
  }

  async function readApiError(response: Response, fallback: string): Promise<string> {
    try {
      const data = (await response.json()) as ApiErrorPayload
      const detail = typeof data.detail === 'string' ? data.detail : ''
      return data.message || detail || `${fallback}：请求失败（${response.status}）。`
    } catch {
      return `${fallback}：请求失败（${response.status}）。`
    }
  }

  async function readHttpError(response: Response): Promise<string> {
    try {
      const data = (await response.json()) as ChatStreamErrorPayload
      return data.message || `模型调用失败：${response.status}`
    } catch {
      return `模型调用失败：${response.status}`
    }
  }

  function isNetworkError(error: Error): boolean {
    return error.name === 'TypeError' && /fetch|network|failed/i.test(error.message)
  }

  // 只把业务 API 或系统胶水返回的有效原因展示给用户。
  function getReadableErrorMessage(error: unknown, fallback: string): string {
    if (!(error instanceof Error)) {
      return fallback
    }

    const remoteErrorMarker = 'Error: '
    const markerIndex = error.message.lastIndexOf(remoteErrorMarker)

    return markerIndex >= 0
      ? error.message.slice(markerIndex + remoteErrorMarker.length)
      : error.message || fallback
  }

  // 确保应用启动时至少有一个可用的 Demo 会话。
  function initializeChat(): void {
    if (conversations.value.length > 0) {
      return
    }

    createConversation()
  }

  return {
    folders,
    conversations,
    messages,
    activeConversationId,
    draft,
    selectedContextFile,
    isSelectingContextFile,
    contextFileError,
    isGenerating,
    generationStartedAt,
    generatedTokenCount,
    isLoadingChatHistory,
    isBranchingConversation,
    chatHistoryError,
    activeConversation,
    activeMessages,
    activeContextLength,
    activeContextDividers,
    contextDividerSet,
    canClearContext,
    createConversation,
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
    renameFolder,
    deleteFolder,
    moveConversation,
    updateContextLength,
    clearContextAfterLatestMessage,
    removeContextDivider,
    sendDraft,
    sendDraftOnce,
    selectContextFile,
    removeContextFile,
    retryLastAssistantMessage,
    resendEditedUserMessage,
    stopGeneration,
    setDraft,
    initializeChat
  }
})
