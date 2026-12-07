import { defineStore } from 'pinia'
import { reactive } from 'vue'
import type { DesktopTerminal } from '../../../preload/terminalTypes'

export const useTerminalsStore = defineStore('terminals', () => {
  const byConversation = reactive<Record<string, DesktopTerminal>>({})

  async function register(terminal: DesktopTerminal): Promise<void> {
    const previous = byConversation[terminal.conversationId]
    byConversation[terminal.conversationId] = terminal
    if (previous && previous.id !== terminal.id) {
      await window.api.terminal.close(previous.id).catch(() => {})
    }
  }

  async function remove(conversationId: string): Promise<void> {
    const terminal = byConversation[conversationId]
    if (!terminal) return
    delete byConversation[conversationId]
    await window.api.terminal.close(terminal.id).catch(() => {})
  }

  return { byConversation, register, remove }
})
