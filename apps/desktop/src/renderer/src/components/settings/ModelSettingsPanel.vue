<script setup lang="ts">
import { Check, Plus, RefreshCw, Search } from '@lucide/vue'
import { storeToRefs } from 'pinia'
import { computed, ref, watch } from 'vue'
import { useServicesStore } from '../../stores/services'
import { useSettingsStore } from '../../stores/settings'

const store = useSettingsStore()
const { canUseAi } = storeToRefs(useServicesStore())
const {
  settings,
  availableModels,
  apiKeyDraft,
  hasApiKey,
  isLoadingSettings,
  isSavingSettings,
  isFetchingModels,
  modelFetchStatus,
  modelFetchError,
  settingsError
} = storeToRefs(store)

const apiKeyInput = ref<HTMLInputElement | null>(null)
const search = ref('')
const manualModel = ref('')
const windowText = ref('')
const modelOptions = computed(() => {
  const query = search.value.trim().toLowerCase()
  const models = [settings.value.model, ...availableModels.value].filter(Boolean)
  return [...new Set(models)].filter((model) => model.toLowerCase().includes(query))
})
const currentWindow = computed(() => windowFor(settings.value.model))
const windowValue = computed(() => {
  const text = windowText.value.trim()
  if (!text) return null
  const tokens = Number(text)
  return /^\d+$/.test(text) && Number.isSafeInteger(tokens) && tokens > 0 ? tokens : undefined
})

watch([() => settings.value.baseUrl, () => settings.value.model, currentWindow], syncWindow, {
  immediate: true
})

function windowFor(model: string): number | null {
  const windows = settings.value.modelContextWindows
  return Object.hasOwn(windows, model) ? windows[model] : null
}

function syncWindow(): void {
  windowText.value = currentWindow.value?.toString() ?? ''
}

function inputValue(event: Event): string {
  return (event.target as HTMLInputElement).value
}

function updateWindow(text: string): void {
  windowText.value = text
  const tokens = windowValue.value
  if (tokens !== undefined && tokens !== currentWindow.value) {
    store.updateModelContextWindow(settings.value.model, tokens)
  }
}

function addModel(event?: KeyboardEvent): void {
  if (event?.isComposing) return
  event?.preventDefault()
  if (!manualModel.value.trim()) return
  store.addModel(manualModel.value)
  manualModel.value = ''
  search.value = ''
}

function syncApiKey(): void {
  // 系统自动填充密码时可能不触发 input 事件。
  if (apiKeyInput.value && apiKeyInput.value.value !== apiKeyDraft.value) {
    store.updateApiKey(apiKeyInput.value.value)
  }
}

function fetchModels(): void {
  syncApiKey()
  void store.fetchModels()
}

function reset(): void {
  store.resetSettings()
  syncWindow()
  search.value = ''
  manualModel.value = ''
}

async function save(): Promise<void> {
  if (isLoadingSettings.value || isSavingSettings.value || windowValue.value === undefined) return
  syncApiKey()
  await store.saveSettings()
  if (!settingsError.value) store.closeSettings()
}
</script>

