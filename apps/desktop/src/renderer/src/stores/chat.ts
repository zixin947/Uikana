import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

export type MessageRole = 'system' | 'user' | 'assistant'

export interface ChatMessage {
  id: string
  role: MessageRole
  content: string
  createdAt: number
}

export interface Conversation {
  id: string
  title: string
  createdAt: number
  updatedAt: number
}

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

  // 标记助手当前是否正在生成回复。
  const isGenerating = ref(false)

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

  // 创建一个新会话，并立即切换到这个新会话。
  function createConversation(title = 'New Chat'): void {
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
  }

  // 切换聊天面板到一个已经存在的会话。
  function selectConversation(conversationId: string): void {
    activeConversationId.value = conversationId
  }

  // 重命名会话标题；如果标题为空，则使用默认标题。
  function renameConversation(conversationId: string, title: string): void {
    const conversation = conversations.value.find((item) => item.id === conversationId)

    if (!conversation) {
      return
    }

    conversation.title = title.trim() || 'Untitled Chat'
    conversation.updatedAt = Date.now()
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
  }

  // 向当前会话添加一条用户、助手或系统消息。
  function addMessage(role: MessageRole, content: string): void {
    if (!activeConversationId.value) {
      createConversation()
    }

    const conversationId = activeConversationId.value
    const message: ChatMessage = {
      id: createId('msg'),
      role,
      content,
      createdAt: Date.now()
    }

    messages.value[conversationId] = [...(messages.value[conversationId] ?? []), message]

    const conversation = conversations.value.find((item) => item.id === conversationId)

    if (conversation) {
      conversation.updatedAt = Date.now()
    }
  }

  // 发送当前输入框草稿，并追加一条临时模拟助手回复。
  function sendDraft(): void {
    const content = draft.value.trim()

    if (!content || isGenerating.value) {
      return
    }

    addMessage('user', content)
    draft.value = ''

    addMessage('assistant', '这里先显示一条模拟回复。下一阶段我们再接入真实的大模型流式输出。')
  }

  // 从输入框组件更新草稿内容。
  function setDraft(value: string): void {
    draft.value = value
  }

  // 确保应用启动时至少有一个可用的 Demo 会话。
  function initializeChat(): void {
    if (conversations.value.length > 0) {
      return
    }

    createConversation('Uikana Demo')
  }

  return {
    conversations,
    messages,
    activeConversationId,
    draft,
    isGenerating,
    activeConversation,
    activeMessages,
    createConversation,
    selectConversation,
    renameConversation,
    deleteConversation,
    addMessage,
    sendDraft,
    setDraft,
    initializeChat
  }
})
