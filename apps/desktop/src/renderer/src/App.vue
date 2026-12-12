<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, watch } from 'vue'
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
import CalendarPage from './components/calendar/CalendarPage.vue'
import ChatModePage from './components/ChatModePage.vue'
import TerminalDock from './components/terminal/TerminalDock.vue'
import ReminderRail from './components/calendar/ReminderRail.vue'
import SessionTabs from './components/layout/SessionTabs.vue'
import DesktopDialogs from './components/layout/DesktopDialogs.vue'
import CommandPalette from './components/layout/CommandPalette.vue'
import ResizeHandle from './components/layout/ResizeHandle.vue'
import IconRail from './components/layout/IconRail.vue'
import BrowserWorkspace from './components/browser/BrowserWorkspace.vue'
import { useBrowserStore } from './stores/browser'
import VaultWorkspace from './components/vault/VaultWorkspace.vue'
import { useVaultStore } from './stores/vault'
import { useDesktopFeaturesStore } from './stores/desktopFeatures'
import { CircleCheck, AlertCircle, X } from '@lucide/vue'

const AutomationsPage = defineAsyncComponent(
  () => import('./components/automations/AutomationsPage.vue')
)
const TodoPage = defineAsyncComponent(() => import('./components/organizer/TodoPage.vue'))
const ProjectTeamsPage = defineAsyncComponent(
  () => import('./components/projects/ProjectTeamsPage.vue')
)
const ChildSessionsPage = defineAsyncComponent(
  () => import('./components/child/ChildSessionsPage.vue')
)
const ArchivedConversations = defineAsyncComponent(
  () => import('./components/layout/ArchivedConversations.vue')
)

const ui = useInterfaceStore()
const settingsStore = useSettingsStore()
const chatStore = useChatStore()
const servicesStore = useServicesStore()
const ragStore = useRagStore()
const browser = useBrowserStore()
const vault = useVaultStore()
const desktop = useDesktopFeaturesStore()
let releaseDesktop: (() => void) | undefined
const { businessDataReady, businessReady, showBlockingRecovery } = storeToRefs(servicesStore)
const conversationVisible = computed(
  () =>
    !!chatStore.visibleConversationId || ui.activePage === 'chat' || ui.activePage === 'chat-mode'
)
const pureChatVisible = computed(
  () => ui.activePage === 'chat-mode' || chatStore.activeConversation?.mode === 'chat'
)

function markVisibleRead(): void {
  if (
    conversationVisible.value &&
    document.hasFocus() &&
    !settingsStore.isSettingsOpen &&
    !desktop.quickOpen &&
    !desktop.captureOpen &&
    !desktop.introOpen
  ) {
    desktop.markRead(chatStore.activeConversationId)
  }
}

watch([conversationVisible, () => chatStore.activeConversationId], markVisibleRead)

function applyShortcut(key: string): boolean {
  if (!businessDataReady.value) return false
  if (document.querySelector('[aria-modal=true]:not(.settings-panel,.palette)')) return false
  if (key === 'escape') {
    if (ui.paletteOpen) ui.paletteOpen = false
    else if (settingsStore.isSettingsOpen) settingsStore.closeSettings()
    else if (document.querySelector('[aria-modal="true"], [role="menu"]')) return false
    else if (ui.compact && ui.sidebarOpen) ui.sidebarOpen = false
    else return false
    return true
  }
  if (document.querySelector('[aria-modal="true"]') && !['k', ','].includes(key)) return false
  if (key === 'k') {
    if (settingsStore.isSettingsOpen) settingsStore.closeSettings()
    ui.paletteOpen = !ui.paletteOpen
  } else if (key === 'n') {
    if (ui.activePage === 'calendar') {
      window.dispatchEvent(new CustomEvent('uikana:calendar-new'))
      return true
    }
    chatStore.createConversationInMode()
  } else if (key === ',') {
    ui.paletteOpen = false
    if (settingsStore.isSettingsOpen) settingsStore.closeSettings()
    else settingsStore.openSettings()
  } else if (key === 'b') {
    ui.toggleSidebar()
  } else if (key === 'j') {
    if (ui.activePage === 'chat') ui.commandActivityOpen = !ui.commandActivityOpen
    else ui.showPage('terminal-input')
  } else return false
  return true
}

function shortcut(event: KeyboardEvent): void {
  if (event.defaultPrevented || event.isComposing || event.repeat || event.altKey) return
  if (event.key !== 'Escape' && !event.metaKey && !event.ctrlKey) return
  if (
    event.ctrlKey &&
    !event.metaKey &&
    event.target instanceof Element &&
    event.target.closest('.xterm')
  )
    return
  if (applyShortcut(event.key.toLowerCase())) event.preventDefault()
}

