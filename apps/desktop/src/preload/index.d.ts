import { ElectronAPI } from '@electron-toolkit/preload'

export interface SelectedTextFile {
  path: string
  name: string
  size: number
}

export interface WorkspaceSelection {
  path: string
  name?: string
}

export interface UikanaAPI {
  fileContext: {
    selectTextFile: () => Promise<SelectedTextFile | null>
  }
  workspace: {
    selectDirectory: () => Promise<WorkspaceSelection | null>
  }
}

declare global {
  interface Window {
    electron: ElectronAPI
    api: UikanaAPI
  }
}
