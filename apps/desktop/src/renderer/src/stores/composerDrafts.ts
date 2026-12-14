// @ts-expect-error Node 直接执行 TypeScript 模块时需要扩展名。
import { isUuid } from '../lib/uuid.ts'
// @ts-expect-error Node 直接执行 TypeScript 模块时需要扩展名。
import { deferredSave } from '../lib/deferredSave.ts'
import { effectScope, onScopeDispose, reactive, ref, toRaw, watch } from 'vue'
import { defineStore } from 'pinia'
import type { TextFileAttachment, WorkspaceContextReference } from './chat'
import type { ConversationReference, QuotedSelection } from '../lib/quotedSelection'

export interface ContextSnapshot {
  id: string
  name: string
  size: number
  content: string
  attachmentId?: string
}
export interface McpReference {
  id: string
  serverId: string
  serverName: string
  name: string
  attachmentId?: string
}
export interface ImageDraft {
  id: string
  name: string
  size: number
  mediaType: 'image/png' | 'image/jpeg' | 'image/webp'
}
export interface ComposerDraft {
  text: string
  workspacePath: string | null
  attachments: TextFileAttachment[]
  references: WorkspaceContextReference[]
  snapshots: ContextSnapshot[]
  tools: McpReference[]
  skillIds: string[]
  images: ImageDraft[]
  // 选中文字引用，发送时写在正文前。
  quotes: QuotedSelection[]
  // 输入框里引用的其他会话。
  conversations: ConversationReference[]
  updatedAt: number
}
const storageKey = 'uikana.composer-drafts.v1'
const emptyDraft = (): ComposerDraft => ({
  text: '',
  workspacePath: null,
  attachments: [],
  references: [],
  snapshots: [],
  tools: [],
  skillIds: [],
  images: [],
  quotes: [],
  conversations: [],
  updatedAt: Date.now()
})

function hasContent(item: ComposerDraft): boolean {
  return Boolean(
    item.text ||
    item.attachments.length ||
    item.references.length ||
    item.snapshots.length ||
    item.tools.length ||
    item.skillIds.length ||
    item.images.length ||
    item.quotes.length ||
    item.conversations.length
  )
}

