<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useChatStore } from '../stores/chat'
import ChatHeader from '../components/chat/ChatHeader.vue'
import ChatMessage from '../components/chat/ChatMessage.vue'
import ChatComposer from '../components/chat/ChatComposer.vue'
import ContextDivider from '../components/chat/ContextDivider.vue'
import MessageNavigator from '../components/chat/MessageNavigator.vue'

const chatStore = useChatStore()

const { activeMessages, chatHistoryError, isBranchingConversation, isGenerating } =
  storeToRefs(chatStore)

const contextDividerSet = computed(() => new Set(chatStore.activeContextDividers ?? []))

const messageListRef = ref<HTMLElement | null>(null)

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
  activeMessages,
  () => {
    scrollToBottom()
  },
  {
    deep: true,
    flush: 'post'
  }
)

// 删除单条消息，并由 Store 负责同步本地聊天记录。
function handleDeleteMessage(messageId: string): void {
  chatStore.deleteMessage(messageId)
}

// 重新生成最后一条助手回复。
function handleRetryMessage(messageId: string): void {
  if (messageId !== retryableAssistantMessageId.value) {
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
  chatStore.resendEditedUserMessage(messageId, content)
}

// 取消指定消息后的上下文分隔线，不删除历史消息。
function handleRemoveContextDivider(messageId: string): void {
  chatStore.removeContextDivider(messageId)
}
</script>

<template>
  <section class="chat-view">
    <ChatHeader />

    <div class="message-area">
      <main ref="messageListRef" class="message-list">
        <p v-if="chatHistoryError" class="history-error" role="alert">
          {{ chatHistoryError }}
        </p>

        <template v-for="message in activeMessages" :key="message.id">
          <ChatMessage
            :data-message-id="message.id"
            :message="message"
            :can-retry="!isGenerating && message.id === retryableAssistantMessageId"
            :can-edit="!isGenerating && message.role === 'user'"
            :can-delete="!isGenerating"
            :can-branch="!isGenerating && !isBranchingConversation"
            @branch="handleBranchMessage"
            @delete="handleDeleteMessage"
            @edit="handleEditMessage"
            @retry="handleRetryMessage"
          />

          <ContextDivider
            v-if="contextDividerSet.has(message.id)"
            :message-id="message.id"
            @remove="handleRemoveContextDivider"
          />
        </template>
      </main>

      <MessageNavigator :messages="activeMessages" :scroll-container="messageListRef" />
    </div>

    <ChatComposer />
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
  background: #15171d;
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
  border: 1px solid rgba(255, 180, 168, 0.28);
  border-radius: 8px;
  background: rgba(255, 180, 168, 0.08);
  color: #ffb4a8;
  font-size: 13px;
  line-height: 1.5;
  padding: 10px 12px;
}
</style>
