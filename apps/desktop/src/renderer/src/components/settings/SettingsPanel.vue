<script setup lang="ts">
import {
  ArrowLeft,
  Palette,
  Keyboard,
  Plug,
  Database,
  Puzzle,
  RefreshCw,
  ShieldCheck,
  SlidersHorizontal,
  Globe,
  Network,
  BookOpen
} from '@lucide/vue'
import { computed, defineAsyncComponent, onBeforeUnmount, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useSettingsStore } from '../../stores/settings'
import ModelSettingsPanel from './ModelSettingsPanel.vue'
import ExtensionsPanel from './ExtensionsPanel.vue'
import UpdatePanel from './UpdatePanel.vue'
import AppearancePanel from './AppearancePanel.vue'
import ShortcutPanel from './ShortcutPanel.vue'
import BrowserSettings from '../browser/BrowserSettings.vue'
import IntegrationPage from '../integrations/IntegrationPage.vue'
import VaultSettingsPanel from '../vault/VaultSettingsPanel.vue'
import ProxySettingsPanel from './ProxySettingsPanel.vue'
import { visibleIntegrationPages } from '../../lib/integrationPages'
import { useInterfaceStore } from '../../stores/interface'
import { useDialogFocus } from '../../lib/useDialogFocus'

const panels = {
  channels: () => import('./ModelChannelsPanel.vue'),
  permissions: () => import('./PermissionAuditPanel.vue'),
  rag: () => import('../rag/RagSettingsPanel.vue')
}
const ModelChannelsPanel = defineAsyncComponent(panels.channels)
const PermissionAuditPanel = defineAsyncComponent(panels.permissions)
const RagSettingsPanel = defineAsyncComponent(panels.rag)
let warmup: number | undefined
function cancelWarmup(): void {
  window.clearTimeout(warmup)
}
function warm(id: string): void {
  cancelWarmup()
  if (Object.hasOwn(panels, id))
    warmup = window.setTimeout(
      () => void panels[id as keyof typeof panels]().catch(() => undefined),
      100
    )
}
onBeforeUnmount(cancelWarmup)

const ui = useInterfaceStore()
const panelRef = ref<HTMLElement | null>(null)
const contentRef = ref<HTMLElement | null>(null)
const settingsNavigation = [
  { id: 'model', title: '模型设置', group: 'AI 与工具', icon: SlidersHorizontal },
  { id: 'channels', title: '模型渠道与用量', group: 'AI 与工具', icon: Network },
  { id: 'extensions', title: 'Skills 与 MCP', group: 'AI 与工具', icon: Puzzle },
  { id: 'permissions', title: '权限与审计', group: 'AI 与工具', icon: ShieldCheck },
  { id: 'rag', title: '知识库', group: '工作空间', icon: Database },
  { id: 'vault', title: '笔记空间', group: '工作空间', icon: BookOpen },
  { id: 'browser', title: '浏览器', group: '工作空间', icon: Globe },
  { id: 'appearance', title: '外观', group: '界面与交互', icon: Palette },
  { id: 'shortcuts', title: '快捷键', group: '界面与交互', icon: Keyboard },
  { id: 'updates', title: '关于与更新', group: '系统', icon: RefreshCw },
  { id: 'proxy', title: '代理设置', group: '系统', icon: Plug },
  ...visibleIntegrationPages.map((page) => ({ ...page, icon: Plug }))
]
const navigationGroups = ['界面与交互', 'AI 与工具', '工作空间', '连接', '系统']
const settingsStore = useSettingsStore()
const { isSettingsOpen } = storeToRefs(settingsStore)

useDialogFocus(panelRef, isSettingsOpen, settingsStore.closeSettings)
const activeTab = computed({
  get: () =>
    settingsNavigation.some((item) => item.id === ui.settingsPage) ? ui.settingsPage : 'model',
  set: (value) => {
    ui.settingsPage = value
  }
})
watch(
  [isSettingsOpen, activeTab],
  ([open]) => {
    if (open && contentRef.value) contentRef.value.scrollTop = 0
  },
  { flush: 'post' }
)
</script>

