<script setup lang="ts">
import { onMounted } from 'vue'
import { useChatStore } from './stores/chat'
import AppSidebar from './components/AppSidebar.vue'
import ChatView from './views/ChatView.vue'
import SettingsPanel from './components/settings/SettingsPanel.vue'
import { useSettingsStore } from './stores/settings'

const settingsStore = useSettingsStore()

const chatStore = useChatStore()

// 应用启动时先读取本地数据；没有历史会话时再创建默认 Demo 会话。
onMounted(async () => {
  await Promise.all([chatStore.loadChatHistory(), settingsStore.loadSettings()])
  chatStore.initializeChat()
})
</script>

<template>
  <main class="app-shell">
    <AppSidebar />
    <ChatView />
    <SettingsPanel />
  </main>
</template>

<style scoped>
.app-shell {
  position: fixed;
  inset: 0;
  display: grid;
  grid-template-columns: clamp(232px, 24vw, 292px) minmax(0, 1fr);
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  background: #111318;
  color: #f5efe2;
}

@media (max-width: 760px) {
  .app-shell {
    grid-template-columns: 76px minmax(0, 1fr);
  }
}
</style>
