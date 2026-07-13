import { BrowserWindow, dialog, ipcMain } from 'electron'
import type { OpenDialogOptions } from 'electron'
import { stat } from 'fs/promises'
import { basename, extname } from 'path'

export interface SelectedTextFile {
  path: string
  name: string
  size: number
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
}
