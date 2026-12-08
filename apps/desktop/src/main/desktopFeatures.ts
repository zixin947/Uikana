import {
  app,
  desktopCapturer,
  globalShortcut,
  Notification,
  systemPreferences,
  type BrowserWindow,
  type IpcMain,
  type IpcMainInvokeEvent,
  type NativeImage
} from 'electron'
import { readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import type {
  DesktopFeatureState,
  OpenRequest,
  ScreenshotSource
} from '../preload/desktopFeatureTypes'
import { openRequestFor, type DesktopNotice } from './notices'

const defaultAccelerator = 'CommandOrControl+Shift+Space'
const supported = new Set([
  defaultAccelerator,
  'CommandOrControl+Alt+Shift+U',
  'Control+Alt+Shift+U',
  'CommandOrControl+Alt+K'
])
type Shortcut = { enabled: boolean; accelerator: string }
type HostOptions = {
  window: () => BrowserWindow
  trusted: (event: IpcMainInvokeEvent) => boolean
}
export const quickTaskChannel = 'desktop:quick-task'
export interface DesktopFeatures {
  notify: (notice: DesktopNotice) => void
  release: () => void
}

export function registerDesktopFeatures(ipc: IpcMain, options: HostOptions): DesktopFeatures {
  const file = join(app.getPath('userData'), 'desktop-shortcut.json')
  let settings: Shortcut = { enabled: false, accelerator: defaultAccelerator }
  let registered = ''
  let quickRequest = 0
  let openRequest: OpenRequest | null = null
  // 通知对象被回收后不再响应点按，显示期间需要保留引用。
  const notifications = new Set<Notification>()
  const captures = new Map<number, { ids: Set<string>; until: number }>()
  try {
    const saved: unknown = JSON.parse(readFileSync(file, 'utf8'))
    if (
      saved &&
      typeof saved === 'object' &&
      'enabled' in saved &&
      'accelerator' in saved &&
      typeof saved.accelerator === 'string' &&
      supported.has(saved.accelerator)
    ) {
      settings = { enabled: saved.enabled === true, accelerator: saved.accelerator }
    }
  } catch {
    /* 首次使用或偏好文件不可读时沿用默认值。 */
  }

  const bringToFront = (): BrowserWindow => {
    const window = options.window()
    if (window.isMinimized()) window.restore()
    if (process.platform === 'darwin') app.show()
    window.show()
    window.focus()
    return window
  }
  const activate = (): void => {
    const window = bringToFront()
    quickRequest += 1
    window.webContents.send(quickTaskChannel, quickRequest)
  }
  const notify = (notice: DesktopNotice): void => {
    if (!Notification.isSupported()) return
    const notification = new Notification({ title: notice.title, body: notice.body })
    const forget = (): void => void notifications.delete(notification)
    notification.on('click', () => {
      forget()
      openRequest = openRequestFor(notice)
      // 窗口可能刚刚重建，由界面就绪后自行取走请求。
      bringToFront().webContents.send('desktop:open-request')
    })
    notification.on('close', forget)
    notification.on('failed', forget)
    notifications.add(notification)
    notification.show()
  }
  const state = (): DesktopFeatureState => ({
    shortcut: { ...settings, registered: !!registered && globalShortcut.isRegistered(registered) },
    badge: app.getBadgeCount(),
    screenAccess:
      process.platform === 'darwin' ? systemPreferences.getMediaAccessStatus('screen') : 'granted',
    quickRequest
  })
  if (settings.enabled && globalShortcut.register(settings.accelerator, activate)) {
    registered = settings.accelerator
  }
  function requireOwner(event: IpcMainInvokeEvent): void {
    if (!options.trusted(event)) throw new Error('此窗口没有桌面功能访问权限。')
  }

  ipc.handle('desktop:state', (event) => {
    requireOwner(event)
    return state()
  })
  ipc.handle('desktop:take-open-request', (event) => {
    requireOwner(event)
    const request = openRequest
    openRequest = null
    return request
  })
  ipc.handle('desktop:save-shortcut', (event, enabled: boolean, accelerator: string) => {
    requireOwner(event)
    if (typeof enabled !== 'boolean' || !supported.has(accelerator)) {
      throw new Error('快捷键选项无效。')
    }
    const acquired = enabled && registered !== accelerator
    if (acquired && !globalShortcut.register(accelerator, activate)) {
      throw new Error('快捷键已被占用或系统未能注册。')
    }
    const next = { enabled, accelerator }
    try {
      const temp = file + '.tmp'
      try {
        writeFileSync(temp, JSON.stringify(next), { mode: 0o600 })
        renameSync(temp, file)
      } finally {
        rmSync(temp, { force: true })
      }
    } catch {
      if (acquired) globalShortcut.unregister(accelerator)
      throw new Error('无法保存快捷键设置。')
    }
    if (registered && (!enabled || registered !== accelerator))
      globalShortcut.unregister(registered)
    registered = enabled ? accelerator : ''
    settings = next
    return state()
  })
  ipc.handle('desktop:count-unread', (event, count: number) => {
    requireOwner(event)
    if (!Number.isInteger(count) || count < 0 || count > 99) throw new Error('角标计数无效。')
    if (process.platform !== 'win32') app.setBadgeCount(count)
    return app.getBadgeCount()
  })
  ipc.handle('desktop:screenshot-sources', async (event): Promise<ScreenshotSource[]> => {
    requireOwner(event)
    if (state().screenAccess !== 'granted') return []
    const sources = await desktopCapturer.getSources({
      types: ['screen', 'window'],
      thumbnailSize: { width: 0, height: 0 }
    })
    const visible = sources.slice(0, 80).map(({ id, name }) => ({ id, name }))
    captures.set(event.sender.id, {
      ids: new Set(visible.map(({ id }) => id)),
      until: Date.now() + 60_000
    })
    return visible
  })
  ipc.handle('desktop:screenshot', async (event, source: string) => {
    requireOwner(event)
    let image: NativeImage | undefined
    if (source === 'uikana-window') {
      image = await event.sender.capturePage()
    } else {
      const issued = captures.get(event.sender.id)
      captures.delete(event.sender.id)
      if (
        !issued?.ids.has(source) ||
        issued.until <= Date.now() ||
        state().screenAccess !== 'granted'
      ) {
        throw new Error('请授权屏幕录制并重新选择截图来源。')
      }
      const sources = await desktopCapturer.getSources({
        types: ['screen', 'window'],
        thumbnailSize: { width: 1600, height: 1200 }
      })
      image = sources.find(({ id }) => id === source)?.thumbnail
    }
    if (!image || image.isEmpty()) throw new Error('截图来源已不可用。')
    if (image.getSize().width > 1600) image = image.resize({ width: 1600 })
    const data = image.toJPEG(86)
    if (data.length > 8 * 1024 * 1024) throw new Error('截图超过 8 MiB。')
    return { dataUrl: 'data:image/jpeg;base64,' + data.toString('base64') }
  })
  return {
    notify,
    release: () => {
      if (registered) globalShortcut.unregister(registered)
      registered = ''
      captures.clear()
      notifications.clear()
    }
  }
}
