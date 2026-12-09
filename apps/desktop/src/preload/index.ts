import { contextBridge, ipcRenderer } from 'electron'
import type { IpcRendererEvent } from 'electron'
import type {
  ServiceActionOut,
  ServiceRestartTarget,
  ServiceSupervisorSnapshot
} from '../main/services'
import type { UikanaUpdaterActionOut, UikanaUpdaterSnapshot } from '../main/updater'
import type { KnowledgeSourceSelection } from '../main/knowledgeSelection'
import type { BrowserAPI, BrowserShortcut, BrowserSnapshot } from './browserTypes'
import type { WindowChromeAPI, WindowChromeState } from './windowChromeTypes'
import type { TerminalAPI } from './terminalTypes'
import type { OrganizerAPI } from './organizerTypes'
import type { DesktopFeaturesAPI } from './desktopFeatureTypes'

const windowChrome: WindowChromeAPI = {
  getState: () => ipcRenderer.invoke('window:get-chrome-state'),
  setTheme: (theme) => ipcRenderer.invoke('window:set-theme', theme),
  onStateChanged: (listener) => {
    const wrapped = (_event: IpcRendererEvent, state: WindowChromeState): void => listener(state)
    ipcRenderer.on('window:chrome-state-changed', wrapped)
    return () => ipcRenderer.removeListener('window:chrome-state-changed', wrapped)
  }
}

const browser: BrowserAPI = {
  getState: (): Promise<BrowserSnapshot> => ipcRenderer.invoke('browser:get-state'),
  createTab: (url) => ipcRenderer.invoke('browser:create-tab', url),
  restoreTabs: (tabs, selected) => ipcRenderer.invoke('browser:restore-tabs', tabs, selected),
  selectTab: (id) => ipcRenderer.invoke('browser:select-tab', id),
  closeTab: (id) => ipcRenderer.invoke('browser:close-tab', id),
  navigate: (id, url) => ipcRenderer.invoke('browser:navigate', id, url),
  back: (id) => ipcRenderer.invoke('browser:back', id),
  forward: (id) => ipcRenderer.invoke('browser:forward', id),
  reload: (id) => ipcRenderer.invoke('browser:reload', id),
  stop: (id) => ipcRenderer.invoke('browser:stop', id),
  openExternal: (id) => ipcRenderer.invoke('browser:open-external', id),
  cancelDownload: (id) => ipcRenderer.invoke('browser:cancel-download', id),
  openDownload: (id) => ipcRenderer.invoke('browser:open-download', id),
  showDownload: (id) => ipcRenderer.invoke('browser:show-download', id),
  setZoom: (id, factor) => ipcRenderer.invoke('browser:set-zoom', id, factor),
  find: (id, query, direction) => ipcRenderer.invoke('browser:find', id, query, direction),
  setSurface: (surface) => ipcRenderer.invoke('browser:set-surface', surface),
  onStateChanged: (listener) => {
    const wrapped = (_event: IpcRendererEvent, state: BrowserSnapshot): void => listener(state)
    ipcRenderer.on('browser:state-changed', wrapped)
    return () => ipcRenderer.removeListener('browser:state-changed', wrapped)
  },
  onShortcut: (listener) => {
    const wrapped = (_event: IpcRendererEvent, value: BrowserShortcut): void => listener(value)
    ipcRenderer.on('browser:shortcut', wrapped)
    return () => ipcRenderer.removeListener('browser:shortcut', wrapped)
  }
}

// Custom APIs for renderer
const api = {
  browser,
  desktop: {
    state: () => ipcRenderer.invoke('desktop:state'),
    saveShortcut: (enabled, accelerator) =>
      ipcRenderer.invoke('desktop:save-shortcut', enabled, accelerator),
    countUnread: (count) => ipcRenderer.invoke('desktop:count-unread', count),
    sources: () => ipcRenderer.invoke('desktop:screenshot-sources'),
    capture: (source) => ipcRenderer.invoke('desktop:screenshot', source),
    onQuickTask: (listener) => {
      const wrapped = (_event: IpcRendererEvent, request: number): void => listener(request)
      ipcRenderer.on('desktop:quick-task', wrapped)
      return () => ipcRenderer.removeListener('desktop:quick-task', wrapped)
    },
    takeOpenRequest: () => ipcRenderer.invoke('desktop:take-open-request'),
    onOpenRequest: (listener) => {
      const wrapped = (): void => listener()
      ipcRenderer.on('desktop:open-request', wrapped)
      return () => ipcRenderer.removeListener('desktop:open-request', wrapped)
    }
  } satisfies DesktopFeaturesAPI,
  organizer: {
    status: (kind) => ipcRenderer.invoke('organizer:status', kind),
    authorize: (kind) => ipcRenderer.invoke('organizer:authorize', kind),
    bind: (kind, calendarId, groupId) =>
      ipcRenderer.invoke('organizer:bind', kind, calendarId, groupId),
    sync: (kind) => ipcRenderer.invoke('organizer:sync', kind)
  } satisfies OrganizerAPI,
  terminal: {
    start: (conversationId, size) => ipcRenderer.invoke('terminal:start', conversationId, size),
    read: (id, after) => ipcRenderer.invoke('terminal:read', id, after),
    write: (id, text) => ipcRenderer.invoke('terminal:write', id, text),
    resize: (id, size) => ipcRenderer.invoke('terminal:resize', id, size),
    close: (id) => ipcRenderer.invoke('terminal:close', id),
    rerun: (conversationId, runId, taskId, size) =>
      ipcRenderer.invoke('terminal:rerun', conversationId, runId, taskId, size)
  } satisfies TerminalAPI,
  windowChrome,
  vault: {
    discover: () => ipcRenderer.invoke('vault:discover'),
    selectCandidate: (candidateId: string) =>
      ipcRenderer.invoke('vault:select-candidate', candidateId),
    selectDirectory: () => ipcRenderer.invoke('vault:select-directory'),
    getAccess: () => ipcRenderer.invoke('vault:get-access')
  },
  fileContext: {
    // 通过系统文件选择器选择单个文本文件，只返回路径、名称和大小。
    selectTextFile: () => ipcRenderer.invoke('file-context:select'),
    selectImageFiles: () => ipcRenderer.invoke('file-context:select-images'),
    saveMarkdown: (name: string, content: string) =>
      ipcRenderer.invoke('file-context:save-markdown', name, content)
  },
  workspace: {
    // 通过系统目录选择器返回工作区路径和显示名称。
    selectDirectory: () => ipcRenderer.invoke('workspace:select-directory'),
    // 在系统文件管理器中显示工作区里的文件或目录。
    revealPath: (path: string): Promise<boolean> =>
      ipcRenderer.invoke('workspace:reveal-path', path)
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
    platform: process.platform,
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
