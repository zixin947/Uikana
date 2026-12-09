import { randomUUID } from 'node:crypto'
import { constants, mkdirSync, mkdtempSync, rmSync } from 'node:fs'
import { copyFile, link, lstat, rm } from 'node:fs/promises'
import { basename, extname, join } from 'node:path'
import type { DownloadItem } from 'electron'
import type { BrowserDownload } from '../preload/browserTypes'

interface DownloadRecord {
  state: BrowserDownload
  staging: string
  item: DownloadItem | null
  destination?: string
}

interface DownloadOptions {
  directory: () => string
  open: (path: string) => Promise<string>
  show: (path: string) => void
}

const bundleExtensions = new Set(['.app', '.pkg', '.mpkg', '.workflow', '.scptd'])
const restrictedExtensions = new Set([
  ...bundleExtensions,
  '.dmg',
  '.command',
  '.sh',
  '.bash',
  '.zsh',
  '.tool',
  '.terminal',
  '.scpt',
  '.applescript',
  '.jar',
  '.py',
  '.pyw',
  '.rb',
  '.pl',
  '.exe',
  '.com',
  '.scr',
  '.msi',
  '.appx',
  '.msix',
  '.bat',
  '.cmd',
  '.ps1',
  '.psm1',
  '.vbs',
  '.vbe',
  '.wsf',
  '.hta',
  '.js',
  '.jsx',
  '.mjs',
  '.cjs',
  '.webloc',
  '.inetloc',
  '.fileloc',
  '.lnk',
  '.url',
  '.desktop',
  '.appimage'
])

function restrictsOpen(path: string, mode = 0): boolean {
  return restrictedExtensions.has(extname(path).toLowerCase()) || (mode & 0o111) !== 0
}

function downloadName(value: string): string {
  const original = [...value].filter((character) => character >= ' ' && character !== '\u007f')
  const cleaned = original
    .join('')
    .replace(/[<>:"/\\|?*]/g, '_')
    .replace(/^[.\s]+|[.\s]+$/g, '')
  const valid = cleaned || '下载文件'
  const reserved = /^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/i.test(valid)
  const extension = extname(valid)
  const suffix = Buffer.byteLength(extension) <= 32 ? extension : ''
  let name = reserved ? '_' : ''
  for (const character of valid.slice(0, valid.length - suffix.length)) {
    if (Buffer.byteLength(name + character + suffix) > 220) break
    name += character
  }
  return name + suffix
}

function errorCode(error: unknown): string | undefined {
  return (error as NodeJS.ErrnoException | null)?.code
}

async function publishFile(staged: string, directory: string, name: string): Promise<string> {
  const extension = extname(name)
  const stem = name.slice(0, name.length - extension.length)
  for (let index = 0; index < 10000; index += 1) {
    const path = join(directory, index ? `${stem} (${index})${extension}` : name)
    try {
      try {
        await link(staged, path)
      } catch (error) {
        if (!['EPERM', 'EXDEV', 'ENOTSUP', 'EOPNOTSUPP'].includes(errorCode(error) ?? ''))
          throw error
        await copyFile(staged, path, constants.COPYFILE_EXCL)
      }
      return path
    } catch (error) {
      if (errorCode(error) !== 'EEXIST') throw error
    }
  }
  throw new Error('同名文件过多。')
}

export class BrowserDownloads {
  private readonly records = new Map<string, DownloadRecord>()
  private readonly options: DownloadOptions

  constructor(options: DownloadOptions) {
    this.options = options
  }

  list(): BrowserDownload[] {
    return [...this.records.values()].reverse().map(({ state }) => ({ ...state }))
  }

  start(item: DownloadItem, changed: () => void): boolean {
    let directory: string
    let staging: string | undefined
    try {
      directory = this.options.directory()
      mkdirSync(directory, { recursive: true })
      staging = mkdtempSync(join(directory, '.uikana-download-'))
      item.setSavePath(join(staging, 'partial'))
    } catch {
      if (staging) void rm(staging, { recursive: true, force: true }).catch(() => {})
      return false
    }
    const name = downloadName(item.getFilename())
    const state: BrowserDownload = {
      id: randomUUID(),
      name,
      status: 'downloading',
      revealOnly: restrictsOpen(name),
      receivedBytes: item.getReceivedBytes(),
      totalBytes: item.getTotalBytes()
    }
    const record: DownloadRecord = { state, staging, item }
    this.records.set(state.id, record)
    item.on('updated', () => {
      state.receivedBytes = item.getReceivedBytes()
      state.totalBytes = item.getTotalBytes()
      changed()
    })
    item.once('done', (_event, outcome) => {
      record.item = null
      void this.finish(record, directory, outcome, changed)
    })
    changed()
    return true
  }

  private async finish(
    record: DownloadRecord,
    directory: string,
    outcome: 'completed' | 'cancelled' | 'interrupted',
    changed: () => void
  ): Promise<void> {
    const { state, staging } = record
    if (outcome === 'completed') {
      state.status = 'saving'
      changed()
      try {
        const staged = join(staging, 'partial')
        const info = await lstat(staged)
        if (!info.isFile()) throw new Error('下载文件不可用。')
        const path = await publishFile(staged, directory, state.name)
        const published = await lstat(path)
        state.name = basename(path)
        state.revealOnly = restrictsOpen(state.name, published.mode)
        state.receivedBytes = info.size
        record.destination = path
        state.status = 'completed'
      } catch {
        state.status = 'failed'
      }
    } else {
      state.status = outcome === 'cancelled' ? 'cancelled' : 'failed'
    }
    await rm(staging, { recursive: true, force: true }).catch(() => {})
    const finished = ['completed', 'cancelled', 'failed']
    const history = [...this.records.values()].filter((entry) =>
      finished.includes(entry.state.status)
    )
    for (const old of history.slice(0, Math.max(0, history.length - 50)))
      this.records.delete(old.state.id)
    changed()
  }

  async act(id: string, action: 'cancel' | 'open' | 'show'): Promise<string | null> {
    const record = this.records.get(id)
    if (!record) return '下载记录不存在。'
    if (action === 'cancel') {
      if (!record.item) return '下载已结束。'
      record.item.cancel()
      return null
    }
    const { destination, state } = record
    if (state.status !== 'completed' || !destination) return '文件尚未下载完成。'
    const info = await lstat(destination).catch(() => null)
    const bundle = info?.isDirectory() && bundleExtensions.has(extname(destination).toLowerCase())
    if (!info || (!info.isFile() && !bundle)) {
      return '下载的文件已移动或删除。'
    }
    if (action === 'show') {
      this.options.show(destination)
      return null
    }
    if (state.revealOnly || restrictsOpen(destination, info.mode)) {
      return process.platform === 'darwin'
        ? '此类文件不能直接打开，请在 Finder 中查看。'
        : '此类文件不能直接打开，请在文件管理器中查看。'
    }
    return (await this.options.open(destination)) ? '无法打开下载的文件。' : null
  }

  dispose(): void {
    for (const record of this.records.values()) {
      if (!record.item) continue
      try {
        record.item.cancel()
        rmSync(record.staging, { recursive: true, force: true })
      } catch {
        // 由结束事件继续清理仍被浏览器占用的临时文件。
      }
    }
  }
}
