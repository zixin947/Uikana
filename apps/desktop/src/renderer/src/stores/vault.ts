import { defineStore } from 'pinia'
import { reactive, ref } from 'vue'
import type { VaultCandidate, VaultSettings, VaultSummary } from '../../../preload/vaultTypes'
import { VaultApiError, vaultJson, vaultQuery, vaultRequestJson } from '../lib/vault'
import type { VaultEntry, VaultFocus, VaultNote } from '../lib/vault'

interface Draft extends VaultNote {
  savedContent: string
  saving: boolean
  conflict: boolean
}

export const useVaultStore = defineStore('vault', () => {
  const summary = ref<VaultSummary | null>(null)
  const candidates = ref<VaultCandidate[]>([])
  const discovering = ref(false)
  const error = ref('')
  const tree = reactive(new Map<string, VaultEntry[]>())
  const notes = reactive(new Map<string, Draft>())
  const opened = reactive(new Map<string, string>())
  const folders = reactive(new Map<string, string>())
  const expandedDirectories = reactive(new Map<string, Set<string>>())
  const loading = reactive(new Set<string>())
  let settingsVersion = 0

  function report(cause: unknown): void {
    error.value = cause instanceof Error ? cause.message : '笔记库操作失败。'
  }

  function applySummary(value: VaultSummary | null): void {
    if (value?.vaultId !== summary.value?.vaultId) {
      tree.clear()
      notes.clear()
      opened.clear()
      folders.clear()
      expandedDirectories.clear()
      loading.clear()
    }
    summary.value = value
  }

  async function loadConfig(): Promise<void> {
    if (!window.api?.vault) return
    const version = ++settingsVersion
    try {
      const config = await vaultRequestJson<VaultSummary | null>('/config')
      if (settingsVersion === version) applySummary(config)
    } catch (cause) {
      if (settingsVersion === version) report(cause)
    }
  }

  async function discover(): Promise<void> {
    discovering.value = true
    error.value = ''
    try {
      candidates.value = await window.api.vault.discover()
    } catch (cause) {
      report(cause)
    } finally {
      discovering.value = false
    }
  }

  async function selectCandidate(candidateId?: string): Promise<void> {
    const version = ++settingsVersion
    error.value = ''
    try {
      const result = candidateId
        ? await window.api.vault.selectCandidate(candidateId)
        : await window.api.vault.selectDirectory()
      if (result && version === settingsVersion) applySummary(result)
    } catch (cause) {
      if (version === settingsVersion) report(cause)
    }
  }

  async function updateSettings(settings: VaultSettings): Promise<boolean> {
    const version = ++settingsVersion
    error.value = ''
    try {
      const result = await vaultRequestJson<VaultSummary>('/config', vaultJson('PUT', settings))
      if (version === settingsVersion) applySummary(result)
      return true
    } catch (cause) {
      if (version === settingsVersion) report(cause)
      return false
    }
  }

  async function list(directory = ''): Promise<void> {
    const vault = summary.value
    if (!vault?.enabled) return
    try {
      const entries = await vaultRequestJson<VaultEntry[]>(
        vaultQuery('/' + vault.vaultId + '/tree', { path: directory })
      )
      if (summary.value?.vaultId === vault.vaultId) tree.set(directory, entries)
    } catch (cause) {
      if (summary.value?.vaultId === vault.vaultId) report(cause)
    }
  }

  function expandDirectory(view: string, path: string): void {
    const expanded = expandedDirectories.get(view)
    if (expanded) expanded.add(path)
    else expandedDirectories.set(view, new Set([path]))
    if (!tree.has(path)) void list(path)
  }

  function track(note: VaultNote): void {
    notes.set(note.path, {
      ...note,
      savedContent: note.content,
      saving: false,
      conflict: false
    })
  }

  async function openNote(view: string, path: string, reload = false): Promise<void> {
    const vault = summary.value
    if (!vault?.enabled) return
    error.value = ''
    opened.set(view, path)
    if ((!reload && notes.has(path)) || loading.has(path)) return
    loading.add(path)
    try {
      const note = await vaultRequestJson<VaultNote>(
        vaultQuery('/' + vault.vaultId + '/notes', { path })
      )
      if (summary.value?.vaultId === vault.vaultId) track(note)
    } catch (cause) {
      if (summary.value?.vaultId === vault.vaultId) report(cause)
    } finally {
      if (summary.value?.vaultId === vault.vaultId) loading.delete(path)
    }
  }

  async function save(path: string): Promise<void> {
    const vault = summary.value
    const draft = notes.get(path)
    if (!vault?.enabled || !draft || draft.saving || draft.savedContent === draft.content) return
    draft.saving = true
    error.value = ''
    try {
      const saved = await vaultRequestJson<VaultNote>(
        vaultQuery('/' + vault.vaultId + '/notes', { path }),
        vaultJson('PUT', { content: draft.content, revision: draft.revision })
      )
      draft.revision = saved.revision
      draft.savedContent = saved.content
      draft.conflict = false
    } catch (cause) {
      draft.conflict = cause instanceof VaultApiError && cause.status === 409
      if (summary.value?.vaultId === vault.vaultId) report(cause)
    } finally {
      draft.saving = false
    }
  }

  async function createNote(view: string): Promise<string | null> {
    const vault = summary.value
    if (!vault?.enabled) return null
    try {
      const note = await vaultRequestJson<VaultNote>(
        '/' + vault.vaultId + '/notes',
        vaultJson('POST', {})
      )
      if (summary.value?.vaultId !== vault.vaultId) return null
      track(note)
      opened.set(view, note.path)
      await Promise.all([list(), vault.inboxPath ? list(vault.inboxPath) : undefined])
      return note.path
    } catch (cause) {
      report(cause)
      return null
    }
  }

  async function createDirectory(directory: string, name: string): Promise<boolean> {
    const vault = summary.value
    if (!vault?.enabled) return false
    try {
      await vaultRequestJson(
        '/' + vault.vaultId + '/directories',
        vaultJson('POST', {
          path: directory ? directory + '/' + name : name
        })
      )
      await list(directory)
      return true
    } catch (cause) {
      report(cause)
      return false
    }
  }

  async function rename(path: string, name: string): Promise<boolean> {
    const vault = summary.value
    const note = notes.get(path)
    if (!vault?.enabled || !note || note.saving) return false
    try {
      const saved = await vaultRequestJson<VaultNote>(
        '/' + vault.vaultId + '/rename',
        vaultJson('POST', {
          path,
          name,
          revision: note.revision
        })
      )
      if (summary.value?.vaultId !== vault.vaultId) return false
      notes.delete(path)
      track(saved)
      const renamed = notes.get(saved.path)
      if (renamed && note.savedContent !== note.content) renamed.content = note.content
      for (const [view, old] of opened) {
        if (old === path) opened.set(view, saved.path)
      }
      await list(parentDirectory(path))
      return true
    } catch (cause) {
      report(cause)
      return false
    }
  }

  async function trash(path: string): Promise<boolean> {
    const vault = summary.value
    const note = notes.get(path)
    if (!vault?.enabled || !note || note.saving) return false
    try {
      await vaultRequestJson(
        vaultQuery('/' + vault.vaultId + '/entries', {
          path,
          revision: note.revision
        }),
        { method: 'DELETE' }
      )
      if (summary.value?.vaultId !== vault.vaultId) return false
      notes.delete(path)
      for (const [view, old] of opened) {
        if (old === path) opened.delete(view)
      }
      await list(parentDirectory(path))
      return true
    } catch (cause) {
      report(cause)
      return false
    }
  }

  function focusFor(conversationId: string): VaultFocus | undefined {
    const vault = summary.value
    if (!vault?.enabled) return undefined
    const view = 'chat:' + conversationId
    const path = opened.get(view)
    if (path && notes.has(path)) return { vaultId: vault.vaultId, path, kind: 'note' }
    const folder = folders.get(view)
    if (folder !== undefined) return { vaultId: vault.vaultId, path: folder, kind: 'directory' }
    return undefined
  }

  return {
    summary,
    candidates,
    discovering,
    error,
    tree,
    notes,
    opened,
    folders,
    expandedDirectories,
    loading,
    report,
    loadConfig,
    discover,
    selectCandidate,
    updateSettings,
    list,
    expandDirectory,
    openNote,
    save,
    createNote,
    createDirectory,
    rename,
    trash,
    focusFor
  }
})

export function parentDirectory(path: string): string {
  const split = path.lastIndexOf('/')
  return split < 0 ? '' : path.slice(0, split)
}