let restored = false
const unregisterReadyLoader = servicesStore.registerBusinessReadyLoader(async (reason) => {
  await Promise.all([
    chatStore.loadChatHistory(),
    settingsStore.loadSettings(),
    settingsStore.loadChannels().catch(() => {}),
    ragStore.loadControlPlane()
  ])
  if (chatStore.chatHistoryError || settingsStore.settingsError) {
    throw new Error('只读业务数据加载失败')
  }

  if (!servicesStore.businessReady) return
  void vault.loadConfig()
  if (!restored) {
    if (reason === 'initial') chatStore.initializeChat()
    ui.restoreNavigation(chatStore.activeConversation?.mode ?? 'agent')
    desktop.checkIntro(
      settingsStore.isModelReady || Boolean(settingsStore.routeFor(ui.appMode)?.hasCredential)
    )
    restored = true
  }
})

watch(
  [businessDataReady, () => ui.activePage, () => chatStore.activeConversationId],
  ([ready, page]) => {
    if (ready && ['chat', 'chat-mode'].includes(page)) chatStore.restoreModeConversation(ui.appMode)
  }
)

watch(businessReady, (ready) => {
  if (!ready) {
    settingsStore.closeSettings()
  }
})

// 点按系统通知后打开对应的结果会话或日程。
watch(
  [businessDataReady, () => desktop.openRequest],
  async ([ready, request]) => {
    if (!ready || !request) return
    desktop.openRequest = null
    settingsStore.closeSettings()
    ui.paletteOpen = false
    if (request.kind === 'calendar') return ui.openCalendar(request.at)
    const exists = (): boolean =>
      chatStore.conversations.some((item) => item.id === request.conversationId)
    if (!exists()) await chatStore.loadChatHistory()
    if (!exists()) return ui.notify('结果会话已删除。', 'error')
    chatStore.selectConversation(request.conversationId)
  },
  { immediate: true }
)

// 网页获得原生焦点后，由宿主把应用级快捷键转回可信 Renderer。
watch(
  () => browser.shortcut,
  (value) => {
    if (!value) return
    const keys: Record<string, string> = {
      palette: 'k',
      settings: ',',
      sidebar: 'b',
      terminal: 'j',
      'new-chat': 'n',
      escape: 'escape'
    }
    if (keys[value.kind]) applyShortcut(keys[value.kind])
  }
)

// 先注册 ready loader，再由 services store 订阅状态事件并读取当前快照。
onMounted(() => {
  ui.initialize()
  releaseDesktop = desktop.initialize()
  window.addEventListener('focus', markVisibleRead)
  document.addEventListener('keydown', shortcut)
  void servicesStore.initialize()
})

onBeforeUnmount(() => {
  document.removeEventListener('keydown', shortcut)
  window.removeEventListener('focus', markVisibleRead)
  releaseDesktop?.()
  ui.dispose()
  ragStore.invalidateReads()
  unregisterReadyLoader()
  servicesStore.dispose()
})
</script>

<template>
  <main
    class="app-shell"
    :class="{
      'mac-window': ui.hasWindowInset,
      'no-window-drag':
        settingsStore.isSettingsOpen || ui.paletteOpen || (ui.compact && ui.sidebarOpen)
    }"
    :style="{
      '--window-leading-inset':
        ui.hasWindowInset && (ui.compact || !ui.sidebarVisible) ? '36px' : '0px'
    }"
  >
    <div
      v-if="ui.hasWindowInset"
      class="window-drag-zone"
      data-window-drag
      aria-hidden="true"
      :style="{
        width: `${!ui.compact && ui.sidebarVisible ? 60 + ui.preferences.sidebarWidth : 88}px`
      }"
    />
    <div class="service-status"><ServiceStatusBanner /></div>
    <div v-if="businessReady && businessDataReady" class="app-workspace">
      <IconRail />
      <button
        v-if="ui.compact && ui.sidebarVisible"
        class="sidebar-backdrop"
        aria-label="关闭侧栏"
        @click="ui.sidebarOpen = false"
      />
      <div
        v-if="ui.sidebarVisible"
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
        <SessionTabs v-if="ui.preferences.showSessionTabs" />
        <ChatView v-if="!pureChatVisible" v-show="conversationVisible" />
        <ChatModePage v-else-if="conversationVisible" />
        <section
          v-if="ui.activePage === 'favorites' && !conversationVisible"
          class="favorites-empty"
          data-window-drag
        >
          <p>从左侧选择收藏会话，继续工作。<br />你也可以在会话菜单中添加收藏，方便随时回来。</p>
        </section>
        <BrowserWorkspace
          v-show="ui.activePage === 'browser'"
          :active="ui.activePage === 'browser'"
        />
        <ArchivedConversations v-if="ui.activePage === 'archived'" />
        <VaultWorkspace v-if="ui.activePage === 'vault'" />
        <CalendarPage v-if="ui.activePage === 'calendar'" />
        <TodoPage v-if="ui.activePage === 'todos'" />
        <ChildSessionsPage v-if="ui.activePage === 'child-sessions'" />
        <ProjectTeamsPage v-if="ui.activePage === 'project-teams'" />
        <AutomationsPage v-if="ui.activePage === 'automations'" />
        <TerminalDock v-if="ui.activePage === 'terminal-input'" expanded />
        <IntegrationPage
          v-if="
            ![
              'chat',
              'browser',
              'archived',
              'vault',
              'calendar',
              'todos',
              'child-sessions',
              'project-teams',
              'automations',
              'chat-mode',
              'favorites',
              'terminal-input'
            ].includes(ui.activePage)
          "
          :page-id="ui.activePage"
        />
      </div>
    </div>
    <ServiceRecoveryView v-else-if="showBlockingRecovery" />
    <section v-else class="service-starting" role="status" aria-live="polite">
      <span class="starting-dot" /><strong>本地服务启动中</strong>
      <p>正在准备聊天记录与工作区，请稍候。</p>
    </section>
    <SettingsPanel />
    <CommandPalette />
    <DesktopDialogs />
    <Teleport to="body">
      <div class="workbench-toasts" aria-live="polite">
        <ReminderRail v-if="businessReady && businessDataReady" />
        <div v-for="toast in ui.toasts" :key="toast.id" class="workbench-toast" :class="toast.kind">
          <AlertCircle v-if="toast.kind === 'error'" :size="16" />
          <CircleCheck v-else :size="16" />
          <span>{{ toast.text }}</span>
          <button aria-label="关闭通知" @click="ui.dismissToast(toast.id)"><X :size="14" /></button>
        </div>
      </div>
    </Teleport>
  </main>
