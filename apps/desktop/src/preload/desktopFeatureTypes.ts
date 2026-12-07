export interface DesktopFeatureState {
  shortcut: { enabled: boolean; accelerator: string; registered: boolean }
  badge: number
  screenAccess: 'granted' | 'denied' | 'restricted' | 'not-determined' | 'unknown'
  quickRequest: number
}
export interface ScreenshotSource {
  id: string
  name: string
}
export interface DesktopFeaturesAPI {
  state: () => Promise<DesktopFeatureState>
  saveShortcut: (enabled: boolean, accelerator: string) => Promise<DesktopFeatureState>
  countUnread: (count: number) => Promise<number>
  sources: () => Promise<ScreenshotSource[]>
  capture: (source: string) => Promise<{ dataUrl: string }>
  onQuickTask: (notify: (request: number) => void) => () => void
}
