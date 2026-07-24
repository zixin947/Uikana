import { contextBridge, ipcRenderer } from 'electron'
import type { IpcRendererEvent } from 'electron'
import type {
  ServiceActionOut,
  ServiceRestartTarget,
  ServiceSupervisorSnapshot
} from '../main/services'
import type { UikanaUpdaterActionOut, UikanaUpdaterSnapshot } from '../main/updater'
import type { KnowledgeSourceSelection } from '../main/knowledgeSelection'

// Custom APIs for renderer
const api = {
  fileContext: {
    // 通过系统文件选择器选择单个文本文件，只返回路径、名称和大小。
    selectTextFile: () => ipcRenderer.invoke('file-context:select')
  },
  workspace: {
    // 通过系统目录选择器返回工作区路径和显示名称。
    selectDirectory: () => ipcRenderer.invoke('workspace:select-directory')
  },
  knowledge: {
    // 仅返回原生文件选择器确认过的知识来源元数据。
    selectFiles: (): Promise<KnowledgeSourceSelection[]> =>
      ipcRenderer.invoke('knowledge:select-files')
  },
  extensions: {
    // 通过系统选择器选择本地 Skill 包：SKILL.md 或包含 SKILL.md 的目录。
    selectSkillPackage: () => ipcRenderer.invoke('extensions:select-skill-package')
  },
  services: {
    getStatus: (): Promise<ServiceSupervisorSnapshot> => ipcRenderer.invoke('services:get-status'),
    restart: (target: ServiceRestartTarget): Promise<ServiceActionOut> =>
      ipcRenderer.invoke('services:restart', target),
    openLogs: (target: ServiceRestartTarget): Promise<ServiceActionOut> =>
      ipcRenderer.invoke('services:open-logs', target),
    onStatusChanged: (listener: (snapshot: ServiceSupervisorSnapshot) => void): (() => void) => {
      const wrapped = (_event: IpcRendererEvent, snapshot: ServiceSupervisorSnapshot): void => {
        listener(snapshot)
      }
      ipcRenderer.on('services:status-changed', wrapped)
      return () => ipcRenderer.removeListener('services:status-changed', wrapped)
    }
  },
  updater: {
    getStatus: (): Promise<UikanaUpdaterSnapshot> => ipcRenderer.invoke('updater:get-status'),
    check: (): Promise<UikanaUpdaterActionOut> => ipcRenderer.invoke('updater:check'),
    download: (): Promise<UikanaUpdaterActionOut> => ipcRenderer.invoke('updater:download'),
    install: (): Promise<UikanaUpdaterActionOut> => ipcRenderer.invoke('updater:install'),
    onStatusChanged: (listener: (snapshot: UikanaUpdaterSnapshot) => void): (() => void) => {
      const wrapped = (_event: IpcRendererEvent, snapshot: UikanaUpdaterSnapshot): void => {
        listener(snapshot)
      }
      ipcRenderer.on('updater:status-changed', wrapped)
      return () => ipcRenderer.removeListener('updater:status-changed', wrapped)
    }
  }
}

const electron = {
  process: {
    versions: process.versions
  }
}

// Use `contextBridge` APIs to expose Electron APIs to
// renderer only if context isolation is enabled, otherwise
// just add to the DOM global.
if (process.contextIsolated) {
  try {
    contextBridge.exposeInMainWorld('electron', electron)
    contextBridge.exposeInMainWorld('api', api)
  } catch (error) {
    console.error(error)
  }
} else {
  // @ts-ignore (define in dts)
  window.electron = electron
  // @ts-ignore (define in dts)
  window.api = api
}
