import { computed, ref, watch } from 'vue'
import { defineStore } from 'pinia'
import type { DesktopFeatureState, OpenRequest } from '../../../preload/desktopFeatureTypes'

const workspaceKey = 'uikana.desktop-features.v1'
const MAX_TABS = 24
const validId = (id: unknown): id is string =>
  typeof id === 'string' && /^[a-zA-Z0-9_-]{1,100}$/.test(id)
function preferences(): { tabs: string[]; unread: string[]; intro: boolean } {
  try {
    const saved = JSON.parse(window.localStorage.getItem(workspaceKey) || '{}')
    return {
      tabs: Array.isArray(saved.tabs)
        ? [...new Set<string>(saved.tabs.filter(validId))].slice(0, MAX_TABS)
        : [],
      unread: Array.isArray(saved.unread)
        ? [...new Set<string>(saved.unread.filter(validId))].slice(0, 99)
        : [],
      intro: saved.intro === true
    }
  } catch {
    return { tabs: [], unread: [], intro: false }
  }
}

export const useDesktopFeaturesStore = defineStore('desktop-features', () => {
  const local = ref(preferences())
  const openedTabs = computed<string[]>({
    get: () => local.value.tabs,
    set: (value) => {
      local.value.tabs = value.filter(validId).slice(-MAX_TABS)
    }
  })
  const unread = computed(() => local.value.unread)
  const state = ref<DesktopFeatureState | null>(null)
  const quickOpen = ref(false)
  const captureOpen = ref(false)
  const introOpen = ref(false)
  const badge = ref(0)
  // 点按系统通知后待打开的位置，业务数据就绪后由 App 处理。
  const openRequest = ref<OpenRequest | null>(null)
  let quickRevision = 0
  let badgeRevision = 0

  async function refresh(): Promise<void> {
    if (!window.api?.desktop) return
    state.value = await window.api.desktop.state()
    const request = state.value.quickRequest
    if (request > quickRevision) showQuickTask(request)
    badge.value = state.value.badge
  }
  function showQuickTask(request: number): void {
    if (request <= quickRevision) return
    quickRevision = request
    quickOpen.value = true
  }
  async function publishBadge(): Promise<void> {
    const number = ++badgeRevision
    const count = Math.min(99, unread.value.length)
    if (!window.api?.desktop) return
    try {
      const actual = await window.api.desktop.countUnread(count)
      if (number === badgeRevision) badge.value = actual
    } catch {
      /* 窗口关闭中仍保留本地未读状态。 */
    }
  }

  function completed(id: string, isViewed = false): void {
    if (isViewed || !validId(id) || unread.value.includes(id)) return
    local.value.unread = [id, ...unread.value].slice(0, 99)
  }
  function markRead(id?: string): void {
    if (id && !unread.value.includes(id)) return
    local.value.unread = id ? unread.value.filter((item) => item !== id) : []
  }
  function checkIntro(hasModel: boolean): void {
    if (!local.value.intro && !hasModel) introOpen.value = true
  }
  function finishIntro(): void {
    local.value.intro = true
    introOpen.value = false
  }

  async function readOpenRequest(): Promise<void> {
    const request = await window.api?.desktop?.takeOpenRequest()
    if (request) openRequest.value = request
  }

  function initialize(): () => void {
    const detachers = [
      window.api?.desktop?.onQuickTask(showQuickTask),
      window.api?.desktop?.onOpenRequest(() => void readOpenRequest().catch(() => {}))
    ]
    void refresh().catch(() => {})
    void readOpenRequest().catch(() => {})
    void publishBadge()
    return () => detachers.forEach((detach) => detach?.())
  }
  watch(
    local,
    (saved) => {
      try {
        window.localStorage.setItem(workspaceKey, JSON.stringify(saved))
      } catch {
        /* 当前窗口仍可读取已打开的标签。 */
      }
    },
    { deep: true }
  )
  watch(unread, () => {
    void publishBadge()
  })
  return {
    state,
    badge,
    openRequest,
    openedTabs,
    unread,
    quickOpen,
    captureOpen,
    introOpen,
    refresh,
    completed,
    markRead,
    checkIntro,
    finishIntro,
    initialize
  }
})
