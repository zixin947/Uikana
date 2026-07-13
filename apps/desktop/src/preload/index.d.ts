import { ElectronAPI } from '@electron-toolkit/preload'

export interface SelectedTextFile {
  path: string
  name: string
  size: number
}

export interface UikanaAPI {
  fileContext: {
    selectTextFile: () => Promise<SelectedTextFile | null>
  }
}

declare global {
  interface Window {
    electron: ElectronAPI
    api: UikanaAPI
  }
}
