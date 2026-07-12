import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { useSettingsStore } from './settings'

export type MessageRole = 'system' | 'user' | 'assistant'

export interface TextFileAttachment {
  name: string
  size: number
  content: string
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
}

export interface ChatPersistenceData {
  conversations: Conversation[]
  messages: Record<string, ChatMessage[]>
  activeConversationId: string
}

const defaultConversationTitle = '新的会话'
const autoTitleCandidates = new Set(['New Chat', '新的会话', 'Uikana Demo', 'Untitled Chat'])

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

export const useChatStore = defineStore('chat', () => {
  // 左侧会话栏展示的所有聊天会话。
  const conversations = ref<Conversation[]>([])

  // 按会话 ID 分组保存的消息记录。
  const messages = ref<Record<string, ChatMessage[]>>({})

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

  // 标记聊天记录是否正在从本地读取。
  const isLoadingChatHistory = ref(false)

  // 保存聊天持久化读写错误，方便后续在 UI 上提示。
  const chatHistoryError = ref('')

  // 串行化本地保存，避免连续写入时旧数据后完成并覆盖新数据。
  let chatHistorySaveQueue: Promise<void> = Promise.resolve()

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
  function createConversation(title = defaultConversationTitle): void {
    const now = Date.now()
    const conversation: Conversation = {
      id: createId('conv'),
      title,
      createdAt: now,
      updatedAt: now
    }

    conversations.value.unshift(conversation)
    messages.value[conversation.id] = [createWelcomeMessage()]
    activeConversationId.value = conversation.id
    persistChatHistory()
  }

  // 切换聊天面板到一个已经存在的会话。
  function selectConversation(conversationId: string): void {
    activeConversationId.value = conversationId
    persistChatHistory()
  }

  // 重命名会话标题；如果标题为空，则使用默认标题。
  function renameConversation(conversationId: string, title: string): void {
    const conversation = conversations.value.find((item) => item.id === conversationId)

    if (!conversation) {
      return
    }

    conversation.title = title.trim() || 'Untitled Chat'
    conversation.updatedAt = Date.now()
    persistChatHistory()
  }

  // 删除一个会话，并在必要时切换到下一个可用会话。
  function deleteConversation(conversationId: string): void {
    conversations.value = conversations.value.filter(
      (conversation) => conversation.id !== conversationId
    )
    delete messages.value[conversationId]

    if (activeConversationId.value === conversationId) {
      activeConversationId.value = conversations.value[0]?.id ?? ''
    }

    if (conversations.value.length === 0) {
      createConversation()
      return
    }

    persistChatHistory()
  }

  // 向当前会话添加一条用户、助手或系统消息，并返回这条消息，方便后续继续更新。
  function addMessage(
    role: MessageRole,
    content: string,
    attachments?: TextFileAttachment[]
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
      ...(attachments?.length
        ? {
            attachments: attachments.map((attachment) => ({ ...attachment }))
          }
        : {})
    }

    messages.value[conversationId] = [...(messages.value[conversationId] ?? []), message]

    const conversation = conversations.value.find((item) => item.id === conversationId)

    if (conversation) {
      conversation.updatedAt = Date.now()
    }

    persistChatHistory()

    return message
  }

  // 追加更新某条消息内容；流式输出时每收到一段 delta 就调用一次。
  function appendMessageContent(messageId: string, delta: string): void {
    const conversationId = activeConversationId.value
    const message = messages.value[conversationId]?.find((item) => item.id === messageId)

    if (!message) {
      return
    }

    message.content += delta

    const conversation = conversations.value.find((item) => item.id === conversationId)

    if (conversation) {
      conversation.updatedAt = Date.now()
    }
  }

  // 直接替换某条消息内容；常用于把空回复替换为错误提示。
  function replaceMessageContent(messageId: string, content: string): void {
    const conversationId = activeConversationId.value
    const message = messages.value[conversationId]?.find((item) => item.id === messageId)

    if (!message) {
      return
    }

    message.content = content
    persistChatHistory()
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

    const conversation = conversations.value.find((item) => item.id === conversationId)

    if (conversation) {
      conversation.updatedAt = Date.now()
    }

    persistChatHistory()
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
  }

  // 把当前聊天状态整理成普通对象，避免把 Vue 响应式对象直接传给 IPC。
  function createPersistenceData(): ChatPersistenceData {
    const plainMessages = Object.fromEntries(
      Object.entries(messages.value).map(([conversationId, conversationMessages]) => [
        conversationId,
        conversationMessages.map((message) => ({
          id: message.id,
          role: message.role,
          content: message.content,
          createdAt: message.createdAt,
          ...(message.attachments?.length
            ? {
                attachments: message.attachments.map((attachment) => ({ ...attachment }))
              }
            : {})
        }))
      ])
    )

    return {
      conversations: conversations.value.map((conversation) => ({
        id: conversation.id,
        title: conversation.title,
        createdAt: conversation.createdAt,
        updatedAt: conversation.updatedAt
      })),
      messages: plainMessages,
      activeConversationId: activeConversationId.value
    }
  }

  // 从 Electron 本地文件读取聊天记录。
  async function loadChatHistory(): Promise<void> {
    isLoadingChatHistory.value = true
    chatHistoryError.value = ''

    try {
      const chatData = await window.api.chat.load()

      conversations.value = chatData.conversations
      messages.value = chatData.messages
      activeConversationId.value = chatData.activeConversationId

      if (
        !conversations.value.some((conversation) => conversation.id === activeConversationId.value)
      ) {
        activeConversationId.value = conversations.value[0]?.id ?? ''
      }
    } catch (error) {
      chatHistoryError.value = error instanceof Error ? error.message : '读取聊天记录失败'
    } finally {
      isLoadingChatHistory.value = false
    }
  }

  // 保存聊天记录到 Electron 本地文件。
  function persistChatHistory(): void {
    const chatData = createPersistenceData()

    chatHistorySaveQueue = chatHistorySaveQueue
      .catch(() => {})
      .then(async () => {
        await window.api.chat.save(chatData)
      })
      .catch((error) => {
        chatHistoryError.value = error instanceof Error ? error.message : '保存聊天记录失败'
      })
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
    window.api.llm.abortChatStream().catch(() => {})
  }

  // 打开系统文件选择器，并把校验后的文本快照放入当前输入框。
  async function selectContextFile(): Promise<void> {
    if (isSelectingContextFile.value || isGenerating.value) {
      return
    }

    isSelectingContextFile.value = true
    contextFileError.value = ''

    try {
      const file = await window.api.fileContext.selectTextFile()

      if (file) {
        selectedContextFile.value = file
      }
    } catch (error) {
      contextFileError.value = getReadableErrorMessage(error, '读取文件失败')
    } finally {
      isSelectingContextFile.value = false
    }
  }

  // 从下一条待发送消息中移除文件，不会删除磁盘上的原文件。
  function removeContextFile(): void {
    selectedContextFile.value = null
    contextFileError.value = ''
  }

  // 给模型请求追加文件快照；界面中的用户消息正文仍保持原样。
  function createRequestMessageContent(message: ChatMessage): string {
    if (message.role !== 'user' || !message.attachments?.length) {
      return message.content
    }

    const fileContexts = message.attachments.map((attachment) => {
      return [
        `--- BEGIN LOCAL FILE: ${attachment.name} ---`,
        attachment.content,
        `--- END LOCAL FILE: ${attachment.name} ---`
      ].join('\n')
    })

    return [
      message.content,
      '',
      '以下内容来自用户主动添加的本地文件快照，请基于它回答问题：',
      ...fileContexts
    ].join('\n')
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
      role: message.role,
      content: createRequestMessageContent(message)
    }))
    const assistantMessage = addMessage('assistant', '')

    try {
      await window.api.llm.chatStream(
        {
          apiKey: settingsStore.settings.apiKey,
          baseUrl: settingsStore.settings.baseUrl,
          model: settingsStore.settings.model,
          temperature: settingsStore.settings.temperature,
          messages: requestMessages
        },
        {
          onDelta: (delta) => {
            appendMessageContent(assistantMessage.id, delta)
          }
        }
      )

      if (!assistantMessage.content.trim()) {
        replaceMessageContent(
          assistantMessage.id,
          isStopRequested.value ? '已停止生成。' : '模型没有返回内容。'
        )
      }

      persistChatHistory()
    } catch (error) {
      if (!isStopRequested.value) {
        const message = error instanceof Error ? error.message : '模型调用失败'
        replaceMessageContent(assistantMessage.id, `模型调用失败：${message}`)
      } else if (!assistantMessage.content.trim()) {
        replaceMessageContent(assistantMessage.id, '已停止生成。')
      }
    } finally {
      isGenerating.value = false
      generationStartedAt.value = null
      isStopRequested.value = false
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

    const conversation = conversations.value.find((item) => item.id === conversationId)

    if (conversation) {
      conversation.updatedAt = Date.now()
    }

    persistChatHistory()
    await generateAssistantReply()
  }

  // 编辑已发送的用户消息后重发：从该用户消息开始截断，再用新内容继续生成。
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

    const targetAttachments = conversationMessages[targetMessageIndex]?.attachments

    messages.value[conversationId] = conversationMessages.slice(0, targetMessageIndex)

    const conversation = conversations.value.find((item) => item.id === conversationId)

    if (conversation) {
      conversation.updatedAt = Date.now()
    }

    addMessage('user', normalizedContent, targetAttachments)
    await generateAssistantReply()
  }

  // 发送当前输入框草稿，并使用非流式 API 生成助手回复；保留作调试备用。
  async function sendDraftOnce(): Promise<void> {
    const content = draft.value.trim()
    const contextFile = selectedContextFile.value

    if ((!content && !contextFile) || isGenerating.value) {
      return
    }

    const settingsStore = useSettingsStore()

    const messageContent = content || `请阅读并总结文件“${contextFile?.name}”。`

    renameActiveConversationFromFirstMessage(messageContent)
    addMessage('user', messageContent, contextFile ? [contextFile] : undefined)
    draft.value = ''
    selectedContextFile.value = null
    contextFileError.value = ''

    if (!settingsStore.isModelReady) {
      addMessage('assistant', '请先在 Settings 中填写 API Key、Base URL 和模型名称。')
      return
    }

    isGenerating.value = true
    generationStartedAt.value = Date.now()

    try {
      const response = await window.api.llm.chat({
        apiKey: settingsStore.settings.apiKey,
        baseUrl: settingsStore.settings.baseUrl,
        model: settingsStore.settings.model,
        temperature: settingsStore.settings.temperature,
        messages: activeMessages.value.map((message) => ({
          role: message.role,
          content: createRequestMessageContent(message)
        }))
      })

      addMessage('assistant', response.content)
    } catch (error) {
      const message = error instanceof Error ? error.message : '模型调用失败'
      addMessage('assistant', message)
    } finally {
      isGenerating.value = false
      generationStartedAt.value = null
    }
  }

  // 从输入框组件更新草稿内容。
  function setDraft(value: string): void {
    draft.value = value
  }

  // 去掉 Electron IPC 包装前缀，让界面只显示有用的错误原因。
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
    chatHistoryError,
    activeConversation,
    activeMessages,
    createConversation,
    selectConversation,
    renameConversation,
    deleteConversation,
    addMessage,
    appendMessageContent,
    replaceMessageContent,
    deleteMessage,
    loadChatHistory,
    persistChatHistory,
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
