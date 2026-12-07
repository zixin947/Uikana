import { defineStore } from 'pinia'
import { ref } from 'vue'
import type { Conversation } from './chat'

type Preference = 'pinned' | 'archived' | 'archivedProjects'
interface StarRecord {
  id: string
  at: number
}
interface PreferenceRecords {
  pinned: string[]
  archived: string[]
  archivedProjects: string[]
  // 收藏需要记录收藏时间，供收藏页按收藏时间排序。
  starred: StarRecord[]
}
const key = 'uikana.conversation-preferences.v1'

function read(): PreferenceRecords {
  try {
    const value = JSON.parse(window.localStorage.getItem(key) ?? '{}')
    return {
      pinned: valid(value?.pinned),
      archived: valid(value?.archived),
      archivedProjects: valid(value?.archivedProjects),
      starred: validStars(value?.starred)
    }
  } catch {
    return { pinned: [], archived: [], archivedProjects: [], starred: [] }
  }
}

function valid(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((id): id is string => typeof id === 'string') : []
}

function validStars(value: unknown): StarRecord[] {
  if (!Array.isArray(value)) return []
  return value.filter(
    (item): item is StarRecord =>
      typeof item?.id === 'string' && typeof item?.at === 'number' && Number.isFinite(item.at)
  )
}

export const useConversationPreferencesStore = defineStore('conversation-preferences', () => {
  const records = ref(read())

  function save(): void {
    try {
      window.localStorage.setItem(key, JSON.stringify(records.value))
    } catch {
      /* 此窗口内仍可使用。 */
    }
  }

  function has(type: Preference, id: string): boolean {
    return records.value[type].includes(id)
  }

  function setPreference(type: Preference, id: string, enabled: boolean): void {
    if (has(type, id) === enabled) return
    records.value[type] = enabled
      ? [...records.value[type], id]
      : records.value[type].filter((value) => value !== id)
    save()
  }

  function toggle(type: Preference, id: string): boolean {
    const enabled = !has(type, id)
    setPreference(type, id, enabled)
    return enabled
  }

  function isConversationArchived(conversation: Pick<Conversation, 'id' | 'folderId'>): boolean {
    return (
      has('archived', conversation.id) ||
      (conversation.folderId !== null && has('archivedProjects', conversation.folderId))
    )
  }

  function isStarred(id: string): boolean {
    return records.value.starred.some((item) => item.id === id)
  }

  function starredAt(id: string): number | null {
    return records.value.starred.find((item) => item.id === id)?.at ?? null
  }

  function setStarred(id: string, starred: boolean): void {
    if (starred === isStarred(id)) return
    records.value.starred = starred
      ? [...records.value.starred, { id, at: Date.now() }]
      : records.value.starred.filter((item) => item.id !== id)
    save()
  }

  function toggleStar(id: string): boolean {
    const starred = !isStarred(id)
    setStarred(id, starred)
    return starred
  }

  return {
    has,
    setPreference,
    toggle,
    isConversationArchived,
    isStarred,
    starredAt,
    setStarred,
    toggleStar
  }
})
