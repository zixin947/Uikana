import { ElectronAPI } from '@electron-toolkit/preload'

export interface ModelSettings {
  apiKey: string
  baseUrl: string
  model: string
  temperature: number
}

export interface UikanaAPI {
  settings: {
    load: () => Promise<ModelSettings>
    save: (settings: ModelSettings) => Promise<ModelSettings>
  }
}

declare global {
  interface Window {
    electron: ElectronAPI
    api: UikanaAPI
  }
}
