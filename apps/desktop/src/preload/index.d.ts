import { ElectronAPI } from '@electron-toolkit/preload'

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

export interface ListModelsRequest {
  apiKey: string
  baseUrl: string
}

export interface TextFileAttachment {
  name: string
  size: number
  content: string
}

export interface UikanaAPI {
  fileContext: {
    selectTextFile: () => Promise<TextFileAttachment | null>
  }

  llm: {
    listModels: (request: ListModelsRequest) => Promise<string[]>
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
