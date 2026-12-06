<script setup lang="ts">
import {
  Palette,
  Keyboard,
  Plug,
  X,
  Database,
  Puzzle,
  RefreshCw,
  ShieldCheck,
  SlidersHorizontal,
  Globe,
  BookOpen
} from '@lucide/vue'
import { computed, ref } from 'vue'
import { storeToRefs } from 'pinia'
import { useSettingsStore } from '../../stores/settings'
import ModelSettingsPanel from './ModelSettingsPanel.vue'
import PermissionAuditPanel from './PermissionAuditPanel.vue'
import RagSettingsPanel from '../rag/RagSettingsPanel.vue'
import ExtensionsPanel from './ExtensionsPanel.vue'
import UpdatePanel from './UpdatePanel.vue'
import AppearancePanel from './AppearancePanel.vue'
import ShortcutPanel from './ShortcutPanel.vue'
import BrowserSettings from '../browser/BrowserSettings.vue'
import IntegrationPage from '../integrations/IntegrationPage.vue'
import VaultSettingsPanel from '../vault/VaultSettingsPanel.vue'
import { integrationPages } from '../../lib/integrationPages'
import { useInterfaceStore } from '../../stores/interface'
import { useDialogFocus } from '../../lib/useDialogFocus'

const ui = useInterfaceStore()
const panelRef = ref<HTMLElement | null>(null)
const settingsNavigation = [
  { id: 'model', title: '模型设置', group: 'AI 与工具', icon: SlidersHorizontal },
  { id: 'extensions', title: 'Skills 与 MCP', group: 'AI 与工具', icon: Puzzle },
  { id: 'permissions', title: '权限与审计', group: 'AI 与工具', icon: ShieldCheck },
  { id: 'rag', title: '知识库', group: '工作空间', icon: Database },
  { id: 'vault', title: '笔记空间', group: '工作空间', icon: BookOpen },
  { id: 'browser', title: '浏览器', group: '工作空间', icon: Globe },
  { id: 'appearance', title: '外观', group: '界面与交互', icon: Palette },
  { id: 'shortcuts', title: '快捷键', group: '界面与交互', icon: Keyboard },
  { id: 'updates', title: '关于与更新', group: '系统', icon: RefreshCw },
  ...integrationPages.map((page) => ({ ...page, icon: Plug }))
]
const navigationGroups = ['界面与交互', 'AI 与工具', '工作空间', '连接', '系统']
const settingsStore = useSettingsStore()
const { isSettingsOpen } = storeToRefs(settingsStore)

useDialogFocus(panelRef, isSettingsOpen, settingsStore.closeSettings)
const activeTab = computed({
  get: () => ui.settingsPage,
  set: (value) => {
    ui.settingsPage = value
  }
})
</script>

<template>
  <Teleport to="body">
    <div v-if="isSettingsOpen" class="settings-layer" @click.self="settingsStore.closeSettings">
      <aside
        ref="panelRef"
        class="settings-panel"
        role="dialog"
        aria-modal="true"
        aria-label="设置"
        tabindex="-1"
      >
        <header class="settings-header">
          <div>
            <h2>设置</h2>
            <p>{{ settingsNavigation.find((item) => item.id === activeTab)?.title }}</p>
          </div>

          <button
            type="button"
            class="icon-button"
            aria-label="关闭设置"
            @click="settingsStore.closeSettings"
          >
            <X :size="18" />
          </button>
        </header>

        <div class="settings-layout">
          <nav class="settings-tabs" aria-label="设置分类">
            <template v-for="group in navigationGroups" :key="group">
              <p class="settings-group">{{ group }}</p>
              <button
                v-for="item in settingsNavigation.filter((item) => item.group === group)"
                :key="item.id"
                :class="{ active: activeTab === item.id }"
                :aria-current="activeTab === item.id ? 'page' : undefined"
                @click="activeTab = item.id"
              >
                <component :is="item.icon" :size="15" /><span>{{ item.title }}</span>
              </button>
            </template>
          </nav>
          <div class="settings-content" :class="{ 'model-content': activeTab === 'model' }">
            <ModelSettingsPanel v-if="activeTab === 'model'" />
            <PermissionAuditPanel v-else-if="activeTab === 'permissions'" />
            <RagSettingsPanel v-else-if="activeTab === 'rag'" />
            <ExtensionsPanel v-else-if="activeTab === 'extensions'" />
            <UpdatePanel v-else-if="activeTab === 'updates'" />
            <AppearancePanel v-else-if="activeTab === 'appearance'" />
            <ShortcutPanel v-else-if="activeTab === 'shortcuts'" />
            <BrowserSettings v-else-if="activeTab === 'browser'" />
            <VaultSettingsPanel v-else-if="activeTab === 'vault'" />
            <IntegrationPage v-else :page-id="activeTab" embedded />
          </div>
        </div>
      </aside>
    </div>
  </Teleport>
</template>

<style scoped>
.settings-layer {
  position: fixed;
  inset: 0;
  z-index: 20;
  display: flex;
  justify-content: flex-end;
  background: rgba(var(--ui-text-rgb), 0.46);
  backdrop-filter: blur(10px);
}

