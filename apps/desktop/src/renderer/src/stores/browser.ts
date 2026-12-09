import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import type {
  BrowserActionOut,
  BrowserAPI,
  BrowserShortcut,
  BrowserSnapshot,
  BrowserSurface,
  RestoredBrowserTab
} from '../../../preload/browserTypes'

const tabsKey = 'uikana.browser.tabs.v1'
const bookmarksKey = 'uikana.browser.bookmarks.v1'
const defaults = [
  { title: '本地 3000', url: 'http://localhost:3000/' },
  { title: '本地 5173', url: 'http://localhost:5173/' },
  { title: '本地 8080', url: 'http://localhost:8080/' }
]

function readStored(key: string): unknown {
  try {
    return JSON.parse(window.localStorage.getItem(key) ?? 'null') as unknown
  } catch {
    return null
  }
}

function writeStored(key: string, value: unknown): void {
  try {
    window.localStorage.setItem(key, JSON.stringify(value))
  } catch {
    /* 当前窗口仍可使用。 */
  }
}

function tabEntries(value: unknown): RestoredBrowserTab[] {
  if (!Array.isArray(value)) return []
  return value.slice(0, 32).flatMap((entry: unknown) => {
    if (!entry || typeof entry !== 'object') return []
    const { url, title, zoom } = entry as Partial<RestoredBrowserTab>
    return typeof url === 'string' && typeof title === 'string'
      ? [{ url, title, ...(typeof zoom === 'number' ? { zoom } : {}) }]
      : []
  })
}

