export type ThemeMode = 'light' | 'dark' | 'system'

export interface InterfacePreferences {
  theme: ThemeMode
  sidebarWidth: number
  explorerWidth: number
  terminalHeight: number
  sidebarCollapsed: boolean
  showSessionTabs: boolean
}

export const defaultPreferences: InterfacePreferences = {
  theme: 'dark',
  sidebarWidth: 248,
  explorerWidth: 440,
  terminalHeight: 260,
  sidebarCollapsed: false,
  showSessionTabs: false
}

export function boundedSize(value: number, min: number, max: number): number {
  return Math.round(Math.min(max, Math.max(min, Number.isFinite(value) ? value : min)))
}

export function parseInterfacePreferences(raw: string | null): InterfacePreferences {
  try {
    const value: unknown = JSON.parse(raw || '{}')
    if (!value || typeof value !== 'object') return { ...defaultPreferences }
    const data = value as Record<string, unknown>
    const size = (key: keyof InterfacePreferences, min: number, max: number): number =>
      boundedSize(
        typeof data[key] === 'number' ? data[key] : Number(defaultPreferences[key]),
        min,
        max
      )
    return {
      theme: ['light', 'dark', 'system'].includes(String(data.theme))
        ? (data.theme as ThemeMode)
        : defaultPreferences.theme,
      sidebarWidth: size('sidebarWidth', 200, 380),
      explorerWidth: size('explorerWidth', 220, 640),
      terminalHeight: size('terminalHeight', 160, 600),
      sidebarCollapsed: data.sidebarCollapsed === true,
      showSessionTabs: data.showSessionTabs === true
    }
  } catch {
    return { ...defaultPreferences }
  }
}
