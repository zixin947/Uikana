import type { VaultAccess } from '../../../preload/vaultTypes'

export interface VaultEntry {
  path: string
  name: string
  kind: 'note' | 'directory'
}

export interface VaultNote {
  path: string
  content: string
  revision: string
}

export interface VaultFocus {
  vaultId: string
  path: string
  kind: VaultEntry['kind']
}

export interface VaultAttribution extends VaultFocus {
  displayName: string
}

const apiBase = 'http://127.0.0.1:8000/api/v1/vault'
let session: VaultAccess | undefined
let pendingAccess: Promise<VaultAccess> | undefined

export class VaultApiError extends Error {
  constructor(
    readonly status: number,
    message: string
  ) {
    super(message)
  }
}

export async function vaultAuthorization(): Promise<string> {
  if (!window.api?.vault) throw new Error('请在 Uikana 桌面应用中使用笔记库。')
  if (!session || session.expiresAt - Date.now() < 15000) {
    pendingAccess ??= window.api.vault.getAccess().finally(() => {
      pendingAccess = undefined
    })
    session = await pendingAccess
  }
  return 'Bearer ' + session.token
}

export function vaultQuery(path: string, values: Record<string, string>): string {
  return path + '?' + new URLSearchParams(values).toString()
}

export function vaultJson(method: string, body: object): RequestInit {
  return {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body)
  }
}

async function vaultRequest(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers)
  headers.set('Authorization', await vaultAuthorization())
  const response = await fetch(apiBase + path, {
    ...init,
    headers,
    redirect: 'error',
    signal: init.signal ?? AbortSignal.timeout(15000)
  })
  if (!response.ok) {
    if (response.status === 401) session = undefined
    const error = (await response.json().catch(() => null)) as {
      detail?: { message?: string }
    } | null
    throw new VaultApiError(response.status, error?.detail?.message || '笔记库操作失败，请重试。')
  }
  return response
}

export async function vaultRequestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await vaultRequest(path, init)
  return (response.status === 204 ? undefined : await response.json()) as T
}

export async function vaultImage(vaultId: string, path: string, source: string): Promise<Blob> {
  return (await vaultRequest(vaultQuery('/' + vaultId + '/media', { path, source }))).blob()
}

export function vaultAttributions(data: unknown): VaultAttribution[] {
  if (!Array.isArray(data)) return []
  return data.slice(0, 32).filter((item: unknown): item is VaultAttribution => {
    if (typeof item !== 'object' || item === null) return false
    const value = item as Partial<VaultAttribution>
    return (
      typeof value.vaultId === 'string' &&
      typeof value.displayName === 'string' &&
      typeof value.path === 'string' &&
      !value.path.startsWith('/') &&
      value.kind === 'note'
    )
  })
}
