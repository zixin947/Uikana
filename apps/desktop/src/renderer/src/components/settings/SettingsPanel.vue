<script setup lang="ts">
import {
  Check,
  Palette,
  Keyboard,
  Plug,
  X,
  ChevronsUpDown,
  Database,
  Puzzle,
  RefreshCw,
  ShieldCheck,
  SlidersHorizontal,
  Globe
} from '@lucide/vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useServicesStore } from '../../stores/services'
import { useSettingsStore } from '../../stores/settings'
import PermissionAuditPanel from './PermissionAuditPanel.vue'
import RagSettingsPanel from '../rag/RagSettingsPanel.vue'
import ExtensionsPanel from './ExtensionsPanel.vue'
import UpdatePanel from './UpdatePanel.vue'
import AppearancePanel from './AppearancePanel.vue'
import ShortcutPanel from './ShortcutPanel.vue'
import BrowserSettings from '../browser/BrowserSettings.vue'
import IntegrationPage from '../integrations/IntegrationPage.vue'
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
  { id: 'browser', title: '浏览器', group: '工作空间', icon: Globe },
  { id: 'appearance', title: '外观', group: '界面与交互', icon: Palette },
  { id: 'shortcuts', title: '快捷键', group: '界面与交互', icon: Keyboard },
  { id: 'updates', title: '关于与更新', group: '系统', icon: RefreshCw },
  ...integrationPages.map((page) => ({ ...page, icon: Plug }))
]
const navigationGroups = ['界面与交互', 'AI 与工具', '工作空间', '连接', '系统']
const settingsStore = useSettingsStore()
const servicesStore = useServicesStore()
const { canUseAi } = storeToRefs(servicesStore)

const {
  availableModels,
  isFetchingModels,
  isSettingsOpen,
  settings,
  apiKeyDraft,
  hasApiKey,
  isModelReady,
  isSavingSettings,
  modelFetchError,
  modelFetchStatus,
  settingsError
} = storeToRefs(settingsStore)

useDialogFocus(panelRef, isSettingsOpen, settingsStore.closeSettings)
const isModelMenuOpen = ref(false)
const modelPickerRef = ref<HTMLElement | null>(null)
const apiKeyInputRef = ref<HTMLInputElement | null>(null)
const activeTab = computed({
  get: () => ui.settingsPage,
  set: (value) => {
    ui.settingsPage = value
  }
})
const modelOptions = computed(() => {
  return [...new Set([settings.value.model, ...availableModels.value].filter(Boolean))]
})

onMounted(() => {
  document.addEventListener('pointerdown', handleDocumentPointerDown)
  document.addEventListener('keydown', handleDocumentKeydown)
})

onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', handleDocumentPointerDown)
  document.removeEventListener('keydown', handleDocumentKeydown)
})

// 设置面板关闭或模型列表被清空时，同时收起模型浮层。
watch([isSettingsOpen, availableModels], ([isOpen, models]) => {
  if (!isOpen || models.length === 0) {
    isModelMenuOpen.value = false
  }
})

// 保存设置并关闭面板。
async function handleSaveSettings(): Promise<void> {
  syncApiKeyInput()
  await settingsStore.saveSettings()

  if (!settingsError.value) {
    settingsStore.closeSettings()
  }
}

// 用户确认配置后，再主动请求供应商的模型列表。
function handleFetchModels(): void {
  syncApiKeyInput()
  settingsStore.fetchModels()
}

// 自动填充不一定触发 input 事件，提交前主动同步一次真实输入框值。
function syncApiKeyInput(): void {
  const apiKey = apiKeyInputRef.value?.value

  if (typeof apiKey === 'string' && apiKey !== apiKeyDraft.value) {
    settingsStore.updateApiKey(apiKey)
  }
}

// 从 input 事件里取出字符串值。
function getInputValue(event: Event): string {
  return (event.target as HTMLInputElement).value
}

