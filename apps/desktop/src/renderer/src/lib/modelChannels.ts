export type ModelScope = 'agent' | 'chat'
export type CredentialSource = 'current' | 'keychain' | 'environment' | 'chatgpt'
export interface ModelChannel {
  id: string
  title: string
  baseUrl: string
  model: string
  wire: 'completions' | 'responses'
  credential: CredentialSource
  envName: string | null
  hasCredential: boolean
}
export type ModelChannelInput = Omit<ModelChannel, 'id' | 'hasCredential'> & { apiKey?: string }
export type ModelRoutes = Record<ModelScope, string | null>
export interface ChannelSettings {
  channels: ModelChannel[]
  routes: ModelRoutes
}
interface TokenCounts {
  requests: number
  input: number
  output: number
  missing: number
  interrupted: number
}
export interface UsageSummary {
  totals: TokenCounts
  models: (TokenCounts & { model: string; channelId: string })[]
  conversations: string[]
  days: number
}
export type AccountKind = 'chatgpt' | 'copilot'
export type AccountStates = Record<
  AccountKind,
  { connected: boolean; state: string; ready?: boolean }
>

const base = 'http://127.0.0.1:8000/api/v1/models'
async function request<T>(path: string, method: string = 'GET', body?: unknown): Promise<T> {
  const reply = await fetch(base + path, {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body)
  })
  if (!reply.ok) {
    const error = await reply.json().catch(() => null)
    throw new Error(error?.message ?? '模型设置请求失败。')
  }
  return (reply.status === 204 ? undefined : await reply.json()) as T
}

export const modelChannels = {
  list: (): Promise<ChannelSettings> => request('/channels'),
  save: (fields: ModelChannelInput, id: string | null): Promise<ModelChannel> =>
    request(id ? '/channels/' + encodeURIComponent(id) : '/channels', id ? 'PUT' : 'POST', fields),
  remove: (id: string): Promise<void> => request('/channels/' + encodeURIComponent(id), 'DELETE'),
  assign: (routes: ModelRoutes): Promise<ModelRoutes> => request('/routes', 'PUT', routes),
  usage: (days: number, conversation: string): Promise<UsageSummary> =>
    request(
      '/usage?' +
        new URLSearchParams({
          days: String(days),
          ...(conversation ? { conversationId: conversation } : {})
        })
    ),
  accounts: (): Promise<AccountStates> => request('/accounts'),
  login: (kind: AccountKind): Promise<{ url: string; userCode?: string }> =>
    request('/accounts/' + kind, 'POST'),
  cancel: (kind: AccountKind, action: 'cancel' | 'logout'): Promise<void> =>
    request('/accounts/' + kind + '?action=' + action, 'DELETE')
}