<template>
  <form class="model-settings" @submit.prevent="save">
    <div class="model-settings-scroll">
      <fieldset :disabled="isLoadingSettings || isSavingSettings" class="model-fields">
        <section class="model-card connection">
          <header class="card-header">
            <h3>服务连接</h3>
            <span class="secondary">OpenAI 兼容</span>
          </header>
          <div class="connection-fields">
            <label class="field">
              <span>服务地址</span>
              <input
                type="text"
                inputmode="url"
                spellcheck="false"
                placeholder="https://api.deepseek.com/v1"
                :value="settings.baseUrl"
                @input="store.updateBaseUrl(inputValue($event))"
              />
            </label>
            <label class="field">
              <span>API Key</span>
              <input
                ref="apiKeyInput"
                type="password"
                :placeholder="settings.hasApiKey ? '已保存' : '输入 API Key'"
                :value="apiKeyDraft"
                @input="store.updateApiKey(inputValue($event))"
              />
            </label>
          </div>
        </section>

        <section class="model-card">
          <header class="card-header">
            <h3>模型列表</h3>
            <button
              class="control-button"
              type="button"
              :disabled="!canUseAi || !hasApiKey || !settings.baseUrl.trim() || isFetchingModels"
              @click="fetchModels"
            >
              <RefreshCw :class="{ spinning: isFetchingModels }" :size="14" />
              {{ isFetchingModels ? '获取中…' : '获取模型' }}
            </button>
          </header>

          <label class="search-field">
            <Search :size="14" />
            <input v-model="search" type="search" aria-label="搜索模型" placeholder="搜索模型" />
          </label>
          <ul v-if="modelOptions.length" class="model-list" aria-label="可用模型">
            <li v-for="model in modelOptions" :key="model">
              <button
                type="button"
                class="model-option"
                :aria-pressed="model === settings.model"
                :title="model"
                @click="store.updateModel(model)"
              >
                <span class="model-name">{{ model }}</span>
                <Check v-if="model === settings.model" :size="15" aria-label="当前模型" />
              </button>
            </li>
          </ul>
          <p v-else class="secondary empty-list">没有匹配的模型</p>

          <div class="manual-model">
            <input
              v-model="manualModel"
              type="text"
              spellcheck="false"
              aria-label="模型 ID"
              placeholder="手动输入模型 ID"
              @keydown.enter="addModel($event)"
            />
            <button
              type="button"
              class="control-button"
              :disabled="!manualModel.trim()"
              @click="addModel()"
            >
              <Plus :size="14" />
              添加
            </button>
          </div>
          <p v-if="modelFetchError" class="error" role="alert">{{ modelFetchError }}</p>
          <p v-else-if="modelFetchStatus" class="secondary" role="status">{{ modelFetchStatus }}</p>
        </section>

        <section class="model-card">
          <header class="card-header">
            <h3>模型参数</h3>
            <span class="secondary model-name" :title="settings.model">{{ settings.model }}</span>
          </header>
          <div class="field">
            <div class="parameter-label">
              <label for="context-window">上下文窗口</label>
              <button v-if="windowText" class="text-button" type="button" @click="updateWindow('')">
                恢复自动
              </button>
            </div>
            <div class="context-limit">
              <input
                id="context-window"
                type="text"
                inputmode="numeric"
                :value="windowText"
                :aria-invalid="windowValue === undefined"
                :aria-describedby="
                  windowValue === undefined ? 'context-window-error' : 'context-window-help'
                "
                placeholder="自动"
                @input="updateWindow(inputValue($event))"
              />
              <span class="secondary">tokens</span>
            </div>
            <p
              v-if="windowValue === undefined"
              id="context-window-error"
              class="error"
              role="alert"
            >
              请输入有效的正整数。
            </p>
            <p v-else id="context-window-help" class="secondary">
              留空时自动估算。此值用于令牌预算和上下文压缩，实际容量以模型服务为准。
            </p>
          </div>
          <label class="field temperature">
            <span class="parameter-label">
              <span>温度</span>
              <span class="secondary">{{ settings.temperature.toFixed(1) }}</span>
            </span>
            <input
              type="range"
              min="0"
              max="2"
              step="0.1"
              :value="settings.temperature"
              @input="store.updateTemperature(Number(inputValue($event)))"
            />
          </label>
        </section>
      </fieldset>
    </div>

    <footer class="model-footer">
      <p v-if="settingsError" class="error save-error" role="alert">{{ settingsError }}</p>
      <button
        type="button"
        class="control-button"
        :disabled="isLoadingSettings || isSavingSettings"
        @click="reset"
      >
        重置
      </button>
      <button
        type="submit"
        class="control-button save-button"
        :disabled="isLoadingSettings || isSavingSettings || windowValue === undefined"
      >
        {{ isSavingSettings ? '保存中…' : '保存' }}
      </button>
    </footer>
  </form>
</template>

