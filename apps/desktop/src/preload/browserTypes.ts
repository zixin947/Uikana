export interface BrowserTab {
  id: string
  url: string
  title: string
  loading: boolean
  canGoBack: boolean
  canGoForward: boolean
  error: string | null
  notice: string | null
  zoom?: number
  find?: { active: number; total: number } | null
}

export interface RestoredBrowserTab {
  url: string
  title: string
  zoom?: number
}

export interface BrowserDownload {
  id: string
  name: string
  status: 'downloading' | 'saving' | 'completed' | 'cancelled' | 'failed'
  revealOnly: boolean
  receivedBytes: number
  totalBytes: number
}

export interface BrowserSnapshot {
  revision: number
  epoch: number
  tabs: BrowserTab[]
  activeTabId: string | null
  downloads: BrowserDownload[]
}

export interface BrowserSurface {
  epoch: number
  sequence: number
  visible: boolean
  bounds?: { x: number; y: number; width: number; height: number }
}

export interface BrowserActionOut {
  ok: boolean
  state: BrowserSnapshot
  error: string | null
}

export type BrowserShortcut =
  | 'address'
  | 'palette'
  | 'settings'
  | 'sidebar'
  | 'terminal'
  | 'new-chat'
  | 'find'
  | 'escape'
  | 'reference'
  | 'bookmark'

export interface BrowserAPI {
  getState: () => Promise<BrowserSnapshot>
  createTab: (url?: string) => Promise<BrowserActionOut>
  restoreTabs: (tabs: RestoredBrowserTab[], selected: number) => Promise<BrowserActionOut>
  selectTab: (tabId: string) => Promise<BrowserActionOut>
  closeTab: (tabId: string) => Promise<BrowserActionOut>
  navigate: (tabId: string, url: string) => Promise<BrowserActionOut>
  back: (tabId: string) => Promise<BrowserActionOut>
  forward: (tabId: string) => Promise<BrowserActionOut>
  reload: (tabId: string) => Promise<BrowserActionOut>
  stop: (tabId: string) => Promise<BrowserActionOut>
  openExternal: (tabId: string) => Promise<BrowserActionOut>
  cancelDownload: (id: string) => Promise<BrowserActionOut>
  openDownload: (id: string) => Promise<BrowserActionOut>
  showDownload: (id: string) => Promise<BrowserActionOut>
  setZoom: (tabId: string, factor: number) => Promise<BrowserActionOut>
  find: (
    tabId: string,
    query: string,
    direction: 'new' | 'next' | 'previous'
  ) => Promise<BrowserActionOut>
  setSurface: (surface: BrowserSurface) => Promise<BrowserActionOut>
  onStateChanged: (listener: (state: BrowserSnapshot) => void) => () => void
  onShortcut: (listener: (shortcut: BrowserShortcut) => void) => () => void
}
