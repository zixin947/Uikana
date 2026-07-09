import { ElectronAPI } from '@electron-toolkit/preload'

export interface ModelSettings {
  apiKey: string
  baseUrl: string
  model: string
  temperature: number
}
export type LlmMessageRole = 'system' | 'user' | 'assistant'

export interface LlmMessage {
  role: LlmMessageRole
  content: string
}

export interface SendChatRequest {
  apiKey: string
  baseUrl: string
  model: string
  temperature: number
  messages: LlmMessage[]
}

export interface SendChatResponse {
  content: string
}

export interface ChatStreamHandlers {
  onDelta: (delta: string) => void
}

export interface UikanaAPI {
  settings: {
    load: () => Promise<ModelSettings>
    save: (settings: ModelSettings) => Promise<ModelSettings>
  }

  llm: {
    chat: (request: SendChatRequest) => Promise<SendChatResponse>
    chatStream: (request: SendChatRequest, handlers: ChatStreamHandlers) => Promise<void>
    abortChatStream: () => Promise<void>
  }
}

declare global {
  interface Window {
    electron: ElectronAPI
    api: UikanaAPI
  }
}
