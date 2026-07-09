<script setup lang="ts">
import { storeToRefs } from 'pinia'
import { useSettingsStore } from '../../stores/settings'

const settingsStore = useSettingsStore()

const { isSettingsOpen, settings, isModelReady, isSavingSettings, settingsError } =
  storeToRefs(settingsStore)

// 保存设置并关闭面板。
async function handleSaveSettings(): Promise<void> {
  await settingsStore.saveSettings()

  if (!settingsError.value) {
    settingsStore.closeSettings()
  }
}
// 从 input 事件里取出字符串值。
function getInputValue(event: Event): string {
  return (event.target as HTMLInputElement).value
}

// 从 range 事件里取出数字值。
function getNumberValue(event: Event): number {
  return Number((event.target as HTMLInputElement).value)
}
</script>

<template>
  <div v-if="isSettingsOpen" class="settings-layer" @click.self="settingsStore.closeSettings">
    <aside class="settings-panel">
      <header class="settings-header">
        <div>
          <h2>Model Settings</h2>
          <p>Configure your OpenAI-compatible provider.</p>
        </div>

        <button
          type="button"
          class="primary-button"
          :disabled="isSavingSettings"
          @click="handleSaveSettings"
        >
          {{ isSavingSettings ? 'Saving...' : 'Done' }}
        </button>
      </header>

      <section class="settings-body">
        <label class="field">
          <span>API Key</span>
          <input
            type="password"
            :value="settings.apiKey"
            placeholder="sk-..."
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

        <label class="field">
          <span>Model</span>
          <input
            type="text"
            :value="settings.model"
            placeholder="deepseek-chat"
            @input="settingsStore.updateModel(getInputValue($event))"
          />
        </label>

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
            {{
              isModelReady
                ? 'Model configuration is ready.'
                : 'API Key, Base URL and Model are required.'
            }}
          </p>
          <p v-if="settingsError" class="error-text">
            {{ settingsError }}
          </p>
        </div>
      </section>

      <footer class="settings-footer">
        <button type="button" class="ghost-button" @click="settingsStore.resetSettings">
          Reset
        </button>

        <button type="button" class="primary-button" @click="settingsStore.closeSettings">
          Done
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
  box-sizing: border-box;
  display: grid;
  width: min(420px, 100%);
  height: 100%;
  min-width: 0;
  grid-template-rows: auto minmax(0, 1fr) auto;
  border-left: 1px solid rgba(187, 153, 85, 0.22);
  background: linear-gradient(180deg, rgba(187, 153, 85, 0.1), transparent 260px), #14161c;
  color: #f5efe2;
  box-shadow: -24px 0 60px rgba(0, 0, 0, 0.32);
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
.field-row span {
  color: #cfc5b5;
  font-size: 13px;
  font-weight: 700;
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
}
</style>
