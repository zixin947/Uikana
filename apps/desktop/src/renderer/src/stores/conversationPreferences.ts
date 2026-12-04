import { defineStore } from 'pinia'
import { ref } from 'vue'

type Preference = 'pinned' | 'archived'
const key = 'uikana.conversation-preferences.v1'

function read(): Record<Preference, string[]> {
  try {
    const value = JSON.parse(window.localStorage.getItem(key) ?? '{}')
    return {
      pinned: valid(value?.pinned),
      archived: valid(value?.archived)
    }
  } catch {
    return { pinned: [], archived: [] }
  }
}

function valid(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((id): id is string => typeof id === 'string') : []
}

export const useConversationPreferencesStore = defineStore('conversation-preferences', () => {
  const records = ref(read())

  function has(type: Preference, id: string): boolean {
    return records.value[type].includes(id)
  }

  function toggle(type: Preference, id: string): boolean {
    const enabled = !has(type, id)
    records.value[type] = enabled
      ? [...records.value[type], id]
      : records.value[type].filter((value) => value !== id)
    try {
      window.localStorage.setItem(key, JSON.stringify(records.value))
    } catch {
      /* 此窗口内仍可使用。 */
    }
    return enabled
  }

  return { has, toggle }
})
