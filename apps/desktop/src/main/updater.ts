import { app, ipcMain } from 'electron'
import type { IpcMain } from 'electron'
import { autoUpdater } from 'electron-updater'
import type { ProgressInfo, UpdateDownloadedEvent, UpdateInfo } from 'electron-updater'

export const updaterStatusChannel = 'updater:status-changed'

export type UpdaterPhase =
  | 'idle'
  | 'checking'
  | 'available'
  | 'not_available'
  | 'downloading'
  | 'downloaded'
  | 'error'
  | 'unsupported'

export interface UikanaUpdateInfo {
  version: string
  releaseName: string | null
  releaseDate: string | null
  releaseNotes: string | null
}

export interface UikanaUpdateProgress {
  percent: number
  bytesPerSecond: number
  transferred: number
  total: number
}

export interface UikanaUpdaterSnapshot {
  phase: UpdaterPhase
  currentVersion: string
  updateInfo: UikanaUpdateInfo | null
  progress: UikanaUpdateProgress | null
  error: string | null
  updatedAt: number
}

export interface UikanaUpdaterActionOut {
  ok: boolean
  snapshot: UikanaUpdaterSnapshot
  error: string | null
}

interface UpdaterControllerOptions {
  isPackaged: boolean
  broadcast?: (snapshot: UikanaUpdaterSnapshot) => void
  beforeInstall?: () => Promise<void>
}

export class AppUpdaterController {
  private snapshot: UikanaUpdaterSnapshot = {
    phase: 'idle',
    currentVersion: app.getVersion(),
    updateInfo: null,
    progress: null,
    error: null,
    updatedAt: Date.now()
  }

  constructor(private readonly options: UpdaterControllerOptions) {
    autoUpdater.autoDownload = false
    autoUpdater.autoInstallOnAppQuit = false
    this.bindUpdaterEvents()
  }

  register(ipc: IpcMain = ipcMain): void {
    ipc.handle('updater:get-status', () => this.snapshot)
    ipc.handle('updater:check', () => this.checkForUpdates())
    ipc.handle('updater:download', () => this.downloadUpdate())
    ipc.handle('updater:install', () => this.installUpdate())
  }

  async checkForUpdates(): Promise<UikanaUpdaterActionOut> {
    if (!this.options.isPackaged) {
      return this.unsupported('开发模式不会检查线上更新；请安装已签名 DMG 后再试。')
    }
    if (this.snapshot.phase === 'checking' || this.snapshot.phase === 'downloading') {
      return { ok: true, snapshot: this.snapshot, error: null }
    }

    this.update({ phase: 'checking', progress: null, error: null })
    try {
      await autoUpdater.checkForUpdates()
      return { ok: true, snapshot: this.snapshot, error: null }
    } catch (error) {
      return this.fail(this.readableError(error, '检查更新失败。'))
    }
  }

  async downloadUpdate(): Promise<UikanaUpdaterActionOut> {
    if (!this.options.isPackaged) {
      return this.unsupported('开发模式不会下载线上更新；请安装已签名 DMG 后再试。')
    }
    if (this.snapshot.phase === 'downloaded') {
      return { ok: true, snapshot: this.snapshot, error: null }
    }
    if (this.snapshot.phase !== 'available' && this.snapshot.phase !== 'downloading') {
      return this.fail('当前没有可下载的更新。请先检查更新。')
    }

    this.update({ phase: 'downloading', progress: this.snapshot.progress, error: null })
    try {
      await autoUpdater.downloadUpdate()
      return { ok: true, snapshot: this.snapshot, error: null }
    } catch (error) {
      return this.fail(this.readableError(error, '下载更新失败。'))
    }
  }