<style scoped>
.model-settings {
  container-type: inline-size;
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;
}

.model-settings-scroll {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 22px;
}

.model-fields {
  display: grid;
  gap: 14px;
  margin: 0;
  min-width: 0;
  padding: 0;
  border: 0;
}

.model-card {
  display: grid;
  align-content: start;
  gap: 12px;
  min-width: 0;
  padding: 14px;
  border: 1px solid var(--ui-border);
  border-radius: var(--ui-radius);
  background: var(--ui-surface);
}

.card-header,
.parameter-label,
.manual-model {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.card-header h3 {
  flex-shrink: 0;
  margin: 0;
  font-size: 14px;
  font-weight: 650;
}

.connection-fields,
.field {
  display: grid;
  gap: 6px;
  min-width: 0;
}

.connection-fields {
  gap: 12px;
}

.model-card,
.model-footer {
  font-size: 13px;
}

.model-card input:not([type='range']) {
  width: 100%;
  min-width: 0;
  height: 34px;
  padding: 0 9px;
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  background: var(--ui-bg);
  color: var(--ui-text);
  font: inherit;
}

.model-card input::placeholder {
  color: var(--ui-muted);
}

input:focus-visible,
button:focus-visible {
  outline: 2px solid var(--ui-accent);
  outline-offset: 2px;
}

.model-card input[aria-invalid='true'] {
  border-color: var(--ui-danger);
}

.search-field,
.context-limit {
  position: relative;
  display: flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
}

.search-field svg {
  position: absolute;
  left: 9px;
  pointer-events: none;
  color: var(--ui-muted);
}

.search-field input:not([type='range']) {
  padding-left: 29px;
}

.context-limit input {
  font-variant-numeric: tabular-nums;
}

.model-list {
  display: grid;
  gap: 2px;
  max-height: 152px;
  overflow: auto;
  margin: 0;
  padding: 3px;
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  list-style: none;
}

.model-option {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  width: 100%;
  min-height: 32px;
  padding: 4px 7px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--ui-text);
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.model-option:hover,
.model-option[aria-pressed='true'] {
  background: var(--ui-accent-soft);
}

.model-option svg {
  flex-shrink: 0;
}

.model-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.secondary,
.error {
  margin: 0;
  color: var(--ui-muted);
  font-size: 12px;
  line-height: 1.5;
}

.error {
  color: var(--ui-danger);
  overflow-wrap: anywhere;
}

.empty-list {
  padding: 10px 8px;
}

.control-button,
.text-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  gap: 5px;
  padding: 0 10px;
  min-height: 32px;
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  background: var(--ui-bg);
  color: var(--ui-text);
  font: inherit;
  cursor: pointer;
  white-space: nowrap;
}

.control-button:hover:not(:disabled) {
  background: var(--ui-hover);
}

.text-button {
  min-height: 24px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--ui-secondary);
  font-size: 12px;
}

.text-button:hover {
  text-decoration: underline;
}

.temperature input {
  width: 100%;
  margin: 0;
  accent-color: var(--ui-accent);
}

.model-footer {
  display: flex;
  flex-wrap: wrap;
  flex-shrink: 0;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  padding: 12px 22px;
  border-top: 1px solid var(--ui-border);
}

.save-error {
  flex: 1 1 220px;
}

.save-button,
.save-button:hover:not(:disabled) {
  background: var(--ui-accent);
  color: var(--ui-on-accent);
}

button:disabled {
  opacity: 0.55;
  cursor: default;
}

@container (min-width: 680px) {
  .model-fields {
    grid-template-columns: minmax(0, 1.08fr) minmax(0, 1fr);
    align-items: start;
  }

  .connection {
    grid-column: 1 / -1;
  }

  .connection-fields {
    grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr);
  }
}

@container (max-width: 420px) {
  .model-settings-scroll,
  .model-footer {
    padding: 12px;
  }
}

@media (prefers-reduced-motion: no-preference) {
  .spinning {
    animation: spin 0.85s linear infinite;
  }
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
