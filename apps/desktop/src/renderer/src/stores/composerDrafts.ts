import { ref, watch } from 'vue'
import { defineStore } from 'pinia'
import type { TextFileAttachment, WorkspaceContextReference } from './chat'
import { isUuid } from './agentHarness'
import type { RunInputDraft } from './agentHarness'
import type { RunChoice } from './runOptions'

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
  runInputs: RunInputDraft[]
  runChoice?: RunChoice & { triggerMessageId: string | null }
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
  runInputs: [],
  updatedAt: Date.now()
})

// 图片草稿只保存业务服务签发的引用与显示信息。
export const useComposerDraftsStore = defineStore('composer-drafts', () => {
  const drafts = ref<Record<string, ComposerDraft>>({})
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
          if (Array.isArray(value.runInputs)) {
            for (const item of value.runInputs) {
              if (
                item &&
                isUuid(item.runId) &&
                (item.replyToCheckpointId === null || isUuid(item.replyToCheckpointId)) &&
                (item.inputId === null || isUuid(item.inputId)) &&
                typeof item.text === 'string'
              )
                draft.runInputs.push({
                  runId: item.runId,
                  replyToCheckpointId: item.replyToCheckpointId,
                  inputId: item.inputId,
                  text: item.text
                })
            }
          }
          const choice = value.runChoice
          if (
            choice &&
            typeof choice.autoContinue === 'boolean' &&
            typeof choice.projectChecks === 'boolean' &&
            (choice.autoContinue ||
              choice.projectChecks ||
              choice.readOnlySubtasks === true ||
              choice.teamMode === 'read' ||
              choice.teamMode === 'write') &&
            (choice.goalId === null || typeof choice.goalId === 'string') &&
            (choice.triggerMessageId === null || typeof choice.triggerMessageId === 'string')
          )
            draft.runChoice = {
              autoContinue: choice.autoContinue,
              projectChecks: choice.projectChecks,
              readOnlySubtasks: choice.readOnlySubtasks === true,
              ...(choice.teamMode === 'read' || choice.teamMode === 'write'
                ? { teamMode: choice.teamMode }
                : {}),
              goalId: choice.goalId,
              triggerMessageId: choice.triggerMessageId
            }
          drafts.value[id] = draft
        }
      }
    }
  } catch {
    persistenceError.value = '本地草稿无法读取，本次输入仍会保留在当前窗口。'
  }

  function get(id: string): ComposerDraft {
    if (!Object.hasOwn(drafts.value, id)) drafts.value = { ...drafts.value, [id]: emptyDraft() }
    return drafts.value[id]
  }
  function clear(id: string): void {
    drafts.value[id] = { ...emptyDraft(), runInputs: get(id).runInputs }
  }
  function remove(id: string): void {
    delete drafts.value[id]
  }
  function capture(id: string): ComposerDraft {
    return JSON.parse(JSON.stringify(get(id))) as ComposerDraft
  }
  function restoreIfEmpty(id: string, draft: ComposerDraft): void {
    const current = get(id)
    if (
      !current.text &&
      !current.attachments.length &&
      !current.references.length &&
      !current.snapshots.length &&
      !current.tools.length &&
      !current.images.length &&
      !current.skillIds.length &&
      !current.runChoice
    )
      drafts.value[id] = { ...draft, runInputs: current.runInputs }
  }
  watch(
    drafts,
    () => {
      if (typeof localStorage === 'undefined') return
      try {
        const entries = Object.entries(drafts.value)
          .filter(
            ([, item]) =>
              item.text ||
              item.attachments.length ||
              item.references.length ||
              item.snapshots.length ||
              item.tools.length ||
              item.skillIds.length ||
              item.images.length ||
              item.runInputs.length ||
              item.runChoice
          )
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
    },
    { deep: true }
  )
  return { drafts, persistenceError, get, clear, remove, capture, restoreIfEmpty }
})
