export interface ProjectOption {
  id: string
  name: string
}
export interface TaskCheckout {
  id: string
  folderId: string
  conversationId: string | null
  project: string
  state: 'preparing' | 'ready' | 'failed' | 'merged'
  error?: string
}
export interface ProjectTeam {
  id: string
  title: string
  createdAt: number
  worktrees: TaskCheckout[]
}
export interface Acceptance {
  passed: boolean
  revision: string
  exitCode: number | null
  output: string
  reason?: string
}
export interface CheckoutReview {
  id: string
  base: string
  main: string
  head: string | null
  dirty: boolean
  busy: boolean
  behind: number
  updating: boolean
  conflicts: string[]
  files: { path: string; working: string | null; staged: string | null }[]
  diff: string
  truncated: boolean
  result: Acceptance | null
  merged: boolean
}

export class ProjectTeamError extends Error {
  constructor(
    message: string,
    readonly code?: string
  ) {
    super(message)
  }
}

const base = 'http://127.0.0.1:8000/api/v1/project-teams'
async function call<T>(path = '', body?: unknown, method?: string): Promise<T> {
  const response = await fetch(base + path, {
    method: method ?? (body === undefined ? 'GET' : 'POST'),
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body)
  })
  if (!response.ok) {
    const error = await response.json().catch(() => null)
    throw new ProjectTeamError(error?.message ?? '项目工作树操作失败。', error?.code)
  }
  return await response.json()
}
const checkout = (id: string): string => '/worktrees/' + encodeURIComponent(id)
export const teamApi = {
  list: (): Promise<ProjectTeam[]> => call(),
  projects: (): Promise<ProjectOption[]> => call('/projects'),
  create: (title: string, folders: string[]): Promise<ProjectTeam> => call('', { title, folders }),
  inspect: (id: string): Promise<CheckoutReview> => call(checkout(id)),
  current: (conversation: string): Promise<TaskCheckout | null> =>
    call('/by-conversation/' + encodeURIComponent(conversation)),
  check: (id: string, command: string, revision: string): Promise<Acceptance> =>
    call(checkout(id) + '/check', { command, revision }),
  merge: (id: string, revision: string): Promise<{ merged: boolean; revision: string }> =>
    call(checkout(id) + '/merge', { approved: true, revision }),
  update: (
    id: string,
    action: 'start' | 'finish' | 'abort',
    revision: string
  ): Promise<{ updated: boolean; conflicts: string[] }> =>
    call(checkout(id) + '/update', { action, revision }),
  remove: (id: string, discard: boolean): Promise<{ removed: boolean }> =>
    call(checkout(id) + (discard ? '?discard=true' : ''), undefined, 'DELETE')
}