  async installUpdate(): Promise<UikanaUpdaterActionOut> {
    if (!this.options.isPackaged) {
      return this.unsupported('开发模式不会安装线上更新；请安装已签名 DMG 后再试。')
    }
    if (this.snapshot.phase !== 'downloaded') {
      return this.fail('更新包尚未下载完成。')
    }
    if (this.options.beforeInstall) {
      try {
        await this.options.beforeInstall()
      } catch (error) {
        return this.fail(this.readableError(error, '安装更新前关闭本地服务失败。'))
      }
    }
    autoUpdater.quitAndInstall(false, true)
    return { ok: true, snapshot: this.snapshot, error: null }
  }

  private bindUpdaterEvents(): void {
    autoUpdater.on('checking-for-update', () => {
      this.update({ phase: 'checking', progress: null, error: null })
    })
    autoUpdater.on('update-available', (info: UpdateInfo) => {
      this.update({
        phase: 'available',
        updateInfo: normalizeUpdateInfo(info),
        progress: null,
        error: null
      })
    })
    autoUpdater.on('update-not-available', (info: UpdateInfo) => {
      this.update({
        phase: 'not_available',
        updateInfo: normalizeUpdateInfo(info),
        progress: null,
        error: null
      })
    })
    autoUpdater.on('download-progress', (progress: ProgressInfo) => {
      this.update({
        phase: 'downloading',
        progress: {
          percent: Math.max(0, Math.min(100, Number(progress.percent) || 0)),
          bytesPerSecond: Number(progress.bytesPerSecond) || 0,
          transferred: Number(progress.transferred) || 0,
          total: Number(progress.total) || 0
        },
        error: null
      })
    })
    autoUpdater.on('update-downloaded', (info: UpdateDownloadedEvent) => {
      this.update({
        phase: 'downloaded',
        updateInfo: normalizeUpdateInfo(info),
        progress: { percent: 100, bytesPerSecond: 0, transferred: 0, total: 0 },
        error: null
      })
    })
    autoUpdater.on('error', (error: Error) => {
      this.update({ phase: 'error', error: this.readableError(error, '更新服务出错。') })
    })
  }

  private unsupported(message: string): UikanaUpdaterActionOut {
    this.update({ phase: 'unsupported', error: message })
    return { ok: false, snapshot: this.snapshot, error: message }
  }

  private fail(message: string): UikanaUpdaterActionOut {
    this.update({ phase: 'error', error: message })
    return { ok: false, snapshot: this.snapshot, error: message }
  }

  private update(next: Partial<UikanaUpdaterSnapshot>): void {
    this.snapshot = { ...this.snapshot, ...next, updatedAt: Date.now() }
    this.options.broadcast?.(this.snapshot)
  }

  private readableError(error: unknown, fallback: string): string {
    if (error instanceof Error && error.message.trim()) {
      const message = error.message.trim()
      if (message.includes('404') && message.includes('github.com/zixin947/Uikana')) {
        return `${fallback}GitHub Release 更新元数据当前不可访问。请确认仓库和 Release 对未登录用户可见，或稍后重试。`
      }
      if (message.includes('releases.atom')) {
        return `${fallback}GitHub Releases 订阅源不可访问，请确认发布源配置和网络访问。`
      }
      return `${fallback}${message.split('\n')[0]}`
    }
    return fallback
  }
}

function normalizeUpdateInfo(info: UpdateInfo): UikanaUpdateInfo {
  return {
    version: info.version,
    releaseName: typeof info.releaseName === 'string' ? info.releaseName : null,
    releaseDate: typeof info.releaseDate === 'string' ? info.releaseDate : null,
    releaseNotes: normalizeReleaseNotes(info.releaseNotes)
  }
}

function normalizeReleaseNotes(value: unknown): string | null {
  if (typeof value === 'string') {
    return value.slice(0, 4000)
  }
  if (Array.isArray(value)) {
    return value
      .map((item) => {
        if (typeof item === 'string') return item
        if (item && typeof item === 'object' && 'note' in item) {
          return String((item as { note?: unknown }).note ?? '')
        }
        return ''
      })
      .filter(Boolean)
      .join('\n')
      .slice(0, 4000)
  }
  return null
}
