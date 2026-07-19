<script setup lang="ts">
import { onBeforeUnmount, onMounted, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useChatStore } from './stores/chat'
import { useServicesStore } from './stores/services'
import AppSidebar from './components/AppSidebar.vue'
import ChatView from './views/ChatView.vue'
import SettingsPanel from './components/settings/SettingsPanel.vue'
import ServiceRecoveryView from './components/ServiceRecoveryView.vue'
import ServiceStatusBanner from './components/ServiceStatusBanner.vue'
import { useSettingsStore } from './stores/settings'
import { useRagStore } from './stores/rag'

const settingsStore = useSettingsStore()
const chatStore = useChatStore()
const servicesStore = useServicesStore()
const ragStore = useRagStore()
const { businessDataReady, businessReady, showBlockingRecovery } = storeToRefs(servicesStore)

const unregisterReadyLoader = servicesStore.registerBusinessReadyLoader(async (reason) => {
  await Promise.all([
    chatStore.loadChatHistory(),
    settingsStore.loadSettings(),
    ragStore.loadControlPlane()
  ])
  if (chatStore.chatHistoryError || settingsStore.settingsError) {
    throw new Error('只读业务数据加载失败')
  }

  if (reason === 'initial') chatStore.initializeChat()
})

watch(businessReady, (ready) => {
  if (!ready) {
    settingsStore.closeSettings()
  }
})

// 先注册 ready loader，再由 services store 订阅状态事件并读取当前快照。
onMounted(() => {
  void servicesStore.initialize()
})

onBeforeUnmount(() => {
  ragStore.invalidateReads()
  unregisterReadyLoader()
  servicesStore.dispose()
})
</script>

<template>
  <main class="app-shell">
    <ServiceStatusBanner class="service-status" />

    <template v-if="businessReady && businessDataReady">
      <AppSidebar />
      <ChatView />
    </template>
    <ServiceRecoveryView v-else-if="showBlockingRecovery" />
    <section v-else class="service-starting" role="status" aria-live="polite">
      <span class="starting-dot" />
      <strong>本地服务启动中</strong>
      <p>正在准备聊天记录与工作区，请稍候。</p>
    </section>

    <SettingsPanel />
  </main>
</template>

<style scoped>
.app-shell {
  position: fixed;
  inset: 0;
  display: grid;
  grid-template-columns: clamp(232px, 24vw, 292px) minmax(0, 1fr);
  grid-template-rows: auto minmax(0, 1fr);
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  background: #111318;
  color: #f5efe2;
}
.service-status {
  grid-column: 1 / -1;
}
.service-starting {
  display: grid;
  min-width: 0;
  min-height: 0;
  grid-column: 1 / -1;
  place-content: center;
  justify-items: center;
  gap: 8px;
  color: #d7c58f;
  padding: 24px;
  text-align: center;
}
.service-starting strong {
  font-size: 16px;
}
.service-starting p {
  margin: 0;
  color: #918a7d;
  font-size: 13px;
}
.starting-dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  background: #bb9955;
  box-shadow: 0 0 0 5px rgba(187, 153, 85, 0.12);
  animation: pulse 1.2s ease-in-out infinite;
}
@keyframes pulse {
  50% {
    opacity: 0.42;
    transform: scale(0.82);
  }
}

@media (max-width: 760px) {
  .app-shell {
    grid-template-columns: 76px minmax(0, 1fr);
  }
}
</style>
