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
import { useInterfaceStore } from './stores/interface'
import IntegrationPage from './components/integrations/IntegrationPage.vue'
import SessionTabs from './components/layout/SessionTabs.vue'
import CommandPalette from './components/layout/CommandPalette.vue'
import { useTerminalJobsStore } from './stores/terminalJobs'
import ResizeHandle from './components/layout/ResizeHandle.vue'
import IconRail from './components/layout/IconRail.vue'

const ui = useInterfaceStore()
const terminal = useTerminalJobsStore()
const settingsStore = useSettingsStore()
const chatStore = useChatStore()
const servicesStore = useServicesStore()
const ragStore = useRagStore()
const { businessDataReady, businessReady, showBlockingRecovery } = storeToRefs(servicesStore)

function shortcut(event: KeyboardEvent): void {
  if (event.isComposing || !businessDataReady.value) return
  if (event.key === 'Escape' && ui.sidebarOpen) {
    ui.sidebarOpen = false
    return
  }
  if (!event.metaKey && !event.ctrlKey) return
  const key = event.key.toLowerCase()
  if (document.querySelector('[aria-modal="true"]') && !['k', ','].includes(key)) return
  if (key === 'k') {
    event.preventDefault()
    if (settingsStore.isSettingsOpen) settingsStore.closeSettings()
    ui.paletteOpen = !ui.paletteOpen
  } else if (key === 'n') {
    event.preventDefault()
    ui.showPage('chat')
    chatStore.createConversation()
  } else if (key === ',') {
    event.preventDefault()
    ui.paletteOpen = false
    settingsStore.openSettings()
  } else if (key === 'b') {
    event.preventDefault()
    ui.toggleSidebar()
  } else if (key === 'j') {
    event.preventDefault()
    terminal.togglePanel()
  }
}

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
  ui.initialize()
  document.addEventListener('keydown', shortcut)
  void servicesStore.initialize()
})

onBeforeUnmount(() => {
  document.removeEventListener('keydown', shortcut)
  ui.dispose()
  ragStore.invalidateReads()
  unregisterReadyLoader()
  servicesStore.dispose()
})
</script>

<template>
  <main class="app-shell">
    <div class="service-status"><ServiceStatusBanner /></div>
    <div v-if="businessReady && businessDataReady" class="app-workspace">
      <IconRail />
      <button
        v-if="ui.compact && ui.sidebarOpen"
        class="sidebar-backdrop"
        aria-label="关闭侧栏"
        @click="ui.sidebarOpen = false"
      />
      <div
        v-if="ui.compact ? ui.sidebarOpen : ui.sidebarVisible"
        class="sidebar-container"
        :class="{ floating: ui.compact }"
        :style="{ width: `${ui.preferences.sidebarWidth}px` }"
      >
        <AppSidebar />
        <ResizeHandle
          v-if="!ui.compact"
          v-model="ui.preferences.sidebarWidth"
          :min="200"
          :max="380"
          :default-value="248"
          label="调整侧栏宽度"
        />
      </div>
      <div class="workspace-area" :class="{ 'with-tabs': ui.preferences.showSessionTabs }">
        <SessionTabs v-if="ui.preferences.showSessionTabs" /><ChatView
          v-show="ui.activePage === 'chat'"
        /><IntegrationPage v-if="ui.activePage !== 'chat'" :page-id="ui.activePage" />
      </div>
    </div>
    <ServiceRecoveryView v-else-if="showBlockingRecovery" />
    <section v-else class="service-starting" role="status" aria-live="polite">
      <span class="starting-dot" /><strong>本地服务启动中</strong>
      <p>正在准备聊天记录与工作区，请稍候。</p>
    </section>
    <SettingsPanel />
    <CommandPalette />
  </main>
</template>

<style scoped>
.app-shell {
  position: fixed;
  inset: 0;
  display: grid;
  grid-template-rows: auto minmax(0, 1fr);
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  background: var(--ui-bg);
  color: var(--ui-text);
}
.app-workspace {
  display: flex;
  min-height: 0;
  min-width: 0;
  overflow: hidden;
}
.sidebar-container {
  display: flex;
  flex-shrink: 0;
  min-width: 0;
  min-height: 0;
  background: var(--ui-sidebar);
}
.sidebar-container :deep(.app-sidebar) {
  flex: 1;
  width: 0;
}
.sidebar-container.floating {
  position: fixed;
  left: 52px;
  top: 0;
  bottom: 0;
  max-width: calc(100vw - 48px);
  z-index: 110;
  box-shadow: var(--ui-shadow);
}
.workspace-area {
  flex: 1;
  min-height: 0;
  min-width: 0;
  display: grid;
  grid-template-rows: minmax(0, 1fr);
}
.workspace-area.with-tabs {
  grid-template-rows: auto minmax(0, 1fr);
}
.sidebar-backdrop {
  position: fixed;
  inset: 0;
  z-index: 100;
  border: 0;
  background: var(--ui-overlay);
}
.service-starting {
  display: grid;
  place-content: center;
  justify-items: center;
  gap: 10px;
  color: var(--ui-muted);
  padding: 24px;
  text-align: center;
}
.starting-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--ui-accent);
}
</style>
