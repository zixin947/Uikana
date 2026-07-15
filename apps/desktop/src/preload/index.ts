import { contextBridge, ipcRenderer } from 'electron'
import { electronAPI } from '@electron-toolkit/preload'

// Custom APIs for renderer
const api = {
  fileContext: {
    // 通过系统文件选择器选择单个文本文件，只返回路径、名称和大小。
    selectTextFile: () => ipcRenderer.invoke('file-context:select')
  },
  workspace: {
    // 通过系统目录选择器返回工作区路径和显示名称。
    selectDirectory: () => ipcRenderer.invoke('workspace:select-directory')
  }
}

// Use `contextBridge` APIs to expose Electron APIs to
// renderer only if context isolation is enabled, otherwise
// just add to the DOM global.
if (process.contextIsolated) {
  try {
    contextBridge.exposeInMainWorld('electron', electronAPI)
    contextBridge.exposeInMainWorld('api', api)
  } catch (error) {
    console.error(error)
  }
} else {
  // @ts-ignore (define in dts)
  window.electron = electronAPI
  // @ts-ignore (define in dts)
  window.api = api
}
