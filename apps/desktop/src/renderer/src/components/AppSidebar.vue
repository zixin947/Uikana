<script setup lang="ts">
import { storeToRefs } from 'pinia'
import { useChatStore } from '../stores/chat'

const chatStore = useChatStore()

const { conversations, activeConversationId } = storeToRefs(chatStore)

function handleCreateConversation(): void {
  chatStore.createConversation()
}

function handleSelectConversation(conversationId: string): void {
  chatStore.selectConversation(conversationId)
}
</script>

<template>
  <aside class="app-sidebar">
    <header class="brand">
      <div class="brand-mark">U</div>

      <div class="brand-copy">
        <h1>Uikana</h1>
        <p>Local AI Workspace</p>
      </div>
    </header>

    <button class="new-chat-button" type="button" @click="handleCreateConversation">
      New Chat
    </button>

    <section class="conversation-section">
      <div class="section-title">Conversations</div>

      <button
        v-for="conversation in conversations"
        :key="conversation.id"
        class="conversation-item"
        :class="{ active: conversation.id === activeConversationId }"
        type="button"
        @click="handleSelectConversation(conversation.id)"
      >
        <span class="conversation-title">{{ conversation.title }}</span>
      </button>
    </section>
  </aside>
</template>

<style scoped>
.app-sidebar {
  box-sizing: border-box;
  display: flex;
  height: 100%;
  min-width: 0;
  flex-direction: column;
  gap: clamp(12px, 2.4vh, 20px);
  border-right: 1px solid rgba(187, 153, 85, 0.18);
  background: linear-gradient(180deg, rgba(187, 153, 85, 0.08), transparent 220px), #111318;
  overflow: hidden;
  padding: clamp(12px, 1.8vw, 20px);
}

.brand {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.brand-mark {
  flex: 0 0 auto;
  display: grid;
  width: clamp(38px, 4.4vw, 42px);
  height: clamp(38px, 4.4vw, 42px);
  place-items: center;
  border: 1px solid rgba(187, 153, 85, 0.55);
  border-radius: 10px;
  background: #bb9955;
  color: #111318;
  font-size: 18px;
  font-weight: 800;
}

.brand-copy {
  min-width: 0;
}

.brand-copy h1 {
  overflow: hidden;
  margin: 0;
  color: #f5efe2;
  font-size: 18px;
  font-weight: 750;
  letter-spacing: 0;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.brand-copy p {
  overflow: hidden;
  margin: 3px 0 0;
  color: #9d9483;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.new-chat-button {
  flex: 0 0 auto;
  height: 40px;
  min-width: 0;
  border: 1px solid rgba(187, 153, 85, 0.38);
  border-radius: 8px;
  background: rgba(187, 153, 85, 0.12);
  color: #f5efe2;
  cursor: pointer;
  font-size: 14px;
  font-weight: 650;
  overflow: hidden;
  padding: 0 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.new-chat-button:hover {
  border-color: rgba(187, 153, 85, 0.72);
  background: rgba(187, 153, 85, 0.18);
}

.conversation-section {
  display: flex;
  min-height: 0;
  flex: 1;
  flex-direction: column;
  gap: 8px;
  overflow: hidden;
}

.section-title {
  flex: 0 0 auto;
  overflow: hidden;
  color: #8d8576;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0;
  text-overflow: ellipsis;
  text-transform: uppercase;
  white-space: nowrap;
}

.conversation-item {
  flex: 0 0 auto;
  display: flex;
  min-height: 38px;
  min-width: 0;
  width: 100%;
  align-items: center;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: #c9c2b6;
  cursor: pointer;
  padding: 0 10px;
  text-align: left;
}

.conversation-item:hover {
  background: rgba(255, 255, 255, 0.045);
  color: #f5efe2;
}

.conversation-item.active {
  border-color: rgba(187, 153, 85, 0.35);
  background: rgba(187, 153, 85, 0.14);
  color: #f5efe2;
}

.conversation-title {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

@media (max-width: 760px) {
  .app-sidebar {
    align-items: center;
    padding: 12px 10px;
  }

  .brand {
    justify-content: center;
  }

  .brand-copy,
  .section-title {
    display: none;
  }

  .new-chat-button {
    width: 44px;
    padding: 0;
    font-size: 0;
  }

  .new-chat-button::after {
    content: '+';
    font-size: 20px;
    line-height: 1;
  }

  .conversation-section {
    width: 100%;
    align-items: center;
    overflow-y: auto;
  }

  .conversation-item {
    width: 44px;
    justify-content: center;
    padding: 0;
  }

  .conversation-title {
    max-width: 1ch;
  }
}
</style>
