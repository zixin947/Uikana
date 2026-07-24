import { BrowserWindow, dialog, ipcMain } from 'electron'
import type { OpenDialogOptions } from 'electron'
import { lstat } from 'fs/promises'
import { basename } from 'path'

export interface WorkspaceSelection {
  path: string
  name?: string
}

export interface SkillPackageSelection {
  path: string
  name: string
  kind: 'file' | 'directory'
}

const dialogOptions: OpenDialogOptions = {
  properties: ['openDirectory']
}

const skillPackageDialogOptions: OpenDialogOptions = {
  title: '选择 Skill 包',
  buttonLabel: '导入 Skill',
  properties: ['openFile', 'openDirectory'],
  filters: [
    { name: 'Skill 文件', extensions: ['md'] },
    { name: '所有文件', extensions: ['*'] }
  ]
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

async function selectSkillPackage(
  parentWindow: BrowserWindow | null
): Promise<SkillPackageSelection | null> {
  const result = parentWindow
    ? await dialog.showOpenDialog(parentWindow, skillPackageDialogOptions)
    : await dialog.showOpenDialog(skillPackageDialogOptions)

  if (result.canceled || result.filePaths.length === 0) {
    return null
  }

  const selectedPath = result.filePaths[0]
  const info = await lstat(selectedPath)

  return {
    path: selectedPath,
    name: basename(selectedPath),
    kind: info.isDirectory() ? 'directory' : 'file'
  }
}

// 注册原生目录选择 IPC；这里只返回用户选择的目录元数据。
export function registerWorkspaceIpc(): void {
  ipcMain.handle('workspace:select-directory', async (event) => {
    return selectDirectory(BrowserWindow.fromWebContents(event.sender))
  })
  ipcMain.handle('extensions:select-skill-package', async (event) => {
    return selectSkillPackage(BrowserWindow.fromWebContents(event.sender))
  })
}
