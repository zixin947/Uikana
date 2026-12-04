import type {
  BrowserWindow,
  BrowserWindowConstructorOptions,
  IpcMain,
  IpcMainInvokeEvent,
  NativeTheme
} from 'electron'
import type { WindowChromeState, WindowTheme } from '../preload/windowChromeTypes'

export const windowChromeStateChannel = 'window:chrome-state-changed'
const windowBackground = { dark: '#101010', light: '#fafafa' }

export function windowChromeOptions(
  platform: string,
  dark = true
): BrowserWindowConstructorOptions {
  return {
    backgroundColor: dark ? windowBackground.dark : windowBackground.light,
    ...(platform === 'darwin'
      ? {
          titleBarStyle: 'hiddenInset' as const,
          trafficLightPosition: { x: 16, y: 16 }
        }
      : {})
  }
}

interface ChromeOptions {
  owner: BrowserWindow
  trustedUrl: string
  nativeTheme: NativeTheme
  platform: string
}

export class WindowChromeController {
  private options: ChromeOptions
  private disposed = false
  private revision = 0

  constructor(options: ChromeOptions) {
    this.options = options
    options.owner.on('enter-full-screen', this.publish)
    options.owner.on('leave-full-screen', this.publish)
    options.owner.once('closed', this.dispose)
    options.nativeTheme.on('updated', this.publish)
    this.applyBackground()
  }

  owns(event: IpcMainInvokeEvent): boolean {
    const { owner, trustedUrl } = this.options
    if (
      this.disposed ||
      owner.isDestroyed() ||
      event.sender !== owner.webContents ||
      event.senderFrame !== owner.webContents.mainFrame
    )
      return false
    try {
      const actual = new URL(event.senderFrame?.url ?? '')
      const expected = new URL(trustedUrl)
      return (
        actual.protocol === expected.protocol &&
        actual.host === expected.host &&
        actual.pathname === expected.pathname
      )
    } catch {
      return false
    }
  }

  snapshot(): WindowChromeState {
    return {
      revision: this.revision,
      platform: this.options.platform,
      fullScreen: this.options.owner.isFullScreen(),
      theme: this.options.nativeTheme.shouldUseDarkColors ? 'dark' : 'light'
    }
  }

  setTheme(theme: WindowTheme): WindowChromeState {
    if (!['dark', 'light', 'system'].includes(theme)) throw new Error('窗口主题无效。')
    this.options.nativeTheme.themeSource = theme
    this.publish()
    return this.snapshot()
  }

  private applyBackground(): void {
    this.options.owner.setBackgroundColor(windowBackground[this.snapshot().theme])
  }

  private publish = (): void => {
    if (this.disposed || this.options.owner.isDestroyed()) return
    this.revision += 1
    this.applyBackground()
    const contents = this.options.owner.webContents
    if (!contents.isDestroyed()) contents.send(windowChromeStateChannel, this.snapshot())
  }

  dispose = (): void => {
    if (this.disposed) return
    this.disposed = true
    this.options.nativeTheme.removeListener('updated', this.publish)
    this.options.owner.removeListener('enter-full-screen', this.publish)
    this.options.owner.removeListener('leave-full-screen', this.publish)
  }
}

export function registerWindowChromeIpc(
  ipc: IpcMain,
  controllers: Map<number, WindowChromeController>
): void {
  const controller = (event: IpcMainInvokeEvent): WindowChromeController => {
    const target = controllers.get(event.sender.id)
    if (!target?.owns(event)) throw new Error('窗口调用来源无效。')
    return target
  }
  ipc.handle('window:get-chrome-state', (event) => controller(event).snapshot())
  ipc.handle('window:set-theme', (event, theme: WindowTheme) => controller(event).setTheme(theme))
}
