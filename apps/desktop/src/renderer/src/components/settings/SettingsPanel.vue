<script setup lang="ts">
import {
  Check,
  ChevronsUpDown,
  Database,
  Puzzle,
  RefreshCw,
  ShieldCheck,
  SlidersHorizontal
} from '@lucide/vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useServicesStore } from '../../stores/services'
import { useSettingsStore } from '../../stores/settings'
import PermissionAuditPanel from './PermissionAuditPanel.vue'
import RagSettingsPanel from '../rag/RagSettingsPanel.vue'
import ExtensionsPanel from './ExtensionsPanel.vue'
import UpdatePanel from './UpdatePanel.vue'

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

const isModelMenuOpen = ref(false)
const modelPickerRef = ref<HTMLElement | null>(null)
const apiKeyInputRef = ref<HTMLInputElement | null>(null)
const activeTab = ref<'model' | 'permissions' | 'rag' | 'extensions' | 'updates'>('model')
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
  if (!isOpen) activeTab.value = 'model'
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
  <div v-if="isSettingsOpen" class="settings-layer" @click.self="settingsStore.closeSettings">
    <aside class="settings-panel" :class="{ wide: activeTab !== 'model' }">
      <header class="settings-header">
        <div>
          <h2>设置</h2>
          <p>
            {{
              activeTab === 'model'
                ? '配置模型服务。'
                : activeTab === 'permissions'
                  ? '管理工具权限与安全审计。'
                  : activeTab === 'rag'
                    ? '配置本地优先知识检索。'
                    : activeTab === 'extensions'
                      ? '管理全局 Agent 扩展与当前会话例外。'
                      : '检查并安装 Uikana 新版本。'
            }}
          </p>
        </div>

        <button type="button" class="icon-button" @click="settingsStore.closeSettings">×</button>
      </header>

      <nav class="settings-tabs" aria-label="设置分类">
        <button
          type="button"
          :class="{ active: activeTab === 'model' }"
          @click="activeTab = 'model'"
        >
          <SlidersHorizontal :size="15" />
          模型设置
        </button>
        <button
          type="button"
          :class="{ active: activeTab === 'permissions' }"
          @click="activeTab = 'permissions'"
        >
          <ShieldCheck :size="15" />
          权限与审计
        </button>
        <button type="button" :class="{ active: activeTab === 'rag' }" @click="activeTab = 'rag'">
          <Database :size="15" />
          知识库
        </button>
        <button
          type="button"
          :class="{ active: activeTab === 'extensions' }"
          @click="activeTab = 'extensions'"
        >
          <Puzzle :size="15" />
          Agent 扩展
        </button>
        <button
          type="button"
          :class="{ active: activeTab === 'updates' }"
          @click="activeTab = 'updates'"
        >
          <RefreshCw :size="15" />
          软件更新
        </button>
      </nav>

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
          <span>Base URL</span>
          <input
            type="text"
            :value="settings.baseUrl"
            placeholder="https://api.deepseek.com/v1"
            @input="settingsStore.updateBaseUrl(getInputValue($event))"
          />
        </label>

        <div class="field">
          <div class="field-row">
            <label for="model-name">Model</label>

            <button
              class="fetch-models-button"
              type="button"
              :disabled="!canUseAi || !hasApiKey || !settings.baseUrl.trim() || isFetchingModels"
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
            <span>Temperature</span>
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
            {{ isModelReady ? '模型配置已就绪。' : '需要先保存 API Key、Base URL 和模型名称。' }}
          </p>
        </div>

        <p v-if="settingsError" class="error-text">
          {{ settingsError }}
        </p>
      </section>
      <PermissionAuditPanel v-else-if="activeTab === 'permissions'" />
      <RagSettingsPanel v-else-if="activeTab === 'rag'" />
      <ExtensionsPanel v-else-if="activeTab === 'extensions'" />
      <UpdatePanel v-else />

      <footer v-if="activeTab === 'model'" class="settings-footer">
        <button type="button" class="ghost-button" @click="settingsStore.resetSettings">
          Reset
        </button>

        <button
          type="button"
          class="primary-button"
          :disabled="isSavingSettings"
          @click="handleSaveSettings"
        >
          {{ isSavingSettings ? 'Saving...' : 'Done' }}
        </button>
      </footer>
    </aside>
  </div>
</template>

<style scoped>
.error-text {
  margin: 0;
  color: #ffb4a8;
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
  background: rgba(6, 7, 10, 0.46);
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
  border-left: 1px solid rgba(187, 153, 85, 0.22);
  background: linear-gradient(180deg, rgba(187, 153, 85, 0.1), transparent 260px), #14161c;
  color: #f5efe2;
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
  border-bottom: 1px solid rgba(187, 153, 85, 0.16);
  padding: 22px;
}