// 打开或关闭 Settings 中的模型选择浮层。
function toggleModelMenu(): void {
  isModelMenuOpen.value = !isModelMenuOpen.value
}

// 更新当前模型并收起 Settings 模型浮层，最终由 Done 统一保存配置。
function selectModel(model: string): void {
  settingsStore.updateModel(model)
  isModelMenuOpen.value = false
}

// 点击模型控件之外的区域时收起浮层。
function handleDocumentPointerDown(event: PointerEvent): void {
  const target = event.target

  if (!(target instanceof Node) || modelPickerRef.value?.contains(target)) {
    return
  }

  isModelMenuOpen.value = false
}

// Escape 只关闭模型浮层，不会误关整个 Settings 面板。
function handleDocumentKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    isModelMenuOpen.value = false
  }
}

// 从 range 事件里取出数字值。
function getNumberValue(event: Event): number {
  return Number((event.target as HTMLInputElement).value)
}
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
          <div class="settings-content">
            <section v-if="activeTab === 'model'" class="settings-body">
              <label class="field">
                <span>API Key</span>
                <input
                  ref="apiKeyInputRef"
                  type="password"
                  :value="apiKeyDraft"
                  :placeholder="settings.hasApiKey ? '已保存，留空则继续使用后端密钥' : 'sk-...'"
                  @input="settingsStore.updateApiKey(getInputValue($event))"
                />
              </label>

              <label class="field">
                <span>服务地址</span>
                <input
                  type="text"
                  :value="settings.baseUrl"
                  placeholder="https://api.deepseek.com/v1"
                  @input="settingsStore.updateBaseUrl(getInputValue($event))"
                />
              </label>

              <div class="field">
                <div class="field-row">
                  <label for="model-name">模型</label>

                  <button
                    class="fetch-models-button"
                    type="button"
                    :disabled="
                      !canUseAi || !hasApiKey || !settings.baseUrl.trim() || isFetchingModels
                    "
                    @click="handleFetchModels"
                  >
                    <RefreshCw :class="{ spinning: isFetchingModels }" :size="13" />
                    {{ isFetchingModels ? '获取中...' : '获取模型' }}
                  </button>
                </div>

                <div v-if="availableModels.length" ref="modelPickerRef" class="model-picker">
                  <button
                    id="model-name"
                    class="model-trigger"
                    type="button"
                    aria-haspopup="listbox"
                    :aria-expanded="isModelMenuOpen"
                    :class="{ active: isModelMenuOpen }"
                    @click="toggleModelMenu"
                  >
                    <span>{{ settings.model || '选择模型' }}</span>
                    <ChevronsUpDown :size="15" />
                  </button>

                  <div
                    v-if="isModelMenuOpen"
                    class="settings-model-popover"
                    role="listbox"
                    aria-label="模型列表"
                  >
                    <div class="settings-model-popover-header">
                      <span>可用模型</span>
                      <small>{{ availableModels.length }}</small>
                    </div>

                    <div class="settings-model-options">
                      <button
                        v-for="model in modelOptions"
                        :key="model"
                        class="settings-model-option"
                        type="button"
                        role="option"
                        :aria-selected="model === settings.model"
                        :class="{ active: model === settings.model }"
                        @click="selectModel(model)"
                      >
                        <span>{{ model }}</span>
                        <Check v-if="model === settings.model" :size="15" />
                      </button>
                    </div>
                  </div>
                </div>

                <input
                  v-else
                  id="model-name"
                  type="text"
                  :value="settings.model"
                  placeholder="deepseek-chat"
                  @input="settingsStore.updateModel(getInputValue($event))"
                />

                <p v-if="modelFetchStatus" class="model-fetch-status">
                  {{ modelFetchStatus }}
                </p>
                <p v-if="modelFetchError" class="model-fetch-error" role="alert">
                  {{ modelFetchError }}
                </p>
              </div>

              <label class="field">
                <div class="field-row">
                  <span>温度</span>
                  <strong>{{ settings.temperature.toFixed(1) }}</strong>
                </div>

                <input
                  type="range"
                  min="0"
                  max="2"
                  step="0.1"
                  :value="settings.temperature"
                  @input="settingsStore.updateTemperature(getNumberValue($event))"
                />
              </label>

              <div class="status-card" :class="{ ready: isModelReady }">
                <span class="status-dot" />
                <p>
                  {{
                    isModelReady ? '模型配置已就绪。' : '需要先保存 API Key、Base URL 和模型名称。'
                  }}
                </p>
              </div>

              <p v-if="settingsError" class="error-text">
                {{ settingsError }}
              </p>
            </section>
            <PermissionAuditPanel v-else-if="activeTab === 'permissions'" />
            <RagSettingsPanel v-else-if="activeTab === 'rag'" />
            <ExtensionsPanel v-else-if="activeTab === 'extensions'" />
            <UpdatePanel v-else-if="activeTab === 'updates'" />
            <AppearancePanel v-else-if="activeTab === 'appearance'" />
            <ShortcutPanel v-else-if="activeTab === 'shortcuts'" />
            <BrowserSettings v-else-if="activeTab === 'browser'" />
            <IntegrationPage v-else :page-id="activeTab" embedded />

            <footer v-if="activeTab === 'model'" class="settings-footer">
              <button type="button" class="ghost-button" @click="settingsStore.resetSettings">
                重置
              </button>

              <button
                type="button"
                class="primary-button"
                :disabled="isSavingSettings"
                @click="handleSaveSettings"
              >
                {{ isSavingSettings ? '保存中…' : '保存' }}
              </button>
            </footer>
          </div>
        </div>
      </aside>
    </div>
  </Teleport>