.settings-panel {
  position: relative;
  box-sizing: border-box;
  display: grid;
  width: min(420px, 100%);
  height: 100%;
  min-width: 0;
  grid-template-rows: auto auto minmax(0, 1fr) auto;
  border-left: 1px solid rgba(var(--ui-accent-rgb), 0.22);
  background:
    linear-gradient(180deg, rgba(var(--ui-accent-rgb), 0.1), transparent 260px), var(--ui-bg);
  color: var(--ui-text);
  box-shadow: -24px 0 60px rgba(0, 0, 0, 0.32);
}

.settings-panel.wide {
  width: min(760px, 100%);
}

.settings-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.16);
  padding: 22px;
}

.settings-header h2 {
  margin: 0;
  font-size: 18px;
  letter-spacing: 0;
}

.settings-header p {
  margin: 6px 0 0;
  color: var(--ui-subtle);
  font-size: 13px;
  line-height: 1.5;
}

.icon-button {
  display: grid;
  width: 34px;
  height: 34px;
  flex: 0 0 auto;
  place-items: center;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.24);
  border-radius: 8px;
  background: rgba(var(--ui-accent-rgb), 0.08);
  color: var(--ui-text);
  cursor: pointer;
  font-size: 20px;
}

.settings-tabs {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 6px;
  border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.14);
  padding: 10px 22px;
}

.settings-tabs button {
  display: inline-flex;
  min-width: 0;
  min-height: 36px;
  align-items: center;
  justify-content: center;
  gap: 7px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: var(--ui-subtle);
  cursor: pointer;
  font-weight: 700;
  font-size: 12px;
}

.settings-tabs button.active {
  border-color: rgba(var(--ui-accent-rgb), 0.26);
  background: rgba(var(--ui-accent-rgb), 0.11);
  color: var(--ui-accent);
}

@media (max-width: 560px) {
  .settings-panel {
    width: 100%;
  }

  .settings-header {
    padding-right: 16px;
    padding-left: 16px;
  }

  .settings-tabs {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

.settings-layer {
  position: fixed;
  inset: 0;
  z-index: 240;
  display: grid;
  place-items: center;
  justify-content: center;
  grid-template-columns: minmax(0, 1fr);
  padding: 24px;
  background: var(--ui-overlay);
  backdrop-filter: blur(3px);
}
.settings-panel,
.settings-panel.wide {
  width: min(1040px, 100%);
  height: min(800px, 90dvh);
  max-height: calc(100dvh - 32px);
  display: flex;
  flex-direction: column;
  border: 1px solid var(--ui-border);
  border-radius: 14px;
  overflow: hidden;
  background: var(--ui-bg);
  box-shadow: var(--ui-shadow);
}
.settings-header {
  padding: 17px 22px;
  border-bottom: 1px solid var(--ui-border);
  flex-shrink: 0;
}
.settings-header h2 {
  font-size: 16px;
}
.settings-header p {
  margin: 3px 0 0;
  font-size: 11px;
}
.settings-layout {
  display: grid;
  grid-template-columns: 186px minmax(0, 1fr);
  flex: 1;
  min-height: 0;
}
.settings-tabs {
  display: flex;
  flex-direction: column;
  gap: 3px;
  overflow: auto;
  padding: 12px 10px;
  border-right: 1px solid var(--ui-border);
  border-bottom: 0;
  background: var(--ui-sidebar);
}
.settings-tabs button {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: flex-start;
  gap: 9px;
  width: 100%;
  padding: 9px 10px;
  min-height: 34px;
  border: 0;
  background: transparent;
  color: var(--ui-muted);
  text-align: left;
  white-space: nowrap;
}
.settings-tabs button.active {
  background: var(--ui-accent-soft);
  color: var(--ui-accent);
}
.settings-tabs button span {
  overflow: hidden;
  text-overflow: ellipsis;
}
.settings-group {
  color: var(--ui-subtle);
  font-size: 10px;
  margin: 14px 10px 5px;
}
.settings-group:first-child {
  margin-top: 3px;
}
.settings-content {
  min-width: 0;
  min-height: 0;
  overflow: auto;
  padding: 26px;
  display: flex;
  flex-direction: column;
}
.settings-content.model-content {
  padding: 0;
  overflow: hidden;
}
.settings-content > :deep(.rag-panel),
.settings-content > :deep(.extensions-panel),
.settings-content > :deep(.permission-panel) {
  padding: 0;
  width: 100%;
  max-width: none;
}
@media (max-width: 680px) {
  .settings-layer {
    padding: 8px;
  }
  .settings-panel {
    height: calc(100dvh - 16px);
    max-height: none;
  }
  .settings-header {
    padding: 13px;
  }
  .settings-layout {
    grid-template-columns: 120px minmax(0, 1fr);
  }
  .settings-tabs {
    padding: 8px 5px;
  }
  .settings-tabs button {
    padding: 8px 6px;
    font-size: 11px;
    gap: 5px;
  }
  .settings-tabs button svg {
    display: none;
  }
  .settings-group {
    margin-left: 6px;
  }
  .settings-content {
    padding: 16px 12px;
  }
}
@media (max-width: 450px) {
  .settings-layout {
    display: flex;
    flex-direction: column;
  }
  .settings-tabs {
    flex-direction: row;
    gap: 5px;
    padding: 8px;
    flex-shrink: 0;
    border-right: 0;
    border-bottom: 1px solid var(--ui-border);
  }
  .settings-tabs button {
    width: auto;
  }
  .settings-group {
    display: none;
  }
  .settings-content {
    flex: 1;
  }
}
</style>