.settings-header h2 {
  margin: 0;
  font-size: 18px;
  letter-spacing: 0;
}

.settings-header p {
  margin: 6px 0 0;
  color: #9d9483;
  font-size: 13px;
  line-height: 1.5;
}

.icon-button {
  display: grid;
  width: 34px;
  height: 34px;
  flex: 0 0 auto;
  place-items: center;
  border: 1px solid rgba(187, 153, 85, 0.24);
  border-radius: 8px;
  background: rgba(187, 153, 85, 0.08);
  color: #f5efe2;
  cursor: pointer;
  font-size: 20px;
}

.settings-tabs {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 6px;
  border-bottom: 1px solid rgba(187, 153, 85, 0.14);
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
  color: #9d9483;
  cursor: pointer;
  font-weight: 700;
  font-size: 12px;
}

.settings-tabs button.active {
  border-color: rgba(187, 153, 85, 0.26);
  background: rgba(187, 153, 85, 0.11);
  color: #e4ca88;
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
  color: #cfc5b5;
  font-size: 13px;
  font-weight: 700;
}

.fetch-models-button {
  display: inline-flex;
  min-height: 30px;
  align-items: center;
  gap: 6px;
  border: 1px solid rgba(187, 153, 85, 0.3);
  border-radius: 8px;
  background: rgba(187, 153, 85, 0.1);
  color: #dcc58f;
  cursor: pointer;
  font-size: 12px;
  font-weight: 750;
  padding: 0 10px;
}

.fetch-models-button:hover:not(:disabled) {
  border-color: rgba(187, 153, 85, 0.58);
  background: rgba(187, 153, 85, 0.16);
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
  color: #bb9955;
}

.model-fetch-error {
  color: #ffb4a8;
}

.field input[type='text'],
.field input[type='password'] {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  height: 40px;
  border: 1px solid rgba(187, 153, 85, 0.22);
  border-radius: 8px;
  background: #101218;
  color: #f5efe2;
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
  border: 1px solid rgba(187, 153, 85, 0.22);
  border-radius: 8px;
  background: #101218;
  color: #f5efe2;
  cursor: pointer;
  padding: 0 12px;
  text-align: left;
}

.model-trigger:hover,
.model-trigger.active {
  border-color: rgba(187, 153, 85, 0.62);
  background: rgba(187, 153, 85, 0.08);
}

.model-trigger span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.model-trigger svg {
  color: #bb9955;
}

.settings-model-popover {
  position: absolute;
  top: calc(100% + 8px);
  right: 0;
  left: 0;
  z-index: 30;
  display: grid;
  gap: 6px;
  border: 1px solid rgba(187, 153, 85, 0.3);
  border-radius: 10px;
  background: linear-gradient(180deg, rgba(187, 153, 85, 0.08), transparent 90px), #17191f;
  box-shadow: 0 20px 48px rgba(0, 0, 0, 0.38);
  padding: 8px;
}

.settings-model-popover-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  color: #a79e90;
  font-size: 11px;
  font-weight: 800;
  padding: 3px 8px 5px;
}

.settings-model-popover-header small {
  color: #bb9955;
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
  color: #d8d0c2;
  cursor: pointer;
  padding: 0 9px;
  text-align: left;
}

.settings-model-option:hover,
.settings-model-option.active {
  background: rgba(187, 153, 85, 0.13);
  color: #f5efe2;
}

.settings-model-option.active,
.settings-model-option svg {
  color: #bb9955;
}

.settings-model-option span {
  overflow: hidden;
  font-size: 12px;
  font-weight: 750;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.field input:focus {
  border-color: rgba(187, 153, 85, 0.72);
}

.field-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.field-row strong {
  color: #bb9955;
  font-size: 13px;
}

.field input[type='range'] {
  width: 100%;
  accent-color: #bb9955;
}

.status-card {
  display: flex;
  align-items: center;
  gap: 10px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.04);
  padding: 12px;
}

.status-card.ready {
  border-color: rgba(187, 153, 85, 0.32);
  background: rgba(187, 153, 85, 0.1);
}

.status-dot {
  width: 8px;
  height: 8px;
  flex: 0 0 auto;
  border-radius: 999px;
  background: #8d8576;
}

.status-card.ready .status-dot {
  background: #bb9955;
}

.status-card p {
  margin: 0;
  color: #c9c2b6;
  font-size: 13px;
  line-height: 1.5;
}

.settings-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  border-top: 1px solid rgba(187, 153, 85, 0.16);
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
  border: 1px solid rgba(187, 153, 85, 0.24);
  background: transparent;
  color: #f5efe2;
}

.primary-button {
  border: 0;
  background: #bb9955;
  color: #111318;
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
</style>
