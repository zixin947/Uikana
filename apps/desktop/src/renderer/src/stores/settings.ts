import { computed, ref } from 'vue'
import { defineStore, storeToRefs } from 'pinia'
import { useServicesStore } from './services'
import { useInterfaceStore } from './interface'
import {
  modelChannels,
  type ChannelSettings,
  type ModelChannel,
  type ModelScope
} from '../lib/modelChannels'

export interface ModelSettings {
  hasApiKey: boolean
  baseUrl: string
  model: string
  temperature: number
  availableModels: string[]
  modelContextWindows: Record<string, number>
}

const defaultSettings: ModelSettings = {
  hasApiKey: false,
  baseUrl: 'https://api.deepseek.com/v1',
  model: 'deepseek-chat',
  temperature: 0.7,
  availableModels: [],
  modelContextWindows: {}
}

type SettingsResponse = Omit<ModelSettings, 'modelContextWindows'> & {
  modelContextWindows?: Record<string, number>
}

interface ModelsListResponse {
  models: string[]
}

interface ApiErrorResponse {
  message?: string
  detail?: unknown
}

const businessApiBaseUrl = 'http://127.0.0.1:8000'

export const useSettingsStore = defineStore('settings', () => {
  const servicesStore = useServicesStore()
  // 控制设置面板是否打开。
  const { isSettingsOpen } = storeToRefs(useInterfaceStore())

  // 当前模型配置来自 Python 业务 API，前端不长期保存明文 API Key。
  const settings = ref<ModelSettings>({
    ...defaultSettings
  })
  const channelSettings = ref<ChannelSettings>({
    channels: [],
    routes: { agent: null, chat: null }
  })
  let channelRead = 0
  let savedSettings = { ...defaultSettings }
  let contextWindowChanges: Record<string, number | null> = {}

  // 设置面板中的临时 API Key 输入值。
  const apiKeyDraft = ref('')

  // 标记配置是否正在从业务 API 读取。
  const isLoadingSettings = ref(false)

  // 标记配置是否正在保存到业务 API。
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

  // 判断后端是否已经保存了 API Key，或本次面板是否输入了待保存 Key。
  const hasApiKey = computed(() => {
    return settings.value.hasApiKey || apiKeyDraft.value.trim().length > 0
  })

  // 判断当前配置是否具备调用模型的基本条件。
  const isModelReady = computed(() => {
    return (
      settings.value.hasApiKey &&
      settings.value.baseUrl.trim().length > 0 &&
      settings.value.model.trim().length > 0
    )
  })

  function routeFor(scope: ModelScope): ModelChannel | undefined {
    return channelSettings.value.channels.find(
      (entry) => entry.id === channelSettings.value.routes[scope]
    )
  }

  async function loadChannels(): Promise<void> {
    const revision = ++channelRead
    const data = await modelChannels.list()
    if (revision === channelRead) channelSettings.value = data
  }

  // 从 Python 业务 API 读取设置。
  async function loadSettings(): Promise<void> {
    if (!servicesStore.canLoadBusinessData) return
    isLoadingSettings.value = true
    settingsError.value = ''

    try {
      servicesStore.assertBusinessReady()
      const response = await fetch(`${businessApiBaseUrl}/api/v1/settings`)
      const data = await parseJsonResponse<SettingsResponse>(response)

      applySavedSettings(data)
      apiKeyDraft.value = ''
      settingsError.value = ''
      clearModelFetchFeedback()
    } catch (error) {
      settingsError.value = getReadableErrorMessage(error, '读取设置失败')
    } finally {
      isLoadingSettings.value = false
    }
  }

  // 通过 Python 业务 API 保存设置；只有用户输入新 Key 时才提交 apiKey。
  async function saveSettings(): Promise<void> {
    if (!servicesStore.canLoadBusinessData) {
      settingsError.value = servicesStore.businessUnavailableMessage
      return
    }
    isSavingSettings.value = true
    settingsError.value = ''

    try {
      servicesStore.assertBusinessReady()
      const apiKey = apiKeyDraft.value.trim()
      const payload = {
        ...(apiKey ? { apiKey } : {}),
        ...(Object.keys(contextWindowChanges).length
          ? { modelContextWindows: contextWindowChanges }
          : {}),
        baseUrl: settings.value.baseUrl,
        model: settings.value.model,
        temperature: settings.value.temperature,
        availableModels: [...settings.value.availableModels]
      }

      const response = await fetch(`${businessApiBaseUrl}/api/v1/settings`, {
        method: 'PUT',
        headers: {
          'Content-Type': 'application/json'
        },
        body: JSON.stringify(payload)
      })
      const data = await parseJsonResponse<SettingsResponse>(response)

      applySavedSettings(data)
      apiKeyDraft.value = ''
      settingsError.value = ''
      clearModelFetchFeedback()
    } catch (error) {
      settingsError.value = getReadableErrorMessage(error, '保存设置失败')
    } finally {
      isSavingSettings.value = false
    }
  }

  // 打开设置面板。
  function openSettings(page?: string): void {
    if (page) useInterfaceStore().settingsPage = page
    settingsError.value = ''
    clearModelFetchFeedback()
    isSettingsOpen.value = true
    void loadSettings()
  }

  // 关闭设置面板。
  function closeSettings(): void {
    settings.value = { ...savedSettings }
    apiKeyDraft.value = ''
    contextWindowChanges = {}
    isSettingsOpen.value = false
  }

  // 更新本次设置面板中的临时 API Key，不写入长期前端状态。
  function updateApiKey(apiKey: string): void {
    if (apiKeyDraft.value !== apiKey) {
      settings.value.availableModels = []
    }

    apiKeyDraft.value = apiKey
    settingsError.value = ''
    modelFetchError.value = ''
    modelFetchStatus.value = ''
  }

  function clearModelFetchFeedback(): void {
    modelFetchError.value = ''
    modelFetchStatus.value = ''
  }

  // 更新 Base URL。
  function updateBaseUrl(baseUrl: string): void {
    if (settings.value.baseUrl !== baseUrl) {
      settings.value.availableModels = []
    }
    if (endpointKey(settings.value.baseUrl) !== endpointKey(baseUrl)) {
      settings.value.modelContextWindows = savedWindowsFor(baseUrl)
      contextWindowChanges = {}
    }

    settings.value.baseUrl = baseUrl
    settingsError.value = ''
    modelFetchError.value = ''
    modelFetchStatus.value = ''
  }

  // 更新模型名称。
  function updateModel(model: string): void {
    settings.value.model = model
    settingsError.value = ''
  }

  function addModel(model: string): void {
    const id = model.trim()
    if (!id) return
    if (!settings.value.availableModels.includes(id)) {
      settings.value.availableModels = [...settings.value.availableModels, id]
    }
    updateModel(id)
  }

  function updateModelContextWindow(model: string, tokens: number | null): void {
    const windows = settings.value.modelContextWindows
    const updated = tokens === null ? { ...windows } : { ...windows, [model]: tokens }
    if (tokens === null) delete updated[model]
    settings.value.modelContextWindows = updated
    contextWindowChanges = { ...contextWindowChanges, [model]: tokens }
    settingsError.value = ''
  }

  // 用户主动点击按钮后，通过 Python 业务 API 获取模型列表。
  async function fetchModels(): Promise<void> {
    const apiKey = apiKeyDraft.value.trim()
    const baseUrl = settings.value.baseUrl.trim()

    if (!servicesStore.canUseAi) {
      modelFetchError.value = servicesStore.aiUnavailableMessage
      return
    }

    if ((!apiKey && !settings.value.hasApiKey) || !baseUrl || isFetchingModels.value) {
      modelFetchError.value = '请先填写 API Key 和 Base URL。'
      return
    }

    isFetchingModels.value = true
    modelFetchError.value = ''
    modelFetchStatus.value = ''

    try {
      servicesStore.assertAiReady()
      const response = await fetch(`${businessApiBaseUrl}/api/v1/models/list`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json'
        },
        body: JSON.stringify({
          ...(apiKey ? { apiKey } : {}),
          baseUrl
        })
      })
      const { models } = await parseJsonResponse<ModelsListResponse>(response)

      // 用户可能在请求期间修改供应商配置，旧响应不能覆盖新配置。
      if (!isCurrentModelRequest(apiKey, baseUrl)) {
        return
      }

      settings.value.availableModels = [...new Set([...settings.value.availableModels, ...models])]

      if (
        settings.value.availableModels.length &&
        !settings.value.availableModels.includes(settings.value.model)
      ) {
        settings.value.model = settings.value.availableModels[0]
      }

      settingsError.value = ''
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
    return apiKeyDraft.value.trim() === apiKey && settings.value.baseUrl.trim() === baseUrl
  }

  // 更新温度参数，范围限制在 0 到 2。
  function updateTemperature(temperature: number): void {
    settings.value.temperature = Math.min(2, Math.max(0, temperature))
    settingsError.value = ''
  }

  // 恢复默认服务地址、模型和温度，点击保存后生效。
  function resetSettings(): void {
    settings.value = {
      ...defaultSettings,
      hasApiKey: savedSettings.hasApiKey,
      modelContextWindows: savedWindowsFor(defaultSettings.baseUrl)
    }
    contextWindowChanges = {}
    apiKeyDraft.value = ''
    settingsError.value = ''
    clearModelFetchFeedback()
  }

  function endpointKey(baseUrl: string): string {
    return baseUrl.trim().replace(/\/+$/, '')
  }

  function savedWindowsFor(baseUrl: string): Record<string, number> {
    return endpointKey(baseUrl) === endpointKey(savedSettings.baseUrl)
      ? savedSettings.modelContextWindows
      : {}
  }

  function applySavedSettings(data: SettingsResponse): void {
    savedSettings = normalizeSettingsResponse(data)
    settings.value = { ...savedSettings }
    contextWindowChanges = {}
  }

  function normalizeSettingsResponse(data: SettingsResponse): ModelSettings {
    return {
      hasApiKey: Boolean(data.hasApiKey),
      baseUrl: data.baseUrl || defaultSettings.baseUrl,
      model: data.model || defaultSettings.model,
      temperature: clampTemperature(data.temperature),
      availableModels: Array.isArray(data.availableModels)
        ? data.availableModels.filter((model): model is string => typeof model === 'string')
        : [],
      modelContextWindows: Object.fromEntries(
        Object.entries(data.modelContextWindows ?? {}).filter(
          ([, tokens]) => Number.isSafeInteger(tokens) && tokens > 0
        )
      )
    }
  }

  async function parseJsonResponse<T>(response: Response): Promise<T> {
    let data: unknown = null

    try {
      data = await response.json()
    } catch {
      data = null
    }

    if (!response.ok) {
      const apiError = data as ApiErrorResponse | null
      if (response.status === 502) throw new Error('服务请求失败，请稍后重试。')
      throw new Error(
        apiError?.message || apiError?.detail?.toString() || `请求失败：${response.status}`
      )
    }

    return data as T
  }

  function clampTemperature(temperature: number): number {
    return Math.min(2, Math.max(0, Number.isFinite(temperature) ? temperature : 0.7))
  }

  // 只把业务 API 返回的有效原因展示给用户。
  function getReadableErrorMessage(error: unknown, fallback: string): string {
    if (!(error instanceof Error)) {
      return fallback
    }

    if (isNetworkError(error)) {
      return `${fallback}：本地服务暂不可用，请稍后重试。`
    }

    const remoteErrorMarker = 'Error: '
    const markerIndex = error.message.lastIndexOf(remoteErrorMarker)

    return markerIndex >= 0
      ? error.message.slice(markerIndex + remoteErrorMarker.length)
      : error.message || fallback
  }

  function isNetworkError(error: Error): boolean {
    return error.name === 'TypeError' && /fetch|network|failed|load/i.test(error.message)
  }

  return {
    isSettingsOpen,
    settings,
    apiKeyDraft,
    isLoadingSettings,
    isSavingSettings,
    isFetchingModels,
    settingsError,
    modelFetchError,
    modelFetchStatus,
    availableModels,
    hasApiKey,
    isModelReady,
    channelSettings,
    routeFor,
    loadChannels,
    loadSettings,
    saveSettings,
    openSettings,
    closeSettings,
    updateApiKey,
    updateBaseUrl,
    updateModel,
    addModel,
    updateModelContextWindow,
    fetchModels,
    updateTemperature,
    resetSettings
  }
})
