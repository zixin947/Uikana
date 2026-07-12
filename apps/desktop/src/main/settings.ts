import { app, ipcMain } from 'electron'
import { mkdir, readFile, writeFile } from 'fs/promises'
import { join } from 'path'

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

// 获取 Uikana 的本地配置文件路径。
function getSettingsFilePath(): string {
  return join(app.getPath('userData'), 'settings.json')
}

// 读取本地模型配置。如果文件不存在，就返回默认配置。
async function loadSettings(): Promise<ModelSettings> {
  const settingsFilePath = getSettingsFilePath()

  try {
    const content = await readFile(settingsFilePath, 'utf-8')
    const parsed = JSON.parse(content) as Partial<ModelSettings>

    return {
      ...defaultSettings,
      ...parsed,
      availableModels: Array.isArray(parsed.availableModels)
        ? parsed.availableModels.filter((model): model is string => typeof model === 'string')
        : []
    }
  } catch {
    return {
      ...defaultSettings
    }
  }
}

// 保存模型配置到本地 settings.json。
async function saveSettings(settings: ModelSettings): Promise<ModelSettings> {
  const settingsFilePath = getSettingsFilePath()

  await mkdir(app.getPath('userData'), {
    recursive: true
  })

  await writeFile(settingsFilePath, JSON.stringify(settings, null, 2), 'utf-8')

  return settings
}

// 注册 settings 相关 IPC，让 renderer 可以安全读写本地配置。
export function registerSettingsIpc(): void {
  ipcMain.handle('settings:load', async () => {
    return loadSettings()
  })

  ipcMain.handle('settings:save', async (_, settings: ModelSettings) => {
    return saveSettings(settings)
  })
}