</template>

<style scoped>
.workbench-toasts {
  position: fixed;
  right: 16px;
  bottom: 16px;
  z-index: 850;
  display: grid;
  gap: 7px;
  max-width: min(380px, calc(100vw - 32px));
  pointer-events: none;
}
@supports (bottom: anchor(top)) {
  .app-workspace :deep(:is(.composer, .chat-mode-composer)) {
    anchor-name: --chat-input;
  }
  .workbench-toasts {
    position-anchor: --chat-input;
    bottom: calc(anchor(top, 8px) + 8px);
    max-height: calc(100dvh - anchor-size(height, 8px) - 68px);
    overflow-y: auto;
    overscroll-behavior: contain;
    padding: 6px;
    right: 10px;
  }
}
.workbench-toast {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 8px 10px;
  color: var(--ui-text);
  border: 1px solid var(--ui-border);
  border-radius: 8px;
  background: var(--ui-elevated);
  box-shadow: var(--ui-shadow);
  pointer-events: auto;
}
.workbench-toast > svg {
  color: var(--ui-success);
  flex: 0 0 auto;
}
.workbench-toast.error > svg {
  color: var(--ui-danger);
}
.workbench-toast button {
  display: grid;
  place-items: center;
  padding: 4px;
  border-radius: 4px;
  margin-left: auto;
}
.workbench-toast button:hover {
  background: var(--ui-hover);
}
.app-shell {
  --window-titlebar-inset: 0px;
  --window-controls-width: 0px;
  --window-content-leading-inset: var(--window-leading-inset, 0px);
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
.app-shell.mac-window {
  --window-titlebar-inset: var(--ui-header-height);
  --window-controls-width: 88px;
}
.window-drag-zone {
  position: absolute;
  top: 0;
  left: 0;
  height: var(--window-titlebar-inset);
  background: var(--ui-rail);
  z-index: 20;
}
.mac-window .service-status :deep(.service-banner) {
  min-height: var(--ui-header-height);
  padding-left: calc(var(--window-controls-width) + 12px);
}
.app-shell:has(.service-banner) .window-drag-zone {
  width: var(--window-controls-width) !important;
  background: transparent;
}
.app-shell:has(.service-banner) .app-workspace {
  --window-titlebar-inset: 0px;
  --window-leading-inset: 0px;
  --window-content-leading-inset: 0px;
}
.app-workspace {
  display: flex;
  min-height: 0;
  min-width: 0;
  overflow: hidden;
  background: var(--ui-sidebar);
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
  left: 60px;
  top: 0;
  bottom: 0;
  max-width: calc(100vw - 60px);
  z-index: 110;
  box-shadow: var(--ui-shadow);
}
.favorites-empty {
  display: flex;
  height: 100%;
  min-height: 0;
  align-items: center;
  justify-content: center;
  padding: 0 32px;
  background: var(--ui-bg);
  color: var(--ui-muted);
  font-size: 14px;
  line-height: 1.75;
  text-align: center;
}
.favorites-empty p {
  margin: 0;
}
.workspace-area {
  flex: 1;
  min-height: 0;
  min-width: 0;
  display: grid;
  grid-template-rows: minmax(0, 1fr);
  overflow: hidden;
  border-top-left-radius: 10px;
  background: var(--ui-bg);
}
.workspace-area.with-tabs {
  --window-content-leading-inset: 0px;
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
