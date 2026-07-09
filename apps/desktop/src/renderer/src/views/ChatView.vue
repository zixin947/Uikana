<script setup lang="ts">
import { storeToRefs } from 'pinia'
import { useChatStore } from '../stores/chat'
import ChatHeader from '../components/chat/ChatHeader.vue'
import ChatMessage from '../components/chat/ChatMessage.vue'
import ChatComposer from '../components/chat/ChatComposer.vue'

const chatStore = useChatStore()

const { activeMessages } = storeToRefs(chatStore)
</script>

<template>
  <section class="chat-view">
    <ChatHeader />

    <main class="message-list">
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
