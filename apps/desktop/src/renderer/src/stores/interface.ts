import { computed, ref, watch } from 'vue'
import { defineStore } from 'pinia'
import { parseInterfacePreferences, type ThemeMode } from '../lib/interfacePreferences'

const STORAGE_KEY = 'uikana.interface.v2'

export const useInterfaceStore = defineStore('interface', () => {
  const preferences = ref(parseInterfacePreferences(null))
  const viewportWidth = ref(1280)
  const viewportHeight = ref(800)
  const systemDark = ref(false)
  const sidebarOpen = ref(false)
  const explorerOpen = ref(false)
  const explorerTab = ref<'files' | 'changes'>('files')
  const paletteOpen = ref(false)
  const activePage = ref('chat')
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
  const compact = computed(() => viewportWidth.value < 860)
  const effectiveTheme = computed(() =>
    preferences.value.theme === 'system'
      ? systemDark.value
        ? 'dark'
        : 'light'
      : preferences.value.theme
  )
  const sidebarVisible = computed(() => !preferences.value.sidebarCollapsed || sidebarOpen.value)
  let media: MediaQueryList | null = null
  let stopWatching: (() => void) | null = null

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
    stopWatching = watch(
      [preferences, effectiveTheme],
      () => {
        document.documentElement.dataset.theme = effectiveTheme.value
        document.documentElement.style.colorScheme = effectiveTheme.value
        try {
          window.localStorage.setItem(STORAGE_KEY, JSON.stringify(preferences.value))
        } catch {
          /* 存储不可用时，本次会话仍可调整界面。 */
        }
      },
      { deep: true, immediate: true }
    )
  }

  function dispose(): void {
    window.removeEventListener('resize', measure)
    media?.removeEventListener('change', readSystemTheme)
    stopWatching?.()
    stopWatching = null
  }

  function setTheme(theme: ThemeMode): void {
    preferences.value.theme = theme
  }

  function toggleSidebar(): void {
    if (compact.value) sidebarOpen.value = !sidebarOpen.value
    else preferences.value.sidebarCollapsed = !preferences.value.sidebarCollapsed
  }

  function showPage(page: string): void {
    activePage.value = page
    sidebarOpen.value = false
  }

  return {
    workbenchWidth,
    explorerDocked,
    previewDocked,
    preferences,
    viewportWidth,
    viewportHeight,
    effectiveTheme,
    compact,
    sidebarOpen,
    sidebarVisible,
    explorerOpen,
    explorerTab,
    paletteOpen,
    activePage,
    settingsPage,
    initialize,
    dispose,
    setTheme,
    toggleSidebar,
    showPage
  }
})
