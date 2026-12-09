// 项目记忆的 Business API 客户端；未分组会话的项目编号为 ungrouped。
const apiBase = 'http://127.0.0.1:8000/api/v1/project-memory'

export type MemoryScope = 'project' | 'global'

export interface MemoryFact {
  name: string
  scope: MemoryScope
  title: string
  description: string
  type: string
  body: string
  updatedAt: number | null
}

export const memoryTypeLabels: Record<string, string> = {
  user: '用户',
  feedback: '协作偏好',
  project: '项目',
  reference: '参考',
  constraint: '约束'
}

async function request<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  let response: Response
  try {
    response = await fetch(apiBase + path, {
      method,
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(15000)
    })
  } catch {
    throw new Error('无法连接本地服务，请确认服务已启动。')
  }
  if (!response.ok) {
    const error = (await response.json().catch(() => null)) as {
      message?: string
      detail?: { message?: string }
    } | null
    throw new Error(error?.message || error?.detail?.message || '操作失败，请重试。')
  }
  return (response.status === 204 ? undefined : await response.json()) as T
}

function factPath(projectId: string, fact: MemoryFact): string {
  return `/${encodeURIComponent(projectId)}/${fact.scope}/${encodeURIComponent(fact.name)}`
}

export async function listMemory(projectId: string): Promise<MemoryFact[]> {
  return (await request<{ facts: MemoryFact[] }>(`/${encodeURIComponent(projectId)}`)).facts
}

export function updateMemory(
  projectId: string,
  fact: MemoryFact,
  description: string,
  body: string
): Promise<MemoryFact> {
  return request<MemoryFact>(factPath(projectId, fact), 'PUT', { description, body })
}

export function deleteMemory(projectId: string, fact: MemoryFact): Promise<void> {
  return request<void>(factPath(projectId, fact), 'DELETE')
}