</template>

<style scoped>
.error-text {
  margin: 0;
  color: var(--ui-danger);
  font-size: 13px;
  line-height: 1.5;
}

.primary-button:disabled {
  cursor: not-allowed;
  opacity: 0.55;
}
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

.settings-body {
  display: flex;
  min-height: 0;
  flex-direction: column;
  gap: 18px;
  overflow: auto;
  padding: 22px;
}

.field {
  display: grid;
  gap: 8px;
  min-width: 0;
}

.field span,
.field-row span,
.field-row label {
  color: var(--ui-text);
  font-size: 13px;
  font-weight: 700;
}

.fetch-models-button {
  display: inline-flex;
  min-height: 30px;
  align-items: center;
  gap: 6px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.3);
  border-radius: 8px;
  background: rgba(var(--ui-accent-rgb), 0.1);
  color: var(--ui-accent);
  cursor: pointer;
  font-size: 12px;
  font-weight: 750;
  padding: 0 10px;
}

.fetch-models-button:hover:not(:disabled) {
  border-color: rgba(var(--ui-accent-rgb), 0.58);
  background: rgba(var(--ui-accent-rgb), 0.16);
}

.fetch-models-button:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}

.spinning {
  animation: spin 800ms linear infinite;
}

.model-fetch-status,
.model-fetch-error {
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
}

.model-fetch-status {
  color: var(--ui-accent);
}

.model-fetch-error {
  color: var(--ui-danger);
}

.field input[type='text'],
.field input[type='password'] {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  height: 40px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.22);
  border-radius: 8px;
  background: var(--ui-bg);
  color: var(--ui-text);
  outline: none;
  padding: 0 12px;
}

.model-picker {
  position: relative;
  min-width: 0;
}

.model-trigger {
  display: grid;
  width: 100%;
  min-width: 0;
  min-height: 40px;
  grid-template-columns: minmax(0, 1fr) 20px;
  align-items: center;
  gap: 10px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.22);
  border-radius: 8px;
  background: var(--ui-bg);
  color: var(--ui-text);
  cursor: pointer;
  padding: 0 12px;
  text-align: left;
}

