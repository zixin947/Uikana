import { BrowserWindow, dialog, ipcMain } from 'electron'
import type { OpenDialogOptions } from 'electron'
import { constants } from 'node:fs'
import { open, stat } from 'node:fs/promises'
import { basename, extname } from 'path'

export interface SelectedTextFile {
  path: string
  name: string
  size: number
}

export interface SelectedImageFile {
  name: string
  mediaType: string
  data: Uint8Array
}

const imageLimit = 8 * 1024 * 1024
const imageTypes: Record<string, string> = {
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp'
}

const maxFileSizeBytes = 100 * 1024
const supportedExtensions = new Set([
  '.c',
  '.cpp',
  '.cs',
  '.css',
  '.go',
  '.h',
  '.hpp',
  '.html',
  '.java',
  '.js',
  '.json',
  '.jsx',
  '.kt',
  '.kts',
  '.less',
  '.md',
  '.markdown',
  '.php',
  '.py',
  '.rb',
  '.rs',
  '.sass',
  '.scss',
  '.sh',
  '.sql',
  '.swift',
  '.toml',
  '.ts',
  '.tsx',
  '.txt',
  '.vue',
  '.xml',
  '.yaml',
  '.yml',
  '.zsh'
])

const dialogOptions: OpenDialogOptions = {
  title: '选择上下文文件',
  buttonLabel: '添加到对话',
  properties: ['openFile'],
  filters: [
    {
      name: '文本和源码文件',
      extensions: [...supportedExtensions].map((extension) => extension.slice(1))
    }
  ]
}

// 打开系统文件选择器，并只把经过校验的文件元数据返回给渲染进程。
async function selectTextFile(
  parentWindow: BrowserWindow | null
): Promise<SelectedTextFile | null> {
  const result = parentWindow
    ? await dialog.showOpenDialog(parentWindow, dialogOptions)
    : await dialog.showOpenDialog(dialogOptions)

  if (result.canceled || result.filePaths.length === 0) {
    return null
  }

  const filePath = result.filePaths[0]
  const extension = extname(filePath).toLowerCase()

  if (!supportedExtensions.has(extension)) {
    throw new Error('暂不支持该文件类型，请选择文本或源码文件。')
  }

  const fileStat = await stat(filePath)

  if (!fileStat.isFile()) {
    throw new Error('请选择一个文件。')
  }

  if (fileStat.size === 0) {
    throw new Error('不能添加空文件。')
  }

  if (fileStat.size > maxFileSizeBytes) {
    throw new Error('文件不能超过 100 KB，以免占用过多模型上下文。')
  }

  return {
    path: filePath,
    name: basename(filePath).replace(/[\r\n]/g, ' '),
    size: fileStat.size
  }
}

// 注册文件上下文 IPC；渲染进程只能通过系统选择器拿到文件元数据。
export function registerFileContextIpc(): void {
  ipcMain.handle('file-context:select', async (event) => {
    return selectTextFile(BrowserWindow.fromWebContents(event.sender))
  })
  ipcMain.handle('file-context:select-images', async (event) => {
    const owner = BrowserWindow.fromWebContents(event.sender)
    if (!owner || event.senderFrame !== event.sender.mainFrame)
      throw new Error('选择图片来源无效。')
    const picked = await dialog.showOpenDialog(owner, {
      title: '选择图片',
      properties: ['openFile', 'multiSelections'],
      filters: [{ name: '图片', extensions: ['png', 'jpg', 'jpeg', 'webp'] }]
    })
    if (picked.canceled) return []
    if (picked.filePaths.length > 4) throw new Error('一次最多选择 4 张图片。')
    const images: SelectedImageFile[] = []
    for (const path of picked.filePaths) {
      const mediaType = imageTypes[extname(path).toLowerCase()]
      if (!mediaType) throw new Error('请选择 PNG、JPEG 或 WebP 图片。')
      const handle = await open(
        path,
        constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK
      )
      try {
        const info = await handle.stat()
        if (!info.isFile() || !info.size || info.size > imageLimit)
          throw new Error('单张图片大小应在 8 MiB 以内。')
        const data = new Uint8Array(info.size)
        let offset = 0
        while (offset < data.length) {
          const { bytesRead } = await handle.read(data, offset, data.length - offset, offset)
          if (!bytesRead) throw new Error('读取时图片发生了变化。')
          offset += bytesRead
        }
        if ((await handle.stat()).mtimeMs !== info.mtimeMs)
          throw new Error('读取时图片发生了变化。')
        images.push({ name: basename(path), mediaType, data })
      } finally {
        await handle.close()
      }
    }
    return images
  })
  ipcMain.handle('file-context:save-markdown', async (event, name: unknown, content: unknown) => {
    const owner = BrowserWindow.fromWebContents(event.sender)
    if (
      !owner ||
      event.senderFrame !== event.sender.mainFrame ||
      typeof name !== 'string' ||
      typeof content !== 'string' ||
      Buffer.byteLength(content) > 20 * 1024 * 1024
    )
      throw new Error('导出的 Markdown 格式或大小无效。')
    const filename =
      name
        .slice(0, 100)
        .replace(/[^\p{L}\p{N} _-]/gu, '_')
        .trim() || '会话'
    const result = await dialog.showSaveDialog(owner, {
      title: '导出会话',
      defaultPath: `${filename}.md`,
      filters: [{ name: 'Markdown', extensions: ['md'] }]
    })
    if (result.canceled || !result.filePath) return false
    const file = await open(
      result.filePath,
      constants.O_WRONLY | constants.O_CREAT | constants.O_TRUNC | constants.O_NOFOLLOW,
      0o600
    )
    try {
      await file.writeFile(content, 'utf8')
    } finally {
      await file.close()
    }
    return true
  })
}
