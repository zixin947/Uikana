import { ElectronAPI } from '@electron-toolkit/preload'

export interface ModelSettings {
  apiKey: string
  baseUrl: string
  model: string
  temperature: number
  availableModels: string[]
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

export interface ListModelsRequest {
  apiKey: string
  baseUrl: string
}

export interface PersistedChatData {
  conversations: PersistedConversation[]
  messages: Record<string, PersistedChatMessage[]>
  activeConversationId: string
}

export interface PersistedConversation {
  id: string
  title: string
  createdAt: number
  updatedAt: number
}

export interface PersistedChatMessage {
  id: string
  role: LlmMessageRole
  content: string
  createdAt: number
  attachments?: TextFileAttachment[]
}

export interface TextFileAttachment {
  name: string
  size: number
  content: string
}

export interface UikanaAPI {
  settings: {
    load: () => Promise<ModelSettings>
    save: (settings: ModelSettings) => Promise<ModelSettings>
  }

  chat: {
    load: () => Promise<PersistedChatData>
    save: (chatData: PersistedChatData) => Promise<PersistedChatData>
  }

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
