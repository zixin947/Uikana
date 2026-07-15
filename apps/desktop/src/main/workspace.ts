import { BrowserWindow, dialog, ipcMain } from 'electron'
import type { OpenDialogOptions } from 'electron'
import { basename } from 'path'

export interface WorkspaceSelection {
  path: string
  name?: string
}

const dialogOptions: OpenDialogOptions = {
  properties: ['openDirectory']
}

async function selectDirectory(
  parentWindow: BrowserWindow | null
): Promise<WorkspaceSelection | null> {
  const result = parentWindow
    ? await dialog.showOpenDialog(parentWindow, dialogOptions)
    : await dialog.showOpenDialog(dialogOptions)

  if (result.canceled || result.filePaths.length === 0) {
    return null
  }

  const directoryPath = result.filePaths[0]

  return {
    path: directoryPath,
    name: basename(directoryPath)
  }
}

// 注册原生目录选择 IPC；这里只返回用户选择的目录元数据。
export function registerWorkspaceIpc(): void {
  ipcMain.handle('workspace:select-directory', async (event) => {
    return selectDirectory(BrowserWindow.fromWebContents(event.sender))
  })
}
