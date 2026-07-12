import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

export interface ModelSettings {
  apiKey: string
  baseUrl: string
  model: string
  temperature: number
  availableModels: string[]
}

const defaultSettings: ModelSettings = {
  apiKey: '',
  baseUrl: 'https://api.deepseek.com/v1',
  model: 'deepseek-chat',
  temperature: 0.7,
  availableModels: []
}

export const useSettingsStore = defineStore('settings', () => {
  // 控制设置面板是否打开。
  const isSettingsOpen = ref(false)

  // 当前模型配置。现在会从 Electron 本地文件读取，也会保存到本地文件。
  const settings = ref<ModelSettings>({
    ...defaultSettings
  })

  // 标记配置是否正在从本地读取。
  const isLoadingSettings = ref(false)

  // 标记配置是否正在保存到本地。
  const isSavingSettings = ref(false)

  // 标记是否正在通过供应商接口获取模型列表。
  const isFetchingModels = ref(false)

  // 保存读取或保存时出现的错误信息。
  const settingsError = ref('')

  // 模型列表请求使用独立状态，避免覆盖配置文件读写错误。
  const modelFetchError = ref('')
  const modelFetchStatus = ref('')

  // Settings 与 Composer 共用这份模型列表。
  const availableModels = computed(() => settings.value.availableModels)

  // 判断用户是否已经填了 API Key。
  const hasApiKey = computed(() => {
    return settings.value.apiKey.trim().length > 0
  })

  // 判断当前配置是否具备调用模型的基本条件。
  const isModelReady = computed(() => {
    return (
      settings.value.apiKey.trim().length > 0 &&
      settings.value.baseUrl.trim().length > 0 &&
      settings.value.model.trim().length > 0
    )
  })

  // 从 Electron 主进程读取本地 settings.json。
  async function loadSettings(): Promise<void> {
    isLoadingSettings.value = true
    settingsError.value = ''

    try {
      settings.value = await window.api.settings.load()
    } catch (error) {
      settingsError.value = error instanceof Error ? error.message : '读取设置失败'
    } finally {
      isLoadingSettings.value = false
    }
  }

  // 通过 Electron 主进程保存 settings.json。
  // 注意：IPC 不能直接发送 Vue 响应式对象，所以这里先拷贝成普通对象。
  async function saveSettings(): Promise<void> {
    isSavingSettings.value = true
    settingsError.value = ''

    try {
      const plainSettings: ModelSettings = {
        apiKey: settings.value.apiKey,
        baseUrl: settings.value.baseUrl,
        model: settings.value.model,
        temperature: settings.value.temperature,
        availableModels: [...settings.value.availableModels]
      }

      settings.value = await window.api.settings.save(plainSettings)
    } catch (error) {
      settingsError.value = error instanceof Error ? error.message : '保存设置失败'
    } finally {
      isSavingSettings.value = false
    }
  }

  // 打开设置面板。
  function openSettings(): void {
    isSettingsOpen.value = true
  }

  // 关闭设置面板。
  function closeSettings(): void {
    isSettingsOpen.value = false
  }

  // 更新 API Key。
  function updateApiKey(apiKey: string): void {
    if (settings.value.apiKey !== apiKey) {
      settings.value.availableModels = []
    }

    settings.value.apiKey = apiKey
    modelFetchError.value = ''
    modelFetchStatus.value = ''
  }

  // 更新 Base URL。
  function updateBaseUrl(baseUrl: string): void {
    if (settings.value.baseUrl !== baseUrl) {
      settings.value.availableModels = []
    }

    settings.value.baseUrl = baseUrl
    modelFetchError.value = ''
    modelFetchStatus.value = ''
  }

  // 更新模型名称。
  function updateModel(model: string): void {
    settings.value.model = model
  }

  // 用户主动点击按钮后，通过 OpenAI-compatible /models 接口获取模型列表。
  async function fetchModels(): Promise<void> {
    const apiKey = settings.value.apiKey.trim()
    const baseUrl = settings.value.baseUrl.trim()

    if (!apiKey || !baseUrl || isFetchingModels.value) {
      modelFetchError.value = '请先填写 API Key 和 Base URL。'
      return
    }

    isFetchingModels.value = true
    modelFetchError.value = ''
    modelFetchStatus.value = ''

    try {
      const models = await window.api.llm.listModels({ apiKey, baseUrl })

      // 用户可能在请求期间修改供应商配置，旧响应不能覆盖新配置。
      if (!isCurrentModelRequest(apiKey, baseUrl)) {
        return
      }

      settings.value.availableModels = models

      if (!settings.value.model.trim()) {
        settings.value.model = models[0] ?? ''
      }

      modelFetchStatus.value = `已获取 ${models.length} 个模型。`
    } catch (error) {
      if (isCurrentModelRequest(apiKey, baseUrl)) {
        modelFetchError.value = getReadableErrorMessage(error, '获取模型失败')
      }
    } finally {
      isFetchingModels.value = false
    }
  }

  function isCurrentModelRequest(apiKey: string, baseUrl: string): boolean {
    return settings.value.apiKey.trim() === apiKey && settings.value.baseUrl.trim() === baseUrl
  }

  // 更新温度参数，范围限制在 0 到 2。
  function updateTemperature(temperature: number): void {
    settings.value.temperature = Math.min(2, Math.max(0, temperature))
  }

  // 恢复默认模型配置。注意：这里只改内存，点击 Done 后才会保存到本地。
  function resetSettings(): void {
    settings.value = {
      ...defaultSettings
    }
    modelFetchError.value = ''
    modelFetchStatus.value = ''
  }

  // 去掉 Electron IPC 的包装前缀，只把供应商返回的有效原因展示给用户。
  function getReadableErrorMessage(error: unknown, fallback: string): string {
    if (!(error instanceof Error)) {
      return fallback
    }

    const remoteErrorMarker = 'Error: '
    const markerIndex = error.message.lastIndexOf(remoteErrorMarker)

    return markerIndex >= 0
      ? error.message.slice(markerIndex + remoteErrorMarker.length)
      : error.message || fallback
  }

  return {
    isSettingsOpen,
    settings,
    isLoadingSettings,
    isSavingSettings,
    isFetchingModels,
    settingsError,
    modelFetchError,
    modelFetchStatus,
    availableModels,
    hasApiKey,
    isModelReady,
    loadSettings,
    saveSettings,
    openSettings,
    closeSettings,
    updateApiKey,
    updateBaseUrl,
    updateModel,
    fetchModels,
    updateTemperature,
    resetSettings
  }
})
