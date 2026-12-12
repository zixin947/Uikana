import { computed, ref, watch } from 'vue'
import { defineStore } from 'pinia'
import { deferredSave } from '../lib/deferredSave'
import { parseInterfacePreferences, type ThemeMode } from '../lib/interfacePreferences'
import {
  isConversationPage as isConversationRoute,
  parseWorkbenchNavigation,
  type ConversationPage,
  type WorkbenchNavigation
} from '../lib/workbenchNavigation'
import type { WindowChromeState } from '../../../preload/windowChromeTypes'

const STORAGE_KEY = 'uikana.interface.v2'
const NAVIGATION_KEY = 'uikana.navigation.v1'

export type ExplorerExtraTab = 'git' | 'vault' | 'launcher'
export type ExplorerTab = 'files' | 'changes' | ExplorerExtraTab

export const useInterfaceStore = defineStore('interface', () => {
  const preferences = ref(parseInterfacePreferences(null))
  const viewportWidth = ref(1280)
  const viewportHeight = ref(800)
  const systemDark = ref(false)
  const platform = ref(
    typeof window === 'undefined' ? '' : (window.electron?.process.platform ?? '')
  )
  const fullScreen = ref(false)
  const hasWindowInset = computed(() => platform.value === 'darwin' && !fullScreen.value)
  const sidebarOpen = ref(false)
  const explorerOpen = ref(false)
  const commandActivityOpen = ref(false)
  const explorerTab = ref<ExplorerTab>('files')
  // 右侧工作区里“文件”“文件改动”固定显示，其余标签从“+”打开，可关闭。
  const explorerExtraTabs = ref<ExplorerExtraTab[]>([])
  watch(
    explorerTab,
    (tab) => {
      if (tab !== 'files' && tab !== 'changes' && !explorerExtraTabs.value.includes(tab))
        explorerExtraTabs.value = [...explorerExtraTabs.value, tab]
    },
    { flush: 'sync' }
  )
  function closeExplorerTab(tab: ExplorerExtraTab): void {
    const tabs = explorerExtraTabs.value
    const index = tabs.indexOf(tab)
    if (index < 0) return
    explorerExtraTabs.value = tabs.filter((item) => item !== tab)
    if (explorerTab.value === tab)
      explorerTab.value = explorerExtraTabs.value[Math.max(0, index - 1)] ?? 'files'
  }
  // 启动页选中某项后，用该标签替换启动页。
  function openExplorerTab(tab: ExplorerTab): void {
    explorerExtraTabs.value = explorerExtraTabs.value.filter((item) => item !== 'launcher')
    explorerTab.value = tab
  }
  const paletteOpen = ref(false)
  const toasts = ref<{ id: number; text: string; kind: 'info' | 'error' }[]>([])
  const messageTarget = ref<{ conversationId: string; messageId: string } | null>(null)
  let toastSequence = 0
  const toastTimers = new Map<number, ReturnType<typeof setTimeout>>()
  const activePage = ref('chat')
  let conversationPage: ConversationPage = 'chat'
  const isConversationPage = computed(() => isConversationRoute(activePage.value))
  // 日历打开后需要定位到的日期。
  const calendarTarget = ref<number | null>(null)
  const calendarView = ref<'week' | 'month'>('week')
  const calendarAnchor = ref<number | null>(null)
  const archiveTab = ref<'conversations' | 'projects'>('conversations')
  const appMode = ref<'agent' | 'chat'>('agent')
  const workbenchWidth = ref(1024)
  const explorerDocked = computed(() => workbenchWidth.value >= 820)
  const previewDocked = computed(
    () =>
      workbenchWidth.value >=
      420 +
        360 +
        (explorerOpen.value && explorerDocked.value ? preferences.value.explorerWidth : 44)
  )
  const settingsPage = ref('model')
  const isSettingsOpen = ref(false)
  const compact = computed(() => viewportWidth.value < 860)
  watch(
    [compact, explorerOpen],
    ([isCompact, filesOpen]) => {
      if (!isCompact || filesOpen) sidebarOpen.value = false
    },
    { flush: 'sync' }
  )
  const effectiveTheme = computed(() =>
    preferences.value.theme === 'system'
      ? systemDark.value
        ? 'dark'
        : 'light'
      : preferences.value.theme
  )
  const sidebarVisible = computed(() =>
    compact.value ? sidebarOpen.value : !preferences.value.sidebarCollapsed
  )
  let media: MediaQueryList | null = null
  let stopWatching: (() => void) | null = null
  let stopNavigation: (() => void) | null = null
  let stopChrome: (() => void) | null = null
  let chromeLifecycle = 0
  let chromeRevision = -1
  let nativeTheme: ThemeMode | null = null
  const preferenceSave = deferredSave(() => {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(preferences.value))
    } catch {
      /* 当前窗口可继续使用内存中的偏好。 */
    }
  }, 140)

  function applyWindowChrome(state: WindowChromeState, lifecycle: number): void {
    if (lifecycle !== chromeLifecycle || state.revision < chromeRevision) return
    chromeRevision = state.revision
    platform.value = state.platform
    fullScreen.value = state.fullScreen
  }

  function measure(): void {
    viewportWidth.value = window.innerWidth
    viewportHeight.value = window.innerHeight
  }

  function readSystemTheme(): void {
    systemDark.value = media?.matches ?? false
  }

  function initialize(): void {
    if (stopWatching) return
    try {
      preferences.value = parseInterfacePreferences(window.localStorage.getItem(STORAGE_KEY))
    } catch {
      preferences.value = parseInterfacePreferences(null)
    }
    measure()
    explorerOpen.value = viewportWidth.value >= 1180
    media = window.matchMedia('(prefers-color-scheme: dark)')
    readSystemTheme()
    media.addEventListener('change', readSystemTheme)
    window.addEventListener('resize', measure)
    const chrome = window.api?.windowChrome
    const lifecycle = ++chromeLifecycle
    if (chrome) {
      stopChrome = chrome.onStateChanged((state) => applyWindowChrome(state, lifecycle))
      void chrome
        .getState()
        .then((state) => applyWindowChrome(state, lifecycle))
        .catch(() => undefined)
    }
    const stopTheme = watch(
      [() => preferences.value.theme, effectiveTheme],
      () => {
        document.documentElement.dataset.theme = effectiveTheme.value
        document.documentElement.style.colorScheme = effectiveTheme.value
        if (chrome && nativeTheme !== preferences.value.theme) {
          nativeTheme = preferences.value.theme
          void chrome
            .setTheme(nativeTheme)
            .then((state) => applyWindowChrome(state, lifecycle))
            .catch(() => {
              if (lifecycle === chromeLifecycle) nativeTheme = null
            })
        }
      },
      { immediate: true }
    )
    const stopPreferences = watch(preferences, preferenceSave.schedule, { deep: true })
    window.addEventListener('pagehide', preferenceSave.flush)
    stopWatching = () => {
      stopTheme()
      stopPreferences()
      window.removeEventListener('pagehide', preferenceSave.flush)
      preferenceSave.flush()
    }
  }

  function dispose(): void {
    chromeLifecycle += 1
    stopChrome?.()
    stopChrome = null
    chromeRevision = -1
    nativeTheme = null
    window.removeEventListener('resize', measure)
    media?.removeEventListener('change', readSystemTheme)
    stopWatching?.()
    stopWatching = null
    stopNavigation?.()
    stopNavigation = null
    for (const timer of toastTimers.values()) clearTimeout(timer)
    toastTimers.clear()
    toasts.value = []
  }

  function setTheme(theme: ThemeMode): void {
    preferences.value.theme = theme
  }

  function toggleSidebar(): void {
    if (!compact.value) {
      preferences.value.sidebarCollapsed = !preferences.value.sidebarCollapsed
      return
    }
    sidebarOpen.value = !sidebarOpen.value
    if (sidebarOpen.value) explorerOpen.value = false
  }

  function showPage(page: string): void {
    activePage.value = page
    sidebarOpen.value = false
    if (isConversationRoute(page)) conversationPage = page
    if (page === 'chat') appMode.value = 'agent'
    else if (page === 'chat-mode') appMode.value = 'chat'
  }

  function returnToConversation(): void {
    if (conversationPage === 'favorites') openFavorites()
    else showPage(conversationPage)
  }

  function openCalendar(at: number): void {
    calendarTarget.value = at
    showPage('calendar')
  }

  // 进入收藏页会展开侧栏；当前会话已收藏时继续显示它。
  function openFavorites(): void {
    showPage('favorites')
    if (compact.value) sidebarOpen.value = true
    else preferences.value.sidebarCollapsed = false
  }

  function setAppMode(mode: 'agent' | 'chat'): void {
    showPage(mode === 'chat' ? 'chat-mode' : 'chat')
  }

  function restoreNavigation(defaultMode: 'agent' | 'chat'): void {
    if (stopNavigation) return
    let saved: WorkbenchNavigation | null = null
    try {
      saved = parseWorkbenchNavigation(window.localStorage.getItem(NAVIGATION_KEY))
    } catch {
      /* 未保存位置时从当前会话恢复。 */
    }
    if (saved) {
      appMode.value = saved.mode
      conversationPage = saved.conversationPage
      settingsPage.value = saved.settingsPage
      isSettingsOpen.value = saved.isSettingsOpen
      calendarView.value = saved.calendarView
      calendarAnchor.value = saved.calendarAnchor
      if (saved.page === 'favorites') openFavorites()
      else showPage(saved.page)
    } else {
      setAppMode(defaultMode)
    }
    stopNavigation = watch(
      [activePage, appMode, settingsPage, isSettingsOpen, calendarView, calendarAnchor],
      () => {
        const position: WorkbenchNavigation = {
          page: activePage.value,
          conversationPage,
          mode: appMode.value,
          settingsPage: settingsPage.value,
          isSettingsOpen: isSettingsOpen.value,
          calendarView: calendarView.value,
          calendarAnchor: calendarAnchor.value
        }
        try {
          window.localStorage.setItem(NAVIGATION_KEY, JSON.stringify(position))
        } catch {
          /* 存储不可用时仍保留当前窗口的位置。 */
        }
      },
      { immediate: true, flush: 'post' }
    )
  }

  function dismissToast(id: number): void {
    clearTimeout(toastTimers.get(id))
    toastTimers.delete(id)
    toasts.value = toasts.value.filter((entry) => entry.id !== id)
  }

  function notify(text: string, kind: 'info' | 'error' = 'info'): void {
    if (toasts.value.some((entry) => entry.text === text)) return
    const id = ++toastSequence
    if (toasts.value.length >= 3) dismissToast(toasts.value[0].id)
    toasts.value.push({ id, text, kind })
    toastTimers.set(
      id,
      setTimeout(() => dismissToast(id), kind === 'error' ? 6500 : 4200)
    )
  }

  return {
    workbenchWidth,
    explorerDocked,
    previewDocked,
    preferences,
    viewportWidth,
    viewportHeight,
    effectiveTheme,
    hasWindowInset,
    compact,
    sidebarOpen,
    sidebarVisible,
    explorerOpen,
    explorerTab,
    explorerExtraTabs,
    closeExplorerTab,
    openExplorerTab,
    commandActivityOpen,
    paletteOpen,
    messageTarget,
    toasts,
    notify,
    dismissToast,
    activePage,
    isConversationPage,
    returnToConversation,
    calendarTarget,
    calendarView,
    calendarAnchor,
    openCalendar,
    archiveTab,
    appMode,
    setAppMode,
    openFavorites,
    settingsPage,
    isSettingsOpen,
    restoreNavigation,
    initialize,
    dispose,
    setTheme,
    toggleSidebar,
    showPage
  }
})
