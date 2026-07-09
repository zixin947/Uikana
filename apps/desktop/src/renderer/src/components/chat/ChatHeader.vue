<script setup lang="ts">
import { storeToRefs } from 'pinia'
import { useChatStore } from '../../stores/chat'
import { useSettingsStore } from '../../stores/settings'

const chatStore = useChatStore()
const settingsStore = useSettingsStore()

const { activeConversation } = storeToRefs(chatStore)

// 打开模型设置面板。
function handleOpenSettings(): void {
  settingsStore.openSettings()
}
</script>

<template>
  <header class="chat-header">
    <div class="title-group">
      <h2>{{ activeConversation?.title ?? 'Uikana Demo' }}</h2>
      <p>DeepSeek / OpenAI-compatible</p>
    </div>
    <button class="settings-button" type="button" @click="handleOpenSettings">Settings</button>
  </header>
</template>

<style scoped>
.chat-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  min-width: 0;
  border-bottom: 1px solid rgba(187, 153, 85, 0.16);
  padding: clamp(14px, 2vw, 18px) clamp(16px, 2.4vw, 24px);
}

.title-group {
  min-width: 0;
}

.title-group h2 {
  overflow: hidden;
  margin: 0;
  color: #f5efe2;
  font-size: 18px;
  font-weight: 750;
  letter-spacing: 0;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.title-group p {
  overflow: hidden;
  margin: 4px 0 0;
  color: #9d9483;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.settings-button {
  flex: 0 0 auto;
  height: 34px;
  border: 1px solid rgba(187, 153, 85, 0.32);
  border-radius: 8px;
  background: rgba(187, 153, 85, 0.1);
  color: #f5efe2;
  cursor: pointer;
  padding: 0 12px;
  white-space: nowrap;
}

@media (max-width: 640px) {
  .chat-header {
    align-items: flex-start;
    flex-direction: column;
  }

  .settings-button {
    width: 100%;
  }
}

@media (max-width: 520px) {
  .title-group p {
    display: none;
  }
}
</style>
