import { BrowserWindow, dialog } from 'electron'
import type { IpcMain, IpcMainInvokeEvent } from 'electron'
import { createHmac } from 'node:crypto'
import type { VaultAccess, VaultCandidate, VaultSummary } from '../preload/vaultTypes'
import { discoverObsidianDirectories } from './vaultDiscovery'

const hostApi = 'http://127.0.0.1:8000/internal/v1/vault'

export function registerVaultIpc(
  ipc: IpcMain,
  appData: string,
  hostToken: string,
  trusted: (event: IpcMainInvokeEvent) => boolean
): void {
  let candidates = new Map<string, string>()

  function verifyOwner(event: IpcMainInvokeEvent): void {
    if (!trusted(event)) throw new Error('笔记库调用来源无效。')
  }

  async function callHost<T>(path: '/register' | '/access', value?: object): Promise<T> {
    const response = await fetch(hostApi + path, {
      method: 'POST',
      signal: AbortSignal.timeout(8000),
      redirect: 'error',
      headers: {
        Authorization: 'Bearer ' + hostToken,
        ...(value ? { 'Content-Type': 'application/json' } : {})
      },
      ...(value ? { body: JSON.stringify(value) } : {})
    }).catch(() => {
      throw new Error('笔记库服务暂不可用。')
    })
    if (!response.ok) {
      if (response.status === 422) throw new Error('请选择当前用户拥有的独立笔记目录。')
      throw new Error('笔记库服务未就绪，请重试。')
    }
    return (await response.json()) as T
  }

  ipc.handle('vault:discover', async (event): Promise<VaultCandidate[]> => {
    verifyOwner(event)
    const next = new Map<string, string>()
    const result = (await discoverObsidianDirectories(appData)).map((directory) => {
      const candidateId = createHmac('sha256', hostToken).update(directory.rootPath).digest('hex')
      next.set(candidateId, directory.rootPath)
      return {
        candidateId,
        displayName: directory.displayName,
        isObsidianVault: directory.isObsidianVault
      }
    })
    candidates = next
    return result
  })
  ipc.handle(
    'vault:select-candidate',
    async (event, candidateId: unknown): Promise<VaultSummary> => {
      verifyOwner(event)
      const rootPath = typeof candidateId === 'string' && candidates.get(candidateId)
      if (!rootPath) throw new Error('候选笔记库已失效，请刷新列表。')
      return callHost('/register', { rootPath })
    }
  )
  ipc.handle('vault:select-directory', async (event): Promise<VaultSummary | null> => {
    verifyOwner(event)
    const window = BrowserWindow.fromWebContents(event.sender)
    if (!window) return null
    const result = await dialog.showOpenDialog(window, {
      title: '选择 Obsidian 笔记库',
      buttonLabel: '使用此文件夹',
      properties: ['openDirectory']
    })
    if (result.canceled || !result.filePaths[0]) return null
    return callHost('/register', { rootPath: result.filePaths[0] })
  })
  ipc.handle('vault:get-access', (event): Promise<VaultAccess> => {
    verifyOwner(event)
    return callHost('/access')
  })
}
