import { defineStore } from 'pinia'
import { reactive } from 'vue'
import type { DesktopTerminal } from '../../../preload/terminalTypes'

export const useTerminalsStore = defineStore('terminals', () => {
  const byConversation = reactive<Record<string, DesktopTerminal>>({})
  return { byConversation }
})
