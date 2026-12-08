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
// 点按系统通知后，窗口需要打开的位置。
export type OpenRequest =
  { kind: 'conversation'; conversationId: string } | { kind: 'calendar'; at: number }
export interface DesktopFeaturesAPI {
  state: () => Promise<DesktopFeatureState>
  saveShortcut: (enabled: boolean, accelerator: string) => Promise<DesktopFeatureState>
  countUnread: (count: number) => Promise<number>
  sources: () => Promise<ScreenshotSource[]>
  capture: (source: string) => Promise<{ dataUrl: string }>
  onQuickTask: (notify: (request: number) => void) => () => void
  takeOpenRequest: () => Promise<OpenRequest | null>
  onOpenRequest: (notify: () => void) => () => void
}
