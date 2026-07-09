import { app, ipcMain } from 'electron'
import { mkdir, readFile, writeFile } from 'fs/promises'
import { join } from 'path'

export type PersistedMessageRole = 'system' | 'user' | 'assistant'

export interface PersistedChatMessage {
  id: string
  role: PersistedMessageRole
  content: string
  createdAt: number
}

export interface PersistedConversation {
  id: string
  title: string
  createdAt: number
  updatedAt: number
}

export interface PersistedChatData {
  conversations: PersistedConversation[]
  messages: Record<string, PersistedChatMessage[]>
  activeConversationId: string
}

const defaultChatData: PersistedChatData = {
  conversations: [],
  messages: {},
  activeConversationId: ''
}

// 获取聊天数据文件路径。它位于 Electron userData 目录，不会进入 GitHub 仓库。
function getChatDataFilePath(): string {
  return join(app.getPath('userData'), 'chat-data.json')
}

// 把未知 JSON 修正成渲染进程可直接使用的聊天数据结构。
function normalizeChatData(data: Partial<PersistedChatData>): PersistedChatData {
  const conversations = Array.isArray(data.conversations) ? data.conversations : []
  const messages =
    data.messages && typeof data.messages === 'object' && !Array.isArray(data.messages)
      ? data.messages
      : {}
  const activeConversationId =
    typeof data.activeConversationId === 'string' ? data.activeConversationId : ''

  return {
    conversations,
    messages,
    activeConversationId
  }
}

// 读取本地聊天记录。如果文件不存在或损坏，就返回空数据。
async function loadChatData(): Promise<PersistedChatData> {
  const chatDataFilePath = getChatDataFilePath()

  try {
    const content = await readFile(chatDataFilePath, 'utf-8')
    const parsed = JSON.parse(content) as Partial<PersistedChatData>

    return normalizeChatData(parsed)
  } catch {
    return {
      ...defaultChatData
    }
  }
}

// 保存聊天记录到本地 chat-data.json。
async function saveChatData(chatData: PersistedChatData): Promise<PersistedChatData> {
  const chatDataFilePath = getChatDataFilePath()
  const normalizedChatData = normalizeChatData(chatData)

  await mkdir(app.getPath('userData'), {
    recursive: true
  })

  await writeFile(chatDataFilePath, JSON.stringify(normalizedChatData, null, 2), 'utf-8')

  return normalizedChatData
}

// 注册聊天持久化 IPC，让 renderer 可以安全读写本地聊天记录。
export function registerChatPersistenceIpc(): void {
  ipcMain.handle('chat:load', async () => {
    return loadChatData()
  })

  ipcMain.handle('chat:save', async (_, chatData: PersistedChatData) => {
    return saveChatData(chatData)
  })
}