<template>
  <Teleport to="body">
    <!-- 设置占满窗口，左侧导航，底部返回。 -->
    <div v-if="isSettingsOpen" class="settings-layer">
      <div class="settings-drag" aria-hidden="true" />
      <section
        ref="panelRef"
        class="settings-panel"
        role="dialog"
        aria-modal="true"
        aria-label="设置"
        tabindex="-1"
      >
        <nav class="settings-tabs" aria-label="设置分类">
          <div class="settings-tab-list">
            <template v-for="group in navigationGroups" :key="group">
              <button
                v-for="item in settingsNavigation.filter((item) => item.group === group)"
                :key="item.id"
                type="button"
                :title="item.title"
                :aria-label="item.title"
                :class="{ active: activeTab === item.id }"
                :aria-current="activeTab === item.id ? 'page' : undefined"
                @pointerenter="warm(item.id)"
                @pointerleave="cancelWarmup"
                @focus="warm(item.id)"
                @blur="cancelWarmup"
                @click="activeTab = item.id"
              >
                <component :is="item.icon" :size="16" /><span>{{ item.title }}</span>
              </button>
            </template>
          </div>
          <button
            type="button"
            class="settings-back"
            title="返回"
            aria-label="返回"
            @click="settingsStore.closeSettings"
          >
            <ArrowLeft :size="16" /><span>返回</span><kbd>Esc</kbd>
          </button>
        </nav>
        <div
          ref="contentRef"
          class="settings-content"
          :class="{ 'model-content': activeTab === 'model' }"
        >
          <div class="settings-content-inner">
            <ModelSettingsPanel v-if="activeTab === 'model'" />
            <ModelChannelsPanel v-else-if="activeTab === 'channels'" />
            <PermissionAuditPanel v-else-if="activeTab === 'permissions'" />
            <RagSettingsPanel v-else-if="activeTab === 'rag'" />
            <ExtensionsPanel v-else-if="activeTab === 'extensions'" />
            <UpdatePanel v-else-if="activeTab === 'updates'" />
            <AppearancePanel v-else-if="activeTab === 'appearance'" />
            <ShortcutPanel v-else-if="activeTab === 'shortcuts'" />
            <BrowserSettings v-else-if="activeTab === 'browser'" />
            <VaultSettingsPanel v-else-if="activeTab === 'vault'" />
            <ProxySettingsPanel v-else-if="activeTab === 'proxy'" />
            <IntegrationPage v-else :page-id="activeTab" embedded />
          </div>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.settings-layer {
  position: fixed;
  inset: 0;
  z-index: 240;
  background: var(--ui-bg);
}
/* 顶部留出 36px 作为窗口拖动区，避开 macOS 红绿灯。 */
.settings-drag {
  position: absolute;
  top: 0;
  right: 0;
  left: 0;
  z-index: 1;
  height: 36px;
  -webkit-app-region: drag;
}
.settings-panel {
  display: grid;
  width: 100%;
  height: 100%;
  grid-template-columns: 277px minmax(0, 1fr);
  color: var(--ui-text);
  outline: none;
}
.settings-tabs {
  display: flex;
  min-height: 0;
  flex-direction: column;
  padding: 36px 12px 12px;
  border-right: 1px solid var(--ui-border);
  background: var(--ui-sidebar);
}
.settings-tab-list {
  display: flex;
  min-height: 0;
  flex: 1;
  flex-direction: column;
  gap: 4px;
  overflow-y: auto;
}
.settings-tabs button {
  display: flex;
  width: 100%;
  min-height: 40px;
  flex-shrink: 0;
  align-items: center;
  gap: 8px;
  padding: 10px 12px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--ui-muted);
  font: inherit;
  font-size: 14px;
  text-align: left;
  white-space: nowrap;
  cursor: pointer;
}
.settings-tabs button:hover {
  background: rgba(var(--ui-text-rgb), 0.04);
  color: var(--ui-text);
}
.settings-tabs button.active {
  background: rgba(var(--ui-text-rgb), 0.06);
  color: var(--ui-text);
  font-weight: 500;
}
.settings-tabs button svg {
  flex: none;
}
.settings-tabs button span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
}
.settings-tabs .settings-back {
  min-height: 44px;
  margin-top: 8px;
}
.settings-back kbd {
  margin-left: auto;
  padding: 1px 5px;
  border-radius: 4px;
  background: rgba(var(--ui-text-rgb), 0.06);
  color: var(--ui-subtle);
  font-family: system-ui;
  font-size: 11px;
}
.settings-content {
  min-width: 0;
  min-height: 0;
  overflow: auto;
  padding-top: 36px;
}
.settings-content-inner {
  display: flex;
  max-width: 1080px;
  min-height: 100%;
  flex-direction: column;
  margin: 0 auto;
  padding: 32px;
}
.settings-content.model-content {
  overflow: hidden;
}
.settings-content.model-content .settings-content-inner {
  height: 100%;
  padding: 0;
}
.settings-content-inner > :deep(.rag-panel),
.settings-content-inner > :deep(.extensions-panel),
.settings-content-inner > :deep(.permission-panel) {
  padding: 0;
  width: 100%;
  max-width: none;
}
@media (max-width: 760px) {
  .settings-panel {
    grid-template-columns: 180px minmax(0, 1fr);
  }
  .settings-content-inner {
    padding: 20px 16px;
  }
}
@media (max-width: 480px) {
  .settings-panel {
    grid-template-columns: 52px minmax(0, 1fr);
  }
  .settings-tabs {
    padding-right: 6px;
    padding-left: 6px;
  }
  .settings-tabs button span,
  .settings-back kbd {
    display: none;
  }
}
</style>
