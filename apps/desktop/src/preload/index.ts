import { contextBridge, ipcRenderer } from 'electron'
import { randomUUID } from 'crypto'
import { electronAPI } from '@electron-toolkit/preload'
import type { IpcRendererEvent } from 'electron'

interface StreamHandlers {
  onDelta: (delta: string) => void
}

let activeStreamId: string | null = null

// Custom APIs for renderer
const api = {
  settings: {
    // 从 Electron 主进程读取本地 settings.json。
    load: () => ipcRenderer.invoke('settings:load'),

    // 通过 Electron 主进程保存 settings.json。
    save: (settings: unknown) => ipcRenderer.invoke('settings:save', settings)
  },

  chat: {
    // 从 Electron 主进程读取本地 chat-data.json。
    load: () => ipcRenderer.invoke('chat:load'),

    // 通过 Electron 主进程保存 chat-data.json。
    save: (chatData: unknown) => ipcRenderer.invoke('chat:save', chatData)
  },

  fileContext: {
    // 通过系统文件选择器读取单个文本文件，渲染进程不能直接访问任意路径。
    selectTextFile: () => ipcRenderer.invoke('file-context:select')
  },

  llm: {
    // 使用当前供应商配置获取 OpenAI-compatible 模型列表。
    listModels: (request: unknown) => ipcRenderer.invoke('llm:list-models', request),

    // 通过 Electron 主进程调用大模型。
    chat: (request: unknown) => ipcRenderer.invoke('llm:chat', request),

    // 通过 Electron 主进程调用大模型流式输出。
    chatStream: (request: unknown, handlers: StreamHandlers) => {
      const streamId = randomUUID()
      activeStreamId = streamId

      return new Promise<void>((resolve, reject) => {
        let isSettled = false

        const handleDelta = (_event: IpcRendererEvent, payload: unknown): void => {
          if (!isStreamPayload(payload, streamId)) {
            return
          }

          if (typeof payload.delta === 'string') {
            handlers.onDelta(payload.delta)
          }
        }

        const handleDone = (_event: IpcRendererEvent, payload: unknown): void => {
          if (!isStreamPayload(payload, streamId)) {
            return
          }

          cleanup()
          isSettled = true
          resolve()
        }

        const handleError = (_event: IpcRendererEvent, payload: unknown): void => {
          if (!isStreamPayload(payload, streamId)) {
            return
          }

          cleanup()
          isSettled = true
          reject(
            new Error(typeof payload.message === 'string' ? payload.message : '模型流式调用失败')
          )
        }

        const cleanup = (): void => {
          ipcRenderer.removeListener('llm:chat-stream:delta', handleDelta)
          ipcRenderer.removeListener('llm:chat-stream:done', handleDone)
          ipcRenderer.removeListener('llm:chat-stream:error', handleError)

          if (activeStreamId === streamId) {
            activeStreamId = null
          }
        }

        ipcRenderer.on('llm:chat-stream:delta', handleDelta)
        ipcRenderer.on('llm:chat-stream:done', handleDone)
        ipcRenderer.on('llm:chat-stream:error', handleError)

        ipcRenderer.invoke('llm:chat-stream', { streamId, request }).catch((error) => {
          if (isSettled) {
            return
          }

          cleanup()
          isSettled = true
          reject(error instanceof Error ? error : new Error('模型流式调用失败'))
        })
      })
    },

    // 取消当前流式输出；真正的 abort 在主进程执行。
    abortChatStream: async () => {
      if (!activeStreamId) {
        return
      }

      await ipcRenderer.invoke('llm:chat-stream:abort', activeStreamId)
    }
  }
}

function isStreamPayload(payload: unknown, streamId: string): payload is Record<string, unknown> {
  return (
    typeof payload === 'object' &&
    payload !== null &&
    'streamId' in payload &&
    payload.streamId === streamId
  )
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