// 图片草稿只保存业务服务签发的引用与显示信息。
export const useComposerDraftsStore = defineStore('composer-drafts', () => {
  const drafts = ref<Record<string, ComposerDraft>>(Object.create(null))
  const importing = reactive(new Set<string>())
  const persistenceError = ref('')
  try {
    const raw = typeof localStorage === 'undefined' ? null : localStorage.getItem(storageKey)
    if (raw && raw.length <= 2_000_000) {
      const parsed: unknown = JSON.parse(raw)
      if (Array.isArray(parsed)) {
        for (const [id, value] of parsed.slice(0, 32)) {
          if (
            typeof id !== 'string' ||
            ['__proto__', 'constructor', 'prototype'].includes(id) ||
            !value ||
            typeof value.text !== 'string'
          )
            continue
          const draft = emptyDraft()
          draft.text = value.text.slice(0, 200_000)
          draft.workspacePath = typeof value.workspacePath === 'string' ? value.workspacePath : null
          draft.attachments = Array.isArray(value.attachments)
            ? value.attachments
                .filter(
                  (item: TextFileAttachment) =>
                    item &&
                    typeof item.id === 'string' &&
                    typeof item.name === 'string' &&
                    typeof item.size === 'number'
                )
                .slice(0, 20)
                .map(({ id, name, size }: TextFileAttachment) => ({ id, name, size }))
            : []
          draft.references = Array.isArray(value.references)
            ? value.references
                .filter(
                  (item: WorkspaceContextReference) =>
                    item &&
                    ['file', 'directory'].includes(item.kind) &&
                    typeof item.path === 'string' &&
                    !item.path.startsWith('/') &&
                    !item.path.includes('\\') &&
                    !item.path.split('/').includes('..') &&
                    typeof item.name === 'string'
                )
                .slice(0, 50)
            : []
          draft.snapshots = Array.isArray(value.snapshots)
            ? value.snapshots
                .filter(
                  (item: ContextSnapshot) =>
                    item &&
                    typeof item.id === 'string' &&
                    typeof item.name === 'string' &&
                    typeof item.content === 'string' &&
                    item.content.length <= 102400 &&
                    typeof item.size === 'number'
                )
                .slice(0, 20)
            : []
          draft.tools = Array.isArray(value.tools)
            ? value.tools
                .filter(
                  (item: McpReference) =>
                    item &&
                    ['id', 'serverId', 'serverName', 'name'].every(
                      (key) => typeof (item as unknown as Record<string, unknown>)[key] === 'string'
                    )
                )
                .slice(0, 50)
            : []
          draft.skillIds = Array.isArray(value.skillIds)
            ? value.skillIds.filter((id: unknown) => typeof id === 'string').slice(0, 50)
            : []
          if (Array.isArray(value.images)) {
            draft.images = value.images
              .filter(
                (item: ImageDraft) =>
                  item &&
                  isUuid(item.id) &&
                  typeof item.name === 'string' &&
                  Number.isInteger(item.size) &&
                  item.size > 0 &&
                  item.size <= 8 * 1024 * 1024 &&
                  ['image/png', 'image/jpeg', 'image/webp'].includes(item.mediaType)
              )
              .slice(0, 4)
              .map(({ id, name, size, mediaType }: ImageDraft) => ({ id, name, size, mediaType }))
          }
          draft.quotes = Array.isArray(value.quotes)
            ? value.quotes
                .filter(
                  (item: QuotedSelection) =>
                    item &&
                    typeof item.id === 'string' &&
                    typeof item.text === 'string' &&
                    item.text.length <= 20000 &&
                    typeof item.label === 'string' &&
                    ['file', 'message'].includes(item.source)
                )
                .slice(0, 10)
            : []
          draft.conversations = Array.isArray(value.conversations)
            ? value.conversations
                .filter(
                  (item: ConversationReference) =>
                    item &&
                    typeof item.id === 'string' &&
                    /^[A-Za-z0-9_-]{1,100}$/.test(item.id) &&
                    typeof item.title === 'string'
                )
                .slice(0, 5)
            : []
          drafts.value[id] = draft
        }
      }
    }
  } catch {
    persistenceError.value = '本地草稿无法读取，本次输入仍会保留在当前窗口。'
  }

  const scope = effectScope()
  const subscriptions = new Map<string, () => void>()
  const versions = new Map<string, number>()
  let revision = 0
  let deadline: ReturnType<typeof setTimeout> | undefined
  const { schedule, flush } = deferredSave(persist, 250)

  function persist(): void {
    clearTimeout(deadline)
    deadline = undefined
    try {
      if (typeof localStorage === 'undefined') return
      const entries = Object.entries(toRaw(drafts.value))
        .filter(([, item]) => hasContent(item))
        .slice(-32)
      const serialized = JSON.stringify(
        entries.map(([id, item]) => [
          id,
          {
            ...item,
            images: item.images
              .filter((image) => isUuid(image.id))
              .map(({ id, name, size, mediaType }) => ({ id, name, size, mediaType }))
          }
        ])
      )
      if (serialized.length > 2_000_000) throw new Error('limit')
      localStorage.setItem(storageKey, serialized)
      persistenceError.value = ''
    } catch {
      persistenceError.value = '本地草稿空间不足，本次输入只保留在当前窗口。'
    }
  }

  function version(id: string): number {
    return versions.get(id) ?? 0
  }

  // 监听归属仓库，输入组件卸载后仍接收后台附件回执。
  function observe(id: string): void {
    let empty = !hasContent(toRaw(drafts.value[id]))
    function changed(): void {
      versions.set(id, ++revision)
      const wasEmpty = empty
      empty = !hasContent(toRaw(drafts.value[id]))
      if (empty && wasEmpty) return
      schedule()
      deadline ??= setTimeout(flush, 2000)
    }
    scope.run(() => {
      const text = watch(() => drafts.value[id].text, changed, { flush: 'sync' })
      const materials = watch(
        () => {
          const item = drafts.value[id]
          return [
            item.workspacePath,
            item.attachments,
            item.references,
            item.snapshots,
            item.tools,
            item.skillIds,
            item.images,
            item.quotes,
            item.conversations,
            item.updatedAt
          ]
        },
        changed,
        { deep: true, flush: 'sync' }
      )
      subscriptions.set(id, () => {
        text()
        materials()
      })
    })
  }
  for (const id of Object.keys(drafts.value)) observe(id)
  const page = typeof window === 'undefined' ? undefined : window
  page?.addEventListener?.('pagehide', flush)
  page?.addEventListener?.('beforeunload', flush)
  onScopeDispose(() => {
    page?.removeEventListener?.('pagehide', flush)
    page?.removeEventListener?.('beforeunload', flush)
    flush()
  })

  function get(id: string): ComposerDraft {
    if (!Object.hasOwn(drafts.value, id)) {
      drafts.value[id] = emptyDraft()
      observe(id)
    }
    return drafts.value[id]
  }
  function clear(id: string): void {
    drafts.value[id] = { ...emptyDraft(), workspacePath: get(id).workspacePath }
    flush()
  }
  function remove(id: string): void {
    if (!Object.hasOwn(drafts.value, id)) return
    subscriptions.get(id)?.()
    subscriptions.delete(id)
    versions.delete(id)
    delete drafts.value[id]
    schedule()
    flush()
  }
  function capture(id: string): ComposerDraft {
    flush()
    return JSON.parse(JSON.stringify(toRaw(get(id)))) as ComposerDraft
  }
  function restoreIfEmpty(id: string, draft: ComposerDraft): void {
    const current = get(id)
    if (hasContent(current)) return
    drafts.value[id] = { ...draft }
    flush()
  }

  // 把另一个会话加入草稿引用；返回不能加入的原因。
  function referenceConversation(id: string, conversation: ConversationReference): string {
    if (conversation.id === id) return '不能引用当前会话。'
    if (!/^[A-Za-z0-9_-]{1,100}$/.test(conversation.id)) return '这个会话不能被引用。'
    const draft = get(id)
    if (draft.conversations.some((item) => item.id === conversation.id)) return ''
    if (draft.conversations.length >= 5) return '每条消息最多引用 5 个会话。'
    draft.conversations.push({ id: conversation.id, title: conversation.title || '新对话' })
    return ''
  }

  return {
    drafts,
    importing,
    persistenceError,
    flush,
    version,
    get,
    clear,
    remove,
    capture,
    restoreIfEmpty,
    referenceConversation
  }
})