export const useBrowserStore = defineStore('browser', () => {
  const state = ref<BrowserSnapshot>({
    revision: -1,
    epoch: 0,
    tabs: [],
    activeTabId: null,
    downloads: []
  })
  const available = ref(false)
  const ready = ref(false)
  const error = ref<string | null>(null)
  const shortcut = ref<{ kind: BrowserShortcut; serial: number } | null>(null)
  const storedBookmarks = readStored(bookmarksKey)
  const bookmarks = ref(tabEntries(Array.isArray(storedBookmarks) ? storedBookmarks : defaults))
  const activeTab = computed(
    () => state.value.tabs.find((tab) => tab.id === state.value.activeTabId) ?? null
  )
  let api: BrowserAPI | undefined
  let unlistenState: (() => void) | undefined
  let unlistenShortcut: (() => void) | undefined
  let lifecycle = 0
  let actionSequence = 0
  let surfaceSequence = 0
  let lastSurface = ''
  let initializing: Promise<void> | null = null

  function accept(snapshot: BrowserSnapshot): void {
    if (snapshot.revision <= state.value.revision) return
    if (snapshot.epoch !== state.value.epoch) {
      surfaceSequence = 0
      lastSurface = ''
    }
    state.value = snapshot
    if (ready.value) saveTabs()
  }

  function saveTabs(): void {
    writeStored(tabsKey, {
      tabs: state.value.tabs.map(({ url, title, zoom }) => ({ url, title, zoom })),
      active: state.value.tabs.findIndex((tab) => tab.id === state.value.activeTabId)
    })
  }

  function bookmarkCurrent(remove = false): boolean {
    const tab = activeTab.value
    if (!tab?.url) return false
    const saved = bookmarks.value.some((entry) => entry.url === tab.url)
    if (saved && remove) bookmarks.value = bookmarks.value.filter((entry) => entry.url !== tab.url)
    else if (!saved && bookmarks.value.length < 32)
      bookmarks.value = [...bookmarks.value, { title: tab.title, url: tab.url }]
    else return false
    writeStored(bookmarksKey, bookmarks.value)
    return true
  }

  function initialize(): Promise<void> {
    if (initializing) return initializing
    if (ready.value) return Promise.resolve()
    api = typeof window === 'undefined' ? undefined : window.api?.browser
    available.value = Boolean(api)
    if (!api) {
      error.value = '请在 Uikana 桌面应用中使用内置浏览器。'
      return Promise.resolve()
    }
    const current = ++lifecycle
    unlistenState?.()
    unlistenShortcut?.()
    unlistenState = api.onStateChanged((value) => {
      if (current === lifecycle) accept(value)
    })
    unlistenShortcut = api.onShortcut((kind) => {
      if (current === lifecycle)
        shortcut.value = { kind, serial: (shortcut.value?.serial ?? 0) + 1 }
    })
    initializing = api
      .getState()
      .then(async (value) => {
        if (current !== lifecycle) return
        accept(value)
        const stored = readStored(tabsKey) as { tabs?: unknown; active?: number } | null
        const tabs = tabEntries(stored?.tabs)
        if (!state.value.tabs.length && tabs.length && api?.restoreTabs) {
          const restored = await api.restoreTabs(tabs, stored?.active ?? 0)
          if (current !== lifecycle) return
          accept(restored.state)
        }
        ready.value = true
        saveTabs()
        error.value = null
      })
      .catch(() => {
        if (current === lifecycle) error.value = '无法连接浏览器宿主，请重新打开浏览器页面。'
      })
      .finally(() => {
        if (current === lifecycle) initializing = null
      })
    return initializing
  }

  async function action(
    operation: (bridge: BrowserAPI) => Promise<BrowserActionOut>
  ): Promise<void> {
    if (!api || !ready.value) return
    const current = lifecycle
    const sequence = ++actionSequence
    error.value = null
    try {
      const result = await operation(api)
      if (current !== lifecycle) return
      accept(result.state)
      if (sequence === actionSequence) error.value = result.error
    } catch {
      if (current === lifecycle && sequence === actionSequence)
        error.value = '浏览器操作失败，请重试。'
    }
  }

  async function setSurface(visible: boolean, bounds?: BrowserSurface['bounds']): Promise<void> {
    if (!api || !ready.value) return
    const signature = JSON.stringify([state.value.epoch, visible, visible ? bounds : null])
    if (signature === lastSurface) return
    lastSurface = signature
    const current = lifecycle
    try {
      const result = await api.setSurface({
        epoch: state.value.epoch,
        sequence: ++surfaceSequence,
        visible,
        bounds
      })
      if (current === lifecycle) {
        accept(result.state)
        if (!result.ok && lastSurface === signature) lastSurface = ''
      }
    } catch {
      if (current === lifecycle && lastSurface === signature) lastSurface = ''
    }
  }

  function dispose(): void {
    void setSurface(false)
    lifecycle += 1
    unlistenState?.()
    unlistenShortcut?.()
    unlistenState = undefined
    unlistenShortcut = undefined
    initializing = null
    ready.value = false
    lastSurface = ''
  }

  return {
    state,
    available,
    ready,
    error,
    activeTab,
    bookmarks,
    bookmarkCurrent,
    shortcut,
    initialize,
    dispose,
    setSurface,
    createTab: (url?: string) => action((bridge) => bridge.createTab(url)),
    selectTab: (id: string) => action((bridge) => bridge.selectTab(id)),
    closeTab: (id: string) => action((bridge) => bridge.closeTab(id)),
    navigate: (url: string) =>
      action((bridge) =>
        state.value.activeTabId
          ? bridge.navigate(state.value.activeTabId, url)
          : bridge.createTab(url)
      ),
    back: () => action((bridge) => bridge.back(state.value.activeTabId ?? '')),
    forward: () => action((bridge) => bridge.forward(state.value.activeTabId ?? '')),
    reload: () => action((bridge) => bridge.reload(state.value.activeTabId ?? '')),
    stop: () => action((bridge) => bridge.stop(state.value.activeTabId ?? '')),
    cancelDownload: (id: string) => action((bridge) => bridge.cancelDownload(id)),
    openDownload: (id: string) => action((bridge) => bridge.openDownload(id)),
    showDownload: (id: string) => action((bridge) => bridge.showDownload(id)),
    setZoom: (factor: number) =>
      action((bridge) => bridge.setZoom(state.value.activeTabId ?? '', factor)),
    find: (query: string, direction: 'new' | 'next' | 'previous' = 'new') =>
      action((bridge) => bridge.find(state.value.activeTabId ?? '', query, direction)),
    openExternal: () => action((bridge) => bridge.openExternal(state.value.activeTabId ?? ''))
  }
})
