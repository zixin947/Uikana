import type { ComposerDraft } from '../stores/composerDrafts'
import { maxComposerFiles, maxComposerTotalBytes } from './composerContext'

export interface TodoInput {
  title: string
  notes: string
  completed: boolean
  dueAt: number | null
}

export interface Todo extends TodoInput {
  id: string
  createdAt: number
  updatedAt: number
}

async function request<T>(path = '', init?: RequestInit): Promise<T> {
  const response = await fetch('http://127.0.0.1:8000/api/v1/todos' + path, {
    ...init,
    headers: { 'Content-Type': 'application/json' }
  })
  if (!response.ok) {
    const error = await response.json().catch(() => null)
    throw new Error(error?.message || '待办服务暂不可用。')
  }
  return response.json() as Promise<T>
}

export const todoApi = {
  list: (signal?: AbortSignal) => request<Todo[]>('', { signal }),
  save: (todo: TodoInput, id?: string) =>
    request<Todo>(id ? '/' + encodeURIComponent(id) : '', {
      method: id ? 'PUT' : 'POST',
      body: JSON.stringify(todo)
    }),
  remove: (id: string) => request('/' + encodeURIComponent(id), { method: 'DELETE' })
}

export function quoteTodo(draft: ComposerDraft, item: Todo): boolean {
  if (draft.snapshots.some((entry) => entry.id === `todo:${item.id}`)) return true
  const due = item.dueAt === null ? '未设置' : new Date(item.dueAt).toISOString()
  const content = [
    `待办事项 ${item.id}`,
    `标题：${item.title}`,
    `状态：${item.completed ? '已完成' : '待完成'}`,
    `截止时间：${due}`,
    item.notes
  ].join('\n')
  const size = new TextEncoder().encode(content).length
  if (
    draft.snapshots.length + draft.images.length >= maxComposerFiles ||
    draft.snapshots.reduce((total, entry) => total + entry.size, 0) + size > maxComposerTotalBytes
  ) {
    return false
  }
  draft.snapshots.push({ id: `todo:${item.id}`, name: `待办 ${item.title}.txt`, content, size })
  return true
}
