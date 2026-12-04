export type WindowTheme = 'light' | 'dark' | 'system'

export interface WindowChromeState {
  revision: number
  platform: string
  fullScreen: boolean
  theme: 'light' | 'dark'
}

export interface WindowChromeAPI {
  getState: () => Promise<WindowChromeState>
  setTheme: (theme: WindowTheme) => Promise<WindowChromeState>
  onStateChanged: (listener: (state: WindowChromeState) => void) => () => void
}
