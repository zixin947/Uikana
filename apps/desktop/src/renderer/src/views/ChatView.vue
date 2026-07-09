<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useChatStore } from '../stores/chat'
import ChatHeader from '../components/chat/ChatHeader.vue'
import ChatMessage from '../components/chat/ChatMessage.vue'
import ChatComposer from '../components/chat/ChatComposer.vue'

const chatStore = useChatStore()

const { activeMessages } = storeToRefs(chatStore)

const messageListRef = ref<HTMLElement | null>(null)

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
</script>

<template>
  <section class="chat-view">
    <ChatHeader />

    <main ref="messageListRef" class="message-list">
      <ChatMessage v-for="message in activeMessages" :key="message.id" :message="message" />
    </main>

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

.message-list {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex-direction: column;
  gap: 14px;
  overflow: auto;
  padding: clamp(16px, 2.6vw, 24px);
}
</style>