.model-trigger:hover,
.model-trigger.active {
  border-color: rgba(var(--ui-accent-rgb), 0.62);
  background: rgba(var(--ui-accent-rgb), 0.08);
}

.model-trigger span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.model-trigger svg {
  color: var(--ui-accent);
}

.settings-model-popover {
  position: absolute;
  top: calc(100% + 8px);
  right: 0;
  left: 0;
  z-index: 30;
  display: grid;
  gap: 6px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.3);
  border-radius: 10px;
  background:
    linear-gradient(180deg, rgba(var(--ui-accent-rgb), 0.08), transparent 90px), var(--ui-bg);
  box-shadow: 0 20px 48px rgba(0, 0, 0, 0.38);
  padding: 8px;
}

.settings-model-popover-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  color: var(--ui-muted);
  font-size: 11px;
  font-weight: 800;
  padding: 3px 8px 5px;
}

.settings-model-popover-header small {
  color: var(--ui-accent);
  font-size: 10px;
}

.settings-model-options {
  display: grid;
  max-height: 250px;
  gap: 3px;
  overflow: auto;
  overscroll-behavior: contain;
}

.settings-model-option {
  display: grid;
  min-height: 36px;
  min-width: 0;
  grid-template-columns: minmax(0, 1fr) 18px;
  align-items: center;
  gap: 8px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--ui-text);
  cursor: pointer;
  padding: 0 9px;
  text-align: left;
}

.settings-model-option:hover,
.settings-model-option.active {
  background: rgba(var(--ui-accent-rgb), 0.13);
  color: var(--ui-text);
}

.settings-model-option.active,
.settings-model-option svg {
  color: var(--ui-accent);
}

.settings-model-option span {
  overflow: hidden;
  font-size: 12px;
  font-weight: 750;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.field input:focus {
  border-color: rgba(var(--ui-accent-rgb), 0.72);
}

.field-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.field-row strong {
  color: var(--ui-accent);
  font-size: 13px;
}

.field input[type='range'] {
  width: 100%;
  accent-color: var(--ui-accent);
}

.status-card {
  display: flex;
  align-items: center;
  gap: 10px;
  border: 1px solid rgba(var(--ui-text-rgb), 0.08);
  border-radius: 10px;
  background: rgba(var(--ui-text-rgb), 0.04);
  padding: 12px;
}

.status-card.ready {
  border-color: rgba(var(--ui-accent-rgb), 0.32);
  background: rgba(var(--ui-accent-rgb), 0.1);
}

.status-dot {
  width: 8px;
  height: 8px;
  flex: 0 0 auto;
  border-radius: 999px;
  background: var(--ui-subtle);
}

.status-card.ready .status-dot {
  background: var(--ui-accent);
}

.status-card p {
  margin: 0;
  color: var(--ui-muted);
  font-size: 13px;
  line-height: 1.5;
}

.settings-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  border-top: 1px solid rgba(var(--ui-accent-rgb), 0.16);
  padding: 16px 22px;
}

.ghost-button,
.primary-button {
  height: 38px;
  border-radius: 8px;
  cursor: pointer;
  padding: 0 14px;
  font-weight: 750;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

.ghost-button {
  border: 1px solid rgba(var(--ui-accent-rgb), 0.24);
  background: transparent;
  color: var(--ui-text);
}

.primary-button {
  border: 0;
  background: var(--ui-accent);
  color: var(--ui-bg);
}

@media (max-width: 560px) {
  .settings-panel {
    width: 100%;
  }

  .settings-header,
  .settings-body,
  .settings-footer {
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
.settings-body {
  padding: 0;
  overflow: visible;
  flex: 0 0 auto;
  min-height: auto;
}
.settings-footer {
  padding: 18px 0 0;
  margin-top: 22px;
  border-top: 1px solid var(--ui-border);
  flex-shrink: 0;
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
